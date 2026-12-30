from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from . import show_sell_common as common
from . import unit_qr_ops

if TYPE_CHECKING:  # pragma: no cover
    from src.domain import inventory as inv_d
    from src.domain import show_and_sell as ss
    from src.storage import unit_ledger as ledger
    from src.storage.uow import TransactUnitOfWork, expected_version_condition
    from src.utils.dynamodb import tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
    from src.utils.logging import get_logger
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import show_and_sell as ss
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils.dynamodb import tables
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
        from utils.logging import get_logger
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils.dynamodb import tables
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response
        from ..utils.logging import get_logger

logger = get_logger(__name__)
_WE_OWE_MOVEMENTS = {"RESERVE": "WE_OWE_RESERVE", "RELEASE": "WE_OWE_RELEASE", "CANCEL": "WE_OWE_CANCEL"}
_WE_OWE_STATUS_FILTERS = frozenset({"ALL", "OPEN", "CLOSED"})
_PRE_FINALIZED_SALE_STATUSES = frozenset({"ACTIVE", "ENDED"})


def _resolve_we_owe_uc(req: HttpRequest, verified_uc: tuple[dict[str, Any], dict[str, Any]] | None) -> dict[str, Any]:
    if verified_uc is not None:
        return verified_uc[1]
    _, uc = common.require_uc_admin(common.require_caller_id(req), req.path_params["unitCampaignId"])
    return uc


def _we_owe_status_filter(req: HttpRequest) -> str:
    raw = req.query_params.get("status")
    if raw is None:
        return "ALL"
    if raw not in _WE_OWE_STATUS_FILTERS:
        raise AppError(ErrorCode.INVALID_INPUT, "status query param must be ALL, OPEN, or CLOSED")
    return raw


def _we_owe_matches_status(item: Mapping[str, Any], status_filter: str) -> bool:
    return status_filter == "ALL" or str(item.get("status", "OPEN")) == status_filter


def _we_owe_close_category(item: Mapping[str, Any]) -> str | None:
    if str(item.get("status", "OPEN")) != "CLOSED":
        return None
    ful, can = ledger.as_int(item.get("fulfilledQty")), ledger.as_int(item.get("cancelledQty"))
    return "FULFILLED" if ful > 0 and can == 0 else "CANCELLED"


def _we_owe_original_qty(item: Mapping[str, Any]) -> int:
    if item.get("originalQty") is not None:
        return ledger.as_int(item.get("originalQty"))
    return (
        ledger.as_int(item.get("fulfilledQty"))
        + ledger.as_int(item.get("cancelledQty"))
        + ledger.as_int(item.get("remainingQty"))
    )


def _enrich_we_owe(item: Mapping[str, Any], locations: Mapping[str, str]) -> dict[str, Any]:
    formatted = common.format_we_owe(item)
    orig = _we_owe_original_qty(item)
    unit_price = ledger.as_int(item.get("unitPriceCentsSnapshot", item.get("unitPriceCents")))
    return {
        **formatted,
        "locationName": locations.get(str(item["showAndSellId"]), ""),
        "originalQty": orig,
        "totalValueCents": orig * unit_price,
        "closeCategory": _we_owe_close_category(item),
    }


def _event_location_names(uc_pk: str, items: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    sks = sorted({str(i["showAndSellId"]) for i in items})
    rows = ledger.batch_get_ledger_items(uc_pk, sks)
    return {str(r["sk"]): str(r.get("locationName") or "") for r in rows}


def list_we_owe(
    req: HttpRequest,
    *,
    verified_uc: tuple[dict[str, Any], dict[str, Any]] | None = None,
) -> HttpResponse:
    status_filter = _we_owe_status_filter(req)
    uc = _resolve_we_owe_uc(req, verified_uc)
    uc_pk = str(uc["unitCampaignId"])
    prods = common.load_catalog_products(str(uc["catalogId"]))
    matched = [r for r in ledger.query_ledger_prefix(uc_pk, "WE_OWE#") if _we_owe_matches_status(r, status_filter)]
    locations = _event_location_names(uc_pk, matched)
    obligations = sorted(
        (_enrich_we_owe(r, locations) for r in matched),
        key=lambda i: (0 if i["status"] == "OPEN" else 1, i["weOweId"]),
    )
    return json_response(
        {
            "unitCampaignId": uc_pk,
            "obligations": obligations,
            "sellableKernelQtyByProduct": common.sellable_by_product(uc_pk),
            "productNames": {pid: str(d.get("productName") or pid) for pid, d in prods.items()},
        }
    )


def _plan_action(action: str, ow: Mapping[str, Any], qty: Any, sellable: int, source: Any) -> ss.WeOweTransitionPlan:
    if action == "RESERVE":
        return ss.plan_we_owe_reserve(ow, qty, sellable)
    if action == "RELEASE":
        return ss.plan_we_owe_release(ow, qty)
    if action == "FULFILL":
        return ss.plan_we_owe_fulfill_v2(ow, qty, source)
    return ss.plan_we_owe_cancel(ow, qty)


def _mov_meta(plan: ss.WeOweTransitionPlan) -> tuple[str, int]:
    if plan.action == "FULFILL":
        mov_type = "WE_OWE_FULFILLMENT" if plan.source == "RESERVED_KERNEL" else "WE_OWE_EXTERNAL_FULFILLMENT"
    else:
        mov_type = _WE_OWE_MOVEMENTS[plan.action]
    if mov_type in {"WE_OWE_EXTERNAL_FULFILLMENT", "WE_OWE_CANCEL"}:
        return mov_type, 0
    delta = plan.kernel_physical_delta if plan.kernel_physical_delta != 0 else -plan.sold_in_possession_delta
    return mov_type, delta


def _append_transition(
    uow: TransactUnitOfWork,
    uc_pk: str,
    ow: Mapping[str, Any],
    plan: ss.WeOweTransitionPlan,
    note: str | None,
    actor_label: str,
    actor_id: str,
    now: str,
) -> dict[str, Any]:
    cond, cond_vals = expected_version_condition(ledger.as_int(ow.get("version"), 1))
    fulfillments = common.as_list(ow, "fulfillments")
    if plan.action == "FULFILL":
        fulfillments.append(
            {
                "fulfillmentId": str(uuid.uuid4()),
                "source": plan.source,
                "quantity": plan.qty,
                "note": note,
                "actorAccountId": actor_id,
                "actorLabel": actor_label,
                "fulfilledAt": now,
            }
        )
    fields: dict[str, Any] = {
        "fulfilledQty": plan.fulfilled_qty,
        "cancelledQty": plan.cancelled_qty,
        "remainingQty": plan.remaining_qty,
        "reservedQty": plan.reserved_qty,
        "status": plan.status,
        "fulfillments": fulfillments,
        "version": plan.next_version,
        "updatedAt": now,
    }
    expr = "SET fulfilledQty = :ful, cancelledQty = :can, remainingQty = :rem, reservedQty = :res, #st = :st, fulfillments = :fl, version = :nv, updatedAt = :now"
    vals: dict[str, Any] = {
        **cond_vals,
        ":open": "OPEN",
        ":ful": plan.fulfilled_qty,
        ":can": plan.cancelled_qty,
        ":rem": plan.remaining_qty,
        ":res": plan.reserved_qty,
        ":st": plan.status,
        ":fl": fulfillments,
        ":nv": plan.next_version,
        ":now": now,
    }
    if plan.close_reason is not None:
        fields["closeReason"], expr, vals[":cr"] = plan.close_reason, f"{expr}, closeReason = :cr", plan.close_reason
    common.ledger_update(
        uow, uc_pk, str(ow["weOweId"]), expr, cond=f"{cond} AND #st = :open", names={"#st": "status"}, vals=vals
    )
    return {**ow, **fields}


def _apply_we_owe_bal(
    uow: TransactUnitOfWork, uc_pk: str, bal: inv_d.ProductBalance, plan: ss.WeOweTransitionPlan, now: str
) -> dict[str, Any] | None:
    if plan.kernel_physical_delta == 0 and plan.sold_in_possession_delta == 0:
        return None
    return common.append_balance_upsert(
        uow, uc_pk, bal, phys_delta=plan.kernel_physical_delta, sold_delta=plan.sold_in_possession_delta, now=now
    )


def _assert_we_owe_version(ow: Mapping[str, Any], exp_ver: int) -> None:
    if ledger.as_int(ow.get("version"), 1) != exp_ver:
        raise AppError(
            ErrorCode.CONFLICT,
            common.WE_OWE_VERSION_MISMATCH_MSG,
            details={"subcode": "WE_OWE_VERSION_STALE"},
        )


def _log_we_owe_cancel(req: HttpRequest, action: str, uc_pk: str, wid: str, eid: str, qty: int) -> None:
    if action == "CANCEL":
        logger.info(
            "SS_WE_OWE_CANCELLED",
            actor_sub=req.caller_sub,
            unitCampaignId=uc_pk,
            weOweId=wid,
            showAndSellId=eid,
            quantity=qty,
        )


def _reopened_event_error() -> AppError:
    return AppError(
        ErrorCode.CONFLICT,
        "We Owe obligations cannot be modified while the event is reopened",
        details={"subcode": "EVENT_REOPENED"},
    )


def _require_we_owe_event_not_reopened(uc_pk: str, event_id: str) -> None:
    event = ledger.get_ledger_item(uc_pk, event_id)
    if event is None:
        raise AppError(ErrorCode.NOT_FOUND, "Show & Sell event not found")
    if event.get("status") == "REOPENED":
        raise _reopened_event_error()


def _is_we_owe_stale_conflict(exc: AppError) -> bool:
    return exc.error_code == ErrorCode.CONFLICT and exc.details.get("subcode") == "WE_OWE_VERSION_STALE"


def _commit_we_owe_tx(
    uow: TransactUnitOfWork,
    req: HttpRequest,
    op_name: str,
    uc_pk: str,
    event_id: str,
    body: Mapping[str, Any],
    payload: dict[str, Any],
    wid: str,
    idem_pair: tuple[str | None, Any],
) -> dict[str, Any]:
    try:
        return common.commit_tx(
            uow,
            req,
            op_name,
            uc_pk,
            body,
            payload,
            resource_scope=wid,
            idem_pair=idem_pair,
            conflict_subcode="WE_OWE_VERSION_STALE",
            conflict_msg=common.WE_OWE_VERSION_MISMATCH_MSG,
        )
    except AppError as exc:
        if _is_we_owe_stale_conflict(exc):
            _require_we_owe_event_not_reopened(uc_pk, event_id)
        raise


def _guard_we_owe_reserve_unassigned(
    uow: TransactUnitOfWork,
    uc_pk: str,
    product_id: str,
    bal: inv_d.ProductBalance,
    plan: ss.WeOweTransitionPlan,
) -> None:
    if plan.action != "RESERVE":
        return
    assigned_open_qty, open_alloc_rows = ledger.load_open_allocations_for_product(uc_pk, product_id)
    ledger.assert_unassigned_available(bal, assigned_open_qty, plan.qty)
    ledger.append_open_alloc_condition_checks(uow, uc_pk, open_alloc_rows)


def _run_we_owe_transition(req: HttpRequest, action: str) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc, ow = common.load_we_owe_for_admin(caller_id, req.path_params["weOweId"])
    uc_pk, wid, pid = str(uc["unitCampaignId"]), str(ow["weOweId"]), str(ow["productId"])
    event_id = str(ow["showAndSellId"])
    body, op_name = common.require_dict_body(req.json_body), f"{action.lower()}WeOwe"
    exp_ver = inv_d.validate_expected_version(body.get("expectedVersion"))
    idem_pair = common.check_idempotency(req, op_name, uc_pk, body, resource_scope=wid)
    if idem_pair[1] is not None and idem_pair[1].replay is not None:
        return json_response(idem_pair[1].replay)
    _require_we_owe_event_not_reopened(uc_pk, event_id)
    _assert_we_owe_version(ow, exp_ver)
    qty = body["quantity"] if "quantity" in body else body.get("qty")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    note = inv_d.validate_reason(body.get("note"), required=False) or None
    bal = ledger.balance_from_item(pid, ledger.get_ledger_item(uc_pk, ledger.balance_sk(pid)))
    plan = _plan_action(action, ow, qty, bal.kernel_physical_qty - bal.sold_in_possession_qty, body.get("source"))
    now, uow = common.now_iso(), TransactUnitOfWork()
    uow.condition_check(
        tables.unit_campaign_ledger.table_name,
        {"pk": uc_pk, "sk": event_id},
        "attribute_exists(pk) AND #st <> :reopened",
        expression_attribute_names={"#st": "status"},
        expression_attribute_values={":reopened": "REOPENED"},
    )
    _guard_we_owe_reserve_unassigned(uow, uc_pk, pid, bal, plan)
    actor_label = common.actor_label(req)
    updated_ow = _append_transition(uow, uc_pk, ow, plan, note, actor_label, caller_id, now)
    bal_item = _apply_we_owe_bal(uow, uc_pk, bal, plan, now)
    mov_type, mov_delta = _mov_meta(plan)
    mov = ledger.build_movement_item(
        unit_campaign_pk=uc_pk,
        movement_type=mov_type,
        product_id=pid,
        quantity_delta=mov_delta,
        actor_account_id=caller_id,
        actor_label=actor_label,
        reason=note or reason,
        occurred_at=now,
        source=plan.source,
        physical_delta=plan.kernel_physical_delta,
        sold_in_possession_delta=plan.sold_in_possession_delta,
        council_on_order_delta=0,
        custody_delta=0,
        show_and_sell_id=event_id,
        sale_id=str(ow["saleId"]),
        we_owe_id=wid,
    )
    common.ledger_put(uow, mov)
    payload = {
        "obligation": common.format_we_owe(updated_ow),
        "balance": bal_item,
        "movement": common.format_ss_movement(mov),
    }
    result = _commit_we_owe_tx(uow, req, op_name, uc_pk, event_id, body, payload, wid, idem_pair)
    _log_we_owe_cancel(req, action, uc_pk, wid, event_id, plan.qty)
    return json_response(result)


def reserve_we_owe(req: HttpRequest) -> HttpResponse:
    return _run_we_owe_transition(req, "RESERVE")


def release_we_owe(req: HttpRequest) -> HttpResponse:
    return _run_we_owe_transition(req, "RELEASE")


def fulfill_we_owe(req: HttpRequest) -> HttpResponse:
    return _run_we_owe_transition(req, "FULFILL")


def cancel_we_owe(req: HttpRequest) -> HttpResponse:
    return _run_we_owe_transition(req, "CANCEL")


def _load_event_allocs(uc_pk: str, event_id: str) -> dict[str, dict[str, Any]]:
    return {
        str(r["productId"]): r
        for r in ledger.query_ledger_prefix(uc_pk, "ALLOC#")
        if r.get("showAndSellId") == event_id and r.get("status") == "OPEN"
    }


def _load_sale_we_owe(uc_pk: str, sale_id: str) -> dict[str, dict[str, Any]]:
    return {str(r["lineItemId"]): r for r in ledger.query_ledger_prefix(uc_pk, "WE_OWE#") if r.get("saleId") == sale_id}


def _sum_imm(lines: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for ln in lines:
        pid = str(ln["productId"])
        totals[pid] = totals.get(pid, 0) + ledger.as_int(ln.get("immediateQty"))
    return totals


def _load_sale(uc_pk: str, event_id: str, raw_sale_id: str) -> tuple[str, dict[str, Any]]:
    sale_id = common.normalize_sale_id_param(raw_sale_id)
    sale = ledger.get_ledger_item(uc_pk, ledger.sale_sk(event_id, sale_id))
    if sale is None:
        raise AppError(ErrorCode.NOT_FOUND, "Sale not found")
    return sale_id, sale


def build_we_owe_item(
    uc_pk: str, uid: str, eid: str, sale_id: str, line: Mapping[str, Any], buyer: Mapping[str, Any], now: str
) -> dict[str, Any]:
    wid, qty = f"WE_OWE#{uuid.uuid4()}", ledger.as_int(line.get("weOweQty"))
    item: dict[str, Any] = {
        "pk": uc_pk,
        "sk": wid,
        "weOweId": wid,
        "unitId": uid,
        "unitCampaignId": uc_pk,
        "showAndSellId": eid,
        "saleId": sale_id,
        "lineItemId": str(line["lineItemId"]),
        "productId": str(line["productId"]),
        "productNameSnapshot": str(line.get("productNameSnapshot", "")),
        "unitPriceCentsSnapshot": ledger.as_int(line.get("unitPriceCentsSnapshot")),
        "buyerName": str(buyer.get("buyerName") or ""),
        "originalQty": qty,
        "fulfilledQty": 0,
        "cancelledQty": 0,
        "remainingQty": qty,
        "reservedQty": 0,
        "status": "OPEN",
        "fulfillments": [],
        "version": 1,
        "createdAt": now,
        "updatedAt": now,
    }
    for key in ("buyerPhone", "buyerEmail"):
        if buyer.get(key) is not None:
            item[key] = str(buyer[key])
    return item


def put_we_owe_with_pointer(uow: TransactUnitOfWork, uid: str, uc_pk: str, item: dict[str, Any]) -> None:
    common.ledger_put(uow, item, cond="attribute_not_exists(pk)")
    common.ledger_put(
        uow,
        {"pk": ledger.we_owe_lookup_pk(str(item["weOweId"])), "sk": "POINTER", "unitId": uid, "unitCampaignId": uc_pk},
        cond="attribute_not_exists(pk)",
    )


def _compute_reconciled_ow(
    ow: Mapping[str, Any], new_qty: int, *, preserve_original: bool
) -> tuple[int, int, int, int, int, str]:
    ful, can, old_res = (
        ledger.as_int(ow.get("fulfilledQty")),
        ledger.as_int(ow.get("cancelledQty")),
        ledger.as_int(ow.get("reservedQty")),
    )
    if new_qty < ful:
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot reduce We Owe quantity below already fulfilled quantity",
            details={"subcode": "WE_OWE_BELOW_FULFILLED", "weOweId": str(ow["weOweId"])},
        )
    if preserve_original:
        orig = ledger.as_int(ow.get("originalQty"))
        new_can, new_rem, new_res = orig - ful, 0, 0
    else:
        orig = new_qty
        new_can = min(can, max(0, new_qty - ful))
        new_rem = new_qty - ful - new_can
        new_res = min(old_res, new_rem)
    return orig, new_can, new_rem, new_res, old_res - new_res, ("CLOSED" if new_rem == 0 and new_res == 0 else "OPEN")


def _buyer_sync_clauses(
    buyer_phone: str | None,
    buyer_email: str | None,
    *,
    sync_buyer_contact: bool,
) -> tuple[list[str], list[str], dict[str, Any]]:
    if not sync_buyer_contact:
        return [], [], {}
    sets: list[str] = []
    rems: list[str] = []
    vals: dict[str, Any] = {}
    for key, placeholder, raw in (("buyerPhone", ":bp", buyer_phone), ("buyerEmail", ":be", buyer_email)):
        if raw:
            sets.append(f"{key} = {placeholder}")
            vals[placeholder] = raw
        else:
            rems.append(key)
    return sets, rems, vals


def _build_reconcile_update(
    ow: Mapping[str, Any],
    orig: int,
    new_can: int,
    new_rem: int,
    new_res: int,
    st: str,
    buyer_name: str,
    buyer_phone: str | None,
    buyer_email: str | None,
    *,
    sync_buyer_contact: bool,
    now: str,
) -> tuple[str, dict[str, Any]]:
    ful = ledger.as_int(ow.get("fulfilledQty"))
    b_sets, b_rems, b_vals = _buyer_sync_clauses(buyer_phone, buyer_email, sync_buyer_contact=sync_buyer_contact)
    sets = [
        "originalQty = :orig",
        "cancelledQty = :can",
        "remainingQty = :rem",
        "reservedQty = :res",
        "#st = :st",
        "buyerName = :bn",
        "version = version + :o",
        "updatedAt = :n",
        *b_sets,
    ]
    vals: dict[str, Any] = {
        ":orig": orig,
        ":can": new_can,
        ":rem": new_rem,
        ":res": new_res,
        ":st": st,
        ":bn": buyer_name or str(ow.get("buyerName", "")),
        ":o": 1,
        ":n": now,
        **b_vals,
    }
    if st == "CLOSED":
        sets.append("closeReason = :cr")
        vals[":cr"] = "FULFILLED" if ful > 0 else "CANCELLED"
    else:
        b_rems.append("closeReason")
    expr = f"SET {', '.join(sets)}" + (f" REMOVE {', '.join(b_rems)}" if b_rems else "")
    return expr, vals


def reconcile_we_owe_line(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    sale_id: str,
    ow: Mapping[str, Any],
    new_qty: int,
    *,
    buyer_name: str,
    buyer_phone: str | None = None,
    buyer_email: str | None = None,
    sync_buyer_contact: bool = False,
    req: HttpRequest,
    reason: str,
    now: str,
    preserve_original: bool = False,
) -> int:
    orig, new_can, new_rem, new_res, released, st = _compute_reconciled_ow(
        ow, new_qty, preserve_original=preserve_original
    )
    cond, cond_vals = expected_version_condition(ledger.as_int(ow.get("version"), 1))
    expr, vals = _build_reconcile_update(
        ow,
        orig,
        new_can,
        new_rem,
        new_res,
        st,
        buyer_name,
        buyer_phone,
        buyer_email,
        sync_buyer_contact=sync_buyer_contact,
        now=now,
    )
    common.ledger_update(
        uow, uc_pk, str(ow["sk"]), expr, cond=cond, names={"#st": "status"}, vals={**cond_vals, **vals}
    )
    if released > 0:
        common.put_ss_movement(
            uow,
            uc_pk,
            "WE_OWE_RELEASE",
            str(ow["productId"]),
            released,
            req,
            reason,
            now,
            event_id=eid,
            sale_id=sale_id,
            we_owe_id=str(ow["weOweId"]),
        )
    return released


def _append_alloc_delta(
    uow: TransactUnitOfWork, uc_pk: str, alloc: Mapping[str, Any], imm_d: int, *, enforce_rem: bool, now: str
) -> None:
    new_sold = max(0, ledger.as_int(alloc.get("soldQty")) + imm_d)
    new_rem = max(0, ledger.as_int(alloc.get("allocatedQty")) - new_sold - ledger.as_int(alloc.get("releasedQty")))
    cond, vals = expected_version_condition(ledger.as_int(alloc.get("version"), 1))
    cond = f"{cond} AND #st = :op"
    vals.update({":s": new_sold, ":r": new_rem, ":o": 1, ":n": now, ":op": "OPEN"})
    if enforce_rem and imm_d > 0:
        cond, vals[":mr"] = f"{cond} AND remainingQty >= :mr", imm_d
    common.ledger_update(
        uow,
        uc_pk,
        str(alloc["sk"]),
        "SET soldQty = :s, remainingQty = :r, version = version + :o, updatedAt = :n",
        cond=cond,
        names={"#st": "status"},
        vals=vals,
    )


def _apply_one_product_stock(
    uow: TransactUnitOfWork,
    uc_pk: str,
    event: Mapping[str, Any],
    sale_id: str,
    pid: str,
    imm_d: int,
    sold_d: int,
    allocs: Mapping[str, Mapping[str, Any]],
    req: HttpRequest,
    mov_type: str,
    now: str,
) -> None:
    if imm_d != 0 or sold_d != 0:
        bal = ledger.balance_from_item(pid, ledger.get_ledger_item(uc_pk, ledger.balance_sk(pid)))
        common.append_balance_upsert(uow, uc_pk, bal, phys_delta=-imm_d, sold_delta=sold_d, now=now)
    if imm_d != 0:
        if pid in allocs:
            _append_alloc_delta(uow, uc_pk, allocs[pid], imm_d, enforce_rem=True, now=now)
        common.put_ss_movement(
            uow,
            uc_pk,
            mov_type,
            pid,
            -imm_d,
            req,
            f"{mov_type} {sale_id}",
            now,
            event_id=str(event["showAndSellId"]),
            sale_id=sale_id,
        )


def _apply_live_stock(
    uow: TransactUnitOfWork,
    uc_pk: str,
    event: Mapping[str, Any],
    sale_id: str,
    allocs: Mapping[str, Mapping[str, Any]],
    req: HttpRequest,
    mov_type: str,
    imm_deltas: Mapping[str, int],
    sold_deltas: Mapping[str, int],
    now: str,
) -> None:
    for pid in sorted(set(imm_deltas) | set(sold_deltas)):
        _apply_one_product_stock(
            uow, uc_pk, event, sale_id, pid, imm_deltas.get(pid, 0), sold_deltas.get(pid, 0), allocs, req, mov_type, now
        )


def _compute_rem_caps(allocs: Mapping[str, Mapping[str, Any]], existing: Mapping[str, Any] | None) -> dict[str, int]:
    old_imm = _sum_imm(common.as_list(existing, "lineItems")) if existing else {}
    return {pid: ledger.as_int(allocs[pid].get("remainingQty")) + old_imm.get(pid, 0) for pid in allocs}


def _all_event_alloc_qty(uc_pk: str, event_id: str) -> dict[str, int]:
    rows = ledger.query_ledger_prefix(uc_pk, "ALLOC#")
    return {
        str(r["productId"]): ledger.as_int(r.get("allocatedQty")) for r in rows if r.get("showAndSellId") == event_id
    }


def _active_other_sales_imm(uc_pk: str, event_id: str, exclude_id: str | None) -> dict[str, int]:
    return common.sold_immediate_by_product(
        ledger.query_ledger_prefix(uc_pk, f"SALE#{event_id}#"), exclude_sale_id=exclude_id
    )


def _reopened_rem_caps(uc_pk: str, event_id: str, existing: Mapping[str, Any] | None) -> dict[str, int]:
    all_ev_allocs = _all_event_alloc_qty(uc_pk, event_id)
    exclude_id = str(existing["saleId"]) if existing is not None else None
    sold = _active_other_sales_imm(uc_pk, event_id, exclude_id)
    return {pid: max(0, all_ev_allocs.get(pid, 0) - sold.get(pid, 0)) for pid in set(all_ev_allocs) | set(sold)}


def _price_sale_for_event(
    op: common.EventOp,
    allocs: Mapping[str, Mapping[str, Any]],
    *,
    sale_at: str,
    existing: Mapping[str, Any] | None = None,
    existing_ow: Mapping[str, Mapping[str, Any]] | None = None,
) -> ss.PricedSale:
    unit_pms = unit_qr_ops.format_unit_payment_methods(op.unit_meta, sign_qr=False)
    fulfilled = {lid: ledger.as_int(r.get("fulfilledQty")) for lid, r in (existing_ow or {}).items()}
    rem_caps = (
        None
        if op.event.get("weOweEnabled", False)
        else (
            _reopened_rem_caps(op.uc_pk, op.event_id, existing)
            if op.eff_status == "REOPENED"
            else _compute_rem_caps(allocs, existing)
        )
    )
    payload = {**common.normalize_sale_payload(op.body, unit_pms, existing_sale=existing), "saleAt": sale_at}
    priced = ss.validate_and_price_sale(
        payload,
        effective_status=op.eff_status,
        event_start_at=str(op.event["startAt"]),
        event_end_at=str(op.event["endAt"]),
        we_owe_enabled=bool(op.event.get("weOweEnabled", False)),
        catalog_products=common.load_catalog_products(str(op.unit_campaign["catalogId"])),
        unit_payment_methods=unit_pms,
        allowed_product_ids=None,
        remaining_allocations=rem_caps,
        existing_sale=existing,
        fulfilled_we_owe_by_line=fulfilled,
        line_id_factory=lambda _i: f"line-{uuid.uuid4().hex[:12]}",
    )
    _check_we_owe_product_immutable(priced.line_items, existing_ow)
    return priced


def _union_event_product_ids(event: Mapping[str, Any], priced: ss.PricedSale) -> list[str]:
    merged = [str(pid) for pid in common.as_list(event, "productIds")]
    for line in priced.line_items:
        if line.product_id not in merged:
            merged.append(line.product_id)
    return merged


def _assert_immediate_alloc_caps(
    allocs: Mapping[str, Mapping[str, Any]],
    existing: Mapping[str, Any] | None,
    lines: Sequence[Mapping[str, Any]],
    eff_status: str,
) -> None:
    if eff_status not in _PRE_FINALIZED_SALE_STATUSES:
        return
    new_imm = _sum_imm(lines)
    caps = _compute_rem_caps(allocs, existing)
    for pid in sorted(new_imm):
        cap = ledger.as_int(caps.get(pid, 0))
        if new_imm[pid] > cap:
            raise AppError(
                ErrorCode.CONFLICT,
                f"Immediate quantity for product {pid} exceeds remaining event allocation ({max(0, cap)} available); unallocated units must be entered as We Owe (weOweQty).",
                details={
                    "subcode": "EXCEEDS_REMAINING_ALLOCATION",
                    "productId": pid,
                    "remainingAllocationQty": max(0, cap),
                    "requestedImmediateQty": new_imm[pid],
                },
            )


def _check_we_owe_product_immutable(
    lines: Sequence[ss.PricedSaleLine],
    existing_ow: Mapping[str, Mapping[str, Any]] | None,
) -> None:
    if not existing_ow:
        return
    for line in lines:
        ow = existing_ow.get(line.line_item_id)
        if ow is not None and str(ow.get("productId")) != line.product_id:
            raise AppError(
                ErrorCode.INVALID_INPUT,
                f"Cannot change productId on lineItemId {line.line_item_id} linked to a We Owe obligation",
            )


def _sale_metrics_clauses(count_delta: int, cents_delta: int) -> tuple[tuple[str, ...], dict[str, Any]]:
    return (
        (
            "activeSaleCount = if_not_exists(activeSaleCount, :zero) + :sc_d",
            "totalSalesCents = if_not_exists(totalSalesCents, :zero) + :tc_d",
        ),
        {":zero": 0, ":sc_d": count_delta, ":tc_d": cents_delta},
    )


def _validate_positive_revision(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise AppError(ErrorCode.INVALID_INPUT, "expectedRevision must be a positive integer")
    return raw


def _validate_expected_revision(body: Mapping[str, Any], existing: Mapping[str, Any]) -> int:
    actual = ledger.as_int(existing.get("revision"), 1)
    raw = body.get("expectedRevision")
    if raw is None:
        return actual
    if _validate_positive_revision(raw) != actual:
        raise AppError(
            ErrorCode.CONFLICT,
            common.SALE_REVISION_MISMATCH_MSG,
            details={"subcode": "STALE_SALE_REVISION"},
        )
    return actual


def _build_sale_item(
    sale_id: str, eid: str, uc_pk: str, priced: ss.PricedSale, actor_id: str, now: str
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "pk": uc_pk,
        "sk": ledger.sale_sk(eid, sale_id),
        "saleId": sale_id,
        "showAndSellId": eid,
        "unitCampaignId": uc_pk,
        "saleAt": priced.sale_at,
        "status": "ACTIVE",
        "revision": 1,
        "paymentMethodSnapshot": priced.payment_method_snapshot.to_dict(),
        "lineItems": [ln.to_dict() for ln in priced.line_items],
        "totalCents": priced.total_cents,
        "priorRevisions": [],
        "enteredByAccountId": actor_id,
        "createdAt": now,
        "updatedAt": now,
    }
    for key, val in (
        ("buyerName", priced.buyer_name),
        ("buyerPhone", priced.buyer_phone),
        ("buyerEmail", priced.buyer_email),
    ):
        if val is not None:
            item[key] = val
    return item


def _create_sale_we_owe(
    uow: TransactUnitOfWork, uid: str, uc_pk: str, eid: str, sale_item: Mapping[str, Any], now: str
) -> list[dict[str, Any]]:
    created = [
        build_we_owe_item(uc_pk, uid, eid, str(sale_item["saleId"]), ln, sale_item, now)
        for ln in sale_item["lineItems"]
        if ledger.as_int(ln.get("weOweQty")) > 0
    ]
    for ow in created:
        put_we_owe_with_pointer(uow, uid, uc_pk, ow)
    return [common.format_we_owe(ow) for ow in created]


def create_sale(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(req, "createSale", idempotent=True)
    if op.replay is not None:
        return json_response(op.replay, status_code=201)
    allocs = _load_event_allocs(op.uc_pk, op.event_id)
    now = common.now_iso()
    sale_at = ss.resolve_default_sale_at(
        op.body.get("saleAt"),
        event_start_at=str(op.event["startAt"]),
        event_end_at=str(op.event["endAt"]),
        now_iso=now,
    )
    priced = _price_sale_for_event(op, allocs, sale_at=sale_at)
    sale_id, uow = f"SALE#{uuid.uuid4()}", TransactUnitOfWork()
    sale_item = _build_sale_item(sale_id, op.event_id, op.uc_pk, priced, caller_id, now)
    _assert_immediate_alloc_caps(allocs, None, sale_item["lineItems"], op.eff_status)
    common.ledger_put(uow, sale_item, cond="attribute_not_exists(pk)")
    m_clauses, m_vals = _sale_metrics_clauses(1, priced.total_cents)
    product_ids = _union_event_product_ids(op.event, priced)
    next_ver = common.append_event_version_bump(
        uow,
        op.uc_pk,
        op.event_id,
        op.expected_version,
        caller_id,
        now,
        extra_clauses=(*m_clauses, "productIds = :eventProducts"),
        extra_values={**m_vals, ":eventProducts": product_ids},
    )
    created_ow: list[dict[str, Any]] = []
    if op.eff_status != "REOPENED":
        _apply_live_stock(
            uow,
            op.uc_pk,
            op.event,
            sale_id,
            allocs,
            req,
            "SHOW_AND_SELL_SALE",
            _sum_imm(sale_item["lineItems"]),
            {},
            now,
        )
        created_ow = _create_sale_we_owe(uow, str(op.unit_meta["unitId"]), op.uc_pk, op.event_id, sale_item, now)
    return json_response(
        common.commit_tx(
            uow,
            req,
            "createSale",
            op.uc_pk,
            op.body,
            {
                "sale": common.format_sale(sale_item),
                "eventVersion": next_ver,
                "createdWeOwe": created_ow,
                "productIds": product_ids,
            },
            resource_scope=op.event_id,
            idem_pair=op.idem_pair,
        ),
        status_code=201,
    )


def _add_released_delta(sold_deltas: dict[str, int], ow: Mapping[str, Any], released: int) -> None:
    if released > 0:
        pid = str(ow["productId"])
        sold_deltas[pid] = sold_deltas.get(pid, 0) - released


def _add_new_ow_lines(
    uow: TransactUnitOfWork,
    uid: str,
    uc_pk: str,
    eid: str,
    sale: Mapping[str, Any],
    new_lines: Mapping[str, Mapping[str, Any]],
    existing_ow: Mapping[str, Mapping[str, Any]],
    now: str,
) -> None:
    for lid, ln in new_lines.items():
        if lid not in existing_ow and ledger.as_int(ln.get("weOweQty")) > 0:
            put_we_owe_with_pointer(
                uow, uid, uc_pk, build_we_owe_item(uc_pk, uid, eid, str(sale["saleId"]), ln, sale, now)
            )


def _opt_str(mapping: Mapping[str, Any], key: str) -> str | None:
    return str(mapping[key]) if mapping.get(key) is not None else None


def _reconcile_updated_ow(
    uow: TransactUnitOfWork,
    uid: str,
    uc_pk: str,
    eid: str,
    sale: Mapping[str, Any],
    existing_ow: Mapping[str, Mapping[str, Any]],
    req: HttpRequest,
    now: str,
) -> dict[str, int]:
    sale_id = str(sale["saleId"])
    sold_deltas: dict[str, int] = {}
    new_lines = {str(ln["lineItemId"]): ln for ln in sale["lineItems"]}
    for lid, ow in existing_ow.items():
        new_qty = ledger.as_int(new_lines[lid].get("weOweQty")) if lid in new_lines else 0
        rel = reconcile_we_owe_line(
            uow,
            uc_pk,
            eid,
            sale_id,
            ow,
            new_qty,
            buyer_name=str(sale.get("buyerName") or ""),
            buyer_phone=_opt_str(sale, "buyerPhone"),
            buyer_email=_opt_str(sale, "buyerEmail"),
            sync_buyer_contact=True,
            req=req,
            reason=f"Sale {sale_id} correction",
            now=now,
        )
        _add_released_delta(sold_deltas, ow, rel)
    _add_new_ow_lines(uow, uid, uc_pk, eid, sale, new_lines, existing_ow, now)
    return sold_deltas


def _is_sale_stale(uc_pk: str, event_id: str, sale_id: str, expected_rev: int) -> bool:
    fresh = ledger.get_ledger_item(uc_pk, ledger.sale_sk(event_id, sale_id))
    return fresh is None or fresh.get("status") != "ACTIVE" or ledger.as_int(fresh.get("revision"), 1) != expected_rev


def _commit_sale_tx(
    uow: TransactUnitOfWork,
    req: HttpRequest,
    op_name: str,
    op: common.EventOp,
    sale_id: str,
    expected_rev: int,
    result_payload: dict[str, Any],
    idem_pair: tuple[str | None, Any],
) -> dict[str, Any]:
    scope = f"{op.event_id}#{sale_id}"
    try:
        return common.commit_tx(
            uow, req, op_name, op.uc_pk, op.body, result_payload, resource_scope=scope, idem_pair=idem_pair
        )
    except AppError as exc:
        if exc.error_code == ErrorCode.CONFLICT and _is_sale_stale(op.uc_pk, op.event_id, sale_id, expected_rev):
            raise AppError(
                ErrorCode.CONFLICT, common.SALE_REVISION_MISMATCH_MSG, details={"subcode": "STALE_SALE_REVISION"}
            ) from None
        raise


def _check_deferred_sale_op(
    op: common.EventOp,
    *,
    allowed: frozenset[str] | None = None,
    disallow_msg: str = "",
    disallow_subcode: str = "",
) -> None:
    if op.body.get("expectedRevision") is not None:
        common.check_op_preconditions(op, allowed=allowed, disallow_msg=disallow_msg, disallow_subcode=disallow_subcode)


def update_sale(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op, sale_id = common.begin_sale_op(req, "updateSale")
    if op.replay is not None:
        return json_response(op.replay)
    _, existing = _load_sale(op.uc_pk, op.event_id, sale_id)
    common.require_status_in(
        str(existing.get("status", "ACTIVE")), frozenset({"ACTIVE"}), "Voided sales cannot be edited", "SALE_VOIDED"
    )
    reason = ss.validate_required_reason(op.body.get("reason"), label="reason")
    expected_rev = _validate_expected_revision(op.body, existing)
    _check_deferred_sale_op(op)
    allocs, existing_ow = _load_event_allocs(op.uc_pk, op.event_id), _load_sale_we_owe(op.uc_pk, sale_id)
    now = common.now_iso()
    sale_at = ss.resolve_default_sale_at(
        op.body.get("saleAt"),
        event_start_at=str(op.event["startAt"]),
        event_end_at=str(op.event["endAt"]),
        now_iso=now,
        existing_sale_at=str(existing["saleAt"]),
    )
    priced = _price_sale_for_event(op, allocs, sale_at=sale_at, existing=existing, existing_ow=existing_ow)
    uow = TransactUnitOfWork()
    revision_entry = ss.build_sale_revision_entry(existing, reason=reason, edited_by=caller_id, edited_at=now)
    prior_revs = [*common.as_list(existing, "priorRevisions"), revision_entry][-ss.MAX_SALE_PRIOR_REVISIONS :]
    updated = {
        **_build_sale_item(
            sale_id, op.event_id, op.uc_pk, priced, str(existing.get("enteredByAccountId") or caller_id), now
        ),
        "updatedByAccountId": caller_id,
        "revision": expected_rev + 1,
        "priorRevisions": prior_revs,
        "createdAt": str(existing.get("createdAt", now)),
    }
    _assert_immediate_alloc_caps(allocs, existing, updated["lineItems"], op.eff_status)
    common.ledger_put(
        uow,
        updated,
        cond="revision = :exp_rev AND #st = :active",
        names={"#st": "status"},
        vals={":exp_rev": expected_rev, ":active": "ACTIVE"},
    )
    cents_delta = priced.total_cents - ledger.as_int(existing.get("totalCents"))
    m_clauses, m_vals = _sale_metrics_clauses(0, cents_delta)
    product_ids = _union_event_product_ids(op.event, priced)
    next_ver = common.append_event_version_bump(
        uow,
        op.uc_pk,
        op.event_id,
        op.expected_version,
        caller_id,
        now,
        extra_clauses=(*m_clauses, "productIds = :eventProducts"),
        extra_values={**m_vals, ":eventProducts": product_ids},
    )
    if op.eff_status != "REOPENED":
        sold_d = _reconcile_updated_ow(
            uow, str(op.unit_meta["unitId"]), op.uc_pk, op.event_id, updated, existing_ow, req, now
        )
        old_i, new_i = _sum_imm(common.as_list(existing, "lineItems")), _sum_imm(updated["lineItems"])
        imm_d = {pid: new_i.get(pid, 0) - old_i.get(pid, 0) for pid in set(new_i) | set(old_i)}
        _apply_live_stock(
            uow, op.uc_pk, op.event, sale_id, allocs, req, "SHOW_AND_SELL_SALE_CORRECTION", imm_d, sold_d, now
        )
    result = _commit_sale_tx(
        uow,
        req,
        "updateSale",
        op,
        sale_id,
        expected_rev,
        {"sale": common.format_sale(updated), "eventVersion": next_ver, "productIds": product_ids},
        op.idem_pair,
    )
    logger.info(
        "SS_SALE_UPDATED",
        actor_sub=req.caller_sub,
        unitCampaignId=op.uc_pk,
        showAndSellId=op.event_id,
        saleId=sale_id,
        revision=expected_rev + 1,
    )
    return json_response(result)


def _void_linked_ow(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    sale_id: str,
    existing_ow: Mapping[str, Mapping[str, Any]],
    req: HttpRequest,
    reason: str,
    now: str,
) -> dict[str, int]:
    sold_deltas: dict[str, int] = {}
    for ow in existing_ow.values():
        if ow.get("status") == "OPEN":
            rel = reconcile_we_owe_line(
                uow,
                uc_pk,
                eid,
                sale_id,
                ow,
                0,
                buyer_name="",
                req=req,
                reason=reason,
                now=now,
                preserve_original=True,
            )
            if rel > 0:
                pid = str(ow["productId"])
                sold_deltas[pid] = sold_deltas.get(pid, 0) - rel
    return sold_deltas


def _load_voidable_sale(
    uc_pk: str, eid: str, raw_sale_id: str
) -> tuple[str, dict[str, Any], dict[str, dict[str, Any]]]:
    sale_id, existing = _load_sale(uc_pk, eid, raw_sale_id)
    common.require_status_in(
        str(existing.get("status", "ACTIVE")), frozenset({"ACTIVE"}), "Sale is already voided", "SALE_ALREADY_VOIDED"
    )
    existing_ow = _load_sale_we_owe(uc_pk, sale_id)
    if any(ledger.as_int(ow.get("fulfilledQty")) > 0 for ow in existing_ow.values()):
        raise AppError(
            ErrorCode.CONFLICT,
            "Cannot void a sale with fulfilled We Owe quantities",
            details={"subcode": "WE_OWE_ALREADY_FULFILLED"},
        )
    return sale_id, existing, existing_ow


def void_sale(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op, sale_id = common.begin_sale_op(
        req,
        "voidSale",
        allowed=ss.SALE_ALLOWED_STATUSES,
        disallow_msg="Sales cannot be voided in the current event status",
        disallow_subcode="EVENT_STATUS_DISALLOWS_SALE",
    )
    if op.replay is not None:
        return json_response(op.replay)
    _, existing, existing_ow = _load_voidable_sale(op.uc_pk, op.event_id, sale_id)
    expected_rev = _validate_expected_revision(op.body, existing)
    _check_deferred_sale_op(
        op,
        allowed=ss.SALE_ALLOWED_STATUSES,
        disallow_msg="Sales cannot be voided in the current event status",
        disallow_subcode="EVENT_STATUS_DISALLOWS_SALE",
    )
    reason, now, uow = (
        ss.validate_required_reason(op.body.get("reason"), label="reason"),
        common.now_iso(),
        TransactUnitOfWork(),
    )
    common.ledger_update(
        uow,
        op.uc_pk,
        str(existing["sk"]),
        "SET #st = :v, voidedAt = :n, voidReason = :r, voidedByAccountId = :vb, updatedAt = :n",
        cond="revision = :exp_rev AND #st = :a",
        names={"#st": "status"},
        vals={":v": "VOIDED", ":a": "ACTIVE", ":exp_rev": expected_rev, ":n": now, ":r": reason, ":vb": caller_id},
    )
    m_clauses, m_vals = _sale_metrics_clauses(-1, -ledger.as_int(existing.get("totalCents")))
    next_ver = common.append_event_version_bump(
        uow, op.uc_pk, op.event_id, op.expected_version, caller_id, now, extra_clauses=m_clauses, extra_values=m_vals
    )
    if op.eff_status != "REOPENED":
        sold_d = _void_linked_ow(uow, op.uc_pk, op.event_id, sale_id, existing_ow, req, reason, now)
        imm_d = {pid: -qty for pid, qty in _sum_imm(common.as_list(existing, "lineItems")).items()}
        _apply_live_stock(
            uow,
            op.uc_pk,
            op.event,
            sale_id,
            _load_event_allocs(op.uc_pk, op.event_id),
            req,
            "SHOW_AND_SELL_SALE_VOID",
            imm_d,
            sold_d,
            now,
        )
    updated = {
        **existing,
        "status": "VOIDED",
        "voidedAt": now,
        "voidReason": reason,
        "voidedByAccountId": caller_id,
        "updatedAt": now,
    }
    result = _commit_sale_tx(
        uow,
        req,
        "voidSale",
        op,
        sale_id,
        expected_rev,
        {"sale": common.format_sale(updated), "eventVersion": next_ver},
        op.idem_pair,
    )
    logger.info(
        "SS_SALE_VOIDED",
        actor_sub=req.caller_sub,
        unitCampaignId=op.uc_pk,
        showAndSellId=op.event_id,
        saleId=sale_id,
    )
    return json_response(result)
