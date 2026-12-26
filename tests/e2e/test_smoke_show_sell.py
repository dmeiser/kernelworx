from __future__ import annotations

import contextlib
import datetime
import json
import os
import time
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Locator, Page

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.show_sell_page import JOIN_ROUTE, UNIT_ROUTE, ShowSellPage, code_mask_locators, profile_key
from tests.e2e.utils import show_sell_evidence as artifacts
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils.auth import login

pytestmark = pytest.mark.slow

UNIT_TYPE = "Pack"
UNIT_CITY = "Denver"
UNIT_STATE = "CO"
CAMPAIGN_YEAR = "2026"
SCOUT_NAME_TEMPLATE = "Avery Scout {data_id}"
ADMIN_CATALOG_TEMPLATE = "Smoke Popcorn Catalog {data_id}"
SCOUT_CATALOG_TEMPLATE = "Smoke Popcorn Scout Catalog {data_id}"
CAMPAIGN_TEMPLATE = "Fall Popcorn 2026 {data_id}"
PRODUCTS: list[dict[str, object]] = [
    {"productName": "Caramel", "price": 30.0},
    {"productName": "Butter", "price": 20.0},
    {"productName": "Chocolate", "price": 25.0},
]


def _data_id() -> str:
    pinned = os.environ.get("SS_DATA_ID", "").strip()
    if pinned:
        return pinned
    return datetime.datetime.now(datetime.timezone.utc).strftime("%m%d%H%M%S")


def _unit_number(data_id: str) -> str:
    digits = "".join(character for character in data_id if character.isdigit())
    if len(digits) >= 4:
        return str(int(digits[-9:]))
    return str(zlib.crc32(data_id.encode("utf-8")) % 900_000_000 + 100_000_000)


@pytest.fixture(scope="session", autouse=True)
def global_setup() -> Iterator[None]:
    yield


@pytest.fixture(scope="session", autouse=True)
def global_cleanup() -> Iterator[None]:
    yield


@pytest.fixture(scope="session", autouse=True)
def target_origin() -> str:
    return api.publish_base_url()


@pytest.fixture(scope="session")
def identities() -> dict[str, dict[str, str]]:
    return api.qa_identities()


@pytest.fixture(scope="session")
def lane() -> dict[str, str]:
    data_id = _data_id()
    return {
        "data_id": data_id,
        "unit_number": _unit_number(data_id),
        "unit_display_name": f"Denver-{data_id}",
        "campaign_name": CAMPAIGN_TEMPLATE.format(data_id=data_id),
        "scout_name": SCOUT_NAME_TEMPLATE.format(data_id=data_id),
        "admin_catalog": ADMIN_CATALOG_TEMPLATE.format(data_id=data_id),
        "scout_catalog": SCOUT_CATALOG_TEMPLATE.format(data_id=data_id),
    }


@pytest.fixture(scope="session")
def evidence_dir(lane: dict[str, str]) -> Path:
    path = Path(os.environ.get("SS_ACCEPTANCE_EVIDENCE_DIR", f"test-results/show-sell-{lane['data_id']}"))
    if path.is_dir():
        for stale in path.rglob("*"):
            if stale.is_file():
                stale.unlink()
    path.mkdir(parents=True, exist_ok=True)
    print(f"show & sell acceptance record: {path.resolve()}")
    return path


def _screenshot(page: Page, name: str, evidence_dir: Path, masks: list[Locator]) -> str:
    path = evidence_dir / f"{name}.png"
    page.screenshot(path=str(path), full_page=True, mask=masks)
    return path.name


def _masked_code_elements(page: Page) -> int:
    return sum(locator.count() for locator in code_mask_locators(page))


@contextlib.contextmanager
def _persona_session(
    browser: Browser,
    label: str,
    identity: dict[str, str],
    evidence_dir: Path,
) -> Iterator[tuple[Page, str]]:
    context: BrowserContext = browser.new_context(viewport={"width": 1280, "height": 1000})
    page = context.new_page()
    tracing = False
    try:
        login(page, identity["email"], identity["password"])
        token = api.sign_in(identity["email"], identity["password"], api.client_id(), api.region())
        context.tracing.start(title=f"show-sell-{label}", screenshots=False, snapshots=True, sources=False)
        tracing = True
        yield page, token
    except Exception as exc:
        _record_failure(page, label, exc, evidence_dir)
        raise
    finally:
        if tracing:
            with contextlib.suppress(Exception):
                context.tracing.stop(path=str(evidence_dir / f"trace-{label}.zip"))
        context.close()


def _record_failure(page: Page, label: str, exc: Exception, evidence_dir: Path) -> None:
    record: dict[str, Any] = {"step": label, "error": f"{type(exc).__name__}: {exc}", "url": page.url}
    with contextlib.suppress(Exception):
        record["alerts"] = page.locator("[role='alert']").all_inner_texts()
        path = evidence_dir / f"failure-{label}.png"
        page.screenshot(path=str(path), full_page=True, mask=code_mask_locators(page))
        record["screenshot"] = path.name
    (evidence_dir / f"failure-{label}.json").write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")


def _token_for(identity: dict[str, str]) -> str:
    return api.sign_in(identity["email"], identity["password"], api.client_id(), api.region())


def _ensure_catalog(page: Page, name: str) -> str:
    catalogs = CatalogsPage(page)
    catalogs.goto()
    catalogs.switch_to_my_catalogs()
    if catalogs.has_catalog(name, timeout=5_000):
        return "reused"
    catalogs.create_catalog(name=name, products=PRODUCTS)
    return "created"


def _ensure_scout_profile(page: Page, name: str) -> str:
    dashboard = DashboardPage(page)
    dashboard.goto()
    dashboard.wait_for_loading()
    with contextlib.suppress(Exception):
        dashboard.wait_for_profiles_loaded(timeout=10_000)
    if name in dashboard.get_owned_profile_names():
        return "reused"
    dashboard.create_profile(name)
    return "created"


def _ensure_scout_campaign(page: Page, name: str, profile_id: str) -> str:
    campaigns = CampaignPage(page)
    campaigns.goto(profile_id)
    if campaigns.has_campaign(name):
        return "reused"
    campaigns.create_campaign_first_catalog(name, profile_id=profile_id)
    return "created"


def _unit_for_key(token: str, unit_type: str, unit_number: str, city: str, state: str) -> str | None:
    wanted = int(unit_number)
    for unit in api.my_units(token):
        if (
            str(unit.get("unitType")) == unit_type
            and int(unit.get("unitNumber", 0)) == wanted
            and str(unit.get("city")) == city
            and str(unit.get("state")) == state
        ):
            return str(unit["unitId"])
    return None


def _profile_id_for(token: str, seller_name: str, *, deadline: float = 60.0) -> str:
    waiter_deadline = time.monotonic() + deadline
    observed: list[str] = []
    while time.monotonic() < waiter_deadline:
        profiles = api.my_profiles(token)
        observed = [str(profile.get("sellerName", "")) for profile in profiles]
        matches = [profile for profile in profiles if profile.get("sellerName") == seller_name]
        if matches:
            return str(matches[0]["profileId"])
        time.sleep(2.0)
    raise AssertionError(
        f"no owned profile named {seller_name!r} appeared within {deadline:.0f}s; this account holds {observed}"
    )


def _account_id_for(token: str) -> str:
    data = api.gql(token, "query { getMyAccount { accountId } }")
    return str((data.get("getMyAccount") or {}).get("accountId") or "")


def _refuse_without_a_grant(token: str, unit_id: str, unit_campaign_id: str) -> dict[str, Any]:
    units = api.gql_raw(token, "query { myUnits(page: {limit: 50}) { items { unitId } } }")
    unit = api.gql_raw(
        token,
        "query Unit($unitId: ID!) { unit(unitId: $unitId) { unitId unitType } }",
        {"unitId": unit_id},
    )
    roster = api.gql_raw(
        token,
        "query Roster($unitCampaignId: ID!) { unitCampaignRoster(unitCampaignId: $unitCampaignId) { items { profileId } } }",
        {"unitCampaignId": unit_campaign_id},
    )
    return {
        "myUnits": [str(item["unitId"]) for item in ((units.get("data") or {}).get("myUnits") or {}).get("items", [])],
        "myUnitsErrors": api.error_summaries(units),
        "unit": {"data": (unit.get("data") or {}).get("unit"), "errors": api.error_summaries(unit)},
        "unitCampaignRoster": {
            "data": (roster.get("data") or {}).get("unitCampaignRoster"),
            "errors": api.error_summaries(roster),
        },
    }


def _active_roster_rows(token: str, unit_campaign_id: str) -> list[dict[str, Any]]:
    return [row for row in api.unit_campaign_roster(token, unit_campaign_id) if row.get("status") == "ACTIVE"]


def _roster_after_removal(
    token: str, unit_campaign_id: str, profile_id: str, *, deadline: float = 60.0
) -> list[dict[str, Any]]:
    wanted = profile_key(profile_id)
    waiter_deadline = time.monotonic() + deadline
    rows: list[dict[str, Any]] = []
    while time.monotonic() < waiter_deadline:
        rows = api.unit_campaign_roster(token, unit_campaign_id)
        mine = [row for row in rows if profile_key(str(row.get("profileId", ""))) == wanted]
        if mine and all(str(row.get("status")) != "ACTIVE" for row in mine):
            return rows
        time.sleep(2.0)
    raise AssertionError(
        f"the roster never dropped {profile_id!r} from ACTIVE within {deadline:.0f}s; "
        f"this is what it answers: {[(row.get('profileId'), row.get('status')) for row in rows]}"
    )


def _await_grants_without(
    token: str, unit_id: str, revoked_account_ids: list[str], *, deadline: float = 60.0
) -> list[dict[str, Any]]:
    revoked = {artifacts.bare_account_id(account) for account in revoked_account_ids}
    waiter_deadline = time.monotonic() + deadline
    rows: list[dict[str, Any]] = []
    while time.monotonic() < waiter_deadline:
        rows = api.unit_admins(token, unit_id)
        present = {artifacts.bare_account_id(str(row.get("accountId", ""))) for row in rows}
        if not (present & revoked):
            return rows
        time.sleep(2.0)
    raise AssertionError(
        f"these grants were still listed within {deadline:.0f}s of being revoked: {sorted(revoked)}; "
        f"the table answers {sorted(present)}"
    )


def _write_evidence(evidence_dir: Path, evidence: dict[str, Any]) -> None:
    (evidence_dir / "evidence.json").write_text(json.dumps(evidence, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# Show & Sell Stage 1 journey — harness record",
        "",
        "A re-runnable record of what the deployed build answered.  This is not the",
        "acceptance verdict: QA executes the criteria itself.  See the runbook in",
        "`tests/e2e/README.md` for how to run it.",
        "",
        f"- DATA_ID: `{evidence['dataId']}`",
        f"- Base URL: `{evidence['baseUrl']}`",
        f"- Browser origin: `{evidence['browserOrigin'] or 'unset — the page objects would have driven localhost'}`",
        f"- User pool: `{evidence['poolId'] or 'not configured'}` ({evidence['region']})",
        f"- Preview group: `{evidence['previewGroup']}`",
        f"- Identities: {', '.join(f'`{email}`' for email in evidence['identities'])}",
        "",
        "Ordering: the reveal is read from `outside`, which holds no preview-group",
        "membership and joins nothing — it opens both routes and is answered by empty",
        "state.  The three personas that do join reach the same routes with no group",
        "membership either, and the grant-denial probe runs last, against the Unit this",
        "run created.",
        "",
        "Fixture codes (the Unit invite and the Unit Campaign join code) are deliberately",
        "absent: the checklist requires that they do not appear in evidence.  Every screenshot",
        "passes the page object's code-mask selectors, and `maskedCodeElements` on a step is",
        "how many of those surfaces were on screen and painted out; traces carry same-length",
        "redactions in their place.",
        "",
    ]
    for step in evidence["steps"]:
        lines.append(f"## {step['order']}. {step['name']}")
        lines.append(f"- Result: {step['result']}")
        for key, value in step["facts"].items():
            lines.append(f"- {key}: `{value}`")
        lines.append("")
    if evidence.get("stopped"):
        lines += [
            "## Stopped",
            f"- After: `{evidence['stopped']['lastStep'] or 'no step recorded'}`",
            f"- Error: `{evidence['stopped']['error']}`",
            "- A `failure-<step>.png` and `failure-<step>.json` pair holds what the page showed.",
            "",
        ]
    lines += [
        "## What is left behind, and why",
        f"- {evidence['leftBehind']['what']}",
        f"- {evidence['leftBehind']['reason']}",
        "",
    ]
    (evidence_dir / "evidence.md").write_text("\n".join(lines), encoding="utf-8")


def test_show_sell_stage1_journey(
    browser: Browser,
    identities: dict[str, dict[str, str]],
    lane: dict[str, str],
    evidence_dir: Path,
) -> None:
    steps: list[dict[str, Any]] = []
    codes: list[str] = []
    passwords: list[str] = [identity["password"] for identity in identities.values()]
    created: dict[str, str] = {}
    stopped: dict[str, Any] | None = None

    def record(name: str, result: str, facts: dict[str, Any]) -> None:
        steps.append({"order": len(steps) + 1, "name": name, "result": result, "facts": facts})

    try:
        with _persona_session(browser, "01-outside", identities["outside"], evidence_dir) as (outside_page, _):
            outside = ShowSellPage(outside_page)
            units_open = outside.route_opens(UNIT_ROUTE, "create-unit")
            units_empty_state = outside.units_show_empty_state()
            join_open = outside.route_opens(JOIN_ROUTE, "lookup-join-code")
            shot = _screenshot(outside_page, "01-reveal-open-outside", evidence_dir, masks=outside.code_mask_locators())
            assert units_open, "the units route did not open for an account with no preview-group membership"
            assert join_open, "the join route did not open for an account with no preview-group membership"
            assert units_empty_state, (
                "the units route opened but showed neither the Unit list nor its empty state: "
                "the reveal is expected to be answered by the resolver, not by a browser refusal"
            )
            record(
                "The reveal: an account with no preview-group membership reaches both routes",
                "passed",
                {
                    "unitsRouteOpened": units_open,
                    "unitsShowEmptyState": units_empty_state,
                    "joinRouteOpened": join_open,
                    "screenshot": shot,
                },
            )

        with _persona_session(browser, "02-scout", identities["scout"], evidence_dir) as (scout_page, scout_token):
            scout = ShowSellPage(scout_page)
            join_open = scout.route_opens(JOIN_ROUTE, "lookup-join-code")
            assert join_open, (
                "the join route did not open for the Scout: the wave-7 reveal removed the "
                "preview gate over /show-sell/join (frontend/src/ShowSellRoutes.tsx), so the "
                "fixture Scout needs no show-sell-preview membership to reach its own join page"
            )
            scout_catalog_state = _ensure_catalog(scout_page, lane["scout_catalog"])
            profile_state = _ensure_scout_profile(scout_page, lane["scout_name"])
            scout_profile_id = _profile_id_for(scout_token, lane["scout_name"])
            campaign_state = _ensure_scout_campaign(scout_page, lane["campaign_name"], scout_profile_id)
            shot = _screenshot(scout_page, "02-scout-fixtures", evidence_dir, masks=scout.code_mask_locators())
            record(
                "The Scout reaches the join route with no group and has the fixtures the join needs",
                "passed",
                {
                    "joinRouteOpened": join_open,
                    "scoutCatalog": scout_catalog_state,
                    "scoutProfile": f"{lane['scout_name']} ({profile_state})",
                    "scoutCampaign": f"{lane['campaign_name']} ({campaign_state})",
                    "scoutProfileId": scout_profile_id,
                    "screenshot": shot,
                },
            )

        with _persona_session(browser, "03-admin", identities["admin"], evidence_dir) as (admin_page, admin_token):
            admin = ShowSellPage(admin_page)
            units_open = admin.route_opens(UNIT_ROUTE, "create-unit")
            assert units_open, "the units route did not open for the admin persona"
            admin_catalog_state = _ensure_catalog(admin_page, lane["admin_catalog"])

            admin.goto_units()
            existing_unit = _unit_for_key(admin_token, UNIT_TYPE, lane["unit_number"], UNIT_CITY, UNIT_STATE)
            if existing_unit:
                unit_id, duplicate_confirm_taken, unit_creation = existing_unit, False, "reused"
            else:
                unit_id, duplicate_confirm_taken = admin.create_unit(
                    unit_type=UNIT_TYPE,
                    unit_number=lane["unit_number"],
                    city=UNIT_CITY,
                    state=UNIT_STATE,
                    display_name=lane["unit_display_name"],
                )
                unit_creation = "separate-duplicate" if duplicate_confirm_taken else "created"
            created["unitId"] = unit_id
            admin.open_unit(unit_id)
            admin.open_tab("tab-settings")
            shot = _screenshot(admin_page, "03-unit-created", evidence_dir, masks=admin.code_mask_locators())
            record(
                "The gate opens for the admin, who creates the Unit",
                "passed",
                {
                    "unitsRouteOpened": units_open,
                    "adminCatalog": admin_catalog_state,
                    "unitId": unit_id,
                    "unit": f"{UNIT_TYPE} {lane['unit_number']}, {UNIT_CITY}, {UNIT_STATE}",
                    "displayName": lane["unit_display_name"],
                    "unitCreation": unit_creation,
                    "duplicateConfirmTaken": duplicate_confirm_taken,
                    "screenshot": shot,
                },
            )

            admin.open_tab("tab-access")
            invite_code = admin.create_invite()
            codes.append(invite_code)
            shot = _screenshot(admin_page, "04-invite-created", evidence_dir, masks=admin.code_mask_locators())
            record(
                "The admin creates a Unit invite",
                "passed",
                {
                    "maskedCodeElements": _masked_code_elements(admin_page),
                    "inviteCode": "redacted, 16 characters",
                    "inviteCodeLength": len(invite_code),
                    "screenshot": shot,
                },
            )

            admin.open_tab("tab-campaigns")
            campaign_id, join_code = admin.create_campaign(
                name=lane["campaign_name"],
                year=CAMPAIGN_YEAR,
                catalog_name=lane["admin_catalog"],
            )
            created["unitCampaignId"] = campaign_id
            codes.append(join_code)
            status_after_create = admin.wait_for_campaign_status(campaign_id, "Active")
            shot = _screenshot(admin_page, "05-unit-campaign-created", evidence_dir, masks=admin.code_mask_locators())
            assert status_after_create == "Active", f"a new Unit Campaign should be Active, got {status_after_create!r}"
            record(
                "The admin creates the Unit Campaign on a fixed catalog",
                "passed",
                {
                    "maskedCodeElements": _masked_code_elements(admin_page),
                    "unitCampaignId": campaign_id,
                    "campaign": f"{lane['campaign_name']} {CAMPAIGN_YEAR}",
                    "catalog": lane["admin_catalog"],
                    "statusAfterCreate": status_after_create,
                    "joinCode": "redacted, 16 characters",
                    "joinCodeLength": len(join_code),
                    "screenshot": shot,
                },
            )

        with _persona_session(browser, "04-admin2", identities["admin2"], evidence_dir) as (admin2_page, _):
            admin2 = ShowSellPage(admin2_page)
            admin2.goto_units()
            admin2.redeem_invite(invite_code)
            admin2_page.get_by_test_id(f"open-unit-{unit_id}").wait_for(state="visible", timeout=20_000)
            shot = _screenshot(
                admin2_page, "06-invite-redeemed-admin2", evidence_dir, masks=admin2.code_mask_locators()
            )
            record(
                "The second admin redeems the invite and becomes a Unit admin",
                "passed",
                {"unitVisibleToAdmin2": unit_id, "redeemConfirmationVisible": True, "screenshot": shot},
            )

        with _persona_session(browser, "05-scout-join", identities["scout"], evidence_dir) as (scout_page, _):
            scout = ShowSellPage(scout_page)
            scout.goto_join()
            scout.join_unit_campaign(join_code, scout_profile_id)
            shot = _screenshot(scout_page, "07-scout-joined", evidence_dir, masks=scout.code_mask_locators())
            record(
                "The Scout joins the Unit Campaign with the Scout profile",
                "passed",
                {
                    "maskedCodeElements": _masked_code_elements(scout_page),
                    "scoutProfileId": scout_profile_id,
                    "joinConfirmationVisible": True,
                    "screenshot": shot,
                },
            )

        with _persona_session(browser, "06-admin-teardown", identities["admin"], evidence_dir) as (
            admin_page,
            admin_token,
        ):
            admin = ShowSellPage(admin_page)
            admin.goto_units()
            admin.open_unit(unit_id)
            admin.open_tab("tab-campaigns")
            admin.open_campaign_roster(campaign_id)
            roster_rows = admin.wait_for_roster_row(scout_profile_id)
            active_before_removal = _active_roster_rows(admin_token, campaign_id)
            shot = _screenshot(admin_page, "08-roster-shows-scout", evidence_dir, masks=admin.code_mask_locators())
            assert any(profile_key(row) == profile_key(scout_profile_id) for row in roster_rows), (
                f"the roster does not list {scout_profile_id}: {roster_rows}"
            )
            record(
                "The roster lists the joined Scout",
                "passed",
                {
                    "maskedCodeElements": _masked_code_elements(admin_page),
                    "rosterRows": roster_rows,
                    "activeRosterRows": len(active_before_removal),
                    "screenshot": shot,
                },
            )

            roster_row = admin.remove_roster_member(scout_profile_id)
            status_after_removal = admin.wait_for_roster_removal(scout_profile_id)
            still_removable = admin.roster_can_remove(scout_profile_id)
            rows_after_removal = _roster_after_removal(admin_token, campaign_id, scout_profile_id)
            active_after_removal = [row for row in rows_after_removal if row.get("status") == "ACTIVE"]
            removed_rows = [row for row in rows_after_removal if row.get("status") == "REMOVED"]
            shot = _screenshot(admin_page, "09-roster-removal", evidence_dir, masks=admin.code_mask_locators())
            assert not still_removable, "the removed row still offers a removal control"
            assert not active_after_removal, f"the roster still holds ACTIVE rows: {active_after_removal}"
            assert any(
                profile_key(str(row.get("profileId"))) == profile_key(scout_profile_id) for row in removed_rows
            ), f"removal left no REMOVED history row for {scout_profile_id}: {rows_after_removal}"
            record(
                "The admin removes the Scout from the roster",
                "passed",
                {
                    "maskedCodeElements": _masked_code_elements(admin_page),
                    "activeRowsBeforeRemoval": len(active_before_removal),
                    "rosterStatusAfterRemoval": status_after_removal,
                    "activeRowsAfterRemoval": len(active_after_removal),
                    "removedHistoryRows": len(removed_rows),
                    "removedRow": roster_row,
                    "removedHistoryStillListed": True,
                    "screenshot": shot,
                },
            )

            admin.goto_unit(unit_id)
            admin.open_tab("tab-campaigns")
            status_after_close = admin.campaign_status(campaign_id)
            if status_after_close != "Closed":
                admin.close_campaign(campaign_id)
            status_after_close = admin.wait_for_campaign_status(campaign_id, "Closed")
            shot = _screenshot(admin_page, "10-campaign-closed", evidence_dir, masks=admin.code_mask_locators())
            assert status_after_close == "Closed", f"the Unit Campaign did not close: {status_after_close!r}"
            record(
                "The admin closes the Unit Campaign",
                "passed",
                {
                    "maskedCodeElements": _masked_code_elements(admin_page),
                    "statusAfterClose": status_after_close,
                    "screenshot": shot,
                },
            )

            admin.open_tab("tab-access")
            grants = admin.admin_account_ids()
            admin_account_id = artifacts.bare_account_id(_account_id_for(admin_token))
            other_grants = [account for account in grants if artifacts.bare_account_id(account) != admin_account_id]
            assert other_grants, f"the second admin's grant is not in the grant table: {grants}"
            grants_after = grants
            for account_id in other_grants:
                admin.revoke_admin_grant(account_id)
                grants_after = admin.wait_for_admin_grant_gone(account_id)
            server_grants = _await_grants_without(admin_token, unit_id, other_grants)
            alerts = admin_page.locator("[role='alert']").all_inner_texts()
            shot = _screenshot(admin_page, "11-grants-after-teardown", evidence_dir, masks=admin.code_mask_locators())
            assert len(grants_after) < len(grants), f"revoking {other_grants} left the grant table at {grants_after}"
            record(
                "Teardown revokes the second admin grant",
                "passed",
                {
                    "grantsBefore": grants,
                    "grantsAfter": grants_after,
                    "serverGrantsAfter": [
                        artifacts.bare_account_id(str(row.get("accountId"))) for row in server_grants
                    ],
                    "accessPanelAlerts": alerts or "none",
                    "activeRosterRowsAfterTeardown": len(active_after_removal),
                    "screenshot": shot,
                },
            )

        denial = _refuse_without_a_grant(_token_for(identities["outside"]), unit_id, campaign_id)
        assert unit_id not in denial["myUnits"], (
            f"myUnits leaked the Unit to an account with no grant: {denial['myUnits']}"
        )
        assert not denial["unit"]["data"], f"the unit query disclosed Unit {unit_id} to a caller with no grant"
        assert not denial["unitCampaignRoster"]["data"], (
            "the roster query disclosed roster data to a caller with no grant"
        )
        record(
            "An account with no grant is refused Unit data",
            "passed",
            {
                "outsideMyUnits": denial["myUnits"] or "none",
                "myUnitsErrors": denial["myUnitsErrors"] or "none",
                "unitQuery": denial["unit"]["errors"] or "returned no data",
                "rosterQuery": denial["unitCampaignRoster"]["errors"] or "returned no data",
            },
        )
    except Exception as exc:
        stopped = {"error": f"{type(exc).__name__}: {exc}", "lastStep": steps[-1]["name"] if steps else None}
        raise
    finally:
        _write_evidence(
            evidence_dir,
            {
                "dataId": lane["data_id"],
                "baseUrl": api.base_url(),
                "browserOrigin": os.environ.get("E2E_BASE_URL", ""),
                "poolId": api.pool_id(),
                "region": api.region(),
                "previewGroup": "show-sell-preview (retired by the wave-7 reveal; no fixture persona is placed in it)",
                "identities": [identity["email"] for identity in identities.values()],
                "lane": lane,
                "steps": steps,
                "stopped": stopped,
                "leftBehind": {
                    "what": (
                        f"Unit {created.get('unitId', 'not created')} and its Unit Campaign "
                        f"{created.get('unitCampaignId', 'not created')}; the fixture Scout profile and its own "
                        "campaign; the two fixture catalogs. Roster rows and the second admin grant are torn down "
                        "by the journey itself, and the Unit Campaign is left Closed."
                    ),
                    "reason": (
                        "Stage 1 ships no Unit or Unit Campaign delete, and catalogs are never deleted by "
                        "product decision. The fixture personas persist between runs and are refreshed by the "
                        "fixture script rather than removed (FIX-AC-09); removing the roster membership and the "
                        "second admin grant is what the application offers, and both are verified above."
                    ),
                },
            },
        )
        redactions = artifacts.redact_and_scan(evidence_dir, passwords=passwords, codes=codes)
        print(f"fixture codes redacted from artifacts: {redactions}")
