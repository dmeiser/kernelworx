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
    from src.utils.errors import AppError, ErrorCode
    from src.utils.http_router import HttpRequest, HttpResponse, json_response
else:  # pragma: no cover
    try:
        from domain import inventory as inv_d
        from domain import show_and_sell as ss
        from storage import unit_ledger as ledger
        from storage.uow import TransactUnitOfWork, expected_version_condition
        from utils.errors import AppError, ErrorCode
        from utils.http_router import HttpRequest, HttpResponse, json_response
    except ModuleNotFoundError:
        from ..domain import inventory as inv_d
        from ..domain import show_and_sell as ss
        from ..storage import unit_ledger as ledger
        from ..storage.uow import TransactUnitOfWork, expected_version_condition
        from ..utils.errors import AppError, ErrorCode
        from ..utils.http_router import HttpRequest, HttpResponse, json_response

_WE_OWE_MOVEMENTS = {"RESERVE": "WE_OWE_RESERVE", "RELEASE": "WE_OWE_RELEASE", "CANCEL": "WE_OWE_CANCEL"}


def list_we_owe(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc = common.require_uc_admin(caller_id, req.path_params["unitCampaignId"])
    uc_pk = str(uc["unitCampaignId"])
    prods = common.load_catalog_products(str(uc["catalogId"]))
    obligations = sorted(
        (common.format_we_owe(r) for r in ledger.query_ledger_prefix(uc_pk, "WE_OWE#")),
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
    return ss.plan_we_owe_fulfill(ow, qty, source) if action == "FULFILL" else ss.plan_we_owe_cancel(ow, qty)


def _mov_meta(plan: ss.WeOweTransitionPlan) -> tuple[str, int]:
    mov_type = (
        ("WE_OWE_FULFILLMENT" if plan.source == "KERNEL_STOCK" else "WE_OWE_EXTERNAL_FULFILLMENT")
        if plan.action == "FULFILL"
        else _WE_OWE_MOVEMENTS[plan.action]
    )
    delta = (
        plan.kernel_physical_delta
        if plan.kernel_physical_delta != 0
        else (-plan.sold_in_possession_delta if plan.sold_in_possession_delta != 0 else plan.qty)
    )
    return mov_type, delta


def _append_transition(
    uow: TransactUnitOfWork,
    uc_pk: str,
    ow: Mapping[str, Any],
    plan: ss.WeOweTransitionPlan,
    reason: str,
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
                "reason": reason,
                "actorAccountId": actor_id,
                "occurredAt": now,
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


def _run_we_owe_transition(req: HttpRequest, action: str) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    _, uc, ow = common.load_we_owe_for_admin(caller_id, req.path_params["weOweId"])
    uc_pk, wid, pid = str(uc["unitCampaignId"]), str(ow["weOweId"]), str(ow["productId"])
    body, op_name = common.require_dict_body(req.json_body), f"{action.lower()}WeOwe"
    exp_ver = inv_d.validate_expected_version(body.get("expectedVersion"))
    idem_pair = common.check_idempotency(req, op_name, uc_pk, body)
    if idem_pair[1] is not None and idem_pair[1].replay is not None:
        return json_response(idem_pair[1].replay)
    ledger.assert_version_matches(ledger.as_int(ow.get("version"), 1), exp_ver)
    qty = body["quantity"] if "quantity" in body else body.get("qty")
    reason = inv_d.validate_reason(body.get("reason"), required=False)
    bal = ledger.balance_from_item(pid, ledger.get_ledger_item(uc_pk, ledger.balance_sk(pid)))
    plan = _plan_action(action, ow, qty, bal.kernel_physical_qty - bal.sold_in_possession_qty, body.get("source"))
    now, uow = common.now_iso(), TransactUnitOfWork()
    updated_ow = _append_transition(uow, uc_pk, ow, plan, reason, caller_id, now)
    bal_item = _apply_we_owe_bal(uow, uc_pk, bal, plan, now)
    mov_type, mov_delta = _mov_meta(plan)
    mov = common.put_ss_movement(
        uow,
        uc_pk,
        mov_type,
        pid,
        mov_delta,
        req,
        reason,
        now,
        event_id=str(ow["showAndSellId"]),
        sale_id=str(ow["saleId"]),
        we_owe_id=wid,
    )
    return json_response(
        common.commit_tx(
            uow,
            req,
            op_name,
            uc_pk,
            body,
            {
                "obligation": common.format_we_owe(updated_ow),
                "balance": bal_item,
                "movement": common.format_ss_movement(mov),
            },
            idem_pair=idem_pair,
        )
    )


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


def reconcile_we_owe_line(
    uow: TransactUnitOfWork,
    uc_pk: str,
    eid: str,
    sale_id: str,
    ow: Mapping[str, Any],
    new_qty: int,
    *,
    buyer_name: str,
    req: HttpRequest,
    reason: str,
    now: str,
    preserve_original: bool = False,
) -> int:
    orig, new_can, new_rem, new_res, released, st = _compute_reconciled_ow(
        ow, new_qty, preserve_original=preserve_original
    )
    ful = ledger.as_int(ow.get("fulfilledQty"))
    cond, cond_vals = expected_version_condition(ledger.as_int(ow.get("version"), 1))
    expr = "SET originalQty = :orig, cancelledQty = :can, remainingQty = :rem, reservedQty = :res, #st = :st, buyerName = :bn, version = version + :o, updatedAt = :n"
    vals: dict[str, Any] = {
        **cond_vals,
        ":orig": orig,
        ":can": new_can,
        ":rem": new_rem,
        ":res": new_res,
        ":st": st,
        ":bn": buyer_name or str(ow.get("buyerName", "")),
        ":o": 1,
        ":n": now,
    }
    if st == "CLOSED":
        expr, vals[":cr"] = f"{expr}, closeReason = :cr", ("FULFILLED" if ful > 0 else "CANCELLED")
    else:
        expr += " REMOVE closeReason"
    common.ledger_update(uow, uc_pk, str(ow["sk"]), expr, cond=cond, names={"#st": "status"}, vals=vals)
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
            _append_alloc_delta(
                uow, uc_pk, allocs[pid], imm_d, enforce_rem=not bool(event.get("weOweEnabled", False)), now=now
            )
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


def _price_sale_for_event(
    op: common.EventOp,
    allocs: Mapping[str, Mapping[str, Any]],
    *,
    existing: Mapping[str, Any] | None = None,
    existing_ow: Mapping[str, Mapping[str, Any]] | None = None,
) -> ss.PricedSale:
    unit_pms = unit_qr_ops.format_unit_payment_methods(op.unit_meta, sign_qr=False)
    fulfilled = {lid: ledger.as_int(r.get("fulfilledQty")) for lid, r in (existing_ow or {}).items()}
    return ss.validate_and_price_sale(
        common.normalize_sale_payload(op.body, unit_pms, existing_sale=existing),
        effective_status=op.eff_status,
        event_start_at=str(op.event["startAt"]),
        event_end_at=str(op.event["endAt"]),
        we_owe_enabled=bool(op.event.get("weOweEnabled", False)),
        catalog_products=common.load_catalog_products(str(op.unit_campaign["catalogId"])),
        unit_payment_methods=unit_pms,
        remaining_allocations=None if op.eff_status == "REOPENED" else _compute_rem_caps(allocs, existing),
        existing_sale=existing,
        fulfilled_we_owe_by_line=fulfilled,
        line_id_factory=lambda _i: f"line-{uuid.uuid4().hex[:12]}",
    )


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
    priced, sale_id, now, uow = (
        _price_sale_for_event(op, allocs),
        f"SALE#{uuid.uuid4()}",
        common.now_iso(),
        TransactUnitOfWork(),
    )
    sale_item = _build_sale_item(sale_id, op.event_id, op.uc_pk, priced, caller_id, now)
    common.ledger_put(uow, sale_item, cond="attribute_not_exists(pk)")
    next_ver = common.append_event_version_bump(uow, op.uc_pk, op.event_id, op.expected_version, caller_id, now)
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
            {"sale": common.format_sale(sale_item), "eventVersion": next_ver, "createdWeOwe": created_ow},
            idem_pair=op.idem_pair,
        ),
        status_code=201,
    )


def _prior_rev(existing: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "revision": ledger.as_int(existing.get("revision"), 1),
        "saleAt": str(existing["saleAt"]),
        "paymentMethodSnapshot": common.as_dict(existing, "paymentMethodSnapshot"),
        "lineItems": [dict(ln) for ln in common.as_list(existing, "lineItems")],
        "totalCents": ledger.as_int(existing.get("totalCents")),
        "buyerName": existing.get("buyerName"),
        "buyerPhone": existing.get("buyerPhone"),
        "buyerEmail": existing.get("buyerEmail"),
        "updatedAt": str(existing.get("updatedAt", "")),
    }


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
            req=req,
            reason=f"Sale {sale_id} correction",
            now=now,
        )
        _add_released_delta(sold_deltas, ow, rel)
    _add_new_ow_lines(uow, uid, uc_pk, eid, sale, new_lines, existing_ow, now)
    return sold_deltas


def update_sale(req: HttpRequest) -> HttpResponse:
    caller_id = common.require_caller_id(req)
    op = common.begin_event_op(req, "updateSale", idempotent=True)
    if op.replay is not None:
        return json_response(op.replay)
    sale_id, existing = _load_sale(op.uc_pk, op.event_id, req.path_params["saleId"])
    common.require_status_in(
        str(existing.get("status", "ACTIVE")), frozenset({"ACTIVE"}), "Voided sales cannot be edited", "SALE_VOIDED"
    )
    allocs, existing_ow = _load_event_allocs(op.uc_pk, op.event_id), _load_sale_we_owe(op.uc_pk, sale_id)
    priced, now, uow = (
        _price_sale_for_event(op, allocs, existing=existing, existing_ow=existing_ow),
        common.now_iso(),
        TransactUnitOfWork(),
    )
    updated = {
        **_build_sale_item(sale_id, op.event_id, op.uc_pk, priced, caller_id, now),
        "revision": ledger.as_int(existing.get("revision"), 1) + 1,
        "priorRevisions": [*common.as_list(existing, "priorRevisions"), _prior_rev(existing)],
        "createdAt": str(existing.get("createdAt", now)),
    }
    common.ledger_put(uow, updated)
    next_ver = common.append_event_version_bump(uow, op.uc_pk, op.event_id, op.expected_version, caller_id, now)
    if op.eff_status != "REOPENED":
        sold_d = _reconcile_updated_ow(
            uow, str(op.unit_meta["unitId"]), op.uc_pk, op.event_id, updated, existing_ow, req, now
        )
        old_i, new_i = _sum_imm(common.as_list(existing, "lineItems")), _sum_imm(updated["lineItems"])
        imm_d = {pid: new_i.get(pid, 0) - old_i.get(pid, 0) for pid in set(new_i) | set(old_i)}
        _apply_live_stock(
            uow, op.uc_pk, op.event, sale_id, allocs, req, "SHOW_AND_SELL_SALE_CORRECTION", imm_d, sold_d, now
        )
    return json_response(
        common.commit_tx(
            uow,
            req,
            "updateSale",
            op.uc_pk,
            op.body,
            {"sale": common.format_sale(updated), "eventVersion": next_ver},
            idem_pair=op.idem_pair,
        )
    )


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
                reason=reason or f"Void sale {sale_id}",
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
    op = common.begin_event_op(
        req,
        "voidSale",
        allowed=ss.SALE_ALLOWED_STATUSES,
        disallow_msg="Sales cannot be voided in the current event status",
        disallow_subcode="EVENT_STATUS_DISALLOWS_SALE",
        idempotent=True,
    )
    if op.replay is not None:
        return json_response(op.replay)
    sale_id, existing, existing_ow = _load_voidable_sale(op.uc_pk, op.event_id, req.path_params["saleId"])
    reason, now, uow = (
        inv_d.validate_reason(op.body.get("reason"), required=False),
        common.now_iso(),
        TransactUnitOfWork(),
    )
    common.ledger_update(
        uow,
        op.uc_pk,
        str(existing["sk"]),
        "SET #st = :v, voidedAt = :n, voidReason = :r, updatedAt = :n",
        cond="#st = :a",
        names={"#st": "status"},
        vals={":v": "VOIDED", ":a": "ACTIVE", ":n": now, ":r": reason},
    )
    next_ver = common.append_event_version_bump(uow, op.uc_pk, op.event_id, op.expected_version, caller_id, now)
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
    updated = {**existing, "status": "VOIDED", "voidedAt": now, "voidReason": reason, "updatedAt": now}
    return json_response(
        common.commit_tx(
            uow,
            req,
            "voidSale",
            op.uc_pk,
            op.body,
            {"sale": common.format_sale(updated), "eventVersion": next_ver},
            idem_pair=op.idem_pair,
        )
    )
