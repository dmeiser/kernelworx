"""Authorization-probes lane (API identity + participant-forbidden matrix)."""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

from tests.e2e.show_sell_run_manifest import capture_deployed_app_config
from tests.e2e.show_sell_security_core import (
    _TOKENS,
    DENIED_UNGRANTED,
    DOCUMENTS,
    PERSONA_IDS,
    RACE_DOCUMENTS,
    RECORD_NOT_RUN_BASE,
    _assert_delete_campaign_refused,
    _assert_delete_order_refused,
    _close_event_step,
    _codes,
    _finalize_input,
    _invariant_row,
    _release_signups_direct,
    _return_scout_custody,
    _run_lane_teardown_deferring_campaign_delete,
    _sale_input,
    _sweep_gate,
    _wait_until,
    build_slice,
    census,
    deployment_identity,
    extra_sweep_tokens,
    post_teardown_read_back,
    residue_census,
    snapshot,
    write_markdown,
)
from tests.e2e.show_sell_signup_lane import (
    _event_version,
    sweep_tokens,
)
from tests.e2e.show_sell_signup_lane import sign_in as lane_sign_in
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils import show_sell_signup_support as stage3
from tests.e2e.utils.show_sell_canary import census_differences

API_IDENTITY_ENV = ("TEST_QA_SHOW_SELL_API_EMAIL", "TEST_QA_SHOW_SELL_API_PASSWORD")

PARTICIPANT_FORBIDDEN = (
    "actorAccountId",
    "confirmedByAccountId",
    "signedUpByAccountId",
    "inventoryMovementId",
    "finalizationId",
    "customerName",
    "buyerName",
    "expectedCashCents",
    "adjustedCashCents",
    "actualCashCents",
    "createdByAccountId",
    "grantedByAccountId",
)

AUTHP_DOCUMENTS: dict[str, str] = {
    "scoutCampaignPending": """
query AuthPPending($campaignId: ID!) {
  scoutCampaignPendingAllocations(campaignId: $campaignId, page: {limit: 10}) {
    items { showAndSellId pendingAmountCents eventVersion }
  }
}
""".strip(),
}


def _token_sub(token: str) -> str:

    payload = token.split(".")[1]
    padded = payload + "=" * (-len(payload) % 4)
    return str(json.loads(base64.urlsafe_b64decode(padded)).get("sub") or "")


def run_authp_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    api_email = os.environ.get(API_IDENTITY_ENV[0], "").strip()
    api_password = os.environ.get(API_IDENTITY_ENV[1], "").strip()
    if not api_email or not api_password:
        raise EnvironmentError(
            f"the API lane identity is not in this environment: set {API_IDENTITY_ENV[0]} and {API_IDENTITY_ENV[1]}"
        )
    tokens["taylor"] = api.sign_in(api_email, api_password, api.client_id(), api.region())
    _TOKENS.update(tokens)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    deployment_start = deployment_identity(app)
    census_before = census(tokens)

    def key_of(ctx: Mapping[str, Any], operation: str, step: str) -> str:
        return stage3.idempotency_key_for(operation, str(ctx["dataId"]), step)

    rows: list[dict[str, Any]] = []

    def verdict(
        acceptance: str, field: str, actor: str, expected: str, observed: str, ok: bool, detail: str = ""
    ) -> None:
        ok = ok is True
        rows.append(
            {
                "acceptance": acceptance,
                "field": field,
                "actor": actor,
                "expected": expected,
                "observed": observed,
                "pass": ok,
                "detail": detail[:200],
            }
        )

    ctx: dict[str, Any] = {}
    try:
        build_rows = build_slice(tokens, ctx)
        rows.extend(
            r for r in build_rows if r["acceptance"] == "AUTH-U-01" and r["field"] == "joinUnitCampaign (second)"
        )
        rows.append(
            {
                "acceptance": "AUTH-P-01",
                "field": "createOrder (custody sale, Owner)",
                "actor": "morgan",
                "expected": "answer",
                "observed": "answer",
                "pass": True,
                "detail": "the slice's own sale, answered during the build",
            }
        )
        if not ctx.get("membership2"):
            raise AssertionError("the Scout identity owns no second profile: the Blake fixture for AUTH-P cannot exist")
        _authp_probes(tokens, ctx, rows, verdict, key_of)
        record: dict[str, Any] = {
            "lane": "stage6-security/authp",
            "app": app,
            "startedAt": started,
            "deployment": deployment_identity(app),
            "deploymentStart": deployment_start,
            "dataId": ctx["dataId"],
            "rows": rows,
            "notRun": [item for item in RECORD_NOT_RUN_BASE]
            + [
                "the AUTH-P wave-4/5 authorized answers (sale, approval, QR trio granted to a Unit Admin) - "
                "exercised under AUTH-U-01 in the auth lane record; the AUTH-P lane proves the denial half"
            ],
        }
        if not keep:
            record["cleanup"] = authp_teardown(tokens, ctx)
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
            crash_cleanup = authp_teardown(tokens, ctx)
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "authp.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "authp.md", record)
    return record


def _authp_probes(
    tokens: Mapping[str, str],
    ctx: dict[str, Any],
    rows: list[dict[str, Any]],
    verdict: Callable[..., None],
    key_of: Callable[[Mapping[str, Any], str, str], str],
) -> None:
    blake = str(ctx["membership2"]["campaignId"])
    blake_profile = str(ctx["membership2"]["profileId"])
    avery_profile = str(ctx["profileId"])
    unit_campaign = str(ctx["unitCampaignId"])
    event = str(ctx["showAndSellId"])
    slot_two = str(ctx["progress"]["slots"][1]["slotId"])
    products = list(ctx["products"])
    morgan, taylor = tokens["morgan"], tokens["taylor"]

    def allowed(
        field: str, doc: str, args: Mapping[str, Any], actor: str, acceptance: str, detail: str = ""
    ) -> dict[str, Any] | None:
        body = api.gql_raw(tokens[actor], doc, dict(args))
        leaked_codes = _codes(body)
        data = body.get("data") or {}
        ok = not leaked_codes and any(value is not None for value in data.values())
        verdict(
            acceptance,
            field,
            actor,
            "answer",
            leaked_codes[0] if leaked_codes else "answer",
            ok,
            detail or str(next(iter(data.values()), ""))[:80],
        )
        return data if ok else None

    def denied(
        field: str,
        doc: str,
        args: Mapping[str, Any],
        actor: str,
        acceptance: str,
        expected: set[str] = DENIED_UNGRANTED,
    ) -> None:
        body = api.gql_raw(tokens[actor], doc, dict(args))
        codes = _codes(body)
        data = body.get("data")
        leaked = bool(data) and any(value is not None for value in data.values())
        ok = (not leaked) and bool(codes) and all(code in expected for code in codes)
        verdict(
            acceptance,
            field,
            actor,
            "/".join(sorted(expected)),
            ",".join(codes) if codes else ("DATA" if leaked else "NO-CODE"),
            ok,
            json.dumps(body.get("errors") or body.get("data") or {}, default=str)[:190],
        )

    share_riley = api.gql(
        morgan,
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["shareRead"],
        {"input": stage2.share_read_input(avery_profile, os.environ[_EMAIL["riley"]])},
    )["shareProfileDirect"]
    share_taylor = api.gql(
        morgan,
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["shareRead"],
        {
            "input": {
                "profileId": blake_profile,
                "targetAccountEmail": os.environ[API_IDENTITY_ENV[0]],
                "permissions": ["WRITE"],
            }
        },
    )["shareProfileDirect"]
    ctx["shareRiley"] = share_riley
    ctx["shareTaylor"] = share_taylor
    verdict(
        "API-FIX-02",
        "shareProfileDirect READ/WRITE",
        "morgan",
        "answer",
        "answer",
        True,
        f"Riley {share_riley.get('permissions')} on Avery; Taylor {share_taylor.get('permissions')} on Blake",
    )
    api.gql(
        tokens["alex"],
        stage2.STAGE_TWO_DOCUMENTS["issueStockToScout"],
        {
            "input": stage2.issue_input(
                unit_campaign,
                blake,
                blake_profile,
                products[0],
                2,
                idempotency_key=key_of(ctx, "issueStockToScout", "issue-blake"),
            )
        },
    )
    ctx["blakeSignup"] = None
    signed = api.gql(
        taylor,
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event,
                slot_two,
                blake,
                blake_profile,
                idempotency_key=key_of(ctx, "signupScoutForShowAndSellSlot", "signup-blake"),
            )
        },
    )["signupScoutForShowAndSellSlot"]
    ctx["blakeSignup"] = {"slotId": slot_two, "profileId": blake_profile}
    verdict(
        "AUTH-P-05",
        "signupScoutForShowAndSellSlot (Blake)",
        "taylor",
        "answer",
        str(signed.get("status")),
        True,
        "non-owner WRITE places its collaborator's Scout on the board",
    )

    allowed(
        "myScoutCustody(Avery)",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": avery_profile},
        "morgan",
        "AUTH-P-01",
    )
    allowed(
        "myScoutCommitments(Avery)",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": avery_profile, "page": {"limit": 10}},
        "morgan",
        "AUTH-P-01",
    )
    Riley_allowed_data = {}
    Riley_allowed_data["custody"] = allowed(
        "myScoutCustody(Avery)",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": avery_profile},
        "riley",
        "AUTH-P-02",
    )
    Riley_allowed_data["commit"] = allowed(
        "myScoutCommitments(Avery)",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": avery_profile, "page": {"limit": 10}},
        "riley",
        "AUTH-P-02",
    )
    Riley_allowed_data["opp"] = allowed(
        "showAndSellOpportunity(Avery)",
        stage3.STAGE_THREE_DOCUMENTS["showAndSellOpportunity"],
        {"showAndSellId": event, "profileId": avery_profile},
        "riley",
        "AUTH-P-02",
    )
    Riley_allowed_data["ucopp"] = allowed(
        "unitCampaignOpportunities",
        stage3.STAGE_THREE_DOCUMENTS["unitCampaignOpportunities"],
        {"unitCampaignId": unit_campaign, "page": {"limit": 10}},
        "riley",
        "AUTH-P-02",
    )
    taylor_data = {}
    taylor_data["custody"] = allowed(
        "myScoutCustody(Blake)",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": blake_profile},
        "taylor",
        "AUTH-P-05",
    )
    taylor_data["commit"] = allowed(
        "myScoutCommitments(Blake)",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": blake_profile, "page": {"limit": 10}},
        "taylor",
        "AUTH-P-05",
    )
    taylor_data["ics"] = allowed(
        "showAndSellSignupCalendarData(Blake)",
        stage3.STAGE_THREE_DOCUMENTS["showAndSellSignupCalendarData"],
        {"showAndSellId": event, "slotId": slot_two, "profileId": blake_profile},
        "taylor",
        "AUTH-P-05",
    )
    taylor_data["pending"] = allowed(
        "scoutCampaignPendingAllocations(Blake)",
        AUTHP_DOCUMENTS["scoutCampaignPending"],
        {"campaignId": blake},
        "taylor",
        "AUTH-P-05",
    )
    sale = api.gql(
        taylor,
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                blake_profile,
                blake,
                products[0],
                1,
                "Taylor Collaborator Buyer",
                idempotency_key=key_of(ctx, "createOrder", "sale-blake"),
            )
        },
    )["createOrder"]
    ctx["blakeOrder"] = {"orderId": sale["orderId"]}
    verdict("AUTH-P-05", "createOrder (custody sale, non-owner WRITE)", "taylor", "answer", sale["orderId"], True)

    bodies = {
        "Riley custody": Riley_allowed_data["custody"],
        "Riley commitments": Riley_allowed_data["commit"],
        "Riley opportunity": Riley_allowed_data["opp"],
        "Riley opportunities": Riley_allowed_data["ucopp"],
        "Taylor custody": taylor_data["custody"],
        "Taylor commitments": taylor_data["commit"],
        "Taylor calendar data": taylor_data["ics"],
        "Taylor pending": taylor_data["pending"],
    }
    for name, body in bodies.items():
        text = json.dumps(body or {})
        found = [word for word in PARTICIPANT_FORBIDDEN if word in text]
        verdict(
            "AUTH-P-04",
            f"participant-safe shape ({name})",
            "riley/taylor",
            "no administrative fields",
            ",".join(found) if found else "clean",
            not found,
        )
    pending_text = json.dumps(taylor_data["pending"] or {})
    verdict(
        "AUTH-P-04",
        "no other Scout's data in the collaborator's pending view",
        "taylor",
        "Avery's profile id absent",
        "present" if avery_profile in pending_text else "absent",
        avery_profile not in pending_text,
    )

    before = snapshot(tokens["alex"], ctx)
    denied(
        "signupScoutForShowAndSellSlot(Avery)",
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event,
                slot_two,
                blake,
                avery_profile,
                idempotency_key=key_of(ctx, "signupScoutForShowAndSellSlot", "riley-denied"),
            )
        },
        "riley",
        "AUTH-P-02",
    )
    denied(
        "cancelShowAndSellSignup(Avery's row)",
        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
        {
            "input": stage3.cancel_signup_input(
                event,
                str(ctx["progress"]["slots"][0]["slotId"]),
                avery_profile,
                1,
                idempotency_key=key_of(ctx, "cancelShowAndSellSignup", "riley-denied"),
            )
        },
        "riley",
        "AUTH-P-02",
    )
    denied(
        "createOrder(Avery custody)",
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                avery_profile,
                str(ctx["scoutCampaignId"]),
                products[0],
                1,
                "Riley Read-Only",
                idempotency_key=key_of(ctx, "createOrder", "riley-denied"),
            )
        },
        "riley",
        "AUTH-P-02",
    )

    denied(
        "myScoutCustody(Blake id)",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": blake_profile},
        "riley",
        "AUTH-P-03",
    )
    denied(
        "myScoutCommitments(Blake id)",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": blake_profile, "page": {"limit": 10}},
        "riley",
        "AUTH-P-03",
    )
    denied(
        "showAndSellOpportunity(Blake id)",
        stage3.STAGE_THREE_DOCUMENTS["showAndSellOpportunity"],
        {"showAndSellId": event, "profileId": blake_profile},
        "riley",
        "AUTH-P-03",
    )
    denied(
        "scoutCampaignPendingAllocations(Blake id)",
        AUTHP_DOCUMENTS["scoutCampaignPending"],
        {"campaignId": blake},
        "riley",
        "AUTH-P-03",
    )
    denied(
        "signupScoutForShowAndSellSlot(Blake ids)",
        stage3.STAGE_THREE_DOCUMENTS["signupScoutForShowAndSellSlot"],
        {
            "input": stage3.signup_input(
                event,
                str(ctx["progress"]["slots"][1]["slotId"]),
                blake,
                blake_profile,
                idempotency_key=key_of(ctx, "signupScoutForShowAndSellSlot", "riley-substitution"),
            )
        },
        "riley",
        "AUTH-P-03",
    )

    revoked = api.gql(
        morgan,
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["revokeShare"],
        {"input": stage2.revoke_share_input(blake_profile, _token_sub(taylor))},
    )
    verdict(
        "AUTH-P-05",
        "revokeShare (Taylor WRITE)",
        "morgan",
        "answer",
        str(revoked.get("revokeShare")),
        bool(revoked.get("revokeShare")),
    )
    denied(
        "myScoutCustody(Blake) after revocation",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": blake_profile},
        "taylor",
        "AUTH-P-05",
    )
    denied(
        "cancelShowAndSellSignup(Blake's live row) after revocation",
        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
        {
            "input": stage3.cancel_signup_input(
                event,
                slot_two,
                blake_profile,
                1,
                idempotency_key=key_of(ctx, "cancelShowAndSellSignup", "taylor-revoked"),
            )
        },
        "taylor",
        "AUTH-P-05",
    )
    denied(
        "createOrder(Blake) after revocation",
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                blake_profile,
                blake,
                products[0],
                1,
                "Taylor Revoked",
                idempotency_key=key_of(ctx, "createOrder", "taylor-revoked"),
            )
        },
        "taylor",
        "AUTH-P-05",
    )
    api.gql(
        morgan,
        stage2.STAGE_TWO_SUPPORT_DOCUMENTS["shareRead"],
        {"input": stage2.share_read_input(blake_profile, os.environ[API_IDENTITY_ENV[0]])},
    )
    ctx["shareTaylorRead"] = True
    allowed(
        "myScoutCommitments(Blake) at READ",
        stage3.STAGE_THREE_DOCUMENTS["myScoutCommitments"],
        {"profileId": blake_profile, "page": {"limit": 10}},
        "taylor",
        "AUTH-P-05",
        "the appropriate READ-only behaviour survives the WRITE revocation",
    )
    allowed(
        "myScoutCustody(Blake) at READ",
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign, "profileId": blake_profile},
        "taylor",
        "AUTH-P-05",
    )
    denied(
        "createOrder(Blake) at READ",
        stage2.STAGE_TWO_DOCUMENTS["createOrder"],
        {
            "input": stage2.custody_sale_input(
                blake_profile,
                blake,
                products[0],
                1,
                "Taylor Read-Only",
                idempotency_key=key_of(ctx, "createOrder", "taylor-read"),
            )
        },
        "taylor",
        "AUTH-P-05",
    )
    rows.append(_invariant_row("AUTH-P-02 denial sequence", before, snapshot(tokens["alex"], ctx)))
    target_start = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=2)
    target_end = target_start + dt.timedelta(minutes=2)
    target_created = api.gql(
        tokens["alex"],
        stage3.STAGE_THREE_DOCUMENTS["createShowAndSell"],
        {
            "input": stage3.create_event_input(
                unit_campaign,
                f"AUTH-P sale target {ctx['dataId']}",
                target_start.isoformat(),
                target_end.isoformat(),
                idempotency_key=key_of(ctx, "createShowAndSell", "authp-target"),
            )
        },
    )["createShowAndSell"]
    target_event = str(target_created["showAndSellId"])
    ctx["authpWave"] = {
        "showAndSellId": target_event,
        "startAt": target_start.isoformat(),
        "endAt": target_end.isoformat(),
    }
    api.gql(
        tokens["alex"],
        stage3.STAGE_THREE_DOCUMENTS["assignShowAndSellInventory"],
        {
            "input": stage3.assign_inventory_input(
                target_event,
                [(product, 2) for product in products],
                _event_version(tokens["alex"], target_event),
                idempotency_key=key_of(ctx, "assignShowAndSellInventory", "authp-target"),
            )
        },
    )
    _wait_until(target_start + dt.timedelta(seconds=40), cap=300.0)
    target_sale = api.gql(
        tokens["alex"],
        RACE_DOCUMENTS["createShowAndSellSale"],
        {
            "input": _sale_input(
                target_event,
                dt.datetime.now(dt.timezone.utc).isoformat(),
                products[0],
                1,
                "AUTH-P denial target sale",
                _event_version(tokens["alex"], target_event),
                key_of(ctx, "createShowAndSellSale", "authp-deny-target"),
            )
        },
    )["createShowAndSellSale"]
    target_sale_id = str((target_sale.get("sale") or {}).get("saleId") or "")
    target_sale_revision = int((target_sale.get("sale") or {}).get("revision") or 1)
    ctx.setdefault("authpReal", {})["saleId"] = target_sale_id
    before = snapshot(tokens["alex"], ctx)
    wave_sale_input = {
        "input": _sale_input(
            target_event,
            dt.datetime.now(dt.timezone.utc).isoformat(),
            products[0],
            1,
            "AUTH-P wave 4/5 probe",
            _event_version(tokens["alex"], target_event),
            key_of(ctx, "createShowAndSellSale", "authp-denied"),
        )
    }
    for actor in ("morgan", "riley", "taylor"):
        denied(
            "createShowAndSellSale",
            RACE_DOCUMENTS["createShowAndSellSale"],
            wave_sale_input,
            actor,
            "AUTH-P-03",
        )
    denied(
        "voidShowAndSellSale (real sale, current revision, on its own event)",
        DOCUMENTS["voidShowAndSellSale"],
        {
            "input": {
                "showAndSellId": target_event,
                "saleId": target_sale_id,
                "saleVersion": {"expectedVersion": target_sale_revision},
                "version": {"expectedVersion": _event_version(tokens["alex"], target_event)},
                "reason": "AUTH-P denial probe",
                "idempotency": {"idempotencyKey": key_of(ctx, "voidShowAndSellSale", "authp-denied")},
            }
        },
        "taylor",
        "AUTH-P-03",
    )
    for actor in ("riley", "taylor"):
        denied(
            "correctShowAndSellSale",
            DOCUMENTS["correctShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": target_event,
                    "saleId": target_sale_id,
                    "saleVersion": {"expectedVersion": target_sale_revision},
                    "version": {"expectedVersion": _event_version(tokens["alex"], target_event)},
                    "buyerName": f"AUTH-P corrected {actor}",
                    "lineItems": [{"productId": str(products[0]), "immediateQty": 1, "weOweQty": 0}],
                    "paymentMethodCode": "CASH",
                    "reason": "AUTH-P denial probe",
                    "idempotency": {"idempotencyKey": key_of(ctx, "correctShowAndSellSale", f"authp-denied-{actor}")},
                }
            },
            actor,
            "AUTH-P-03",
        )
        denied(
            "voidShowAndSellSale",
            DOCUMENTS["voidShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": target_event,
                    "saleId": target_sale_id,
                    "saleVersion": {"expectedVersion": target_sale_revision},
                    "version": {"expectedVersion": _event_version(tokens["alex"], target_event)},
                    "reason": "AUTH-P denial probe",
                    "idempotency": {"idempotencyKey": key_of(ctx, "voidShowAndSellSale", f"authp-denied-{actor}")},
                }
            },
            actor,
            "AUTH-P-03",
        )
    denied(
        "finalizeShowAndSell",
        RACE_DOCUMENTS["finalizeShowAndSell"],
        {
            "input": _finalize_input(
                event, [], 0, _event_version(tokens["alex"], event), key_of(ctx, "finalizeShowAndSell", "authp-denied")
            )
        },
        "morgan",
        "AUTH-P-03",
    )
    denied(
        "reopenShowAndSell",
        RACE_DOCUMENTS["reopenShowAndSell"],
        {
            "input": {
                "showAndSellId": event,
                "reason": "AUTH-P denial probe",
                "version": {"expectedVersion": _event_version(tokens["alex"], event)},
                "idempotency": {"idempotencyKey": key_of(ctx, "reopenShowAndSell", "authp-denied")},
            }
        },
        "riley",
        "AUTH-P-03",
    )
    qr_trio = (
        (
            "requestUnitPaymentMethodQrUpload",
            DOCUMENTS["requestUnitPaymentMethodQrUpload"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": str(ctx["paymentMethodId"]),
                    "contentType": "image/png",
                    "sha256": "0" * 64,
                    "idempotency": {"idempotencyKey": key_of(ctx, "requestUnitPaymentMethodQrUpload", "authp-denied")},
                }
            },
        ),
        (
            "confirmUnitPaymentMethodQrUpload",
            DOCUMENTS["confirmUnitPaymentMethodQrUpload"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": str(ctx["paymentMethodId"]),
                    "s3Key": f"unit-payment-qr/{ctx['unitId']}/stage6-does-not-exist",
                    "version": {"expectedVersion": 1},
                    "idempotency": {"idempotencyKey": key_of(ctx, "confirmUnitPaymentMethodQrUpload", "authp-denied")},
                }
            },
        ),
        (
            "deleteUnitPaymentMethodQrCode",
            DOCUMENTS["deleteUnitPaymentMethodQrCode"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": str(ctx["paymentMethodId"]),
                    "version": {"expectedVersion": 1},
                    "idempotency": {"idempotencyKey": key_of(ctx, "deleteUnitPaymentMethodQrCode", "authp-denied")},
                }
            },
        ),
    )
    for field_name, doc, args in qr_trio:
        for actor in ("riley", "taylor"):
            denied(field_name, doc, args, actor, "AUTH-P-03")
    for field_name, doc, args in (
        (
            "showAndSellSales",
            DOCUMENTS["showAndSellSales"],
            {"showAndSellId": event, "page": {"limit": 20}},
        ),
        (
            "showAndSellFinalizationPreview",
            DOCUMENTS["showAndSellFinalizationPreview"],
            {"showAndSellId": event},
        ),
    ):
        denied(field_name, doc, args, "riley", "AUTH-P-03")
    rows.append(_invariant_row("AUTH-P denial sequence", before, snapshot(tokens["alex"], ctx)))


_EMAIL = {"riley": "TEST_QA_SHOW_SELL_OUTSIDE_EMAIL"}


def authp_teardown(tokens: Mapping[str, str], ctx: Mapping[str, Any]) -> dict[str, Any]:
    from tests.e2e import show_sell_signup_lane as lane3

    census = residue_census(tokens, ctx)
    data_id = str(ctx["dataId"])
    cleanup: list[dict[str, str]] = []
    target = ctx.get("authpWave") or {}
    target_sale_id = str((ctx.get("authpReal") or {}).get("saleId") or "")
    if target.get("showAndSellId"):
        target_event = str(target["showAndSellId"])

        def _close_authp_target_board() -> str:
            if target_sale_id:
                sale_rows = api.gql(
                    tokens["alex"],
                    DOCUMENTS["showAndSellSales"],
                    {"showAndSellId": target_event, "page": {"limit": 20}},
                )["showAndSellSales"]["items"]
                sale_row = next((r for r in sale_rows if str(r.get("saleId")) == target_sale_id), None)
                if sale_row is not None and str(sale_row.get("status")) != "VOIDED":
                    api.gql(
                        tokens["alex"],
                        DOCUMENTS["voidShowAndSellSale"],
                        {
                            "input": {
                                "showAndSellId": target_event,
                                "saleId": target_sale_id,
                                "saleVersion": {"expectedVersion": int(sale_row.get("revision") or 1)},
                                "version": {"expectedVersion": _event_version(tokens["alex"], target_event)},
                                "reason": "AUTH-P lane teardown: the denial target is not slice history",
                                "idempotency": {
                                    "idempotencyKey": stage3.idempotency_key_for(
                                        "voidShowAndSellSale", data_id, "authp-target-void"
                                    )
                                },
                            }
                        },
                    )
            end_at = dt.datetime.fromisoformat(str(target["endAt"]))
            _wait_until(end_at + dt.timedelta(seconds=30), cap=900.0)
            return _close_event_step(tokens["alex"], target_event, data_id, "authp-target-close")

        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 void the AUTH-P denial-target sale and close its board", _close_authp_target_board
            )
        )
    blake = str((ctx.get("membership2") or {}).get("campaignId") or "")
    blake_profile = str((ctx.get("membership2") or {}).get("profileId") or "")
    if ctx.get("blakeSignup") and ctx.get("showAndSellId"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 cancel the collaborator signup",
                lambda: (
                    api.gql(
                        tokens["morgan"],
                        stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                        {
                            "input": stage3.cancel_signup_input(
                                str(ctx["showAndSellId"]),
                                str(ctx["blakeSignup"]["slotId"]),
                                blake_profile,
                                1,
                                idempotency_key=stage3.idempotency_key_for(
                                    "cancelShowAndSellSignup", data_id, "cancel-blake"
                                ),
                            )
                        },
                    )
                    and "cancelled"
                ),
            )
        )
    if ctx.get("blakeOrder"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 verify deleteOrder refuses the collaborator Order",
                lambda: _assert_delete_order_refused(tokens["morgan"], str(ctx["blakeOrder"]["orderId"])),
            )
        )
    if blake and blake_profile and ctx.get("unitCampaignId"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 return the collaborator's remaining custody",
                lambda: _return_scout_custody(
                    tokens["alex"],
                    str(ctx["unitCampaignId"]),
                    blake,
                    blake_profile,
                    stage3.idempotency_key_for("returnStockFromScout", data_id, "return-blake"),
                ),
            )
        )
    for acceptance, profile_id, account in (
        ("6.3.2 revoke the Taylor shares", blake_profile, _token_sub(tokens["taylor"])),
        ("6.3.2 revoke the Riley share", str(ctx.get("profileId") or ""), _token_sub(tokens["riley"])),
    ):

        def _revoke_share_tolerating_absent(profile_id: str, account: str) -> str:
            try:
                api.gql(
                    tokens["morgan"],
                    stage2.STAGE_TWO_SUPPORT_DOCUMENTS["revokeShare"],
                    {"input": stage2.revoke_share_input(profile_id, account)},
                )
            except api.GraphQLError:
                return "share already absent"
            return "revoked"

        cleanup.append(
            stage3.run_cleanup_step(
                acceptance,
                lambda profile_id=profile_id, account=account: _revoke_share_tolerating_absent(profile_id, account),
            )
        )
    if blake:

        def _remove_blake_membership() -> str:
            roster = api.gql(
                tokens["alex"],
                stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"],
                {"unitCampaignId": str(ctx["unitCampaignId"])},
            )["unitCampaignRoster"]["items"]
            row = next((r for r in roster if str(r.get("campaignId")) == blake), None)
            if row is None or str(row.get("status")) == "REMOVED":
                return "second roster join already removed"
            api.gql(
                tokens["alex"],
                DOCUMENTS["removeUnitCampaignMembership"],
                {
                    "input": stage2.remove_membership_input(
                        str(ctx["unitCampaignId"]),
                        blake,
                        int(row.get("version") or 1),
                        int(row.get("guardVersion") or 1),
                        idempotency_key=stage3.idempotency_key_for(
                            "removeUnitCampaignMembership", data_id, "remove-second"
                        ),
                    )
                },
            )
            return "removed"

        cleanup.append(stage3.run_cleanup_step("6.3.2 remove the second roster join", _remove_blake_membership))
    if blake:
        if ctx.get("blakeOrder"):
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.3.2 verify deleteCampaign refuses the second Scout Campaign while collaborator Order stands",
                    lambda: _assert_delete_campaign_refused(tokens["morgan"], blake),
                )
            )
        else:
            cleanup.append(
                stage3.run_cleanup_step(
                    "6.3.2 delete the second Scout Campaign",
                    lambda: (
                        api.gql(
                            tokens["morgan"],
                            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["deleteCampaign"],
                            {"campaignId": blake},
                        )
                        and "deleted"
                    ),
                )
            )
    has_retained_main_order = bool(ctx.get("orderCreated") or (ctx.get("order") or {}).get("orderId"))
    cleanup.extend(
        _run_lane_teardown_deferring_campaign_delete(
            lane3,
            tokens["alex"],
            tokens["morgan"],
            ctx["lane"],
            ctx.get("progress") or {},
            has_retained_order=has_retained_main_order,
        )
    )
    blake_order_tokens = [f"order={ctx['blakeOrder']['orderId']}"] if ctx.get("blakeOrder") else []
    tokens_for_sweep = (
        sweep_tokens(ctx["lane"], ctx.get("progress") or {})
        + extra_sweep_tokens(ctx, tokens)
        + blake_order_tokens
        + [
            f"idem={stage3.idempotency_key_for(op, data_id, step)}"
            for op, step in (
                ("issueStockToScout", "issue-blake"),
                ("returnStockFromScout", "return-blake"),
                ("signupScoutForShowAndSellSlot", "signup-blake"),
                ("cancelShowAndSellSignup", "cancel-blake"),
                ("createOrder", "sale-blake"),
            )
        ]
        + ([f"campaign={blake.split('#', 1)[-1]}"] if blake else [])
    )
    code, blocked, lines = stage2.fixture_sweep(tokens_for_sweep)
    classes = lane3.classify_sweep(lines)
    if blake and ctx.get("blakeOrder"):
        cleanup.append(
            stage3.run_cleanup_step(
                "6.3.2 delete the second Scout Campaign after collaborator Order sweep",
                lambda: lane3._remove_scout_campaign(tokens["morgan"], {**ctx["lane"], "scoutCampaignId": blake}),
            )
        )
    if has_retained_main_order and ctx["lane"].get("scoutCampaignId"):
        cleanup.append(
            stage3.run_cleanup_step(
                "§3.7.7 delete the lane's Scout Campaign after order sweep",
                lambda: lane3._remove_scout_campaign(tokens["morgan"], ctx["lane"]),
            )
        )
    return {
        "exitCode": code,
        "rows": cleanup,
        "classes": classes,
        "unproven": _sweep_gate(classes, blocked, code, census, cleanup)["unproven"],
        "verdict": _sweep_gate(classes, blocked, code, census, cleanup)["verdict"],
    }
