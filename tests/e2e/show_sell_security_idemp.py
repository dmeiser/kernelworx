"""Idempotency lane."""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

from tests.e2e.show_sell_run_manifest import capture_deployed_app_config
from tests.e2e.show_sell_security_core import (
    _TOKENS,
    DOCUMENTS,
    PERSONA_IDS,
    RACE_DOCUMENTS,
    RECORD_NOT_RUN_BASE,
    UNIT_CITY,
    UNIT_STATE,
    UNIT_TYPE,
    _codes,
    _key,
    _release_signups_direct,
    _wait_until,
    _winner_data,
    _won,
    build_slice,
    census,
    deployment_identity,
    post_teardown_read_back,
    race_teardown,
    write_markdown,
)
from tests.e2e.show_sell_signup_lane import (
    SETUP_DOCUMENTS,
    _event_version,
)
from tests.e2e.show_sell_signup_lane import sign_in as lane_sign_in
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils import show_sell_signup_support as stage3
from tests.e2e.utils.show_sell_canary import census_differences


def run_idemp_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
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

    def verdict(field: str, expected: str, observed: str, ok: bool, detail: str = "") -> None:
        ok = ok is True
        rows.append(
            {
                "acceptance": "IDEM-6.3.4",
                "field": field,
                "actor": "same key / changed content",
                "expected": expected,
                "observed": observed,
                "pass": ok,
                "detail": detail[:200],
            }
        )

    try:
        build_slice(tokens, ctx)
        _idemp_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/idemp",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "notRun": [item for item in RECORD_NOT_RUN_BASE if "idempotency" not in item]
            + [
                "the operating-limit boundaries (leaf 6.4.1) and the scripted product review (leaf 6.4.2), later orders on this card"
            ],
        }
        if not keep:
            record["cleanup"] = race_teardown(tokens, ctx)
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
            crash_cleanup = race_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "idemp.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "idemp.md", record)
    return record


def _idemp_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[str, str], str],
) -> None:
    alex, morgan, casey = tokens["alex"], tokens["morgan"], tokens["casey"]
    data_id = str(ctx["dataId"])
    unit_number = int(data_id.split("-")[1])
    unit_campaign, main_event = str(ctx["unitCampaignId"]), str(ctx["showAndSellId"])
    products = list(ctx["products"])
    order_ctx = ctx["order"]

    def idem(op: str, step: str) -> dict[str, Any]:
        return _key(key_of(op, step))

    unit_input = {
        "unitType": UNIT_TYPE,
        "unitNumber": unit_number,
        "city": UNIT_CITY,
        "state": UNIT_STATE,
        "displayName": f"Stage 6 security {data_id}",
        "timezone": stage3.UNIT_TIMEZONE,
        "idempotency": {"idempotencyKey": stage3.idempotency_key_for("createUnit", data_id, "unit")},
    }
    replay = api.gql_raw(alex, SETUP_DOCUMENTS["createUnit"], {"input": unit_input})
    replay_unit = str((_winner_data(replay).get("createUnit") or {}).get("unit", {}).get("unitId") or "")
    verdict(
        "createUnit identical replay",
        "the original answer, one Unit",
        f"unitId match={replay_unit == str(ctx['unitId'])}",
        _won(replay) and replay_unit == str(ctx["unitId"]),
        json.dumps(replay.get("errors") or replay.get("data") or {})[:180],
    )
    units_before = len(
        api.gql(alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["myUnits"], {"page": {"limit": 100}})["myUnits"]["items"]
    )
    changed = api.gql_raw(
        alex,
        SETUP_DOCUMENTS["createUnit"],
        {"input": {**unit_input, "displayName": f"Stage 6 security {data_id} changed"}},
    )
    units_after = len(
        api.gql(alex, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["myUnits"], {"page": {"limit": 100}})["myUnits"]["items"]
    )
    verdict(
        "createUnit changed content, same key",
        "INVALID_INPUT; no second Unit",
        f"{_codes(changed)}; units {units_before}->{units_after}",
        _codes(changed) == ["INVALID_INPUT"] and units_before == units_after,
        json.dumps(changed.get("errors") or changed.get("data") or {})[:180],
    )

    admins_before = api.gql(alex, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    replay = api.gql_raw(
        casey,
        DOCUMENTS["redeemUnitInvite"],
        {
            "input": {
                "inviteCode": str(ctx["invites"]["redeemed"]),
                **_key(stage3.idempotency_key_for("redeemUnitInvite", data_id, "casey")),
            }
        },
    )
    grant = _winner_data(replay).get("redeemUnitInvite") or {}
    verdict(
        "redeemUnitInvite identical replay",
        "the original grant, no second admin",
        f"accountId match={str(grant.get('accountId') or '') == str(ctx['caseyAccountId'])}",
        _won(replay) and str(grant.get("accountId") or "") == str(ctx["caseyAccountId"]),
    )
    replay_admins = api.gql(alex, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    verdict(
        "redeemUnitInvite identical replay: no second grant",
        "adminCount unchanged across the identical replay",
        f"admins {len(admins_before)}->{len(replay_admins)}",
        len(admins_before) == len(replay_admins),
    )
    changed = api.gql_raw(
        casey,
        DOCUMENTS["redeemUnitInvite"],
        {
            "input": {
                "inviteCode": str(ctx["invites"]["active"]),
                **_key(stage3.idempotency_key_for("redeemUnitInvite", data_id, "casey")),
            }
        },
    )
    admins_after = api.gql(alex, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    invites_after_scope = api.gql(alex, DOCUMENTS["unitInvites"], {"unitId": ctx["unitId"]})["unitInvites"]["items"]
    active_still_listed = any(
        str(row.get("inviteCode") or "") == str(ctx["invites"]["active"]) for row in invites_after_scope
    )
    grant2 = _winner_data(changed).get("redeemUnitInvite") or {}
    verdict(
        "redeemUnitInvite same key under a different inviteCode (the scope moves with the code)",
        "the redemption runs in the second code's scope — that invite stops answering as unused — and no second grant moves adminCount",
        f"codes={_codes(changed)}; second code still active={active_still_listed}; admins {len(admins_before)}->{len(admins_after)}",
        (not active_still_listed)
        and bool(grant2)
        and str(grant2.get("accountId") or "") == str(ctx["caseyAccountId"])
        and len(admins_before) == len(admins_after),
        "a replay of the cached first answer would leave the second invite unused; the consume is the scope's own witness",
    )
    consumed_replay = api.gql_raw(
        casey,
        DOCUMENTS["redeemUnitInvite"],
        {
            "input": {
                "inviteCode": str(ctx["invites"]["redeemed"]),
                **_key(stage3.idempotency_key_for("redeemUnitInvite", data_id, "casey-consumed")),
            }
        },
    )
    admins_after_consumed = api.gql(alex, DOCUMENTS["unitAdmins"], {"unitId": ctx["unitId"]})["unitAdmins"]["items"]
    verdict(
        "redeemUnitInvite consumed code under a fresh key (no cross-scope replay)",
        "the shipped consumed-answer: NOT_FOUND for the invite's own scope, no grant in the data, "
        "and the admin grant SET unchanged (a key cache replaying the original grant is the named regression)",
        f"codes={','.join(_codes(consumed_replay)) or 'W'}; data grant={(_winner_data(consumed_replay).get('redeemUnitInvite') or {}).get('accountId')!r}; admins {sorted(str(r['accountId']) for r in admins_after)}->{sorted(str(r['accountId']) for r in admins_after_consumed)}",
        _codes(consumed_replay) == ["NOT_FOUND"]
        and (_winner_data(consumed_replay).get("redeemUnitInvite") or {}).get("accountId") is None
        and sorted(str(r["accountId"]) for r in admins_after)
        == sorted(str(r["accountId"]) for r in admins_after_consumed),
        json.dumps(consumed_replay.get("errors") or consumed_replay.get("data") or {})[:180],
    )

    replay = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                main_event,
                [(p, 2) for p in products],
                1,
                idempotency_key=stage3.idempotency_key_for(
                    "assignShowAndSellInventory", data_id, str(ctx["progress"]["assignStep"])
                ),
            )
        },
    )
    alloc = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": main_event},
    )["eventInventoryAllocations"]["items"]
    verdict(
        "assignShowAndSellInventory identical replay",
        "the original answer; allocations still 2 per product",
        f"allocated={[int(a['allocatedQty']) for a in alloc]}",
        _won(replay) and all(int(a["allocatedQty"]) == 2 for a in alloc),
    )
    changed = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                main_event,
                [(p, 3) for p in products],
                _event_version(alex, main_event),
                idempotency_key=stage3.idempotency_key_for(
                    "assignShowAndSellInventory", data_id, str(ctx["progress"]["assignStep"])
                ),
            )
        },
    )
    alloc = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": main_event},
    )["eventInventoryAllocations"]["items"]
    verdict(
        "assignShowAndSellInventory changed content (qty 3), same key",
        "INVALID_INPUT; allocations unmoved",
        f"{_codes(changed)}; allocated={[int(a['allocatedQty']) for a in alloc]}",
        _codes(changed) == ["INVALID_INPUT"] and all(int(a["allocatedQty"]) == 2 for a in alloc),
    )

    replay = api.gql_raw(
        morgan,
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                str(ctx["profileId"]),
                str(ctx["scoutCampaignId"]),
                products[0],
                2,
                "Security Probe Buyer",
                idempotency_key=stage3.idempotency_key_for("createOrder", data_id, "sale"),
            )
        },
    )
    replay_order = str((_winner_data(replay).get("createOrder") or {}).get("orderId") or "")
    orders_before = api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
        {"unitCampaignId": unit_campaign, "campaignId": str(ctx["scoutCampaignId"])},
    )["unitScoutCampaignOrders"]["items"]
    verdict(
        "createOrder identical replay",
        "the original Order, no second row",
        f"orderId match={replay_order == str(order_ctx['orderId'])}",
        _won(replay) and replay_order == str(order_ctx["orderId"]),
    )
    changed = api.gql_raw(
        morgan,
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                str(ctx["profileId"]),
                str(ctx["scoutCampaignId"]),
                products[0],
                1,
                "Security Probe Buyer changed",
                idempotency_key=stage3.idempotency_key_for("createOrder", data_id, "sale"),
            )
        },
    )
    orders_after = api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
        {"unitCampaignId": unit_campaign, "campaignId": str(ctx["scoutCampaignId"])},
    )["unitScoutCampaignOrders"]["items"]
    verdict(
        "createOrder changed content (qty 1), same key",
        "INVALID_INPUT; no second Order",
        f"{_codes(changed)}; orders {len(orders_before)}->{len(orders_after)}",
        _codes(changed) == ["INVALID_INPUT"] and len(orders_before) == len(orders_after),
    )

    fulfil_key = stage3.idempotency_key_for("fulfillIndividualOrderLine", data_id, "fulfil")
    replay = api.gql_raw(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
        {
            "input": stage2.fulfill_input(
                str(order_ctx["orderId"]), str(order_ctx["lineItemId"]), 1, 0, idempotency_key=fulfil_key
            )
        },
    )
    repl_fill = (_winner_data(replay).get("fulfillIndividualOrderLine") or {}).get("fulfillment") or {}
    verdict(
        "fulfillIndividualOrderLine identical replay",
        "the original fulfillment, no second record",
        f"fulfillmentId match={str(repl_fill.get('fulfillmentId') or '') == str(order_ctx['fulfillmentId'])}",
        _won(replay) and str(repl_fill.get("fulfillmentId") or "") == str(order_ctx["fulfillmentId"]),
    )
    fills_before = api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order_ctx["orderId"]})[
        "orderFulfillments"
    ]["items"]
    changed = api.gql_raw(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
        {
            "input": stage2.fulfill_input(
                str(order_ctx["orderId"]), str(order_ctx["lineItemId"]), 2, 0, idempotency_key=fulfil_key
            )
        },
    )
    fills_after = api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order_ctx["orderId"]})[
        "orderFulfillments"
    ]["items"]
    verdict(
        "fulfillIndividualOrderLine changed content (qty 2), same key",
        "INVALID_INPUT; no second fulfillment record",
        f"{_codes(changed)}; records {len(fills_before)}->{len(fills_after)}",
        _codes(changed) == ["INVALID_INPUT"] and len(fills_before) == len(fills_after),
    )

    now = dt.datetime.now(dt.timezone.utc)
    race_start = (now + dt.timedelta(minutes=4)).replace(second=0, microsecond=0)
    race_end = race_start + dt.timedelta(minutes=5)
    idem_event = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    unit_campaign,
                    f"Idemp day {data_id}",
                    race_start.isoformat(),
                    race_end.isoformat(),
                    we_owe_enabled=False,
                    idempotency_key=key_of("createShowAndSell", "idem-event"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["raceEventId"] = idem_event
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                idem_event, [(products[1], 2)], 1, idempotency_key=key_of("assignShowAndSellInventory", "idem-assign")
            )
        },
    )
    idem_slot = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    idem_event,
                    _event_version(alex, idem_event),
                    race_start.isoformat(),
                    race_end.isoformat(),
                    1,
                    label="Idemp shift",
                    idempotency_key=key_of("upsertShowAndSellSlot", "idem-slot"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )
    api.gql(
        morgan,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                idem_event,
                idem_slot,
                str(ctx["scoutCampaignId"]),
                str(ctx["profileId"]),
                idempotency_key=key_of("signupScoutForShowAndSellSlot", "idem-signup"),
            )
        },
    )
    _wait_until(race_start + dt.timedelta(seconds=40))
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                idem_event,
                _event_version(alex, idem_event),
                [(idem_slot, str(ctx["profileId"]), 3)],
                idempotency_key=key_of("confirmShowAndSellWork", "idem-work"),
            )
        },
    )
    _wait_until(race_end + dt.timedelta(seconds=25))
    view = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": idem_event})["showAndSell"]
    finalize_body = {
        "showAndSellId": idem_event,
        "returns": [
            {
                "productId": pid,
                "actualQty": int(
                    next((a["remainingQty"] for a in view["allocations"] if str(a["productId"]) == pid), 0)
                ),
            }
            for pid in view["productIds"]
        ],
        "cash": {"actualCashCents": 0},
        "roundingAssignments": [],
        "version": {"expectedVersion": int(view["version"])},
        "idempotency": {"idempotencyKey": key_of("finalizeShowAndSell", "idem-final")},
    }
    first = api.gql_raw(alex, RACE_DOCUMENTS["finalizeShowAndSell"], {"input": finalize_body})
    finalization_id = str(
        ((_winner_data(first).get("finalizeShowAndSell") or {}).get("finalization") or {}).get("finalizationId") or ""
    )
    verdict(
        "finalizeShowAndSell first answer", "answer", f"finalizationId={finalization_id[:8]}", bool(finalization_id)
    )
    replay = api.gql_raw(alex, RACE_DOCUMENTS["finalizeShowAndSell"], {"input": finalize_body})
    replay_fid = str(
        ((_winner_data(replay).get("finalizeShowAndSell") or {}).get("finalization") or {}).get("finalizationId") or ""
    )
    finals = api.gql(alex, DOCUMENTS["showAndSellFinalizations"], {"showAndSellId": idem_event})[
        "showAndSellFinalizations"
    ]["items"]
    verdict(
        "finalizeShowAndSell identical replay",
        "the original finalization, exactly one version",
        f"finalizationId match={replay_fid == finalization_id}; versions={len(finals)}",
        replay_fid == finalization_id and len(finals) == 1,
    )
    changed_body = {
        **finalize_body,
        "cash": {"actualCashCents": 1, "discrepancyExplanation": "changed-content idempotency probe"},
    }
    changed = api.gql_raw(alex, RACE_DOCUMENTS["finalizeShowAndSell"], {"input": changed_body})
    finals = api.gql(alex, DOCUMENTS["showAndSellFinalizations"], {"showAndSellId": idem_event})[
        "showAndSellFinalizations"
    ]["items"]
    verdict(
        "finalizeShowAndSell changed content (cash 1), same key",
        "INVALID_INPUT; no second finalization version",
        f"{_codes(changed)}; versions={len(finals)}",
        _codes(changed) == ["INVALID_INPUT"] and len(finals) == 1,
    )
    reopened = api.gql(
        alex,
        RACE_DOCUMENTS["reopenShowAndSell"],
        {
            "input": {
                "showAndSellId": idem_event,
                "reason": "WORK-190 idempotency lane cleanup",
                "version": {"expectedVersion": _event_version(alex, idem_event)},
                **idem("reopenShowAndSell", "idem-reopen"),
            }
        },
    )["reopenShowAndSell"]
    verdict(
        "reopenShowAndSell after the replays",
        "REOPENED",
        str(reopened["event"]["status"]),
        str(reopened["event"]["status"]) == "REOPENED",
    )
