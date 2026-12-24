"""Shared constants, report schema and evidence/cleanup helpers for the Show & Sell journey walk (WORK-794 Order 2b). Extracted from show_sell_journey.py; the walk leaf and the facade import from here."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from playwright.sync_api import Page

from tests.e2e.pages.show_sell_event_page import ShowSellEventPage
from tests.e2e.utils import show_sell_deploy as deploy_support
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils import show_sell_signup_support as stage3
from tests.e2e.utils import show_sell_slice as slice6

STEPS: tuple[str, ...] = (
    "unit",
    "campaign",
    "invite",
    "joins",
    "receipt",
    "custody",
    "event",
    "slots",
    "allocations",
    "signups",
    "work",
    "sale",
    "needs",
    "finalization",
    "oracles",
    "outsider",
)

PERSONA_OF: dict[str, str] = {"alex": "admin", "casey": "admin2", "morgan": "scout", "riley": "outside"}

SLOT_MINUTES = 8

UNIT_TIMEZONE = "America/Denver"


class JourneyError(RuntimeError): ...


def load_fixture_secrets(path: str | None = None) -> list[str]:
    source = Path(path or os.environ.get("SS_QA_SECRETS_FILE", Path.home() / ".kernelworx" / "qa-fixture-secrets.json"))
    wanted = list(api.identity_env_keys())
    if not source.is_file():
        return []
    values = json.loads(source.read_text(encoding="utf-8"))
    added: list[str] = []
    for key in wanted:
        value = str(values.get(key) or "")
        if value and not os.environ.get(key, "").strip():
            os.environ[key] = value
            added.append(key)
    return added


def deployment_identity(app_url: str) -> dict[str, Any]:
    return deploy_support.deployment_identity(app_url)


def _datetime_local(iso_utc: str, zone: str = UNIT_TIMEZONE) -> str:
    moment = dt.datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(ZoneInfo(zone))
    return moment.strftime("%Y-%m-%dT%H:%M")


ALL_TEST_IDS_JS = "() => [...document.querySelectorAll('[data-testid]')].map(el => el.getAttribute('data-testid'))"


def _canary_drift(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    drift: dict[str, Any] = {}
    for kind in ("units", "profiles"):
        wanted, got = dict(before.get(kind) or {}), dict(after.get(kind) or {})
        drift[f"{kind}Removed"] = sorted(set(wanted) - set(got))
        drift[f"{kind}Added"] = sorted(set(got) - set(wanted))
        drift[f"{kind}Renamed"] = sorted(key for key in set(wanted) & set(got) if wanted[key] != got[key])
    return drift


def _enumerated_statement(statement: str | None) -> bool:
    text = statement or ""
    return bool(text) and not text.startswith("unproven:")


def _table_of_line(blocked_line: str) -> str:
    _word, _space, rest = blocked_line.partition(" ")
    table, _colon, _reason = rest.partition(":")
    return table.strip().removeprefix("table ").strip()


def _classify_sweep(lines: Sequence[str]) -> dict[str, list[str]]:
    classes: dict[str, list[str]] = {"left": [], "failed": [], "unknown": [], "history": [], "kept": [], "blocked": []}
    for line in lines:
        text = line.strip()
        for word, bucket in (
            ("LEFT", "left"),
            ("FAILED", "failed"),
            ("UNKNOWN", "unknown"),
            ("HISTORY", "history"),
            ("kept", "kept"),
            ("BLOCKED", "blocked"),
        ):
            if text.startswith(word):
                classes[bucket].append(text)
                break
    return classes


def _owned_units(token: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page = api.gql(
            token,
            "query Pages($t: String) { myUnits(page: {limit: 50, cursor: $t}) { items { unitId unitType unitNumber city state displayName } pageInfo { endCursor hasNextPage } } }",
            {"t": cursor},
        )["myUnits"]
        rows += [dict(item) for item in (page.get("items") or [])]
        cursor = ((page.get("pageInfo") or {}).get("endCursor")) or None
        if not cursor or not (page.get("pageInfo") or {}).get("hasNextPage"):
            return rows


def _owned_profiles(token: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page = api.gql(
            token,
            "query Pages($t: String) { listMyProfiles(limit: 100, nextToken: $t) { profiles { profileId sellerName } nextToken } }",
            {"t": cursor},
        )["listMyProfiles"]
        rows += list(page.get("profiles") or [])
        cursor = page.get("nextToken")
        if not cursor:
            return rows


def _wait_for_profile_id(token: str, name: str, attempts: int = 6) -> tuple[str, list[str]]:
    seen: list[str] = []
    for attempt in range(attempts):
        seen = sorted(str(row.get("sellerName")) for row in _owned_profiles(token))
        if name in seen:
            return _profile_id_named(token, name), seen
        time.sleep(2.0 * (attempt + 1))
    return "", seen


def _profile_id_named(token: str, seller_name: str) -> str:
    return next(
        (str(row["profileId"]) for row in _owned_profiles(token) if str(row.get("sellerName")) == seller_name),
        "",
    )


def _campaign_id_named(token: str, profile_id: str, name: str) -> str:
    rows = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["scoutCampaigns"], {"profileId": profile_id})
    items = (rows.get("listCampaignsByProfile") or {}).get("campaigns") or []
    return next((str(row["campaignId"]) for row in items if str(row.get("campaignName")) == name), "")


def _record_receipt_through_ui(page: Page, *, name: str, quantity: int, evidence: Path) -> dict[str, Any]:
    page.get_by_test_id("record-receipt").click()
    page.locator("[data-testid='stock-product'] .MuiSelect-select").click()
    offered = [option.inner_text() for option in page.get_by_role("option").all()]
    page.get_by_role("option", name=re.compile(re.escape(name))).click()
    page.locator("[data-testid='stock-quantity'] input").fill(str(quantity))
    page.get_by_role("button", name="Record receipt").click()
    page.get_by_test_id("form-dialog-confirm").wait_for(state="detached", timeout=20_000)
    panel = page.locator("[data-testid^='position-count-']").all_inner_texts()
    page.wait_for_timeout(500)
    alerts = page.locator("[role='alert']").all_inner_texts()
    if alerts:
        page.screenshot(path=str(evidence / "receipt-refused.png"), full_page=True)
    return {"offered": offered[:6], "alerts": alerts, "panelCounts": panel[:6]}


def _events_listed(token: str, unit_campaign_id: str) -> list[dict[str, Any]]:
    rows = api.gql(token, stage3.STAGE_THREE_DOCUMENTS["showAndSells"], {"unitCampaignId": unit_campaign_id})
    return [dict(row) for row in (rows.get("showAndSells") or {}).get("items") or []]


def _event_named(token: str, unit_campaign_id: str, location: str) -> str:
    matches = [row for row in _events_listed(token, unit_campaign_id) if str(row.get("locationName")) == location]
    if len(matches) > 1:
        raise JourneyError(
            f"{len(matches)} events on this campaign carry the location {location!r}; the slice gives every "
            "event its own place-name so each ref joins to exactly one event"
        )
    return str(matches[-1]["showAndSellId"]) if matches else ""


def _allocation_rows(token: str, unit_campaign_id: str, show_and_sell_id: str) -> list[dict[str, Any]]:
    data = api.gql(
        token,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign_id, "showAndSellId": show_and_sell_id},
    )
    payload = data.get("eventInventoryAllocations") or {}
    return [dict(row) for row in payload.get("items") or []]


def _assigned_by_event(token: str, unit_campaign_id: str, show_and_sell_id: str) -> dict[str, int]:
    return stage3.assigned_by_product(_allocation_rows(token, unit_campaign_id, show_and_sell_id))


def _signups(token: str, show_and_sell_id: str) -> list[dict[str, Any]]:
    data = api.gql(token, stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"], {"showAndSellId": show_and_sell_id})
    payload = data.get("showAndSellSignups") or {}
    return [dict(row) for row in payload.get("items") or []]


_BUILTIN_METHOD_IDS = ("CASH", "CHECK", "OTHER")

_MOVEMENT_ROWS = """
query StageSixMovements($unitCampaignId: ID!, $cursor: String) {
  inventoryMovements(unitCampaignId: $unitCampaignId, page: {limit: 100, cursor: $cursor}) {
    items {
      movementId productId movementType inventoryVersion kernelPhysicalDelta assignedDelta withScoutDelta
      soldPossessionDelta councilOnOrderDelta profileId showAndSellId saleId finalizationId reason
    }
    pageInfo { endCursor hasNextPage }
  }
}
"""

_MY_CATALOGS = """
query StageSixMyCatalogs {
  listMyCatalogs { catalogId catalogName isDeleted }
}
"""

_EVENT_ROWS = """
query StageSixEvents($unitCampaignId: ID!, $cursor: String) {
  showAndSells(unitCampaignId: $unitCampaignId, page: {limit: 100, cursor: $cursor}) {
    items { showAndSellId status unitCampaignId }
    pageInfo { endCursor hasNextPage }
  }
}
"""

_SALE_ROWS = """
query Sales($showAndSellId: ID!) {
  showAndSellSales(showAndSellId: $showAndSellId, page: {limit: 50}) {
    items {
      saleId showAndSellId buyerName totalCents status revision
      paymentMethodSnapshot { methodCode displayName otherDetails }
      lineItems { lineItemId productId productNameSnapshot unitPriceCentsSnapshot immediateQty weOweQty }
    }
  }
}
"""

_SPLIT_LABELS = {"EQUAL": "Split equally", "TIME_WORKED": "Split by worked time"}

_DOCUMENTED_DENIALS = ("unit not found", "not authorized", "access denied", "not authorised")

_CAMPAIGN_CATALOG = """
query CampaignCatalog($unitCampaignId: ID!) {
  unitCampaignCatalog(unitCampaignId: $unitCampaignId) { catalogId catalogName }
}
"""

_WE_OWE = """
query WeOwe($unitCampaignId: ID!, $showAndSellId: ID!, $productId: ID!) {
  weOweObligations(unitCampaignId: $unitCampaignId, showAndSellId: $showAndSellId, productId: $productId, page: {limit: 50}) {
    items { weOweId saleId productId buyerName originalQty fulfilledQty cancelledQty status version }
  }
}
"""

_RESERVE_WE_OWE = """
mutation ReserveWeOwe($weOweId: ID!, $targetReservedQty: Int!, $version: VersionedInput!, $idempotency: IdempotencyInput!) {
  setWeOweReservation(
    input: {weOweId: $weOweId, targetReservedQty: $targetReservedQty, version: $version, idempotency: $idempotency}
  ) {
    obligation { weOweId originalQty fulfilledQty cancelledQty status version }
  }
}
"""

_FULFILL_WE_OWE = """
mutation FulfillWeOwe($weOweId: ID!, $quantity: Int!, $source: WeOweFulfillmentSource!, $version: VersionedInput!, $idempotency: IdempotencyInput!) {
  fulfillWeOwe(input: {weOweId: $weOweId, quantity: $quantity, source: $source, version: $version, idempotency: $idempotency}) {
    obligation { weOweId originalQty fulfilledQty cancelledQty status version }
    fulfillment { fulfillmentId quantity source inventoryMovementId }
  }
}
"""

_CREDITS = """
query Credits($showAndSellId: ID!, $finalizationId: ID!) {
  showAndSellFinalizationCredits(showAndSellId: $showAndSellId, finalizationId: $finalizationId, page: {limit: 50}) {
    items { allocationId finalizationId versionNumber profileId actualMinutes baseAmountCents roundingCreditCents amountCents }
  }
}
"""

_FINALIZATION_HISTORY = """
query History($showAndSellId: ID!) {
  showAndSellFinalizations(showAndSellId: $showAndSellId, page: {limit: 20}) {
    items { finalizationId versionNumber status approvedAt previousFinalizationId }
  }
}
"""

_STORED_STATE = {"FINALIZED": "APPROVED", "REOPENED": "SUSPENDED"}


def _texts(page: Page, test_id: str) -> list[str]:
    with contextlib.suppress(Exception):
        return page.get_by_test_id(test_id).all_inner_texts()
    return []


def _chip_text(page: Page) -> str:
    for test_id in ("finalization-state-chip", "reopen-state-chip"):
        with contextlib.suppress(Exception):
            return page.get_by_test_id(test_id).inner_text()
    return ""


def _finalization_statuses(token: str, show_and_sell_id: str) -> list[tuple[int, str]]:
    return sorted(
        (_as_int(row.get("versionNumber")), str(row.get("status"))) for row in _finalizations(token, show_and_sell_id)
    )


def _custody_balances(token: str, unit_campaign_id: str) -> dict[str, int]:
    payload = api.gql(token, stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"], {"unitCampaignId": unit_campaign_id})
    return {
        f"{row.get('profileId')}|{row.get('productId')}": _as_int(row.get("withScoutQty"))
        for row in ((payload.get("scoutCustodyBalances") or {}).get("items")) or []
    }


def _sales(token: str, show_and_sell_id: str) -> list[dict[str, Any]]:
    payload = api.gql(token, _SALE_ROWS, {"showAndSellId": show_and_sell_id})
    return [dict(row) for row in ((payload.get("showAndSellSales") or {}).get("items")) or []]


def _paged(token: str, document: str, variables: Mapping[str, Any], field: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(50):
        payload = api.gql(
            token, document, {**variables, "cursor": cursor} if "$cursor" in document else dict(variables)
        )
        connection = payload.get(field) or {}
        rows.extend(dict(row) for row in connection.get("items") or [])
        info = connection.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            return rows
        cursor = info.get("endCursor")
    raise JourneyError(f"{field} kept paging past fifty pages of 100 rows without ending")


def _credit_rows(token: str, event_id: str) -> int:
    total = 0
    for version in _finalizations(token, event_id):
        answered = api.gql(
            token,
            _CREDITS,
            {"showAndSellId": event_id, "finalizationId": str(version.get("finalizationId"))},
        )
        total += len(((answered.get("showAndSellFinalizationCredits") or {}).get("items")) or [])
    return total


def _finalizations(token: str, show_and_sell_id: str) -> list[dict[str, Any]]:
    payload = api.gql(token, _FINALIZATION_HISTORY, {"showAndSellId": show_and_sell_id})
    return [dict(row) for row in ((payload.get("showAndSellFinalizations") or {}).get("items")) or []]


def _middle_of(detail: Mapping[str, Any]) -> str:
    start = dt.datetime.fromisoformat(str(detail["startAt"]).replace("Z", "+00:00"))
    end = dt.datetime.fromisoformat(str(detail["endAt"]).replace("Z", "+00:00"))
    middle = start + (end - start) / 2
    return middle.isoformat().replace("+00:00", "Z")


def _buyer_name(key: str) -> str:
    return next(name for code, name in slice6.BUYERS if code == key)


def _is_builtin_method(method_id: str) -> bool:
    return method_id in _BUILTIN_METHOD_IDS


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except TypeError, ValueError:
        return 0


_FINALIZATION_PREVIEW_Q = """
query Stage6JourneyPreview($showAndSellId: ID!) {
  showAndSellFinalizationPreview(showAndSellId: $showAndSellId) {
    wholePoolCents unassignedCents eventVersion issues { code field message }
    baseAllocations { profileId baseAmountCents }
  }
}
""".strip()

_WARNINGS_LIVE_EVAL = """() => {
  const warnings = Array.from(
    document.querySelectorAll(
      "[role='alert'], [role='status'], [data-testid='finalization-issues'] li"
    )
  ).filter(
    (el) =>
      !el.closest(`[role='alert'], [role='status']`) ||
      ['alert', 'status'].includes(el.getAttribute('role'))
  );
  const isAnnounced = (el) =>
    ['alert', 'status'].includes(el.getAttribute('role')) ||
    el.hasAttribute('aria-live') ||
    el.closest('[aria-live]');
  return { rendered: warnings.length, announced: warnings.filter(isAnnounced).length };
}"""


def _preview_of(events: ShowSellEventPage) -> dict[str, str]:
    with contextlib.suppress(Exception):
        return {"minutes": events.preview_minutes(), "people": events.preview_people(), "pool": events.preview_pool()}
    return {}


def _env_paths_in_argv(argv: list[str]) -> list[str]:
    paths = []
    for flag in ("--integration-env", "--frontend-env", "--integration-out", "--frontend-out", "--out"):
        index = 0
        while flag in argv[index:]:
            at = argv.index(flag, index)
            if at + 1 < len(argv):
                paths.append(str(argv[at + 1]))
            index = at + 1
    return paths


def _read_env_pairs(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise JourneyError(f"the run manifest names env file {path}, which cannot be read: {exc}") from exc
    for line in lines:
        if "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"')
    return values


def bind_run_manifest(
    path: Path,
    app_url: str,
    deployment: Mapping[str, Any],
    live: Mapping[str, Any],
) -> dict[str, Any]:
    target = path
    if path.is_dir():
        candidates = sorted(path.glob("*.json"), key=lambda item: item.stat().st_mtime)
        if not candidates:
            raise JourneyError(f"{path} holds no run manifest (*.json)")
        target = candidates[-1]
    if not target.is_file():
        raise JourneyError(
            f"no run manifest at {path}; generate one first — python -m tests.e2e.show_sell_run_manifest "
            f"--outputs-json <capture> --out <dir> — and point --manifest at it. The acceptance run carries "
            f"the run id that produced the env files it drives, never one minted at walk time."
        )
    manifest = json.loads(target.read_text(encoding="utf-8"))
    run_id = str(manifest.get("runId") or "")
    if not re.fullmatch(r"\d{9,12}-[0-9a-f]{6}", run_id):
        raise JourneyError(f"the run manifest at {path} names no usable runId: {run_id!r}")
    captured = manifest.get("deploymentOutputs") or {}
    site = str(captured.get("site_url") or "")
    if site and site.rstrip("/") != app_url.rstrip("/"):
        raise JourneyError(
            f"the run manifest at {path} captured {site!r}; this walk was asked to drive {app_url!r}. "
            f"One run drives the deployment its env files were generated from."
        )
    env_files = manifest.get("envFiles") or {}
    if env_files.get("skipped"):
        raise JourneyError(
            f"the run manifest at {target} generated no env files (--skip-env-generation is a read-only "
            f"rehearsal); the acceptance run drives a browser against a deployment and has to be pinned to it"
        )
    missing = [label for label in ("generate", "check") if not isinstance(env_files.get(label), dict)]
    unchecked = [name for name, step in env_files.items() if isinstance(step, dict) and step.get("returncode") != 0]
    if missing or unchecked:
        raise JourneyError(
            f"the run manifest's env steps are not both present and green (missing {missing}, failing "
            f"{unchecked}): {env_files}"
        )
    if not any(
        "--frontend-out" in [str(part) for part in (env_files.get("generate") or {}).get("argv", [])] for _ in (0,)
    ):
        raise JourneyError(
            f"the run manifest generated the integration env file only: {env_files.get('generate')}. The walk "
            f"drives a deployed browser, so the frontend env file — and with it the stack's cognito_domain — "
            f"has to come from captured tofu outputs (--outputs-json), not from the app bundle."
        )
    check_argv = [str(part) for part in (env_files.get("check") or {}).get("argv", [])]
    checked = sorted(set(_env_paths_in_argv(check_argv)))
    if len(checked) < 2:
        raise JourneyError(
            f"the manifest's check step verifies {checked or ['nothing']}; the run drives two env files — the "
            f"API's and the deployed browser's — and a file nobody re-checked against the capture is a file "
            f"that can point at another stack while the walk reports green"
        )
    captured = {
        **(manifest.get("deploymentOutputs") if isinstance(manifest.get("deploymentOutputs"), dict) else {}),
        **(manifest.get("values") if isinstance(manifest.get("values"), dict) else {}),
    }
    generated = sorted(
        set(_env_paths_in_argv([str(part) for part in (env_files.get("generate") or {}).get("argv", [])]))
    )
    if generated != sorted(set(checked)):
        raise JourneyError(
            f"the manifest generated env files {generated} but verified {sorted(set(checked))}: the file the "
            f"run drives has to be the file that was checked against the capture"
        )
    captured_pool = str(captured.get("cognito_user_pool_id") or "")
    captured_client = str(captured.get("cognito_client_id") or "")
    for label, want, driven in (
        ("user pool", captured_pool, str(live.get("cognito_user_pool_id") or "")),
        ("app client", captured_client, str(live.get("cognito_client_id") or "")),
    ):
        if not want:
            raise JourneyError(
                f"the run manifest captured no {label}, so nothing ties these env files to the deployment "
                f"this walk drives ({driven or 'unknown'})"
            )
        if not driven:
            raise JourneyError(
                f"the deployment at {app_url} answered no {label}; the walk cannot name the stack it drives"
            )
        if want != driven:
            raise JourneyError(
                f"the run manifest captured {label} {want}, but the deployment at {app_url} answers {driven}: "
                f"the browser and the GraphQL reads would drive one stack while the manifest, and every "
                f"figure recorded against it, describes another"
            )
    for path in sorted(set(checked)):
        values = _read_env_pairs(path)
        pool_key, client_key = (
            ("VITE_COGNITO_USER_POOL_ID", "VITE_COGNITO_USER_POOL_CLIENT_ID")
            if any(key.startswith("VITE_") for key in values)
            else ("TEST_USER_POOL_ID", "TEST_USER_POOL_CLIENT_ID")
        )
        for key, want in (
            (pool_key, str(captured.get("cognito_user_pool_id") or "")),
            (client_key, str(captured.get("cognito_client_id") or "")),
        ):
            written = str(values.get(key) or "")
            if not want:
                continue
            if not written:
                raise JourneyError(
                    f"{path} names no {key}, so nothing in it ties this run to the captured value {want}"
                )
            if written != want:
                raise JourneyError(
                    f"{path} says {key}={written}, but the deployment this run is pinned to answers {key}={want}"
                )
    smoke = manifest.get("smoke") or {}
    if not smoke.get("ok"):
        raise JourneyError(
            f"the run manifest's application smoke request did not pass: {smoke}. The walk does not start "
            f"against a deployment that had not answered when the manifest was written."
        )
    manifest_sha = str(manifest.get("commitSha") or "")
    manifest_run = str(
        (manifest.get("deployRun") if isinstance(manifest.get("deployRun"), dict) else manifest.get("deployRun")) or ""
    )
    if not manifest_sha or not manifest_run:
        raise JourneyError(
            f"the run manifest at {target} names no deployed commit or Deploy Dev run id "
            f"(commitSha {manifest_sha!r}, deployRun {manifest_run!r}): the run would have no deployment "
            f"attributed to it"
        )
    if not deployment.get("ok"):
        raise JourneyError(f"the deployed SHA and Deploy Dev run id could not be read for {app_url}: {deployment}")
    if deployment.get("headSha", "")[: len(manifest_sha)] != manifest_sha[: len(deployment.get("headSha", ""))]:
        raise JourneyError(
            f"the manifest was written for commit {manifest_sha}, but {app_url} is served from "
            f"{deployment.get('headSha')} (Deploy Dev run {deployment.get('runId')}). One run, one "
            f"deployment: regenerate the manifest against the deployment this walk is about to drive."
        )
    if str(deployment.get("runId") or "") != manifest_run:
        raise JourneyError(
            f"the manifest names Deploy Dev run {manifest_run}; {app_url} was published by run "
            f"{deployment.get('runId')} ({deployment.get('url')})"
        )
    return {
        "path": str(target),
        "manifestCommitSha": str(manifest.get("commitSha") or ""),
        "manifestDeployRun": manifest.get("deployRun")
        if isinstance(manifest.get("deployRun"), dict)
        else str(manifest.get("deployRun") or ""),
        "runId": run_id,
        "scenarioId": str(manifest.get("scenarioId") or ""),
        "laneId": str(manifest.get("laneId") or ""),
        "envFiles": {name: sorted(step) for name, step in env_files.items() if isinstance(step, dict)},
        "smoke": manifest.get("smoke") if isinstance(manifest.get("smoke"), dict) else {},
    }
