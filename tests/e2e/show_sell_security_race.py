"""Concurrent sale race lane."""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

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
    _finalize_input,
    _key,
    _positions,
    _release_signups_direct,
    _sale_input,
    _wait_until,
    _winner_data,
    _won,
    build_slice,
    census,
    deployment_identity,
    post_teardown_read_back,
    race_teardown,
    unit_version_of,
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

RACE_SCENARIOS = (
    "R1 last-stock assignment",
    "R2 final slot capacity",
    "R3 membership removal versus signup",
    "R4 cancellation versus signup",
    "R5 last-unit sales",
    "R6 duplicate fulfillment reversal",
    "R7 finalization versus source changes",
    "R8 final-grant revocation versus redemption",
)


def _race(calls: Sequence[Callable[[], dict[str, Any]]], timeout: float = 90.0) -> list[dict[str, Any]]:
    barrier = threading.Barrier(len(calls))
    bodies: list[dict[str, Any] | None] = [None] * len(calls)
    errors: list[str] = []

    def fire(index: int, call: Callable[[], dict[str, Any]]) -> None:
        try:
            barrier.wait(timeout=timeout)
            bodies[index] = call()
        except Exception as exc:  # a thread's stop belongs in the row
            errors.append(f"call {index}: {type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=fire, args=(i, call), daemon=True) for i, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=timeout + 60)
    hung = [i for i, thread in enumerate(threads) if thread.is_alive()]
    if errors or hung:
        raise AssertionError(f"a racer never answered: {errors}; timed-out calls: {hung}")
    return [body if body is not None else {} for body in bodies]


def _outcome(bodies: Sequence[Mapping[str, Any]]) -> str:
    return " / ".join("W" if _won(body) else (",".join(_codes(body)) or "NO-CODE") for body in bodies)


def _custody(token: str, unit_campaign_id: str, profile_id: str, product_id: str) -> int:
    rows = api.gql(token, stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"], {"unitCampaignId": unit_campaign_id})[
        "scoutCustodyBalances"
    ]["items"]
    return sum(
        int(row["withScoutQty"] or 0)
        for row in rows
        if str(row.get("profileId")) == profile_id and str(row.get("productId")) == product_id
    )


def run_race_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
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

    def verdict(race: str, field: str, expected: str, observed: str, ok: bool, detail: str = "") -> None:
        ok = ok is True
        rows.append(
            {
                "acceptance": "RACE-6.3.3",
                "field": field,
                "actor": race,
                "expected": expected,
                "observed": observed,
                "pass": ok,
                "detail": detail[:200],
            }
        )

    try:
        build_slice(tokens, ctx)
        _race_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/race",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "scenarios": list(RACE_SCENARIOS),
            "notRun": [item for item in RECORD_NOT_RUN_BASE if "race matrix" not in item]
            + ["idempotency retry matrix (leaf 6.3.4, next order on this card)"],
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
    (evidence / "race.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "race.md", record)
    return record


def _race_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[str, str], str],
) -> None:
    alex, casey, morgan, riley = tokens["alex"], tokens["casey"], tokens["morgan"], tokens["riley"]
    unit_campaign, unit_id = str(ctx["unitCampaignId"]), str(ctx["unitId"])
    main_event = str(ctx["showAndSellId"])
    products = list(ctx["products"])
    avery_profile, avery_campaign = str(ctx["profileId"]), str(ctx["scoutCampaignId"])
    membership2 = ctx.get("membership2") or {}
    blake_profile, blake_campaign = str(membership2.get("profileId") or ""), str(membership2.get("campaignId") or "")

    before_r1 = _positions(alex, unit_campaign)
    unassigned = int(before_r1[products[0]]["unassignedKernelQty"])
    issue_qty = unassigned // 2 + 1
    custody_before = _custody(alex, unit_campaign, avery_profile, products[0])

    def issue_call(step: str) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["issueStockToScout"],
            {
                "input": stage2.issue_input(
                    unit_campaign,
                    avery_campaign,
                    avery_profile,
                    products[0],
                    issue_qty,
                    idempotency_key=key_of("issueStockToScout", step),
                )
            },
        )

    bodies_r1 = _race([lambda: issue_call("issue-a"), lambda: issue_call("issue-b")])
    after_r1 = _positions(alex, unit_campaign)
    physical_delta = int(before_r1[products[0]]["kernelPhysicalQty"]) - int(after_r1[products[0]]["kernelPhysicalQty"])
    custody_delta = _custody(alex, unit_campaign, avery_profile, products[0]) - custody_before
    winners_r1 = sum(1 for body in bodies_r1 if _won(body))
    verdict(
        "R1 last-stock assignment",
        "issueStockToScout x2 (qty each, unassigned=" + str(unassigned) + ")",
        "exactly one winner; physical -qty, custody +qty",
        f"{winners_r1} winners; physical -{physical_delta}, custody +{custody_delta} [{_outcome(bodies_r1)}]",
        winners_r1 == 1 and physical_delta == issue_qty and custody_delta == issue_qty,
    )

    order_ctx = ctx["order"]
    fulfillment_version = int(
        next(
            row["fulfillmentVersion"]
            for row in api.gql(
                alex,
                stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
                {"unitCampaignId": unit_campaign, "campaignId": avery_campaign},
            )["unitScoutCampaignOrders"]["items"]
            if row.get("orderId") == order_ctx["orderId"]
        )
    )
    fulfilled = api.gql(
        alex,
        stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
        {
            "input": stage2.fulfill_input(
                str(order_ctx["orderId"]),
                str(order_ctx["lineItemId"]),
                1,
                fulfillment_version,
                idempotency_key=key_of("fulfillIndividualOrderLine", "race-fulfil"),
            )
        },
    )["fulfillIndividualOrderLine"]
    race_fulfillment_id = str(fulfilled["fulfillment"]["fulfillmentId"])

    def order_fv() -> int:
        return int(
            next(
                row["fulfillmentVersion"]
                for row in api.gql(
                    alex,
                    stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
                    {"unitCampaignId": unit_campaign, "campaignId": avery_campaign},
                )["unitScoutCampaignOrders"]["items"]
                if row.get("orderId") == order_ctx["orderId"]
            )
        )

    fv_after_fulfil = order_fv()
    reversal_product = str(order_ctx["productId"])
    positions_before_reversal = _positions(alex, unit_campaign)
    movement_ids_before_reversal = {
        str(row.get("movementId"))
        for row in api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["inventoryMovements"], {"unitCampaignId": unit_campaign})[
            "inventoryMovements"
        ]["items"]
    }

    def reverse_call(step: str) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["reverseIndividualOrderFulfillment"],
            {
                "input": stage2.reverse_input(
                    str(order_ctx["orderId"]),
                    race_fulfillment_id,
                    fv_after_fulfil,
                    idempotency_key=key_of("reverseIndividualOrderFulfillment", step),
                )
            },
        )

    outstanding = [("reverse-a", "reverse-b"), ("reverse-c", "reverse-d"), ("reverse-e", "reverse-f")]
    won_r6: list[str] = []
    round_lines: list[str] = []
    for round_index, (step_a, step_b) in enumerate(outstanding):
        live_a = "a" not in "".join(won_r6)
        live_b = "b" not in "".join(won_r6)
        if not (live_a and live_b):
            break
        bodies_r6 = _race([lambda: reverse_call(step_a), lambda: reverse_call(step_b)])
        messages = "; ".join(str((body.get("errors") or [{}])[0].get("message", ""))[:110] for body in bodies_r6)
        round_lines.append(f"round{round_index + 1}: [{_outcome(bodies_r6)}] fv={order_fv()} {messages}")
        for who, body in zip((step_a, step_b), bodies_r6):
            if _won(body):
                won_r6.append("a" if who == step_a else "b")
    reversal_rows = [
        row
        for row in api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order_ctx["orderId"]})[
            "orderFulfillments"
        ]["items"]
        if str(row.get("reversalOfFulfillmentId") or "") == race_fulfillment_id
    ]
    positions_after_reversal = _positions(alex, unit_campaign)
    new_reversal_movements = [
        dict(row)
        for row in api.gql(alex, stage2.STAGE_TWO_DOCUMENTS["inventoryMovements"], {"unitCampaignId": unit_campaign})[
            "inventoryMovements"
        ]["items"]
        if str(row.get("movementId")) not in movement_ids_before_reversal and str(row.get("movementType")) == "REVERSAL"
    ]
    reversal_movements = [
        row
        for row in new_reversal_movements
        if str(row.get("productId")) == reversal_product and str(row.get("fulfillmentId")) == race_fulfillment_id
    ]
    assert all(isinstance(row.get("kernelPhysicalDelta"), int) for row in reversal_movements), (
        "reversal movement missing explicit kernelPhysicalDelta: "
        + ", ".join(str(row.get("movementId")) for row in reversal_movements)
    )
    assert all(isinstance(row.get("soldPossessionDelta"), int) for row in reversal_movements), (
        "reversal movement missing explicit soldPossessionDelta: "
        + ", ".join(str(row.get("movementId")) for row in reversal_movements)
    )
    physical_before = int(positions_before_reversal[reversal_product]["kernelPhysicalQty"])
    physical_after = int(positions_after_reversal[reversal_product]["kernelPhysicalQty"])
    sold_before = int(positions_before_reversal[reversal_product]["soldInPossessionQty"])
    sold_after = int(positions_after_reversal[reversal_product]["soldInPossessionQty"])
    verdict(
        "R6 duplicate fulfillment reversal",
        f"reverseIndividualOrderFulfillment x2 (fulfillment {race_fulfillment_id})",
        "exactly one winner; exactly one reversal record and one unit restored",
        f"{len(won_r6)} winners, {len(reversal_rows)} reversal records, physical {physical_before}->{physical_after}, "
        f"soldPossession {sold_before}->{sold_after}, "
        f"fv@start={fv_after_fulfil}; {' | '.join(round_lines)}",
        len(won_r6) == 1
        and len(reversal_rows) == 1
        and len(reversal_movements) == 1
        and len(new_reversal_movements) == 1
        and physical_after - physical_before == 1
        and sum(int(m["kernelPhysicalDelta"]) for m in reversal_movements) == 1,
    )
    rows[-1]["balanceWitness"] = {
        "productId": reversal_product,
        "quantity": 1,
        "physicalBefore": physical_before,
        "physicalAfter": physical_after,
        "soldPossessionBefore": sold_before,
        "soldPossessionAfter": sold_after,
        "reversalMovements": reversal_movements,
    }

    invite_code = str(ctx["invites"]["active"])

    bodies_r8 = _race(
        [
            lambda: api.gql_raw(
                alex,
                DOCUMENTS["revokeUnitInvite"],
                {
                    "input": {
                        "unitId": unit_id,
                        "inviteCode": invite_code,
                        **_key(key_of("revokeUnitInvite", "race-invite")),
                    }
                },
            ),
            lambda: api.gql_raw(
                riley,
                DOCUMENTS["redeemUnitInvite"],
                {"input": {"inviteCode": invite_code, **_key(key_of("redeemUnitInvite", "race-invite"))}},
            ),
        ]
    )
    winners_r8 = sum(1 for body in bodies_r8 if _won(body))
    redeemed = _winner_data(bodies_r8[1]).get("redeemUnitInvite") or {}
    if redeemed:
        ctx["rileyGrantAccountId"] = str(redeemed.get("accountId") or "")
    verdict(
        "R8 final-grant revocation versus redemption",
        "revokeUnitInvite vs redeemUnitInvite (same invite)",
        "exactly one of revoke/redeem takes effect",
        f"{winners_r8} winners [{_outcome(bodies_r8)}]",
        winners_r8 == 1,
        f"redeemed={'yes' if redeemed else 'no'}",
    )

    scratch = api.gql(
        casey,
        SETUP_DOCUMENTS["createUnit"],
        {
            "input": {
                "unitType": UNIT_TYPE,
                "unitNumber": int(ctx["dataId"].split("-")[1]) + 7,
                "city": UNIT_CITY,
                "state": UNIT_STATE,
                "displayName": f"Race grants {ctx['dataId']}",
                "timezone": stage3.UNIT_TIMEZONE,
                **_key(key_of("createUnit", "race-scratch")),
            }
        },
    )["createUnit"]["unit"]
    scratch_unit = str(scratch["unitId"])
    ctx["scratchUnitId"] = scratch_unit
    scratch_admins = api.gql(casey, DOCUMENTS["unitAdmins"], {"unitId": scratch_unit})["unitAdmins"]["items"]
    scratch_last = str(scratch_admins[0]["accountId"])
    scratch_invite = api.gql(
        casey,
        DOCUMENTS["createUnitInvite"],
        {"input": {"unitId": scratch_unit, **_key(key_of("createUnitInvite", "race-scratch-invite"))}},
    )["createUnitInvite"]
    last_refuse = api.gql_raw(
        casey,
        DOCUMENTS["revokeUnitAccessGrant"],
        {
            "input": {
                "unitId": scratch_unit,
                "accountId": scratch_last,
                "version": {"expectedVersion": unit_version_of(casey, scratch_unit)},
                **_key(key_of("revokeUnitAccessGrant", "race-last-refuse")),
            }
        },
    )
    admins_after_refuse = api.gql(casey, DOCUMENTS["unitAdmins"], {"unitId": scratch_unit})["unitAdmins"]["items"]
    verdict(
        "R8b last Unit Admin grant revocation",
        "revokeUnitAccessGrant against the Unit's only grant",
        "CONFLICT; the grant survives the refusal (read back)",
        f"codes={','.join(_codes(last_refuse)) or 'W'}; admins after={len(admins_after_refuse)}",
        "CONFLICT" in _codes(last_refuse) and len(admins_after_refuse) == 1,
    )

    def _r8b_revoke() -> dict[str, Any]:
        return api.gql_raw(
            casey,
            DOCUMENTS["revokeUnitAccessGrant"],
            {
                "input": {
                    "unitId": scratch_unit,
                    "accountId": scratch_last,
                    "version": {"expectedVersion": unit_version_of(casey, scratch_unit)},
                    **_key(key_of("revokeUnitAccessGrant", "race-scratch-revoke")),
                }
            },
        )

    def _r8b_redeem() -> dict[str, Any]:
        return api.gql_raw(
            riley,
            DOCUMENTS["redeemUnitInvite"],
            {
                "input": {
                    "inviteCode": str(scratch_invite["inviteCode"]),
                    **_key(key_of("redeemUnitInvite", "race-scratch-redeem")),
                }
            },
        )

    bodies_r8b = _race([_r8b_revoke, _r8b_redeem])
    r8b_rounds = [
        "revoke=" + (",".join(_codes(bodies_r8b[0])) or "W") + " redeem=" + (",".join(_codes(bodies_r8b[1])) or "W")
    ]
    for _round in range(2):
        revoke_busy = (
            bool(_codes(bodies_r8b[0])) and not _won(bodies_r8b[0]) and "CONFLICT" not in _codes(bodies_r8b[0])
        )
        redeem_busy = (
            bool(_codes(bodies_r8b[1])) and not _won(bodies_r8b[1]) and "CONFLICT" not in _codes(bodies_r8b[1])
        )
        if not (revoke_busy or redeem_busy):
            break
        bodies_r8b = [
            (call() if busy else previous)
            for call, busy, previous in (
                (_r8b_revoke, revoke_busy, bodies_r8b[0]),
                (_r8b_redeem, redeem_busy, bodies_r8b[1]),
            )
        ]
        r8b_rounds.append(
            f"retry: revoke={','.join(_codes(bodies_r8b[0])) or 'W'} redeem={','.join(_codes(bodies_r8b[1])) or 'W'}"
        )
    riley_grant = str((_winner_data(bodies_r8b[1]).get("redeemUnitInvite") or {}).get("accountId") or "")
    revoke_accepted = _won(bodies_r8b[0])
    revoke_refused = "CONFLICT" in _codes(bodies_r8b[0])
    r8b_reader = riley if revoke_accepted else casey
    admins_final = api.gql(r8b_reader, DOCUMENTS["unitAdmins"], {"unitId": scratch_unit})["unitAdmins"]["items"]
    admins_final_ids = sorted(str(row["accountId"]) for row in admins_final)
    if revoke_accepted:
        r8b_ok = admins_final_ids == sorted({riley_grant}) and bool(riley_grant)
        r8b_detail = (
            f"revoke accepted; admins read by the surviving grant (riley)={admins_final_ids}: "
            "redemption landed first, the revoke followed it, the grant set is exactly riley's"
        )
    elif revoke_refused:
        r8b_ok = admins_final_ids == sorted({scratch_last, riley_grant}) and bool(riley_grant)
        r8b_detail = (
            f"revoke CONFLICTed as the last grant; admins read by casey={admins_final_ids}: "
            "the grant survived the race, the grant set is exactly casey+riley"
        )
    else:
        r8b_ok, r8b_detail = False, f"revoke never reached a terminal answer: {' | '.join(r8b_rounds)}"
    verdict(
        "R8b Unit Admin grant revocation versus redemption",
        "revokeUnitAccessGrant(last grant) vs redeemUnitInvite(same Unit, same instant)",
        "exactly one of the two legal orders persists, matching the revoke's own answer; loser wrote nothing",
        f"{r8b_detail}; {' | '.join(r8b_rounds)}",
        r8b_ok,
    )

    now = dt.datetime.now(dt.timezone.utc)
    race_start = (now + dt.timedelta(minutes=4)).replace(second=0, microsecond=0)
    race_end = race_start + dt.timedelta(minutes=5)
    race_event = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    unit_campaign,
                    f"Race day {ctx['dataId']}",
                    race_start.isoformat(),
                    race_end.isoformat(),
                    we_owe_enabled=False,
                    idempotency_key=key_of("createShowAndSell", "race-event"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["raceEventId"] = race_event
    print(f"[limits-race] race event {race_event}")
    race_view = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": race_event})["showAndSell"]
    api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                race_event,
                [(products[1], 3)],
                int(race_view["version"]),
                idempotency_key=key_of("assignShowAndSellInventory", "race-event"),
            )
        },
    )
    race_slot = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["upsertShowAndSellSlot"],
            {
                "input": stage3.upsert_slot_input(
                    race_event,
                    _event_version(alex, race_event),
                    race_start.isoformat(),
                    race_end.isoformat(),
                    1,
                    label="Race gate",
                    idempotency_key=key_of("upsertShowAndSellSlot", "race-gate"),
                )
            },
        )["upsertShowAndSellSlot"]["slotId"]
    )

    def race_signup(step: str, campaign_id: str, profile_id: str) -> dict[str, Any]:
        return api.gql_raw(
            morgan,
            stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
            {
                "input": stage3.signup_input(
                    race_event,
                    race_slot,
                    campaign_id,
                    profile_id,
                    idempotency_key=key_of("signupScoutForShowAndSellSlot", step),
                )
            },
        )

    bodies_r2 = _race(
        [
            lambda: race_signup("race-signup-a", avery_campaign, avery_profile),
            lambda: race_signup("race-signup-b", blake_campaign, blake_profile),
        ]
    )
    board_r2 = [
        row
        for row in api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
            {"showAndSellId": race_event, "page": {"limit": 10}},
        )["showAndSellSignups"]["items"]
        if str(row.get("status")) == "ACTIVE"
    ]
    winners_r2 = sum(1 for body in bodies_r2 if _won(body))
    verdict(
        "R2 final slot capacity",
        "signupScoutForShowAndSellSlot x2 (capacity 1)",
        "exactly one winner; exactly one ACTIVE row",
        f"{winners_r2} winners, {len(board_r2)} ACTIVE rows [{_outcome(bodies_r2)}]",
        winners_r2 == 1 and len(board_r2) == 1,
    )
    if len(board_r2) != 1:
        raise AssertionError(f"the capacity race left {len(board_r2)} ACTIVE rows; the later races need one")
    winner_row = board_r2[0]
    loser_profile, loser_campaign = (
        (blake_profile, blake_campaign)
        if str(winner_row["profileId"]) == avery_profile
        else (avery_profile, avery_campaign)
    )

    bodies_r4 = _race(
        [
            lambda: api.gql_raw(
                morgan,
                stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                {
                    "input": stage3.cancel_signup_input(
                        race_event,
                        race_slot,
                        str(winner_row["profileId"]),
                        int(winner_row["version"]),
                        idempotency_key=key_of("cancelShowAndSellSignup", "race"),
                    )
                },
            ),
            lambda: race_signup("race-signup-c", loser_campaign, loser_profile),
        ]
    )
    board_r4 = [
        row
        for row in api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
            {"showAndSellId": race_event, "page": {"limit": 10}},
        )["showAndSellSignups"]["items"]
        if str(row.get("status")) == "ACTIVE"
    ]
    cancel_won = _won(bodies_r4[0])
    verdict(
        "R4 cancellation versus signup",
        "cancelShowAndSellSignup vs signupScoutForShowAndSellSlot (same seat)",
        "cancel always lands; never more than one ACTIVE row for a capacity-1 seat",
        f"cancel={'W' if cancel_won else _codes(bodies_r4[0])}, signup={'W' if _won(bodies_r4[1]) else _codes(bodies_r4[1])}, {len(board_r4)} ACTIVE",
        cancel_won and len(board_r4) <= 1,
    )
    if not board_r4:
        api.gql(
            morgan,
            stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
            {
                "input": stage3.signup_input(
                    race_event,
                    race_slot,
                    loser_campaign,
                    loser_profile,
                    idempotency_key=key_of("signupScoutForShowAndSellSlot", "race-signup-repair"),
                )
            },
        )

    _wait_until(race_start + dt.timedelta(seconds=40))
    before_r5 = _positions(alex, unit_campaign)
    race_version = _event_version(alex, race_event)

    def table_sale(step: str) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": _sale_input(
                    race_event,
                    (race_start + dt.timedelta(minutes=1)).isoformat(),
                    products[1],
                    2,
                    f"Race buyer {step}",
                    race_version,
                    key_of("createShowAndSellSale", step),
                )
            },
        )

    bodies_r5 = _race([lambda: table_sale("sale-a"), lambda: table_sale("sale-b")])
    after_r5 = _positions(alex, unit_campaign)
    allocations_r5 = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": race_event},
    )["eventInventoryAllocations"]["items"]
    allocation_r5 = next(row for row in allocations_r5 if str(row["productId"]) == products[1])
    winners_r5 = sum(1 for body in bodies_r5 if _won(body))
    sale_winner = next((_winner_data(body).get("createShowAndSellSale") or {} for body in bodies_r5 if _won(body)), {})
    ctx["raceSaleCents"] = int((sale_winner.get("sale") or {}).get("totalCents") or 0)
    sold_delta = int(after_r5[products[1]]["soldInPossessionQty"]) - int(before_r5[products[1]]["soldInPossessionQty"])
    physical_delta_r5 = int(before_r5[products[1]]["kernelPhysicalQty"]) - int(
        after_r5[products[1]]["kernelPhysicalQty"]
    )
    verdict(
        "R5 last-unit sales",
        "createShowAndSellSale x2 (immediateQty 2 against allocated 3: exactly one 2-unit sale fits)",
        "exactly one winner; allocation soldQty=2 remainingQty=1; physical -2 exactly",
        f"{winners_r5} winners; sold={allocation_r5['soldQty']} remaining={allocation_r5['remainingQty']} physical -{physical_delta_r5} [{_outcome(bodies_r5)}]",
        winners_r5 == 1
        and int(allocation_r5["soldQty"]) == 2
        and int(allocation_r5["remainingQty"]) == 1
        and physical_delta_r5 == 2,
        f"cash cents {ctx['raceSaleCents']}; soldInPossession delta {sold_delta}",
    )

    active_row = next(
        row
        for row in api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
            {"showAndSellId": race_event, "page": {"limit": 10}},
        )["showAndSellSignups"]["items"]
        if str(row.get("status")) == "ACTIVE"
    )
    work = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
        {
            "input": stage3.confirm_work_input(
                race_event,
                _event_version(alex, race_event),
                [(race_slot, str(active_row["profileId"]), 3)],
                idempotency_key=key_of("confirmShowAndSellWork", "race"),
            )
        },
    )["confirmShowAndSellWork"]
    rows.append(
        {
            "acceptance": "AUTH-U-01",
            "field": "confirmShowAndSellWork (open race event)",
            "actor": "alex",
            "expected": "answer",
            "observed": "answer",
            "pass": True,
            "detail": str(work)[:120],
        }
    )

    _wait_until(race_end + dt.timedelta(seconds=25))
    race_view = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": race_event})["showAndSell"]
    returns = [
        {
            "productId": product_id,
            "actualQty": int(
                next((a["remainingQty"] for a in race_view["allocations"] if str(a["productId"]) == product_id), 0)
            ),
        }
        for product_id in race_view["productIds"]
    ]

    def finalize_call(step: str) -> dict[str, Any]:
        return api.gql_raw(
            alex,
            RACE_DOCUMENTS["finalizeShowAndSell"],
            {
                "input": _finalize_input(
                    race_event,
                    returns,
                    int(ctx.get("raceSaleCents") or 0),
                    _event_version(alex, race_event),
                    key_of("finalizeShowAndSell", step),
                )
            },
        )

    def _race_allocation(product_id: str) -> dict[str, Any]:
        rows = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
            {"unitCampaignId": unit_campaign, "showAndSellId": race_event},
        )["eventInventoryAllocations"]["items"]
        return next(row for row in rows if str(row["productId"]) == str(product_id))

    sold_base = int(_race_allocation(products[1])["soldQty"])
    bodies_r7 = _race(
        [
            lambda: finalize_call("race-finalize"),
            lambda: api.gql_raw(
                alex,
                RACE_DOCUMENTS["createShowAndSellSale"],
                {
                    "input": _sale_input(
                        race_event,
                        (race_start + dt.timedelta(minutes=2)).isoformat(),
                        products[1],
                        1,
                        "Race contending sale",
                        _event_version(alex, race_event),
                        key_of("createShowAndSellSale", "race-contend"),
                    )
                },
            ),
        ]
    )
    finalize_won, sale_won = _won(bodies_r7[0]), _won(bodies_r7[1])

    def _loser_refusal(body: dict[str, Any]) -> tuple[str, bool]:
        codes = _codes(body)
        message = ((body.get("errors") or [{}])[0].get("message") or "")[:160]
        refused = bool(codes) and all(code in ("CONFLICT", "INVALID_INPUT") for code in codes)
        names_move = any(
            needle in message.lower()
            for needle in (
                "pooled sales are entered while an event is active",
                "was updated elsewhere. refresh and try again.",
                "needs confirmed work",
                "unassigned cent",
                "cash discrepancy",
                "changes stock only through a linked stock-only adjustment with a reason",
                "reason is required with a stock-only adjustment",
                "released",
                "no longer",
                "the resource changed underneath this request",
            )
        )
        return (f"{','.join(codes)} [{message}]", refused and (bool(codes) and names_move))

    finalize_answer, finalize_ok = ("W", True) if finalize_won else _loser_refusal(bodies_r7[0])
    sale_answer_r7, sale_ok = ("W", True) if sale_won else _loser_refusal(bodies_r7[1])
    verdict(
        "R7 finalization versus source changes",
        "finalizeShowAndSell vs createShowAndSellSale (saleAt inside the interval; both callers eligible at the fire)",
        "exactly one lands; the other is refused before writing - CONFLICT on the moved version or the moved-plan guard on a plan the race made stale",
        f"finalize={finalize_answer}, sale={sale_answer_r7}",
        ((finalize_won and not sale_won and sale_ok) or (sale_won and not finalize_won and finalize_ok))
        and (finalize_won != sale_won),
        "the pair serializes on the event version: the loser's write never lands",
    )
    sale_answer = _winner_data(bodies_r7[1]).get("createShowAndSellSale") or {}
    sale_cents = int((sale_answer.get("sale") or {}).get("totalCents") or 0)
    sold_after_race = int(_race_allocation(products[1])["soldQty"])
    if sale_won:
        persisted_ok, persisted_detail = (
            sold_after_race == sold_base + 1,
            (f"soldQty {sold_base}->{sold_after_race}: the sale is the winner's persisted write"),
        )
    else:
        persisted_ok, persisted_detail = (
            sold_after_race == sold_base,
            (f"soldQty {sold_after_race}: the refused sale wrote nothing (zero-partial witness)"),
        )
    verdict(
        "R7 finalization versus source changes",
        "persisted winner and absent loser write after the race",
        "soldQty moved by exactly the winner's one item, or not at all",
        persisted_detail,
        persisted_ok,
    )
    if not finalize_won:
        stale = api.gql_raw(
            alex,
            RACE_DOCUMENTS["finalizeShowAndSell"],
            {
                "input": _finalize_input(
                    race_event,
                    returns,
                    int(ctx.get("raceSaleCents") or 0),
                    int(race_view["version"]),
                    key_of("finalizeShowAndSell", "race-finalize-stale"),
                )
            },
        )
        verdict(
            "R7 finalization versus source changes",
            "finalizeShowAndSell with the pre-race plan after the sale moved stock",
            "refused: the read event version no longer matches",
            ",".join(_codes(stale)) if not _won(stale) else "W (the stale plan answered - version guard not proven)",
            not _won(stale) and "CONFLICT" in _codes(stale),
        )
        fresh_view = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": race_event})[
            "showAndSell"
        ]
        fresh_returns = [
            {"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])} for a in fresh_view["allocations"]
        ]
        retry = api.gql_raw(
            alex,
            RACE_DOCUMENTS["finalizeShowAndSell"],
            {
                "input": _finalize_input(
                    race_event,
                    fresh_returns,
                    int(ctx.get("raceSaleCents") or 0) + sale_cents,
                    _event_version(alex, race_event),
                    key_of("finalizeShowAndSell", "race-finalize-retry"),
                )
            },
        )
        finalize_won = _won(retry)
        verdict(
            "R7 finalization versus source changes",
            "finalizeShowAndSell retry recomputed against the post-sale state",
            "answer",
            ",".join(_codes(retry)) if not finalize_won else "W",
            finalize_won,
        )
    finalized = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": race_event})["showAndSell"]
    verdict(
        "R7 finalization versus source changes",
        "event state after the finalization race",
        "FINALIZED",
        str(finalized["status"]),
        str(finalized["status"]) == "FINALIZED",
    )
    allocation_pre_late = _race_allocation(products[1])
    late_sale = api.gql_raw(
        alex,
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": _sale_input(
                race_event,
                (race_end + dt.timedelta(minutes=1)).isoformat(),
                products[1],
                1,
                "Race buyer late",
                _event_version(alex, race_event),
                key_of("createShowAndSellSale", "race-late"),
            )
        },
    )
    allocations_late = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign, "showAndSellId": race_event},
    )["eventInventoryAllocations"]["items"]
    allocation_late = next(row for row in allocations_late if str(row["productId"]) == products[1])
    verdict(
        "R7 finalization versus source changes",
        "createShowAndSellSale after finalization, before any reopen",
        "refused (finalized event refuses source changes) or draft-only; allocation row unmoved",
        f"{','.join(_codes(late_sale)) or ('draftOnly=' + str(_winner_data(late_sale).get('createShowAndSellSale', {}).get('draftOnly')))}; sold={allocation_late['soldQty']}",
        (
            (not _won(late_sale) and bool(_codes(late_sale)))
            or bool(_winner_data(late_sale).get("createShowAndSellSale", {}).get("draftOnly"))
        )
        and int(allocation_late["soldQty"]) == int(allocation_pre_late["soldQty"])
        and int(allocation_late["remainingQty"]) == int(allocation_pre_late["remainingQty"]),
        f"soldQty {allocation_pre_late['soldQty']}->{allocation_late['soldQty']}, remainingQty "
        f"{allocation_pre_late['remainingQty']}->{allocation_late['remainingQty']} (the sale changed nothing)",
    )
    if str(finalized["status"]) == "FINALIZED":
        reopened = api.gql(
            alex,
            RACE_DOCUMENTS["reopenShowAndSell"],
            {
                "input": {
                    "showAndSellId": race_event,
                    "reason": "WORK-190 race lane: race-day event is fixture material, not a live approval",
                    "version": {"expectedVersion": int(finalized["version"])},
                    **_key(key_of("reopenShowAndSell", "race")),
                }
            },
        )["reopenShowAndSell"]
        rows.append(
            {
                "acceptance": "AUTH-U-01",
                "field": "reopenShowAndSell",
                "actor": "alex",
                "expected": "answer",
                "observed": str(reopened["event"]["status"]),
                "pass": str(reopened["event"]["status"]) == "REOPENED",
                "detail": race_event,
            }
        )

    slot_open = str(ctx["progress"]["slots"][1]["slotId"])

    def r3_signup() -> dict[str, Any]:
        return api.gql_raw(
            morgan,
            stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
            {
                "input": stage3.signup_input(
                    main_event,
                    slot_open,
                    blake_campaign,
                    blake_profile,
                    idempotency_key=key_of("signupScoutForShowAndSellSlot", "race-membership"),
                )
            },
        )

    bodies_r3 = _race(
        [
            lambda: api.gql_raw(
                alex,
                DOCUMENTS["removeUnitCampaignMembership"],
                {
                    "input": stage2.remove_membership_input(
                        unit_campaign,
                        blake_campaign,
                        int(membership2.get("version") or 1),
                        1,
                        idempotency_key=key_of("removeUnitCampaignMembership", "race"),
                    )
                },
            ),
            r3_signup,
        ]
    )
    remove_won, signup_won = _won(bodies_r3[0]), _won(bodies_r3[1])
    if signup_won:
        ctx["raceMainSignup"] = {"slotId": slot_open, "profileId": blake_profile, "campaignId": blake_campaign}
    if remove_won:
        ctx["membership2Removed"] = True
    board_after_r3 = api.gql(
        alex, stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"], {"showAndSellId": main_event, "page": {"limit": 25}}
    )["showAndSellSignups"]["items"]
    blake_rows = sum(
        1 for row in board_after_r3 if str(row.get("profileId")) == blake_profile and str(row.get("status")) == "ACTIVE"
    )
    verdict(
        "R3 membership removal versus signup",
        "removeUnitCampaignMembership vs signupScoutForShowAndSellSlot (same roster row)",
        "never both refused; at most one ACTIVE signup for the removed Scout",
        f"remove={'W' if remove_won else _codes(bodies_r3[0])}, signup={'W' if _won(bodies_r3[1]) else _codes(bodies_r3[1])}, {blake_rows} ACTIVE rows",
        (remove_won or signup_won) and blake_rows <= 1,
    )
