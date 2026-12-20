"""Inventory handler: balances, movements, custody, stock issue/return, and fulfillment.

Owns the 14 Stage 2 inventory and individual-Order fulfillment operations plus
the raw Order-line reporting reads behind the ``inventory-operations`` Lambda.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

if TYPE_CHECKING:  # pragma: no cover
    from .unit_campaign_operations import (
        _inventory_marker,
        _scout_campaign_read_scope,
    )
    from .unit_common import (
        AppError,
        ErrorCode,
        IdempotentMutationRunner,
        WritePlan,
        _campaign_admin_guard,
        _fingerprint,
        _idempotency_key,
        _loaded_or_internal,
        _number,
        _once,
        _optional_argument,
        _optional_boolean,
        _page_argument,
        _positive_int,
        _query_argument,
        _replay,
        _require_catalog_product,
        _require_input,
        _resource_id,
        decode_keyset_cursor,
        get_logger,
        inventory_models,
        marker_keys,
        order_fulfillment_models,
        paginate_keyset_page,
        paginate_page,
        parse_page_cursor,
        route_unit_event,
        tables,
        unit_auth,
        unit_campaign_models,
        unit_models,
        utc_now_iso,
    )
else:  # pragma: no cover
    try:  # pragma: no cover
        from handlers.unit_campaign_operations import (
            _inventory_marker,
            _scout_campaign_read_scope,
        )
        from handlers.unit_common import (
            AppError,
            ErrorCode,
            IdempotentMutationRunner,
            WritePlan,
            _campaign_admin_guard,
            _fingerprint,
            _idempotency_key,
            _loaded_or_internal,
            _number,
            _once,
            _optional_argument,
            _optional_boolean,
            _page_argument,
            _positive_int,
            _query_argument,
            _replay,
            _require_catalog_product,
            _require_input,
            _resource_id,
            decode_keyset_cursor,
            get_logger,
            inventory_models,
            marker_keys,
            order_fulfillment_models,
            paginate_keyset_page,
            paginate_page,
            parse_page_cursor,
            route_unit_event,
            tables,
            unit_auth,
            unit_campaign_models,
            unit_models,
            utc_now_iso,
        )
    except ModuleNotFoundError:  # pragma: no cover
        from .unit_campaign_operations import (
            _inventory_marker,
            _scout_campaign_read_scope,
        )
        from .unit_common import (
            AppError,
            ErrorCode,
            IdempotentMutationRunner,
            WritePlan,
            _campaign_admin_guard,
            _fingerprint,
            _idempotency_key,
            _loaded_or_internal,
            _number,
            _once,
            _optional_argument,
            _optional_boolean,
            _page_argument,
            _positive_int,
            _query_argument,
            _replay,
            _require_catalog_product,
            _require_input,
            _resource_id,
            decode_keyset_cursor,
            get_logger,
            inventory_models,
            marker_keys,
            order_fulfillment_models,
            paginate_keyset_page,
            paginate_page,
            parse_page_cursor,
            route_unit_event,
            tables,
            unit_auth,
            unit_campaign_models,
            unit_models,
            utc_now_iso,
        )


if TYPE_CHECKING:  # pragma: no cover
    from ..utils.handlers import lambda_handler as with_error_handling
else:  # pragma: no cover
    try:
        from utils.handlers import lambda_handler as with_error_handling
    except ModuleNotFoundError:
        from ..utils.handlers import lambda_handler as with_error_handling

RECORD_RECEIPT_FIELD = "recordInventoryReceipt"


ADJUST_INVENTORY_FIELD = "adjustInventory"


ADJUST_COUNCIL_FIELD = "adjustCouncilOnOrder"


INVENTORY_POSITIONS_FIELD = "inventoryPositions"


INVENTORY_MOVEMENTS_FIELD = "inventoryMovements"


ISSUE_STOCK_FIELD = "issueStockToScout"


RETURN_STOCK_FIELD = "returnStockFromScout"


SCOUT_CUSTODY_FIELD = "scoutCustodyBalances"


FULFILL_LINE_FIELD = "fulfillIndividualOrderLine"


REVERSE_FULFILLMENT_FIELD = "reverseIndividualOrderFulfillment"


ORDER_FULFILLMENTS_FIELD = "orderFulfillments"


UNIT_SCOUT_ORDERS_FIELD = "unitScoutCampaignOrders"


# Wave 7.1 — the raw Order-line reporting reads (§2.5.1, §2.5.2).
UNIT_CAMPAIGN_ORDER_LINES_FIELD = "unitCampaignOrderLines"


SCOUT_CAMPAIGN_ORDER_LINES_FIELD = "scoutCampaignOrderLines"


# The filter set that pins an ``inventoryMovements`` cursor to the read it came from.
# Order matters: the token is what makes a cursor from one filtered page unusable on
# another filter combination.
_MOVEMENT_FILTER_ORDER: tuple[str, ...] = (
    "productId",
    "movementType",
    "showAndSellId",
    "profileId",
    "startAt",
    "endAt",
)


def _campaign_for_inventory_write(payload: Mapping[str, Any], caller_id: str) -> Dict[str, Any]:
    """Load the addressed Unit Campaign and require admin of its Unit.

    Tenancy comes from the campaign's own ``unitId``, never from a Unit id in the
    request: a campaign id is not an access path, and this is the same rule the
    campaign-scoped reads use (§1.5.6, AUTH-U).
    """
    unit_campaign_id = _resource_id(payload, "unitCampaignId")
    campaign: Dict[str, Any] = dict(unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id))
    unit_auth.require_unit_admin(caller_id, str(campaign["unitId"]))
    return campaign


def _balance_quantity(existing: Optional[Mapping[str, Any]], attribute: str) -> int:
    """One quantity on the read balance, or zero for a product with no balance row."""
    if existing is None:
        return 0
    return _number(existing.get(attribute, 0))


def _require_balance_floor(existing: Optional[Mapping[str, Any]], delta: int) -> None:
    """Refuse an adjustment whose result breaks §4.1 before anything is staged.

    The same floor rides the write condition, so this is not the race guard — the
    condition is. What the pre-check buys is the right verdict for a request that was
    impossible the moment it arrived: ``INVALID_INPUT`` the caller can act on, rather
    than ``CONFLICT``, which tells them to re-read something that never changed.
    """
    physical = _balance_quantity(existing, inventory_models.KERNEL_PHYSICAL_QTY)
    reserved = _balance_quantity(existing, inventory_models.SOLD_IN_POSSESSION_QTY)
    if physical + delta < 0:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "quantityDelta would leave fewer Kernels in physical stock than this campaign holds",
        )
    if physical + delta < reserved:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"quantityDelta would take physical stock below the {reserved} Kernels already reserved for We Owe",
        )


def _require_council_floor(existing: Optional[Mapping[str, Any]], delta: int) -> None:
    """Refuse an on-order adjustment that would drive the separate balance negative."""
    if _balance_quantity(existing, inventory_models.COUNCIL_ON_ORDER_QTY) + delta < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "quantityDelta would leave Council-on-order below zero")


def _stage_balance_change(
    plan: Any,
    unit_campaign_id: str,
    product_id: str,
    existing: Optional[Mapping[str, Any]],
    *,
    kernel_physical_delta: int,
    council_on_order_delta: int,
    occurred_at: str,
) -> int:
    """Stage the one balance write this mutation makes, and report the version it produces.

    A DynamoDB transaction may not address the same item twice, so a delta cannot
    ride a read-then-increment pair; the write is chosen from the read this request
    already took. Two shapes:

    - no row yet — a conditional ``Put`` of the post-delta balance. The
      ``attribute_not_exists`` guard is what makes two concurrent first receipts of one
      product cancel one another instead of each starting from zero, and because the
      pre-check rejected a delta that would take zero below itself, the row this
      creates is legal by construction.
    - a row exists — a version-guarded increment carrying the §4.1 floors in its
      condition, so a writer whose read went stale loses the whole transaction rather
      than driving physical stock under what We Owe already reserved.
    """
    if existing is None:
        item = inventory_models.build_inventory_balance_item(
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            kernel_physical_qty=kernel_physical_delta,
            council_on_order_qty=council_on_order_delta,
            now_iso=occurred_at,
        )
        plan.add(*inventory_models.put_inventory_balance_action(item))
        return 1
    current_version = _number(existing[inventory_models.VERSION_ATTRIBUTE])
    plan.add(
        *inventory_models.inventory_balance_delta_action(
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            existing=existing,
            expected_version=current_version,
            kernel_physical_delta=kernel_physical_delta,
            council_on_order_delta=council_on_order_delta,
            now_iso=occurred_at,
        )
    )
    return current_version + 1


def _position_sections(unit_campaign_id: str, product_id: str) -> Dict[str, List[Dict[str, Any]]]:
    """The balance, allocation, and custody rows behind one product, read consistently."""
    return dict(inventory_models.inventory_position_rows(unit_campaign_id, product_id))


def _balance_payload(balance: Mapping[str, Any]) -> Dict[str, Any]:
    """Project a stored ``InventoryBalance`` row onto the SDL fields (§5.7)."""
    return {
        "unitCampaignId": str(balance["unitCampaignId"]),
        "productId": str(balance["productId"]),
        "kernelPhysicalQty": _number(balance[inventory_models.KERNEL_PHYSICAL_QTY]),
        "soldInPossessionQty": _number(balance[inventory_models.SOLD_IN_POSSESSION_QTY]),
        "councilOnOrderQty": _number(balance[inventory_models.COUNCIL_ON_ORDER_QTY]),
        "version": _number(balance[inventory_models.VERSION_ATTRIBUTE]),
        "createdAt": str(balance["createdAt"]),
        "updatedAt": str(balance["updatedAt"]),
    }


def _zero_position(unit_campaign_id: str, product_id: str) -> Dict[str, Any]:
    """The balance half of a position that has no row yet.

    A catalog product with nothing received is a real state of a campaign's stock, so
    it answers with zeros at version 0 rather than as missing: version 0 says no row
    exists behind the number.
    """
    return {
        "unitCampaignId": unit_campaign_id,
        "productId": product_id,
        "kernelPhysicalQty": 0,
        "soldInPossessionQty": 0,
        "councilOnOrderQty": 0,
        "version": 0,
        "createdAt": None,
        "updatedAt": None,
    }


def _position_payload(
    unit_campaign_id: str,
    product_id: str,
    sections: Optional[Mapping[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """One product's position: its stored balance plus the §7 quantities derived from the rows.

    The derived quantities are computed from the allocation and custody rows on every
    read, never from a stored copy, so a page cannot show a number some earlier write
    forgot to update.
    """
    buckets = sections if sections is not None else _position_sections(unit_campaign_id, product_id)
    balance = buckets["balance"][0] if buckets["balance"] else None
    derived = inventory_models.derived_inventory_quantities(balance, buckets["allocations"], buckets["custody"])
    stored = _balance_payload(balance) if balance is not None else _zero_position(unit_campaign_id, product_id)
    return {**stored, **derived}


def _written_position(unit_campaign_id: str, product_id: str) -> Dict[str, Any]:
    """Rebuild a position this handler just wrote; a missing row is an internal fault."""
    if not _position_sections(unit_campaign_id, product_id)["balance"]:
        raise AppError(ErrorCode.INTERNAL_ERROR, "updated inventory balance could not be loaded")
    return _position_payload(unit_campaign_id, product_id)


def _movement_payload(movement: Mapping[str, Any]) -> Dict[str, Any]:
    """Project an append-only ``InventoryMovement`` row onto the SDL fields (§5.8)."""
    version = movement.get(inventory_models.INVENTORY_VERSION_ATTRIBUTE)
    return {
        "movementId": str(movement[inventory_models.MOVEMENT_ID_ATTRIBUTE]),
        "unitCampaignId": str(movement[inventory_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        "productId": str(movement[inventory_models.PRODUCT_ID_ATTRIBUTE]),
        "movementType": str(movement[inventory_models.MOVEMENT_TYPE_ATTRIBUTE]),
        "kernelPhysicalDelta": _number(movement.get(inventory_models.KERNEL_PHYSICAL_DELTA, 0)),
        "soldPossessionDelta": _number(movement.get(inventory_models.SOLD_POSSESSION_DELTA, 0)),
        "withScoutDelta": _number(movement.get(inventory_models.WITH_SCOUT_DELTA, 0)),
        "assignedDelta": _number(movement.get(inventory_models.ASSIGNED_DELTA, 0)),
        "councilOnOrderDelta": _number(movement.get(inventory_models.COUNCIL_ON_ORDER_DELTA, 0)),
        "profileId": movement.get(inventory_models.PROFILE_ID_ATTRIBUTE),
        "showAndSellId": movement.get(inventory_models.SHOW_AND_SELL_ID_ATTRIBUTE),
        "saleId": movement.get(inventory_models.SALE_ID_ATTRIBUTE),
        "orderId": movement.get(inventory_models.ORDER_ID_ATTRIBUTE),
        "weOweId": movement.get(inventory_models.WE_OWE_ID_ATTRIBUTE),
        "fulfillmentId": movement.get(inventory_models.FULFILLMENT_ID_ATTRIBUTE),
        "finalizationId": movement.get(inventory_models.FINALIZATION_ID_ATTRIBUTE),
        "reason": movement.get(inventory_models.REASON_ATTRIBUTE),
        "actorAccountId": str(movement[inventory_models.ACTOR_ACCOUNT_ID_ATTRIBUTE]),
        "occurredAt": str(movement[inventory_models.OCCURRED_AT_ATTRIBUTE]),
        "inventoryVersion": None if version is None else _number(version),
        "idempotencyKey": str(movement[inventory_models.IDEMPOTENCY_KEY_ATTRIBUTE]),
    }


def _apply_balance_change(
    payload: Mapping[str, Any],
    campaign: Mapping[str, Any],
    *,
    caller_id: str,
    field: str,
    movement_type: str,
    product_id: str,
    kernel_physical_delta: int,
    council_on_order_delta: int,
    reason: Optional[str],
    occurred_at: str,
) -> Dict[str, Any]:
    """Commit one balance change, its movement, and its marker in one transaction.

    The three Stage 2 balance writes differ only in which quantity moves, whether the
    product has to be in the catalog, and whether a reason is mandatory. Everything
    else is the same contract and lives here once: current authorization ahead of the
    replay (a revoked admin gets the denial, not a replayed answer), the replay ahead
    of the floor check (a completed retry must not collide with the version its own
    first attempt wrote, and a retry of a rejected request is still rejected), the
    marker staged first in the plan, and one conditional balance write paired with one
    appended movement (§8.4, §8.9).

    The movement's ``inventoryVersion`` is the version the balance write produces. The
    version guard inside that write is what makes the statement true: a writer whose
    read went stale cancels the whole plan, so no movement is ever recorded against a
    balance this request did not change.
    """
    log = get_logger(__name__)
    unit_campaign_id = str(campaign["unitCampaignId"])
    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = _inventory_marker(caller_id=caller_id, operation=field, scope=unit_campaign_id, idempotency_key=key)
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        field,
        lambda stored: _written_position(unit_campaign_id, str(stored)),
    )
    if replayed is not None:
        return replayed

    existing = inventory_models.read_inventory_balance(unit_campaign_id, product_id)
    if kernel_physical_delta:
        _require_balance_floor(existing, kernel_physical_delta)
    if council_on_order_delta:
        _require_council_floor(existing, council_on_order_delta)

    movement_id = str(inventory_models.new_inventory_movement_id())
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=product_id)
    version = _stage_balance_change(
        plan,
        unit_campaign_id,
        product_id,
        existing,
        kernel_physical_delta=kernel_physical_delta,
        council_on_order_delta=council_on_order_delta,
        occurred_at=occurred_at,
    )
    plan.add(
        *inventory_models.put_inventory_movement_action(
            inventory_models.build_inventory_movement_item(
                movement_id=movement_id,
                unit_campaign_id=unit_campaign_id,
                product_id=product_id,
                movement_type=movement_type,
                actor_account_id=caller_id,
                occurred_at=occurred_at,
                idempotency_key=key,
                kernel_physical_delta=kernel_physical_delta,
                council_on_order_delta=council_on_order_delta,
                reason=reason,
                inventory_version=version,
            )
        )
    )
    build_result = _once(lambda: _written_position(unit_campaign_id, product_id))
    runner.execute(
        keys,
        plan,
        operation=field,
        fingerprint=fingerprint,
        result_id=product_id,
        load_result=lambda stored: _written_position(unit_campaign_id, str(stored)),
        result_payload=build_result,
    )
    log.info(
        "Inventory balance changed",
        unit_campaign_id=unit_campaign_id,
        product_id=product_id,
        movement_type=movement_type,
        movement_id=movement_id,
        version=version,
        caller_id=caller_id,
    )
    return build_result()


def _record_receipt(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Receive stock into one product's physical balance.

    A receipt moves ``kernelPhysicalQty`` and nothing else: it creates no Order, no
    payment, no credit, and no We Owe obligation, which is what keeps the stock count
    the admin enters separate from the money a Show & Sell settles (§2.2.1). The
    product must be in the campaign's catalog; ``occurredAt`` is the business moment
    the stock arrived, which the admin may backdate because the audit trail records
    what happened rather than what the terminal saw.
    """
    payload = _require_input(event)
    campaign = _campaign_for_inventory_write(payload, caller_id)
    product_id = inventory_models.normalize_inventory_id(payload.get("productId"), "productId")
    quantity = inventory_models.normalize_quantity(payload.get("quantity"), "quantity", minimum=1)
    occurred_at = inventory_models.normalize_moment(payload.get("occurredAt") or utc_now_iso(), "occurredAt")
    _require_catalog_product(campaign, product_id)
    return _apply_balance_change(
        payload,
        campaign,
        caller_id=caller_id,
        field=RECORD_RECEIPT_FIELD,
        movement_type=inventory_models.RECEIPT,
        product_id=product_id,
        kernel_physical_delta=quantity,
        council_on_order_delta=0,
        reason=None,
        occurred_at=occurred_at,
    )


def _adjust_inventory(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Move physical stock by a signed amount, with a mandatory reason.

    The reason is not decoration: an adjustment is the one path that changes stock
    with no Order and no event behind it, so the audit row has to say why — a counted
    miscount, damage, a gift, a trade. A trade or gift still adjusts only stock here:
    taking payment for it is a different operation with its own record, and an
    adjustment that also moved money would make the two balances impossible to
    reconcile against each other (INV-M-02-02).
    """
    payload = _require_input(event)
    campaign = _campaign_for_inventory_write(payload, caller_id)
    product_id = inventory_models.normalize_inventory_id(payload.get("productId"), "productId")
    delta = inventory_models.normalize_signed_delta(payload.get("quantityDelta"), "quantityDelta", nonzero=True)
    reason = inventory_models.normalize_reason(payload.get("reason"), "reason", required=True)
    occurred_at = inventory_models.normalize_moment(payload.get("occurredAt") or utc_now_iso(), "occurredAt")
    return _apply_balance_change(
        payload,
        campaign,
        caller_id=caller_id,
        field=ADJUST_INVENTORY_FIELD,
        movement_type=inventory_models.STOCK_ADJUSTMENT,
        product_id=product_id,
        kernel_physical_delta=delta,
        council_on_order_delta=0,
        reason=reason,
        occurred_at=occurred_at,
    )


def _adjust_council(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Move the separate Council-on-order balance and nothing else.

    Council-on-order is expected supply the Council has promised to bring: it is
    counted beside the campaign's Kernels, never inside them, so this write touches
    ``councilOnOrderQty`` alone and leaves physical, sellable, assigned, custody, and
    We Owe demand exactly as they were. It is deliberately not derived from the
    campaign's Council Needs — a need is a request, an on-order is a promise, and
    auto-subtracting one from the other would make both unreadable (§4.1).
    """
    payload = _require_input(event)
    campaign = _campaign_for_inventory_write(payload, caller_id)
    product_id = inventory_models.normalize_inventory_id(payload.get("productId"), "productId")
    delta = inventory_models.normalize_signed_delta(payload.get("quantityDelta"), "quantityDelta", nonzero=True)
    reason = inventory_models.normalize_reason(payload.get("reason"), "reason", required=False)
    occurred_at = inventory_models.normalize_moment(payload.get("occurredAt") or utc_now_iso(), "occurredAt")
    return _apply_balance_change(
        payload,
        campaign,
        caller_id=caller_id,
        field=ADJUST_COUNCIL_FIELD,
        movement_type=inventory_models.COUNCIL_ON_ORDER_ADJUST,
        product_id=product_id,
        kernel_physical_delta=0,
        council_on_order_delta=delta,
        reason=reason,
        occurred_at=occurred_at,
    )


def _inventory_positions(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """What a campaign holds per product, with the derived quantities computed server-side.

    An explicit ``productIds`` list answers in the order the caller asked, and answers
    a product with no balance row at zero — the admin screen has to show the catalog
    product that nothing has been received for. Without a list, the products the
    campaign has inventory rows for come back in sort-key order.
    """
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    product_ids = inventory_models.normalize_product_ids(_optional_argument(event, "productIds"))
    sections = inventory_models.campaign_product_sections(unit_campaign_id, product_ids or None)
    if product_ids:
        positions = [_position_payload(unit_campaign_id, pid, sections[pid]) for pid in product_ids]
    else:
        positions = [_position_payload(unit_campaign_id, pid, bucket) for pid, bucket in sections.items()]
    scope = f"{INVENTORY_POSITIONS_FIELD}#{unit_campaign_id}#{','.join(product_ids) if product_ids else 'ALL'}"
    return dict(paginate_page(positions, scope, _page_argument(event)))


def _movement_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    """The validated ``inventoryMovements`` filter set, with the date range split open."""
    start_at, end_at = inventory_models.normalize_date_range(_optional_argument(event, "dateRange"))
    values: Dict[str, Any] = {"startAt": start_at, "endAt": end_at}
    for name in ("productId", "showAndSellId", "profileId"):
        raw = _optional_argument(event, name)
        values[name] = None if raw is None else inventory_models.normalize_inventory_id(raw, name)
    raw_type = _optional_argument(event, "movementType")
    values["movementType"] = None if raw_type is None else inventory_models.normalize_movement_type(raw_type)
    return values


def _inventory_movements(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One campaign's movement history, newest first, with §5.8 filters.

    Every filter is part of the cursor scope, so a cursor from a product-filtered page
    cannot walk an unfiltered history: the caller would receive rows they never asked
    for, and the page boundary would misreport what the filter selected (PAGE-01).
    The read returns rows in business-time order and this reverses them, because an
    audit screen opens at the most recent change (§5.1 ``newest first``).
    """
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _movement_filters(event)
    rows = inventory_models.list_inventory_movements(
        unit_campaign_id,
        product_id=filters["productId"],
        movement_type=filters["movementType"],
        show_and_sell_id=filters["showAndSellId"],
        profile_id=filters["profileId"],
        start_at=filters["startAt"],
        end_at=filters["endAt"],
    )
    items = [_movement_payload(row) for row in reversed(rows)]
    token = "#".join("" if filters[name] is None else str(filters[name]) for name in _MOVEMENT_FILTER_ORDER)
    return dict(paginate_page(items, f"{INVENTORY_MOVEMENTS_FIELD}#{unit_campaign_id}#{token}", _page_argument(event)))


def _custody_payload(custody: Mapping[str, Any]) -> Dict[str, Any]:
    """Project a stored ``ScoutCustodyBalance`` row onto the SDL fields (§5.9).

    The projection carries no actor or account field: the same shape answers the
    admin board and the Scout's own read, and a participant-facing custody list that
    named which admin issued the stock would be a leak the §2.3.3 contract refuses
    (INV-Q-05-01).
    """
    return {
        "unitCampaignId": str(custody[inventory_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        "productId": str(custody[inventory_models.PRODUCT_ID_ATTRIBUTE]),
        "profileId": str(custody[inventory_models.PROFILE_ID_ATTRIBUTE]),
        "campaignId": str(custody[inventory_models.CAMPAIGN_ID_ATTRIBUTE]),
        "withScoutQty": _number(custody.get(inventory_models.WITH_SCOUT_QTY, 0)),
        "version": _number(custody[inventory_models.VERSION_ATTRIBUTE]),
        "createdAt": str(custody[inventory_models.CREATED_AT_ATTRIBUTE]),
        "updatedAt": str(custody[inventory_models.UPDATED_AT_ATTRIBUTE]),
    }


def _custody_row_for_profile(custody_rows: List[Dict[str, Any]], profile_id: str) -> Optional[Dict[str, Any]]:
    """The one custody row of this product that belongs to ``profile_id``."""
    for row in custody_rows:
        if str(row[inventory_models.PROFILE_ID_ATTRIBUTE]) == profile_id:
            return row
    return None


def _issued_roster_identity(unit_campaign_id: str, campaign_id: str, profile_id: str) -> Dict[str, Any]:
    """The roster row an issue requires: this Scout, ACTIVE, and this Campaign.

    §2.3.1 makes the roster the eligibility gate, and the row is read consistently
    because the write that follows is decided by it. Three refusals, each naming
    what the caller has to fix:

    - no row — this Scout has never joined, so there is no identity to issue to
      (``NOT_FOUND``: there is nothing here to act on);
    - ``REMOVED`` — the Scout left the roster, and issuing more stock to a Scout who
      is no longer selling strands it (spec AC-47 keeps their existing custody
      intact; it does not invite more);
    - a different ``campaignId`` — the roster names one Scout Campaign per Scout, so
      a request naming another is not the same Scout (§2.3.1 "exact Campaign/Profile
      identity", CAMP-M-03's identity rule on the write side).
    """
    membership: Dict[str, Any] | None = unit_campaign_models.read_membership(unit_campaign_id, profile_id)
    if membership is None:
        raise AppError(ErrorCode.NOT_FOUND, "This Scout is not on this campaign's roster")
    if str(membership["status"]) != unit_campaign_models.MEMBERSHIP_STATUS_ACTIVE:
        raise AppError(ErrorCode.CONFLICT, "This Scout's roster entry is REMOVED; rejoin before stock is issued")
    if str(membership["campaignId"]) != campaign_id:
        raise AppError(ErrorCode.CONFLICT, "This Scout's roster entry belongs to a different Scout Campaign")
    return membership


def _require_unassigned_stock(
    balance: Optional[Mapping[str, Any]], allocations: List[Dict[str, Any]], quantity: int
) -> None:
    """Refuse an issue that would take stock an open Show & Sell already promises.

    CUST-01 lets a Kernel issue only *available unassigned* stock: the quantity a
    campaign holds that is neither reserved for We Owe nor still claimed by an OPEN
    allocation. Checking ``kernelPhysicalQty`` alone would let a Kernel hand a Scout
    the Kernels tomorrow's event is holding, and the event would arrive short with no
    row anywhere saying why.

    Like the adjustment floor in :func:`_require_balance_floor`, this pre-check buys
    the actionable verdict, not the race guard: the balance's version pin plus its
    ``kernelPhysicalQty >= quantity`` condition are what cancel the loser of a race
    for the last Kernel, and every allocation write bumps that same version (§3.2.3).
    """
    unassigned = inventory_models.unassigned_kernel_qty(balance, allocations)
    if quantity > unassigned:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"quantity exceeds the {unassigned} unassigned Kernels this campaign holds for that product",
        )


def _stage_custody_change(
    plan: Any,
    unit_campaign_id: str,
    product_id: str,
    profile_id: str,
    campaign_id: str,
    existing: Optional[Mapping[str, Any]],
    *,
    with_scout_delta: int,
    occurred_at: str,
) -> int:
    """Stage this request's custody write and report the version it produces.

    The same two shapes as the balance half (§8.4): a conditional ``Put`` when this
    Scout holds none of this product yet, and a version-guarded increment with the
    ``withScoutQty >= 0`` floor in its condition afterwards. ``campaignId`` is written
    only on the create path — it is part of the custody's identity (§5.9 "the Scout
    Campaign used for individual sales"), so a later issue to a re-joined Scout does
    not silently re-point stock the Scout already holds at a different Campaign.
    """
    if existing is None:
        item = inventory_models.build_scout_custody_balance_item(
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            profile_id=profile_id,
            campaign_id=campaign_id,
            with_scout_qty=with_scout_delta,
            now_iso=occurred_at,
        )
        plan.add(*inventory_models.put_scout_custody_action(item))
        return 1
    current_version = _number(existing[inventory_models.VERSION_ATTRIBUTE])
    plan.add(
        *inventory_models.scout_custody_delta_action(
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            profile_id=profile_id,
            existing=existing,
            expected_version=current_version,
            with_scout_delta=with_scout_delta,
            now_iso=occurred_at,
        )
    )
    return current_version + 1


def _custody_position_and_balance(unit_campaign_id: str, product_id: str, profile_id: str) -> Dict[str, Any]:
    """What one issue produced: the product's position and that Scout's custody."""
    custody = inventory_models.read_scout_custody(unit_campaign_id, product_id, profile_id)
    return {
        "inventoryPosition": _written_position(unit_campaign_id, product_id),
        "custodyBalance": _custody_payload(_loaded_or_internal(custody, "updated custody balance could not be loaded")),
    }


def _custody_identity_payload(unit_campaign_id: str, profile_id: str) -> Dict[str, Any]:
    """Every product one Scout holds in one campaign: positions plus custody balances.

    This is the recovery answer for a ``returnStockFromScout`` whose marker lost its
    payload back-fill (§8.9). It is derivable from the custody rows alone because a
    return never deletes a custody row — it drives ``withScoutQty`` to zero and leaves
    the version history — so the products a committed return touched are exactly the
    products still carrying a row for this Scout.
    """
    rows = inventory_models.campaign_custody_rows(unit_campaign_id, profile_id=profile_id)
    return {
        "inventoryPositions": [
            _position_payload(unit_campaign_id, str(row[inventory_models.PRODUCT_ID_ATTRIBUTE])) for row in rows
        ],
        "custodyBalances": [_custody_payload(row) for row in rows],
    }


def _write_custody_movements(
    plan: Any,
    unit_campaign_id: str,
    *,
    movement_type: str,
    profile_id: str,
    occurred_at: str,
    idempotency_key: str,
    caller_id: str,
    movements: List[tuple[str, int, int, int]],
) -> None:
    """Append one movement per product a custody write moved (§5.8).

    ``movements`` is ``(productId, kernelPhysicalDelta, withScoutDelta, balanceVersion)``
    in the request's own order, so the audit trail and the returned lists read the way
    the caller sent them. Two things the row must get right: the ``profileId``, because
    a custody movement that does not say whose trunk the stock went into cannot be
    traced to anything, and the ``inventoryVersion`` of the balance this same
    transaction wrote, because that is how an audit reader lines the movement up
    against the aggregate it produced.
    """
    for product_id, kernel_delta, scout_delta, balance_version in movements:
        plan.add(
            *inventory_models.put_inventory_movement_action(
                inventory_models.build_inventory_movement_item(
                    movement_id=str(inventory_models.new_inventory_movement_id()),
                    unit_campaign_id=unit_campaign_id,
                    product_id=product_id,
                    movement_type=movement_type,
                    actor_account_id=caller_id,
                    occurred_at=occurred_at,
                    idempotency_key=idempotency_key,
                    kernel_physical_delta=kernel_delta,
                    with_scout_delta=scout_delta,
                    profile_id=profile_id,
                    inventory_version=balance_version,
                )
            )
        )


def _issue_stock(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Move unassigned Kernel stock into one Scout's custody.

    Four rows, one transaction: the idempotency marker, the product's balance down,
    the Scout's custody up, and one ``SCOUT_ISSUE`` movement. That pairing is the
    whole point of CUST-01 — total unit-owned stock does not change, so a balance
    that moved without its custody row (or the reverse) is stock that left the
    campaign through a door nothing recorded. The result is both halves of the move:
    the product's position and the custody balance.

    Nothing here sells anything: no Order, no sale, no We Owe, no credit (AC-03).
    Issuing is a delivery of stock, and the money only ever follows a sale.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    campaign = _campaign_for_inventory_write(payload, caller_id)
    unit_campaign_id = str(campaign["unitCampaignId"])
    campaign_id = inventory_models.normalize_inventory_id(payload.get("campaignId"), "campaignId")
    profile_id = inventory_models.normalize_inventory_id(payload.get("profileId"), "profileId")
    product_id = inventory_models.normalize_inventory_id(payload.get("productId"), "productId")
    quantity = inventory_models.normalize_quantity(payload.get("quantity"), "quantity", minimum=1)
    occurred_at = inventory_models.normalize_moment(payload.get("occurredAt") or utc_now_iso(), "occurredAt")

    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = _inventory_marker(
        caller_id=caller_id, operation=ISSUE_STOCK_FIELD, scope=unit_campaign_id, idempotency_key=key
    )
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        ISSUE_STOCK_FIELD,
        lambda _stored: _custody_position_and_balance(unit_campaign_id, product_id, profile_id),
    )
    if replayed is not None:
        return replayed

    _issued_roster_identity(unit_campaign_id, campaign_id, profile_id)
    sections = _position_sections(unit_campaign_id, product_id)
    balance = sections["balance"][0] if sections["balance"] else None
    custody = _custody_row_for_profile(sections["custody"], profile_id)
    if custody is not None and str(custody[inventory_models.CAMPAIGN_ID_ATTRIBUTE]) != campaign_id:
        raise AppError(ErrorCode.CONFLICT, "This Scout's custody of that product belongs to a different Scout Campaign")
    _require_unassigned_stock(balance, sections["allocations"], quantity)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=product_id)
    version = _stage_balance_change(
        plan,
        unit_campaign_id,
        product_id,
        balance,
        kernel_physical_delta=-quantity,
        council_on_order_delta=0,
        occurred_at=occurred_at,
    )
    _stage_custody_change(
        plan,
        unit_campaign_id,
        product_id,
        profile_id,
        campaign_id,
        custody,
        with_scout_delta=quantity,
        occurred_at=occurred_at,
    )
    _write_custody_movements(
        plan,
        unit_campaign_id,
        movement_type=inventory_models.SCOUT_ISSUE,
        profile_id=profile_id,
        occurred_at=occurred_at,
        idempotency_key=key,
        caller_id=caller_id,
        movements=[(product_id, -quantity, quantity, version)],
    )
    build_result = _once(lambda: _custody_position_and_balance(unit_campaign_id, product_id, profile_id))
    runner.execute(
        keys,
        plan,
        operation=ISSUE_STOCK_FIELD,
        fingerprint=fingerprint,
        result_id=product_id,
        load_result=lambda _stored: _custody_position_and_balance(unit_campaign_id, product_id, profile_id),
        result_payload=build_result,
    )
    log.info(
        "Stock issued to Scout",
        unit_campaign_id=unit_campaign_id,
        product_id=product_id,
        profile_id=profile_id,
        quantity=quantity,
        balance_version=version,
        caller_id=caller_id,
    )
    return build_result()


def _returned_custody(
    unit_campaign_id: str, campaign_id: str, profile_id: str, items: List[tuple[str, int]]
) -> List[Dict[str, Any]]:
    """Read and check every custody row a return touches, before any of it is staged.

    §2.3.2 refuses an over-return "before writing", and the whole batch shares one
    verdict: returning four of a product the Scout holds three of fails the batch, and
    the three of the other product is not partially returned (INV-M-05-02). So every
    row is read and checked here first; only a batch that survives comes back, and the
    caller stages it without reading again.

    The custody row, not the roster, carries the identity for a return. A Scout can be
    removed from the roster, or the whole campaign deactivated, and still be holding
    Kernels (AC-47 keeps that custody standing); refusing the return then would strand
    the stock with no path back, which is the opposite of CUST-06. So the checks are
    that the custody exists, and that the ``campaignId`` the caller named is the one
    the custody row itself records.
    """
    rows: List[Dict[str, Any]] = []
    for product_id, quantity in items:
        custody = inventory_models.read_scout_custody(unit_campaign_id, product_id, profile_id)
        if custody is None:
            raise AppError(ErrorCode.INVALID_INPUT, "That Scout holds none of that product to return")
        if str(custody[inventory_models.CAMPAIGN_ID_ATTRIBUTE]) != campaign_id:
            raise AppError(ErrorCode.CONFLICT, "That custody belongs to a different Scout Campaign")
        held = _number(custody.get(inventory_models.WITH_SCOUT_QTY, 0))
        if quantity > held:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"quantity exceeds the {held} Kernels that Scout holds of that product",
            )
        rows.append({"productId": product_id, "quantity": quantity, "custody": custody})
    return rows


def _returned_positions(unit_campaign_id: str, profile_id: str, planned: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The batch's answer: each returned product's position and custody, in request order."""
    positions: List[Dict[str, Any]] = []
    balances: List[Dict[str, Any]] = []
    for entry in planned:
        product_id = str(entry["productId"])
        positions.append(_written_position(unit_campaign_id, product_id))
        custody = inventory_models.read_scout_custody(unit_campaign_id, product_id, profile_id)
        balances.append(_custody_payload(_loaded_or_internal(custody, "returned custody balance could not be loaded")))
    return {"inventoryPositions": positions, "custodyBalances": balances}


def _return_stock(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Take a Scout's unsold custody back into Kernel stock, one atomic batch.

    The batch is what "one click" means operationally: a Kernel standing at a Scout's
    door with two of X and three of Y must not end up with the X returned and the Y
    lost because a second request failed. Every product's balance up, custody down, and
    ``SCOUT_RETURN`` movement ride the same ``TransactWriteItems`` as the marker, so
    INV-M-05-01's "both updated balances in one atomic result" and INV-M-05-02's
    whole-batch refusal are the same mechanism (§8.4).

    The 90-action budget is enforced by ``WritePlan`` while the plan is staged: the
    91st action raises before a single DynamoDB call is made, which is INV-M-05-03's
    "fails before writing", and the caller splits the return into batches that each
    fit. Counting it here as well would put the same budget in two places and let them
    drift.
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    campaign = _campaign_for_inventory_write(payload, caller_id)
    unit_campaign_id = str(campaign["unitCampaignId"])
    campaign_id = inventory_models.normalize_inventory_id(payload.get("campaignId"), "campaignId")
    profile_id = inventory_models.normalize_inventory_id(payload.get("profileId"), "profileId")
    items = inventory_models.normalize_return_items(payload.get("items"))
    occurred_at = inventory_models.normalize_moment(payload.get("occurredAt") or utc_now_iso(), "occurredAt")

    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = _inventory_marker(
        caller_id=caller_id, operation=RETURN_STOCK_FIELD, scope=unit_campaign_id, idempotency_key=key
    )
    replayed = _replay(
        runner,
        keys,
        fingerprint,
        RETURN_STOCK_FIELD,
        lambda stored: _custody_identity_payload(unit_campaign_id, str(stored)),
    )
    if replayed is not None:
        return replayed

    membership = unit_campaign_models.read_membership(unit_campaign_id, profile_id)
    if membership is not None and str(membership["campaignId"]) != campaign_id:
        raise AppError(ErrorCode.CONFLICT, "This Scout's roster entry belongs to a different Scout Campaign")
    planned = _returned_custody(unit_campaign_id, campaign_id, profile_id, items)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=profile_id)
    movements: List[tuple[str, int, int, int]] = []
    for entry in planned:
        product_id = str(entry["productId"])
        quantity = int(entry["quantity"])
        existing = inventory_models.read_inventory_balance(unit_campaign_id, product_id)
        version = _stage_balance_change(
            plan,
            unit_campaign_id,
            product_id,
            existing,
            kernel_physical_delta=quantity,
            council_on_order_delta=0,
            occurred_at=occurred_at,
        )
        _stage_custody_change(
            plan,
            unit_campaign_id,
            product_id,
            profile_id,
            campaign_id,
            entry["custody"],
            with_scout_delta=-quantity,
            occurred_at=occurred_at,
        )
        movements.append((product_id, quantity, -quantity, version))
    _write_custody_movements(
        plan,
        unit_campaign_id,
        movement_type=inventory_models.SCOUT_RETURN,
        profile_id=profile_id,
        occurred_at=occurred_at,
        idempotency_key=key,
        caller_id=caller_id,
        movements=movements,
    )
    build_result = _once(lambda: _returned_positions(unit_campaign_id, profile_id, planned))
    runner.execute(
        keys,
        plan,
        operation=RETURN_STOCK_FIELD,
        fingerprint=fingerprint,
        result_id=profile_id,
        load_result=lambda stored: _custody_identity_payload(unit_campaign_id, str(stored)),
        result_payload=build_result,
    )
    log.info(
        "Scout custody returned",
        unit_campaign_id=unit_campaign_id,
        profile_id=profile_id,
        products=len(planned),
        actions=plan.action_count,
        caller_id=caller_id,
    )
    return build_result()


def _scout_custody_balances(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """What a campaign has out with its Scouts: per Scout, per product, and in total.

    CUST-02 requires both views, and the aggregate is computed over the filtered set
    rather than the current page: a board paging through forty custody rows still has
    to show the one number the Kernel acts on, and a total that changed with the page
    would be a second source of truth (RPT-09 keeps it separate from every stock-need
    calculation).
    """
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    raw_profile = _optional_argument(event, "profileId")
    raw_product = _optional_argument(event, "productId")
    profile_id = None if raw_profile is None else inventory_models.normalize_inventory_id(raw_profile, "profileId")
    product_id = None if raw_product is None else inventory_models.normalize_inventory_id(raw_product, "productId")
    rows = inventory_models.campaign_custody_rows(unit_campaign_id, profile_id=profile_id, product_id=product_id)
    page = dict(
        paginate_page(
            [_custody_payload(row) for row in rows],
            f"{SCOUT_CUSTODY_FIELD}#{unit_campaign_id}#{profile_id or 'ALL'}#{product_id or 'ALL'}",
            _page_argument(event),
        )
    )
    page["totalWithScoutQty"] = sum(_number(row.get(inventory_models.WITH_SCOUT_QTY, 0)) for row in rows)
    return page


def _order_fulfillment_marker(*, caller_id: str, operation: str, order_id: str, idempotency_key: str) -> Any:
    """Resolve this request's marker address on the order_fulfillments table.

    The marker lives on the table whose rows the mutation appends (§8.9), so one Order's
    fulfillment history and the record of the request that wrote it sit under one
    partition prefix. The resource scope is the Order, which is what every §2.4 mutation
    addresses — not the Unit Campaign, because an Order's originating scope is fixed at
    sale time while the campaign's current link is not.
    """
    return marker_keys(
        table_key="order_fulfillments",
        table_name=tables.order_fulfillments.table_name,
        actor_id=caller_id,
        operation=operation,
        scope=order_id,
        idempotency_key=idempotency_key,
    )


def _reload_order(key: Mapping[str, str]) -> Optional[Dict[str, Any]]:
    """The stored Order row one key pair addresses, or ``None``.

    The ``orders`` table is hash-keyed on ``campaignId``, and an Order id carries it —
    ``ORDER#<bare campaign id>#<suffix>``, minted and parsed by
    :mod:`src.utils.order_keys` — so the pair resolves to one strongly consistent
    ``GetItem`` on the base table. No index is involved, and that matters because an
    authorization decision follows this read: an eventually consistent GSI can still
    project a stale row, which is not a proof of anything (§8.4).

    Both callers hand over a pair they resolved rather than an id: an id that embeds no
    campaign is a malformed request, and answering that here would hide the difference
    between "you sent something this path cannot address" and "there is no such Order".
    """
    response = tables.orders.get_item(
        Key={"campaignId": key["campaignId"], "orderId": key["orderId"]},
        ConsistentRead=True,
    )
    item = response.get("Item")
    return dict(item) if item else None


def _order_key_or_refuse(order_id: str) -> Dict[str, str]:
    """The base-table key an Order id addresses, or the refusal when it addresses none.

    A legacy ``ORDER#<uuid>`` row embeds no campaign, and guessing one would let a
    fulfillment write against whichever row the guess happened to hit.
    """
    key = order_fulfillment_models.order_row_key(order_id)
    if key is None:
        raise AppError(ErrorCode.INVALID_INPUT, "orderId must carry its campaign: ORDER#<campaignId>#<suffix>")
    return {"campaignId": str(key["campaignId"]), "orderId": str(key["orderId"])}


def _order_for_fulfillment(order_id: str, caller_id: str) -> Dict[str, Any]:
    """The Order a §2.4 mutation acts on, with admin of its originating Unit required.

    Three refusals, each the answer the caller can act on:

    - an id that names no campaign is ``INVALID_INPUT``: the request itself is malformed,
      and picking a campaign would let the write land on whichever row the pick hit;
    - no row is ``NOT_FOUND``: there is nothing here to fulfill or reverse;
    - no ``unitId`` is ``FORBIDDEN``, not ``NOT_FOUND``. The Order exists and the caller
      may even own it, but §2.4 is a Unit surface and an independent sale has no Unit
      scope to administer — and API-FIX-05 keeps that scope immutable precisely so a
      later roster join cannot make this answer change.

    ``require_unit_admin`` then answers any caller without a grant on that Unit, so
    tenancy never comes from the request (AUTH-U).
    """
    order = _reload_order(_order_key_or_refuse(order_id))
    if order is None:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    unit_id = order.get(order_fulfillment_models.UNIT_ID_ATTRIBUTE)
    if not unit_id:
        raise AppError(
            ErrorCode.FORBIDDEN,
            "this Order has no originating Unit, so no Unit Admin may fulfill or reverse its lines",
        )
    unit_auth.require_unit_admin(caller_id, str(unit_id))
    return order


def _line_item_payload(line: Mapping[str, Any]) -> Dict[str, Any]:
    """One stored Order line on the SDL ``LineItem`` shape, §5.19's additions included.

    ``fulfilledQuantity`` absent reads as 0 and ``lineItemId`` absent reads as null, which
    is what §10.2 requires of a pre-Wave-3 row: every line answers with the same shape,
    and a legacy Order can be fulfilled without anything being backfilled first.
    """
    return {
        "productId": line.get("productId"),
        "productName": line.get("productName"),
        "quantity": _number(line.get("quantity", 0)),
        "pricePerUnit": float(line.get("pricePerUnit", 0)),
        "subtotal": float(line.get("subtotal", 0)),
        "lineItemId": line.get("lineItemId"),
        "fulfilledQuantity": _number(line.get("fulfilledQuantity", 0)),
    }


def _order_payload(order: Mapping[str, Any]) -> Dict[str, Any]:
    """A stored Order row on the SDL ``Order`` type, as a fulfillment result returns it.

    The row's own attributes with the storage keys dropped: an Order row is written by
    the ``createOrder``/``publicCreateOrder`` pipelines, so this handler returns what
    those owners stored rather than a second copy of the shape that could drift from
    them. ``fulfillments`` is deliberately absent — that field has its own resolver,
    which answers the participant-safe projection to every caller (§10.2) — and
    ``fulfillmentVersion`` absent reads as 0, the version every unfulfilled Order is at.
    """
    return {
        "orderId": order.get(order_fulfillment_models.ORDER_ID_ATTRIBUTE),
        "profileId": order.get(order_fulfillment_models.PROFILE_ID_ATTRIBUTE),
        "campaignId": order.get(order_fulfillment_models.CAMPAIGN_ID_ATTRIBUTE),
        "customerName": order.get("customerName"),
        "customerPhone": order.get("customerPhone"),
        "customerAddress": order.get("customerAddress"),
        "orderDate": order.get("orderDate"),
        "paymentMethod": order.get("paymentMethod"),
        "lineItems": [_line_item_payload(line) for line in order_fulfillment_models.order_line_items(order)],
        "totalAmount": float(order.get("totalAmount", 0)),
        "notes": order.get("notes"),
        "status": order.get("status"),
        "confirmedBy": order.get("confirmedBy"),
        "confirmedAt": order.get("confirmedAt"),
        "createdAt": order.get("createdAt"),
        "updatedAt": order.get("updatedAt"),
        "unitId": order.get(order_fulfillment_models.UNIT_ID_ATTRIBUTE),
        "unitCampaignId": order.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE),
        "fulfillmentVersion": _number(order.get(order_fulfillment_models.FULFILLMENT_VERSION_ATTRIBUTE, 0)),
    }


def _fulfillment_answer(order: Mapping[str, Any], record_field: str) -> Callable[[str], Dict[str, Any]]:
    """Build the answer one §2.4 mutation produced, from the rows it committed.

    One builder serves the fresh write and the replay of a completed request, and both
    read the stored rows instead of the values the request carried: the answer has to be
    what the transaction committed, and a replay that re-derived it from the caller's own
    payload would report an intent that a condition may have refused. ``record_field`` is
    ``fulfillment`` or ``reversal`` — the SDL names the two payloads apart, and which
    word the record sits under is the only difference between the answers.

    The builder is handed the row authorization already read, and re-reads the Order by
    that row's own stored key pair: the id the caller sent is the id the row carries
    (``orders`` is got by that exact pair), so no second parse of caller input sits
    between the check and the answer.

    ``inventoryPosition`` is present exactly when Kernel stock moved. A Scout-custody or
    external-Council change has no Kernel position to report, and answering with a
    position that did not change would read as though it had.
    """
    stored_order_id = str(order[order_fulfillment_models.ORDER_ID_ATTRIBUTE])
    key = {"campaignId": str(order[order_fulfillment_models.CAMPAIGN_ID_ATTRIBUTE]), "orderId": stored_order_id}

    def answer(fulfillment_id: str) -> Dict[str, Any]:
        row = order_fulfillment_models.find_fulfillment(stored_order_id, fulfillment_id)
        row = _loaded_or_internal(row, "the fulfillment record this request wrote could not be loaded")
        order_row = _loaded_or_internal(_reload_order(key), "the fulfilled Order could not be loaded")
        payload: Dict[str, Any] = {
            "order": _order_payload(order_row),
            record_field: order_fulfillment_models.fulfillment_payload(row),
        }
        if str(row[order_fulfillment_models.SOURCE_ATTRIBUTE]) == order_fulfillment_models.SOURCE_KERNEL_STOCK:
            payload["inventoryPosition"] = _written_position(
                str(row[order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
                str(row[order_fulfillment_models.PRODUCT_ID_ATTRIBUTE]),
            )
        return payload

    return answer


def _require_fulfillment_scope(row: Mapping[str, Any]) -> str:
    """The Unit Campaign whose stock a §2.4 mutation moves.

    §5.19 captures the Order's originating scope immutably at sale time, so the balance
    or custody the stock comes from is the one the Order names — never the one the caller
    happens to be looking at now, which a later join could have changed. Called only for
    a source that moves Unit stock: an external-Council change moves nothing and has no
    scope to resolve, so requiring one there would refuse a request that touches no row.
    """
    scope = row.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE)
    if not scope:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "this Order has no originating Unit Campaign, so Unit stock cannot be consumed for it",
        )
    return str(scope)


def _stage_fulfillment_movement(
    plan: Any,
    *,
    unit_campaign_id: str,
    product_id: str,
    movement_id: str,
    movement_type: str,
    caller_id: str,
    occurred_at: str,
    idempotency_key: str,
    order_id: str,
    fulfillment_id: str,
    kernel_physical_delta: int,
    with_scout_delta: int,
    profile_id: Optional[str],
    inventory_version: Optional[int],
) -> None:
    """Append the §5.8 movement one fulfillment or reversal caused.

    The row carries both links — ``orderId`` and ``fulfillmentId`` — because that is how
    an audit reader answers "which Kernels did this record move, against which record"
    without a join; the builder enforces the link rule per movement type, so a movement
    that lost a link cannot be written at all. ``profileId`` rides only the custody half:
    a custody movement has to say whose trunk the stock came out of, and Kernel stock has
    no Scout to name.

    ``inventoryVersion`` is the balance version this transaction produced, and it is
    ``None`` for a custody-only movement: no aggregate balance moved, and inventing a
    version for a row that did not change would put a number in the audit trail that
    nothing can check it against.
    """
    plan.add(
        *inventory_models.put_inventory_movement_action(
            inventory_models.build_inventory_movement_item(
                movement_id=movement_id,
                unit_campaign_id=unit_campaign_id,
                product_id=product_id,
                movement_type=movement_type,
                actor_account_id=caller_id,
                occurred_at=occurred_at,
                idempotency_key=idempotency_key,
                kernel_physical_delta=kernel_physical_delta,
                with_scout_delta=with_scout_delta,
                profile_id=profile_id,
                order_id=order_id,
                fulfillment_id=fulfillment_id,
                inventory_version=inventory_version,
            )
        )
    )


def _fulfill_line(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Fill part or all of one individual Order line from a Kernel-chosen source.

    The whole change is one ``TransactWriteItems``: the idempotency marker, the Order row
    (its line list with ``fulfilledQuantity`` moved, ``fulfillmentVersion`` incremented
    from the value the caller named, ``updatedAt``), and the append-only ``FULFILL``
    record — plus the balance delta and its ``INDIVIDUAL_FULFILL`` movement, but only for
    a ``KERNEL_STOCK`` source. That pairing is the point of AC-03/AC-05: stock that left
    a balance without a movement row, or a record that claims stock nothing moved, is a
    count no later report can reconcile (§8.5).

    The source is the Kernel's choice and it is honest by construction. ``KERNEL_STOCK``
    may only take *unassigned* stock, the same ceiling ``issueStockToScout`` applies
    (CUST-01): a Kernel standing at a door is not entitled to the Kernels tomorrow's Show
    & Sell is holding. ``EXTERNAL_COUNCIL`` records that the demand was met from outside
    the Unit's stock and writes no inventory row at all — including no balance row for a
    product the campaign has never received — while still incrementing the Order's
    ``fulfillmentVersion``, because §5.19 requires a version move for every fulfillment
    whether or not any inventory version moved. ``SCOUT_CUSTODY`` is refused here: that
    stock is consumed by the sale itself (§2.4.2), so it is not a choice the fulfillment
    screen gets to make twice.

    The version guard is what makes two Kernels filling one line from two screens safe.
    The pre-read of the line's unfulfilled quantity answers an impossible request with
    ``INVALID_INPUT`` the caller can act on; a request that was possible when it was read
    and is not now loses its condition and gets ``CONFLICT``, and nothing is written
    either way (VER-01).
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    order_id = _resource_id(payload, "orderId")
    line_item_id = _resource_id(payload, "lineItemId")
    quantity = inventory_models.normalize_quantity(payload.get("quantity"), "quantity", minimum=1)
    source = order_fulfillment_models.normalize_fulfillment_source(payload.get("source"))
    expected_version = _positive_int(payload, "expectedFulfillmentVersion", minimum=0)
    order = _order_for_fulfillment(order_id, caller_id)
    if source == order_fulfillment_models.SOURCE_SCOUT_CUSTODY:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "SCOUT_CUSTODY is consumed by the sale itself; a fulfillment takes KERNEL_STOCK or EXTERNAL_COUNCIL",
        )

    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = _order_fulfillment_marker(
        caller_id=caller_id, operation=FULFILL_LINE_FIELD, order_id=order_id, idempotency_key=key
    )
    load_answer = _fulfillment_answer(order, "fulfillment")
    replayed = _replay(runner, keys, fingerprint, FULFILL_LINE_FIELD, load_answer)
    if replayed is not None:
        return replayed

    violation = order_fulfillment_models.line_quantity_violations(order, line_item_id, quantity)
    if violation is not None:
        raise AppError(ErrorCode.INVALID_INPUT, violation)
    line = order_fulfillment_models.find_order_line(order, line_item_id)
    product_id = line.get(order_fulfillment_models.PRODUCT_ID_ATTRIBUTE)
    if not product_id:
        raise AppError(ErrorCode.INVALID_INPUT, "that line item carries no productId to fulfill")
    product_id = str(product_id)
    moves_kernel_stock = source == order_fulfillment_models.SOURCE_KERNEL_STOCK
    unit_campaign_id = _require_fulfillment_scope(order) if moves_kernel_stock else ""

    balance: Optional[Dict[str, Any]] = None
    if moves_kernel_stock:
        sections = _position_sections(unit_campaign_id, product_id)
        balance = sections["balance"][0] if sections["balance"] else None
        _require_unassigned_stock(balance, sections["allocations"], quantity)

    fulfillment_id = order_fulfillment_models.new_fulfillment_id()
    movement_id = str(inventory_models.new_inventory_movement_id()) if moves_kernel_stock else None
    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=fulfillment_id)
    plan.add(
        *order_fulfillment_models.order_fulfillment_update_action(
            order=order,
            line_items=order_fulfillment_models.apply_line_fulfillment(order, line_item_id, quantity),
            expected_version=expected_version,
            occurred_at=now_iso,
        )
    )
    plan.add(
        *order_fulfillment_models.put_fulfillment_action(
            order_fulfillment_models.build_fulfillment_item(
                fulfillment_id=fulfillment_id,
                order_id=order_id,
                campaign_id=str(order[order_fulfillment_models.CAMPAIGN_ID_ATTRIBUTE]),
                profile_id=str(order[order_fulfillment_models.PROFILE_ID_ATTRIBUTE]),
                unit_id=order.get(order_fulfillment_models.UNIT_ID_ATTRIBUTE),
                unit_campaign_id=order.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE),
                line_item_id=line_item_id,
                product_id=product_id,
                record_type=order_fulfillment_models.RECORD_TYPE_FULFILL,
                quantity=quantity,
                source=source,
                actor_account_id=caller_id,
                created_at=now_iso,
                inventory_movement_id=movement_id,
            )
        )
    )
    if moves_kernel_stock:
        version = _stage_balance_change(
            plan,
            unit_campaign_id,
            product_id,
            balance,
            kernel_physical_delta=-quantity,
            council_on_order_delta=0,
            occurred_at=now_iso,
        )
        _stage_fulfillment_movement(
            plan,
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            movement_id=str(movement_id),
            movement_type=inventory_models.INDIVIDUAL_FULFILL,
            caller_id=caller_id,
            occurred_at=now_iso,
            idempotency_key=key,
            order_id=order_id,
            fulfillment_id=fulfillment_id,
            kernel_physical_delta=-quantity,
            with_scout_delta=0,
            profile_id=None,
            inventory_version=version,
        )

    build_result = _once(lambda: load_answer(fulfillment_id))
    runner.execute(
        keys,
        plan,
        operation=FULFILL_LINE_FIELD,
        fingerprint=fingerprint,
        result_id=fulfillment_id,
        load_result=load_answer,
        result_payload=build_result,
    )
    log.info(
        "Individual Order line fulfilled",
        order_id=order_id,
        line_item_id=line_item_id,
        product_id=product_id,
        quantity=quantity,
        source=source,
        fulfillment_id=fulfillment_id,
        caller_id=caller_id,
    )
    return build_result()


def _stage_reversal_stock_effect(
    plan: Any,
    *,
    source: str,
    original: Mapping[str, Any],
    quantity: int,
    product_id: str,
    profile_id: str,
    campaign_id: str,
    movement_id: Optional[str],
    caller_id: str,
    occurred_at: str,
    idempotency_key: str,
    order_id: str,
    fulfillment_id: str,
) -> None:
    """Stage the stock half of a reversal: back to exactly where it came from.

    The source on the record being undone is the whole decision, and it is why this is
    one helper rather than a branch in the caller: AC-06 fails if a reversal restores a
    balance the fulfillment never drew from. ``KERNEL_STOCK`` goes back to the campaign
    balance with its version guard, ``SCOUT_CUSTODY`` goes back to that Scout's custody
    row and names the Profile it returned to, and ``EXTERNAL_COUNCIL`` writes no
    inventory row at all — nothing Unit-owned moved for it, so a balance row here would
    invent a stock history the fulfillment never had.

    ``inventoryVersion`` rides only the Kernel half. A custody movement has no aggregate
    version to point at, and a number nothing can check it against does not belong in an
    audit trail.
    """
    if source not in order_fulfillment_models.SOURCE_MOVES_STOCK:
        return
    unit_campaign_id = _require_fulfillment_scope(original)
    if source == order_fulfillment_models.SOURCE_KERNEL_STOCK:
        balance = inventory_models.read_inventory_balance(unit_campaign_id, product_id)
        version = _stage_balance_change(
            plan,
            unit_campaign_id,
            product_id,
            balance,
            kernel_physical_delta=quantity,
            council_on_order_delta=0,
            occurred_at=occurred_at,
        )
        _stage_fulfillment_movement(
            plan,
            unit_campaign_id=unit_campaign_id,
            product_id=product_id,
            movement_id=str(movement_id),
            movement_type=inventory_models.REVERSAL,
            caller_id=caller_id,
            occurred_at=occurred_at,
            idempotency_key=idempotency_key,
            order_id=order_id,
            fulfillment_id=fulfillment_id,
            kernel_physical_delta=quantity,
            with_scout_delta=0,
            profile_id=None,
            inventory_version=version,
        )
        return
    custody = inventory_models.read_scout_custody(unit_campaign_id, product_id, profile_id)
    _stage_custody_change(
        plan,
        unit_campaign_id,
        product_id,
        profile_id,
        campaign_id,
        custody,
        with_scout_delta=quantity,
        occurred_at=occurred_at,
    )
    _stage_fulfillment_movement(
        plan,
        unit_campaign_id=unit_campaign_id,
        product_id=product_id,
        movement_id=str(movement_id),
        movement_type=inventory_models.REVERSAL,
        caller_id=caller_id,
        occurred_at=occurred_at,
        idempotency_key=idempotency_key,
        order_id=order_id,
        fulfillment_id=fulfillment_id,
        kernel_physical_delta=0,
        with_scout_delta=quantity,
        profile_id=profile_id,
        inventory_version=None,
    )


def _reverse_fulfillment(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Undo one fulfillment, restoring only the source that fulfillment took.

    A reversal is a new append-only record, never an edit: §5.19 makes the fulfillment
    history immutable and lets the ``REVERSAL`` row speak the correction, linked to what
    it undoes. The line's ``fulfilledQuantity`` goes back down, the Order's
    ``fulfillmentVersion`` moves again, and the stock effect is exactly the original
    record's source — Kernel stock back into the balance, Scout custody back into that
    Scout's row, external Council back into nothing, because nothing Unit-owned ever
    moved for it (AC-06). A balance or custody row is written only for a source that
    moved that row, so a reversal cannot create a stock history that the fulfillment did
    not have.

    "At most one reversal per fulfillment" is a key fact here, not a check. The reversal's
    sort key is ``REVERSAL#<reversalOfFulfillmentId>`` — derived from the id it reverses —
    so the second attempt at reversing one fulfillment collides with the first row's
    ``attribute_not_exists`` condition and the whole transaction cancels with
    ``CONFLICT``. Reading for an existing reversal and then deciding could not say that:
    two readers would both see none. The lookup below is scoped to the Order's own
    partition, so an id from another Order is ``NOT_FOUND`` rather than a reversal of
    someone else's record (the wrong-parent case).

    ``apply_line_fulfillment`` is both the arithmetic and the guard for the demand half:
    a line re-written since the fulfillment may no longer carry that much fulfilled
    stock, and a row that no longer permits the reversal moved underneath this request,
    which is ``CONFLICT`` (§5.19).
    """
    log = get_logger(__name__)
    payload = _require_input(event)
    order_id = _resource_id(payload, "orderId")
    fulfillment_id = _resource_id(payload, "fulfillmentId")
    expected_version = _positive_int(payload, "expectedFulfillmentVersion", minimum=0)
    order = _order_for_fulfillment(order_id, caller_id)

    key = _idempotency_key(payload)
    fingerprint = _fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = _order_fulfillment_marker(
        caller_id=caller_id, operation=REVERSE_FULFILLMENT_FIELD, order_id=order_id, idempotency_key=key
    )
    load_answer = _fulfillment_answer(order, "reversal")
    replayed = _replay(runner, keys, fingerprint, REVERSE_FULFILLMENT_FIELD, load_answer)
    if replayed is not None:
        return replayed

    original = order_fulfillment_models.find_fulfillment(order_id, fulfillment_id)
    if original is None:
        raise AppError(ErrorCode.NOT_FOUND, "this Order has no fulfillment record with that fulfillmentId")
    if str(original[order_fulfillment_models.RECORD_TYPE_ATTRIBUTE]) != order_fulfillment_models.RECORD_TYPE_FULFILL:
        raise AppError(ErrorCode.INVALID_INPUT, "a REVERSAL record cannot itself be reversed")
    source = str(original[order_fulfillment_models.SOURCE_ATTRIBUTE])
    quantity = _number(original[order_fulfillment_models.QUANTITY_ATTRIBUTE])
    line_item_id = str(original[order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE])
    product_id = str(original[order_fulfillment_models.PRODUCT_ID_ATTRIBUTE])
    profile_id = str(original[order_fulfillment_models.PROFILE_ID_ATTRIBUTE])
    campaign_id = str(original[order_fulfillment_models.CAMPAIGN_ID_ATTRIBUTE])
    line_items = order_fulfillment_models.apply_line_fulfillment(order, line_item_id, -quantity)

    moves_stock = source in order_fulfillment_models.SOURCE_MOVES_STOCK
    reversal_id = order_fulfillment_models.new_fulfillment_id()
    movement_id = str(inventory_models.new_inventory_movement_id()) if moves_stock else None
    now_iso = utc_now_iso()
    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=reversal_id)
    plan.add(
        *order_fulfillment_models.order_fulfillment_update_action(
            order=order,
            line_items=line_items,
            expected_version=expected_version,
            occurred_at=now_iso,
        )
    )
    plan.add(
        *order_fulfillment_models.put_fulfillment_action(
            order_fulfillment_models.build_fulfillment_item(
                fulfillment_id=reversal_id,
                order_id=order_id,
                campaign_id=campaign_id,
                profile_id=profile_id,
                unit_id=original.get(order_fulfillment_models.UNIT_ID_ATTRIBUTE),
                unit_campaign_id=original.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE),
                line_item_id=line_item_id,
                product_id=product_id,
                record_type=order_fulfillment_models.RECORD_TYPE_REVERSAL,
                quantity=quantity,
                source=source,
                actor_account_id=caller_id,
                created_at=now_iso,
                inventory_movement_id=movement_id,
                reversal_of_fulfillment_id=fulfillment_id,
            )
        )
    )
    _stage_reversal_stock_effect(
        plan,
        source=source,
        original=original,
        quantity=quantity,
        product_id=product_id,
        profile_id=profile_id,
        campaign_id=campaign_id,
        movement_id=movement_id,
        caller_id=caller_id,
        occurred_at=now_iso,
        idempotency_key=key,
        order_id=order_id,
        fulfillment_id=fulfillment_id,
    )

    build_result = _once(lambda: load_answer(reversal_id))
    runner.execute(
        keys,
        plan,
        operation=REVERSE_FULFILLMENT_FIELD,
        fingerprint=fingerprint,
        result_id=reversal_id,
        load_result=load_answer,
        result_payload=build_result,
    )
    log.info(
        "Individual Order fulfillment reversed",
        order_id=order_id,
        fulfillment_id=fulfillment_id,
        reversal_id=reversal_id,
        product_id=product_id,
        quantity=quantity,
        source=source,
        caller_id=caller_id,
    )
    return build_result()


def _order_fulfillments(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One Order's whole fulfillment and reversal audit, oldest first.

    The full administrative projection — ``actorAccountId`` and ``inventoryMovementId``
    included — is the point of this query, and it is why the query is Unit-Admin-only
    while ``Order.fulfillments`` answers every caller from the participant-safe
    projection (§10.2). The two answers are built apart on purpose: the only difference
    between them is the audit fields, so the separation is one denylist in
    :mod:`src.utils.order_fulfillment_models` that both projections share, and a future
    audit column cannot leak from the participant side by being left out of a
    hand-written allow-list.

    Authorization is the read the mutations use: the Order's immutable ``unitId`` decides
    whose admin may ask, so an admin of one Unit cannot pull another Unit's audit trail
    by naming an Order id from it (AUTH-U).

    Ordered by ``createdAt`` rather than by the partition's sort key. Fulfillment keys are
    ``FULFILLMENT#<createdAt>#<fulfillmentId>`` while reversals carry the deterministic
    ``REVERSAL#<reversalOfFulfillmentId>``, which would sort every reversal after every
    fulfillment and say nothing about when each one happened; an audit screen reads what
    occurred in the order it occurred, and those two spellings are storage detail. The
    cursor's scope is the Order, so a page of one Order's history cannot walk another's
    (PAGE-01).
    """
    order_id = _query_argument(event, "orderId")
    order = _order_for_fulfillment(order_id, caller_id)
    stored_order_id = str(order[order_fulfillment_models.ORDER_ID_ATTRIBUTE])
    rows = order_fulfillment_models.fulfillment_rows(stored_order_id)
    rows.sort(
        key=lambda row: (
            str(row.get(order_fulfillment_models.CREATED_AT_ATTRIBUTE, "")),
            str(row.get(order_fulfillment_models.FULFILLMENT_ID_ATTRIBUTE, "")),
        )
    )
    items = [order_fulfillment_models.fulfillment_payload(row) for row in rows]
    return dict(paginate_page(items, f"{ORDER_FULFILLMENTS_FIELD}#{stored_order_id}", _page_argument(event)))


# --- unitScoutCampaignOrders (§2.4.1, §2.6.3) -------------------------------------

#: The two Order-row attributes the fulfillment projection names that
#: :mod:`src.utils.order_fulfillment_models` has no constant for, because its own
#: arithmetic never reads them: the customer the Scout wrote the Order for, and the
#: product name as the Order recorded it.
ORDER_CUSTOMER_NAME_ATTRIBUTE = "customerName"


ORDER_PRODUCT_NAME_ATTRIBUTE = "productName"


#: The legacy Order row's own timestamps, either of which answers `orderDate`.
ORDER_DATE_ATTRIBUTE = "orderDate"


ORDER_CREATED_AT_ATTRIBUTE = "createdAt"


def _order_quantity(line: Mapping[str, Any], attribute: str) -> int:
    """One line's quantity attribute as an integer, with the pre-Wave-3 absence read as 0."""
    return int(line.get(attribute) or 0)


def _order_sort_instant(value: str) -> datetime:
    """The instant an Order's business moment names, as the list's sort key (§10.4).

    ``orderDate`` is whatever the caller supplied and the Order writers store it
    verbatim, so one instant can arrive as ``…Z`` and another as ``…+00:00``, and two
    Orders taken minutes apart can arrive with different offsets. Compared as text the
    offset decides the order, so a page boundary falls in the wrong place and the newest
    Order can land on page two. :func:`src.utils.inventory_models.normalize_moment`
    documents this hazard for the timestamps this service writes itself; these rows are
    the legacy ones, written before that rule existed, so the parse happens here instead.
    An instant that cannot be parsed sorts as the oldest thing in the list, which keeps it
    reachable at the end rather than parked in the middle of page one.
    """
    parsed = unit_models.parse_timestamp(value)
    return parsed if parsed is not None else datetime.min.replace(tzinfo=timezone.utc)


def _unit_order_line_payload(line: Mapping[str, Any]) -> Dict[str, Any]:
    """One Order line in the fulfillment projection: identity, product, and both quantities.

    ``lineItemId`` is passed through as it is stored, so a line written before Wave 3
    answers with none. That is the answer the screen needs: §5.19 lets a fulfillment name
    a line only by its stable id, so a line without one cannot be fulfilled and the
    control is withheld rather than guessed at from the line's position.
    """
    return {
        "lineItemId": line.get(order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE),
        "productId": str(line.get(order_fulfillment_models.PRODUCT_ID_ATTRIBUTE) or ""),
        "productName": str(line.get(ORDER_PRODUCT_NAME_ATTRIBUTE) or ""),
        "quantity": _order_quantity(line, order_fulfillment_models.QUANTITY_ATTRIBUTE),
        "fulfilledQuantity": _order_quantity(line, order_fulfillment_models.FULFILLED_QUANTITY_ATTRIBUTE),
    }


def _unit_order_payload(order: Mapping[str, Any]) -> Dict[str, Any]:
    """One Order row in the projection a Unit Admin fulfills from (§2.6.3).

    Narrower than the legacy ``Order`` type on purpose: no customer phone, no address, no
    payment method, no notes. Administering stock needs the Order's identity, its Unit
    scope, and its lines; a projection that carries nothing cannot disclose anything, and
    the fulfillment path never reads the difference.

    ``fulfillmentVersion`` is the field the next fulfillment conditions on, so absence is
    answered as ``0`` exactly as the legacy ``Order`` projection answers it and as
    ``currentFulfillmentVersion`` pins it for the write guard: the number the admin was
    shown and the number the guard checks are the same number, or a legacy Order could
    never be fulfilled at all. The field stays nullable in the SDL for the same reason the
    legacy one is — the attribute itself is optional in the row — but this read never
    answers null.
    """
    return {
        "orderId": str(order[order_fulfillment_models.ORDER_ID_ATTRIBUTE]),
        "profileId": str(order.get(order_fulfillment_models.PROFILE_ID_ATTRIBUTE) or ""),
        "campaignId": str(order.get(order_fulfillment_models.CAMPAIGN_ID_ATTRIBUTE) or ""),
        "unitId": str(order.get(order_fulfillment_models.UNIT_ID_ATTRIBUTE) or ""),
        "unitCampaignId": str(order.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or ""),
        "customerName": str(order.get(ORDER_CUSTOMER_NAME_ATTRIBUTE) or ""),
        "orderDate": str(order.get(ORDER_DATE_ATTRIBUTE) or order.get(ORDER_CREATED_AT_ATTRIBUTE) or ""),
        "fulfillmentVersion": _number(order.get(order_fulfillment_models.FULFILLMENT_VERSION_ATTRIBUTE) or 0),
        "lineItems": [_unit_order_line_payload(line) for line in order_fulfillment_models.order_line_items(order)],
    }


def _unit_scout_campaign_orders(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """The individual Orders one Scout Campaign holds for this Unit Campaign.

    Why this read exists: the legacy ``listOrdersByCampaign`` and ``getOrder`` pipelines
    authorize Profile ownership and READ shares only. The Unit Admin who fulfills these
    Orders (§2.4.3, §2.4.4) is neither, so through those reads the screen they are built
    for is empty. Here the authorization is the Order's own origin instead: the caller
    must admin the Unit Campaign the sale was taken under.

    Three rules the answer follows:

    - Tenancy is each row's immutable ``unitCampaignId``, never a scope the caller claims.
      Rows whose origin is another Unit Campaign, and independent sales that carry no Unit
      scope at all, sit in the same partition and are not answered: naming a Scout
      Campaign is not an access path (AUTH-U).
    - The projection is what a fulfillment needs and nothing else (see
      :func:`_unit_order_payload`), so the same read serves the list and the fulfillment
      dialog without a second, wider Order read.
    - Newest first by the Order's own business moment, compared as an instant rather than
      as the text the caller wrote, with ``orderId`` breaking a tie so two pages of one
      list cannot disagree about where the cut falls. The cursor's scope is this Unit
      Campaign and Scout Campaign pair, so a page of one campaign's Orders cannot walk
      another's (PAGE-01).
    """
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    scout_campaign_id = inventory_models.normalize_inventory_id(_query_argument(event, "campaignId"), "campaignId")
    rows = [
        row
        for row in order_fulfillment_models.scout_campaign_order_rows(scout_campaign_id)
        if str(row.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") == unit_campaign_id
    ]
    orders = [_unit_order_payload(row) for row in rows]
    orders.sort(
        key=lambda order: (_order_sort_instant(order["orderDate"]), order["orderId"]),
        reverse=True,
    )
    scope = f"{UNIT_SCOUT_ORDERS_FIELD}#{unit_campaign_id}#{scout_campaign_id}"
    return dict(paginate_page(orders, scope, _page_argument(event)))


# --- Raw Order-line reporting reads (§2.5.1, §2.5.2) ---------------------------

#: The Order-row attributes the reporting projections name that
#: :mod:`src.utils.order_fulfillment_models` has no constant for, because its own
#: arithmetic never reads them: the buyer's phone and address, the payment the buyer
#: used, and the money the Order captured.
ORDER_CUSTOMER_PHONE_ATTRIBUTE = "customerPhone"


ORDER_CUSTOMER_ADDRESS_ATTRIBUTE = "customerAddress"


ORDER_PAYMENT_METHOD_ATTRIBUTE = "paymentMethod"


ORDER_TOTAL_ATTRIBUTE = "totalAmount"


LINE_PRICE_ATTRIBUTE = "pricePerUnit"


LINE_SUBTOTAL_ATTRIBUTE = "subtotal"


#: The filter order the cursor token is built in. One tuple, shared by both reads, so
#: a cursor from a product-filtered page cannot walk the unfiltered set (PAGE-01).
_ORDER_LINE_FILTER_ORDER: Tuple[str, ...] = ("campaignId", "profileId", "productId", "fulfilled", "startAt", "endAt")


#: How much of the filter digest the cursor carries. 128 bits is far more than any
#: plausible set of filter values needs to keep two filter sets from sharing a token,
#: and it keeps the token inside the length ``parse_page_cursor`` will accept.
_CURSOR_SCOPE_DIGEST_CHARS = 32


#: How much of an Order's line-set stamp the boundary carries.
_LINE_STAMP_CHARS = 16


#: Slots of a line's cursor position: (instant, orderId, lineItemId, place in array, stamp).
_LINE_POSITION_ORDER = 1


_LINE_POSITION_STAMP = 4


_LINE_POSITION_WIDTH = 5


def _money_cents(value: Any) -> int:
    """One stored Order money amount as whole cents.

    The legacy Order writers store the catalog price as a decimal number, and the SDL
    ``Order`` type answers it as a float; the reporting contract answers whole cents so
    the browser adds integers and converts to display currency once, at presentation
    (BROWSER_REPORTING_ARCHITECTURE §6.1). ``Decimal`` rather than float arithmetic: a
    cent derived by binary floating point can be a cent short of the price the Order
    recorded, and a report that reconciles one cent light is worse than no report.
    """
    return int((Decimal(str(value or 0)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _order_line_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    """The validated Order-line filter set, shared by the admin and participant reads.

    ``fulfilled`` is a state of the line, not of the Order: true selects lines with
    anything fulfilled against them and false the lines nothing has been fulfilled
    from, which is the split the fulfillment desk and the stock reconciliation report
    both ask about. A line's ``fulfilledQuantity`` is the only thing consulted, so a
    pre-Wave-3 row that carries no value is answered as unfulfilled — which is the
    same answer the fulfillment reads give it.
    """
    values: Dict[str, Any] = {}
    for name in ("campaignId", "profileId", "productId"):
        raw = _optional_argument(event, name)
        values[name] = None if raw is None else inventory_models.normalize_inventory_id(raw, name)
    values["fulfilled"] = _optional_boolean(event, "fulfilled")
    values["startAt"], values["endAt"] = inventory_models.normalize_date_range(_optional_argument(event, "dateRange"))
    return values


def _order_line_filter_token(filters: Mapping[str, Any]) -> str:
    """The cursor-scope token the filters contribute, in one fixed order."""
    return "#".join("" if filters[name] is None else str(filters[name]) for name in _ORDER_LINE_FILTER_ORDER)


def _order_line_cursor_scope(field: str, scope_parts: Sequence[str], filters: Mapping[str, Any]) -> str:
    """The cursor's binding token: this read, this scope, these filters, at a bounded size.

    A keyset cursor carries this beside the row it points at, and ``parse_page_cursor``
    refuses a token over ``_CURSOR_MAX_LENGTH``. The filter set spells out campaign ids,
    Profile ids, product ids and both bounds of a date window, so a read with every
    documented filter would otherwise issue a cursor the next page rejects with
    ``INVALID_INPUT`` and the walk dies mid-report. The exact set still decides the
    token -- a cursor from another filter set is still refused -- it is just hashed.
    """
    digest = hashlib.sha256(_order_line_filter_token(filters).encode("utf-8")).hexdigest()[:_CURSOR_SCOPE_DIGEST_CHARS]
    return "#".join((field, *scope_parts, digest))


def _order_in_date_window(order: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    """Whether an Order's business moment falls inside the requested window.

    Compared as instants, for the reason :func:`_order_sort_instant` gives: these rows
    spell one instant in more than one way, and text comparison would put the boundary
    in the wrong place. The bound is inclusive at both ends, matching
    ``DateRangeFilter``'s documented shape, and an unparseable date is only ever kept
    by an open window — a caller who asked for a window is not handed a row whose date
    cannot be placed in it.
    """
    start_at, end_at = filters["startAt"], filters["endAt"]
    if start_at is None and end_at is None:
        return True
    moment = _order_sort_instant(str(order.get(ORDER_DATE_ATTRIBUTE) or order.get(ORDER_CREATED_AT_ATTRIBUTE) or ""))
    if moment == datetime.min.replace(tzinfo=timezone.utc):
        return False
    if start_at is not None and moment < unit_models.parse_timestamp(start_at):
        return False
    return not (end_at is not None and moment > unit_models.parse_timestamp(end_at))


def _text(row: Mapping[str, Any], *attributes: str) -> str:
    """The first of these attributes that carries a value, as text; ``""`` when none does.

    A reporting row restates Order fields that older records spell differently — a
    pre-Wave-3 Order has no ``lineItemId`` and no business ``orderDate`` — and a row
    that grew a second ``or`` for each of them stops being readable.
    """
    for attribute in attributes:
        value = row.get(attribute)
        if value is not None and str(value) != "":
            return str(value)
    return ""


def _order_line_selected(order: Mapping[str, Any], line: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    """True when one line survives the filters the caller asked for.

    ``fulfilled`` is decided on the line's own ``fulfilledQuantity`` because that is
    what a Council Needs list means by unfulfilled: a line the Scout still owes stock
    for, even on an Order whose fulfillment has since moved.
    """
    if not _order_in_date_window(order, filters):
        return False
    wanted = filters["profileId"]
    if wanted is not None and _text(order, order_fulfillment_models.PROFILE_ID_ATTRIBUTE) != str(wanted):
        return False
    product = filters["productId"]
    if product is not None and _text(line, order_fulfillment_models.PRODUCT_ID_ATTRIBUTE) != str(product):
        return False
    fulfilled = filters["fulfilled"]
    if fulfilled is not None:
        return (_order_quantity(line, order_fulfillment_models.FULFILLED_QUANTITY_ATTRIBUTE) > 0) == bool(fulfilled)
    return True


def _order_line_rows(
    orders: Sequence[Mapping[str, Any]],
    filters: Mapping[str, Any],
    project: Callable[[Mapping[str, Any], Mapping[str, Any]], Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Flatten whole Orders to one projected row per line, with the filters applied.

    The line is the reporting unit because that is what a seller report and a stock
    reconciliation group by, and flattening here rather than in the browser keeps the
    ``fulfilled`` filter and the page boundary honest: a page of Orders would put a
    filtered line count behind a cursor that counts Orders.

    Each row carries the position its page boundary is decided on (see
    :func:`_order_line_position`) and the line-set stamp of the Order it came from, which
    is what makes a boundary inside a pre-Wave-3 Order safe to follow a page later.
    """
    rows: List[Dict[str, Any]] = []
    for order in orders:
        stamp = _order_line_stamp(order)
        for index, line in enumerate(order_fulfillment_models.order_line_items(order)):
            if _order_line_selected(order, line, filters):
                rows.append(_order_line_row(order, line, project, index, stamp))
    return rows


def _order_line_row(
    order: Mapping[str, Any],
    line: Mapping[str, Any],
    project: Callable[..., Dict[str, Any]],
    line_position: int,
    stamp: str,
) -> Dict[str, Any]:
    """One projected line with the sort key its page position is decided on."""
    return {
        "sortKey": _order_line_position(order, line, line_position, stamp),
        "stamp": stamp,
        "fact": project(order, line),
    }


def _order_line_position(
    order: Mapping[str, Any], line: Mapping[str, Any], line_position: int, stamp: str
) -> Tuple[str, str, str, int, str]:
    """Where one line sits in the answer, in a form a cursor can carry back.

    Newest Order first by the Order's own business moment compared as an instant (these
    legacy rows spell one instant in more than one way -- see :func:`_order_sort_instant`
    -- and a cursor has to name its row exactly through a JSON round trip), then
    ``orderId``, then the line's own ``lineItemId``.

    The array index is never what separates two lines that have an id, because
    ``updateOrder`` accepts a replacement ``lineItems`` list and inherits the stored ids:
    an edit can reorder the array while every line keeps its identity, and an index
    boundary would then name a different line on the next page -- the caller would be
    served a line it already holds and lose the one that moved below it. The id is the
    boundary for those lines, and only a line with no id at all falls back to its place in
    the array, which is exactly the case :func:`_order_line_stamp` guards.
    """
    order_date = _text(order, ORDER_DATE_ATTRIBUTE, ORDER_CREATED_AT_ATTRIBUTE)
    line_id = _text(line, order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE)
    return (
        _order_sort_instant(order_date).astimezone(timezone.utc).isoformat(),
        str(order.get(order_fulfillment_models.ORDER_ID_ATTRIBUTE) or ""),
        line_id,
        0 if line_id else line_position,
        stamp if not line_id else "",
    )


def _order_line_stamp(order: Mapping[str, Any]) -> str:
    """A digest of which lines an Order holds, in the order it holds them.

    A line with no ``lineItemId`` can only be positioned by its place in the array, and a
    ``totalAmount`` / ``lineItems`` edit can reassign identities -- giving formerly
    identity-less lines real ids, or reordering them -- which moves that boundary under
    the caller. The stamp is what the next page compares against to notice, and refuse
    rather than resume from a boundary that no longer means what it meant.
    """
    identities = [
        f"{_text(line, order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE)}"
        f"#{_text(line, order_fulfillment_models.PRODUCT_ID_ATTRIBUTE)}"
        for line in order_fulfillment_models.order_line_items(order)
    ]
    return hashlib.sha256("|".join(identities).encode("utf-8")).hexdigest()[:_LINE_STAMP_CHARS]


def _page_order_line_rows(rows: List[Dict[str, Any]], scope: str, event: Dict[str, Any]) -> Dict[str, Any]:
    """Sort newest first and cut one page at the boundary the caller's last page named.

    Not at an offset. This list is rebuilt from live Orders on every request, so an
    offset is a claim about how many rows *used to be* ahead of the caller: a sale voided
    or a line fulfilled out of the active filter ahead of the cursor shifts the unread
    rows into that gap, and the walk finishes short with no duplicate, no missing row it
    can see, and no error — a report with a quietly short total. The cursor names the
    last line the caller already holds instead, and the next page is the lines that sort
    strictly after it, so nothing that moved around the boundary can move the boundary
    (PAGE-01, :func:`src.utils.pagination.paginate_keyset_page`).

    One case that comparison alone cannot keep honest is a boundary inside an Order whose
    lines have no ``lineItemId``: such a line is positioned by its place in the array, and
    an ``updateOrder`` can rewrite that array and hand the identity-less lines real ids,
    which moves the boundary under the caller. That boundary carries the Order's line-set
    stamp, and a page asked across a stamp that no longer matches is refused with
    ``CURSOR_STALE`` rather than answered from a position that no longer names the line it
    was issued for. A refusal the browser can only answer by restarting the walk is the
    safe half of that pair: the alternative is a report that repeats a line, or ends early
    with lines still unread.
    """
    rows.sort(key=lambda row: row["sortKey"], reverse=True)
    _reject_stale_line_boundary(rows, scope, event)
    page: Dict[str, Any] = paginate_keyset_page(
        rows, key_of=lambda row: row["sortKey"], scope=scope, page=_page_argument(event)
    )
    page["items"] = [row["fact"] for row in page["items"]]
    return page


def _reject_stale_line_boundary(rows: List[Dict[str, Any]], scope: str, event: Dict[str, Any]) -> None:
    """Refuse a page whose boundary was a line that has since lost its place."""
    cursor = parse_page_cursor(_page_argument(event))
    if cursor is None:
        return
    boundary = decode_keyset_cursor(scope, cursor)
    if boundary is None or len(boundary) < _LINE_POSITION_WIDTH or not boundary[_LINE_POSITION_STAMP]:
        return
    order_id, stamp = str(boundary[_LINE_POSITION_ORDER]), str(boundary[_LINE_POSITION_STAMP])
    held = {row["stamp"] for row in rows if row["sortKey"][_LINE_POSITION_ORDER] == order_id}
    if held and stamp not in held:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"page.cursor named a line that {order_id} no longer holds; start the report again",
            details={"subcode": "CURSOR_STALE", "orderId": order_id},
        )


def _order_line_scope(order: Mapping[str, Any], line: Mapping[str, Any]) -> Dict[str, Any]:
    """The fields both projections answer: the scope the sale was taken under and the line itself.

    Both reads answer these from the same helper so a projection cannot drift into
    answering a different scope than the other one, which is how a Scout's own report
    starts disagreeing with the admin's over the same sale. It is also why the buyer's
    contact details, payment method, and every actor field are not here: a field added
    to this helper is a field answered to a Scout, so the buyer and audit fields ride
    on the administrative projection alone.
    """
    return {
        "orderId": _text(order, order_fulfillment_models.ORDER_ID_ATTRIBUTE),
        "campaignId": _text(order, order_fulfillment_models.CAMPAIGN_ID_ATTRIBUTE),
        "profileId": _text(order, order_fulfillment_models.PROFILE_ID_ATTRIBUTE),
        "unitId": order.get(order_fulfillment_models.UNIT_ID_ATTRIBUTE),
        "unitCampaignId": order.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE),
        "productId": _text(line, order_fulfillment_models.PRODUCT_ID_ATTRIBUTE),
        "productName": _text(line, ORDER_PRODUCT_NAME_ATTRIBUTE),
        "lineItemId": line.get(order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE),
        "quantity": _order_quantity(line, order_fulfillment_models.QUANTITY_ATTRIBUTE),
        "fulfilledQuantity": _order_quantity(line, order_fulfillment_models.FULFILLED_QUANTITY_ATTRIBUTE),
        "pricePerUnitCents": _money_cents(line.get(LINE_PRICE_ATTRIBUTE)),
        "subtotalCents": _money_cents(line.get(LINE_SUBTOTAL_ATTRIBUTE)),
        "orderTotalCents": _money_cents(order.get(ORDER_TOTAL_ATTRIBUTE)),
        "orderDate": _text(order, ORDER_DATE_ATTRIBUTE, ORDER_CREATED_AT_ATTRIBUTE),
        "fulfillmentVersion": _number(order.get(order_fulfillment_models.FULFILLMENT_VERSION_ATTRIBUTE) or 0),
    }


def _admin_order_line_payload(order: Mapping[str, Any], line: Mapping[str, Any]) -> Dict[str, Any]:
    """One line in the full administrative projection (§2.5.1).

    The Order Details fields the Unit Admin already sees through ``getOrder`` and
    ``listOrdersByCampaign`` — customer contact, payment method, the money the Order
    captured — restated on the line the report groups by. Nothing beyond that list is
    here: Order notes and the payment-verification audit belong to the Order screen,
    and a reporting row that carried them would be a second copy to keep honest.
    """
    return {
        **_order_line_scope(order, line),
        "customerName": _text(order, ORDER_CUSTOMER_NAME_ATTRIBUTE),
        "customerPhone": order.get(ORDER_CUSTOMER_PHONE_ATTRIBUTE),
        "customerAddress": order.get(ORDER_CUSTOMER_ADDRESS_ATTRIBUTE),
        "paymentMethod": _text(order, ORDER_PAYMENT_METHOD_ATTRIBUTE),
        "orderTotalCents": _money_cents(order.get(ORDER_TOTAL_ATTRIBUTE)),
    }


def _participant_order_line_payload(order: Mapping[str, Any], line: Mapping[str, Any]) -> Dict[str, Any]:
    """One line in the projection the selling Scout may read (§2.5.2).

    An allowlist, not a trimmed copy of the admin projection: the buyer's name, phone,
    and address, the payment method the buyer used, and every actor field are absent by
    construction, so a widened Order row cannot leak into a Scout's report by someone
    forgetting to subtract it (§10.2, DATA-Q-04). What is answered is the sale the Scout
    stands behind — what was ordered, at what price, how much was fulfilled, the Order
    total and date, and the scope the sale was taken under so a Scout Campaign that
    moved between Unit Campaigns reports each scope on its own.
    """
    return _order_line_scope(order, line)


def _unit_campaign_order_lines(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """Every Order line one Unit Campaign holds, flattened and paginated (§2.5.1).

    Why this read exists: the reports that need individual sales — Seller Report,
    Order Details, Council Needs — read them today through an aggregation resolver
    that computes the totals for the browser. The browser reporting engine computes
    them itself over raw lines (BROWSER_REPORTING_ARCHITECTURE §4, DATA-Q-01), so the
    lines have to be reachable per page, with the customer, payment, and money detail
    a participant projection deliberately does not carry.

    Three rules the answer follows:

    - Tenancy is each row's immutable ``unitCampaignId``, never the scope the caller
      claims: Orders another Unit took under the same Scout Campaign, and independent
      sales carrying no Unit scope at all, sit in the same partitions and are not
      answered (AUTH-U). The Scout Campaigns read are this campaign's own roster —
      removed memberships included, because a sale taken while the Scout was in the
      campaign stays this campaign's report — plus the one ``campaignId`` names.
    - Nothing is summed. Per-seller, per-Scout, and per-campaign totals are the
      browser's arithmetic over every page, and an answer that carried its own totals
      would let a report and a screen disagree about one Scout's sales.
    - Every filter is part of the cursor scope, so a cursor from a product-filtered
      page cannot walk the unfiltered set, and a filtered page cannot misreport where
      its own boundary falls (PAGE-01).
    """
    campaign = _campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _order_line_filters(event)
    orders: List[Mapping[str, Any]] = []
    for campaign_id in _report_scout_campaign_ids(unit_campaign_id, filters["campaignId"]):
        orders.extend(
            order
            for order in order_fulfillment_models.scout_campaign_order_rows(campaign_id)
            if str(order.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") == unit_campaign_id
        )
    rows = _order_line_rows(orders, filters, _admin_order_line_payload)
    scope = _order_line_cursor_scope(UNIT_CAMPAIGN_ORDER_LINES_FIELD, (unit_campaign_id,), filters)
    return _page_order_line_rows(rows, scope, event)


def _report_scout_campaign_ids(unit_campaign_id: str, campaign_id: Optional[str]) -> List[str]:
    """Which Scout Campaigns hold this Unit Campaign's sales.

    A named ``campaignId`` is read directly — the per-row origin filter below is what
    decides whether its Orders belong here, exactly as in ``unitScoutCampaignOrders``,
    so a filter never widens the answer. Without one, the campaigns come from this
    campaign's roster including removed memberships: those are the Scout Campaigns this
    Unit Campaign has sold through, and a sale taken before a Scout left is still part
    of this campaign's report.
    """
    if campaign_id is not None:
        return [campaign_id]
    return sorted(
        {
            str(scoped)
            for row in unit_campaign_models.list_memberships(unit_campaign_id)
            if (scoped := row.get("campaignId")) is not None
        }
    )


def _scout_campaign_order_lines(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    """One Scout Campaign's Order lines in the participant projection (§2.5.2).

    Same two doors and the same scope resolution as ``scoutCampaignCreditAllocations``
    (see :func:`_scout_campaign_read_scope`): the participant door answers only for the
    profiles the caller may READ, and the admin door opens only for a Unit Admin that
    names the ``unitCampaignId`` it is reading — a Unit Admin with no named scope is
    refused rather than answered across every Unit they happen to hold (AUTH-U).

    The projection is the whole denial at this surface: no customer name, phone,
    address, payment method, actor, or administrative audit field is in it, so the
    report a Scout assembles cannot be used to reconstruct the buyer's contact detail
    or the Unit's books (AUTH-P, DATA-Q-04). Each Order row is read once from its own
    campaign partition, so a Scout Campaign that left a Unit Campaign and rejoined it
    answers each line exactly once, and the rows carry their own ``unitCampaignId`` so
    the browser groups them by scope instead of merging them.
    """
    campaign_id, unit_campaign_id, profiles = _scout_campaign_read_scope(
        event, caller_id, subject="these Order lines", allow_campaign_owner=True
    )
    filters = _order_line_filters(event)
    filters["campaignId"] = campaign_id
    orders = [
        order
        for order in order_fulfillment_models.scout_campaign_order_rows(campaign_id)
        if (
            unit_campaign_id is None
            or str(order.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") == unit_campaign_id
        )
        and (profiles is None or str(order.get(order_fulfillment_models.PROFILE_ID_ATTRIBUTE) or "") in profiles)
    ]
    rows = _order_line_rows(orders, filters, _participant_order_line_payload)
    scope = _order_line_cursor_scope(SCOUT_CAMPAIGN_ORDER_LINES_FIELD, (campaign_id, unit_campaign_id or ""), filters)
    return _page_order_line_rows(rows, scope, event)


def _show_and_sell_marker(*, caller_id: str, operation: str, scope: str, idempotency_key: str) -> Any:
    """Resolve this request's marker address on the event aggregate table.

    The marker rides the table the mutation writes, which is the rule every Show &
    Sell mutation follows (§8.9): a cancellation's marker and its event row are in
    the same transaction, so a replay can never be answered for a commit that did
    not happen, and the seven-day TTL on that table collects the marker with nothing
    else left dangling.
    """
    return marker_keys(
        table_key="show_and_sells",
        table_name=tables.show_and_sells.table_name,
        actor_id=caller_id,
        operation=operation,
        scope=scope,
        idempotency_key=idempotency_key,
    )


_INVENTORY_RESOLVERS: Dict[str, Callable[[Dict[str, Any], str], Any]] = {
    RECORD_RECEIPT_FIELD: _record_receipt,
    ADJUST_INVENTORY_FIELD: _adjust_inventory,
    ADJUST_COUNCIL_FIELD: _adjust_council,
    INVENTORY_POSITIONS_FIELD: _inventory_positions,
    INVENTORY_MOVEMENTS_FIELD: _inventory_movements,
    ISSUE_STOCK_FIELD: _issue_stock,
    RETURN_STOCK_FIELD: _return_stock,
    SCOUT_CUSTODY_FIELD: _scout_custody_balances,
    FULFILL_LINE_FIELD: _fulfill_line,
    REVERSE_FULFILLMENT_FIELD: _reverse_fulfillment,
    ORDER_FULFILLMENTS_FIELD: _order_fulfillments,
    UNIT_SCOUT_ORDERS_FIELD: _unit_scout_campaign_orders,
    UNIT_CAMPAIGN_ORDER_LINES_FIELD: _unit_campaign_order_lines,
    SCOUT_CAMPAIGN_ORDER_LINES_FIELD: _scout_campaign_order_lines,
}


@with_error_handling(error_message="Failed to process the Unit request")
def handle_inventory_operation(event: Dict[str, Any], context: Any) -> Any:
    """Route one AppSync request to the resolver that owns ``info.fieldName``."""
    return route_unit_event(event, _INVENTORY_RESOLVERS)
