from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import unit_common as _uc

with_error_handling = _uc.with_error_handling
AppError = _uc.AppError
ErrorCode = _uc.ErrorCode
batch_get_chunked = _uc.batch_get_chunked
ensure_account_id = _uc.ensure_account_id
IdempotentMutationRunner = _uc.IdempotentMutationRunner
WritePlan = _uc.WritePlan
campaign_admin_guard = _uc.campaign_admin_guard
custody_payload = _uc.custody_payload
decode_keyset_cursor = _uc.decode_keyset_cursor
encode_keyset_cursor = _uc.encode_keyset_cursor
ensure_campaign_id = _uc.ensure_campaign_id
ensure_profile_id = _uc.ensure_profile_id
get_logger = _uc.get_logger
idempotency_key = _uc.idempotency_key
inventory_marker = _uc.inventory_marker
inventory_models = _uc.inventory_models
loaded_or_internal = _uc.loaded_or_internal
number = _uc.number
once = _uc.once
optional_argument = _uc.optional_argument
optional_boolean = _uc.optional_boolean
order_fulfillment_models = _uc.order_fulfillment_models
cursor_scope = _uc.cursor_scope
decode_string_cursor = _uc.decode_string_cursor
keyset_page_response = _uc.keyset_page_response
paginate_keyset_page = _uc.paginate_keyset_page
parse_page_cursor = _uc.parse_page_cursor
parse_page_limit = _uc.parse_page_limit
position_payload = _uc.position_payload
position_sections = _uc.position_sections
query_argument = _uc.query_argument
replay = _uc.replay
require_catalog_product = _uc.require_catalog_product
require_expected_version = _uc.require_expected_version
require_input = _uc.require_input
require_unit_admin_or_not_found = _uc.require_unit_admin_or_not_found
resource_id = _uc.resource_id
route_unit_event = _uc.route_unit_event
show_and_sell_sale_models = _uc.show_and_sell_sale_models
scout_campaign_read_scope = _uc.scout_campaign_read_scope
table_marker = _uc.table_marker
tables = _uc.tables
unit_campaign_models = _uc.unit_campaign_models
unit_models = _uc.unit_models
utc_now_iso = _uc.utc_now_iso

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


UNIT_CAMPAIGN_ORDER_LINES_FIELD = "unitCampaignOrderLines"


SCOUT_CAMPAIGN_ORDER_LINES_FIELD = "scoutCampaignOrderLines"


_MOVEMENT_FILTER_ORDER: tuple[str, ...] = (
    "productId",
    "movementType",
    "showAndSellId",
    "profileId",
    "startAt",
    "endAt",
)


def _campaign_for_inventory_write(payload: Mapping[str, Any], caller_id: str) -> Dict[str, Any]:
    unit_campaign_id = resource_id(payload, "unitCampaignId")
    campaign: Dict[str, Any] = dict(unit_campaign_models.load_unit_campaign_or_not_found(unit_campaign_id))
    require_unit_admin_or_not_found(caller_id, str(campaign["unitId"]), "Unit Campaign not found")
    return campaign


def _balance_quantity(existing: Optional[Mapping[str, Any]], attribute: str) -> int:
    if existing is None:
        return 0
    return number(existing.get(attribute, 0))


def _require_balance_floor(existing: Optional[Mapping[str, Any]], delta: int) -> None:
    physical = _balance_quantity(existing, inventory_models.KERNEL_PHYSICAL_QTY)
    reserved = _balance_quantity(existing, inventory_models.SOLD_IN_POSSESSION_QTY)
    if physical + delta < 0:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Adjustment cannot reduce physical stock below zero (this campaign currently holds {physical} unit(s)).",
        )
    if physical + delta < reserved:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"quantityDelta would take physical stock below the {reserved} units already reserved for We Owe",
        )


def _require_council_floor(existing: Optional[Mapping[str, Any]], delta: int) -> None:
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
    current_version = number(existing[inventory_models.VERSION_ATTRIBUTE])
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


def _written_position(unit_campaign_id: str, product_id: str) -> Dict[str, Any]:
    if not position_sections(unit_campaign_id, product_id)["balance"]:
        raise AppError(ErrorCode.INTERNAL_ERROR, "updated inventory balance could not be loaded")
    return position_payload(unit_campaign_id, product_id)


def _account_display_name(account: Mapping[str, Any]) -> Optional[str]:
    parts = [str(part).strip() for part in (account.get("givenName"), account.get("familyName")) if part]
    full_name = " ".join(part for part in parts if part)
    if full_name:
        return full_name
    email = str(account.get("email") or "").strip()
    return email or None


def _account_display_names(account_ids: List[str]) -> Dict[str, str]:
    normalized = sorted({ensured for raw in account_ids if (ensured := ensure_account_id(raw))})
    if not normalized:
        return {}
    names: Dict[str, str] = {}

    def _remember(item: Dict[str, Any]) -> None:
        raw_id = str(item.get("accountId") or "")
        display = _account_display_name(item)
        if raw_id and display:
            names[raw_id] = display
            names[raw_id.split("#", 1)[-1]] = display

    keys = [{"accountId": account_id} for account_id in normalized]
    batch_get_chunked(tables.accounts.table_name, keys, on_item=_remember)
    return names


def _movement_payload(movement: Mapping[str, Any], *, actor_display_name: Optional[str] = None) -> Dict[str, Any]:
    version = movement.get(inventory_models.INVENTORY_VERSION_ATTRIBUTE)
    return {
        "movementId": str(movement[inventory_models.MOVEMENT_ID_ATTRIBUTE]),
        "unitCampaignId": str(movement[inventory_models.UNIT_CAMPAIGN_ID_ATTRIBUTE]),
        "productId": str(movement[inventory_models.PRODUCT_ID_ATTRIBUTE]),
        "movementType": str(movement[inventory_models.MOVEMENT_TYPE_ATTRIBUTE]),
        "kernelPhysicalDelta": number(movement.get(inventory_models.KERNEL_PHYSICAL_DELTA, 0)),
        "soldPossessionDelta": number(movement.get(inventory_models.SOLD_POSSESSION_DELTA, 0)),
        "withScoutDelta": number(movement.get(inventory_models.WITH_SCOUT_DELTA, 0)),
        "assignedDelta": number(movement.get(inventory_models.ASSIGNED_DELTA, 0)),
        "councilOnOrderDelta": number(movement.get(inventory_models.COUNCIL_ON_ORDER_DELTA, 0)),
        "profileId": movement.get(inventory_models.PROFILE_ID_ATTRIBUTE),
        "showAndSellId": movement.get(inventory_models.SHOW_AND_SELL_ID_ATTRIBUTE),
        "saleId": movement.get(inventory_models.SALE_ID_ATTRIBUTE),
        "orderId": movement.get(inventory_models.ORDER_ID_ATTRIBUTE),
        "weOweId": movement.get(inventory_models.WE_OWE_ID_ATTRIBUTE),
        "fulfillmentId": movement.get(inventory_models.FULFILLMENT_ID_ATTRIBUTE),
        "finalizationId": movement.get(inventory_models.FINALIZATION_ID_ATTRIBUTE),
        "reason": movement.get(inventory_models.REASON_ATTRIBUTE),
        "actorAccountId": str(movement[inventory_models.ACTOR_ACCOUNT_ID_ATTRIBUTE]),
        "actorDisplayName": actor_display_name,
        "occurredAt": str(movement[inventory_models.OCCURRED_AT_ATTRIBUTE]),
        "inventoryVersion": None if version is None else number(version),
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
    log = get_logger(__name__)
    unit_campaign_id = str(campaign["unitCampaignId"])
    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = inventory_marker(caller_id=caller_id, operation=field, scope=unit_campaign_id, idempotency_key=key)
    replayed = replay(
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
    build_result = once(lambda: _written_position(unit_campaign_id, product_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=field,
        fingerprint=fingerprint,
        result_id=product_id,
        load_result=lambda stored: _written_position(unit_campaign_id, str(stored)),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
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
    payload = require_input(event)
    campaign = _campaign_for_inventory_write(payload, caller_id)
    product_id = inventory_models.normalize_inventory_id(payload.get("productId"), "productId")
    quantity = inventory_models.normalize_quantity(payload.get("quantity"), "quantity", minimum=1)
    occurred_at = inventory_models.normalize_moment(payload.get("occurredAt") or utc_now_iso(), "occurredAt")
    require_catalog_product(campaign, product_id)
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
    payload = require_input(event)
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
    payload = require_input(event)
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
    campaign = campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    product_ids = inventory_models.normalize_product_ids(optional_argument(event, "productIds"))
    scope = cursor_scope(
        f"{INVENTORY_POSITIONS_FIELD}#{unit_campaign_id}#{','.join(product_ids) if product_ids else 'ALL'}"
    )
    page_arg = _uc.page_argument(event)
    if product_ids:
        pid_page = paginate_keyset_page(
            list(enumerate(product_ids)),
            key_of=lambda pair: [pair[0], pair[1]],
            scope=scope,
            page=page_arg,
            descending=False,
        )
        page_pids = [pid for _, pid in pid_page["items"]]
        sections = inventory_models.campaign_product_sections(unit_campaign_id, page_pids) if page_pids else {}
        pid_page["items"] = [position_payload(unit_campaign_id, pid, sections[pid]) for pid in page_pids]
        return dict(pid_page)
    # Uses keyset pagination over campaign_product_sections: product balance,
    # allocation, and custody items share PK=UNIT_CAMPAIGN#<id> with SK=PRODUCT#<id>...
    # and no product-summary item or GSI exists without schema changes.
    sections = inventory_models.campaign_product_sections(unit_campaign_id, None)
    positions = [position_payload(unit_campaign_id, pid, bucket) for pid, bucket in sorted(sections.items())]
    return dict(
        paginate_keyset_page(
            positions,
            key_of=lambda item: [str(item["productId"])],
            scope=scope,
            page=page_arg,
            descending=False,
        )
    )


def _movement_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    start_at, end_at = inventory_models.normalize_date_range(optional_argument(event, "dateRange"))
    values: Dict[str, Any] = {"startAt": start_at, "endAt": end_at}
    for name in ("productId", "showAndSellId", "profileId"):
        raw = optional_argument(event, name)
        values[name] = None if raw is None else inventory_models.normalize_inventory_id(raw, name)
    if values["profileId"] is not None:
        values["profileId"] = str(ensure_profile_id(values["profileId"]))
    raw_type = optional_argument(event, "movementType")
    values["movementType"] = None if raw_type is None else inventory_models.normalize_movement_type(raw_type)
    return values


def _movement_cursor_boundary(raw: Optional[List[Any]]) -> Optional[tuple[str, str]]:
    if raw is None:
        return None
    if len(raw) != 2 or not isinstance(raw[0], str) or not isinstance(raw[1], str):
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return (raw[0], raw[1])


def _inventory_movements(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _movement_filters(event)
    token = "#".join("" if filters[name] is None else str(filters[name]) for name in _MOVEMENT_FILTER_ORDER)
    scope = f"{INVENTORY_MOVEMENTS_FIELD}#{unit_campaign_id}#{token}"
    page = _uc.page_argument(event)
    limit = parse_page_limit(page)
    cursor_boundary = _movement_cursor_boundary(decode_keyset_cursor(scope, parse_page_cursor(page)))
    rows, has_more = inventory_models.list_inventory_movements_page(
        unit_campaign_id,
        product_id=filters["productId"],
        movement_type=filters["movementType"],
        show_and_sell_id=filters["showAndSellId"],
        profile_id=filters["profileId"],
        start_at=filters["startAt"],
        end_at=filters["endAt"],
        limit=limit,
        cursor_boundary=cursor_boundary,
    )
    actor_names = _account_display_names(
        [
            str(row[inventory_models.ACTOR_ACCOUNT_ID_ATTRIBUTE])
            for row in rows
            if row.get(inventory_models.ACTOR_ACCOUNT_ID_ATTRIBUTE)
        ]
    )
    items = [
        _movement_payload(
            row,
            actor_display_name=actor_names.get(str(row[inventory_models.ACTOR_ACCOUNT_ID_ATTRIBUTE]))
            or actor_names.get(str(row[inventory_models.ACTOR_ACCOUNT_ID_ATTRIBUTE]).split("#", 1)[-1]),
        )
        for row in rows
    ]
    end_cursor = (
        encode_keyset_cursor(scope, [items[-1]["occurredAt"], items[-1]["movementId"]]) if has_more and items else None
    )
    return {"items": items, "pageInfo": {"endCursor": end_cursor, "hasNextPage": has_more}}


def _custody_row_for_profile(custody_rows: List[Dict[str, Any]], profile_id: str) -> Optional[Dict[str, Any]]:
    for row in custody_rows:
        if str(row[inventory_models.PROFILE_ID_ATTRIBUTE]) == profile_id:
            return row
    return None


def _issued_roster_identity(unit_campaign_id: str, campaign_id: str, profile_id: str) -> Dict[str, Any]:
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
    unassigned = inventory_models.unassigned_kernel_qty(balance, allocations)
    if quantity > unassigned:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"quantity exceeds the {unassigned} unassigned units this campaign holds for that product",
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
    current_version = number(existing[inventory_models.VERSION_ATTRIBUTE])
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
    custody = inventory_models.read_scout_custody(unit_campaign_id, product_id, profile_id)
    return {
        "inventoryPosition": _written_position(unit_campaign_id, product_id),
        "custodyBalance": custody_payload(loaded_or_internal(custody, "updated custody balance could not be loaded")),
    }


def _custody_identity_payload(unit_campaign_id: str, profile_id: str) -> Dict[str, Any]:
    rows = inventory_models.campaign_custody_rows(unit_campaign_id, profile_id=profile_id)
    return {
        "inventoryPositions": [
            position_payload(unit_campaign_id, str(row[inventory_models.PRODUCT_ID_ATTRIBUTE])) for row in rows
        ],
        "custodyBalances": [custody_payload(row) for row in rows],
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
    log = get_logger(__name__)
    payload = require_input(event)
    campaign = _campaign_for_inventory_write(payload, caller_id)
    unit_campaign_id = str(campaign["unitCampaignId"])
    campaign_id = inventory_models.normalize_inventory_id(
        ensure_campaign_id(
            inventory_models.normalize_inventory_id(
                payload.get("campaignId"), "campaignId", unit_models.MAX_CAMPAIGN_ID_LENGTH
            )
        ),
        "campaignId",
        unit_models.MAX_CAMPAIGN_ID_LENGTH,
    )
    profile_id = str(ensure_profile_id(inventory_models.normalize_inventory_id(payload.get("profileId"), "profileId")))
    product_id = inventory_models.normalize_inventory_id(payload.get("productId"), "productId")
    quantity = inventory_models.normalize_quantity(payload.get("quantity"), "quantity", minimum=1)
    occurred_at = inventory_models.normalize_moment(payload.get("occurredAt") or utc_now_iso(), "occurredAt")

    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = inventory_marker(
        caller_id=caller_id, operation=ISSUE_STOCK_FIELD, scope=unit_campaign_id, idempotency_key=key
    )
    replayed = replay(
        runner,
        keys,
        fingerprint,
        ISSUE_STOCK_FIELD,
        lambda _stored: _custody_position_and_balance(unit_campaign_id, product_id, profile_id),
    )
    if replayed is not None:
        return replayed

    membership = _issued_roster_identity(unit_campaign_id, campaign_id, profile_id)
    sections = position_sections(unit_campaign_id, product_id)
    balance = sections["balance"][0] if sections["balance"] else None
    custody = _custody_row_for_profile(sections["custody"], profile_id)
    if custody is not None and str(custody[inventory_models.CAMPAIGN_ID_ATTRIBUTE]) != campaign_id:
        raise AppError(
            ErrorCode.CONFLICT, "Stock held by Scouts for that product belongs to a different Scout Campaign"
        )
    _require_unassigned_stock(balance, sections["allocations"], quantity)

    plan = WritePlan()
    runner.stage_marker(plan, keys, fingerprint=fingerprint, result_id=product_id)
    plan.add(
        *unit_campaign_models.active_membership_check_action(
            unit_campaign_id=unit_campaign_id,
            profile_id=profile_id,
            expected_version=number(membership["version"]),
        )
    )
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
    build_result = once(lambda: _custody_position_and_balance(unit_campaign_id, product_id, profile_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=ISSUE_STOCK_FIELD,
        fingerprint=fingerprint,
        result_id=product_id,
        load_result=lambda _stored: _custody_position_and_balance(unit_campaign_id, product_id, profile_id),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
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
    rows: List[Dict[str, Any]] = []
    for product_id, quantity in items:
        custody = inventory_models.read_scout_custody(unit_campaign_id, product_id, profile_id)
        if custody is None:
            raise AppError(ErrorCode.INVALID_INPUT, "That Scout holds none of that product to return")
        if str(custody[inventory_models.CAMPAIGN_ID_ATTRIBUTE]) != campaign_id:
            raise AppError(
                ErrorCode.CONFLICT, "Stock held by Scouts for that product belongs to a different Scout Campaign"
            )
        held = number(custody.get(inventory_models.WITH_SCOUT_QTY, 0))
        if quantity > held:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"quantity exceeds the {held} units that Scout holds of that product",
            )
        rows.append({"productId": product_id, "quantity": quantity, "custody": custody})
    return rows


def _returned_positions(unit_campaign_id: str, profile_id: str, planned: List[Dict[str, Any]]) -> Dict[str, Any]:
    positions: List[Dict[str, Any]] = []
    balances: List[Dict[str, Any]] = []
    for entry in planned:
        product_id = str(entry["productId"])
        positions.append(_written_position(unit_campaign_id, product_id))
        custody = inventory_models.read_scout_custody(unit_campaign_id, product_id, profile_id)
        balances.append(custody_payload(loaded_or_internal(custody, "returned custody balance could not be loaded")))
    return {"inventoryPositions": positions, "custodyBalances": balances}


def _return_stock(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    log = get_logger(__name__)
    payload = require_input(event)
    campaign = _campaign_for_inventory_write(payload, caller_id)
    unit_campaign_id = str(campaign["unitCampaignId"])
    campaign_id = inventory_models.normalize_inventory_id(
        ensure_campaign_id(
            inventory_models.normalize_inventory_id(
                payload.get("campaignId"), "campaignId", unit_models.MAX_CAMPAIGN_ID_LENGTH
            )
        ),
        "campaignId",
        unit_models.MAX_CAMPAIGN_ID_LENGTH,
    )
    profile_id = str(ensure_profile_id(inventory_models.normalize_inventory_id(payload.get("profileId"), "profileId")))
    items = inventory_models.normalize_return_items(payload.get("items"))
    occurred_at = inventory_models.normalize_moment(payload.get("occurredAt") or utc_now_iso(), "occurredAt")

    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = inventory_marker(
        caller_id=caller_id, operation=RETURN_STOCK_FIELD, scope=unit_campaign_id, idempotency_key=key
    )
    replayed = replay(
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
    build_result = once(lambda: _returned_positions(unit_campaign_id, profile_id, planned))
    outcome = runner.execute(
        keys,
        plan,
        operation=RETURN_STOCK_FIELD,
        fingerprint=fingerprint,
        result_id=profile_id,
        load_result=lambda stored: _custody_identity_payload(unit_campaign_id, str(stored)),
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
    log.info(
        "Scout custody returned",
        unit_campaign_id=unit_campaign_id,
        profile_id=profile_id,
        products=len(planned),
        actions=plan.action_count,
        caller_id=caller_id,
    )
    return build_result()


def _custody_key(item: Mapping[str, Any]) -> List[str]:
    return [str(item.get("productId") or ""), str(item.get("profileId") or "")]


def _scout_custody_balances(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    # Uses keyset pagination over campaign_custody_rows: the response contract
    # requires totalWithScoutQty summed over all matching rows, and DynamoDB sk
    # order diverges from [productId, profileId] when IDs contain '#' or '!'.
    campaign = campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    raw_profile = optional_argument(event, "profileId")
    raw_product = optional_argument(event, "productId")
    profile_id = (
        None
        if raw_profile is None
        else str(ensure_profile_id(inventory_models.normalize_inventory_id(raw_profile, "profileId")))
    )
    product_id = None if raw_product is None else inventory_models.normalize_inventory_id(raw_product, "productId")
    rows = inventory_models.campaign_custody_rows(unit_campaign_id, profile_id=profile_id, product_id=product_id)
    items = [custody_payload(row) for row in rows]
    items.sort(key=_custody_key)
    scope = cursor_scope(f"{SCOUT_CUSTODY_FIELD}#{unit_campaign_id}#{profile_id or 'ALL'}#{product_id or 'ALL'}")
    page = dict(
        paginate_keyset_page(
            items,
            key_of=_custody_key,
            scope=scope,
            page=_uc.page_argument(event),
            descending=False,
        )
    )
    page["totalWithScoutQty"] = sum(number(row.get(inventory_models.WITH_SCOUT_QTY, 0)) for row in rows)
    return page


def _order_fulfillment_marker(*, caller_id: str, operation: str, order_id: str, idempotency_key: str) -> Any:
    return table_marker(
        "order_fulfillments", caller_id=caller_id, operation=operation, scope=order_id, idempotency_key=idempotency_key
    )


def _reload_order(key: Mapping[str, str]) -> Optional[Dict[str, Any]]:
    response = tables.orders.get_item(
        Key={"campaignId": key["campaignId"], "orderId": key["orderId"]},
        ConsistentRead=True,
    )
    item = response.get("Item")
    return dict(item) if item else None


def _order_key_or_refuse(order_id: str) -> Dict[str, str]:
    key = order_fulfillment_models.order_row_key(order_id)
    if key is None:
        raise AppError(ErrorCode.INVALID_INPUT, "orderId must carry its campaign: ORDER#<campaignId>#<suffix>")
    return {"campaignId": str(key["campaignId"]), "orderId": str(key["orderId"])}


def _order_for_fulfillment(order_id: str, caller_id: str, *, hide_missing_unit: bool = False) -> Dict[str, Any]:
    order = _reload_order(_order_key_or_refuse(order_id))
    if order is None:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    unit_id = order.get(order_fulfillment_models.UNIT_ID_ATTRIBUTE)
    if not unit_id:
        if hide_missing_unit:
            raise AppError(ErrorCode.NOT_FOUND, "Order not found")
        raise AppError(
            ErrorCode.FORBIDDEN,
            "this Order has no originating Unit, so no Unit Admin may fulfill or reverse its lines",
        )
    require_unit_admin_or_not_found(caller_id, str(unit_id), "Order not found")
    return order


def _fulfillment_answer(order: Mapping[str, Any], record_field: str) -> Callable[[str], Dict[str, Any]]:
    stored_order_id = str(order[order_fulfillment_models.ORDER_ID_ATTRIBUTE])
    key = {"campaignId": str(order[order_fulfillment_models.CAMPAIGN_ID_ATTRIBUTE]), "orderId": stored_order_id}

    def answer(fulfillment_id: str) -> Dict[str, Any]:
        row = order_fulfillment_models.find_fulfillment(stored_order_id, fulfillment_id)
        row = loaded_or_internal(row, "the fulfillment record this request wrote could not be loaded")
        order_row = loaded_or_internal(_reload_order(key), "the fulfilled Order could not be loaded")
        payload: Dict[str, Any] = {
            "order": _unit_order_payload(order_row),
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
    log = get_logger(__name__)
    payload = require_input(event)
    order_id = resource_id(payload, "orderId")
    line_item_id = resource_id(payload, "lineItemId")
    quantity = inventory_models.normalize_quantity(payload.get("quantity"), "quantity", minimum=1)
    source = order_fulfillment_models.normalize_fulfillment_source(payload.get("source"))
    expected_version = require_expected_version(payload, "fulfillmentVersion", minimum=0)
    order = _order_for_fulfillment(order_id, caller_id)
    if source == order_fulfillment_models.SOURCE_SCOUT_CUSTODY:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            "Stock with Scouts is consumed by the sale itself; a fulfillment takes Unit stock or direct from Council",
        )

    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = _order_fulfillment_marker(
        caller_id=caller_id, operation=FULFILL_LINE_FIELD, order_id=order_id, idempotency_key=key
    )
    load_answer = _fulfillment_answer(order, "fulfillment")
    replayed = replay(runner, keys, fingerprint, FULFILL_LINE_FIELD, load_answer)
    if replayed is not None:
        return replayed

    product_id = _require_line_product(order, line_item_id, quantity)
    moves_kernel_stock = source == order_fulfillment_models.SOURCE_KERNEL_STOCK
    unit_campaign_id = _require_fulfillment_scope(order) if moves_kernel_stock else ""

    balance: Optional[Dict[str, Any]] = None
    if moves_kernel_stock:
        sections = position_sections(unit_campaign_id, product_id)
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

    build_result = once(lambda: load_answer(fulfillment_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=FULFILL_LINE_FIELD,
        fingerprint=fingerprint,
        result_id=fulfillment_id,
        load_result=load_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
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


def _require_line_product(order: Mapping[str, Any], line_item_id: str, quantity: int) -> str:
    violation = order_fulfillment_models.line_quantity_violations(order, line_item_id, quantity)
    if violation is not None:
        raise AppError(ErrorCode.INVALID_INPUT, violation)
    line = order_fulfillment_models.find_order_line(order, line_item_id)
    product_id = line.get(order_fulfillment_models.PRODUCT_ID_ATTRIBUTE)
    if not product_id:
        raise AppError(ErrorCode.INVALID_INPUT, "that line item carries no productId to fulfill")
    return str(product_id)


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
    log = get_logger(__name__)
    payload = require_input(event)
    order_id = resource_id(payload, "orderId")
    fulfillment_id = resource_id(payload, "fulfillmentId")
    expected_version = require_expected_version(payload, "fulfillmentVersion", minimum=0)
    order = _order_for_fulfillment(order_id, caller_id)

    key = idempotency_key(payload)
    fingerprint = _uc.fingerprint(payload)
    runner = IdempotentMutationRunner()
    keys = _order_fulfillment_marker(
        caller_id=caller_id, operation=REVERSE_FULFILLMENT_FIELD, order_id=order_id, idempotency_key=key
    )
    load_answer = _fulfillment_answer(order, "reversal")
    replayed = replay(runner, keys, fingerprint, REVERSE_FULFILLMENT_FIELD, load_answer)
    if replayed is not None:
        return replayed

    wanted = inventory_models.normalize_inventory_id(fulfillment_id, order_fulfillment_models.FULFILLMENT_ID_ATTRIBUTE)
    rows = order_fulfillment_models.fulfillment_rows(order_id)
    original = next(
        (row for row in rows if row.get(order_fulfillment_models.FULFILLMENT_ID_ATTRIBUTE) == wanted),
        None,
    )
    if original is None:
        raise AppError(ErrorCode.NOT_FOUND, "this Order has no fulfillment record with that fulfillmentId")
    if str(original[order_fulfillment_models.RECORD_TYPE_ATTRIBUTE]) != order_fulfillment_models.RECORD_TYPE_FULFILL:
        raise AppError(ErrorCode.INVALID_INPUT, "a REVERSAL record cannot itself be reversed")
    reversal_sk = order_fulfillment_models.reversal_sort_key(wanted)
    if any(row.get("sk") == reversal_sk for row in rows):
        raise AppError(ErrorCode.CONFLICT, "This fulfillment record has already been reversed.")
    source = str(original[order_fulfillment_models.SOURCE_ATTRIBUTE])
    quantity = number(original[order_fulfillment_models.QUANTITY_ATTRIBUTE])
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

    build_result = once(lambda: load_answer(reversal_id))
    outcome = runner.execute(
        keys,
        plan,
        operation=REVERSE_FULFILLMENT_FIELD,
        fingerprint=fingerprint,
        result_id=reversal_id,
        load_result=load_answer,
        result_payload=build_result,
        skip_replay=True,
    )
    if outcome.replayed:
        return dict(outcome.result)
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
    # Uses keyset pagination over fulfillment_rows: fulfillmentId is a random
    # UUID and the contract requires (createdAt, fulfillmentId) ascending with
    # no createdAt GSI on the order partition without schema changes.
    order_id = query_argument(event, "orderId")
    order = _order_for_fulfillment(order_id, caller_id, hide_missing_unit=True)
    stored_order_id = str(order[order_fulfillment_models.ORDER_ID_ATTRIBUTE])
    rows = order_fulfillment_models.fulfillment_rows(stored_order_id)
    rows.sort(
        key=lambda row: (
            str(row.get(order_fulfillment_models.CREATED_AT_ATTRIBUTE, "")),
            str(row.get(order_fulfillment_models.FULFILLMENT_ID_ATTRIBUTE, "")),
        )
    )
    items = [order_fulfillment_models.fulfillment_payload(row) for row in rows]
    scope = cursor_scope(f"{ORDER_FULFILLMENTS_FIELD}#{stored_order_id}")
    return dict(
        paginate_keyset_page(
            items,
            key_of=lambda item: [str(item.get("createdAt") or ""), str(item.get("fulfillmentId") or "")],
            scope=scope,
            page=_uc.page_argument(event),
            descending=False,
        )
    )


ORDER_CUSTOMER_NAME_ATTRIBUTE = "customerName"


ORDER_PRODUCT_NAME_ATTRIBUTE = "productName"


ORDER_DATE_ATTRIBUTE = "orderDate"


ORDER_CREATED_AT_ATTRIBUTE = "createdAt"


def _order_quantity(line: Mapping[str, Any], attribute: str) -> int:
    return int(line.get(attribute) or 0)


def _order_sort_instant(value: str) -> datetime:
    parsed = unit_models.parse_timestamp(value)
    return parsed if parsed is not None else datetime.min.replace(tzinfo=timezone.utc)


def _unit_order_line_payload(line: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "lineItemId": line.get(order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE),
        "productId": str(line.get(order_fulfillment_models.PRODUCT_ID_ATTRIBUTE) or ""),
        "productName": str(line.get(ORDER_PRODUCT_NAME_ATTRIBUTE) or ""),
        "quantity": _order_quantity(line, order_fulfillment_models.QUANTITY_ATTRIBUTE),
        "fulfilledQuantity": _order_quantity(line, order_fulfillment_models.FULFILLED_QUANTITY_ATTRIBUTE),
    }


def _unit_order_payload(order: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "orderId": str(order[order_fulfillment_models.ORDER_ID_ATTRIBUTE]),
        "profileId": str(order.get(order_fulfillment_models.PROFILE_ID_ATTRIBUTE) or ""),
        "campaignId": str(order.get(order_fulfillment_models.CAMPAIGN_ID_ATTRIBUTE) or ""),
        "unitId": str(order.get(order_fulfillment_models.UNIT_ID_ATTRIBUTE) or ""),
        "unitCampaignId": str(order.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or ""),
        "customerName": str(order.get(ORDER_CUSTOMER_NAME_ATTRIBUTE) or ""),
        "orderDate": str(order.get(ORDER_DATE_ATTRIBUTE) or order.get(ORDER_CREATED_AT_ATTRIBUTE) or ""),
        "fulfillmentVersion": number(order.get(order_fulfillment_models.FULFILLMENT_VERSION_ATTRIBUTE) or 0),
        "lineItems": [_unit_order_line_payload(line) for line in order_fulfillment_models.order_line_items(order)],
    }


def _unit_order_key(order: Mapping[str, Any]) -> List[str]:
    return [
        _order_sort_instant(order["orderDate"]).astimezone(timezone.utc).isoformat(),
        str(order["orderId"]),
    ]


def _unit_scout_orders_from_index(
    unit_campaign_id: str,
    scout_campaign_id: str,
    *,
    scope: str,
    page_arg: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    limit = parse_page_limit(page_arg)
    boundary = decode_string_cursor(scope, parse_page_cursor(page_arg), expected_count=2)
    upper_key = None if boundary is None else order_fulfillment_models.build_order_sort_key(boundary[0], boundary[1])
    collected: List[Dict[str, Any]] = []
    for row in order_fulfillment_models.iter_unit_campaign_order_rows(
        unit_campaign_id,
        upper_sort_key=upper_key,
        campaign_id=scout_campaign_id,
        page_size=limit + 1,
    ):
        order = _unit_order_payload(row)
        if boundary is not None and _unit_order_key(order) >= boundary:
            continue
        collected.append(order)
        if len(collected) > limit:
            break
    return dict(
        keyset_page_response(
            collected[:limit],
            has_more=len(collected) > limit,
            scope=scope,
            boundary_of=_unit_order_key,
        )
    )


def _unit_scout_orders_legacy(
    unit_campaign_id: str,
    scout_campaign_id: str,
    *,
    scope: str,
    page_arg: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    # Legacy fallback entered only when page 1 detects joined orders missing
    # orderSortKey (pinned by the #LEGACY cursor scope); indexed campaigns use
    # iter_unit_campaign_order_rows over unitCampaignId-orderSortKey-index.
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
    return dict(paginate_keyset_page(orders, key_of=_unit_order_key, scope=scope, page=page_arg, descending=True))


def _decode_unit_scout_order_scope(indexed_scope: str, legacy_scope: str, raw_cursor: str) -> bool:
    try:
        decode_string_cursor(indexed_scope, raw_cursor, expected_count=2)
        return True
    except AppError:
        decode_string_cursor(legacy_scope, raw_cursor, expected_count=2)
        return False


def _unit_scout_campaign_orders(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    scout_campaign_id = str(
        ensure_campaign_id(
            inventory_models.normalize_inventory_id(
                query_argument(event, "campaignId"), "campaignId", unit_models.MAX_CAMPAIGN_ID_LENGTH
            )
        )
    )
    base_scope = f"{UNIT_SCOUT_ORDERS_FIELD}#{unit_campaign_id}#{scout_campaign_id}"
    indexed_scope = cursor_scope(f"{base_scope}#INDEXED")
    legacy_scope = cursor_scope(f"{base_scope}#LEGACY")
    page_arg = _uc.page_argument(event)
    raw_cursor = parse_page_cursor(page_arg)
    if raw_cursor is None:
        if order_fulfillment_models.scout_campaign_has_unindexed_joined_orders(scout_campaign_id, unit_campaign_id):
            return _unit_scout_orders_legacy(unit_campaign_id, scout_campaign_id, scope=legacy_scope, page_arg=page_arg)
        return _unit_scout_orders_from_index(
            unit_campaign_id, scout_campaign_id, scope=indexed_scope, page_arg=page_arg
        )
    if _decode_unit_scout_order_scope(indexed_scope, legacy_scope, raw_cursor):
        return _unit_scout_orders_from_index(
            unit_campaign_id, scout_campaign_id, scope=indexed_scope, page_arg=page_arg
        )
    return _unit_scout_orders_legacy(unit_campaign_id, scout_campaign_id, scope=legacy_scope, page_arg=page_arg)


ORDER_CUSTOMER_PHONE_ATTRIBUTE = "customerPhone"


ORDER_CUSTOMER_ADDRESS_ATTRIBUTE = "customerAddress"


ORDER_PAYMENT_METHOD_ATTRIBUTE = "paymentMethod"


ORDER_TOTAL_ATTRIBUTE = "totalAmount"


LINE_PRICE_ATTRIBUTE = "pricePerUnit"


LINE_SUBTOTAL_ATTRIBUTE = "subtotal"


_ORDER_LINE_FILTER_ORDER: Tuple[str, ...] = ("campaignId", "profileId", "productId", "fulfilled", "startAt", "endAt")


_CURSOR_SCOPE_DIGEST_CHARS = 32


_LINE_STAMP_CHARS = 16


_LINE_POSITION_ORDER = 1


_LINE_POSITION_INDEX = 3


_LINE_POSITION_STAMP = 4


_LINE_POSITION_WIDTH = 5


def _order_line_filters(event: Dict[str, Any]) -> Dict[str, Any]:
    values: Dict[str, Any] = {}
    for name in ("campaignId", "profileId", "productId"):
        raw = optional_argument(event, name)
        value = (
            None
            if raw is None
            else inventory_models.normalize_inventory_id(
                raw, name, unit_models.MAX_CAMPAIGN_ID_LENGTH if name == "campaignId" else unit_models.MAX_ID_LENGTH
            )
        )
        if value is not None and name == "campaignId":
            value = str(ensure_campaign_id(value))
        elif value is not None and name == "profileId":
            value = str(ensure_profile_id(value))
        values[name] = value
    values["fulfilled"] = optional_boolean(event, "fulfilled")
    values["startAt"], values["endAt"] = inventory_models.normalize_date_range(optional_argument(event, "dateRange"))
    return values


def _order_line_filter_token(filters: Mapping[str, Any]) -> str:
    return "#".join("" if filters[name] is None else str(filters[name]) for name in _ORDER_LINE_FILTER_ORDER)


def _order_line_cursor_scope(field: str, scope_parts: Sequence[str], filters: Mapping[str, Any]) -> str:
    digest = hashlib.sha256(_order_line_filter_token(filters).encode("utf-8")).hexdigest()[:_CURSOR_SCOPE_DIGEST_CHARS]
    return "#".join((field, *scope_parts, digest))


def _order_instant_and_iso(order: Mapping[str, Any]) -> Tuple[datetime, str]:
    moment = _order_sort_instant(_text(order, ORDER_DATE_ATTRIBUTE, ORDER_CREATED_AT_ATTRIBUTE))
    return moment, moment.astimezone(timezone.utc).isoformat()


def _parse_date_window(filters: Mapping[str, Any]) -> Tuple[Optional[datetime], Optional[datetime]]:
    start_at, end_at = filters["startAt"], filters["endAt"]
    return (
        None if start_at is None else unit_models.parse_timestamp(start_at),
        None if end_at is None else unit_models.parse_timestamp(end_at),
    )


def _order_in_date_window(moment: datetime, start_bound: Optional[datetime], end_bound: Optional[datetime]) -> bool:
    if start_bound is None and end_bound is None:
        return True
    if moment == datetime.min.replace(tzinfo=timezone.utc):
        return False
    if start_bound is not None and moment < start_bound:
        return False
    return not (end_bound is not None and moment > end_bound)


def _needs_order_line_stamp(lines: Sequence[Mapping[str, Any]]) -> bool:
    return any(not _text(line, order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE) for line in lines)


def _text(row: Mapping[str, Any], *attributes: str) -> str:
    for attribute in attributes:
        value = row.get(attribute)
        if value is not None and str(value) != "":
            return str(value)
    return ""


def _order_line_selected(order: Mapping[str, Any], line: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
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
    start_bound, end_bound = _parse_date_window(filters)
    rows: List[Dict[str, Any]] = []
    for order in orders:
        lines = order_fulfillment_models.order_line_items(order)
        if not lines:
            continue
        order_moment, order_instant_iso = _order_instant_and_iso(order)
        if not _order_in_date_window(order_moment, start_bound, end_bound):
            continue
        stamp = _order_line_stamp(order) if _needs_order_line_stamp(lines) else ""
        for index, line in enumerate(lines):
            if _order_line_selected(order, line, filters):
                rows.append(_order_line_row(order, line, project, index, stamp, order_instant_iso=order_instant_iso))
    return rows


def _order_line_row(
    order: Mapping[str, Any],
    line: Mapping[str, Any],
    project: Callable[..., Dict[str, Any]],
    line_position: int,
    stamp: str,
    *,
    order_instant_iso: str,
) -> Dict[str, Any]:
    return {
        "sortKey": _order_line_position(order, line, line_position, stamp, order_instant_iso=order_instant_iso),
        "stamp": stamp,
        "fact": project(order, line),
    }


def _order_line_position(
    order: Mapping[str, Any],
    line: Mapping[str, Any],
    line_position: int,
    stamp: str,
    *,
    order_instant_iso: Optional[str] = None,
) -> Tuple[str, str, str, int, str]:
    if order_instant_iso is None:
        order_date = _text(order, ORDER_DATE_ATTRIBUTE, ORDER_CREATED_AT_ATTRIBUTE)
        order_instant_iso = _order_sort_instant(order_date).astimezone(timezone.utc).isoformat()
    line_id = _text(line, order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE)
    return (
        order_instant_iso,
        str(order.get(order_fulfillment_models.ORDER_ID_ATTRIBUTE) or ""),
        line_id,
        0 if line_id else line_position,
        stamp if not line_id else "",
    )


def _order_line_stamp(order: Mapping[str, Any]) -> str:
    identities = [
        f"{_text(line, order_fulfillment_models.LINE_ITEM_ID_ATTRIBUTE)}"
        f"#{_text(line, order_fulfillment_models.PRODUCT_ID_ATTRIBUTE)}"
        for line in order_fulfillment_models.order_line_items(order)
    ]
    return hashlib.sha256("|".join(identities).encode("utf-8")).hexdigest()[:_LINE_STAMP_CHARS]


def _page_order_line_rows(rows: List[Dict[str, Any]], scope: str, event: Dict[str, Any]) -> Dict[str, Any]:
    rows.sort(key=lambda row: row["sortKey"], reverse=True)
    _reject_stale_line_boundary(rows, scope, event)
    page: Dict[str, Any] = paginate_keyset_page(
        rows, key_of=lambda row: row["sortKey"], scope=scope, page=_uc.page_argument(event)
    )
    page["items"] = [row["fact"] for row in page["items"]]
    return page


def _reject_stale_line_boundary(rows: List[Dict[str, Any]], scope: str, event: Dict[str, Any]) -> None:
    cursor = parse_page_cursor(_uc.page_argument(event))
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
        "pricePerUnitCents": show_and_sell_sale_models.dollars_to_cents(line.get(LINE_PRICE_ATTRIBUTE)),
        "subtotalCents": show_and_sell_sale_models.dollars_to_cents(line.get(LINE_SUBTOTAL_ATTRIBUTE)),
        "orderTotalCents": show_and_sell_sale_models.dollars_to_cents(order.get(ORDER_TOTAL_ATTRIBUTE)),
        "orderDate": _text(order, ORDER_DATE_ATTRIBUTE, ORDER_CREATED_AT_ATTRIBUTE),
        "fulfillmentVersion": number(order.get(order_fulfillment_models.FULFILLMENT_VERSION_ATTRIBUTE) or 0),
    }


def _admin_order_line_payload(order: Mapping[str, Any], line: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        **_order_line_scope(order, line),
        "customerName": _text(order, ORDER_CUSTOMER_NAME_ATTRIBUTE),
        "customerPhone": order.get(ORDER_CUSTOMER_PHONE_ATTRIBUTE),
        "customerAddress": order.get(ORDER_CUSTOMER_ADDRESS_ATTRIBUTE),
        "paymentMethod": _text(order, ORDER_PAYMENT_METHOD_ATTRIBUTE),
        "orderTotalCents": show_and_sell_sale_models.dollars_to_cents(order.get(ORDER_TOTAL_ATTRIBUTE)),
    }


def _participant_order_line_payload(order: Mapping[str, Any], line: Mapping[str, Any]) -> Dict[str, Any]:
    return _order_line_scope(order, line)


def _order_line_boundary(scope: str, page: Optional[Mapping[str, Any]]) -> Optional[List[Any]]:
    """Decode and validate the five-element line position a cursor carries.

    ``decode_keyset_cursor`` accepts any non-empty list of scalars; indexing a
    truncated boundary here would fail as an ``IndexError`` rather than the
    ``INVALID_INPUT`` a malformed cursor gets everywhere else.
    """
    boundary = decode_keyset_cursor(scope, parse_page_cursor(page))
    if boundary is None:
        return None
    if (
        len(boundary) != _LINE_POSITION_WIDTH
        or not all(isinstance(boundary[i], str) for i in (0, 1, 2, _LINE_POSITION_STAMP))
        or not isinstance(boundary[_LINE_POSITION_INDEX], int)
        or isinstance(boundary[_LINE_POSITION_INDEX], bool)
        or boundary[_LINE_POSITION_INDEX] < 0
    ):
        raise AppError(ErrorCode.INVALID_INPUT, "page.cursor is not a valid cursor")
    return list(boundary)


def _order_line_sort_bounds(
    filters: Mapping[str, Any], boundary: Optional[List[Any]]
) -> Tuple[Optional[str], Optional[str]]:
    start_at, end_at = filters["startAt"], filters["endAt"]
    lower = None if start_at is None else order_fulfillment_models.build_order_sort_key(start_at, "")
    upper = None if end_at is None else f"{order_fulfillment_models.build_order_sort_key(end_at, '')}\uffff"
    if boundary is not None:
        boundary_key = order_fulfillment_models.build_order_sort_key(boundary[0], boundary[1])
        upper = boundary_key if upper is None else min(upper, boundary_key)
    return lower, upper


def _reject_stale_order_boundary(unit_campaign_id: str, boundary: Optional[List[Any]]) -> None:
    if boundary is None or not boundary[_LINE_POSITION_STAMP]:
        return
    order_id = str(boundary[_LINE_POSITION_ORDER])
    order = order_fulfillment_models.lookup_order_by_id(order_id)
    if not order or str(order.get(order_fulfillment_models.UNIT_CAMPAIGN_ID_ATTRIBUTE) or "") != unit_campaign_id:
        return
    if _order_line_stamp(order) != str(boundary[_LINE_POSITION_STAMP]):
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"page.cursor named a line that {order_id} no longer holds; start the report again",
            details={"subcode": "CURSOR_STALE", "orderId": order_id},
        )


def _selected_order_line_rows(
    order: Mapping[str, Any],
    filters: Mapping[str, Any],
    boundary: Optional[List[Any]],
    *,
    start_bound: Optional[datetime],
    end_bound: Optional[datetime],
) -> List[Dict[str, Any]]:
    lines = order_fulfillment_models.order_line_items(order)
    if not lines:
        return []
    order_moment, order_instant_iso = _order_instant_and_iso(order)
    if not _order_in_date_window(order_moment, start_bound, end_bound):
        return []
    stamp = _order_line_stamp(order) if _needs_order_line_stamp(lines) else ""
    selected = [
        _order_line_row(order, line, _admin_order_line_payload, index, stamp, order_instant_iso=order_instant_iso)
        for index, line in enumerate(lines)
        if _order_line_selected(order, line, filters)
    ]
    if boundary is not None:
        selected = [row for row in selected if list(row["sortKey"]) < boundary]
    selected.sort(key=lambda row: row["sortKey"], reverse=True)
    return selected


def _report_scout_campaign_ids(unit_campaign_id: str, campaign_id: Optional[str]) -> List[str]:
    if campaign_id is not None:
        return [campaign_id]
    return sorted(
        {
            str(scoped)
            for row in unit_campaign_models.list_memberships(unit_campaign_id)
            if (scoped := row.get("campaignId")) is not None
        }
    )


def _reject_incomplete_order_index(unit_campaign_id: str, campaign_id: Optional[str]) -> None:
    for scoped_campaign_id in _report_scout_campaign_ids(unit_campaign_id, campaign_id):
        if order_fulfillment_models.scout_campaign_has_unindexed_joined_orders(scoped_campaign_id, unit_campaign_id):
            raise AppError(
                ErrorCode.CONFLICT,
                "The reporting index for this Unit Campaign is missing one or more older joined Orders; "
                "refresh or reindex before running this report",
                details={"subcode": "ORDER_INDEX_INCOMPLETE", "campaignId": scoped_campaign_id},
            )


def _validate_order_line_walk_start(
    unit_campaign_id: str,
    campaign_id: Optional[str],
    boundary: Optional[List[Any]],
) -> None:
    if boundary is None:
        _reject_incomplete_order_index(unit_campaign_id, campaign_id)
    else:
        _reject_stale_order_boundary(unit_campaign_id, boundary)


def _unit_campaign_order_lines(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign = campaign_admin_guard(event, caller_id, "unitCampaignId")
    unit_campaign_id = str(campaign["unitCampaignId"])
    filters = _order_line_filters(event)
    scope = _order_line_cursor_scope(UNIT_CAMPAIGN_ORDER_LINES_FIELD, (unit_campaign_id,), filters)
    page_argument = _uc.page_argument(event)
    limit = parse_page_limit(page_argument)
    boundary = _order_line_boundary(scope, page_argument)
    _validate_order_line_walk_start(unit_campaign_id, filters["campaignId"], boundary)
    lower_key, upper_key = _order_line_sort_bounds(filters, boundary)
    if lower_key is not None and upper_key is not None and lower_key > upper_key:
        return {"items": [], "pageInfo": {"endCursor": None, "hasNextPage": False}}

    page_size = limit + 2 if boundary is not None else limit + 1
    collected: List[Dict[str, Any]] = []
    orders = order_fulfillment_models.iter_unit_campaign_order_rows(
        unit_campaign_id,
        lower_sort_key=lower_key,
        upper_sort_key=upper_key,
        campaign_id=filters["campaignId"],
        profile_id=filters["profileId"],
        page_size=page_size,
    )
    start_bound, end_bound = _parse_date_window(filters)
    for order in orders:
        collected.extend(
            _selected_order_line_rows(order, filters, boundary, start_bound=start_bound, end_bound=end_bound)
        )
        if len(collected) >= limit + 1:
            break

    window = collected[:limit]
    has_more = len(collected) > limit
    end_cursor = encode_keyset_cursor(scope, window[-1]["sortKey"]) if has_more and window else None
    return {"items": [row["fact"] for row in window], "pageInfo": {"endCursor": end_cursor, "hasNextPage": has_more}}


def _scout_campaign_order_lines(event: Dict[str, Any], caller_id: str) -> Dict[str, Any]:
    campaign_id, unit_campaign_id, profiles = scout_campaign_read_scope(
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
    return route_unit_event(event, _INVENTORY_RESOLVERS)
