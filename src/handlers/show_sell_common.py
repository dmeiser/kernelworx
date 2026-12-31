# cspell:ignore RESCHEDULABLE pids
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from . import unit_qr_ops

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import show_and_sell as ss
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils import auth, ids, ui_helpers, unit_auth
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import show_and_sell as ss
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils import auth, ids, ui_helpers, unit_auth
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils import auth, ids, ui_helpers, unit_auth
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest

BUILTIN_BY_LOWER_NAME = {
    "cash": ss.BUILTIN_CASH_METHOD_CODE,
    "check": ss.BUILTIN_CHECK_METHOD_CODE,
    "other": ss.BUILTIN_OTHER_METHOD_CODE,
}
_OPT_EVENT_KEYS = ("address", "approvedFinalizationId", "latestFinalizationId", "cancellationReason")
_OPT_SALE_KEYS = (
    "buyerName",
    "buyerPhone",
    "buyerEmail",
    "voidReason",
    "voidedAt",
    "updatedByAccountId",
    "voidedByAccountId",
)
_OPT_WE_OWE_KEYS = ("buyerPhone", "buyerEmail", "closeReason", "updatedAt", "createdAt")

EVENT_VERSION_MISMATCH_MSG = "Show & Sell event was modified concurrently — please refresh and try again"
SIGNUP_VERSION_MISMATCH_MSG = "Signup was modified concurrently — please refresh and try again"
WE_OWE_VERSION_MISMATCH_MSG = "We Owe obligation was modified concurrently — please refresh and try again"
SALE_REVISION_MISMATCH_MSG = "Sale was modified concurrently — please refresh and try again"

check_profile_access_level = auth.check_profile_access_level
load_catalog_products = ledger.load_catalog_products
load_uc_members = ledger.load_uc_members


@dataclass(frozen=True)
class EventOp:
    unit_meta: dict[str, Any]
    unit_campaign: dict[str, Any]
    event: dict[str, Any]
    uc_pk: str
    event_id: str
    body: dict[str, Any]
    expected_version: int
    eff_status: str
    idem_pair: tuple[str | None, Any]
    replay: dict[str, Any] | None


def now_utc() -> datetime:
    return datetime.now(UTC)


def now_iso() -> str:
    return now_utc().strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def as_list(mapping: Mapping[str, Any], key: str) -> list[Any]:
    raw = mapping.get(key)
    return list(raw) if isinstance(raw, list) else []


def as_dict(mapping: Mapping[str, Any], key: str) -> dict[str, Any]:
    raw = mapping.get(key)
    return dict(raw) if isinstance(raw, Mapping) else {}


def require_dict_body(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Request body must be a JSON object")
    return raw


def require_caller_id(req: HttpRequest) -> str:
    if req.caller_account_id is None:
        raise AppError(ErrorCode.UNAUTHORIZED, "Unauthorized")
    return req.caller_account_id


def _claim_text(claims: Mapping[str, Any], key: str) -> str:
    value = claims.get(key)
    return value.strip() if isinstance(value, str) else ""


def actor_label(req: HttpRequest) -> str:
    # Read from Cognito claims directly so this role needs zero accounts-table reads.
    full_name = f"{_claim_text(req.claims, 'given_name')} {_claim_text(req.claims, 'family_name')}".strip()
    for candidate in (full_name, _claim_text(req.claims, "name"), _claim_text(req.claims, "email")):
        if candidate:
            return candidate
    return str(req.caller_account_id)


def _copy_opt(target: dict[str, Any], source: Mapping[str, Any], keys: Sequence[str]) -> dict[str, Any]:
    for key in keys:
        if source.get(key) is not None:
            target[key] = str(source[key])
    return target


def _norm_id(raw: Any, norm_fn: Callable[[str | None], str | None], label: str, err: str) -> str:
    val = norm_fn(raw.strip()) if isinstance(raw, str) else None
    if not val or not ids.is_safe_id_part(ids.strip_prefix(val)):
        raise AppError(err, f"{label} is invalid")
    return val


def normalize_event_id(raw: str, *, error_code: str = ErrorCode.NOT_FOUND) -> str:
    return _norm_id(raw, ids.ensure_show_and_sell_id, "Show & Sell event", error_code)


def normalize_we_owe_id(raw: str, *, error_code: str = ErrorCode.NOT_FOUND) -> str:
    return _norm_id(raw, ids.ensure_we_owe_id, "We Owe obligation", error_code)


def normalize_slot_id_param(raw: str) -> str:
    return _norm_id(raw, ids.ensure_slot_id, "slotId", ErrorCode.NOT_FOUND)


def normalize_sale_id_param(raw: str) -> str:
    return _norm_id(raw, ids.ensure_sale_id, "saleId", ErrorCode.NOT_FOUND)


def normalize_campaign_id_param(raw: str) -> str:
    return _norm_id(raw, ids.ensure_campaign_id, "campaignId", ErrorCode.NOT_FOUND)


def normalize_profile_id(raw: Any, *, error_code: str = ErrorCode.INVALID_INPUT) -> str:
    return _norm_id(raw, ids.ensure_profile_id, "profileId", error_code)


def effective_status(event: Mapping[str, Any], now: datetime | None = None) -> str:
    ref = now_utc() if now is None else now
    return ss.resolve_effective_event_status(str(event["status"]), str(event["startAt"]), str(event["endAt"]), ref)


def get_unit_item(pk: str, sk: str) -> dict[str, Any] | None:
    return unit_qr_ops.get_unit_item(pk, sk)


def is_unit_admin(caller_id: str, unit_id: str) -> bool:
    try:
        unit_auth.verify_unit_admin(caller_id, unit_id)
        return True
    except AppError as exc:
        if exc.error_code == ErrorCode.NOT_FOUND:
            return False
        raise


def require_uc_admin(caller_id: str, raw_uc_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    return unit_auth.verify_unit_campaign_admin(caller_id, raw_uc_id)


def _lookup_ptr(
    raw_id: str, norm_fn: Callable[[str], str], pk_fn: Callable[[str], str], label: str
) -> tuple[str, dict[str, Any]]:
    item_id = norm_fn(raw_id)
    ptr = ledger.get_ledger_item(pk_fn(item_id), "POINTER")
    if ptr is None or not ptr.get("unitCampaignId"):
        raise AppError(ErrorCode.NOT_FOUND, f"{label} not found")
    return item_id, ptr


def _uc_admin_uniform(caller_id: str, uc_pk: str, label: str) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        return unit_auth.verify_unit_campaign_admin(caller_id, uc_pk)
    except AppError as exc:
        if exc.error_code == ErrorCode.NOT_FOUND:
            raise AppError(ErrorCode.NOT_FOUND, f"{label} not found") from None
        raise


def _require_found(item: dict[str, Any] | None, label: str) -> dict[str, Any]:
    if item is None:
        raise AppError(ErrorCode.NOT_FOUND, f"{label} not found")
    return item


def _unit_id_str(mapping: Mapping[str, Any]) -> str:
    return str(mapping.get("unitId") or "")


def _verify_item_binding(
    ptr: Mapping[str, Any],
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    item: Mapping[str, Any],
    uc_pk: str,
    label: str,
) -> None:
    unit_ids = {_unit_id_str(ptr), _unit_id_str(meta), _unit_id_str(uc), _unit_id_str(item)}
    if "" in unit_ids or len(unit_ids) != 1 or str(item.get("unitCampaignId") or "") != uc_pk:
        raise AppError(ErrorCode.NOT_FOUND, f"{label} not found")


def load_event_context(raw_event_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    eid, ptr = _lookup_ptr(raw_event_id, normalize_event_id, ledger.event_lookup_pk, "Show & Sell event")
    uid, uc_pk = str(ptr.get("unitId") or ""), str(ptr["unitCampaignId"])
    unit_meta = _require_found(get_unit_item(uid, "METADATA") if uid else None, "Show & Sell event")
    uc = _require_found(get_unit_item(uc_pk, "METADATA"), "Show & Sell event")
    event = _require_found(ledger.get_ledger_item(uc_pk, eid), "Show & Sell event")
    _verify_item_binding(ptr, unit_meta, uc, event, uc_pk, "Show & Sell event")
    return unit_meta, uc, event


def _route_norm_id(raw: Any, norm_fn: Callable[[str | None], str | None]) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    return norm_fn(raw.strip())


def assert_event_matches_route_scope(event: Mapping[str, Any], unit_id: str | None, uc_id: str | None) -> None:
    norm_uid = _route_norm_id(unit_id, ids.ensure_unit_id)
    norm_uc_pk = _route_norm_id(uc_id, ids.ensure_unit_campaign_id)
    uid_bad = norm_uid is not None and norm_uid != event.get("unitId")
    uc_bad = norm_uc_pk is not None and norm_uc_pk != event.get("unitCampaignId")
    if uid_bad or uc_bad:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell event not found")


def load_event_for_admin(caller_id: str, raw_event_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    eid, ptr = _lookup_ptr(raw_event_id, normalize_event_id, ledger.event_lookup_pk, "Show & Sell event")
    uc_pk = str(ptr["unitCampaignId"])
    meta, uc = _uc_admin_uniform(caller_id, uc_pk, "Show & Sell event")
    event = _require_found(ledger.get_ledger_item(uc_pk, eid), "Show & Sell event")
    _verify_item_binding(ptr, meta, uc, event, uc_pk, "Show & Sell event")
    return meta, uc, event


def load_we_owe_for_admin(caller_id: str, raw_we_owe_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    wid, ptr = _lookup_ptr(raw_we_owe_id, normalize_we_owe_id, ledger.we_owe_lookup_pk, "We Owe obligation")
    uc_pk = str(ptr["unitCampaignId"])
    meta, uc = _uc_admin_uniform(caller_id, uc_pk, "We Owe obligation")
    item = _require_found(ledger.get_ledger_item(uc_pk, wid), "We Owe obligation")
    _verify_item_binding(ptr, meta, uc, item, uc_pk, "We Owe obligation")
    return meta, uc, item


def load_event_allocations_batch(uc_pk: str, event_id: str, product_ids: Sequence[str]) -> list[dict[str, Any]]:
    sks = [ledger.alloc_sk(pid, event_id) for pid in dict.fromkeys(product_ids)]
    return ledger.batch_get_ledger_items(uc_pk, sks)


def _sale_product_ids(sales: Sequence[Mapping[str, Any]]) -> set[str]:
    return {
        str(ln["productId"])
        for sale in sales
        for ln in as_list(sale, "lineItems")
        if isinstance(ln, Mapping) and ln.get("productId")
    }


def _final_product_ids(finals: Sequence[Mapping[str, Any]]) -> set[str]:
    return {
        str(ln["productId"])
        for fin in finals
        for ln in as_list(fin, "returnLines")
        if isinstance(ln, Mapping) and ln.get("productId")
    }


def _alloc_product_ids(allocs: Sequence[Mapping[str, Any]]) -> set[str]:
    return {str(a["productId"]) for a in allocs if ledger.as_int(a.get("allocatedQty")) > 0 and a.get("productId")}


def _resolve_event_allocs(
    uc_pk: str, event_id: str, allocs: Sequence[Mapping[str, Any]] | None
) -> Sequence[Mapping[str, Any]]:
    if allocs is not None:
        return allocs
    return [r for r in ledger.query_ledger_prefix(uc_pk, "ALLOC#") if r.get("showAndSellId") == event_id]


def event_historical_product_ids(
    uc_pk: str,
    event_id: str,
    *,
    allocs: Sequence[Mapping[str, Any]] | None = None,
    sales: Sequence[Mapping[str, Any]] | None = None,
    finals: Sequence[Mapping[str, Any]] | None = None,
) -> set[str]:
    ev_allocs = _resolve_event_allocs(uc_pk, event_id, allocs)
    ev_sales = sales if sales is not None else ledger.query_ledger_prefix(uc_pk, f"SALE#{event_id}#")
    ev_finals = finals if finals is not None else ledger.query_ledger_prefix(uc_pk, f"FINAL#{event_id}#")
    return _alloc_product_ids(ev_allocs) | _sale_product_ids(ev_sales) | _final_product_ids(ev_finals)


def sellable_by_product(uc_pk: str) -> dict[str, int]:
    return {
        str(r["productId"]): ledger.as_int(r.get("kernelPhysicalQty")) - ledger.as_int(r.get("soldInPossessionQty"))
        for r in ledger.query_ledger_prefix(uc_pk, "BAL#")
        if r.get("productId")
    }


def _accumulate_immediate_qty(totals: dict[str, int], lines: Sequence[Any]) -> None:
    for ln in lines:
        if isinstance(ln, Mapping) and ln.get("productId"):
            pid = str(ln["productId"])
            totals[pid] = totals.get(pid, 0) + ledger.as_int(ln.get("immediateQty"))


def sold_immediate_by_product(
    sales: Sequence[Mapping[str, Any]], *, exclude_sale_id: str | None = None
) -> dict[str, int]:
    totals: dict[str, int] = {}
    for sale in sales:
        if sale.get("status", "ACTIVE") != "ACTIVE":
            continue
        if exclude_sale_id is not None and str(sale.get("saleId")) == exclude_sale_id:
            continue
        _accumulate_immediate_qty(totals, as_list(sale, "lineItems"))
    return totals


def scoped_idem_payload(resource_scope: str, body: Mapping[str, Any]) -> dict[str, Any]:
    return {"__resource": resource_scope, "body": dict(body)}


def check_idempotency(
    req: HttpRequest, op: str, uc_pk: str, body: Mapping[str, Any], *, resource_scope: str = ""
) -> tuple[str | None, Any]:
    key = inv_d.validate_optional_idempotency_key(body.get("idempotencyKey"))
    scoped = scoped_idem_payload(resource_scope or uc_pk, body)
    return key, ledger.prepare_idempotency_check(require_caller_id(req), op, uc_pk, key, scoped)


def require_status_in(actual: str, allowed: frozenset[str], message: str, subcode: str) -> None:
    if actual not in allowed:
        raise AppError(ErrorCode.CONFLICT, message, details={"subcode": subcode})


def _check_op_preconditions(
    event: Mapping[str, Any],
    eff: str,
    exp_ver: int,
    allowed: frozenset[str] | None,
    disallow_msg: str,
    disallow_subcode: str,
) -> None:
    ledger.assert_version_matches(ledger.as_int(event.get("version"), 1), exp_ver, EVENT_VERSION_MISMATCH_MSG)
    if allowed is not None:
        require_status_in(eff, allowed, disallow_msg, disallow_subcode)


def check_op_preconditions(
    op: EventOp,
    *,
    allowed: frozenset[str] | None = None,
    disallow_msg: str = "",
    disallow_subcode: str = "",
) -> None:
    _check_op_preconditions(op.event, op.eff_status, op.expected_version, allowed, disallow_msg, disallow_subcode)


def begin_sale_op(
    req: HttpRequest,
    op: str,
    *,
    allowed: frozenset[str] | None = None,
    disallow_msg: str = "",
    disallow_subcode: str = "",
) -> tuple[EventOp, str]:
    caller_id = require_caller_id(req)
    meta, uc, event = load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, event_id, body = str(uc["unitCampaignId"]), str(event["showAndSellId"]), require_dict_body(req.json_body)
    exp_ver = inv_d.validate_expected_version(body.get("expectedVersion"))
    sale_id = normalize_sale_id_param(req.path_params["saleId"])
    idem_pair = check_idempotency(req, op, uc_pk, body, resource_scope=f"{event_id}#{sale_id}")
    replay = idem_pair[1].replay if idem_pair[1] is not None else None
    eff = effective_status(event)
    if replay is None and body.get("expectedRevision") is None:
        _check_op_preconditions(event, eff, exp_ver, allowed, disallow_msg, disallow_subcode)
    return EventOp(meta, uc, event, uc_pk, event_id, body, exp_ver, eff, idem_pair, replay), sale_id


def begin_event_op(
    req: HttpRequest,
    op: str,
    *,
    allowed: frozenset[str] | None = None,
    disallow_msg: str = "",
    disallow_subcode: str = "",
    idempotent: bool = False,
) -> EventOp:
    caller_id = require_caller_id(req)
    meta, uc, event = load_event_for_admin(caller_id, req.path_params["showAndSellId"])
    uc_pk, event_id, body = str(uc["unitCampaignId"]), str(event["showAndSellId"]), require_dict_body(req.json_body)
    exp_ver = inv_d.validate_expected_version(body.get("expectedVersion"))
    idem_pair = check_idempotency(req, op, uc_pk, body, resource_scope=event_id) if idempotent else (None, None)
    replay = idem_pair[1].replay if idem_pair[1] is not None else None
    eff = effective_status(event)
    if replay is None:
        _check_op_preconditions(event, eff, exp_ver, allowed, disallow_msg, disallow_subcode)
    return EventOp(meta, uc, event, uc_pk, event_id, body, exp_ver, eff, idem_pair, replay)


def ledger_put(
    uow: TransactUnitOfWork,
    item: Mapping[str, Any],
    *,
    cond: str | None = None,
    names: Mapping[str, str] | None = None,
    vals: Mapping[str, Any] | None = None,
) -> None:
    uow.put(
        tables.unit_campaign_ledger.table_name,
        item,
        condition_expression=cond,
        expression_attribute_names=names,
        expression_attribute_values=vals,
    )


def ledger_update(
    uow: TransactUnitOfWork,
    pk: str,
    sk: str,
    expr: str,
    *,
    cond: str | None = None,
    names: Mapping[str, str] | None = None,
    vals: Mapping[str, Any] | None = None,
) -> None:
    uow.update(
        tables.unit_campaign_ledger.table_name,
        {"pk": pk, "sk": sk},
        expr,
        condition_expression=cond,
        expression_attribute_names=names,
        expression_attribute_values=vals,
    )


def ledger_delete(
    uow: TransactUnitOfWork,
    pk: str,
    sk: str,
    *,
    cond: str | None = None,
    names: Mapping[str, str] | None = None,
    vals: Mapping[str, Any] | None = None,
) -> None:
    uow.delete(
        tables.unit_campaign_ledger.table_name,
        {"pk": pk, "sk": sk},
        condition_expression=cond,
        expression_attribute_names=names,
        expression_attribute_values=vals,
    )


def commit_tx_with_status(
    uow: TransactUnitOfWork,
    req: HttpRequest,
    op: str,
    uc_pk: str,
    body: Mapping[str, Any],
    result_payload: dict[str, Any],
    *,
    resource_scope: str = "",
    idem_pair: tuple[str | None, Any] = (None, None),
    conflict_subcode: str = "VERSION_MISMATCH",
    conflict_msg: str = EVENT_VERSION_MISMATCH_MSG,
) -> tuple[dict[str, Any], bool]:
    caller_id = require_caller_id(req)
    scoped = scoped_idem_payload(resource_scope or uc_pk, body)
    return ledger.commit_uow_with_status(
        uow,
        actor_id=caller_id,
        operation=op,
        unit_campaign_pk=uc_pk,
        idempotency_key=idem_pair[0],
        payload=scoped,
        result_payload=result_payload,
        conflict_subcode=conflict_subcode,
        conflict_message=conflict_msg,
        idempotency_check=idem_pair[1],
    )


def commit_tx(
    uow: TransactUnitOfWork,
    req: HttpRequest,
    op: str,
    uc_pk: str,
    body: Mapping[str, Any],
    result_payload: dict[str, Any],
    *,
    resource_scope: str = "",
    idem_pair: tuple[str | None, Any] = (None, None),
    conflict_subcode: str = "VERSION_MISMATCH",
    conflict_msg: str = EVENT_VERSION_MISMATCH_MSG,
) -> dict[str, Any]:
    result, _ = commit_tx_with_status(
        uow,
        req,
        op,
        uc_pk,
        body,
        result_payload,
        resource_scope=resource_scope,
        idem_pair=idem_pair,
        conflict_subcode=conflict_subcode,
        conflict_msg=conflict_msg,
    )
    return result


def append_event_version_bump(
    uow: TransactUnitOfWork,
    uc_pk: str,
    event_id: str,
    exp_ver: int,
    caller_id: str,
    now: str,
    *,
    extra_clauses: Sequence[str] = (),
    extra_names: Mapping[str, str] | None = None,
    extra_values: Mapping[str, Any] | None = None,
) -> int:
    cond_expr, cond_vals = expected_version_condition(exp_ver)
    next_ver = exp_ver + 1
    vals = {**cond_vals, ":next_ver": next_ver, ":now": now, ":caller": caller_id, **(extra_values or {})}
    clauses = ["version = :next_ver", "updatedAt = :now", "updatedByAccountId = :caller", *extra_clauses]
    ledger_update(uow, uc_pk, event_id, f"SET {', '.join(clauses)}", cond=cond_expr, names=extra_names, vals=vals)
    return next_ver


def _bal_update_cond(bal: inv_d.ProductBalance, pd: int, sd: int) -> tuple[str, dict[str, Any]]:
    cond, vals = expected_version_condition(bal.version)
    if pd < 0 or sd > 0:
        cond += " AND kernelPhysicalQty >= :ep AND soldInPossessionQty = :es"
        vals.update({":ep": bal.kernel_physical_qty, ":es": bal.sold_in_possession_qty})
    return cond, vals


def append_balance_upsert(
    uow: TransactUnitOfWork, uc_pk: str, bal: inv_d.ProductBalance, *, phys_delta: int, sold_delta: int, now: str
) -> dict[str, Any]:
    new_p, new_s = bal.kernel_physical_qty + phys_delta, bal.sold_in_possession_qty + sold_delta
    if new_p < 0 or new_s < 0 or new_p < new_s:
        raise AppError(
            ErrorCode.CONFLICT, "Insufficient sellable Kernel stock", details={"subcode": "INSUFFICIENT_SELLABLE_STOCK"}
        )
    base = {"productId": bal.product_id, "kernelPhysicalQty": new_p, "soldInPossessionQty": new_s, "updatedAt": now}
    if bal.version == 0:
        item = {"pk": uc_pk, "sk": ledger.balance_sk(bal.product_id), **base, "councilOnOrderQty": 0, "version": 1}
        ledger_put(uow, item, cond="attribute_not_exists(pk)")
        return item
    cond, vals = _bal_update_cond(bal, phys_delta, sold_delta)
    vals.update({":pd": phys_delta, ":sd": sold_delta, ":one": 1, ":now": now})
    ledger_update(
        uow,
        uc_pk,
        ledger.balance_sk(bal.product_id),
        "SET kernelPhysicalQty = kernelPhysicalQty + :pd, soldInPossessionQty = soldInPossessionQty + :sd, version = version + :one, updatedAt = :now",
        cond=cond,
        vals=vals,
    )
    return {**base, "councilOnOrderQty": bal.council_on_order_qty, "version": bal.version + 1}


def append_scout_guard_bump(
    uow: TransactUnitOfWork, profile_id: str, guard_item: Mapping[str, Any] | None, now: str
) -> None:
    ledger.append_guard_bump(
        uow,
        ledger.scout_commit_pk(profile_id),
        "GUARD",
        guard_item,
        now,
        create_attrs={"scoutProfileId": profile_id},
    )


def put_versioned_item(uow: TransactUnitOfWork, item: Mapping[str, Any], existing: Mapping[str, Any] | None) -> None:
    if existing is None:
        ledger_put(uow, item, cond="attribute_not_exists(pk)")
        return
    cond, vals = expected_version_condition(ledger.as_int(existing.get("version")))
    ledger_put(uow, item, cond=cond, vals=vals)


def put_ss_movement(
    uow: TransactUnitOfWork,
    uc_pk: str,
    mov_type: str,
    product_id: str,
    delta: int,
    req: HttpRequest,
    reason: str,
    now: str,
    *,
    event_id: str | None = None,
    sale_id: str | None = None,
    we_owe_id: str | None = None,
) -> dict[str, Any]:
    caller_id = require_caller_id(req)
    item = ledger.build_movement_item(
        unit_campaign_pk=uc_pk,
        movement_type=mov_type,
        product_id=product_id,
        quantity_delta=delta,
        actor_account_id=caller_id,
        actor_label=actor_label(req),
        reason=reason,
        occurred_at=now,
        show_and_sell_id=event_id,
        sale_id=sale_id,
        we_owe_id=we_owe_id,
    )
    ledger_put(uow, item)
    return item


def format_ss_movement(item: Mapping[str, Any]) -> dict[str, Any]:
    return ledger.format_movement(item)


def _match_pm_active(raw_lower: str, methods: Sequence[Mapping[str, Any]], *, want_active: bool) -> str | None:
    for entry in methods:
        is_active = entry.get("isActive", True) is not False
        if is_active is want_active and str(entry.get("displayName", "")).strip().casefold() == raw_lower:
            return str(entry["paymentMethodId"])
    return None


def _match_pm(raw_lower: str, raw_val: str, methods: Sequence[Mapping[str, Any]]) -> str | None:
    for entry in methods:
        if entry.get("paymentMethodId") == raw_val:
            return raw_val
    return _match_pm_active(raw_lower, methods, want_active=True) or _match_pm_active(
        raw_lower, methods, want_active=False
    )


def _existing_snap_code(existing: Mapping[str, Any] | None, cleaned: str, lowered: str) -> str | None:
    snap = as_dict(existing, "paymentMethodSnapshot") if existing else {}
    if snap and (snap.get("methodCode") == cleaned or str(snap.get("displayName", "")).strip().casefold() == lowered):
        return str(snap["methodCode"])
    return None


def _resolve_pm_code(raw: Any, methods: Sequence[Mapping[str, Any]], existing: Mapping[str, Any] | None) -> Any:
    if not isinstance(raw, str):
        return raw
    cleaned = raw.strip()
    lowered = cleaned.casefold()
    return (
        BUILTIN_BY_LOWER_NAME.get(lowered)
        or _existing_snap_code(existing, cleaned, lowered)
        or _match_pm(lowered, cleaned, methods)
        or cleaned
    )


def _fill_line_id(raw_line: Any, available: Mapping[str, list[str]]) -> Any:
    if not isinstance(raw_line, Mapping) or raw_line.get("lineItemId") is not None:
        return raw_line
    pool = available.get(str(raw_line.get("productId", "")), [])
    return {**dict(raw_line), "lineItemId": pool.pop(0)} if pool else raw_line


def _fill_existing_line_ids(lines: Any, existing: Mapping[str, Any] | None) -> Any:
    if not existing or not isinstance(lines, list):
        return lines
    avail: dict[str, list[str]] = {}
    for old in as_list(existing, "lineItems"):
        avail.setdefault(str(old["productId"]), []).append(str(old["lineItemId"]))
    return [_fill_line_id(raw, avail) for raw in lines]


def _maybe_map_lines(normalized: dict[str, Any]) -> None:
    if "lineItems" not in normalized and "items" in normalized:
        normalized["lineItems"] = normalized.pop("items")


def normalize_sale_payload(
    body: Mapping[str, Any], methods: Sequence[Mapping[str, Any]], *, existing_sale: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    normalized = dict(body)
    _maybe_map_lines(normalized)
    normalized["lineItems"] = _fill_existing_line_ids(normalized.get("lineItems"), existing_sale)
    if "paymentMethodId" not in normalized and "methodCode" not in normalized and "paymentMethod" in normalized:
        normalized["paymentMethodId"] = _resolve_pm_code(normalized.pop("paymentMethod"), methods, existing_sale)
    return normalized


def signup_profile_id(item: Mapping[str, Any]) -> str:
    return str(item.get("scoutProfileId") or item.get("profileId") or "")


def format_slot(slot: Mapping[str, Any]) -> dict[str, Any]:
    cap, cnt = ledger.as_int(slot.get("capacity")), ledger.as_int(slot.get("activeCount"))
    raw_label = slot.get("label")
    return {
        "slotId": str(slot["slotId"]),
        "label": str(raw_label) if raw_label is not None else None,
        "startAt": str(slot["startAt"]),
        "endAt": str(slot["endAt"]),
        "capacity": cap,
        "activeCount": cnt,
        "isFull": cnt >= cap,
    }


def format_event(event: Mapping[str, Any], now: datetime | None = None) -> dict[str, Any]:
    draft = {str(k): ledger.as_int(v) for k, v in as_dict(event, "roundingDraftByProfileId").items()}
    result: dict[str, Any] = {
        "showAndSellId": str(event["showAndSellId"]),
        "unitId": str(event["unitId"]),
        "unitCampaignId": str(event["unitCampaignId"]),
        "locationName": str(event.get("locationName", "")),
        "startAt": str(event["startAt"]),
        "endAt": str(event["endAt"]),
        "storedStatus": str(event["status"]),
        "status": effective_status(event, now),
        "splitMethod": str(event.get("splitMethod", "EQUAL")),
        "weOweEnabled": bool(event.get("weOweEnabled", False)),
        "productIds": [str(pid) for pid in as_list(event, "productIds")],
        "slots": [format_slot(s) for s in as_list(event, "slots")],
        "roundingDraftByProfileId": draft,
        "version": ledger.as_int(event.get("version"), 1),
        "createdAt": str(event.get("createdAt", "")),
        "updatedAt": str(event.get("updatedAt", "")),
    }
    return _copy_opt(result, event, _OPT_EVENT_KEYS)


def format_allocation(
    item: Mapping[str, Any], *, product_name: str = "", sellable_kernel_qty: int | None = None
) -> dict[str, Any]:
    pid = str(item["productId"])
    out: dict[str, Any] = {
        "productId": pid,
        "productName": product_name or pid,
        "showAndSellId": str(item["showAndSellId"]),
        "startAt": str(item["startAt"]),
        "endAt": str(item["endAt"]),
        "status": str(item.get("status", "OPEN")),
        "allocatedQty": ledger.as_int(item.get("allocatedQty")),
        "soldQty": ledger.as_int(item.get("soldQty")),
        "releasedQty": ledger.as_int(item.get("releasedQty")),
        "remainingQty": ledger.as_int(item.get("remainingQty")),
        "version": ledger.as_int(item.get("version"), 1),
    }
    if sellable_kernel_qty is not None:
        out["sellableKernelQty"] = sellable_kernel_qty
    return out


def format_signup(item: Mapping[str, Any], *, seller_name: str = "") -> dict[str, Any]:
    pid = signup_profile_id(item)
    return {
        "showAndSellId": str(item["showAndSellId"]),
        "slotId": str(item["slotId"]),
        "profileId": pid,
        "campaignId": str(item.get("campaignId", "")),
        "sellerName": seller_name or pid,
        "status": str(item.get("status", "ACTIVE")),
        "actualMinutes": ledger.as_int(item.get("actualMinutes")),
        "confirmedAt": str(item["confirmedAt"]) if item.get("confirmedAt") else None,
        "confirmedByAccountId": str(item["confirmedByAccountId"]) if item.get("confirmedByAccountId") else None,
        "version": ledger.as_int(item.get("version"), 1),
    }


def format_sale(item: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "saleId": str(item["saleId"]),
        "showAndSellId": str(item["showAndSellId"]),
        "unitCampaignId": str(item["unitCampaignId"]),
        "saleAt": str(item["saleAt"]),
        "status": str(item.get("status", "ACTIVE")),
        "revision": ledger.as_int(item.get("revision"), 1),
        "paymentMethodSnapshot": as_dict(item, "paymentMethodSnapshot"),
        "lineItems": [dict(cast(Mapping[str, Any], ln)) for ln in as_list(item, "lineItems")],
        "totalCents": ledger.as_int(item.get("totalCents")),
        "priorRevisions": [dict(cast(Mapping[str, Any], rev)) for rev in as_list(item, "priorRevisions")],
        "enteredByAccountId": str(item.get("enteredByAccountId", "")),
        "createdAt": str(item.get("createdAt", "")),
        "updatedAt": str(item.get("updatedAt", "")),
    }
    return _copy_opt(out, item, _OPT_SALE_KEYS)


def format_we_owe(item: Mapping[str, Any]) -> dict[str, Any]:
    rem, res = ledger.as_int(item.get("remainingQty")), ledger.as_int(item.get("reservedQty"))
    out: dict[str, Any] = {
        "weOweId": str(item["weOweId"]),
        "unitCampaignId": str(item["unitCampaignId"]),
        "showAndSellId": str(item["showAndSellId"]),
        "saleId": str(item["saleId"]),
        "lineItemId": str(item["lineItemId"]),
        "productId": str(item["productId"]),
        "productNameSnapshot": str(item.get("productNameSnapshot", "")),
        "unitPriceCentsSnapshot": ledger.as_int(item.get("unitPriceCentsSnapshot")),
        "buyerName": str(item.get("buyerName", "")),
        "originalQty": ledger.as_int(item.get("originalQty")),
        "fulfilledQty": ledger.as_int(item.get("fulfilledQty")),
        "cancelledQty": ledger.as_int(item.get("cancelledQty")),
        "remainingQty": rem,
        "reservedQty": res,
        "uncoveredQty": max(0, rem - res),
        "status": str(item.get("status", "OPEN")),
        "fulfillments": [dict(cast(Mapping[str, Any], f)) for f in as_list(item, "fulfillments")],
        "version": ledger.as_int(item.get("version"), 1),
    }
    return _copy_opt(out, item, _OPT_WE_OWE_KEYS)


def _finalization_confirmed_minutes(item: Mapping[str, Any]) -> int:
    raw = item.get("totalConfirmedMinutes")
    if raw is not None and not isinstance(raw, bool):
        return ledger.as_int(raw)
    return sum(ledger.as_int(c.get("actualMinutes")) for c in as_list(item, "credits") if isinstance(c, Mapping))


def format_finalization(item: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in item.items() if k not in {"pk", "sk"}}
    out["totalConfirmedMinutes"] = _finalization_confirmed_minutes(item)
    return out


def format_split_preview(preview: ss.EventSplitPreview) -> dict[str, Any]:
    return {
        "wholePoolCents": preview.whole_pool_cents,
        "splitMethod": preview.split_method,
        "totalWorkedMinutes": preview.total_worked_minutes,
        "eligibleScoutIds": list(preview.eligible_scout_ids),
        "baseSharesByProfileId": dict(preview.base_shares_by_profile),
        "unassignedCents": preview.unassigned_cents,
        "finalSharesByProfileId": dict(preview.final_shares_by_profile),
    }


_ALL_DETAIL_SECTIONS: frozenset[str] = frozenset({"slots", "allocations", "sales", "weOwe", "finalization", "print"})
_RESCHEDULABLE_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE", "ENDED"})
_UNLOCKED_STATUSES: frozenset[str] = frozenset({"SCHEDULED", "ACTIVE", "ENDED", "REOPENED"})


def build_over_assignment_warnings(products: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for prod in products:
        overage = ledger.as_int(prod.get("assignmentOverageQty"))
        if overage <= 0:
            continue
        avail, assigned = ledger.as_int(prod.get("sellableKernelQty")), ledger.as_int(prod.get("assignedOpenQty"))
        name, pid = str(prod.get("productName") or prod.get("productId")), str(prod.get("productId"))
        warnings.append(
            {
                "code": "SEQUENTIAL_OVER_ASSIGNMENT",
                "productId": pid,
                "productName": name,
                "available": max(0, avail),
                "assigned": assigned,
                "overage": overage,
                "message": f"{name}: assigned {assigned} exceeds available {max(0, avail)} by {overage}.",
            }
        )
    return warnings


def _wants_detail_roster(active: frozenset[str]) -> bool:
    return "slots" in active or "finalization" in active


def _is_active_member(m: Mapping[str, Any]) -> bool:
    return m.get("status", "ACTIVE") == "ACTIVE" and bool(m.get("profileId"))


def _detail_active_roster(
    uc_pk: str, eid: str, active: frozenset[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    if not _wants_detail_roster(active):
        return [], [], {}
    members = load_uc_members(uc_pk)
    signups = ledger.query_ledger_prefix(uc_pk, f"SIGNUP#{eid}#")
    all_profile_ids = [str(m["profileId"]) for m in members if _is_active_member(m)]
    all_profile_ids.extend(signup_profile_id(r) for r in signups)
    names = unit_auth.hydrate_live_seller_names(members, profile_ids=all_profile_ids)
    return members, signups, names


def _detail_roster_row(m: Mapping[str, Any], names: Mapping[str, str]) -> dict[str, Any]:
    pid = str(m["profileId"])
    return {
        "profileId": pid,
        "campaignId": str(m.get("campaignId", "")),
        "sellerName": names.get(pid) or str(m.get("sellerName") or pid),
    }


def _detail_roster_rows(members: Sequence[Mapping[str, Any]], names: Mapping[str, str]) -> list[dict[str, Any]]:
    rows = [_detail_roster_row(m, names) for m in members if _is_active_member(m)]
    return sorted(rows, key=lambda i: (i["sellerName"].casefold(), i["profileId"]))


def _detail_allocs(
    uc_pk: str,
    eid: str,
    product_ids: Sequence[str],
    prods: Mapping[str, Mapping[str, Any]],
    sellable: Mapping[str, int],
) -> list[dict[str, Any]]:
    return [
        format_allocation(
            r,
            product_name=str(prods.get(str(r["productId"]), {}).get("productName", r["productId"])),
            sellable_kernel_qty=sellable.get(str(r["productId"]), 0),
        )
        for r in load_event_allocations_batch(uc_pk, eid, product_ids)
        if r.get("showAndSellId") == eid
    ]


def event_header_subtitle(ev: Mapping[str, Any], tz_name: str) -> str:
    base = f"{ui_helpers.format_window_in_timezone(str(ev['startAt']), str(ev['endAt']), tz_name)} · {tz_name}"
    raw_addr = ev.get("address")
    addr = raw_addr.strip() if isinstance(raw_addr, str) else ""
    return f"{base} · {addr}" if addr else base


def enrich_event_header(ev_ctx: dict[str, Any], tz_name: str, *, status_class: str) -> dict[str, Any]:
    eff = str(ev_ctx["status"])
    edit_date, edit_start = ui_helpers.split_iso_to_local_date_time(str(ev_ctx["startAt"]), tz_name)
    _, edit_end = ui_helpers.split_iso_to_local_date_time(str(ev_ctx["endAt"]), tz_name)
    ev_ctx["effectiveStatus"] = eff
    ev_ctx["friendlyStatus"] = ui_helpers.format_friendly_status(eff)
    ev_ctx["statusClass"] = status_class
    ev_ctx["windowDisplay"] = ui_helpers.format_window_in_timezone(
        str(ev_ctx["startAt"]), str(ev_ctx["endAt"]), tz_name
    )
    ev_ctx["headerSubtitle"] = event_header_subtitle(ev_ctx, tz_name)
    ev_ctx["editDate"] = edit_date
    ev_ctx["editStartTime"] = edit_start
    ev_ctx["editEndTime"] = edit_end
    return ev_ctx


def _alloc_field_int(alloc: Mapping[str, Any] | None, key: str, fallback: int) -> int:
    return ledger.as_int(alloc.get(key)) if alloc is not None else fallback


def _uc_assigned_open_by_pid(all_alloc_rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in all_alloc_rows:
        pid = row.get("productId")
        row_eid = row.get("showAndSellId")
        if row.get("status") == "OPEN" and pid and row_eid and row.get("sk") == f"ALLOC#{pid}#{row_eid}":
            pid_str = str(pid)
            totals[pid_str] = totals.get(pid_str, 0) + ledger.as_int(row.get("remainingQty"))
    return totals


def _detail_product_row(
    base: Mapping[str, Any],
    alloc: Mapping[str, Any] | None,
    *,
    sellable_qty: int,
    assigned_open_qty: int,
    fallback_sold: int,
) -> dict[str, Any]:
    rem = _alloc_field_int(alloc, "remainingQty", 0) if alloc is not None and alloc.get("status") == "OPEN" else 0
    return {
        **dict(base),
        "sellableKernelQty": sellable_qty,
        "assignedOpenQty": assigned_open_qty,
        "assignmentOverageQty": max(0, assigned_open_qty - max(0, sellable_qty)),
        "allocatedQty": _alloc_field_int(alloc, "allocatedQty", 0),
        "soldQty": _alloc_field_int(alloc, "soldQty", fallback_sold),
        "remainingQty": rem,
    }


def _default_prod(pid: str) -> dict[str, Any]:
    return {"productId": pid, "productName": pid, "priceCents": 0}


def _alloc_map_by_pid(alloc_rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(a["productId"]): a for a in alloc_rows if a.get("productId")}


def _positive_alloc_pids(alloc_by_pid: Mapping[str, Mapping[str, Any]]) -> set[str]:
    return {pid for pid, a in alloc_by_pid.items() if ledger.as_int(a.get("allocatedQty")) > 0}


def _detail_products(
    prods: Mapping[str, Mapping[str, Any]],
    alloc_rows: Sequence[Mapping[str, Any]],
    sales: Sequence[Mapping[str, Any]],
    sellable: Mapping[str, int],
    uc_assigned_open: Mapping[str, int],
) -> list[dict[str, Any]]:
    alloc_by_pid = _alloc_map_by_pid(alloc_rows)
    sold_totals = sold_immediate_by_product(sales)
    hist = _positive_alloc_pids(alloc_by_pid) | set(sold_totals)
    ordered = list(prods.keys()) + sorted(hist - set(prods))
    return [
        _detail_product_row(
            prods.get(pid, _default_prod(pid)),
            alloc_by_pid.get(pid),
            sellable_qty=sellable.get(pid, 0),
            assigned_open_qty=uc_assigned_open.get(pid, 0),
            fallback_sold=sold_totals.get(pid, 0),
        )
        for pid in ordered
    ]


def _print_line_label(ln: Mapping[str, Any], prods: Mapping[str, Mapping[str, Any]]) -> str:
    pid = str(ln.get("productId", ""))
    name = str(prods.get(pid, {}).get("productName") or ln.get("productNameSnapshot") or pid)
    imm = ledger.as_int(ln.get("immediateQty"))
    owe = ledger.as_int(ln.get("weOweQty"))
    if imm > 0 and owe > 0:
        return f"{imm}x + {owe} We Owe {name}"
    if owe > 0:
        return f"{owe}x (We Owe) {name}"
    return f"{imm}x {name}"


def _print_sale_summary(lines: Sequence[Any], prods: Mapping[str, Mapping[str, Any]]) -> str:
    return ", ".join(_print_line_label(ln, prods) for ln in lines if isinstance(ln, Mapping))


def _print_active_sale_row(sale: Mapping[str, Any], prods: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    snap = as_dict(sale, "paymentMethodSnapshot")
    row: dict[str, Any] = {
        "saleAt": str(sale.get("saleAt", "")),
        "buyerName": str(sale.get("buyerName") or "Walk-up"),
        "paymentDisplayName": str(snap.get("displayName", "")),
        "itemsSummary": _print_sale_summary(as_list(sale, "lineItems"), prods),
        "totalCents": ledger.as_int(sale.get("totalCents")),
    }
    if snap.get("otherDetails"):
        row["otherDetails"] = str(snap["otherDetails"])
    return row


def _detail_we_owe_stats(rows: Sequence[Mapping[str, Any]]) -> tuple[int, int]:
    open_rows = [r for r in rows if r.get("status") == "OPEN"]
    cents = sum(
        ledger.as_int(r.get("unitPriceCentsSnapshot")) * ledger.as_int(r.get("remainingQty")) for r in open_rows
    )
    return len(open_rows), cents


def _detail_can_reschedule(event: Mapping[str, Any]) -> bool:
    stored = str(event.get("status", ""))
    if stored not in _RESCHEDULABLE_STATUSES or event.get("latestFinalizationId"):
        return False
    return True


def _cash_expected_cents(sales: Sequence[Mapping[str, Any]]) -> int:
    return sum(
        ledger.as_int(s.get("totalCents"))
        for s in sales
        if s.get("status", "ACTIVE") == "ACTIVE"
        and as_dict(s, "paymentMethodSnapshot").get("methodCode") == ss.BUILTIN_CASH_METHOD_CODE
    )


def _detail_want_sales(active: frozenset[str], event: Mapping[str, Any]) -> bool:
    if "sales" in active or "finalization" in active:
        return True
    return "allocations" in active and event.get("status") == "REOPENED"


def _detail_want_allocs(active: frozenset[str]) -> bool:
    return bool(active & {"allocations", "sales", "finalization", "print"})


def _detail_want_finals(active: frozenset[str]) -> bool:
    return bool(active & {"finalization", "allocations", "print"})


def _detail_alloc_block(
    uc_pk: str,
    eid: str,
    event: Mapping[str, Any],
    prods: Mapping[str, Mapping[str, Any]],
    sellable: Mapping[str, int],
    ev_alloc_rows: Sequence[Mapping[str, Any]],
    sales: Sequence[Mapping[str, Any]],
    finals: Sequence[Mapping[str, Any]],
    *,
    want_allocs: bool,
    want_sales: bool,
    want_finals: bool,
) -> list[dict[str, Any]]:
    if not want_allocs:
        return []
    historical_ids = event_historical_product_ids(
        uc_pk, eid, allocs=ev_alloc_rows, sales=sales if want_sales else (), finals=finals if want_finals else ()
    )
    product_ids = list(dict.fromkeys([*(str(p) for p in as_list(event, "productIds")), *sorted(historical_ids)]))
    return _detail_allocs(uc_pk, eid, product_ids, prods, sellable)


def _detail_event_meta_row(event: Mapping[str, Any], tz: str, eff: str, friendly: str) -> dict[str, Any]:
    return {
        **format_event(event),
        "effectiveStatus": eff,
        "friendlyStatus": friendly,
        "unitTimezone": tz,
        "canReschedule": _detail_can_reschedule(event),
        "canCancel": str(event.get("status", "")) in _UNLOCKED_STATUSES,
    }


def _query_prefix_for_event(uc_pk: str, prefix: str, eid: str) -> list[dict[str, Any]]:
    return [r for r in ledger.query_ledger_prefix(uc_pk, prefix) if r.get("showAndSellId") == eid]


def _opt_ledger_query(uc_pk: str, prefix: str, wanted: bool) -> list[dict[str, Any]]:
    return ledger.query_ledger_prefix(uc_pk, prefix) if wanted else []


def _all_or_query_sales(sales: list[dict[str, Any]], uc_pk: str, eid: str, want_sales: bool) -> list[dict[str, Any]]:
    return sales if want_sales else ledger.query_ledger_prefix(uc_pk, f"SALE#{eid}#")


def _formatted_we_owe(rows: Sequence[Mapping[str, Any]], active: frozenset[str]) -> list[dict[str, Any]]:
    return [format_we_owe(r) for r in rows] if "weOwe" in active else []


def _detail_payment_methods(meta: Mapping[str, Any], active: frozenset[str]) -> list[dict[str, Any]]:
    return unit_qr_ops.format_unit_payment_methods(meta, sign_qr=True) if active & {"sales", "print"} else []


def _print_active_sales(
    sales: Sequence[Mapping[str, Any]], prods: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    return [_print_active_sale_row(s, prods) for s in sales if s.get("status", "ACTIVE") == "ACTIVE"]


def load_event_detail(
    meta: Mapping[str, Any],
    uc: Mapping[str, Any],
    event: Mapping[str, Any],
    *,
    sections: frozenset[str] | None = None,
) -> dict[str, Any]:
    active = _ALL_DETAIL_SECTIONS if sections is None else sections
    uc_pk, eid = str(uc["unitCampaignId"]), str(event["showAndSellId"])
    prods = load_catalog_products(str(uc["catalogId"]))
    members, signups, names = _detail_active_roster(uc_pk, eid, active)
    want_sales = _detail_want_sales(active, event)
    want_finals = _detail_want_finals(active)
    want_allocs = _detail_want_allocs(active)
    sales = _opt_ledger_query(uc_pk, f"SALE#{eid}#", want_sales)
    all_sales = _all_or_query_sales(sales, uc_pk, eid, want_sales)
    finals = _opt_ledger_query(uc_pk, f"FINAL#{eid}#", want_finals)
    sellable = sellable_by_product(uc_pk)
    all_uc_alloc_rows = ledger.query_ledger_prefix(uc_pk, "ALLOC#")
    ev_alloc_rows = [r for r in all_uc_alloc_rows if r.get("showAndSellId") == eid]
    uc_assigned_open = _uc_assigned_open_by_pid(all_uc_alloc_rows)
    allocs = _detail_alloc_block(
        uc_pk,
        eid,
        event,
        prods,
        sellable,
        ev_alloc_rows,
        sales,
        finals,
        want_allocs=want_allocs,
        want_sales=want_sales,
        want_finals=want_finals,
    )
    we_owe_rows = _query_prefix_for_event(uc_pk, "WE_OWE#", eid)
    ow_count, ow_cents = _detail_we_owe_stats(we_owe_rows)
    products = _detail_products(prods, ev_alloc_rows, all_sales, sellable, uc_assigned_open)
    tz = str(meta.get("timezone", "UTC"))
    eff = effective_status(event)
    friendly = ui_helpers.format_friendly_status(eff)
    can_reschedule = _detail_can_reschedule(event)
    can_cancel = str(event.get("status", "")) in _UNLOCKED_STATUSES
    split = ss.compute_event_split_preview(
        ss.compute_whole_event_pool_cents(sales),
        str(event.get("splitMethod", "EQUAL")),
        _active_signup_minutes(signups),
    )
    return {
        "event": _detail_event_meta_row(event, tz, eff, friendly),
        "timezone": tz,
        "unitTimezone": tz,
        "unit": {"unitId": str(meta["unitId"]), "displayName": str(meta.get("displayName", "")), "timezone": tz},
        "effectiveStatus": eff,
        "friendlyStatus": friendly,
        "canReschedule": can_reschedule,
        "canCancel": can_cancel,
        "openWeOweCount": ow_count,
        "openWeOweCents": ow_cents,
        "paymentMethods": _detail_payment_methods(meta, active),
        "products": products,
        "overAssignmentWarnings": build_over_assignment_warnings(products),
        "allocations": allocs,
        "signups": [format_signup(r, seller_name=names.get(signup_profile_id(r), "")) for r in signups],
        "sales": [format_sale(r) for r in sales],
        "activeSales": _print_active_sales(all_sales, prods),
        "weOwe": _formatted_we_owe(we_owe_rows, active),
        "finalizations": sorted(
            (format_finalization(r) for r in finals), key=lambda i: ledger.as_int(i.get("versionNumber")), reverse=True
        ),
        "splitPreview": format_split_preview(split),
        "cashExpectedCents": _cash_expected_cents(sales),
        "activeRosterMembers": _detail_roster_rows(members, names),
    }


def _active_signup_minutes(signups: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    mins: dict[str, int] = {}
    for row in signups:
        if row.get("status", "ACTIVE") == "ACTIVE":
            pid = signup_profile_id(row)
            mins[pid] = mins.get(pid, 0) + ledger.as_int(row.get("actualMinutes"))
    return mins
