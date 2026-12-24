"""Preflight / readiness lane."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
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
    _run_lane_teardown_deferring_campaign_delete,
    _sweep_gate,
    _wait_until,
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

PREFLIGHT_SCENARIOS = (
    "91-product assignment: refused pre-write with zero partials",
    "a refused oversized plan commits nothing: the same key answers the same refusal",
    "splits land until the event would become un-finalizable; the feasibility preflight refuses pre-write",
    "the maximal landable fixture finalizes atomically",
)


def run_preflight_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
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

    def verdict(scenario: str, field: str, expected: str, observed: str, ok: bool, detail: str = "") -> None:
        ok = ok is True
        rows.append(
            {
                "acceptance": "PREFLIGHT-6.4.1",
                "field": field,
                "actor": scenario,
                "expected": expected,
                "observed": observed,
                "pass": ok,
                "detail": detail[:200],
            }
        )

    try:
        build_slice(tokens, ctx)
        _preflight_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/preflight",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "scenarios": list(PREFLIGHT_SCENARIOS),
            "notRun": list(RECORD_NOT_RUN_BASE)
            + ["the scripted product review (leaf 6.4.2, the next order on this card)"],
        }
        if not keep:
            record["cleanup"] = preflight_teardown(tokens, ctx)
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
            crash_cleanup = preflight_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "preflight.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "preflight.md", record)
    return record


def _preflight_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[str, str], str],
) -> None:
    alex = tokens["alex"]
    data_id = str(ctx["dataId"])
    unit_id = str(ctx["unitId"])

    catalog = api.gql(
        alex,
        LIMITS_DOCUMENTS["createCatalog"],
        {
            "input": {
                "catalogName": f"W190 preflight91 {data_id}",
                "isPublic": True,
                "products": [{"productName": f"PF kernel {i}", "price": 1.0, "sortOrder": i} for i in range(91)],
            }
        },
    )["createCatalog"]
    catalog91 = str(catalog["catalogId"])
    ctx["preflightCatalog"] = {"catalogId": catalog91}
    pids = [str(p["productId"]) for p in catalog["products"]]

    uc3 = api.gql(
        alex,
        SETUP_DOCUMENTS["createUnitCampaign"],
        {
            "input": {
                "unitId": unit_id,
                "campaignName": f"Stage 6 preflight91 {data_id}",
                "campaignYear": CAMPAIGN_YEAR,
                "catalogId": catalog91,
                **_key(key_of("createUnitCampaign", "preflight-uc3")),
            }
        },
    )["createUnitCampaign"]
    uc3_id = str(uc3["unitCampaignId"])
    ctx["preflightUnitCampaignId"] = uc3_id

    now = dt.datetime.now(dt.timezone.utc)
    h_start = (now + dt.timedelta(minutes=2)).replace(second=0, microsecond=0)
    h_end = h_start + dt.timedelta(minutes=6)
    event_h = str(
        api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
            {
                "input": stage3.create_event_input(
                    uc3_id,
                    f"Preflight91 {data_id}",
                    h_start.isoformat(),
                    h_end.isoformat(),
                    idempotency_key=key_of("createShowAndSell", "preflight-h"),
                )
            },
        )["createShowAndSell"]["showAndSellId"]
    )
    ctx["preflightEventH"] = event_h
    for index, pid in enumerate(pids):
        api.gql(
            alex,
            stage2.STAGE_TWO_DOCUMENTS["recordInventoryReceipt"],
            {
                "input": stage2.receipt_input(
                    uc3_id, pid, 1, idempotency_key=key_of("recordInventoryReceipt", f"pf-rc{index}")
                )
            },
        )

    big_plan = [(pid, 1) for pid in pids]
    big_key = key_of("assignShowAndSellInventory", "preflight-big")
    version_before_big = _event_version(alex, event_h)
    big = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {"input": stage3.assign_inventory_input(event_h, big_plan, version_before_big, idempotency_key=big_key)},
    )
    alloc_h = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
    )["eventInventoryAllocations"]["items"]
    refused_big = not _won(big) and "CONFLICT" in _codes(big)
    verdict(
        "91-product assignment: refused pre-write with zero partials",
        "an over-90-action plan answers CONFLICT with zero allocation rows written",
        "refused; rows=0",
        f"codes={','.join(_codes(big)) or 'ACCEPTED'}; rows={len(alloc_h)}",
        refused_big and len(alloc_h) == 0,
        f"payload={json.dumps(big)[:280]}",
    )
    replay_big = api.gql_raw(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                event_h, big_plan, _event_version(alex, event_h), idempotency_key=big_key
            )
        },
    )
    alloc_h = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
    )["eventInventoryAllocations"]["items"]
    version_after_replay = _event_version(alex, event_h)
    verdict(
        "a refused oversized plan commits nothing: the same key answers the same refusal",
        "the same key re-answers the same refusal; no marker of a committed write exists — the event version and the allocation rows are unmoved on both sides of the refusal and its replay",
        f"same codes={','.join(_codes(big))}; rows=0; event version unmoved",
        f"replay codes={','.join(_codes(replay_big)) or 'W'}; rows={len(alloc_h)}; event version {version_before_big}->{version_after_replay}",
        _codes(replay_big) == _codes(big) and len(alloc_h) == 0 and version_after_replay == version_before_big,
    )

    accepted, refused_at = 0, None
    part_codes: list[str] = []
    for chunk in range(7):
        part = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_h,
                    big_plan[chunk * 13 : (chunk + 1) * 13],
                    _event_version(alex, event_h),
                    idempotency_key=key_of("assignShowAndSellInventory", f"pf-split{chunk}"),
                )
            },
        )
        if _won(part):
            accepted += 1
        else:
            refused_at = chunk
            part_codes = _codes(part)
            break
    alloc_at_refusal = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
    )["eventInventoryAllocations"]["items"]
    rows_at_refusal = len(alloc_at_refusal)
    if refused_at is None:
        verdict(
            "splits land until the event would become un-finalizable; the feasibility preflight refuses pre-write",
            "the ceiling must refuse some 13-product chunk once the event stops being finalizable",
            "at least one refusal inside seven chunks",
            f"all 7 chunks answered accepted ({accepted} landed)",
            False,
            "the ceiling moved or the plan accounting changed: re-measure the feasibility rule before asserting it",
        )
    else:
        one_more = api.gql_raw(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
            {
                "input": stage3.assign_inventory_input(
                    event_h,
                    big_plan[refused_at * 13 : (refused_at + 1) * 13],
                    _event_version(alex, event_h),
                    idempotency_key=key_of("assignShowAndSellInventory", "pf-split-retry"),
                )
            },
        )
        alloc_retry = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
            {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
        )["eventInventoryAllocations"]["items"]
        verdict(
            "splits land until the event would become un-finalizable; the feasibility preflight refuses pre-write",
            "13-product assignments answer accepted while the event stays finalizable, then the first over-ceiling chunk is refused with rows unchanged; the retry is refused the same way",
            "accepted chunks land their 13 rows each; refusal changes nothing",
            f"accepted={accepted}; refused at chunk {refused_at} codes={','.join(part_codes)}; rows {rows_at_refusal}->{len(alloc_retry)}; retry codes={','.join(_codes(one_more))}",
            accepted >= 1
            and rows_at_refusal == accepted * 13
            and len(alloc_retry) == rows_at_refusal
            and not _won(one_more)
            and _codes(one_more) == part_codes,
        )

    _wait_until(h_end + dt.timedelta(seconds=25))
    positions_before = _positions(alex, uc3_id)
    view_h = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_h})["showAndSell"]
    returns_h = [{"productId": str(a["productId"]), "actualQty": int(a["remainingQty"])} for a in view_h["allocations"]]
    final = api.gql_raw(
        alex,
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event_h, returns_h, 0, int(view_h["version"]), key_of("finalizeShowAndSell", "preflight-finalize")
            )
        },
    )
    view_h = api.gql(alex, stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_h})["showAndSell"]
    alloc_h = api.gql(
        alex,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": uc3_id, "showAndSellId": event_h, "page": {"limit": 100}},
    )["eventInventoryAllocations"]["items"]
    positions_after = _positions(alex, uc3_id)
    physical_same = all(
        positions_before[pid]["kernelPhysicalQty"] == positions_after[pid]["kernelPhysicalQty"]
        for pid in positions_before
    )
    verdict(
        "the maximal landable fixture finalizes atomically",
        "the event with the maximal landable allocation set finalizes: FINALIZED, every allocation row still answered, physical stock unmoved",
        "FINALIZED; rows unchanged; physical unchanged",
        f"final won={_won(final)} status={view_h['status']} rows={len(alloc_h)} of {rows_at_refusal} physicalSame={physical_same}",
        _won(final) and str(view_h["status"]) == "FINALIZED" and len(alloc_h) == rows_at_refusal and physical_same,
        f"payload={json.dumps(final)[:240]}",
    )


def preflight_teardown(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    from tests.e2e import show_sell_signup_lane as lane3

    census = residue_census(tokens, ctx)

    data_id = str(ctx.get("dataId") or "")
    lane = ctx.get("lane") or {}
    has_retained_order = bool(ctx.get("orderCreated") or (ctx.get("order") or {}).get("orderId"))
    cleanup: list[dict[str, str]] = []
    event_h = str(ctx.get("preflightEventH") or "")
    if event_h:
        with contextlib.suppress(api.GraphQLError):
            view = api.gql(tokens["alex"], stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_h})[
                "showAndSell"
            ]
            if str(view["status"]) == "FINALIZED":
                api.gql(
                    tokens["alex"],
                    RACE_DOCUMENTS["reopenShowAndSell"],
                    {
                        "input": {
                            "showAndSellId": event_h,
                            "reason": "WORK-190 preflight lane fixture cleanup",
                            "version": {"expectedVersion": int(view["version"])},
                            **_key(stage3.idempotency_key_for("reopenShowAndSell", data_id, "pf-reopen-h")),
                        }
                    },
                )
                view = api.gql(tokens["alex"], stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_h})[
                    "showAndSell"
                ]
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.4.1 close the preflight event",
                    lambda: _close_event_step(tokens["alex"], event_h, data_id, "pf-close-h"),
                )
            )
    if lane:
        cleanup.extend(
            _run_lane_teardown_deferring_campaign_delete(
                lane3,
                tokens["alex"],
                tokens["morgan"],
                lane,
                ctx.get("progress") or {},
                has_retained_order=has_retained_order,
            )
        )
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
                                        "removeUnitCampaignMembership", data_id, "pf-remove-second"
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
    uc3 = str(ctx.get("preflightUnitCampaignId") or "")
    tokens_for_sweep = (
        (sweep_tokens(lane, ctx.get("progress") or {}) if lane.get("dataId") else [])
        + extra_sweep_tokens(ctx, tokens)
        + [f"idem={stage3.idempotency_key_for(op, data_id, step)}" for op, step in (ctx.get("raceKeys") or [])]
        + [
            f"idem={stage3.idempotency_key_for(op, data_id, step)}"
            for op, step in (
                ("cancelShowAndSell", "pf-close-h"),
                ("reopenShowAndSell", "pf-reopen-h"),
                ("removeUnitCampaignMembership", "pf-remove-second"),
                ("finalizeShowAndSell", "pf-close-h-close-remaining"),
                ("finalizeShowAndSell", "pf-close-h-close-allocated"),
            )
        ]
        + ([f"show-and-sell={event_h.split('#', 1)[-1]}" for _ in [0] if event_h] if event_h else [])
        + ([f"unit-campaign={uc3.split('#', 1)[-1]}" for _ in [0] if uc3] if uc3 else [])
        + ([f"campaign={blake_campaign.split('#', 1)[-1]}"] if blake_campaign else [])
    )
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    if ctx.get("preflightCatalog"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.4.1 delete the 91-product catalog",
                lambda: _delete_catalog_after_sweep(tokens["alex"], str(ctx["preflightCatalog"]["catalogId"])),
            )
        )
    classes = lane3.classify_sweep(lines)
    if has_retained_order and lane.get("scoutCampaignId"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.4.1 delete the lane's Scout Campaign after order sweep",
                lambda: lane3._remove_scout_campaign(tokens["morgan"], lane),
            )
        )
    return {
        "exitCode": code,
        "rows": cleanup,
        "classes": classes,
        "unproven": _sweep_gate(classes, blocked, code, census, cleanup)["unproven"],
        "verdict": _sweep_gate(classes, blocked, code, census, cleanup)["verdict"],
    }
