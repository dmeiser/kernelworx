"""Authentication / authorization lane of the Show & Sell security walk."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tests.e2e.show_sell_run_manifest import capture_deployed_app_config
from tests.e2e.show_sell_security_core import (
    _TOKENS,
    DOCUMENTS,
    PERSONA_IDS,
    RACE_DOCUMENTS,
    RECORD_NOT_RUN_BASE,
    _close_event_step,
    _invariant_row,
    _key,
    _release_signups_direct,
    _sale_input,
    _wait_board_state,
    _wait_until,
    api_key_from_bundle,
    build_probe_specs,
    build_slice,
    census,
    deployment_identity,
    post_teardown_read_back,
    run_probe,
    snapshot,
    teardown_and_sweep,
    unit_version_of,
    write_markdown,
)
from tests.e2e.show_sell_signup_lane import (
    _event_version,
)
from tests.e2e.show_sell_signup_lane import sign_in as lane_sign_in
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_signup_support as stage3
from tests.e2e.utils.show_sell_canary import census_differences


def run_auth_lane(app: str, evidence: Path, keep: bool) -> dict[str, Any]:
    os.environ.setdefault("TEST_QA_SHOW_SELL_BASE_URL", app)
    if not os.environ.get("TEST_USER_POOL_CLIENT_ID", "").strip():
        captured = capture_deployed_app_config(app)
        os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    tokens = {persona: lane_sign_in(fixture) for persona, fixture in PERSONA_IDS.items()}
    _TOKENS.update(tokens)
    api_key = api_key_from_bundle(app)
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    deployment_start = deployment_identity(app)
    census_before = census(tokens)
    ctx: dict[str, Any] = {}
    try:
        ctx["build_wave"] = True
        rows = build_slice(tokens, ctx)
    except Exception:
        try:
            print("[stage6-security] crash path: release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = teardown_and_sweep(tokens, ctx)
            for row in crash_cleanup.get("rows") or []:
                print(
                    f"[stage6-security] crash cleanup {row.get('result')}: {row.get('acceptance')} {row.get('summary')[:120]}"
                )
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:  # the stop is still the original one
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise
    rows.append(
        {
            "acceptance": "AUTH-C-01",
            "field": "(api key discovered in the deployed bundle)",
            "actor": "api_key",
            "expected": "present",
            "observed": "present",
            "pass": True,
            "detail": "the public key the frontend bundle carries, read back as the AUTH-C caller",
        }
    )

    try:
        alex = tokens["alex"]
        data_id = str(ctx["dataId"])
        event = str(ctx["progress"]["wave"]["showAndSellId"])
        products = list(ctx["products"])
        pm_id = str(ctx["paymentMethodId"])
        _wait_until(
            dt.datetime.fromisoformat(str(ctx["progress"]["wave"]["startAt"])).replace(tzinfo=dt.timezone.utc)
            + dt.timedelta(seconds=30),
            cap=14400.0,
        )
        alex = _wait_board_state(alex, event, ("ACTIVE",), horizon=300.0, persona="alex", tokens=tokens)

        def auth_row(acceptance: str, field: str, actor: str, observed: str, passed: bool, detail: str = "") -> None:
            rows.append(
                {
                    "acceptance": acceptance,
                    "field": field,
                    "actor": actor,
                    "expected": "answer",
                    "observed": observed,
                    "pass": passed,
                    "detail": detail[:400],
                }
            )

        sale_body = api.gql(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": _sale_input(
                    event,
                    dt.datetime.now(dt.timezone.utc).isoformat(),
                    str(ctx["products"][0]),
                    1,
                    "Wave 4/5 authorized probe",
                    _event_version(alex, event),
                    stage3.idempotency_key_for("createShowAndSellSale", data_id, "wave45-authorized"),
                )
            },
        )["createShowAndSellSale"]
        ctx["laneSale"] = {
            "saleId": str(sale_body["sale"]["saleId"]),
            "revision": int(sale_body["sale"].get("revision") or 1),
        }
        auth_row(
            "AUTH-U-01",
            "createShowAndSellSale (authorized)",
            "alex",
            "answer",
            str(sale_body["sale"]["status"]) == "ACTIVE" and int(sale_body["sale"]["totalCents"]) > 0,
            f"saleId {ctx['laneSale']['saleId']} totalCents {sale_body['sale']['totalCents']} status {sale_body['sale']['status']}",
        )

        corrected = api.gql(
            alex,
            DOCUMENTS["correctShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event,
                    "saleId": ctx["laneSale"]["saleId"],
                    "saleVersion": {"expectedVersion": int(ctx["laneSale"]["revision"])},
                    "version": {"expectedVersion": _event_version(alex, event)},
                    "buyerName": "Wave 4/5 corrected buyer",
                    "lineItems": [{"productId": str(products[0]), "immediateQty": 1, "weOweQty": 0}],
                    "paymentMethodCode": "CASH",
                    "reason": "WORK-190 auth lane: authorized correction surface on the lane's own sale",
                    **_key(stage3.idempotency_key_for("correctShowAndSellSale", data_id, "wave45-authorized")),
                }
            },
        )["correctShowAndSellSale"]
        auth_row(
            "AUTH-U-01",
            "correctShowAndSellSale (authorized)",
            "alex",
            "answer",
            str(corrected.get("sale", corrected).get("status") or "ACTIVE") == "ACTIVE",
            f"saleId {ctx['laneSale']['saleId']} corrected buyer",
        )
        weowe_sale = api.gql(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event,
                    "saleAt": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "buyerName": "Wave 4/5 We Owe buyer",
                    "lineItems": [{"productId": str(products[1]), "immediateQty": 0, "weOweQty": 1}],
                    "paymentMethodCode": "CASH",
                    "version": {"expectedVersion": _event_version(alex, event)},
                    "idempotency": {
                        "idempotencyKey": stage3.idempotency_key_for("createShowAndSellSale", data_id, "wave45-weowe")
                    },
                }
            },
        )["createShowAndSellSale"]
        voided_sale = api.gql(
            alex,
            RACE_DOCUMENTS["createShowAndSellSale"],
            {
                "input": _sale_input(
                    event,
                    dt.datetime.now(dt.timezone.utc).isoformat(),
                    str(products[0]),
                    1,
                    "Wave 4/5 to be voided",
                    _event_version(alex, event),
                    stage3.idempotency_key_for("createShowAndSellSale", data_id, "wave45-void"),
                )
            },
        )["createShowAndSellSale"]
        voided = api.gql(
            alex,
            DOCUMENTS["voidShowAndSellSale"],
            {
                "input": {
                    "showAndSellId": event,
                    "saleId": str(voided_sale["sale"]["saleId"]),
                    "saleVersion": {"expectedVersion": int(voided_sale["sale"].get("revision") or 1)},
                    "version": {"expectedVersion": _event_version(alex, event)},
                    "reason": "WORK-190 auth lane: authorized void surface on the lane's own sale",
                    **_key(stage3.idempotency_key_for("voidShowAndSellSale", data_id, "wave45-authorized")),
                }
            },
        )["voidShowAndSellSale"]
        auth_row(
            "AUTH-U-01",
            "voidShowAndSellSale (authorized)",
            "alex",
            "answer",
            str(voided.get("sale", voided).get("status") or "").upper() in ("VOIDED", "CANCELLED"),
            f"saleId {voided_sale['sale']['saleId']} status {voided.get('sale', voided).get('status')}",
        )
        ctx["waveReal"] = {
            "saleId": ctx["laneSale"]["saleId"],
            "weOweSaleId": str(weowe_sale["sale"]["saleId"]),
        }

        tiny_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        digest = hashlib.sha256(tiny_png).hexdigest()
        upload = api.gql(
            alex,
            DOCUMENTS["requestUnitPaymentMethodQrUpload"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": pm_id,
                    "contentType": "image/png",
                    "sha256": digest,
                    "idempotency": {
                        "idempotencyKey": stage3.idempotency_key_for(
                            "requestUnitPaymentMethodQrUpload", data_id, "wave45-authorized"
                        )
                    },
                }
            },
        )["requestUnitPaymentMethodQrUpload"]
        boundary = "stage6wave45"
        upload_fields = (
            json.loads(upload["fields"]) if isinstance(upload.get("fields"), str) else dict(upload.get("fields") or {})
        )
        parts = [
            b"--"
            + boundary.encode()
            + b'\r\nContent-Disposition: form-data; name="'
            + name.encode()
            + b'"\r\n\r\n'
            + str(value).encode()
            + b"\r\n"
            for name, value in upload_fields.items()
        ]
        parts.append(
            b"--"
            + boundary.encode()
            + b'\r\nContent-Disposition: form-data; name="file"\r\nContent-Type: image/png\r\n\r\n'
            + tiny_png
            + b"\r\n"
        )
        parts.append(b"--" + boundary.encode() + b"--\r\n")
        form = b"".join(parts)
        upload_request = urllib.request.Request(
            upload["uploadUrl"],
            data=form,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(upload_request, timeout=60) as put_response:
            put_status = put_response.status
        pm_version = next(
            int(row["version"])
            for row in api.gql(
                alex, DOCUMENTS["unitPaymentMethods"], {"unitId": str(ctx["unitId"]), "includeInactive": True}
            )["unitPaymentMethods"]
            if str(row["paymentMethodId"]) == pm_id
        )
        confirmed = api.gql(
            alex,
            DOCUMENTS["confirmUnitPaymentMethodQrUpload"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": pm_id,
                    "s3Key": upload["s3Key"],
                    "version": {"expectedVersion": pm_version},
                    "idempotency": {
                        "idempotencyKey": stage3.idempotency_key_for(
                            "confirmUnitPaymentMethodQrUpload", data_id, "wave45-authorized"
                        )
                    },
                }
            },
        )["confirmUnitPaymentMethodQrUpload"]
        qr_read = api.gql(
            alex, DOCUMENTS["unitPaymentMethodQrDownloadUrl"], {"unitId": str(ctx["unitId"]), "paymentMethodId": pm_id}
        )["unitPaymentMethodQrDownloadUrl"]
        auth_row(
            "AUTH-U-01",
            "requestUnitPaymentMethodQrUpload/confirmUnitPaymentMethodQrUpload/unitPaymentMethodQrDownloadUrl (authorized round trip)",
            "alex",
            "answer",
            200 <= put_status < 300 and bool(confirmed.get("qrCodeS3Key")) and bool(qr_read.get("downloadUrl")),
            f"put HTTP {put_status}; s3Key {upload['s3Key'][:60]}; downloadUrl present {bool(qr_read.get('downloadUrl'))}",
        )
        deleted = api.gql(
            alex,
            DOCUMENTS["deleteUnitPaymentMethodQrCode"],
            {
                "input": {
                    "unitId": str(ctx["unitId"]),
                    "paymentMethodId": pm_id,
                    "version": {"expectedVersion": int(confirmed["version"])},
                    "idempotency": {
                        "idempotencyKey": stage3.idempotency_key_for(
                            "deleteUnitPaymentMethodQrCode", data_id, "wave45-authorized"
                        )
                    },
                }
            },
        )["deleteUnitPaymentMethodQrCode"]
        auth_row(
            "AUTH-U-01",
            "deleteUnitPaymentMethodQrCode (authorized)",
            "alex",
            "answer",
            not deleted.get("qrCodeS3Key"),
            "qrCodeS3Key null after delete",
        )
        qr_s3_status: int | None = None
        try:
            with urllib.request.urlopen(qr_read["downloadUrl"], timeout=30) as still_there:
                qr_s3_status = int(still_there.status)
        except urllib.error.HTTPError as exc:
            qr_s3_status = int(exc.code)
        except OSError, ValueError:
            qr_s3_status = None
        rows[-1]["qrWitness"] = {
            "s3Key": str(confirmed["qrCodeS3Key"]),
            "statusAfterDelete": qr_s3_status,
            "absentVerified": qr_s3_status == 404,
        }

        signup_row = next(
            row
            for row in api.gql(
                alex,
                stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
                {"showAndSellId": event, "page": {"limit": 10}},
            )["showAndSellSignups"]["items"]
            if str(row.get("status")) == "ACTIVE"
        )
        work = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["confirmShowAndSellWork"],
            {
                "input": stage3.confirm_work_input(
                    event,
                    _event_version(alex, event),
                    [(str(signup_row["slotId"]), str(signup_row["profileId"]), 18)],
                    idempotency_key=stage3.idempotency_key_for("confirmShowAndSellWork", data_id, "wave45-authorized"),
                )
            },
        )["confirmShowAndSellWork"]
        auth_row(
            "AUTH-U-01",
            "confirmShowAndSellWork (authorized, open lane event)",
            "alex",
            "answer",
            True,
            str(work)[:200],
        )
        preview = api.gql(alex, DOCUMENTS["showAndSellFinalizationPreview"], {"showAndSellId": event})[
            "showAndSellFinalizationPreview"
        ]
        rounding = api.gql(
            alex,
            DOCUMENTS["updateShowAndSellRoundingDraft"],
            {
                "input": {
                    "showAndSellId": event,
                    "assignments": [
                        {"profileId": str(signup_row["profileId"]), "cents": int(preview.get("unassignedCents") or 0)}
                    ],
                    "version": {"expectedVersion": _event_version(alex, event)},
                    **_key(stage3.idempotency_key_for("updateShowAndSellRoundingDraft", data_id, "wave45-authorized")),
                }
            },
        )["updateShowAndSellRoundingDraft"]
        auth_row(
            "AUTH-U-01",
            "updateShowAndSellRoundingDraft (authorized)",
            "alex",
            "answer",
            True,
            f"unassignedCents {preview.get('unassignedCents')} drafted: {str(rounding)[:120]}",
        )

        _wait_until(
            dt.datetime.fromisoformat(str(ctx["progress"]["wave"]["endAt"])).replace(tzinfo=dt.timezone.utc)
            + dt.timedelta(seconds=45),
            cap=3600.0,
        )
        for persona, fixture in PERSONA_IDS.items():
            tokens[persona] = lane_sign_in(fixture)
        _TOKENS.update(tokens)
        alex = tokens["alex"]
        alex = _wait_board_state(alex, event, ("ENDED",), horizon=600.0, persona="alex", tokens=tokens)
        close_once = _close_event_step(alex, event, data_id, "wave45")
        auth_row(
            "AUTH-U-01",
            "finalizeShowAndSell (authorized)",
            "alex",
            close_once,
            close_once.startswith("finalized"),
            close_once,
        )
        obligations = api.gql(
            alex,
            DOCUMENTS["weOweObligations"],
            {"unitCampaignId": str(ctx["unitCampaignId"]), "showAndSellId": event, "page": {"limit": 10}},
        )["weOweObligations"]["items"]
        obligation = obligations[0] if obligations else {}
        ctx.setdefault("waveReal", {})["weOweId"] = str(obligation.get("weOweId") or "")
        reserved = api.gql(
            alex,
            DOCUMENTS["setWeOweReservation"],
            {
                "input": {
                    "weOweId": str(obligation.get("weOweId") or "WEOWE#none"),
                    "targetReservedQty": 1,
                    "version": {"expectedVersion": int(obligation.get("version") or 1)},
                    **_key(stage3.idempotency_key_for("setWeOweReservation", data_id, "wave45-authorized")),
                }
            },
        )["setWeOweReservation"]
        reserved_obligation = reserved.get("obligation") or {}
        auth_row(
            "AUTH-U-01",
            "setWeOweReservation (authorized, obligation minted by the lane's own finalize)",
            "alex",
            "answer",
            int(reserved_obligation.get("reservedQty") or 0) == 1
            and int(reserved_obligation.get("version") or 0) > int(obligation.get("version") or 0),
            "weOweId "
            f"{obligation.get('weOweId')} reservedQty {reserved_obligation.get('reservedQty')} "
            f"uncoveredQty {reserved_obligation.get('uncoveredQty')} "
            f"version {obligation.get('version')}->{reserved_obligation.get('version')}",
        )
        fulfilled = api.gql(
            alex,
            DOCUMENTS["fulfillWeOwe"],
            {
                "input": {
                    "weOweId": str(obligation.get("weOweId") or "WEOWE#none"),
                    "quantity": 1,
                    "source": "KERNEL_STOCK",
                    "version": {
                        "expectedVersion": int(
                            (reserved.get("obligation") or {}).get("version") or obligation.get("version") or 1
                        )
                    },
                    **_key(stage3.idempotency_key_for("fulfillWeOwe", data_id, "wave45-authorized")),
                }
            },
        )["fulfillWeOwe"]
        fulfilled_obligation = fulfilled.get("obligation") or {}
        auth_row(
            "AUTH-U-01",
            "fulfillWeOwe (authorized, KERNEL_STOCK against the lane's own obligation)",
            "alex",
            "answer",
            int(fulfilled_obligation.get("fulfilledQty") or 0) >= int(obligation.get("fulfilledQty") or 0) + 1
            and int(fulfilled_obligation.get("version") or 0) > int(reserved_obligation.get("version") or 0),
            "weOweId "
            f"{obligation.get('weOweId')} fulfilledQty {obligation.get('fulfilledQty')}->"
            f"{fulfilled_obligation.get('fulfilledQty')} remainingQty {fulfilled_obligation.get('remainingQty')} "
            f"version {reserved_obligation.get('version')}->{fulfilled_obligation.get('version')}",
        )
        reopened = api.gql(
            alex,
            RACE_DOCUMENTS["reopenShowAndSell"],
            {
                "input": {
                    "showAndSellId": event,
                    "reason": "WORK-190 auth lane: wave-4/5 approval is fixture material, not a live approval",
                    "version": {"expectedVersion": _event_version(alex, event)},
                    **_key(stage3.idempotency_key_for("reopenShowAndSell", data_id, "wave45-reopen")),
                }
            },
        )["reopenShowAndSell"]
        auth_row(
            "AUTH-U-01",
            "reopenShowAndSell (authorized)",
            "alex",
            "answer",
            str(reopened["event"]["status"]) == "REOPENED",
            f"status {reopened['event']['status']}",
        )
        specs = build_probe_specs(ctx)
        window_a_fields = {
            "createShowAndSellSale",
            "correctShowAndSellSale",
            "voidShowAndSellSale",
            "updateShowAndSellRoundingDraft",
            "finalizeShowAndSell",
            "confirmShowAndSellWork",
        }
        window_a = [spec for spec in specs if str(spec.get("field")) in window_a_fields]
        before_a1 = snapshot(tokens["alex"], ctx)
        for actor in ("riley", "cross", "anon", "api_key"):
            for spec in window_a:
                if spec.get("only") is not None and actor not in spec["only"]:
                    continue
                if actor == "cross" and spec.get("cross") is None:
                    continue
                rows.append(run_probe(spec, actor, tokens, api_key))
        rows.append(_invariant_row("phase A1 (reopen-window denials)", before_a1, snapshot(tokens["alex"], ctx)))
        close_twice = _close_event_step(alex, event, data_id, "wave45-reapprove")
        auth_row(
            "AUTH-U-01",
            "finalizeShowAndSell (authorized re-approval of the reopened event)",
            "alex",
            close_twice,
            close_twice.startswith("finalized") or close_twice.startswith("already"),
            close_twice,
        )

        ladder_signup_now = next(
            row
            for row in api.gql(
                alex,
                stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"],
                {"showAndSellId": str(ctx["showAndSellId"]), "page": {"limit": 10}},
            )["showAndSellSignups"]["items"]
            if str(row.get("status")) == "ACTIVE"
        )
        cancelled_signup = api.gql(
            alex,
            stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
            {
                "input": stage3.cancel_signup_input(
                    str(ctx["showAndSellId"]),
                    str(ladder_signup_now["slotId"]),
                    str(ladder_signup_now["profileId"]),
                    int(ladder_signup_now["version"]),
                    idempotency_key=stage3.idempotency_key_for("cancelShowAndSellSignup", data_id, "ladder-release"),
                )
            },
        )["cancelShowAndSellSignup"]
        auth_row(
            "AUTH-U-01",
            "cancelShowAndSellSignup (authorized, Kernel release on the pre-start ladder board)",
            "alex",
            "answer",
            str(cancelled_signup.get("status") or "") in ("CANCELLED", "cancelled"),
            f"status {cancelled_signup.get('status')}",
        )

        before_a = snapshot(tokens["alex"], ctx)
        for actor in ("riley", "cross", "anon", "api_key"):
            for spec in specs:
                if str(spec.get("field")) in window_a_fields:
                    continue
                if spec.get("only") is not None and actor not in spec["only"]:
                    continue
                if actor == "cross" and spec.get("cross") is None:
                    continue
                rows.append(run_probe(spec, actor, tokens, api_key))
        rows.append(
            _invariant_row("phase A (riley/cross/anon/API-key denials)", before_a, snapshot(tokens["alex"], ctx))
        )

        revocation = api.gql(
            tokens["alex"],
            DOCUMENTS["revokeUnitAccessGrant"],
            {
                "input": {
                    "unitId": ctx["unitId"],
                    "accountId": str(ctx["caseyAccountId"]),
                    "version": {"expectedVersion": unit_version_of(tokens["alex"], ctx["unitId"])},
                    **_key(stage3.idempotency_key_for("revokeUnitAccessGrant", ctx["dataId"], "casey")),
                }
            },
        )["revokeUnitAccessGrant"]
        rows.append(
            {
                "acceptance": "AUTH-U-01",
                "field": "revokeUnitAccessGrant",
                "actor": "alex",
                "expected": "answer",
                "observed": "answer",
                "pass": True,
                "detail": f"adminCount {revocation['adminCount']} after revoking the second grant",
            }
        )
        before_c = snapshot(tokens["alex"], ctx)
        for spec in specs:
            if str(spec.get("field")) in window_a_fields:
                continue
            if spec.get("only") is not None and "casey" not in spec["only"]:
                continue
            rows.append(run_probe(spec, "casey", tokens, api_key))
        rows.append(_invariant_row("phase B (revoked-grant Casey denials)", before_c, snapshot(tokens["alex"], ctx)))
        api.gql(
            tokens["alex"],
            RACE_DOCUMENTS["reopenShowAndSell"],
            {
                "input": {
                    "showAndSellId": event,
                    "reason": "WORK-190 auth lane: eligibility window for the removed-grant sale/approval probes",
                    "version": {"expectedVersion": _event_version(tokens["alex"], event)},
                    **_key(stage3.idempotency_key_for("reopenShowAndSell", data_id, "casey-window")),
                }
            },
        )
        before_c2 = snapshot(tokens["alex"], ctx)
        for spec in specs:
            if str(spec.get("field")) not in window_a_fields:
                continue
            if spec.get("only") is not None and "casey" not in spec["only"]:
                continue
            rows.append(run_probe(spec, "casey", tokens, api_key))
        rows.append(
            _invariant_row(
                "phase B2 (revoked-grant Casey denials on the reopened board)", before_c2, snapshot(tokens["alex"], ctx)
            )
        )
        re_closed = _close_event_step(tokens["alex"], event, data_id, "casey-window-reapprove")
        auth_row(
            "AUTH-U-02",
            "finalizeShowAndSell (re-approval after the Casey eligibility window)",
            "alex",
            re_closed,
            re_closed.startswith("finalized") or re_closed.startswith("already"),
            re_closed,
        )
    except Exception:
        try:
            print("[stage6-security] crash path (wave ops): release rows:", _release_signups_direct(tokens, ctx))
            crash_cleanup = teardown_and_sweep(tokens, ctx)
            for row in crash_cleanup.get("rows") or []:
                print(
                    f"[stage6-security] crash cleanup {row.get('result')}: "
                    f"{row.get('acceptance')} {row.get('summary')[:120]}"
                )
            print(f"[stage6-security] crash sweep verdict: {crash_cleanup.get('verdict')}")
        except Exception as cleanup_exc:  # the stop is still the original one
            print(f"[stage6-security] crash cleanup itself failed: {cleanup_exc}", file=sys.stderr)
        raise

    record: dict[str, Any] = {
        "lane": "stage6-security/auth",
        "app": app,
        "startedAt": started,
        "deployment": deployment_identity(app),
        "deploymentStart": deployment_start,
        "dataId": ctx["dataId"],
        "rows": rows,
        "notRun": list(RECORD_NOT_RUN_BASE) + ["the AUTH-P lane runs separately (--lane authp)"],
    }
    if not keep:
        record["cleanup"] = teardown_and_sweep(tokens, ctx)
        record["postTeardown"] = post_teardown_read_back(tokens, ctx)
    record["censusBefore"] = census_before
    record["censusAfter"] = census(tokens)
    record["canaryDisturbed"] = (not keep) and bool(census_differences(record["censusBefore"], record["censusAfter"]))
    evidence.mkdir(parents=True, exist_ok=True)
    (evidence / "auth.json").write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    write_markdown(evidence / "auth.md", record)
    return record
