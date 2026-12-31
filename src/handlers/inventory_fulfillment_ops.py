from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import orders as ord_d
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork
    from src.utils import ids, unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
    from src.utils.logging import get_logger
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import orders as ord_d
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork
        from utils import ids, unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.logging import get_logger
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import orders as ord_d
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork
        from ..utils import ids, unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.logging import get_logger
        from ..utils.pagination import query_all_items

logger = get_logger(__name__)

_DEFAULT_PAGE_LIMIT = 50
_MAX_PAGE_LIMIT = 100
_UNIT_ORDERS_GSI = "unitCampaignId-orderSortKey-index"
_ORDER_ID_GSI = "orderId-index"
_ORDER_VERSION_MISMATCH_MSG = "Order fulfillment was modified concurrently — please refresh and try again"
_MOVEMENT_TYPES_BY_SOURCE = {
    "KERNEL_STOCK": "ORDER_FULFILLMENT_KERNEL_STOCK",
    "COUNCIL_DIRECT": "ORDER_FULFILLMENT_COUNCIL_DIRECT",
    "SCOUT_CUSTODY": "ORDER_FULFILLMENT_SCOUT_CUSTODY",
    "EXTERNAL_COUNCIL": "ORDER_FULFILLMENT_EXTERNAL_COUNCIL",
}
_ORDER_CURSOR_KEYS = ("unitCampaignId", "orderSortKey", "campaignId", "orderId")


def _require_dict_body(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return raw


def _require_non_blank_str(raw: Any, label: str) -> str:
    if not isinstance(raw, str) or ids.has_control_chars(raw) or not raw.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{label} is required")
    return raw.strip()


def _optional_expected_version(raw: Any, label: str) -> int | None:
    if raw is None:
        return None
    return inv_d.validate_expected_version(raw, label=label)


def _claim_text(claims: Mapping[str, Any], key: str) -> str:
    value = claims.get(key)
    return value.strip() if isinstance(value, str) else ""


def _actor_label(req: HttpRequest) -> str:
    # Read identity from Cognito claims directly so this role needs zero accounts-table access.
    full_name = f"{_claim_text(req.claims, 'given_name')} {_claim_text(req.claims, 'family_name')}".strip()
    for candidate in (full_name, _claim_text(req.claims, "name"), _claim_text(req.claims, "email")):
        if candidate:
            return candidate
    return str(req.caller_account_id)


def _resolve_uc_admin(
    req: HttpRequest,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if verified_uc is not None:
        return verified_uc
    assert req.caller_account_id is not None
    return unit_auth.verify_unit_campaign_admin(req.caller_account_id, req.path_params["unitCampaignId"])


def _parse_limit(req: HttpRequest) -> int:
    raw = req.query_params.get("limit")
    if raw is None or raw == "":
        return _DEFAULT_PAGE_LIMIT
    try:
        limit = int(raw)
    except ValueError:
        raise AppError(ErrorCode.INVALID_INPUT, "limit must be an integer") from None
    if not 1 <= limit <= _MAX_PAGE_LIMIT:
        raise AppError(ErrorCode.INVALID_INPUT, f"limit must be between 1 and {_MAX_PAGE_LIMIT}")
    return limit


def _load_uc_members(unit_campaign_pk: str) -> list[dict[str, Any]]:
    return query_all_items(
        tables.units,
        {
            "KeyConditionExpression": Key("pk").eq(unit_campaign_pk) & Key("sk").begins_with("MEMBER#"),
            "ConsistentRead": True,
        },
    )


def _idempotency_replay(idem_check: ledger.IdempotencyCheck | None) -> dict[str, Any] | None:
    return idem_check.replay if idem_check is not None else None


def _load_custody_row_for_debit(
    unit_campaign_pk: str,
    profile_id: str,
    product_id: str,
    explicit_custody_version: int | None,
) -> dict[str, Any]:
    try:
        return ledger.load_custody_for_debit(unit_campaign_pk, profile_id, product_id, 0)
    except AppError as exc:
        if exc.details.get("subcode") == "INSUFFICIENT_CUSTODY_STOCK" and explicit_custody_version:
            ledger.assert_version_matches(0, explicit_custody_version)
        raise


def _load_and_verify_custody_for_debit(
    unit_campaign_pk: str,
    profile_id: str,
    product_id: str,
    quantity: int,
    *,
    explicit_custody_version: int | None,
) -> dict[str, Any]:
    custody = _load_custody_row_for_debit(unit_campaign_pk, profile_id, product_id, explicit_custody_version)
    if explicit_custody_version is not None:
        ledger.assert_version_matches(ledger.as_int(custody.get("version")), explicit_custody_version)
    if ledger.as_int(custody.get("withScoutQty")) < quantity:
        raise AppError(
            ErrorCode.CONFLICT,
            "Insufficient Scout custody quantity",
            details={"subcode": "INSUFFICIENT_CUSTODY_STOCK"},
        )
    return custody


def _decode_order_cursor(token: str | None, unit_campaign_pk: str) -> dict[str, str] | None:
    decoded = unit_auth.decode_cursor_dict(token, {"unitCampaignId", "orderSortKey", "campaignId", "orderId"})
    if decoded is None:
        return None
    if decoded["unitCampaignId"] != unit_campaign_pk:
        raise AppError(ErrorCode.INVALID_INPUT, "Invalid nextToken")
    return decoded


def _query_order_key_by_suffix(unit_campaign_pk: str, suffix: str) -> dict[str, Any]:
    if not ids.is_safe_id_part(suffix):
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    rows = query_all_items(
        tables.orders,
        {
            "IndexName": _UNIT_ORDERS_GSI,
            "KeyConditionExpression": Key("unitCampaignId").eq(unit_campaign_pk),
            "ProjectionExpression": "campaignId, orderId",
        },
    )
    for row in rows:
        order_id = str(row.get("orderId", ""))
        if order_id and order_id.rpartition("#")[2] == suffix:
            return {"campaignId": str(row["campaignId"]), "orderId": order_id}
    raise AppError(ErrorCode.NOT_FOUND, "Order not found")


def _exact_order_key(order_id: str) -> dict[str, Any] | None:
    response = tables.orders.query(
        IndexName=_ORDER_ID_GSI,
        KeyConditionExpression=Key("orderId").eq(order_id),
        Limit=1,
    )
    items = response.get("Items")
    if not items:
        return None
    return {"campaignId": items[0]["campaignId"], "orderId": items[0]["orderId"]}


def _query_order_key(raw_order_id: str, unit_campaign_pk: str | None = None) -> dict[str, Any]:
    order_id = ids.ensure_order_id(raw_order_id.strip())
    if not order_id or not ids.strip_prefix(order_id):
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    key = _exact_order_key(order_id)
    if key is not None:
        return key
    if unit_campaign_pk is None:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    return _query_order_key_by_suffix(unit_campaign_pk, raw_order_id.strip())


def _load_unit_order(unit_campaign_pk: str, raw_order_id: str) -> dict[str, Any]:
    key = _query_order_key(raw_order_id, unit_campaign_pk)
    row = tables.orders.get_item(Key=key, ConsistentRead=True).get("Item")
    if not isinstance(row, Mapping) or row.get("unitCampaignId") != unit_campaign_pk:
        raise AppError(ErrorCode.NOT_FOUND, "Order not found")
    return dict(row)


def _order_version_condition(expected_version: int) -> tuple[str, dict[str, Any]]:
    if expected_version == 0:
        return (
            "attribute_exists(orderId) AND unitCampaignId = :uc_pk "
            "AND (attribute_not_exists(fulfillmentVersion) OR fulfillmentVersion = :expected_fv)",
            {":expected_fv": 0},
        )
    return (
        "attribute_exists(orderId) AND unitCampaignId = :uc_pk AND fulfillmentVersion = :expected_fv",
        {":expected_fv": expected_version},
    )


def _append_order_fulfillment_update(
    uow: TransactUnitOfWork,
    order: Mapping[str, Any],
    unit_campaign_pk: str,
    *,
    updated_lines: Sequence[Mapping[str, Any]],
    updated_fulfillments: Sequence[Mapping[str, Any]],
    expected_version: int,
    next_version: int,
    now: str,
) -> None:
    cond_expr, cond_vals = _order_version_condition(expected_version)
    cond_expr += " AND lineItems = :expected_lines"
    uow.update(
        tables.orders.table_name,
        {"campaignId": str(order["campaignId"]), "orderId": str(order["orderId"])},
        "SET lineItems = :lines, fulfillments = :fulfillments, fulfillmentVersion = :next_fv, updatedAt = :now",
        condition_expression=cond_expr,
        expression_attribute_values={
            **cond_vals,
            ":uc_pk": unit_campaign_pk,
            ":expected_lines": list(order.get("lineItems") or []),
            ":lines": [dict(line) for line in updated_lines],
            ":fulfillments": [dict(entry) for entry in updated_fulfillments],
            ":next_fv": next_version,
            ":now": now,
        },
    )


def _member_seller_names_map(raw_members: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    return {
        str(member["profileId"]): str(member.get("sellerName", "")) for member in raw_members if member.get("profileId")
    }


def _single_order_seller_names(unit_campaign_pk: str, profile_id: str) -> tuple[dict[str, str], dict[str, str]]:
    if not profile_id:
        return {}, {}
    member = tables.units.get_item(
        Key={"pk": unit_campaign_pk, "sk": f"MEMBER#{profile_id}"},
        ConsistentRead=True,
    ).get("Item")
    raw_members = [dict(member)] if isinstance(member, Mapping) else []
    live_names = unit_auth.hydrate_live_seller_names(raw_members, profile_ids=(profile_id,))
    return live_names, _member_seller_names_map(raw_members)


def _project_order_with_live_name(
    order: Mapping[str, Any],
    *,
    live_names: Mapping[str, str],
    member_names: Mapping[str, str],
) -> dict[str, Any]:
    profile_id = str(order.get("profileId", ""))
    fallback = member_names.get(profile_id, "")
    projected = ord_d.project_unit_order_redacted(order, seller_name_fallback=fallback)
    if profile_id in live_names:
        projected["sellerName"] = live_names[profile_id]
    return projected


def load_redacted_unit_order(unit_campaign_pk: str, raw_order_id: str) -> dict[str, Any] | None:
    try:
        order = _load_unit_order(unit_campaign_pk, raw_order_id)
    except AppError as exc:
        if exc.error_code == ErrorCode.NOT_FOUND:
            return None
        raise
    live_names, member_names = _single_order_seller_names(unit_campaign_pk, str(order.get("profileId", "")))
    return _project_order_with_live_name(order, live_names=live_names, member_names=member_names)


def _query_unit_orders_page(
    unit_campaign_pk: str,
    limit: int,
    start_key: Mapping[str, Any] | None,
) -> dict[str, Any]:
    query_kwargs: dict[str, Any] = {
        "IndexName": _UNIT_ORDERS_GSI,
        "KeyConditionExpression": Key("unitCampaignId").eq(unit_campaign_pk),
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if start_key is not None:
        query_kwargs["ExclusiveStartKey"] = start_key
    return dict(tables.orders.query(**query_kwargs))


def _require_campaign_filter(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    cid = ids.ensure_campaign_id(raw.strip())
    if not cid or not ids.is_safe_id_part(ids.strip_prefix(cid)):
        raise AppError(ErrorCode.INVALID_INPUT, "campaignId is invalid")
    return cid


def _append_matching_unit_orders(
    page_items: Sequence[Mapping[str, Any]],
    campaign_id: str | None,
    rows: list[Mapping[str, Any]],
) -> None:
    for row in page_items:
        if campaign_id is None or str(row.get("campaignId", "")) == campaign_id:
            rows.append(row)


def _next_order_page_cursor(response: Mapping[str, Any]) -> dict[str, Any] | None:
    lek = response.get("LastEvaluatedKey")
    if not lek:
        return None
    return dict(lek)


def _last_order_cursor_key(rows: Sequence[Mapping[str, Any]], has_more: bool) -> dict[str, str] | None:
    if not has_more:
        return None
    return {key: str(rows[-1].get(key, "")) for key in _ORDER_CURSOR_KEYS}


def _collect_unit_order_rows(
    unit_campaign_pk: str,
    limit: int,
    start_key: Mapping[str, Any] | None,
    campaign_id: str | None,
) -> tuple[list[Mapping[str, Any]], dict[str, str] | None]:
    rows: list[Mapping[str, Any]] = []
    cursor: Mapping[str, Any] | None = start_key
    while len(rows) < limit:
        response = _query_unit_orders_page(unit_campaign_pk, max(1, limit - len(rows)), cursor)
        page_items = response.get("Items") or []
        _append_matching_unit_orders(page_items, campaign_id, rows)
        cursor = _next_order_page_cursor(response)
        if cursor is None:
            break
    return rows[:limit], _last_order_cursor_key(rows, cursor is not None)


def _project_orders_page(unit_campaign_pk: str, rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    raw_members = _load_uc_members(unit_campaign_pk)
    order_profile_ids = [str(row["profileId"]) for row in rows if row.get("profileId")]
    live_names = unit_auth.hydrate_live_seller_names(raw_members, profile_ids=order_profile_ids)
    member_names = _member_seller_names_map(raw_members)
    return [_project_order_with_live_name(row, live_names=live_names, member_names=member_names) for row in rows]


def list_unit_orders(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    limit = _parse_limit(req)
    campaign_id = _require_campaign_filter(req.query_params.get("campaignId"))
    start_key = _decode_order_cursor(req.query_params.get("nextToken"), unit_campaign_pk)
    rows, last_key = _collect_unit_order_rows(unit_campaign_pk, limit, start_key, campaign_id)
    next_token = unit_auth.encode_cursor(last_key)
    if not rows:
        return json_response({"orders": [], "nextToken": next_token})
    return json_response({"orders": _project_orders_page(unit_campaign_pk, rows), "nextToken": next_token})


def _deduct_kernel_stock(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    product_id: str,
    quantity: int,
    *,
    explicit_balance_version: int | None,
    now: str,
) -> int:
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    expected_version = balance.version if explicit_balance_version is None else explicit_balance_version
    ledger.assert_version_matches(balance.version, expected_version)
    assigned_open_qty, open_alloc_rows = ledger.load_open_allocations_for_product(unit_campaign_pk, product_id)
    ledger.assert_unassigned_available(balance, assigned_open_qty, quantity)
    ledger.append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=-quantity, now=now)
    ledger.append_open_alloc_condition_checks(uow, unit_campaign_pk, open_alloc_rows)
    return -quantity


def _apply_fulfillment_stock_delta(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    plan: ord_d.LineFulfillmentPlan,
    *,
    explicit_balance_version: int | None,
    now: str,
) -> int:
    if plan.source != "KERNEL_STOCK":
        return 0
    return _deduct_kernel_stock(
        uow,
        unit_campaign_pk,
        plan.product_id,
        plan.quantity,
        explicit_balance_version=explicit_balance_version,
        now=now,
    )


def fulfill_unit_order(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    order = _load_unit_order(unit_campaign_pk, req.path_params["orderId"])
    body = _require_dict_body(req.json_body)
    line_item_id = _require_non_blank_str(body.get("lineItemId"), "lineItemId")
    source = inv_d.validate_manual_fulfillment_source(body.get("source"))
    quantity = inv_d.validate_positive_qty(body.get("quantity"), label="quantity")
    expected_fv = inv_d.validate_expected_version(
        body.get("expectedFulfillmentVersion"), label="expectedFulfillmentVersion"
    )
    explicit_balance_version = _optional_expected_version(body.get("expectedBalanceVersion"), "expectedBalanceVersion")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_payload = {"orderId": str(order["orderId"]), "body": body}
    idem_check = ledger.prepare_idempotency_check(
        req.caller_account_id, "fulfillOrder", unit_campaign_pk, idempotency_key, idem_payload
    )
    replay = _idempotency_replay(idem_check)
    if replay is not None:
        return json_response(replay)
    current_fv = ledger.as_int(order.get("fulfillmentVersion"))
    ledger.assert_version_matches(current_fv, expected_fv, _ORDER_VERSION_MISMATCH_MSG)
    now = ledger.utc_now_iso()
    actor_label = _actor_label(req)
    movement_id = str(uuid.uuid4())
    fulfillment_id = str(uuid.uuid4())
    plan = ord_d.plan_line_fulfillment(
        order,
        line_item_id=line_item_id,
        source=source,
        quantity=quantity,
        actor_account_id=req.caller_account_id,
        actor_label=actor_label,
        created_at=now,
        reason=reason,
        fulfillment_id=fulfillment_id,
        movement_id=movement_id,
    )
    uow = TransactUnitOfWork()
    _append_order_fulfillment_update(
        uow,
        order,
        unit_campaign_pk,
        updated_lines=plan.updated_lines,
        updated_fulfillments=plan.updated_fulfillments,
        expected_version=expected_fv,
        next_version=plan.next_fulfillment_version,
        now=now,
    )
    movement_delta = _apply_fulfillment_stock_delta(
        uow,
        unit_campaign_pk,
        plan,
        explicit_balance_version=explicit_balance_version,
        now=now,
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type=_MOVEMENT_TYPES_BY_SOURCE[plan.source],
        product_id=plan.product_id,
        quantity_delta=movement_delta,
        actor_account_id=req.caller_account_id,
        actor_label=actor_label,
        reason=reason,
        occurred_at=now,
        movement_id=movement_id,
        profile_id=str(order.get("profileId", "")),
        order_id=str(order["orderId"]),
        line_item_id=line_item_id,
        fulfillment_id=fulfillment_id,
        source=plan.source,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    updated_order = {
        **order,
        "lineItems": plan.updated_lines,
        "fulfillments": plan.updated_fulfillments,
        "fulfillmentVersion": plan.next_fulfillment_version,
    }
    live_names, member_names = _single_order_seller_names(unit_campaign_pk, str(order.get("profileId", "")))
    redacted_order = _project_order_with_live_name(updated_order, live_names=live_names, member_names=member_names)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="fulfillOrder",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=idem_payload,
        result_payload={"order": redacted_order, "fulfillment": plan.new_fulfillment},
        conflict_message=_ORDER_VERSION_MISMATCH_MSG,
        idempotency_check=idem_check,
    )
    return json_response(result)


def _restore_kernel_stock(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    product_id: str,
    quantity: int,
    *,
    explicit_balance_version: int | None,
    now: str,
) -> int:
    balance = ledger.balance_from_item(
        product_id, ledger.get_ledger_item(unit_campaign_pk, ledger.balance_sk(product_id))
    )
    expected_version = balance.version if explicit_balance_version is None else explicit_balance_version
    ledger.assert_version_matches(balance.version, expected_version)
    if expected_version == 0:
        ledger.append_balance_put(
            uow, unit_campaign_pk, product_id, kernel_physical_qty=quantity, council_on_order_qty=0, now=now
        )
    else:
        ledger.append_balance_delta_update(uow, unit_campaign_pk, balance, quantity_delta=quantity, now=now)
    return quantity


def _restore_custody_stock(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    profile_id: str,
    campaign_id: str,
    product_id: str,
    quantity: int,
    *,
    explicit_custody_version: int | None,
    now: str,
) -> int:
    custody = ledger.get_ledger_item(unit_campaign_pk, ledger.custody_sk(profile_id, product_id))
    actual_version = ledger.custody_item_version(custody)
    expected_version = actual_version if explicit_custody_version is None else explicit_custody_version
    ledger.assert_version_matches(actual_version, expected_version)
    if custody is None:
        ledger.append_custody_put(
            uow, unit_campaign_pk, profile_id, campaign_id, product_id, quantity=quantity, now=now
        )
    else:
        ledger.append_custody_delta_update(uow, unit_campaign_pk, custody, quantity_delta=quantity, now=now)
    return quantity


def _apply_reversal_stock_delta(
    uow: TransactUnitOfWork,
    unit_campaign_pk: str,
    order: Mapping[str, Any],
    plan: ord_d.ReversalPlan,
    *,
    explicit_balance_version: int | None,
    explicit_custody_version: int | None,
    now: str,
) -> int:
    if plan.stock_restore_source == "KERNEL_STOCK":
        return _restore_kernel_stock(
            uow,
            unit_campaign_pk,
            plan.product_id,
            plan.quantity,
            explicit_balance_version=explicit_balance_version,
            now=now,
        )
    if plan.stock_restore_source == "SCOUT_CUSTODY":
        return _restore_custody_stock(
            uow,
            unit_campaign_pk,
            str(order.get("profileId", "")),
            str(order.get("campaignId", "")),
            plan.product_id,
            plan.quantity,
            explicit_custody_version=explicit_custody_version,
            now=now,
        )
    return 0


def _log_fulfillment_reversal(
    req: HttpRequest,
    unit_campaign_pk: str,
    result: Mapping[str, Any],
    *,
    order_id: str,
    fulfillment_id: str,
    reversal_id: str,
    movement_id: str,
) -> None:
    reversal = result.get("reversal")
    if isinstance(reversal, Mapping) and reversal.get("movementId") == movement_id:
        logger.info(
            "ORDER_FULFILLMENT_REVERSED",
            actor_sub=req.caller_sub,
            unitCampaignId=unit_campaign_pk,
            orderId=order_id,
            fulfillmentId=fulfillment_id,
            reversalId=reversal_id,
            movementId=movement_id,
        )


def reverse_unit_order_fulfillment(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    _, unit_campaign = _resolve_uc_admin(req, verified_uc)
    assert req.caller_account_id is not None
    unit_campaign_pk = str(unit_campaign["unitCampaignId"])
    order = _load_unit_order(unit_campaign_pk, req.path_params["orderId"])
    target_fulfillment_id = _require_non_blank_str(req.path_params["fulfillmentId"], "fulfillmentId")
    body = _require_dict_body(req.json_body)
    expected_fv = inv_d.validate_expected_version(
        body.get("expectedFulfillmentVersion"), label="expectedFulfillmentVersion"
    )
    explicit_balance_version = _optional_expected_version(body.get("expectedBalanceVersion"), "expectedBalanceVersion")
    explicit_custody_version = _optional_expected_version(body.get("expectedCustodyVersion"), "expectedCustodyVersion")
    reason = inv_d.validate_reason(body.get("reason"), required=True)
    idempotency_key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    idem_payload = {
        "orderId": str(order["orderId"]),
        "fulfillmentId": target_fulfillment_id,
        "body": body,
    }
    idem_check = ledger.prepare_idempotency_check(
        req.caller_account_id, "reverseFulfillment", unit_campaign_pk, idempotency_key, idem_payload
    )
    replay = _idempotency_replay(idem_check)
    if replay is not None:
        return json_response(replay)
    current_fv = ledger.as_int(order.get("fulfillmentVersion"))
    ledger.assert_version_matches(current_fv, expected_fv, _ORDER_VERSION_MISMATCH_MSG)
    now = ledger.utc_now_iso()
    actor_label = _actor_label(req)
    movement_id = str(uuid.uuid4())
    reversal_id = str(uuid.uuid4())
    plan = ord_d.plan_fulfillment_reversal(
        order,
        target_fulfillment_id=target_fulfillment_id,
        actor_account_id=req.caller_account_id,
        actor_label=actor_label,
        created_at=now,
        reason=reason,
        reversal_id=reversal_id,
        movement_id=movement_id,
    )
    uow = TransactUnitOfWork()
    _append_order_fulfillment_update(
        uow,
        order,
        unit_campaign_pk,
        updated_lines=plan.updated_lines,
        updated_fulfillments=plan.updated_fulfillments,
        expected_version=expected_fv,
        next_version=plan.next_fulfillment_version,
        now=now,
    )
    movement_delta = _apply_reversal_stock_delta(
        uow,
        unit_campaign_pk,
        order,
        plan,
        explicit_balance_version=explicit_balance_version,
        explicit_custody_version=explicit_custody_version,
        now=now,
    )
    movement_item = ledger.build_movement_item(
        unit_campaign_pk=unit_campaign_pk,
        movement_type="ORDER_FULFILLMENT_REVERSAL",
        product_id=plan.product_id,
        quantity_delta=movement_delta,
        actor_account_id=req.caller_account_id,
        actor_label=actor_label,
        reason=reason,
        occurred_at=now,
        movement_id=movement_id,
        profile_id=str(order.get("profileId", "")),
        order_id=str(order["orderId"]),
        line_item_id=str(plan.reversal_record["lineItemId"]),
        fulfillment_id=reversal_id,
        source=plan.stock_restore_source,
        physical_delta=movement_delta if plan.stock_restore_source == "KERNEL_STOCK" else 0,
        sold_in_possession_delta=0,
        council_on_order_delta=0,
        custody_delta=movement_delta if plan.stock_restore_source == "SCOUT_CUSTODY" else 0,
    )
    uow.put(tables.unit_campaign_ledger.table_name, movement_item)
    updated_order = {
        **order,
        "lineItems": plan.updated_lines,
        "fulfillments": plan.updated_fulfillments,
        "fulfillmentVersion": plan.next_fulfillment_version,
    }
    live_names, member_names = _single_order_seller_names(unit_campaign_pk, str(order.get("profileId", "")))
    redacted_order = _project_order_with_live_name(updated_order, live_names=live_names, member_names=member_names)
    result = ledger.commit_uow(
        uow,
        actor_id=req.caller_account_id,
        operation="reverseFulfillment",
        unit_campaign_pk=unit_campaign_pk,
        idempotency_key=idempotency_key,
        payload=idem_payload,
        result_payload={"order": redacted_order, "reversal": plan.reversal_record},
        conflict_message=_ORDER_VERSION_MISMATCH_MSG,
        idempotency_check=idem_check,
    )
    _log_fulfillment_reversal(
        req,
        unit_campaign_pk,
        result,
        order_id=str(order["orderId"]),
        fulfillment_id=target_fulfillment_id,
        reversal_id=reversal_id,
        movement_id=movement_id,
    )
    return json_response(result)
