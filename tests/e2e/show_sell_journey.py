"""Thin facade for the Show & Sell journey walk (WORK-794 Order 2b).

The shared core lives in show_sell_journey_core.py and the walk engine in show_sell_journey_walk.py. This module keeps `publish_environment`, `run_journey` and `main` (the acceptance harness parses `run_journey` at this path for the redact-and-scan-in-finally contract), and re-exports the surface the unit tests and the e2e gate/review reach through `tests.e2e.show_sell_journey`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import shutil
import sys
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, sync_playwright

from tests.e2e.show_sell_journey_core import (
    _MOVEMENT_ROWS,
    STEPS,
    JourneyError,
    _datetime_local,
    _enumerated_statement,
    _owned_units,
    _paged,
    bind_run_manifest,
    deployment_identity,
    load_fixture_secrets,
)
from tests.e2e.show_sell_journey_walk import Journey, Sessions
from tests.e2e.show_sell_run_manifest import capture_deployed_app_config
from tests.e2e.utils import show_sell_evidence as evidence_artifacts
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils import show_sell_signup_support as stage3


def publish_environment(app_url: str) -> dict[str, str]:
    captured = capture_deployed_app_config(app_url)
    pre_set: dict[str, str] = {}
    for name, want in (
        ("TEST_QA_SHOW_SELL_BASE_URL", captured["site_url"]),
        ("TEST_USER_POOL_ID", captured["cognito_user_pool_id"]),
        ("TEST_USER_POOL_CLIENT_ID", captured["cognito_client_id"]),
    ):
        found = os.environ.get(name) or ""
        if found and found.rstrip("/") != want.rstrip("/"):
            raise JourneyError(
                f"{name} is pre-set to {found!r}, but the deployment at {app_url} answers {want!r}; the walk "
                f"would drive one stack with the browser and read another with the API"
            )
        if found:
            pre_set[name] = found
    os.environ["TEST_QA_SHOW_SELL_BASE_URL"] = captured["site_url"]
    os.environ["TEST_USER_POOL_ID"] = captured["cognito_user_pool_id"]
    os.environ["TEST_USER_POOL_CLIENT_ID"] = captured["cognito_client_id"]
    origin = captured["site_url"]
    os.environ["E2E_BASE_URL"] = origin
    return {"appUrl": origin, "preSetPublished": sorted(pre_set), **captured}


def run_journey(
    app_url: str, evidence: Path, upto: str, *, keep: bool = False, manifest: Path | None = None
) -> dict[str, Any]:
    added = load_fixture_secrets()
    config = publish_environment(app_url)
    evidence.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc)
    deployment_start = deployment_identity(app_url)
    run_manifest = bind_run_manifest(manifest or (evidence / "run-manifest.json"), app_url, deployment_start, config)
    manifest_source = Path(run_manifest["path"])
    if manifest_source.is_file():
        shutil.copyfile(manifest_source, evidence / "run-manifest.json")
        run_manifest["attached"] = "run-manifest.json"
    run_id = run_manifest["runId"]
    clock = stage3.ScenarioClock(
        t0=stamp,
        run_id=run_id,
        scenario_id="ss6",
        lane_id="L01",
        attempt_id=secrets.token_hex(3),
    )
    journey = Journey(clock, evidence)
    journey.keep = keep
    journey.run_manifest = run_manifest
    journey.deployment = {}
    journey.deployment_start = deployment_start
    journey.app_url = app_url
    print(f"[stage6] {json.dumps(config, sort_keys=True)} fixture keys loaded from file: {added}", flush=True)
    print(f"[stage6] run manifest: {json.dumps(run_manifest, sort_keys=True)}", flush=True)
    print(f"[stage6] deployment: {json.dumps(deployment_start, sort_keys=True)}", flush=True)
    with sync_playwright() as driver:
        browser: Browser = driver.chromium.launch(headless=True)
        journey.sessions = Sessions(browser, evidence)
        record: dict[str, Any] | None = None
        try:
            record = journey.walk(upto)
        finally:
            contexts_closed = len(journey.sessions._contexts)
            try:
                journey.sessions.close()
            finally:
                passwords = [
                    str(identity.get("password") or "")
                    for identity in journey.sessions._identities.values()
                    if identity.get("password")
                ]
                code_keys = (str(journey.plan["unitCampaign"]["joinCodeRef"]), "invite.casey")
                codes = [journey._ids[key] for key in code_keys if journey._ids.get(key)]
                try:
                    open_contexts = len(browser.contexts)
                    browser.close()
                    journey.record(
                        "browser.cleanup",
                        contextsClosed=contexts_closed,
                        openContexts=open_contexts,
                        downloads=list(journey.sessions.downloads),
                    )
                    if record is not None:
                        record["steps"] = journey.steps
                        (Path(evidence) / "journey.json").write_text(
                            json.dumps(record, indent=2, sort_keys=True, default=str), encoding="utf-8"
                        )
                    else:
                        journey_file = Path(evidence) / "journey.json"
                        if journey_file.is_file():
                            try:
                                persisted = json.loads(journey_file.read_text(encoding="utf-8"))
                                persisted["steps"] = journey.steps
                                journey_file.write_text(
                                    json.dumps(persisted, indent=2, sort_keys=True, default=str), encoding="utf-8"
                                )
                            except (OSError, json.JSONDecodeError) as exc:
                                print(f"[stage6] the failure record could not be rewritten: {exc}", file=sys.stderr)
                finally:
                    evidence_artifacts.redact_and_scan(Path(evidence), passwords=passwords, codes=codes)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.e2e.show_sell_journey")
    parser.add_argument("--app", default=os.environ.get("SS_APP_URL", "https://dev.kernelworx.app"))
    parser.add_argument("--upto", default=STEPS[-1], help=f"stop after this transition (one of {', '.join(STEPS)})")
    parser.add_argument("--evidence", default="test-results/stage6-journey")
    parser.add_argument("--keep", action="store_true", help="leave the rows for diagnosis instead of sweeping them")
    parser.add_argument(
        "--manifest",
        default=os.environ.get("SS_RUN_MANIFEST", "test-results/stage6-run"),
        help="the run manifest whose runId and env files this walk drives",
    )
    args = parser.parse_args(argv)
    try:
        record = run_journey(args.app, Path(args.evidence), args.upto, keep=args.keep, manifest=Path(args.manifest))
    except Exception as exc:  # a lane reports its stop; a traceback is not the report
        print(f"[stage6] STOPPED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"[stage6] record: {(Path(args.evidence) / 'journey.json').resolve()} ({len(record['steps'])} steps)")
    verified = record.get("cleanupVerified") or {}
    if verified.get("kept"):
        return 0
    if not verified.get("clean"):
        print(f"[stage6] CLEANUP INCOMPLETE: {verified}", file=sys.stderr)
        return 1
    disturbed = ((record.get("canary") or {}).get("disturbed")) or {}
    if (
        disturbed.get("unitsAdded")
        or disturbed.get("unitsRemoved")
        or disturbed.get("unitsRenamed")
        or disturbed.get("profilesAdded")
        or disturbed.get("profilesRemoved")
        or disturbed.get("profilesRenamed")
    ):
        print(
            f"[stage6] CLEANUP DISTURBED THE STANDING FIXTURE: {json.dumps(disturbed, default=str)[:600]}",
            file=sys.stderr,
        )
        return 1
    refused_rows = stage2.cleanup_failures(record.get("cleanupRows") or []) + (
        stage2.cleanup_blocked(record.get("cleanupRows") or []) if stage2.STRICT_CLEANUP else []
    )
    if refused_rows:
        print(
            f"[stage6] TEARDOWN REFUSED A REMOVABLE ROW: {json.dumps(refused_rows, default=str)[:600]}", file=sys.stderr
        )
        return 1
    findings = record.get("sweepFindings") or {}
    verdict = str(findings.get("verdict") or "")
    if findings and verdict not in (stage2.CLEANUP_OBSERVED, ""):
        print(
            f"[stage6] CLEANUP VERDICT {verdict}: {json.dumps(findings.get('counts') or findings, default=str)[:500]}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = [
    "main",
    "run_journey",
    "publish_environment",
    "api",
    "stage2",
    "capture_deployed_app_config",
    "JourneyError",
    "STEPS",
    "_MOVEMENT_ROWS",
    "_datetime_local",
    "_enumerated_statement",
    "_owned_units",
    "_paged",
    "bind_run_manifest",
    "deployment_identity",
    "load_fixture_secrets",
    "Journey",
    "Sessions",
]
