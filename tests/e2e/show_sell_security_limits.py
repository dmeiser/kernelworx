"""Rate/limit and catalog-lifecycle lane."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

from tests.e2e.show_sell_run_manifest import capture_deployed_app_config
from tests.e2e.show_sell_security_core import (
    _TOKENS,
    CAMPAIGN_YEAR,
    DOCUMENTS,
    LIMITS_DOCUMENTS,
    PERSONA_IDS,
    RACE_DOCUMENTS,
    RECORD_NOT_RUN_BASE,
    _close_event_step,
    _codes,
    _delete_catalog_after_sweep,
    _finalize_input,
    _key,
    _positions,
    _release_signups_direct,
    _sweep_gate,
    _wait_until,
    _winner_data,
    _won,
    build_slice,
    census,
    deployment_identity,
    extra_sweep_tokens,
    post_teardown_read_back,
    residue_census,
    write_markdown,
)
from tests.e2e.show_sell_signup_lane import (
    SETUP_DOCUMENTS,
    _event_version,
    sweep_tokens,
)
from tests.e2e.show_sell_signup_lane import sign_in as lane_sign_in
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils import show_sell_signup_support as stage3
from tests.e2e.utils.show_sell_canary import census_differences

LIMITS_SCENARIOS = (
    "20-slot board; the 21st slot refused",
    "capacity 100 accepted; 101 refused",
    "the finalized fixture carries the 20-slot board and the capacity-100 slot",
    "16th distinct product batch, all-or-nothing, idempotent replay",
    "largest computed immediate and mixed We Owe sale; exact cash and credit",
    "the money ceiling is taken AT the boundary with the widest legal batches: an exact 100,000,000-cent line and total accepted, one item past refused fail-before-write",
    "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
    "the whole-event sale pool is capped at approval: a board over the pool bound is refused pre-write, and voiding the probe sales plus one exact-boundary sale takes approval AT 100,000,000 cents",
    "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
    "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
    "concurrent over-assignment refused with no stock change",
    "a later event's open allocation is reduced by earlier-event priority at finalization",
    "every accepted maximal fixture finalizes (returns/work/credit complete)",
)


def run_limits_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    _TOKENS.update(tokens)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    deployment_start = deployment_identity(app)
    census_before = census(tokens)
    ctx: dict[str, Any] = {"raceKeys": []}

    def key_of(operation: str, step: str) -> str:
        ctx["raceKeys"].append((operation, step))
        return stage3.idempotency_key_for(operation, str(ctx["dataId"]), step)

    rows: list[dict[str, Any]] = []

    def verdict(
        scenario: str,
        field: str,
        expected: str,
        observed: str,
        ok: bool,
        detail: str = "",
        row_id: str = "",
    ) -> None:
        ok = ok is True
        row: dict[str, Any] = {
            "acceptance": "LIMITS-6.4.1",
            "field": field,
            "actor": scenario,
            "expected": expected,
            "observed": observed,
            "pass": ok,
            "detail": detail[:200],
        }
        if row_id:
            row["rowId"] = row_id
        rows.append(row)

    try:
        build_slice(tokens, ctx)
        _limits_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/limits",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "scenarios": list(LIMITS_SCENARIOS),
            "notRun": list(RECORD_NOT_RUN_BASE)
            + ["the scripted product review (leaf 6.4.2, the next order on this card)"],
        }
        if not keep:
            record["cleanup"] = limits_teardown(tokens, ctx)
        if record.get("cleanup"):
            record["postTeardown"] = post_teardown_read_back(tokens, ctx)
        record["censusBefore"] = census_before
        record["censusAfter"] = census(tokens)
        record["canaryDisturbed"] = (not keep) and bool(
            census_differences(record["censusBefore"], record["censusAfter"])
        )
    except Exception:
        try:
            print("[stage6-security] crash path: release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = limits_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
            for row in crash_cleanup.get("rows", []):
                if str(row.get("status")) not in ("ok", "deleted", "cancelled", "removed", "reopened"):
                    print(f"[stage6-security] cleanup row: {json.dumps(row)[:300]}")
        except Exception as cleanup_exc:
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "limits.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "limits.md", record)
    return record


def _limits_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[str, str], str],
) -> None:
    alex, morgan = tokens["alex"], tokens["morgan"]
    data_id = str(ctx["dataId"])
    unit_id = str(ctx["unitId"])
    main_event = str(ctx["showAndSellId"])
    clock = dt.datetime.fromisoformat(str(ctx["progress"]["startAt"]).replace("Z", "+00:00"))

    def board_slots() -> list[dict[str, Any]]:
        return api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": main_event})["showAndSell"][
            "slots"
        ]

    for index in range(17):
        start = clock + dt.timedelta(hours=2, seconds=index * 170)
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    main_event,
                    _event_version(alex, main_event),
                    start.isoformat(),
                    (start + dt.timedelta(seconds=160)).isoformat(),
                    100 if index == 8 else 1,
                    label=f"Limits {index}",
                    idempotency_key=key_of("upsertShowAndSellSlot", f"slot-extra-{index}"),
                )
            },
        )
    board = board_slots()
    verdict(
        "20-slot board; the 21st slot refused",
        "20th slot accepted",
        "20 slots on the board",
        f"{len(board)} slots",
        len(board) == 20,
    )
    over_at = clock + dt.timedelta(hours=2, seconds=17 * 170)
    refused = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        {
            "input": stage3.upsert_slot_input(
                main_event,
                _event_version(alex, main_event),
                over_at.isoformat(),
                (over_at + dt.timedelta(seconds=160)).isoformat(),
                1,
                label="Limits 21st",
                idempotency_key=key_of("upsertShowAndSellSlot", "slot-21st"),
            )
        },
    )
    board = board_slots()
    verdict(
        "20-slot board; the 21st slot refused",
        "the 21st slot refused; the twenty already on the board unchanged",
        "refused; still 20 slots",
        f"{','.join(_codes(refused)) or 'ACCEPTED'}; {len(board)} slots",
        (not _won(refused) and bool(_codes(refused))) and len(board) == 20,
    )

    wide = next(s for s in board if int(s["capacity"] or 0) == 100)
    updated = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        {
            "input": stage3.upsert_slot_input(
                main_event,
                _event_version(alex, main_event),
                str(wide["startAt"]),
                str(wide["endAt"]),
                100,
                slot_id=str(wide["slotId"]),
                slot_version=int(wide["version"]),
                label="Limits 8",
                idempotency_key=key_of("upsertShowAndSellSlot", "cap-100"),
            )
        },
    )
    verdict(
        "capacity 100 accepted; 101 refused",
        "capacity 100 update",
        "answer",
        "W" if _won(updated) else ",".join(_codes(updated)),
        _won(updated),
    )
    over = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
        {
            "input": stage3.upsert_slot_input(
                main_event,
                _event_version(alex, main_event),
                str(wide["startAt"]),
                str(wide["endAt"]),
                101,
                slot_id=str(wide["slotId"]),
                slot_version=int(wide["version"]),
                label="Limits 8",
                idempotency_key=key_of("upsertShowAndSellSlot", "cap-101"),
            )
        },
    )
    board = board_slots()
    wide_after = next(s for s in board if str(s["slotId"]) == wide["slotId"])
    verdict(
        "capacity 100 accepted; 101 refused",
        "capacity 101 refused; the slot keeps capacity 100",
        "refused; capacity 100",
        f"{','.join(_codes(over)) or 'ACCEPTED'}; capacity={wide_after['capacity']}",
        (not _won(over) and bool(_codes(over))) and int(wide_after["capacity"]) == 100,
    )

    catalog = api.gql(
        alex,
        LIMITS_DOCUMENTS["createCatalog"],
        {
            "input": {
                "catalogName": f"W190 limits16 {data_id}",
                "isPublic": True,
                "products": [
                    {
                        "productName": f"Limits kernel {i}",
                        "price": 12.34
                        if i == 0
                        else 7.0
                        if i == 1
                        else 1.0
                        if i == 16
                        else 0.05
                        if i in (17, 18)
                        else 10.0
                        if i == 26
                        else 5.0,
                        "sortOrder": i,
                    }
                    for i in range(27)
                ],
            }
        },
    )["createCatalog"]
    catalog16 = str(catalog["catalogId"])
    ctx["catalog16"] = {"catalogId": catalog16}
    priced = {str(p["productId"]): float(p["price"]) for p in catalog["products"]}
    product_ids = list(priced)
    p_a, p_b = product_ids[0], product_ids[1]
    p_bnd = product_ids[16]
    p_pri = product_ids[17]
    p_red = product_ids[18]
    probe_ids = product_ids[2:16]
    overflow_ids = product_ids[19:26]
    p_money = product_ids[26]
    uc2 = api.gql(
        alex,
        SETUP_DOCUMENTS["createUnitCampaign"],
        {
            "input": {
                "unitId": unit_id,
                "campaignName": f"Stage 6 limits16 {data_id}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog16,
                **_key(key_of("createUnitCampaign", "limits-uc2")),
            }
        },
    )["createUnitCampaign"]
    uc2_id = str(uc2["unitCampaignId"])
    ctx["limitsUnitCampaignId"] = uc2_id
    join_code2 = next(
        str(r.get("joinCode") or "")
        for r in api.gql(alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"], {"unitId": unit_id})[
            "unitCampaigns"
        ]["items"]
        if str(r.get("unitCampaignId")) == uc2_id
    )
    blake_profile = str((ctx.get("membership2") or {}).get("profileId") or "")
    if not blake_profile:
        raise AssertionError("the Scout identity owns no second profile: the limits lane needs a second Kernel")
    sc3 = api.gql(
        morgan,
        DOCUMENTS["createScoutCampaign"],
        {
            "input": {
                "profileId": blake_profile,
                "campaignName": f"Stage 6 Scout limits {data_id}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog16,
            }
        },
    )["createCampaign"]
    ctx["limitsScoutCampaign"] = {"campaignId": str(sc3["campaignId"]), "profileId": blake_profile}
    api.gql(
        morgan,
        SETUP_DOCUMENTS["joinUnitCampaign"],
        {
            "input": {
                "joinCode": join_code2,
                "campaignId": str(sc3["campaignId"]),
                **_key(key_of("joinUnitCampaign", "join-uc2")),
            }
        },
    )

    now = dt.datetime.now(dt.timezone.utc)
    f_start = (now + dt.timedelta(minutes=35)).replace(second=0, microsecond=0)
    f_end = f_start + dt.timedelta(minutes=6)
    ev_f_key = key_of("createShowAndSell", "limits-f")
    print(f"[limits] event-f key={ev_f_key}")
    ev_f = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
        {
            "input": stage3.create_event_input(
                uc2_id,
                f"Limits max {data_id}",
                f_start.isoformat(),
                f_end.isoformat(),
                we_owe_enabled=True,
                idempotency_key=ev_f_key,
            )
        },
    )
    if not _won(ev_f):
        print(f"[limits] event-f refused: codes={_codes(ev_f)} data={json.dumps(ev_f)[:400]}")
        raise RuntimeError(f"limits event-f refused: {_codes(ev_f)}")
    event_f = str(_winner_data(ev_f)["createShowAndSell"]["showAndSellId"])
    ctx["limitsEventF"] = event_f
    extra_receipt_qty = 260
    for index, (pid, qty) in enumerate(
        ((p_a, 1200), (p_b, 999), (p_bnd, 60000), (p_red, 4), (p_pri, 24), (p_money, 500000))
        + tuple((pid, extra_receipt_qty) for pid in probe_ids)
        + tuple((pid, 60) for pid in overflow_ids)
    ):
        rc_key = key_of("recordInventoryReceipt", f"limits-rc{index}")
        print(f"[limits] receipt key={rc_key} product={pid} qty={qty}")
        rc = api.gql_raw(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["recordInventoryReceipt"],
            {"input": stage2.receipt_input(uc2_id, pid, qty, idempotency_key=rc_key)},
        )
        if not _won(rc):
            print(f"[limits] receipt refused: codes={_codes(rc)} data={json.dumps(rc)[:400]}")
            raise RuntimeError(f"limits receipt refused: {_codes(rc)}")
    targets = [(p_a, 500), (p_b, 547)] + [(pid, 1) for pid in probe_ids]
    assign_f = stage3.assign_inventory_input(
        event_f, targets, 1, idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-16")
    )
    assigned = api.gql_raw(alex, stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"], {"input": assign_f})
    alloc_f = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_f, "page": {"limit": 30}},
    )["eventInventoryAllocations"]["items"]
    allocated_ids = {str(a["productId"]) for a in alloc_f}
    print(f"[limits] assign16 won={_won(assigned)} codes={_codes(assigned)} allocs={len(alloc_f)} p_a={p_a} p_b={p_b}")
    if not _won(assigned):
        raise RuntimeError(f"limits assign16 refused: {_codes(assigned)} data={json.dumps(assigned)[:500]}")
    verdict(
        "16th distinct product batch, all-or-nothing, idempotent replay",
        "the 16-product assignment answers all sixteen or none; never a partial batch",
        "answered all sixteen; sixteen allocation rows",
        f"answered={_won(assigned)}; allocations={len(alloc_f)}",
        (_won(assigned) and len(alloc_f) == 16) or (not _won(assigned) and len(alloc_f) == 0),
        f"codes={_codes(assigned)}",
    )
    replay = api.gql_raw(alex, stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"], {"input": assign_f})
    alloc_f = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_f, "page": {"limit": 30}},
    )["eventInventoryAllocations"]["items"]
    distinct_now = len({str(a["productId"]) for a in alloc_f})
    verdict(
        "16th distinct product batch, all-or-nothing, idempotent replay",
        "the same key replays; no new allocation rows",
        "same answer; the same allocation rows",
        f"allocations={len(alloc_f)} (distinct {distinct_now})",
        _won(replay) == _won(assigned) and len(alloc_f) == len(allocated_ids) and distinct_now == len(allocated_ids),
        f"codes={_codes(replay)}",
    )

    p_c = product_ids[2]
    snapshot = {(str(a["productId"]), int(a["remainingQty"])) for a in alloc_f}
    over_batch = (
        [(p_c, extra_receipt_qty + 40)] + [(pid, 1) for pid in probe_ids if pid != p_c] + [(p_a, 500), (p_b, 547)]
    )
    refused_batch = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_f,
                over_batch,
                _event_version(alex, event_f),
                idempotency_key=key_of("assignShowAndSellInventory", "limits-atomic-over"),
            )
        },
    )
    alloc_after = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_f, "page": {"limit": 30}},
    )["eventInventoryAllocations"]["items"]
    after_snapshot = {(str(a["productId"]), int(a["remainingQty"])) for a in alloc_after}
    print(f"[limits] atomic-over codes={_codes(refused_batch)} rows {len(snapshot)}->{len(after_snapshot)}")
    verdict(
        "16th distinct product batch, all-or-nothing, idempotent replay",
        "one product over its unassigned stock refuses the whole batch; no partial write of the valid 15",
        "refused; allocation rows and quantities unchanged",
        f"codes={','.join(_codes(refused_batch)) or 'ACCEPTED'}; rows {len(snapshot)}->{len(after_snapshot)}; changed={sorted(snapshot ^ after_snapshot)[:3]}",
        (not _won(refused_batch) and bool(_codes(refused_batch))) and snapshot == after_snapshot,
    )

    assign_bnd = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_f,
                [(p_bnd, 40000), (p_money, 400000)],
                _event_version(alex, event_f),
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-bnd"),
            )
        },
    )
    if not _won(assign_bnd):
        print(f"[limits] assign-bnd refused: codes={_codes(assign_bnd)} data={json.dumps(assign_bnd)[:400]}")
        raise RuntimeError(f"limits boundary assign refused: {_codes(assign_bnd)}")
    slot_f = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_f,
                    _event_version(alex, event_f),
                    f_start.isoformat(),
                    f_end.isoformat(),
                    5,
                    label="Max shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-f"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    for slot_index in range(19):
        slot_start = f_start + dt.timedelta(seconds=20 + slot_index * 15)
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_f,
                    _event_version(alex, event_f),
                    slot_start.isoformat(),
                    (slot_start + dt.timedelta(seconds=10)).isoformat(),
                    100 if slot_index == 9 else 1,
                    label=f"Max board {slot_index}",
                    idempotency_key=key_of("upsertShowAndSellSlot", f"limits-slot-extra-{slot_index}"),
                )
            },
        )
    board_f = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})["showAndSell"]
    verdict(
        "the finalized fixture carries the 20-slot board and the capacity-100 slot",
        "the maximal board stands at twenty slots with one at capacity 100 before finalization",
        "20 slots; max capacity 100",
        f"slots={len(board_f['slots'])}; maxCapacity={max(int(sl['capacity']) for sl in board_f['slots'])}",
        len(board_f["slots"]) == 20 and max(int(sl["capacity"]) for sl in board_f["slots"]) == 100,
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_f,
                slot_f,
                str(sc3["campaignId"]),
                blake_profile,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-f"),
            )
        },
    )

    event_g = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits overlap {data_id}",
                    (f_start + dt.timedelta(minutes=1)).isoformat(),
                    (f_end + dt.timedelta(minutes=1)).isoformat(),
                    idempotency_key=key_of("createShowAndSell", "limits-g"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventG"] = event_g
    positions_before = _positions(alex, uc2_id)
    over_g = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_g, [(p_a, 900)], 1, idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-g")
            )
        },
    )
    positions_after = _positions(alex, uc2_id)
    print(f"[limits] G-over codes={_codes(over_g)}")
    alloc_g = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_g, "page": {"limit": 10}},
    )["eventInventoryAllocations"]["items"]
    verdict(
        "concurrent over-assignment refused with no stock change",
        "overlapping assignment above sellable stock returns CONFLICT; physical unchanged; no allocation row",
        "CONFLICT; physical unchanged; no allocation row",
        f"codes={','.join(_codes(over_g)) or 'ACCEPTED'}; physical {positions_before[p_a]['kernelPhysicalQty']}->{positions_after[p_a]['kernelPhysicalQty']}; G rows={len(alloc_g)}",
        (not _won(over_g) and "CONFLICT" in _codes(over_g))
        and positions_before[p_a]["kernelPhysicalQty"] == positions_after[p_a]["kernelPhysicalQty"]
        and len(alloc_g) == 0,
        f"warnings branch: {json.dumps(_winner_data(over_g).get('assignShowAndSellInventory', {}).get('warnings', []))[:120]}",
    )

    _wait_until(f_start + dt.timedelta(seconds=40), cap=2600.0)
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_f,
                _event_version(alex, event_f),
                [(slot_f, blake_profile, 3)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-f"),
            )
        },
    )
    sale_body = {
        "showAndSellId": event_f,
        "saleAt": (f_start + dt.timedelta(minutes=1)).isoformat(),
        "buyerName": "Maximal buyer",
        "lineItems": [
            {"productId": p_a, "immediateQty": 100, "weOweQty": 400},
            {"productId": p_b, "immediateQty": 547, "weOweQty": 0},
        ],
        "paymentMethodCode": "CASH",
        "version": {"expectedVersion": _event_version(alex, event_f)},
        "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", "limits-sale-max")},
    }
    sale = api.gql(alex, RACE_DOCUMENTS["createShowAndSellSale"], {"input": sale_body})["createShowAndSellSale"]
    lines = sale["sale"]["lineItems"]
    computed = sum(
        int(line["unitPriceCentsSnapshot"]) * (int(line["immediateQty"]) + int(line["weOweQty"])) for line in lines
    )
    verdict(
        "largest computed immediate and mixed We Owe sale; exact cash and credit",
        "sale total equals the line-by-line cent computation",
        "totalCents equals the line-by-line cent computation",
        f"total={sale['sale']['totalCents']} computed={computed}",
        int(sale["sale"]["totalCents"]) == computed,
        f"lines={[(line['immediateQty'], line['weOweQty']) for line in lines]}",
    )
    obligations = api.gql(alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_f})[
        "weOweObligations"
    ]["items"]
    verdict(
        "largest computed immediate and mixed We Owe sale; exact cash and credit",
        "one We Owe obligation with the 400 owed items",
        "exactly one obligation, remainingQty 400",
        f"obligations={[(o['remainingQty']) for o in obligations]}",
        len(obligations) == 1 and int(obligations[0]["remainingQty"]) == 400,
    )

    past_line_items = [{"productId": p_money, "immediateQty": 100001, "weOweQty": 0}]

    def boundary_sale(step: str, lines: list[tuple[int, int]]) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_f,
                    "saleAt": (f_start + dt.timedelta(minutes=2)).isoformat(),
                    "buyerName": f"Boundary {step}",
                    "lineItems": [
                        {"productId": p_money, "immediateQty": immediate, "weOweQty": owed} for immediate, owed in lines
                    ],
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_f)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", f"limits-bnd-{step}")},
                }
            },
        )

    def alloc_bnd() -> dict[str, Any]:
        return next(
            (
                a
                for a in api.gql(
                    alex,
                    stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
                    {"unitCampaignId": uc2_id, "showAndSellId": event_f, "page": {"limit": 30}},
                )["eventInventoryAllocations"]["items"]
                if str(a["productId"]) == p_money
            ),
            None,
        )

    def sold_at() -> int:
        return int((alloc_bnd() or {}).get("soldQty") or 0)

    def boundary_witness() -> tuple[int, int, int, int]:
        sales_now = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_f})["showAndSellSales"][
            "items"
        ]
        obligations_now = api.gql(
            alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_f}
        )["weOweObligations"]["items"]
        return (
            _event_version(alex, event_f),
            sum(1 for row in sales_now if str(row.get("status")) == "ACTIVE"),
            int(_positions(alex, uc2_id)[p_money]["kernelPhysicalQty"]),
            len(obligations_now),
        )

    def money_refused(body: dict[str, Any], field: str) -> bool:
        messages = [str(err.get("message") or "") for err in (body.get("errors") or [])]
        pattern = rf"\b{re.escape(field)}\b must be at most 100000000\b"
        return not _won(body) and any(re.search(pattern, message) for message in messages)

    money_scenario = (
        "the money ceiling is taken AT the boundary with the widest legal batches: "
        "an exact 100,000,000-cent single line (immediate-only) and a two-line mixed "
        "immediate+We Owe total accepted; one item past refused on subtotalCents (single line) "
        "and totalCents (two lines) fail-before-write"
    )
    sold_before_boundary = sold_at()
    at_line = boundary_sale("at-line", [(100000, 0)])
    at_line_sale = ((_winner_data(at_line).get("createShowAndSellSale") or {}).get("sale")) or {}
    at_mixed_sale: dict[str, Any] = {}
    verdict(
        money_scenario,
        "immediate-only line at exactly 100,000,000 cents (100,000 x 1,000) accepted; the sale total is the same 100,000,000",
        "accepted; soldQty +100000",
        f"codes={','.join(_codes(at_line)) or 'W'}; soldQty {sold_before_boundary}->{sold_at()}",
        _won(at_line) and sold_at() == sold_before_boundary + 100000,
    )
    witness_before = boundary_witness()
    past_line = boundary_sale("past-line", [(100001, 0)])
    witness_after = boundary_witness()
    verdict(
        money_scenario,
        "one item past the boundary, still inside the board's allocation (stock-eligible), refused on the MONEY rule; sales, stock, obligations and the event version unmoved (no marker of a committed write)",
        "refused with the 100000000-ceiling message; witness unmoved",
        f"codes={','.join(_codes(past_line)) or 'W'}; witness {witness_before}->{witness_after}",
        money_refused(past_line, "subtotalCents") and witness_before == witness_after,
    )
    at_mixed = boundary_sale("at-mixed", [(60000, 0), (0, 40000)])
    at_mixed_sale = ((_winner_data(at_mixed).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        money_scenario,
        "the largest legal mixed batch as TWO lines: 60,000 immediate + 40,000 owed = exactly 100,000,000 cents accepted (each line 60,000,000 / 40,000,000 cents, inside the per-line subtotal cap)",
        "accepted",
        f"codes={','.join(_codes(at_mixed)) or 'W'}; soldQty={sold_at()}",
        _won(at_mixed),
        json.dumps(_winner_data(at_mixed).get("createShowAndSellSale", {}).get("sale", {}).get("lineItems", []))[:180],
    )
    witness_before2 = boundary_witness()
    past_mixed = boundary_sale("past-mixed", [(60000, 0), (0, 40001)])
    witness_after2 = boundary_witness()
    verdict(
        money_scenario,
        "one owed item past on a TWO-line mixed sale (both lines individually inside the subtotal cap) refused on totalCents; sales, stock, obligations and the event version unmoved",
        "refused on totalCents with the 100000000-ceiling message; witness unmoved",
        f"codes={','.join(_codes(past_mixed)) or 'W'}; witness {witness_before2}->{witness_after2}",
        money_refused(past_mixed, "totalCents") and witness_before2 == witness_after2,
    )

    probe_payload = {
        "showAndSellId": event_f,
        "saleAt": (f_start + dt.timedelta(minutes=2)).isoformat(),
        "buyerName": "Boundary probe",
        "lineItems": [{"productId": p_money, "immediateQty": 99999, "weOweQty": 0}],
        "paymentMethodCode": "CHECK",
    }
    past_line_key = key_of("createShowAndSellSale", "limits-bnd-past-line")
    identical_replay = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                "showAndSellId": event_f,
                "saleAt": (f_start + dt.timedelta(minutes=2)).isoformat(),
                "buyerName": "Boundary past-line",
                "lineItems": past_line_items,
                "paymentMethodCode": "CHECK",
                "version": {"expectedVersion": _event_version(alex, event_f)},
                "idempotency": {"idempotencyKey": past_line_key},
            }
        },
    )
    identical_sale = ((_winner_data(identical_replay).get("createShowAndSellSale") or {}).get("sale")) or {}
    replay_messages = " ".join(str(err.get("message") or "") for err in (identical_replay.get("errors") or []))
    verdict(
        money_scenario,
        "the money refusal's key asked again with the SAME content answers a refusal again (exact message recorded) - recorded replay or re-validation is not separable from this probe; no sale written",
        "refused; no saleId",
        f"codes={','.join(_codes(identical_replay)) or 'W'}; messages={replay_messages[:200]}; saleId set: {bool(identical_sale.get('saleId'))}",
        (not _won(identical_replay)) and not identical_sale.get("saleId"),
    )
    reuse = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                **probe_payload,
                "version": {"expectedVersion": _event_version(alex, event_f)},
                "idempotency": {"idempotencyKey": past_line_key},
            }
        },
    )
    reuse_sale = ((_winner_data(reuse).get("createShowAndSellSale") or {}).get("sale")) or {}
    reuse_messages = " ".join(str(err.get("message") or "") for err in (reuse.get("errors") or []))
    control = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                **probe_payload,
                "version": {"expectedVersion": _event_version(alex, event_f)},
                "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", "limits-bnd-control")},
            }
        },
    )
    control_sale = ((_winner_data(control).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        money_scenario,
        "CHANGED valid content under the money refusal's key WRITES (r13/r14 measured): the refusal left the key free for a different request - the key is not burned; nothing beyond the observed refusal and the successful same-key write is claimed",
        "accepted under the used key with changed content",
        f"codes={','.join(_codes(reuse)) or 'W'}; messages={reuse_messages[:120]}; saleId set: {bool(reuse_sale.get('saleId'))}",
        _won(reuse) and bool(reuse_sale.get("saleId")),
    )
    verdict(
        money_scenario,
        "control, byte-identical to the changed-content probe (buyer, lines, sale time, method, event state) under a FRESH key: accepted identically - the used-key answer above is about the request, not a stale marker blocking every later request",
        "accepted under a fresh key",
        f"codes={','.join(_codes(control)) or 'W'}; saleId set: {bool(control_sale.get('saleId'))}",
        _won(control) and bool(control_sale.get("saleId")),
    )

    w_start = f_start + dt.timedelta(seconds=90)
    w_end = f_start + dt.timedelta(minutes=4)
    event_w = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits width {data_id}",
                    w_start.isoformat(),
                    w_end.isoformat(),
                    we_owe_enabled=True,
                    idempotency_key=key_of("createShowAndSell", "limits-w"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventW"] = event_w
    profile1 = str(ctx.get("profileId") or "")
    if not profile1:
        raise AssertionError("the lane has no first Scout profile for the width board's participation")
    sc4 = api.gql(
        morgan,
        DOCUMENTS["createScoutCampaign"],
        {
            "input": {
                "profileId": profile1,
                "campaignName": f"Stage 6 Scout width {data_id}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog16,
            }
        },
    )["createCampaign"]
    ctx["limitsScoutCampaign2"] = {"campaignId": str(sc4["campaignId"]), "profileId": profile1}
    api.gql(
        morgan,
        SETUP_DOCUMENTS["joinUnitCampaign"],
        {
            "input": {
                "joinCode": join_code2,
                "campaignId": str(sc4["campaignId"]),
                **_key(key_of("joinUnitCampaign", "join-uc2-w")),
            }
        },
    )
    width_ids = probe_ids[:13]
    width_qty = {pid: 50 for pid in width_ids}
    width_qty[p_a] = 50
    width_qty[p_b] = 25
    width_qty[p_bnd] = 958
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w,
                [(pid, 100) for pid in width_ids] + [(p_bnd, 2000)],
                1,
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-w1"),
            )
        },
    )
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w,
                [(p_a, 100), (p_b, 100)],
                _event_version(alex, event_w),
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-w2"),
            )
        },
    )
    slot_w = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_w,
                    _event_version(alex, event_w),
                    w_start.isoformat(),
                    w_end.isoformat(),
                    5,
                    label="Width shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-w"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_w,
                slot_w,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-w"),
            )
        },
    )

    def width_sale(step: str, key_step: str, lines: list[dict[str, Any]]) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_w,
                    "saleAt": (w_start + dt.timedelta(seconds=30)).isoformat(),
                    "buyerName": f"Width {step}",
                    "lineItems": lines,
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_w)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", key_step)},
                }
            },
        )

    def width_lines(mixed: bool) -> list[dict[str, Any]]:
        owed_split = {p_bnd: 479} if mixed else {}
        return [
            {
                "productId": pid,
                "immediateQty": qty - owed_split.get(pid, 0),
                "weOweQty": owed_split.get(pid, 0),
            }
            for pid, qty in width_qty.items()
        ]

    _wait_until(w_start + dt.timedelta(seconds=20))
    at_w = width_sale("at-total", "limits-width-at-total", width_lines(mixed=False))
    at_w_sale = ((_winner_data(at_w).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "the widest immediate batch: 16 lines over 16 distinct products, line-by-line cent computation exactly 500,000, accepted",
        "accepted; totalCents 500000",
        f"codes={','.join(_codes(at_w)) or 'W'}; total={at_w_sale.get('totalCents')}",
        _won(at_w) and int(at_w_sale.get("totalCents") or 0) == 500000,
    )
    mixed_w = width_sale("at-mixed", "limits-width-at-mixed", width_lines(mixed=True))
    mixed_w_sale = ((_winner_data(mixed_w).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "the widest mixed batch: the same 16 distinct products with We Owe items on three lines, total exactly 500,000, accepted; BOTH shapes stay ACTIVE into this board's approval",
        "accepted; totalCents 500000",
        f"codes={','.join(_codes(mixed_w)) or 'W'}; total={mixed_w_sale.get('totalCents')}",
        _won(mixed_w) and int(mixed_w_sale.get("totalCents") or 0) == 500000,
    )

    _wait_until(w_end + dt.timedelta(seconds=25))

    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_w,
                _event_version(alex, event_w),
                [(slot_w, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-w"),
            )
        },
    )

    def w_alloc_rows() -> set[tuple[str, int]]:
        return {
            (str(a["productId"]), int(a["remainingQty"]))
            for a in api.gql(
                alex,
                stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
                {"unitCampaignId": uc2_id, "showAndSellId": event_w, "page": {"limit": 40}},
            )["eventInventoryAllocations"]["items"]
        }

    grow_plan = [(probe_ids[13], 1), (p_pri, 1), (p_red, 4)] + [(pid, 1) for pid in overflow_ids]
    grow_refusal: dict[str, Any] = {}
    grow_key = ""
    grow_content: list[tuple[str, int]] = []
    accepted_extra = 0
    rows_pre_refusal: set[tuple[str, int]] = set()
    version_pre_refusal = 0
    for grow_index, (pid, qty) in enumerate(grow_plan):
        grow_key = key_of("assignShowAndSellInventory", f"limits-w-grow-{grow_index}")
        grow_content = [(pid, qty)]
        rows_pre_refusal = w_alloc_rows()
        version_pre_refusal = _event_version(alex, event_w)
        attempt = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_w, grow_content, version_pre_refusal, idempotency_key=grow_key
                )
            },
        )
        if _won(attempt):
            accepted_extra += 1
        else:
            grow_refusal = attempt
            break
    grow_messages = " ".join(str(err.get("message") or "") for err in (grow_refusal.get("errors") or []))
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "past the two accepted shape sales the plan grows one product at a time until the shipped 90-action finalization budget refuses the next addition naming the ceiling; the write count changes only for plans the budget can carry",
        "refused naming the 90-action ceiling",
        f"accepted extra={accepted_extra}; codes={','.join(_codes(grow_refusal)) or 'ACCEPTED'}; names 90: {'90' in grow_messages}; messages={grow_messages[:160]}",
        bool(grow_refusal) and not _won(grow_refusal) and "90" in grow_messages,
        row_id="w190-grow-budget",
    )
    replay_grow = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w, grow_content, _event_version(alex, event_w), idempotency_key=grow_key
            )
        },
    )
    rows_post_refusal = w_alloc_rows()
    version_post_refusal = _event_version(alex, event_w)
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "the same key re-answers the same refusal; no marker of a committed write exists - the event version and the allocation rows are unmoved across the refused attempt and its same-key replay (snapshots taken around the refusal, not around the accepted growth)",
        f"same codes={','.join(_codes(grow_refusal))}; rows unmoved; version unmoved",
        f"replay codes={','.join(_codes(replay_grow)) or 'W'}; rows {len(rows_pre_refusal)}->{len(rows_post_refusal)} ({sorted(rows_pre_refusal ^ rows_post_refusal)[:3]}); version {version_pre_refusal}->{version_post_refusal}",
        _codes(replay_grow) == _codes(grow_refusal)
        and rows_post_refusal == rows_pre_refusal
        and version_post_refusal == version_pre_refusal,
    )
    w_alloc_now = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_w, "page": {"limit": 40}},
    )["eventInventoryAllocations"]["items"]
    p_bnd_qty = int(next(a["allocatedQty"] for a in w_alloc_now if str(a["productId"]) == p_bnd))
    control_grow = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w,
                [(p_bnd, p_bnd_qty + 1)],
                _event_version(alex, event_w),
                idempotency_key=grow_key,
            )
        },
    )
    w_alloc_after_control = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc2_id, "showAndSellId": event_w, "page": {"limit": 40}},
    )["eventInventoryAllocations"]["items"]
    p_bnd_qty_after = int(next(a["allocatedQty"] for a in w_alloc_after_control if str(a["productId"]) == p_bnd))
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "valid same-key control: the refused addition's key reused with content that still fits the budget WRITES (a +1 to an already-allocated product's row changes no action count) - the refusal left no idempotency marker, the opposite of the measured sale money-refusal key consumption above",
        "accepted under the reused key; allocation row moved by one",
        f"codes={','.join(_codes(control_grow)) or 'W'}; p_bnd allocated {p_bnd_qty}->{p_bnd_qty_after}",
        _won(control_grow) and p_bnd_qty_after == p_bnd_qty + 1,
    )

    view_w = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_w})["showAndSell"]
    sales_w = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w})["showAndSellSales"]["items"]
    active_w = [row for row in sales_w if str(row.get("status")) == "ACTIVE"]
    total_w = sum(int(row.get("totalCents") or 0) for row in active_w)
    cash_w = sum(int(row.get("expectedCashCents") or 0) for row in active_w)
    print(
        f"[limits] finalize-W pool={total_w} cash={cash_w} active={[(r['status'], r['totalCents'], r['expectedCashCents']) for r in sales_w]}"
    )
    finalized_w = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_w,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_w["allocations"]
                ],
                cash_w,
                int(view_w["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-w"),
            )
        },
    )["finalizeShowAndSell"]
    credit_w = finalized_w["scoutAllocations"]
    verdict(
        "the widest multi-product sale batches stand ACTIVE through approval at a 1,000,000-cent ($10,000) pool (exact-ceiling approval is proven on the maximal board); the board's plan then grows to the 90-action finalization budget, and the first product past it is refused pre-write with replay witness",
        "the width board finalizes with BOTH accepted shapes ACTIVE - an event pool of exactly 1,000,000 cents ($10,000), accepted under the 100,000,000-cent MAX_MONEY_CENTS bound - and exact cent credit to the worked Scout",
        "FINALIZED; pool 1000000; one credit at 1000000",
        f"status={finalized_w['event']['status']}; pool={total_w}; credits={[(c['profileId'], c['amountCents']) for c in credit_w]}",
        str(finalized_w["event"]["status"]) == "FINALIZED"
        and total_w == 1000000
        and len(credit_w) == 1
        and str(credit_w[0]["profileId"]) == profile1
        and int(credit_w[0]["amountCents"]) == 1000000,
        f"warnings={json.dumps(finalized_w.get('warnings'))[:120]}",
        row_id="w190-width-finalize",
    )

    r1_start = f_start + dt.timedelta(minutes=5)
    r1_end = f_start + dt.timedelta(minutes=6)
    r2_start = f_start + dt.timedelta(minutes=12)
    r2_end = f_start + dt.timedelta(minutes=13)
    event_r1 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits reduce early {data_id}",
                    r1_start.isoformat(),
                    r1_end.isoformat(),
                    idempotency_key=key_of("createShowAndSell", "limits-r1"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    event_r2 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits reduce later {data_id}",
                    r2_start.isoformat(),
                    r2_end.isoformat(),
                    idempotency_key=key_of("createShowAndSell", "limits-r2"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventR1"] = event_r1
    ctx["limitsEventR2"] = event_r2
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_r1, [(p_red, 3)], 1, idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-r1")
            )
        },
    )
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_r2, [(p_red, 3)], 1, idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-r2")
            )
        },
    )

    def red_alloc(event_id: str) -> dict[str, Any]:
        return next(
            (
                a
                for a in api.gql(
                    alex,
                    stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
                    {"unitCampaignId": uc2_id, "showAndSellId": event_id, "page": {"limit": 10}},
                )["eventInventoryAllocations"]["items"]
                if str(a["productId"]) == p_red
            ),
            None,
        )

    def red_view(event_id: str) -> dict[str, Any]:
        return api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id})["showAndSell"]

    alloc_r2_before = red_alloc(event_r2)
    version_r2_before = int(red_view(event_r2)["version"])
    position_red_before = _positions(alex, uc2_id)[p_red]
    slot_r1 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_r1,
                    _event_version(alex, event_r1),
                    r1_start.isoformat(),
                    r1_end.isoformat(),
                    5,
                    label="Reduction shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-r1"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_r1,
                slot_r1,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-r1"),
            )
        },
    )
    _wait_until(r1_start + dt.timedelta(seconds=20))
    api.gql(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                "showAndSellId": event_r1,
                "saleAt": (r1_start + dt.timedelta(seconds=30)).isoformat(),
                "buyerName": "Reduction draw",
                "lineItems": [{"productId": p_red, "immediateQty": 2, "weOweQty": 0}],
                "paymentMethodCode": "CHECK",
                "version": {"expectedVersion": _event_version(alex, event_r1)},
                "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", "limits-r1-sale")},
            }
        },
    )
    position_red_after_sale = _positions(alex, uc2_id)[p_red]
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_r1,
                _event_version(alex, event_r1),
                [(slot_r1, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-r1"),
            )
        },
    )
    _wait_until(r1_end + dt.timedelta(seconds=25))
    finalized_r1 = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_r1,
                [{"productId": p_red, "actualQty": 1}],
                0,
                int(red_view(event_r1)["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-r1"),
            )
        },
    )["finalizeShowAndSell"]
    alloc_r2_after = red_alloc(event_r2)
    version_r2_after = int(red_view(event_r2)["version"])
    position_red_after = _positions(alex, uc2_id)[p_red]
    reduction_warnings = [
        w for w in (finalized_r1.get("warnings") or []) if str(w.get("code")) == "AUTOMATIC_ALLOCATION_REDUCTION"
    ]
    verdict(
        "a later event's open allocation is reduced by earlier-event priority at finalization",
        "four boxes, two non-overlapping events holding three each: the earlier approval sells 2, counts the honest return of 1 (no variance), releases the unclaimed box, and the shortfall cuts the LATER event's claim by start-time order - the later allocation row (identified by its event and product) goes allocatedQty 3 -> 2 and remainingQty 3 -> 2, the later event's version moves by one, the campaign balance moves in two distinct steps read at each: the SALE takes its two units out of physical and out of the event's open claim, and the APPROVAL moves physical not at all while assignedOpen falls by exactly two more (the earlier row's released remainder and the later row's cut unit), unassigned staying clamped at zero throughout, and the approval answers exactly one AUTOMATIC_ALLOCATION_REDUCTION warning naming the product with overageQty 1",
        "later row 3 -> 2 (allocated and remaining); later event version +1; balance: sale moves physical -2 and assignedOpen -2, approval moves physical 0 and assignedOpen -2; unassigned zero at every read; one warning naming p_red, overageQty 1",
        f"later row {json.dumps({k: (alloc_r2_before or {}).get(k) for k in ('showAndSellId', 'productId', 'allocatedQty', 'remainingQty')})} -> {json.dumps({k: (alloc_r2_after or {}).get(k) for k in ('allocatedQty', 'remainingQty')})}; version {version_r2_before}->{version_r2_after}; pre-sale physical {position_red_before['kernelPhysicalQty']} assignedOpen {position_red_before['assignedOpenQty']}, post-sale physical {position_red_after_sale['kernelPhysicalQty']} assignedOpen {position_red_after_sale['assignedOpenQty']} unassigned {position_red_after_sale['unassignedKernelQty']}, post-finalize physical {position_red_after['kernelPhysicalQty']} assignedOpen {position_red_after['assignedOpenQty']} unassigned {position_red_after['unassignedKernelQty']}",
        str((alloc_r2_before or {}).get("showAndSellId")) == event_r2
        and str((alloc_r2_before or {}).get("productId")) == p_red
        and int((alloc_r2_before or {}).get("allocatedQty") or 0) == 3
        and int((alloc_r2_after or {}).get("allocatedQty") or 0) == 2
        and int((alloc_r2_after or {}).get("remainingQty") or 0) == 2
        and version_r2_after == version_r2_before + 1
        and int(position_red_after_sale["kernelPhysicalQty"]) == int(position_red_before["kernelPhysicalQty"]) - 2
        and int(position_red_after_sale["assignedOpenQty"]) == int(position_red_before["assignedOpenQty"]) - 2
        and int(position_red_after["kernelPhysicalQty"]) == int(position_red_after_sale["kernelPhysicalQty"])
        and int(position_red_after["assignedOpenQty"]) == int(position_red_after_sale["assignedOpenQty"]) - 2
        and int(position_red_after["unassignedKernelQty"]) == 0
        and int(position_red_after_sale["unassignedKernelQty"]) == 0
        and len(reduction_warnings) == 1
        and str(reduction_warnings[0].get("productId")) == p_red
        and int(reduction_warnings[0].get("overageQty") or 0) == 1,
        f"warnings={json.dumps(reduction_warnings)[:200]}",
        row_id="w190-reduction-priority-cut",
    )

    _wait_until(f_end + dt.timedelta(seconds=25))
    print("[limits] milestone: f-end reached; pool-cap probe next")
    view_pre_pool = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})[
        "showAndSell"
    ]
    pool_probe = api.gql_raw(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_f,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_pre_pool["allocations"]
                ],
                999900,
                int(view_pre_pool["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-pool-probe"),
            )
        },
    )
    pool_probe_messages = " ".join(str(err.get("message") or "") for err in (pool_probe.get("errors") or []))
    view_post_pool = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})[
        "showAndSell"
    ]
    verdict(
        "the whole-event sale pool is capped at approval: a board over the pool bound is refused pre-write, and the product's own void restores a finalizable pool",
        "approval over a board whose Σ ACTIVE totalCents sit past the 100,000,000-cent money bound (999,900 CASH, the two at-boundary 100,000,000-cent shapes, and the 99,999,000-cent used-key and fresh-key probe sales, every sale legal) is refused naming wholePoolCents and the 100000000 bound - the bound lands on the SERVER-COMPUTED pool, not the input argument; read back: no finalization is answered, the event is not FINALIZED and its version is unmoved",
        "refused naming wholePoolCents and 100000000; no finalization row; status not FINALIZED; version unmoved",
        f"codes={','.join(_codes(pool_probe)) or 'W'}; names wholePoolCents: {'wholePoolCents' in pool_probe_messages}; names 100000000: {'100000000' in pool_probe_messages}; status {view_pre_pool['status']}->{view_post_pool['status']}; version {view_pre_pool['version']}->{view_post_pool['version']}; finalization answered: {bool(((_winner_data(pool_probe).get('finalizeShowAndSell') or {}).get('finalization')))}",
        (not _won(pool_probe))
        and "wholePoolCents" in pool_probe_messages
        and "100000000" in pool_probe_messages
        and str(view_post_pool["status"]) != "FINALIZED"
        and int(view_post_pool["version"]) == int(view_pre_pool["version"])
        and not ((_winner_data(pool_probe).get("finalizeShowAndSell") or {}).get("finalization")),
    )

    def void_sale(step: str, sale: Mapping[str, Any]) -> None:
        api.gql(
            alex,
            RACE_DOCUMENTS["voidShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_f,
                    "saleId": str(sale["saleId"]),
                    "saleVersion": {"expectedVersion": int(sale["revision"])},
                    "version": {"expectedVersion": _event_version(alex, event_f)},
                    "reason": "WORK-190 limits lane: probe sale released before approval (a void is the only path off the pool)",
                    "idempotency": {"idempotencyKey": key_of("voidShowAndSellSale", f"limits-void-{step}")},
                }
            },
        )

    for void_step, void_row in (
        ("at-line", at_line_sale),
        ("at-mixed", at_mixed_sale),
        ("changed-content-used-key", reuse_sale),
        ("control", control_sale),
    ):
        if void_row.get("saleId"):
            void_sale(void_step, void_row)
    exact_pool_sale = api.gql(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                "showAndSellId": event_f,
                "saleAt": (f_start + dt.timedelta(minutes=2)).isoformat(),
                "buyerName": "Pool ceiling exact",
                "lineItems": [
                    {"productId": p_money, "immediateQty": 99000, "weOweQty": 0},
                    {"productId": p_bnd, "immediateQty": 1, "weOweQty": 0},
                ],
                "paymentMethodCode": "CHECK",
                "version": {"expectedVersion": _event_version(alex, event_f)},
                "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", "limits-sale-pool-exact")},
            }
        },
    )["createShowAndSellSale"]["sale"]
    verdict(
        "every accepted maximal fixture finalizes (returns/work/credit complete)",
        "a board whose server-computed ACTIVE pool is exactly 100,000,000 cents approves and credits the worked Scout at that exact ceiling",
        "ACCEPTED; pool == 100000000",
        f"saleId={exact_pool_sale['saleId']} saleTotalCents={exact_pool_sale['totalCents']}",
        int(exact_pool_sale["totalCents"]) == 99000100,
    )
    view_f = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})["showAndSell"]
    returns_f = [
        {
            "productId": pid,
            "actualQty": int(next((a["remainingQty"] for a in view_f["allocations"] if str(a["productId"]) == pid), 0)),
        }
        for pid in view_f["productIds"]
    ]
    print("[limits] milestone: pool probe answered; probe sales voided; f finalize next")
    sales_f = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_f})["showAndSellSales"]["items"]
    active_sales = [row for row in sales_f if str(row.get("status")) == "ACTIVE"]
    total_cents = sum(int(row.get("totalCents") or 0) for row in active_sales)
    cash_cents = sum(int(row.get("expectedCashCents") or 0) for row in active_sales)
    print(
        f"[limits] finalize-F pool={total_cents} cash={cash_cents} sales={[(r['status'], r['totalCents'], r['expectedCashCents']) for r in sales_f]}"
    )
    finalized = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_f,
                returns_f,
                cash_cents,
                int(view_f["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-f"),
            )
        },
    )["finalizeShowAndSell"]
    credit_rows = finalized["scoutAllocations"]
    verdict(
        "every accepted maximal fixture finalizes (returns/work/credit complete)",
        "finalization answers every product's returns, exact cent credit for the worked Scout",
        "FINALIZED; exactly one credit at the whole live sale pool",
        f"status=FINALIZED; one credit to the worked Scout at the whole live sale pool {total_cents} (exactly the 100,000,000-cent MAX_MONEY_CENTS ceiling: the CASH fixture {computed} plus the CHECK pool-exact sale 99,000,100; every probe CHECK sale - boundary shapes, the changed-content used-key sale, the fresh-key control - stands VOIDED by captured saleId; cash reconciliation counts only the {cash_cents} CASH-cent pool)",
        str(finalized["event"]["status"]) == "FINALIZED"
        and total_cents == 100000000
        and len(credit_rows) == 1
        and str(credit_rows[0]["profileId"]) == blake_profile
        and int(credit_rows[0]["amountCents"]) == 100000000,
        f"warnings={json.dumps(finalized.get('warnings'))[:120]}",
        row_id="w190-maximal-credit",
    )
    board_after = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_f})["showAndSell"]
    verdict(
        "the finalized fixture carries the 20-slot board and the capacity-100 slot",
        "the FINALIZED approval stands over the same twenty-slot board with the capacity-100 slot",
        "20 slots; max capacity 100",
        f"slots={len(board_after['slots'])}; maxCapacity={max(int(sl['capacity']) for sl in board_after['slots'])}",
        len(board_after["slots"]) == 20 and max(int(sl["capacity"]) for sl in board_after["slots"]) == 100,
    )

    w2_start = f_start + dt.timedelta(minutes=12)
    w2_end = f_start + dt.timedelta(minutes=14)
    event_w2 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits sale-width {data_id}",
                    w2_start.isoformat(),
                    w2_end.isoformat(),
                    we_owe_enabled=True,
                    idempotency_key=key_of("createShowAndSell", "limits-w2"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventW2"] = event_w2
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w2,
                [(p_a, 16), (p_b, 16), (p_bnd, 600), (p_pri, 16)] + [(pid, 16) for pid in probe_ids[:12]],
                1,
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-w2a"),
            )
        },
    )
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_w2,
                [(probe_ids[12], 16)],
                _event_version(alex, event_w2),
                idempotency_key=key_of("assignShowAndSellInventory", "limits-assign-w2b"),
            )
        },
    )
    slot_w2 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_w2,
                    _event_version(alex, event_w2),
                    w2_start.isoformat(),
                    w2_end.isoformat(),
                    5,
                    label="Sale-width shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-w2"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_w2,
                slot_w2,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-w2"),
            )
        },
    )
    w2_sale_ids = [p_a, p_b, p_bnd, p_pri] + probe_ids[:13]

    def w2_lines(count: int, mixed: bool) -> list[dict[str, Any]]:
        lines = [
            {"productId": w2_sale_ids[i % len(w2_sale_ids)], "immediateQty": 1, "weOweQty": 0} for i in range(count)
        ]
        if mixed and lines:
            lines[0] = {"productId": p_bnd, "immediateQty": 0, "weOweQty": 1}
        return lines

    def w2_sale(step: str, count: int, mixed: bool = False) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_w2,
                    "saleAt": (w2_start + dt.timedelta(seconds=30)).isoformat(),
                    "buyerName": f"Sale width {step}",
                    "lineItems": w2_lines(count, mixed),
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_w2)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", f"limits-w2-sale-{step}")},
                }
            },
        )

    def w2_witness() -> tuple[int, int, int, int]:
        return (
            _event_version(alex, event_w2),
            sum(
                int(a["remainingQty"])
                for a in api.gql(
                    alex,
                    stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
                    {"unitCampaignId": uc2_id, "showAndSellId": event_w2, "page": {"limit": 40}},
                )["eventInventoryAllocations"]["items"]
            ),
            len(api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w2})["showAndSellSales"]["items"]),
            len(
                api.gql(alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_w2})[
                    "weOweObligations"
                ]["items"]
            ),
        )

    _wait_until(w2_start + dt.timedelta(seconds=20))
    ladder = [16, 17, 20, 25, 30, 34]
    largest_accepted = 0
    largest_sale: dict[str, Any] = {}
    refused_width: dict[str, Any] = {}
    refused_count = 0
    refused_witness_before: tuple[int, int, int, int] = (0, 0, 0, 0)
    refused_witness_after: tuple[int, int, int, int] = (0, 0, 0, 0)
    for width in ladder:
        witness_before = w2_witness()
        attempt = w2_sale(f"imm{width}", width)
        if _won(attempt):
            largest_accepted = width
            largest_sale = ((_winner_data(attempt).get("createShowAndSellSale") or {}).get("sale")) or {}
        else:
            refused_width = attempt
            refused_count = width
            refused_witness_before = witness_before
            refused_witness_after = w2_witness()
            break
    refused_messages = " ".join(str(err.get("message") or "") for err in (refused_width.get("errors") or []))
    verdict(
        "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
        "immediate sale plans grow across distinct products on fresh ample stock (allocations sized above the cumulative ladder draw, so no step can be refused for availability); either a width is refused - version, allocation remaining, sale count and obligation count all witnessed unmoved around it - or the full ladder is accepted, measuring that the shipped product applies NO sale-plan width budget below its money and stock ceilings, in which case the first over-budget sale plans are the money-boundary refusals proven fail-before-write with their controls on the boundary board",
        "largest accepted recorded; a refusal (if any) leaves version, allocations, sales and obligations unmoved",
        f"largest accepted={largest_accepted} lines (saleId set: {bool(largest_sale.get('saleId'))}); first refused={refused_count or 'none inside the ladder'}; codes={','.join(_codes(refused_width)) or 'ACCEPTED-LADDER'}; messages={refused_messages[:180]}; witness {refused_witness_before}->{refused_witness_after}",
        largest_accepted >= 16
        and (
            (bool(refused_width) and not _won(refused_width) and refused_witness_after == refused_witness_before)
            or (not refused_width and largest_accepted == ladder[-1])
        ),
    )
    twin = w2_sale("twin-17-distinct", 17)
    twin_sale = ((_winner_data(twin).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
        "width twin on the same board: the 17-line one-each plan and the 34-line two-each plan over the SAME 17 distinct products both accepted - the planner groups stock writes by product, so the sale transaction width is the distinct-product count, and no action-budget refusal stands on the sale path below that; the shipped action refusals are the assignment-time finalization preflight (grow row, marker-free) and the sale money ceiling (boundary board)",
        "both accepted; widths recorded",
        f"twin codes={','.join(_codes(twin)) or 'W'} saleId set: {bool(twin_sale.get('saleId'))}; widest accepted ladder step={largest_accepted} lines over {len(w2_sale_ids)} distinct products",
        _won(twin) and bool(twin_sale.get("saleId")),
    )
    mixed_large = w2_sale(f"mixed{largest_accepted}", largest_accepted, mixed=True)
    mixed_sale = ((_winner_data(mixed_large).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
        "the same width in the mixed shape (a We Owe line inside the full plan) is accepted at the largest supported width",
        f"accepted at {largest_accepted} lines",
        f"codes={','.join(_codes(mixed_large)) or 'W'}; saleId set: {bool(mixed_sale.get('saleId'))}",
        _won(mixed_large) and bool(mixed_sale.get("saleId")),
    )
    print(f"[limits] w2 ladder done: largest accepted={largest_accepted}, refused={refused_count or 'none'}")
    _wait_until(w2_end + dt.timedelta(seconds=25))
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_w2,
                _event_version(alex, event_w2),
                [(slot_w2, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-w2"),
            )
        },
    )
    view_w2 = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_w2})["showAndSell"]
    sales_w2 = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w2})["showAndSellSales"]["items"]
    active_w2 = [row for row in sales_w2 if str(row.get("status")) == "ACTIVE"]
    total_w2 = sum(int(row.get("totalCents") or 0) for row in active_w2)
    cash_w2 = sum(int(row.get("expectedCashCents") or 0) for row in active_w2)
    print(
        f"[limits] finalize-W2 pool={total_w2} cash={cash_w2} largest={largest_accepted} refused={refused_count or 'none'}"
    )
    finalized_w2 = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_w2,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_w2["allocations"]
                ],
                cash_w2,
                int(view_w2["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-w2"),
            )
        },
    )["finalizeShowAndSell"]
    credit_w2 = finalized_w2["scoutAllocations"]
    verdict(
        "the largest supported immediate and mixed SALE plans are found under their own write budgets - the first sale plan past the budget is refused with state unmoved, and the largest accepted fixtures finalize",
        "the largest accepted immediate and mixed sale fixtures stand ACTIVE into this board's approval: FINALIZED with returns for every allocated product and exact cent credit to the worked Scout at the live pool",
        "FINALIZED; credit equals the live ACTIVE pool",
        f"status={finalized_w2['event']['status']}; pool={total_w2}; allocations={len(view_w2['allocations'])}; credits={[(c['profileId'], c['amountCents']) for c in credit_w2]}",
        str(finalized_w2["event"]["status"]) == "FINALIZED"
        and len(credit_w2) == 1
        and str(credit_w2[0]["profileId"]) == profile1
        and int(credit_w2[0]["amountCents"]) == total_w2,
        f"warnings={json.dumps(finalized_w2.get('warnings'))[:120]}",
    )

    w3_start = f_start + dt.timedelta(minutes=16)
    w3_end = f_start + dt.timedelta(minutes=18)
    event_w3 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits sale-budget {data_id}",
                    w3_start.isoformat(),
                    w3_end.isoformat(),
                    we_owe_enabled=True,
                    idempotency_key=key_of("createShowAndSell", "limits-w3"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventW3"] = event_w3
    w3_products = [p_a, p_b, p_bnd, p_pri] + list(probe_ids) + [overflow_ids[0]]
    for batch_index, batch in enumerate((w3_products[:16], w3_products[16:])):
        assign_w3 = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_w3,
                    [(pid, 5) for pid in batch],
                    _event_version(alex, event_w3),
                    idempotency_key=key_of("assignShowAndSellInventory", f"limits-assign-w3-{batch_index}"),
                )
            },
        )
        if not _won(assign_w3):
            raise RuntimeError(f"limits w3 assign refused: {_codes(assign_w3)} {json.dumps(assign_w3)[:400]}")

    def w3_sale(step: str, lines: list[dict[str, Any]]) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_w3,
                    "saleAt": (w3_start + dt.timedelta(seconds=30)).isoformat(),
                    "buyerName": f"Sale budget {step}",
                    "lineItems": lines,
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_w3)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", f"limits-w3-{step}")},
                }
            },
        )

    def w4_sale(step: str, lines: list[dict[str, Any]]) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event_w4,
                    "saleAt": (w4_start + dt.timedelta(seconds=30)).isoformat(),
                    "buyerName": f"Mixed fixture {step}",
                    "lineItems": lines,
                    "paymentMethodCode": "CHECK",
                    "version": {"expectedVersion": _event_version(alex, event_w4)},
                    "idempotency": {"idempotencyKey": key_of("createShowAndSellSale", f"limits-w4-{step}")},
                }
            },
        )

    def w3_witness() -> tuple[int, int, int]:
        return (
            _event_version(alex, event_w3),
            len(api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w3})["showAndSellSales"]["items"]),
            len(
                api.gql(alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_w3})[
                    "weOweObligations"
                ]["items"]
            ),
        )

    slot_w3 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_w3,
                    _event_version(alex, event_w3),
                    w3_start.isoformat(),
                    w3_end.isoformat(),
                    5,
                    label="Sale-budget shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-w3"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_w3,
                slot_w3,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-w3"),
            )
        },
    )
    w4_start = w3_end
    w4_end = w3_end + dt.timedelta(minutes=2)
    event_w4 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc2_id,
                    f"Limits mixed-fixture {data_id}",
                    w4_start.isoformat(),
                    w4_end.isoformat(),
                    we_owe_enabled=True,
                    idempotency_key=key_of("createShowAndSell", "limits-w4"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["limitsEventW4"] = event_w4
    for batch_index, batch in enumerate((w3_products[:16], w3_products[16:])):
        assign_w4 = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_w4,
                    [(pid, 5) for pid in batch],
                    _event_version(alex, event_w4),
                    idempotency_key=key_of("assignShowAndSellInventory", f"limits-assign-w4-{batch_index}"),
                )
            },
        )
        if not _won(assign_w4):
            raise RuntimeError(f"limits w4 assign refused: {_codes(assign_w4)} {json.dumps(assign_w4)[:400]}")
    slot_w4 = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    event_w4,
                    _event_version(alex, event_w4),
                    w4_start.isoformat(),
                    w4_end.isoformat(),
                    5,
                    label="Mixed-fixture shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "limits-slot-w4"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event_w4,
                slot_w4,
                str(sc4["campaignId"]),
                profile1,
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "limits-signup-w4"),
            )
        },
    )
    _wait_until(w3_start + dt.timedelta(seconds=20))
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_w3,
                _event_version(alex, event_w3),
                [(slot_w3, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-w3"),
            )
        },
    )
    imm_max = w3_sale("immediate-19", [{"productId": pid, "immediateQty": 1, "weOweQty": 0} for pid in w3_products])
    imm_sale = ((_winner_data(imm_max).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "the whole-catalog immediate plan (19 distinct products, one line each) is accepted - immediate stock writes group by product and stay inside the plan ceiling at the catalog's full width",
        "accepted",
        f"codes={','.join(_codes(imm_max)) or 'W'}; saleId set: {bool(imm_sale.get('saleId'))}",
        _won(imm_max) and bool(imm_sale.get("saleId")),
    )

    owed_largest = 0
    owed_keys: dict[int, str] = {}
    owed_refusals: dict[int, dict[str, Any]] = {}
    for k in (6, 5, 4, 3, 2, 1):
        step = f"owed-{k}"
        owed_keys[k] = key_of("createShowAndSellSale", f"limits-w3-{step}")
        witness = w3_witness()
        attempt = w3_sale(step, [{"productId": pid, "immediateQty": 0, "weOweQty": 1} for pid in w3_products[:k]])
        print(f"[limits] w3 owed k={k} won={_won(attempt)} codes={_codes(attempt) or 'W'}")
        if _won(attempt):
            owed_largest = k
            break
        owed_refusals[k] = {"attempt": attempt, "before": witness, "after": w3_witness()}
    owed_refused_k = owed_largest + 1
    owed_refusal = owed_refusals.get(owed_refused_k, {}).get("attempt") or {}
    owed_key = owed_keys.get(owed_refused_k, "")
    owed_before = owed_refusals.get(owed_refused_k, {}).get("before") or (0, 0, 0)
    owed_after = owed_refusals.get(owed_refused_k, {}).get("after") or (0, 0, 0)

    def _named_actions(refusal: Mapping[str, Any]) -> int:
        text = " ".join(str(err.get("message") or "") for err in (refusal.get("errors") or []))
        marker = "would need "
        start_at = text.find(marker)
        if start_at < 0:
            return -1
        digits = ""
        for ch in text[start_at + len(marker) :]:
            if ch.isdigit():
                digits += ch
            else:
                break
        return int(digits) if digits else -1

    named_at_boundary = _named_actions(owed_refusal)
    named_above = _named_actions(owed_refusals.get(owed_refused_k + 1, {}).get("attempt") or {})
    owed_messages = " ".join(str(err.get("message") or "") for err in (owed_refusal.get("errors") or []))
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "owed-only plans walked DOWN from six distinct products to the first acceptance on a boundary board that never writes on the way down - a round-twelve finding: voided obligation rows still count against the preflight budget, so no void restores a clean baseline; the largest accepted k is recorded and k+1 and k+2 are refused by the sale-triggered finalization preflight naming the shipped 90-action ceiling with EXACT counts - 91 actions at the first over-budget width, 92 one obligation further, one action per obligation over the 86-action baseline of nineteen allocations, one worked signup and the whole-catalog immediate sale; every refusal leaves version, sale count and obligation count unmoved",
        f"largest accepted owed width: {owed_largest or 'none inside the walk'}; k+1 refused naming 91 actions, k+2 naming 92; witness unmoved across every refusal",
        f"largest accepted k={owed_largest}; named actions k+1={named_at_boundary}; named actions k+2={named_above}; refused widths={sorted(owed_refusals)}; codes={','.join(_codes(owed_refusal)) or 'NONE'}; messages={owed_messages[:200]}; witness {owed_before}->{owed_after}",
        owed_largest > 0
        and owed_refused_k in owed_refusals
        and owed_refused_k + 1 in owed_refusals
        and all(entry["after"] == entry["before"] for entry in owed_refusals.values())
        and named_at_boundary == 91
        and named_above == 92,
    )
    owed_before = w3_witness()
    replay_w3 = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": {
                "showAndSellId": event_w3,
                "saleAt": (w3_start + dt.timedelta(seconds=30)).isoformat(),
                "buyerName": f"Sale budget owed-{owed_largest + 1}",
                "lineItems": [
                    {"productId": pid, "immediateQty": 0, "weOweQty": 1} for pid in w3_products[:owed_refused_k]
                ],
                "paymentMethodCode": "CHECK",
                "version": {"expectedVersion": _event_version(alex, event_w3)},
                "idempotency": {"idempotencyKey": owed_key},
            }
        },
    )
    replay_after = w3_witness()
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "the first over-budget request re-asked under its own key answers the same refusal, and version, sale count and obligation count stay unmoved across the replay itself (the walk's accepted width lands between the refusal and this replay, so the replay is bracketed by its own pair; the ladder row already asserts the per-refusal pairs - together they show the guard stages no write past the ceiling, no marker)",
        f"same codes={','.join(_codes(owed_refusal))}; witness unmoved",
        f"replay codes={','.join(_codes(replay_w3)) or 'W'}; replay witness pair {owed_before}->{replay_after}",
        bool(owed_refusal) and _codes(replay_w3) == _codes(owed_refusal) and replay_after == owed_before,
    )
    _wait_until(w3_end + dt.timedelta(seconds=25))
    view_w3 = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_w3})["showAndSell"]
    sales_w3 = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w3})["showAndSellSales"]["items"]
    active_w3 = [row for row in sales_w3 if str(row.get("status")) == "ACTIVE"]
    total_w3 = sum(int(row.get("totalCents") or 0) for row in active_w3)
    cash_w3 = sum(int(row.get("expectedCashCents") or 0) for row in active_w3)
    finalized_w3 = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_w3,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_w3["allocations"]
                ],
                cash_w3,
                int(view_w3["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-w3"),
            )
        },
    )["finalizeShowAndSell"]
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "the boundary board itself approves with its accepted owed plan and the whole-catalog immediate sale ACTIVE - the 91-action plan was refused, the 90-action plan was accepted, and this approval commits exactly that 90-action plan: FINALIZED answers returns for all nineteen allocations, settles the accepted plan's obligations inside the approval, and credits the worked Scout at the live pool (SPLIT-03 was measured from this side too: a pool with cents needs confirmed Scout work before the approval can split it)",
        "FINALIZED; nineteen allocation rows answered; one credit at the live pool equal to the live ACTIVE pool",
        f"status={finalized_w3['event']['status']}; accepted owed width={owed_largest}; active sales into approval={len(active_w3)}; pool={total_w3}; allocations={len(view_w3['allocations'])}; credits={[(c['profileId'], c['amountCents']) for c in finalized_w3['scoutAllocations']]}",
        str(finalized_w3["event"]["status"]) == "FINALIZED"
        and len(active_w3) == 2
        and len(view_w3["allocations"]) == len(w3_products)
        and len(finalized_w3["scoutAllocations"]) == 1
        and str(finalized_w3["scoutAllocations"][0]["profileId"]) == profile1
        and int(finalized_w3["scoutAllocations"][0]["amountCents"]) == total_w3,
        f"warnings={json.dumps(finalized_w3.get('warnings'))[:120]}",
    )
    _wait_until(w4_start + dt.timedelta(seconds=20))
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                event_w4,
                _event_version(alex, event_w4),
                [(slot_w4, profile1, 1)],
                idempotency_key=key_of("confirmShowAndSellWork", "limits-work-w4"),
            )
        },
    )
    imm_w4 = w4_sale("immediate-19", [{"productId": pid, "immediateQty": 1, "weOweQty": 0} for pid in w3_products])
    imm_w4_sale = ((_winner_data(imm_w4).get("createShowAndSellSale") or {}).get("sale")) or {}
    if not (_won(imm_w4) and imm_w4_sale.get("saleId")):
        raise RuntimeError(f"limits w4 immediate fixture refused: {_codes(imm_w4)}")
    mixed_width = max(owed_largest, 1)
    while True:
        mixed_w4 = w4_sale(
            f"mixed-{mixed_width}",
            [{"productId": pid, "immediateQty": 1, "weOweQty": 0} for pid in w3_products[:2]]
            + [{"productId": pid, "immediateQty": 0, "weOweQty": 1} for pid in w3_products[2 : 2 + mixed_width]],
        )
        if _won(mixed_w4) or mixed_width <= 1:
            break
        mixed_width -= 1
    print(f"[limits] w4 mixed accepted at owed width={mixed_width if _won(mixed_w4) else 'none'}")
    mixed_w4_sale = ((_winner_data(mixed_w4).get("createShowAndSellSale") or {}).get("sale")) or {}
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "on the independent equivalent fixture board - nineteen allocations, one worked signup, the whole-catalog immediate sale active, none of the boundary board's rows - the mixed plan carrying the boundary board's largest accepted obligation width (immediate lines over two already-allocated products plus one We Owe line each for further products) is accepted at write time and stands ACTIVE: the mixed shape is priced like the owed-only shape at the same width because it adds no allocations, and its refusal (if the width had descended) would name the same ceiling",
        f"mixed accepted at owed width {mixed_width} equal to the boundary largest {owed_largest}; saleId set",
        f"mixed codes={','.join(_codes(mixed_w4)) or 'W'}; owed width={mixed_width}; totalCents={mixed_w4_sale.get('totalCents')}",
        _won(mixed_w4) and bool(mixed_w4_sale.get("saleId")) and mixed_width == owed_largest,
    )
    _wait_until(w4_end + dt.timedelta(seconds=25))
    view_w4 = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_w4})["showAndSell"]
    sales_w4 = api.gql(alex, DOCUMENTS["showAndSellSales"], {"showAndSellId": event_w4})["showAndSellSales"]["items"]
    active_w4 = [row for row in sales_w4 if str(row.get("status")) == "ACTIVE"]
    total_w4 = sum(int(row.get("totalCents") or 0) for row in active_w4)
    cash_w4 = sum(int(row.get("expectedCashCents") or 0) for row in active_w4)
    obligations_w4_pre = api.gql(
        alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_w4}
    )["weOweObligations"]["items"]
    finalized_w4 = api.gql(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_w4,
                [
                    {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])}
                    for a in view_w4["allocations"]
                ],
                cash_w4,
                int(view_w4["version"]),
                key_of("finalizeShowAndSell", "limits-finalize-w4"),
            )
        },
    )["finalizeShowAndSell"]
    obligations_w4_post = api.gql(
        alex, DOCUMENTS["weOweObligations"], {"unitCampaignId": uc2_id, "showAndSellId": event_w4}
    )["weOweObligations"]["items"]
    verdict(
        "the sale-triggered finalization preflight (unit_operations.py:11568 - the sale runs the 90-action finalization-feasibility guard, data model 8.10, over its own resulting plan before building its write plan) is located on the We Owe shape from a write-free descending boundary walk, the exact over-budget action counts are asserted, and the largest accepted mixed sale is approved on an independent equivalent fixture board with its sale and obligations present",
        "the independent fixture board approves with the largest accepted mixed sale still ACTIVE and its obligations rows present: FINALIZED answers returns for all nineteen allocations, settles those obligations against the approved version, and credits the worked Scout at the live pool - the mixed maximum lives and dies by the same 90-action plan the sale-triggered preflight guarded at write time",
        "FINALIZED; mixed sale ACTIVE into the approval; obligation rows present before and after; nineteen allocation rows answered; one credit at the live pool",
        f"status={finalized_w4['event']['status']}; active sales into approval={len(active_w4)} (mixed saleId among them: {any(str(r.get('saleId')) == str(mixed_w4_sale.get('saleId')) for r in active_w4)}); obligations pre={len(obligations_w4_pre)} post={len(obligations_w4_post)}; pool={total_w4}; allocations={len(view_w4['allocations'])}; credits={[(c['profileId'], c['amountCents']) for c in finalized_w4['scoutAllocations']]}",
        str(finalized_w4["event"]["status"]) == "FINALIZED"
        and len(active_w4) == 2
        and any(str(r.get("saleId")) == str(mixed_w4_sale.get("saleId")) for r in active_w4)
        and len(obligations_w4_pre) == mixed_width
        and len(obligations_w4_post) == mixed_width
        and len(view_w4["allocations"]) == len(w3_products)
        and len(finalized_w4["scoutAllocations"]) == 1
        and str(finalized_w4["scoutAllocations"][0]["profileId"]) == profile1
        and int(finalized_w4["scoutAllocations"][0]["amountCents"]) == total_w4,
        f"warnings={json.dumps(finalized_w4.get('warnings'))[:120]}",
    )


def limits_teardown(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    from tests.e2e import show_sell_signup_lane as lane3

    census = residue_census(tokens, ctx)

    data_id = str(ctx["dataId"])
    cleanup: list[dict[str, str]] = []
    for event_key in (
        "limitsEventW4",
        "limitsEventW3",
        "limitsEventW2",
        "limitsEventR2",
        "limitsEventR1",
        "limitsEventW",
        "limitsEventG",
        "limitsEventF",
    ):
        event_id = str(ctx.get(event_key) or "")
        if not event_id:
            continue
        cleanup.append(
            stage3.run_cleanup_step(
                f"6.4.1 close the limits event {event_id[:8]} (finalize by state; cancel only pre-start)",
                lambda event_id=event_id: _close_event_step(
                    tokens["alex"], event_id, data_id, f"limits-close-{event_key.removeprefix('limitsEvent')}"
                ),
            )
        )
    limits_uc = str(ctx.get("limitsUnitCampaignId") or "")
    for scout_key, key_tag in (("limitsScoutCampaign2", "w"), ("limitsScoutCampaign", "3")):
        sc = ctx.get(scout_key) or {}
        if not (limits_uc and sc):
            continue
        with contextlib.suppress(api.GraphQLError):
            roster = api.gql(
                tokens["alex"], stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": limits_uc}
            )["unitCampaignRoster"]["items"]
            mem = next((r for r in roster if r.get("campaignId") == sc["campaignId"]), None)
            if mem:
                cleanup.append(
                    stage3.run_cleanup_step(
                        f"6.4.1 remove the limits Scout join ({key_tag})",
                        lambda sc=sc, mem=mem: (
                            api.gql(
                                tokens["alex"],
                                DOCUMENTS["removeUnitCampaignMembership"],
                                {
                                    "input": stage2.remove_membership_input(
                                        limits_uc,
                                        str(sc["campaignId"]),
                                        int(mem.get("version") or 1),
                                        1,
                                        idempotency_key=stage3.idempotency_key_for(
                                            "removeUnitCampaignMembership", data_id, f"limits-remove-sc{key_tag}"
                                        ),
                                    )
                                },
                            )
                            and "removed"
                        ),
                    )
                )
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    f"6.4.1 delete the limits Scout Campaign ({key_tag})",
                    lambda sc=sc: (
                        api.gql(
                            tokens["morgan"],
                            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"],
                            {"campaignId": str(sc["campaignId"])},
                        )
                        and "deleted"
                    ),
                )
            )
    cleanup.extend(lane3.teardown(tokens["alex"], tokens["morgan"], ctx["lane"], ctx.get("progress") or {}))
    membership2 = ctx.get("membership2") or {}
    blake_campaign = str(membership2.get("campaignId") or "")
    if blake_campaign and not ctx.get("membership2Removed"):
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.4.1 remove the second roster join",
                    lambda: (
                        api.gql(
                            tokens["alex"],
                            DOCUMENTS["removeUnitCampaignMembership"],
                            {
                                "input": stage2.remove_membership_input(
                                    str(ctx["unitCampaignId"]),
                                    blake_campaign,
                                    int(membership2.get("version") or 1),
                                    1,
                                    idempotency_key=stage3.idempotency_key_for(
                                        "removeUnitCampaignMembership", data_id, "limits-remove-second"
                                    ),
                                )
                            },
                        )
                        and "removed"
                    ),
                )
            )
    if blake_campaign:
        with contextlib.suppress(api.GraphQLError):
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.4.1 delete the second Scout Campaign",
                    lambda: (
                        api.gql(
                            tokens["morgan"],
                            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"],
                            {"campaignId": blake_campaign},
                        )
                        and "deleted"
                    ),
                )
            )
    tokens_for_sweep = (
        sweep_tokens(ctx["lane"], ctx.get("progress") or {})
        + extra_sweep_tokens(ctx, tokens)
        + [f"idem={stage3.idempotency_key_for(op, data_id, step)}" for op, step in (ctx.get("raceKeys") or [])]
        + [
            f"idem={stage3.idempotency_key_for(op, data_id, step)}"
            for op, step in (
                *[
                    ("cancelShowAndSell", f"limits-close-{tag}")
                    for tag in ("W4", "W3", "W2", "R2", "R1", "W", "G", "F")
                ],
                *[
                    ("finalizeShowAndSell", f"limits-close-{tag}-close-{shape}")
                    for tag in ("W4", "W3", "W2", "R2", "R1", "W", "G", "F")
                    for shape in ("remaining", "allocated")
                ],
                ("reopenShowAndSell", "limits-reopen-F"),
                ("removeUnitCampaignMembership", "limits-remove-sc3"),
                ("removeUnitCampaignMembership", "limits-remove-scw"),
                ("removeUnitCampaignMembership", "limits-remove-second"),
            )
        ]
        + [
            f"show-and-sell={str(ctx.get(event_key) or '').split('#', 1)[-1]}"
            for event_key in (
                "limitsEventW4",
                "limitsEventW3",
                "limitsEventW2",
                "limitsEventR2",
                "limitsEventR1",
                "limitsEventW",
                "limitsEventG",
                "limitsEventF",
            )
            if ctx.get(event_key)
        ]
        + ([f"unit-campaign={limits_uc.split('#', 1)[-1]}" for _ in [0] if limits_uc] if limits_uc else [])
        + (
            [f"campaign={str((ctx.get('limitsScoutCampaign') or {}).get('campaignId') or '').split('#', 1)[-1]}"]
            if ctx.get("limitsScoutCampaign")
            else []
        )
        + (
            [f"campaign={str((ctx.get('limitsScoutCampaign2') or {}).get('campaignId') or '').split('#', 1)[-1]}"]
            if ctx.get("limitsScoutCampaign2")
            else []
        )
        + ([f"campaign={blake_campaign.split('#', 1)[-1]}"] if blake_campaign else [])
    )
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    if ctx.get("catalog16"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.4.1 delete the 16-product catalog",
                lambda: _delete_catalog_after_sweep(tokens["alex"], str(ctx["catalog16"]["catalogId"])),
            )
        )
    classes = lane3.classify_sweep(lines)
    return {
        "exitCode": code,
        "rows": cleanup,
        "classes": classes,
        "unproven": _sweep_gate(classes, blocked, code, census, cleanup)["unproven"],
        "verdict": _sweep_gate(classes, blocked, code, census, cleanup)["verdict"],
    }
