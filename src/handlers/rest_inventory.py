from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

from .inventory_fulfillment_ops import (
    _actor_label,
    _idempotency_replay,
    _load_and_verify_custody_for_debit,
    _load_uc_members,
    _optional_expected_version,
    _parse_limit,
    _require_dict_body,
    _require_non_blank_str,
    _resolve_uc_admin,
)
from .inventory_fulfillment_ops import (
    fulfill_unit_order as fulfill_unit_order,
)
from .inventory_fulfillment_ops import (
    list_unit_orders as list_unit_orders,
)
from .inventory_fulfillment_ops import (
    reverse_unit_order_fulfillment as reverse_unit_order_fulfillment,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.handlers.ui_inventory import register_ui_routes
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils import ids, unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, Router, json_response
    from src.utils.logging import get_logger
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from handlers.ui_inventory import register_ui_routes
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils import ids, unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from utils.logging import get_logger
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..handlers.ui_inventory import register_ui_routes
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils import ids, unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, Router, json_response
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items

logger = get_logger(__name__)
router = Router()

_UNIT_ORDERS_GSI = "unitCampaignId-orderSortKey-index"


def _require_profile_id(raw: Any) -> str:
    cleaned = _require_non_blank_str(raw, "profileId")
    normalized = ids.ensure_profile_id(cleaned)
    if not normalized or not ids.is_safe_id_part(ids.strip_prefix(normalized)):
        raise AppError(ErrorCode.INVALID_INPUT, "profileId is invalid")
    return normalized


_require_product_id = ledger.require_product_id
_load_catalog = ledger.load_catalog
_catalog_products_map = ledger.catalog_products_map


def _require_catalog_product(catalog_id: str, raw_product_id: Any) -> dict[str, Any]:
    product_id = _require_product_id(raw_product_id)
    catalog = _load_catalog(catalog_id)
    product = _catalog_products_map(catalog).get(product_id)
    if product is None:
        raise AppError(ErrorCode.INVALID_INPUT, "Unknown productId for this Unit Campaign catalog")
    return product


def _decode_movement_cursor(token: str | None, unit_campaign_pk: str) -> dict[str, str] | None:
    decoded = unit_auth.decode_cursor_dict(token, {"pk", "sk"})
    if decoded is None:
        return None
    if decoded["pk"] != unit_campaign_pk or not decoded["sk"].startswith("MOV#") or len(decoded["sk"]) <= 4:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return decoded


def _format_balance(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "productId": str(item["productId"]),
        "kernelPhysicalQty": ledger.as_int(item.get("kernelPhysicalQty")),
        "soldInPossessionQty": ledger.as_int(item.get("soldInPossessionQty")),
        "councilOnOrderQty": ledger.as_int(item.get("councilOnOrderQty")),
        "version": ledger.as_int(item.get("version")),
        "updatedAt": str(item.get("updatedAt", "")),
    }


def _format_custody(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "profileId": str(item["profileId"]),
        "campaignId": str(item.get("campaignId", "")),
        "productId": str(item["productId"]),
        "withScoutQty": ledger.as_int(item.get("withScoutQty")),
        "version": ledger.as_int(item.get("version")),
        "updatedAt": str(item.get("updatedAt", "")),
    }


def _load_member_item(unit_campaign_pk: str, profile_id: str) -> dict[str, Any]:
    item = tables.units.get_item(
        Key={"pk": unit_campaign_pk, "sk": f"MEMBER#{profile_id}"},
        ConsistentRead=True,
    ).get("Item")
    if not isinstance(item, Mapping):
        raise AppError(ErrorCode.NOT_FOUND, "Scout membership not found")
    return dict(item)


def _inventory_profile_ids(
    raw_members: Sequence[Mapping[str, Any]],
    custody_rows: Sequence[Mapping[str, Any]],
) -> set[str]:
    profile_ids = {str(member["profileId"]) for member in raw_members if member.get("profileId")}
    profile_ids.update(str(row["profileId"]) for row in custody_rows if row.get("profileId"))
    return profile_ids


def _add_order_line_unfulfilled(totals: dict[str, int], line: Any) -> None:
    if not isinstance(line, Mapping) or not line.get("productId"):
        return
    remaining = max(0, ledger.as_int(line.get("quantity")) - ledger.as_int(line.get("fulfilledQuantity")))
    if remaining > 0:
        product_id = str(line["productId"])
        totals[product_id] = totals.get(product_id, 0) + remaining


def _aggregate_unfulfilled_orders(orders: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for order in orders:
        for line in order.get("lineItems") or []:
            _add_order_line_unfulfilled(totals, line)
    return totals


def _ordered_product_ids(
    catalog_products: Mapping[str, Mapping[str, Any]],
    extra_ids: Sequence[str],
) -> list[str]:
    ordered = sorted(
        catalog_products.keys(),
        key=lambda pid: (
            ledger.as_int(catalog_products[pid].get("sortOrder")),
            str(catalog_products[pid].get("productName", "")).casefold(),
            pid,
        ),
    )
    seen = set(ordered)
    extras = sorted({pid for pid in extra_ids if pid not in seen})
    return [*ordered, *extras]


def _member_sort_key(member: Mapping[str, Any]) -> tuple[int, str, str]:
    status_rank = 0 if member["status"] == "ACTIVE" else 1
    return status_rank, str(member["sellerName"]).casefold(), str(member["profileId"])


def _format_members_list(
    raw_members: Sequence[Mapping[str, Any]],
    live_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    members = [
        {
            "profileId": str(row["profileId"]),
            "campaignId": str(row.get("campaignId", "")),
            "sellerName": live_names.get(str(row["profileId"])) or str(row.get("sellerName") or row["profileId"]),
            "status": str(row.get("status", "ACTIVE")),
            "version": ledger.as_int(row.get("version"), 1),
            "joinedAt": str(row.get("joinedAt", "")),
        }
        for row in raw_members
        if row.get("profileId")
    ]
    members.sort(key=_member_sort_key)
    return members


def _format_custody_item(
    row: Mapping[str, Any],
    qty: int,
    members_by_pid: Mapping[str, Mapping[str, Any]],
    live_names: Mapping[str, str],
    product_names: Mapping[str, str],
) -> dict[str, Any]:
    profile_id = str(row["profileId"])
    product_id = str(row["productId"])
    member = members_by_pid.get(profile_id, {})
    seller_name = live_names.get(profile_id) or str(member.get("sellerName") or profile_id)
    return {
        "profileId": profile_id,
        "campaignId": str(row.get("campaignId", "")),
        "sellerName": seller_name,
        "memberStatus": str(member.get("status", "REMOVED")),
        "productId": product_id,
        "productName": product_names.get(product_id, product_id),
        "withScoutQty": qty,
        "version": ledger.as_int(row.get("version")),
    }


def _format_custody_list(
    custody_rows: Sequence[Mapping[str, Any]],
    members_by_pid: Mapping[str, Mapping[str, Any]],
    live_names: Mapping[str, str],
    product_names: Mapping[str, str],
) -> list[dict[str, Any]]:
    items = [
        _format_custody_item(row, qty, members_by_pid, live_names, product_names)
        for row in custody_rows
        if (qty := ledger.as_int(row.get("withScoutQty"))) > 0
    ]
    items.sort(
        key=lambda item: (
            0 if item["memberStatus"] == "ACTIVE" else 1,
            str(item["sellerName"]).casefold(),
            str(item["productName"]).casefold(),
        )
    )
    return items


def _sum_custody_by_product(custody_rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in custody_rows:
        product_id = str(row["productId"])
        totals[product_id] = totals.get(product_id, 0) + max(0, ledger.as_int(row.get("withScoutQty")))
    return totals


def _build_product_positions(
    catalog_products: Mapping[str, Mapping[str, Any]],
    product_ids: Sequence[str],
    product_names: Mapping[str, str],
    balances: Mapping[str, inv_d.ProductBalance],
    assigned_open: Mapping[str, int],
    with_scout_by_product: Mapping[str, int],
    unfulfilled_orders: Mapping[str, int],
    we_owe_remaining: Mapping[str, int],
    we_owe_reserved: Mapping[str, int],
) -> list[dict[str, Any]]:
    return [
        {
            **inv_d.compute_product_position(
                product_id=pid,
                product_name=product_names[pid],
                price_cents=ledger.as_int(catalog_products.get(pid, {}).get("priceCents")),
                balance=balances.get(pid),
                assigned_open_qty=assigned_open.get(pid, 0),
                with_scout_qty=with_scout_by_product.get(pid, 0),
                unfulfilled_individual_order_qty=unfulfilled_orders.get(pid, 0),
                open_we_owe_remaining_qty=we_owe_remaining.get(pid, 0),
                open_we_owe_reserved_qty=we_owe_reserved.get(pid, 0),
            ).to_dict(),
            "inCatalog": pid in catalog_products,
        }
        for pid in product_ids
    ]


def _product_name_lookup(
    catalog_products: Mapping[str, Mapping[str, Any]],
    product_ids: Sequence[str],
) -> dict[str, str]:
    return {pid: str(catalog_products.get(pid, {}).get("productName") or pid) for pid in product_ids}


def get_unit_campaign_inventory(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    unit_meta, unit_campaign = _resolve_uc_admin(req, verified_uc)
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    catalog = _load_catalog(str(unit_campaign["catalogId"]))
    catalog_products = _catalog_products_map(catalog)
    ledger_rows = [
        *ledger.query_ledger_prefix(unit_campaign_pk, "BAL#"),
        *ledger.query_ledger_prefix(unit_campaign_pk, "CUSTODY#"),
        *ledger.query_ledger_prefix(unit_campaign_pk, "ALLOC#"),
        *ledger.query_ledger_prefix(unit_campaign_pk, "WE_OWE#"),
    ]
    orders = query_all_items(
        tables.orders,
        {
            "IndexName": _UNIT_ORDERS_GSI,
            "KeyConditionExpression": Key("unitCampaignId").eq(unit_campaign_pk),
            "ProjectionExpression": "lineItems",
        },
    )
    raw_members = _load_uc_members(unit_campaign_pk)
    balances, custody_rows, assigned_open, we_owe_remaining, we_owe_reserved = ledger.partition_ledger_rows(ledger_rows)
    live_names = unit_auth.hydrate_live_seller_names(
        raw_members, profile_ids=_inventory_profile_ids(raw_members, custody_rows)
    )
    members = _format_members_list(raw_members, live_names)
    members_by_pid = {member["profileId"]: member for member in members}
    unfulfilled_orders = _aggregate_unfulfilled_orders(orders)
    with_scout_by_product = _sum_custody_by_product(custody_rows)
    extra_product_ids = [
        *balances.keys(),
        *with_scout_by_product.keys(),
        *unfulfilled_orders.keys(),
        *assigned_open.keys(),
        *we_owe_remaining.keys(),
    ]
    product_ids = _ordered_product_ids(catalog_products, extra_product_ids)
    product_names = _product_name_lookup(catalog_products, product_ids)
    products = _build_product_positions(
        catalog_products,
        product_ids,
        product_names,
        balances,
        assigned_open,
        with_scout_by_product,
        unfulfilled_orders,
        we_owe_remaining,
        we_owe_reserved,
    )
    council_need_basis = str(unit_meta.get("councilNeedBasis", "PHYSICAL_STOCK"))
    return json_response(
        {
            "unit": {
                "unitId": str(unit_meta["unitId"]),
                "displayName": str(unit_meta.get("displayName", "")),
                "councilNeedBasis": council_need_basis,
                "timezone": str(unit_meta.get("timezone", "America/Denver")),
            },
            "unitCampaign": {
                "unitCampaignId": unit_campaign_pk,
                "unitId": str(unit_campaign["unitId"]),
                "campaignName": str(unit_campaign.get("campaignName", "")),
                "campaignYear": ledger.as_int(unit_campaign.get("campaignYear")),
                "catalogId": str(unit_campaign["catalogId"]),
                "catalogName": str(catalog.get("catalogName", "")),
                "isActive": unit_campaign.get("isActive", True) is not False,
                "version": ledger.as_int(unit_campaign.get("version"), 1),
            },
            "councilNeedBasis": council_need_basis,
            "products": products,
            "custodyBalances": _format_custody_list(custody_rows, members_by_pid, live_names, product_names),
            "members": members,
        }
    )


def record_receipt(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_check = ledger.prepare_idempotency_check(
        req.caller_account_id, "recordReceipt", unit_campaign_pk, idempotency_key, body
    )
    replay = _idempotency_replay(idem_check)
    if replay is not None:
        return json_response(replay, status_code=201)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    ledger.assert_version_matches(balance.version, expected_version)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    if expected_version == 0:
        balance_item = ledger.append_balance_put(
            uow, unit_campaign_pk, product_id, kernel_physical_qty=quantity, council_on_order_qty=0, now=now
        )
    else:
        balance_item = ledger.append_balance_delta_update(
            uow, unit_campaign_pk, balance, quantity_delta=quantity, now=now
        )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="RECEIPT",
        product_id=product_id,
        quantity_delta=quantity,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="recordReceipt",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": ledger.format_movement(movement_item)},
        idempotency_check=idem_check,
    )
    return json_response(result, status_code=201)


def _write_balance_adjustment(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    product_id: str,
    quantity_delta: int,
    expected_version: int,
    now: str,
) -> dict[str, Any]:
    if expected_version == 0:
        return ledger.append_balance_put(
            uow, unit_campaign_pk, product_id, kernel_physical_qty=quantity_delta, council_on_order_qty=0, now=now
        )
    return ledger.append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=quantity_delta, now=now)


def _log_negative_adjustment(
    req: HttpRequest,
    unit_campaign_pk: str,
    result: Mapping[str, Any],
    movement_id: str,
    product_id: str,
    quantity_delta: int,
) -> None:
    movement = result.get("movement")
    if quantity_delta < 0 and isinstance(movement, Mapping) and movement.get("movementId") == movement_id:
        logger.info(
            "INVENTORY_NEGATIVE_ADJUSTMENT",
            actor_sub=req.caller_sub,
            unitCampaignId=unit_campaign_pk,
            movementId=movement_id,
            productId=product_id,
            quantityDelta=quantity_delta,
        )


def record_adjustment(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity_delta = inv_d.validate_non_zero_delta(body.get("quantityDelta"), label="quantityDelta")
    reason = inv_d.validate_reason(body.get("reason"), required=True)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_check = ledger.prepare_idempotency_check(
        req.caller_account_id, "recordAdjustment", unit_campaign_pk, idempotency_key, body
    )
    replay = _idempotency_replay(idem_check)
    if replay is not None:
        return json_response(replay, status_code=201)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    ledger.assert_version_matches(balance.version, expected_version)
    if quantity_delta < 0:
        ledger.assert_sellable_available(balance, -quantity_delta)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    balance_item = _write_balance_adjustment(
        uow,
        unit_campaign_pk,
        balance,
        product_id=product_id,
        quantity_delta=quantity_delta,
        expected_version=expected_version,
        now=now,
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="ADJUSTMENT",
        product_id=product_id,
        quantity_delta=quantity_delta,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="recordAdjustment",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": ledger.format_movement(movement_item)},
        idempotency_check=idem_check,
    )
    _log_negative_adjustment(
        req, unit_campaign_pk, result, str(movement_item["movementId"]), product_id, quantity_delta
    )
    return json_response(result, status_code=201)


def _append_council_on_order_write(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    expected_version: int,
    new_qty: int,
    now: str,
) -> dict[str, Any]:
    if expected_version == 0:
        return ledger.append_balance_put(
            uow, unit_campaign_pk, balance.product_id, kernel_physical_qty=0, council_on_order_qty=new_qty, now=now
        )
    cond_expr, cond_vals = expected_version_condition(expected_version)
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": unit_campaign_pk, "sk": ledger.balance_sk(balance.product_id)},
        "SET councilOnOrderQty = :qty, version = version + :one, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values={**cond_vals, ":qty": new_qty, ":one": 1, ":now": now},
    )
    return {
        "productId": balance.product_id,
        "kernelPhysicalQty": balance.kernel_physical_qty,
        "soldInPossessionQty": balance.sold_in_possession_qty,
        "councilOnOrderQty": new_qty,
        "version": expected_version + 1,
        "updatedAt": now,
    }


def update_council_on_order(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity_delta = inv_d.validate_non_zero_delta(body.get("quantityDelta"), label="quantityDelta")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    expected_version = inv_d.validate_expected_version(body.get("expectedVersion"), default=0)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_check = ledger.prepare_idempotency_check(
        req.caller_account_id, "updateCouncilOnOrder", unit_campaign_pk, idempotency_key, body
    )
    replay = _idempotency_replay(idem_check)
    if replay is not None:
        return json_response(replay)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    ledger.assert_version_matches(balance.version, expected_version)
    new_qty = balance.council_on_order_qty + quantity_delta
    if new_qty < 0:
        raise AppError(
            ErrorCode.CONFLICT,
            "Council on order quantity cannot go below zero",
            details={"subcode": "INSUFFICIENT_COUNCIL_ON_ORDER"},
        )
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    balance_item = _append_council_on_order_write(
        uow, unit_campaign_pk, balance, expected_version=expected_version, new_qty=new_qty, now=now
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="COUNCIL_ON_ORDER_ADJUSTMENT",
        product_id=product_id,
        quantity_delta=quantity_delta,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
        council_on_order_delta=quantity_delta,
        new_council_on_order_qty=new_qty,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="updateCouncilOnOrder",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={"balance": _format_balance(balance_item), "movement": ledger.format_movement(movement_item)},
        idempotency_check=idem_check,
    )
    return json_response(result)


def _validate_active_issue_member(
    unit_campaign_pk: str,
    profile_id: str,
) -> dict[str, Any]:
    member = _load_member_item(unit_campaign_pk, profile_id)
    if member.get("status") != "ACTIVE":
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot issue custody to a removed Scout",
            details={"subcode": "SCOUT_NOT_ACTIVE"},
        )
    return member


def _write_custody_issue_item(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    custody: Mapping[str, Any] | None,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    *,
    quantity: int,
    now: str,
) -> dict[str, Any]:
    if custody is None:
        return ledger.append_custody_put(
            uow, unit_campaign_pk, profile_id, campaign_id, product_id, quantity=quantity, now=now
        )
    return ledger.append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=quantity, now=now)


def _write_return_balance_item(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    balance: inv_d.ProductBalance,
    *,
    expected_balance_version: int,
    quantity: int,
    now: str,
) -> dict[str, Any]:
    if expected_balance_version == 0:
        return ledger.append_balance_put(
            uow, unit_campaign_pk, balance.product_id, kernel_physical_qty=quantity, council_on_order_qty=0, now=now
        )
    return ledger.append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=quantity, now=now)


def issue_custody(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    profile_id = _require_profile_id(body.get("profileId"))
    product = _require_catalog_product(str(unit_campaign["catalogId"]), body.get("productId"))
    product_id = str(product["productId"])
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    expected_balance_version = inv_d.validate_expected_version(
        body.get("expectedBalanceVersion"), label="expectedBalanceVersion", default=0
    )
    explicit_custody_version = _optional_expected_version(body.get("expectedCustodyVersion"), "expectedCustodyVersion")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_check = ledger.prepare_idempotency_check(
        req.caller_account_id, "issueCustody", unit_campaign_pk, idempotency_key, body
    )
    replay = _idempotency_replay(idem_check)
    if replay is not None:
        return json_response(replay, status_code=201)
    member = _validate_active_issue_member(unit_campaign_pk, profile_id)
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    custody = ledger.get_ledger_item(unit_campaign_pk, ledger.custody_sk(profile_id, product_id))
    actual_custody_version = ledger.custody_item_version(custody)
    expected_custody_version = actual_custody_version if explicit_custody_version is None else explicit_custody_version
    ledger.assert_version_matches(balance.version, expected_balance_version)
    ledger.assert_version_matches(actual_custody_version, expected_custody_version)
    assigned_open_qty, open_alloc_rows = ledger.load_open_allocations_for_product(unit_campaign_pk, product_id)
    ledger.assert_unassigned_available(balance, assigned_open_qty, quantity)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    ledger.append_open_alloc_condition_checks(uow, unit_campaign_pk, open_alloc_rows)
    balance_item = ledger.append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=-quantity, now=now)
    custody_item = _write_custody_issue_item(
        uow,
        unit_campaign_pk,
        custody,
        profile_id,
        str(member["campaignId"]),
        product_id,
        quantity=quantity,
        now=now,
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="CUSTODY_ISSUE",
        product_id=product_id,
        quantity_delta=-quantity,
        actor_account_id=req.caller_account_id,
        actor_label=_actor_label(req),
        reason=reason,
        occurred_at=now,
        profile_id=profile_id,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="issueCustody",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload={
            "balance": _format_balance(balance_item),
            "custody": _format_custody(custody_item),
            "movement": ledger.format_movement(movement_item),
        },
        idempotency_check=idem_check,
    )
    return json_response(result, status_code=201)


def _parse_custody_return_item(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise AppError(ErrorCode.INVALID_INPUT, "Each custody return item must be an object")
    return {
        "product_id": _require_product_id(raw.get("productId")),
        "quantity": inv_d.validate_positive_qty(raw.get("quantity"), label="quantity"),
        "expected_balance_version": inv_d.validate_expected_version(
            raw.get("expectedBalanceVersion"), label="expectedBalanceVersion", default=0
        ),
        "expected_custody_version": _optional_expected_version(
            raw.get("expectedCustodyVersion"), "expectedCustodyVersion"
        ),
    }


def _require_return_batch_list(raw_items: Any) -> list[Any]:
    if not isinstance(raw_items, list):
        raise AppError(ErrorCode.INVALID_INPUT, "items must be a list")
    if len(raw_items) < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "items must not be empty")
    if len(raw_items) > inv_d.MAX_CUSTODY_RETURN_BATCH_ITEMS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"items must contain at most {inv_d.MAX_CUSTODY_RETURN_BATCH_ITEMS} products",
        )
    return raw_items


def _parse_custody_return_items(body: Mapping[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    if "items" not in body:
        return [_parse_custody_return_item(body)], False
    raw_items = _require_return_batch_list(body.get("items"))
    items = [_parse_custody_return_item(entry) for entry in raw_items]
    product_ids = {str(item["product_id"]) for item in items}
    if len(product_ids) != len(items):
        raise AppError(ErrorCode.INVALID_INPUT, "items must contain distinct productId values")
    return items, True


def _append_custody_return_entry(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    profile_id: str,
    item: Mapping[str, Any],
    *,
    actor_id: str,
    actor_label: str,
    reason: str,
    now: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    product_id = str(item["product_id"])
    quantity = int(item["quantity"])
    expected_balance_version = int(item["expected_balance_version"])
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    ledger.assert_version_matches(balance.version, expected_balance_version)
    custody = _load_and_verify_custody_for_debit(
        unit_campaign_pk,
        profile_id,
        product_id,
        quantity,
        explicit_custody_version=item["expected_custody_version"],
    )
    custody_item = ledger.append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=-quantity, now=now)
    balance_item = _write_return_balance_item(
        uow,
        unit_campaign_pk,
        balance,
        expected_balance_version=expected_balance_version,
        quantity=quantity,
        now=now,
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="CUSTODY_RETURN",
        product_id=product_id,
        quantity_delta=quantity,
        actor_account_id=actor_id,
        actor_label=actor_label,
        reason=reason,
        occurred_at=now,
        profile_id=profile_id,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    return _format_balance(balance_item), _format_custody(custody_item), ledger.format_movement(movement_item)


def _custody_return_result(
    balances: list[dict[str, Any]],
    custodies: list[dict[str, Any]],
    movements: list[dict[str, Any]],
    *,
    is_batch: bool,
) -> dict[str, Any]:
    combined = {"balances": balances, "custodies": custodies, "movements": movements}
    if is_batch:
        return combined
    return {"balance": balances[0], "custody": custodies[0], "movement": movements[0], **combined}


def return_custody(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    body = _require_dict_body(req.json_body)
    profile_id = _require_profile_id(body.get("profileId"))
    items, is_batch = _parse_custody_return_items(body)
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_check = ledger.prepare_idempotency_check(
        req.caller_account_id, "returnCustody", unit_campaign_pk, idempotency_key, body
    )
    replay = _idempotency_replay(idem_check)
    if replay is not None:
        return json_response(replay, status_code=201)
    # Allow returning custody for both ACTIVE and REMOVED members, never non-members.
    _load_member_item(unit_campaign_pk, profile_id)
    now = ledger.utc_now_iso()
    uow = TransactUnitOfWork()
    actor_id = req.caller_account_id
    actor_label = _actor_label(req)
    balances: list[dict[str, Any]] = []
    custodies: list[dict[str, Any]] = []
    movements: list[dict[str, Any]] = []
    for item in items:
        bal_out, custody_out, mov_out = _append_custody_return_entry(
            uow,
            unit_campaign_pk,
            profile_id,
            item,
            actor_id=actor_id,
            actor_label=actor_label,
            reason=reason,
            now=now,
        )
        balances.append(bal_out)
        custodies.append(custody_out)
        movements.append(mov_out)
    result = ledger.commit_uow(
        uow,
        actor_id=actor_id,
        operation="returnCustody",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=body,
        result_payload=_custody_return_result(balances, custodies, movements, is_batch=is_batch),
        idempotency_check=idem_check,
    )
    return json_response(result, status_code=201)


@dataclass(frozen=True)
class _MovementFilter:
    product_id: str | None
    movement_type: str | None
    profile_id: str | None
    start_sk: str
    end_sk: str


def _clean_movement_param(params: Mapping[str, str], key: str) -> str | None:
    raw = params.get(key)
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    return cleaned


def _movement_instant(raw: str, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} must be a valid ISO-8601 timestamp") from None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _optional_movement_instant(raw: str | None, label: str) -> datetime | None:
    return _movement_instant(raw, label) if raw is not None else None


def _validate_movement_window(start_dt: datetime | None, end_dt: datetime | None) -> None:
    if start_dt is None or end_dt is None:
        return
    if end_dt < start_dt:
        raise AppError(ErrorCode.INVALID_INPUT, "endAt must be greater than or equal to startAt")
    if end_dt - start_dt > timedelta(days=366):
        raise AppError(ErrorCode.INVALID_INPUT, "Movement time range cannot exceed 366 days")


def _movement_sk_bounds(params: Mapping[str, str]) -> tuple[str, str]:
    start_dt = _optional_movement_instant(_clean_movement_param(params, "startAt"), "startAt")
    end_dt = _optional_movement_instant(_clean_movement_param(params, "endAt"), "endAt")
    _validate_movement_window(start_dt, end_dt)
    lower = f"MOV#{start_dt.strftime('%Y-%m-%dT%H:%M:%S.%f')}" if start_dt is not None else "MOV#"
    upper = f"MOV#{end_dt.strftime('%Y-%m-%dT%H:%M:%S.%f')}\uffff" if end_dt is not None else "MOV#\uffff"
    return lower, upper


def _movement_filter(params: Mapping[str, str]) -> _MovementFilter:
    product_raw = _clean_movement_param(params, "productId")
    type_raw = _clean_movement_param(params, "movementType")
    profile_raw = _clean_movement_param(params, "profileId")
    start_sk, end_sk = _movement_sk_bounds(params)
    if type_raw is not None and type_raw not in inv_d.MOVEMENT_TYPES:
        raise AppError(ErrorCode.INVALID_INPUT, "movementType is invalid")
    return _MovementFilter(
        product_id=_require_product_id(product_raw) if product_raw is not None else None,
        movement_type=type_raw,
        profile_id=_require_profile_id(profile_raw) if profile_raw is not None else None,
        start_sk=start_sk,
        end_sk=end_sk,
    )


def _optional_filter_differs(actual: Any, expected: Any) -> bool:
    if expected is None:
        return False
    return bool(actual != expected)


def _movement_matches(movement: Mapping[str, Any], flt: _MovementFilter) -> bool:
    if _optional_filter_differs(movement["productId"], flt.product_id):
        return False
    if _optional_filter_differs(movement["movementType"], flt.movement_type):
        return False
    if _optional_filter_differs(movement.get("profileId"), flt.profile_id):
        return False
    return True


def _query_movements_page(
    unit_campaign_pk: str,
    limit: int,
    cursor: dict[str, str] | None,
    flt: _MovementFilter,
) -> dict[str, Any]:
    query_kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").between(flt.start_sk, flt.end_sk),
        "ScanIndexForward": False,
        "ConsistentRead": True,
        "Limit": limit,
    }
    if cursor is not None:
        query_kwargs["ExclusiveStartKey"] = cursor
    return dict(tables.unit_campaign_ledger.query(**query_kwargs))


def _collect_matching_movement_rows(
    rows: Sequence[Mapping[str, Any]],
    flt: _MovementFilter,
    limit: int,
    matched: list[dict[str, Any]],
) -> None:
    for row in rows:
        formatted = ledger.format_movement(row)
        if len(matched) < limit and _movement_matches(formatted, flt):
            matched.append(dict(row))


def _next_movement_page_cursor(response: Mapping[str, Any]) -> dict[str, str] | None:
    lek = response.get("LastEvaluatedKey")
    if not lek:
        return None
    return {"pk": str(lek["pk"]), "sk": str(lek["sk"])}


def _movement_next_cursor_key(matched: Sequence[Mapping[str, Any]], has_more: bool) -> dict[str, str] | None:
    if not has_more:
        return None
    return {"pk": str(matched[-1]["pk"]), "sk": str(matched[-1]["sk"])}


def _collect_filtered_movements(
    unit_campaign_pk: str,
    limit: int,
    start_key: dict[str, str] | None,
    flt: _MovementFilter,
) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    matched: list[dict[str, Any]] = []
    cursor = start_key
    while len(matched) < limit:
        response = _query_movements_page(unit_campaign_pk, limit, cursor, flt)
        _collect_matching_movement_rows(response.get("Items") or [], flt, limit, matched)
        cursor = _next_movement_page_cursor(response)
        if cursor is None:
            break
    next_key = _movement_next_cursor_key(matched, cursor is not None)
    return [ledger.format_movement(row) for row in matched], next_key


def list_movements(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    limit = _parse_limit(req)
    start_key = _decode_movement_cursor(req.query_params.get("nextToken"), unit_campaign_pk)
    flt = _movement_filter(req.query_params)
    rows, next_key = _collect_filtered_movements(unit_campaign_pk, limit, start_key, flt)
    return json_response(
        {
            "movements": rows,
            "nextToken": unit_auth.encode_cursor(next_key),
        }
    )


_ROUTE_TABLE = (
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}", get_unit_campaign_inventory),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/receipts", record_receipt),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/adjustments", record_adjustment),
    ("PATCH", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/council-on-order", update_council_on_order),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/issue", issue_custody),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/return", return_custody),
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/movements", list_movements),
    ("GET", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/unit-orders", list_unit_orders),
    ("POST", "/api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfill", fulfill_unit_order),
    (
        "POST",
        "/api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfillments/{fulfillmentId}/reverse",
        reverse_unit_order_fulfillment,
    ),
)

for _method, _pattern, _handler in _ROUTE_TABLE:
    router.route(_method, _pattern, auth="cognito", require_mfa=False, cache_control="no-store")(_handler)

register_ui_routes(router)

lambda_handler = router.as_lambda_handler()
