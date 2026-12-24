from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import secrets
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.show_sell_event_page import ShowSellEventPage
from tests.e2e.pages.show_sell_page import ShowSellPage, profile_key
from tests.e2e.show_sell_stage6_run_manifest import capture_deployed_app_config
from tests.e2e.utils import show_sell_evidence as evidence_artifacts
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_stage2_support as stage2
from tests.e2e.utils import show_sell_stage3_support as stage3
from tests.e2e.utils import show_sell_stage6_deploy as deploy_support
from tests.e2e.utils import show_sell_stage6_slice as slice6
from tests.e2e.utils.auth import login

__all__ = ["STEPS", "JourneyError", "main", "run_journey"]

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


def deployment_identity(app_url: str) -> dict[str, Any]:
    return deploy_support.deployment_identity(app_url)


class Sessions:
    def __init__(self, browser: Browser, evidence: Path) -> None:
        self._browser = browser
        self._evidence = evidence
        self._identities = api.qa_identities()
        self._contexts: dict[str, BrowserContext] = {}
        self._pages: dict[str, Page] = {}
        self._tokens: dict[str, str] = {}
        self.downloads: list[str] = []
        self.calls: list[dict[str, Any]] = []

    def page(self, persona: str) -> Page:
        if persona not in self._pages:
            identity = self._identities[PERSONA_OF[persona]]
            context = self._browser.new_context(viewport={"width": 1440, "height": 1000}, timezone_id=UNIT_TIMEZONE)
            context.on("download", lambda download: self.downloads.append(download.suggested_filename))
            page = context.new_page()
            login(page, identity["email"], identity["password"])
            context.tracing.start(title=f"stage6-{persona}", screenshots=False, snapshots=True, sources=False)
            page.on("response", self._observe)
            self._contexts[persona] = context
            self._pages[persona] = page
        return self._pages[persona]

    def _observe(self, response: Any) -> None:
        if "/graphql" not in response.url and response.request.method != "POST":
            return
        try:
            body = response.request.post_data or ""
            status = response.status
            answer = response.json()
            codes = sorted(
                {
                    str(err.get("extensions", {}).get("code") or err.get("errorType") or "")
                    for err in (answer.get("errors") or [])
                }
                - {""}
            )
            echoed = json.dumps(answer.get("data") or {}, separators=(",", ":"))[:240]
        except Exception:  # noqa: BLE001 - an unreadable response is still a call that happened
            body, status, codes, echoed = "", 0, [], ""
        operations = re.findall(r"(?:mutation|query)\s+([A-Za-z]+)", body)
        self.calls.append({"operations": operations, "status": status, "codes": codes, "answered": echoed})
        del self.calls[:-200]

    def calls_since(self, mark: int) -> list[dict[str, Any]]:
        return list(self.calls[mark:])

    def mark(self) -> int:
        return len(self.calls)

    def email_for(self, persona: str) -> str:
        return self._identities[PERSONA_OF[persona]]["email"]

    def token(self, persona: str) -> str:
        identity = self._identities[PERSONA_OF[persona]]
        self._tokens[persona] = api.sign_in(identity["email"], identity["password"], api.client_id(), api.region())
        return self._tokens[persona]

    def close(self) -> None:
        for persona, context in self._contexts.items():
            with contextlib.suppress(Exception):
                context.tracing.stop(path=str(self._evidence / f"trace-{persona}.zip"))
            context.close()
        self._contexts.clear()
        self._pages.clear()


class Journey:
    def __init__(self, clock: stage3.ScenarioClock, evidence: Path) -> None:
        self.clock = clock
        self.plan = slice6.slice_plan(clock)
        self.evidence = evidence
        self.manifest = slice6.IdVersionManifest()
        self.steps: list[dict[str, Any]] = []
        self._ids: dict[str, str] = {}
        self._signups: dict[str, dict[str, Any]] = {}
        self.sessions: Sessions
        self.keep = False
        self.run_manifest: dict[str, Any] = {}
        self.deployment: dict[str, Any] = {}
        self.deployment_start: dict[str, Any] = {}
        self.app_url: str = ""
        self.unit_timezone = UNIT_TIMEZONE
        self.walk_start = time.monotonic()

    def key(self, op: str, step: str = "") -> str:
        return f"stage6-{self.plan['lane']}-{op}" + (f"-{step}" if step else "")

    def record(self, step: str, **observed: Any) -> None:
        self.steps.append({"step": step, "atSeconds": round(time.monotonic() - self.walk_start), "observed": observed})
        print(f"[stage6] {step}: {json.dumps(observed, sort_keys=True, default=str)[:400]}", flush=True)

    def bind(self, ref: str, entity_id: str, *, version: int | None = None) -> None:
        self.manifest.record(ref, entity_id=entity_id, version=version)
        self._ids[ref] = entity_id

    def product_ids(self) -> dict[str, str]:
        data = api.gql(
            self.sessions.token("alex"),
            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["catalogProducts"],
            {"unitCampaignId": self._ids["unit-campaign"]},
        )
        products = ((data.get("unitCampaignCatalog") or {}).get("products")) or []
        return {str(row["productName"]): str(row["productId"]) for row in products}

    def positions(self) -> dict[str, dict[str, Any]]:
        payload = api.gql(
            self.sessions.token("alex"),
            stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"],
            {"unitCampaignId": self._ids["unit-campaign"]},
        )
        rows = list(((payload.get("inventoryPositions") or {}).get("items")) or [])
        problems = stage2.position_arithmetic_violations(rows)
        if problems:
            raise JourneyError(f"the deployed positions break §5.2: {problems}")
        return {str(row["productId"]): row for row in rows}

    def _wait_for_open_event(self, event_ref: str, cap_seconds: int = 900) -> tuple[str, int]:

        def detail() -> dict[str, Any]:
            return self.event_detail(event_ref)

        state, reads = self._read_until(
            lambda: str(detail().get("status") or ""),
            lambda status: status in ("ACTIVE", "ENDED", "REOPENED"),
            attempts=1,
        )
        started = time.monotonic()
        while state not in ("ACTIVE", "ENDED", "REOPENED"):
            remaining = (detail().get("startAt") or "").strip()
            if remaining:
                when = dt.datetime.fromisoformat(remaining.replace("Z", "+00:00"))
                pause = max(5.0, min((when - dt.datetime.now(dt.timezone.utc)).total_seconds() + 15.0, 120.0))
            else:
                pause = 30.0
            time.sleep(pause)
            reads += 1
            state = str(detail().get("status") or "")
            if time.monotonic() - started > cap_seconds:
                return state, reads
        return state, reads

    def _wait_for_closed_event(self, event_ref: str, cap_seconds: int = 900) -> tuple[str, int]:
        open_states = ("SCHEDULED", "ACTIVE")
        state, reads = self._read_until(
            lambda: str(self.event_detail(event_ref).get("status") or ""),
            lambda status: status not in open_states,
            attempts=1,
        )
        started = time.monotonic()
        while state in open_states:
            end_at = (self.event_detail(event_ref).get("endAt") or "").strip()
            if end_at:
                when = dt.datetime.fromisoformat(end_at.replace("Z", "+00:00"))
                pause = max(5.0, min((when - dt.datetime.now(dt.timezone.utc)).total_seconds() + 20.0, 120.0))
            else:
                pause = 30.0
            time.sleep(pause)
            reads += 1
            state = str(self.event_detail(event_ref).get("status") or "")
            if time.monotonic() - started > cap_seconds:
                return state, reads
        return state, reads

    def _page_status_reads(self, mark: int) -> list[str]:
        seen: list[str] = []
        for call in self.sessions.calls_since(mark):
            for match in re.finditer(r'"(?:status|eventStatus)":\s*"([A-Z_]+)"', str(call.get("answered", ""))):
                seen.append(f"{'/'.join(call.get('operations') or ['anon'])} -> {match.group(1)}")
        return seen[:12]

    @staticmethod
    def _row_status(page: Page, work_test_id: str) -> str:
        row = page.get_by_test_id("signup-status-" + work_test_id.removeprefix("work-minutes-"))
        return row.inner_text() if row.count() else "?"

    def _read_until(self, read: Any, is_ready: Any, attempts: int = 8) -> tuple[Any, int]:
        value = None
        for attempt in range(1, attempts + 1):
            value = read()
            if is_ready(value):
                return value, attempt
            time.sleep(1.5 * attempt)
        return value, attempts

    def event_detail(self, event_ref: str) -> dict[str, Any]:
        data = api.gql(
            self.sessions.token("alex"),
            stage3.STAGE_THREE_DOCUMENTS["showAndSell"],
            {"showAndSellId": self._ids[event_ref]},
        )
        payload = data.get("showAndSell") or {}
        if not payload:
            raise JourneyError(f"{event_ref} answers no Show & Sell to its own Unit Admin")
        return dict(payload)

    def _units_screen(self, persona: str) -> ShowSellPage:
        page = self.sessions.page(persona)
        show_sell = ShowSellPage(page)
        for attempt in range(3):
            try:
                show_sell.goto_units()
                return show_sell
            except Exception as exc:  # noqa: BLE001 - the landing page is retried, anything else is reported
                if attempt == 2:
                    raise
                self.record("units.screen.retry", persona=persona, reason=str(exc)[:160], url=page.url)
                with contextlib.suppress(Exception):
                    page.get_by_role("button", name="Go to Dashboard").click()
                    page.wait_for_timeout(3_000)
        raise JourneyError(f"the Unit screen never answered for {persona}")

    def step_unit(self) -> None:
        show_sell = self._units_screen("alex")
        unit = self.plan["unit"]
        created, _confirmed = show_sell.create_unit(
            unit_type=str(unit["type"]),
            unit_number=str(unit["number"]),
            city=str(unit["city"]),
            state=str(unit["state"]),
            display_name=str(unit["displayName"]),
        )
        if not created:
            raise JourneyError(f"the Unit create dialog answered no Unit id for {unit['displayName']}")
        self.bind("unit", created)
        stored = [row for row in _owned_units(self.sessions.token("alex")) if str(row.get("unitId")) == created]
        if not stored:
            raise JourneyError(f"the UI created Unit {created}, which `myUnits` does not answer to its creator")
        detail = api.gql(
            self.sessions.token("alex"),
            "query Zone($id: ID!) { unit(unitId: $id) { unitId timezone } }",
            {"id": created},
        )
        self.unit_timezone = str(((detail.get("unit") or {}).get("timezone")) or UNIT_TIMEZONE)
        self.record("unit", unitId=created, storedDisplayName=stored[0].get("displayName"), timezone=self.unit_timezone)

    def step_campaign(self) -> None:
        page = self.sessions.page("alex")
        show_sell = ShowSellPage(page)
        catalogs = CatalogsPage(page)
        catalog = self.plan["catalog"]
        catalogs.goto()
        catalogs.switch_to_my_catalogs()
        if not catalogs.has_catalog(str(catalog["name"]), timeout=5_000):
            catalogs.create_catalog(
                name=str(catalog["name"]),
                products=[
                    {"productName": str(product["name"]), "price": int(product["priceCents"]) / 100}
                    for product in catalog["products"].values()
                ],
            )
        self.bind("catalog", self._own_catalog_id(str(catalog["name"])))
        self.record("catalog.created", catalogId=self._ids["catalog"], catalogName=str(catalog["name"]))
        show_sell.goto_unit(self._ids["unit"])
        show_sell.open_tab("tab-campaigns")
        campaign_id, join_code = show_sell.create_campaign(
            str(self.plan["unitCampaign"]["name"]), "2026", str(catalog["name"])
        )
        if not campaign_id:
            raise JourneyError("the Unit Campaign create answered no id")
        self.bind("unit-campaign", campaign_id)
        self.bind(str(self.plan["unitCampaign"]["joinCodeRef"]), join_code)
        catalog_id, catalog_name = self._catalog_link()
        if catalog_name and catalog_name != str(self.plan["catalog"]["name"]):
            raise JourneyError(
                f"the Unit Campaign {self._ids.get('unit-campaign')} sells from catalog {catalog_name!r}, not "
                f"this attempt's {self.plan['catalog']['name']!r}; refusing to bind or delete {catalog_id}"
            )
        if not catalog_id:
            raise JourneyError(
                f"the Unit Campaign answers no catalogId for the catalog '{self.plan['catalog']['name']}' it was "
                f"created with; the row this walk wrote cannot be named for removal: {campaign_id}"
            )
        if catalog_id != self._ids["catalog"]:
            raise JourneyError(
                f"the Unit Campaign sells from catalog {catalog_id}, but this attempt created "
                f"{self._ids['catalog']}; the campaign is not linked to the row the teardown is carrying"
            )
        self.record("catalog.linked", catalogId=catalog_id, catalogName=catalog_name)
        rows = api.gql(
            self.sessions.token("alex"),
            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"],
            {"unitId": self._ids["unit"]},
        )
        stored = next(
            (
                row
                for row in (rows.get("unitCampaigns") or {}).get("items", [])
                if row.get("unitCampaignId") == campaign_id
            ),
            None,
        )
        if not stored:
            raise JourneyError(f"the UI created Unit Campaign {campaign_id}, which the Unit does not answer")
        self.record(
            "campaign", unitCampaignId=campaign_id, storedName=stored.get("campaignName"), joinCodeSeen=bool(join_code)
        )

    def _attempt_campaign_ids(self) -> list[str]:
        answered = api.gql(
            self.sessions.token("alex"),
            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"],
            {"unitCampaignId": str(self._ids["unit-campaign"])},
        )
        items = ((answered.get("unitCampaignRoster") or {}).get("items")) or []
        return sorted({str(row.get("campaignId")) for row in items if row.get("campaignId")})

    def _own_catalog_id(self, name: str) -> str:
        token = self.sessions.token("alex")
        rows = api.gql(token, _MY_CATALOGS, {}).get("listMyCatalogs") or []
        matches = [row for row in rows if str(row.get("catalogName") or "") == name and not row.get("isDeleted")]
        if len(matches) != 1:
            raise JourneyError(
                f"the catalog list for this account answers {len(matches)} live rows named {name!r}; the walk "
                f"will not guess which catalog it wrote: {[str(r.get('catalogId')) for r in rows]}"
            )
        return str(matches[0]["catalogId"])

    def _catalog_link(self) -> tuple[str, str]:
        answered = (
            api.gql(
                self.sessions.token("alex"),
                _CAMPAIGN_CATALOG,
                {"unitCampaignId": self._ids["unit-campaign"]},
            ).get("unitCampaignCatalog")
            or {}
        )
        return str(answered.get("catalogId") or ""), str(answered.get("catalogName") or "")

    def step_invite(self) -> None:
        admin_page = self.sessions.page("alex")
        show_sell = ShowSellPage(admin_page)
        show_sell.goto_unit(self._ids["unit"])
        show_sell.open_tab("tab-access")
        code = show_sell.create_invite()
        if not code:
            raise JourneyError("the invite dialog answered no code")
        self.bind("invite.casey", code)

        redeemer = ShowSellPage(self.sessions.page("casey"))
        redeemer.goto_units()
        redeemer.redeem_invite(code)

        admins = api.unit_admins(self.sessions.token("alex"), self._ids["unit"])
        expected_email = self.sessions.email_for("casey")
        granted = {str(row.get("email")): str(row.get("accountId")) for row in admins}
        if expected_email not in granted:
            raise JourneyError(f"the redemption was not stored: {self._ids['unit']} answers admins {admins!r}")
        self.bind("grant.casey", f"{self._ids['unit']}|{granted[expected_email]}")
        if len(admins) != 2 or {str(row.get("role")) for row in admins} != {"UNIT_ADMIN"}:
            raise JourneyError(
                f"the invite was meant to add one second Unit Admin to {self._ids['unit']}; it answers "
                f"{[(row.get('email'), row.get('role')) for row in admins]}"
            )
        self.record("invite", admins=sorted(str(row.get("email")) for row in admins), grant=self._ids["grant.casey"])

    def step_joins(self) -> None:
        scout_page = self.sessions.page("morgan")
        dashboard = DashboardPage(scout_page)
        dashboard.goto()
        dashboard.wait_for_loading()
        with contextlib.suppress(Exception):
            dashboard.wait_for_profiles_loaded(timeout=15_000)
        owned = {
            str(row.get("sellerName")): str(row.get("profileId"))
            for row in api.my_profiles(self.sessions.token("morgan"))
        }
        for scout, spec in self.plan["profiles"].items():
            name = str(spec["name"])
            if name not in owned:
                dashboard.create_profile(name)
            profile_id, seen = _wait_for_profile_id(self.sessions.token("morgan"), name)
            if not profile_id:
                raise JourneyError(
                    f"the profile named {name!r} is not answered to its owner after {len(seen)} reads ({sorted(seen)})"
                )
            self.bind(str(spec["ref"]), profile_id)
        for scout, spec in self.plan["campaigns"].items():
            profile_id = self._ids[str(self.plan["profiles"][scout]["ref"])]
            campaigns = CampaignPage(scout_page)
            campaigns.goto(profile_id)
            if not campaigns.has_campaign(str(spec["name"])):
                campaigns.create_campaign_first_catalog(str(spec["name"]), profile_id=profile_id)
            campaign_id = _campaign_id_named(self.sessions.token("morgan"), profile_id, str(spec["name"]))
            if not campaign_id:
                raise JourneyError(f"the Scout Campaign named {spec['name']!r} is not answered to its profile")
            self.bind(str(spec["ref"]), campaign_id)

        joined: list[str] = []
        joiner = ShowSellPage(scout_page)
        for scout, spec in self.plan["campaigns"].items():
            joined.append(self._join_after_a_re_read(joiner, scout))
        roster = api.unit_campaign_roster(self.sessions.token("alex"), self._ids["unit-campaign"])
        stored_profiles = {str(row.get("profileId")) for row in roster}
        missing = [
            scout
            for scout, spec in self.plan["profiles"].items()
            if spec["joined"] and self._ids[str(spec["ref"])] not in stored_profiles
        ]
        if missing:
            raise JourneyError(f"the roster does not answer these joins: {missing}")
        not_joined = [
            scout
            for scout, spec in self.plan["profiles"].items()
            if not spec["joined"] and self._ids[str(spec["ref"])] in stored_profiles
        ]
        if not_joined:
            raise JourneyError(f"profiles the slice kept out of the Unit Campaign joined anyway: {not_joined}")
        for scout, spec in self.plan["campaigns"].items():
            row = next(
                (r for r in roster if str(r.get("profileId")) == self._ids[str(self.plan["profiles"][scout]["ref"])]),
                {},
            )
            self.bind(f"membership.{scout}", str(row.get("membershipId") or row.get("campaignId") or ""))
        self.record("joins", joined=sorted(joined), rosterRows=len(roster))

    def _bare_profile(self, scout: str) -> str:
        stored = self._ids[str(self.plan["profiles"][scout]["ref"])]
        return stored.split("#", 1)[-1]

    def _wait_for_join_option(self, joiner: ShowSellPage, scout: str, attempts: int = 10) -> bool:
        wanted = profile_key(self._ids[str(self.plan["profiles"][scout]["ref"])])
        for attempt in range(attempts):
            offered = [
                profile_key(str(test_id).removeprefix("join-profile-option-"))
                for test_id in joiner.page.locator("[data-testid^='join-profile-option-']").evaluate_all(
                    "els => els.map(el => el.getAttribute('data-testid'))"
                )
            ]
            if wanted in offered:
                return True
            time.sleep(1.5)
        return False

    def _join_after_a_re_read(self, joiner: ShowSellPage, scout: str) -> str:
        last = ""
        for attempt in range(5):
            joiner.goto_join()  # noqa: PLR0401
            self._wait_for_join_option(joiner, scout)
            try:
                return str(
                    joiner.join_unit_campaign(
                        self._ids[str(self.plan["unitCampaign"]["joinCodeRef"])],
                        self._ids[str(self.plan["profiles"][scout]["ref"])],
                    )
                )
            except AssertionError as exc:
                if "picker is empty" not in str(exc):
                    raise
                last = str(exc)
                options = joiner.page.locator("[data-testid^='join-profile-option-']").count()
                stored = api.gql(
                    self.sessions.token("morgan"),
                    stage2.STAGE_TWO_SUPPORT_DOCUMENTS["scoutCampaigns"],
                    {"profileId": self._ids[str(self.plan["profiles"][scout]["ref"])]},
                )
                campaigns = (stored.get("listCampaignsByProfile") or {}).get("campaigns") or []
                self.record(
                    "joins.re-read",
                    scout=scout,
                    attempt=attempt,
                    offeredProfiles=options,
                    storedCampaigns=[
                        (str(c.get("campaignName"))[:24], c.get("isActive"), c.get("unitCampaignId")) for c in campaigns
                    ],
                )
                joiner.navigate("/")
                time.sleep(3.0 * (attempt + 1))
        raise JourneyError(f"the join picker stayed empty for {scout} across five reads: {last}")

    def step_receipt(self) -> None:
        page = self.sessions.page("alex")
        show_sell = ShowSellPage(page)
        show_sell.goto_unit_campaign(self._ids["unit"], self._ids["unit-campaign"])
        show_sell.open_stage_two_tab("tab-inventory")
        since = self.sessions.mark()
        product_ids = self.product_ids()
        for product_ref, product in self.plan["catalog"]["products"].items():
            named = product_ids.get(str(product["name"]), "")
            if not named:
                raise JourneyError(f"the campaign catalog does not answer the slice's product {product['name']!r}")
            self._ids[f"product.{product_ref}"] = named
        for line in self.plan["receipts"]["lines"]:
            name = str(self.plan["catalog"]["products"][line["product"]]["name"])
            observed = _record_receipt_through_ui(
                page, name=name, quantity=int(line["quantity"]), evidence=self.evidence
            )
            calls = self.sessions.calls_since(since)
            self.record("receipt.dialog", product=name, calls=calls, **observed)
            since = self.sessions.mark()
        expected = {
            self._ids[f"product.{line['product']}"]: int(line["quantity"]) for line in self.plan["receipts"]["lines"]
        }

        def balance() -> dict[str, int]:
            rows = self.positions()
            return {pid: int((rows.get(pid) or {}).get("kernelPhysicalQty") or 0) for pid in expected}

        observed, reads = self._read_until(balance, lambda value: value == expected)
        if observed != expected:
            raise JourneyError(
                f"the receipt dialog wrote the wrong balance after {reads} reads: "
                f"expected {expected}, stored {observed}"
            )
        self.record("receipt", positions=observed, reads=reads)
        self.record(
            "balances.opening",
            positions={pid: dict(row) for pid, row in self.positions().items()},
            custody=_custody_balances(self.sessions.token("alex"), self._ids["unit-campaign"]),
        )

    def _custody_key(self, product: str, profile: str) -> str:
        return f"{profile_key(self._ids[f'profile.{profile}'])}|{self._ids[f'product.{product}']}"

    def step_custody(self) -> None:
        for entry in self.plan["custody"]:
            product_id = self._ids[f"product.{entry['product']}"]
            free = _as_int((self.positions().get(product_id) or {}).get("unassignedKernelQty"))
            over = int(entry["quantity"]) + free + 1
            try:
                api.gql(
                    self.sessions.token("alex"),
                    stage2.STAGE_TWO_DOCUMENTS["issueStockToScout"],
                    {
                        "input": stage2.issue_input(
                            self._ids["unit-campaign"],
                            self._ids[f"campaign.{entry['profile']}"],
                            self._ids[f"profile.{entry['profile']}"],
                            product_id,
                            over,
                            idempotency_key=self.key("custody-over", f"{entry['profile']}-{entry['product']}"),
                        )
                    },
                )
                raise JourneyError(
                    f"issueStockToScout accepted {over} of {entry['product']} for {entry['profile']} when only "
                    f"{free} is unassigned on the campaign; an over-issue that commits silently is a negative "
                    f"balance waiting to happen"
                )
            except JourneyError:
                raise
            except Exception as exc:  # noqa: BLE001 - the refusal is the product's sentence, quoted
                self.record(
                    "custody.overIssuedRefused",
                    profile=entry["profile"],
                    product=entry["product"],
                    unassigned=free,
                    asked=over,
                    refused=str(exc)[:240],
                )
            after_over = _as_int((self.positions().get(product_id) or {}).get("unassignedKernelQty"))
            if after_over != free:
                raise JourneyError(
                    f"the refused over-issue still moved the position for {entry['product']}: {free} -> {after_over}"
                )
            payload = api.gql(
                self.sessions.token("alex"),
                stage2.STAGE_TWO_DOCUMENTS["issueStockToScout"],
                {
                    "input": stage2.issue_input(
                        self._ids["unit-campaign"],
                        self._ids[f"campaign.{entry['profile']}"],
                        self._ids[f"profile.{entry['profile']}"],
                        self._ids[f"product.{entry['product']}"],
                        int(entry["quantity"]),
                        idempotency_key=self.key("custody", f"{entry['profile']}-{entry['product']}"),
                    )
                },
            )
            if payload.get("issueStockToScout") is None:
                raise JourneyError(f"issueStockToScout answered no payload for {entry['profile']}")
        balances = api.gql(
            self.sessions.token("alex"),
            stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"],
            {"unitCampaignId": self._ids["unit-campaign"]},
        )
        stored = {
            (str(row.get("profileId")), str(row.get("productId"))): int(row.get("withScoutQty") or 0)
            for row in (balances.get("scoutCustodyBalances") or {}).get("items", [])
        }
        for entry in self.plan["custody"]:
            held = stored.get((self._ids[f"profile.{entry['profile']}"], self._ids[f"product.{entry['product']}"]), 0)
            if held != int(entry["quantity"]):
                raise JourneyError(
                    f"custody for {entry['profile']} / {entry['product']} reads {held}, not exactly "
                    f"{entry['quantity']}: an over-issue that stuck would look like a plan the walk met"
                )
            issues = [
                row
                for row in self._movement_rows().values()
                if str(row.get("movementType")) == "SCOUT_ISSUE"
                and str(row.get("profileId") or "").endswith(
                    str(self._ids[f"profile.{entry['profile']}"]).split("#")[-1]
                )
                and str(row.get("productId")) == self._ids[f"product.{entry['product']}"]
            ]
            if len(issues) != 1 or _as_int(issues[0].get("withScoutDelta")) != int(entry["quantity"]):
                raise JourneyError(
                    f"the custody write for {entry['profile']} / {entry['product']} is not one attributed "
                    f"SCOUT_ISSUE row of {entry['quantity']}: {[(r.get('movementType'), r.get('withScoutDelta'), r.get('profileId')) for r in issues]}"
                )
            if held < int(entry["quantity"]):
                raise JourneyError(
                    f"custody for {entry['profile']} / {entry['product']} reads {held}, not {entry['quantity']}"
                )
        self.record("custody", balances={f"{k[0][:8]}/{k[1][:8]}": v for k, v in stored.items()})

    def step_event(self) -> None:
        page = self.sessions.page("alex")
        events = ShowSellEventPage(page)
        events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
        for name, spec in self.plan["events"].items():
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            events.open_create_dialog()
            events.set_event_field("event-location-input", str(spec["location"]))
            events.set_event_field("event-address-input", str(spec["location"]))
            events.set_event_field("event-start-input", _datetime_local(str(spec["start"]), self.unit_timezone))
            events.set_event_field("event-end-input", _datetime_local(str(spec["end"]), self.unit_timezone))
            if spec.get("weOweEnabled"):
                switch = page.get_by_test_id("event-we-owe-switch")
                switch.click()
                page.wait_for_function(
                    "() => document.querySelector('[data-testid=\"event-we-owe-switch\"] input')?.checked === true",
                    timeout=5_000,
                )
                checked = switch.evaluate("el => el.querySelector('input')?.checked === true")
                if not checked:
                    raise JourneyError(
                        f"{name} was asked to offer We Owe and the control answers off: "
                        f"{switch.evaluate('el => el.outerHTML')[:200]}"
                    )
            want_split = str(spec.get("splitMethod") or "")
            shown_split = self._choose_split(page, want_split) if want_split else ""
            if want_split and shown_split.strip() != _SPLIT_LABELS[want_split]:
                raise JourneyError(
                    f"{name} was asked to split by {want_split} and the dialog shows {shown_split!r}; "
                    f"the helper line says {page.get_by_test_id('event-split-select').all_inner_texts()}"
                )
            typed = {
                test_id: page.get_by_test_id(test_id).input_value()
                for test_id in ("event-location-input", "event-address-input", "event-start-input", "event-end-input")
            }
            self.record("event.draft", name=name, typed=typed, splitMethod=want_split, splitShown=shown_split)
            events.submit_create()
            page.wait_for_timeout(1_200)
            event_id, reads = self._read_until(
                lambda: _event_named(self.sessions.token("alex"), self._ids["unit-campaign"], str(spec["location"])),
                bool,
            )
            if not event_id:
                listed = [
                    (row.get("location"), row.get("startAt"))
                    for row in _events_listed(self.sessions.token("alex"), self._ids["unit-campaign"])
                ]
                raise JourneyError(
                    f"the create dialog wrote no event at {spec['location']!r}: the campaign answers {listed}, "
                    f"the screen said {page.locator('[role=alert]').all_inner_texts()}"
                )
            self.bind(str(spec["ref"]), event_id)
            events.open_event(event_id)
            self.record("event", name=name, eventStatus=events.detail_status(), eventVersion=events.detail_version())

    @staticmethod
    def _choose_split(page: Page, method: str) -> str:
        page.locator("[data-testid='event-split-select'] .MuiSelect-select").click()
        page.get_by_role("option", name=_SPLIT_LABELS[method], exact=True).click()
        page.wait_for_timeout(400)
        return page.locator("[data-testid='event-split-select'] .MuiSelect-select").inner_text()

    def step_slots(self) -> None:
        page = self.sessions.page("alex")
        events = ShowSellEventPage(page)
        for entry in self.plan["slots"]:
            spec = self.plan["events"][str(entry["event"])]
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            events.open_event(self._ids[str(spec["ref"])])
            events.open_tab("tab-slots")
            events.add_slot(str(entry["label"]), int(entry["capacity"]))
            detail = self.event_detail(str(spec["ref"]))
            slots = list(detail.get("slots") or [])
            if len(slots) < 1:
                raise JourneyError(f"the slot board wrote no slot on {entry['event']}")
            slot = next(row for row in slots if str(row.get("label")) == str(entry["label"]))
            self.bind(f"slot.{entry['event']}", str(slot["slotId"]), version=int(slot.get("version") or 0))
            self.record(
                "slots",
                event=entry["event"],
                slotIds=[str(row.get("slotId")) for row in slots],
                capacity=slot.get("capacity"),
            )

    def step_allocations(self) -> None:
        page = self.sessions.page("alex")
        events = ShowSellEventPage(page)
        expected: dict[str, dict[str, int]] = {}
        for entry in self.plan["allocations"]:
            spec = self.plan["events"][entry["event"]]
            event_id = self._ids[str(spec["ref"])]
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            events.open_event(event_id)
            events.open_tab("tab-allocations")
            product_id = self._ids["product." + str(entry["product"])]
            quantity = int(entry["quantity"])
            page.get_by_test_id(f"allocation-target-{product_id}").fill(str(quantity))
            events.save_allocations()
            assigned = stage3.assigned_by_product(list(self.event_detail(str(spec["ref"])).get("allocations") or []))
            expected.setdefault(str(entry["event"]), {})[product_id] = quantity
            want = dict(expected[str(entry["event"])])
            if assigned != want:
                raise JourneyError(f"the allocation tab stored {assigned} for {entry['event']}, wanted {want}")
        positions_after_allocations = self.positions()
        want_assigned: dict[str, int] = {}
        for entry in self.plan["allocations"]:
            want_assigned[self._ids[f"product.{entry['product']}"]] = want_assigned.get(
                self._ids[f"product.{entry['product']}"], 0
            ) + int(entry["quantity"])
        wrong_assigned = {
            pid: (_as_int((positions_after_allocations.get(pid) or {}).get("assignedKernelQty")), want)
            for pid, want in want_assigned.items()
            if _as_int((positions_after_allocations.get(pid) or {}).get("assignedOpenQty")) != want
        }
        if wrong_assigned:
            raise JourneyError(
                f"after the allocations the campaign's assigned balances are not what the slice wrote "
                f"(stored, expected): {wrong_assigned}"
            )
        self.record("stock.afterAllocations", positions=positions_after_allocations, assigned=want_assigned)
        self.record(
            "allocations",
            assignedByEvent={
                name: _assigned_by_event(
                    self.sessions.token("alex"),
                    self._ids["unit-campaign"],
                    self._ids[str(self.plan["events"][name]["ref"])],
                )
                for name in self.plan["events"]
            },
        )

    def step_signups(self) -> None:
        scout_page = self.sessions.page("morgan")
        for entry in self.plan["signups"]:
            scout = entry["profile"]
            spec = self.plan["events"][str(entry["event"])]
            slot_id = self._ids[f"slot.{entry['event']}"]
            scout_page.goto(
                f"{os.environ['E2E_BASE_URL']}/show-sell/campaigns/{self._ids['unit-campaign']}/opportunities"
            )
            scout_page.wait_for_timeout(2_500)
            present = {
                test_id: scout_page.get_by_test_id(test_id).count()
                for test_id in (
                    "profile-picker",
                    "not-on-roster",
                    "signup-notice",
                    "no-slots-offered",
                    f"opportunity-{self._ids[str(spec['ref'])]}",
                )
            }
            (self.evidence / f"opportunities-{scout}.html").write_text(scout_page.content(), encoding="utf-8")
            scout_page.screenshot(path=str(self.evidence / f"opportunities-{scout}.png"), full_page=True)
            self.record("signups.screen", scout=scout, present=present, url=scout_page.url)
            scout_page.get_by_test_id("profile-picker").click()
            option = scout_page.get_by_test_id(f"profile-option-{self._ids[f'profile.{scout}']}")
            for _ in range(4):
                if option.count():
                    break
                scout_page.reload(wait_until="networkidle")
                scout_page.get_by_test_id("profile-picker").click()
            offered = scout_page.locator("[data-testid^='profile-option-']").evaluate_all(
                "els => els.map(el => el.getAttribute('data-testid'))"
            )
            self.record(
                "signups.picker",
                scout=scout,
                wanted=str(option.first.get_attribute("data-testid")),
                offered=offered[:12],
            )
            option.first.click()
            scout_page.get_by_test_id(f"take-{slot_id}").click()
            with contextlib.suppress(Exception):
                scout_page.get_by_test_id("signup-notice").wait_for(state="visible", timeout=10_000)
            taken = _signups(self.sessions.token("alex"), self._ids[str(spec["ref"])])
            if not any(
                str(row.get("profileId")).split("#")[-1] == profile_key(self._ids[f"profile.{scout}"]) for row in taken
            ):
                self.record(
                    "signups.refused",
                    scout=scout,
                    event=entry["event"],
                    roster=[(row.get("profileId"), row.get("slotId"), row.get("status")) for row in taken],
                    notices=scout_page.get_by_test_id("signup-notice").all_inner_texts(),
                    alerts=scout_page.locator("[role='alert']").all_inner_texts(),
                    offers=scout_page.locator("[data-testid^='take-']").evaluate_all(
                        "els => els.map(el => [el.getAttribute('data-testid'), el.disabled, el.getAttribute('aria-disabled')])"
                    ),
                    url=scout_page.url,
                )
                scout_page.screenshot(
                    path=str(self.evidence / f"signup-refused-{scout}-{entry['event']}.png"), full_page=True
                )
                raise JourneyError(
                    f"{scout} clicked take-{slot_id} on {entry['event']} and the roster still answers "
                    f"{[(row.get('profileId'), row.get('slotId')) for row in taken]}: the screen said "
                    f"{scout_page.get_by_test_id('signup-notice').all_inner_texts() + scout_page.locator('[role=alert]').all_inner_texts()}"
                )
        for event_name in sorted({str(entry["event"]) for entry in self.plan["signups"]}):
            event_id = self._ids[str(self.plan["events"][event_name]["ref"])]
            signups = _signups(self.sessions.token("alex"), event_id)
            wanted = sum(1 for entry in self.plan["signups"] if str(entry["event"]) == event_name)
            if len(signups) != wanted:
                raise JourneyError(
                    f"the Scout view wrote {len(signups)} signups on {event_name}, the slice declared {wanted}"
                )
            for row in signups:
                self._signups[str(row.get("profileId"))] = row
            self.record(
                "signups",
                event=event_name,
                rows={
                    k: row.get(k) for k in ("slotId", "profileId", "campaignId", "status", "version") for row in signups
                },
            )

    def step_work(self) -> None:
        for event_name in sorted({str(entry["event"]) for entry in self.plan["signups"]}):
            self._confirm_work(event_name)

    def _confirm_work(self, event_name: str) -> None:
        page = self.sessions.page("alex")
        spec = self.plan["events"][event_name]
        event_id = self._ids[str(spec["ref"])]
        events = ShowSellEventPage(page)
        events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
        events.open_event(event_id)
        since = self.sessions.mark()
        events.open_tab("tab-signups")
        if str(self.event_detail(str(spec["ref"])).get("status") or "") == "SCHEDULED":
            started_state, started_reads = self._wait_for_open_event(str(spec["ref"]))
            self.record("work.status", event=event_name, status=started_state, reads=started_reads)
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            events.open_event(event_id)
            events.open_tab("tab-signups")
        board = page.locator("[data-testid^='work-minutes-']").first
        with contextlib.suppress(Exception):
            board.wait_for(state="visible", timeout=15_000)
        if not board.is_editable():
            open_state, waited = self._wait_for_open_event(str(spec["ref"]))
            self.record("work.status", event=open_state, reads=waited)
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            events.open_event(event_id)
            events.open_tab("tab-signups")
            with contextlib.suppress(Exception):
                page.locator("[data-testid^='work-minutes-']").first.wait_for(state="visible", timeout=15_000)
        with contextlib.suppress(Exception):
            page.locator("[data-testid^='work-minutes-']").first.wait_for(state="visible", timeout=20_000)
        drawn = page.locator("[data-testid^='work-minutes-']").evaluate_all(
            "els => els.map(el => el.getAttribute('data-testid'))"
        )
        if not drawn:
            (self.evidence / "work-board.html").write_text(page.content(), encoding="utf-8")
            page.screenshot(path=str(self.evidence / "work-board.png"), full_page=True)
            everywhere = page.evaluate(
                "() => [...document.querySelectorAll('[data-testid]')].map(el => el.getAttribute('data-testid'))"
            )
            detail = self.event_detail(str(spec["ref"]))
            locked = page.get_by_test_id("work-locked-note").all_inner_texts()
            raise JourneyError(
                f"the work board drew no minutes rows on {page.url}: event status {detail.get('status')}, "
                f"the screen's lock note is {locked}, "
                f"the signups carry {[(row.get('slotId'), row.get('profileId'), row.get('status')) for row in _signups(self.sessions.token('alex'), event_id)]}, "
                f"the screen carries {sorted(set(test_id.split('-')[0] for test_id in everywhere))}, "
                f"{sorted(test_id for test_id in everywhere if 'work' in test_id or 'signup' in test_id)}"
            )
        for entry in (e for e in self.plan["signups"] if str(e["event"]) == event_name):
            wanted = profile_key(self._ids["profile." + str(entry["profile"])])
            named = [test_id for test_id in drawn if test_id.split("#")[-1] == wanted]
            if not named:
                raise JourneyError(f"the work board drew no row for {wanted}; it drew {drawn}")
            try:
                page.get_by_test_id(named[0]).fill(str(int(entry.get("minutes") or SLOT_MINUTES)))
            except PlaywrightTimeout as exc:
                state = page.get_by_test_id(named[0]).evaluate(
                    "el => ({disabled: el.disabled, readOnly: el.readOnly, value: el.value})"
                )
                raise JourneyError(
                    f"the work board will not take minutes for {wanted}: input {state}, "
                    f"board note {page.get_by_test_id('work-locked-note').all_inner_texts()}, "
                    f"event {self.event_detail(str(spec['ref'])).get('status')}, "
                    f"row status {self._row_status(page, named[0])}, "
                    f"what the screens themselves were told: {self._page_status_reads(since)}"
                ) from exc
        since_save = self.sessions.mark()
        try:
            saved = events.confirm_work()
        except PlaywrightTimeout as exc:
            page.screenshot(path=str(self.evidence / "work-save.png"), full_page=True)
            drawn = page.evaluate(ALL_TEST_IDS_JS)
            raise JourneyError(
                f"the work save answered no count: notes {page.get_by_test_id('work-locked-note').all_inner_texts()}, "
                f"alerts {page.locator('[role=alert]').all_inner_texts()}, "
                f"board ids {sorted(t for t in drawn if 'work' in t)}, "
                f"calls {[(c.get('operations'), c.get('status'), c.get('codes'), str(c.get('answered'))[:160]) for c in self.sessions.calls_since(since_save)]}"
            ) from exc

        signups = _signups(self.sessions.token("alex"), event_id)
        minutes = {str(row.get("profileId")): int(row.get("actualMinutes") or 0) for row in signups}
        wanted = {
            self._ids[f"profile.{entry['profile']}"]: int(entry.get("minutes") or SLOT_MINUTES)
            for entry in self.plan["signups"]
            if str(entry["event"]) == event_name
        }
        if minutes != wanted:
            raise JourneyError(f"the work board stored {minutes}, wanted {wanted}")
        self.record("work", savedCount=saved, minutes={k[:8]: v for k, v in minutes.items()})

    def step_sale(self) -> None:
        codes = self._payment_codes()
        written: dict[str, int] = {}
        for sale in self.plan["sales"]:
            event_name = str(sale["event"])
            ref = str(self.plan["events"][event_name]["ref"])
            event_id = self._ids[ref]
            detail = self.event_detail(ref)
            page = self.sessions.page("alex")
            events = ShowSellEventPage(page)
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            events.open_event(event_id)
            events.open_tab("tab-sales")
            events.open_sale_entry()
            locked = events.sale_locked_note()
            if locked:
                raise JourneyError(f"the sales desk will not take {sale['buyer']} on {event_name}: {locked}")
            page.get_by_test_id("sale-at").fill(_datetime_local(_middle_of(detail), self.unit_timezone))
            name = str(self.plan["catalog"]["products"][sale["product"]]["name"])
            page.locator("[data-testid='sale-line-product-0'] .MuiSelect-select").click()
            page.get_by_role("option", name=re.compile(re.escape(name))).click()
            page.get_by_test_id("sale-line-immediate-0").fill(str(int(sale["quantity"])))
            if int(sale.get("weOwe", 0)) > 0:
                page.get_by_test_id("sale-line-weowe-0").fill(str(int(sale["weOwe"])))
                if page.get_by_test_id("sale-line-weowe-0").input_value() != str(int(sale["weOwe"])):
                    raise JourneyError(
                        f"{event_name} refused the owed quantity: the desk shows "
                        f"{page.get_by_test_id('sale-line-weowe-0').input_value()!r} for {sale['product']}, "
                        f"notes {page.locator('[role=alert]').all_inner_texts()}"
                    )
            page.get_by_test_id("sale-buyer-name").fill(_buyer_name(str(sale["buyer"])))
            self._choose_payment(page, f"payment-method-{codes[str(sale['payment'])]}")
            page.get_by_test_id("save-sale").click()
            page.wait_for_timeout(1_500)
            errors = page.locator("[role=alert]").all_inner_texts()
            written[event_name] = written.get(event_name, 0) + 1
            desk = events.sale_rows()
            if len(desk) != written[event_name]:
                raise JourneyError(
                    f"the desk lists {len(desk)} sales after {written[event_name]} saves for {sale['buyer']}: "
                    f"the form said {events.sale_entry_error()!r}, the screen said {errors}"
                )
            self.record("sale", buyer=sale["buyer"], event=event_name, deskRows=desk, alerts=errors)
        for name, spec in self.plan["events"].items():
            rows = _sales(self.sessions.token("alex"), self._ids[str(spec["ref"])])
            if rows:
                self.bind(f"sales.{name}", ",".join(sorted(str(row.get("saleId")) for row in rows)))
            self.record("sales.read", event=name, checked=self._compare_stored_sales(name, rows, codes))
            named = {_buyer_name(str(entry["buyer"])): str(entry["buyer"]) for entry in self.plan["sales"]}
            for row in rows:
                key = named.get(str(row.get("buyerName")))
                if key:
                    self.bind(f"sale.{name}.{key}", str(row.get("saleId")), version=_as_int(row.get("revision")))

        self.record("stock.afterSales", positions=self.positions())

    def _compare_stored_sales(
        self, event_name: str, rows: list[dict[str, Any]], codes: Mapping[str, str]
    ) -> list[dict[str, Any]]:
        products = self.plan["catalog"]["products"]
        checked: list[dict[str, Any]] = []
        for entry in self.plan["sales"]:
            if str(entry["event"]) != event_name:
                continue
            buyer = _buyer_name(str(entry["buyer"]))
            product = products[str(entry["product"])]
            matches = [row for row in rows if str(row.get("buyerName")) == buyer]
            if len(matches) != 1:
                raise JourneyError(
                    f"{event_name}: exactly one stored sale is expected for {buyer!r}, the ledger answers "
                    f"{[(row.get('saleId'), row.get('buyerName'), row.get('totalCents')) for row in matches]}"
                )
            row = matches[0]
            lines = list(row.get("lineItems") or [])
            if len(lines) != 1:
                raise JourneyError(
                    f"{event_name}: the sale for {buyer!r} stores {len(lines)} line items; this attempt "
                    f"entered exactly one ({entry['product']})"
                )
            line = lines[0]
            quantity, owed, price = int(entry["quantity"]), int(entry.get("weOwe", 0)), int(product["priceCents"])
            want_code = str(codes[str(entry["payment"])])
            numeric = {
                "totalCents": (_as_int(row.get("totalCents")), (quantity + owed) * price),
                "immediateQty": (_as_int(line.get("immediateQty")), quantity),
                "weOweQty": (_as_int(line.get("weOweQty")), owed),
                "unitPriceCentsSnapshot": (_as_int(line.get("unitPriceCentsSnapshot")), price),
                "revision": (_as_int(row.get("revision")), 1),
            }
            text = {
                "productId": (str(line.get("productId")), str(self.product_ids().get(str(product["name"]), ""))),
                "methodCode": (str((row.get("paymentMethodSnapshot") or {}).get("methodCode")), want_code),
                "status": (str(row.get("status")), "ACTIVE"),
            }
            drift = {key: (got, want) for key, (got, want) in numeric.items() if got != want}
            drift.update({key: (got, want) for key, (got, want) in text.items() if got != want and want})
            if drift:
                raise JourneyError(
                    f"{event_name} stored a sale for {buyer!r} that is not the sale this attempt entered: "
                    f"{ {key: (got, want) for key, (got, want) in drift.items()} } (got, expected); "
                    f"stored row { {k: row.get(k) for k in ('saleId', 'totalCents', 'status', 'revision')} }"
                )
            checked.append(
                {
                    "buyer": buyer,
                    "saleId": str(row.get("saleId")),
                    "totalCents": _as_int(row.get("totalCents")),
                    "methodCode": want_code,
                    "status": "ACTIVE",
                    "revision": 1,
                }
            )
        return checked

    def _correct_a_sale(self, event_name: str) -> None:
        entry = next(e for e in self.plan["corrections"] if str(e["event"]) == event_name)
        page = self.sessions.page("alex")
        events = ShowSellEventPage(page)
        events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
        event_id = self._ids[str(self.plan["events"][event_name]["ref"])]
        events.open_event(event_id)
        events.open_tab("tab-sales")
        before = _sales(self.sessions.token("alex"), event_id)
        buyer = _buyer_name(str(entry["buyer"]))
        sale = next((row for row in before if str(row.get("buyerName")) == buyer), None)
        if sale is None:
            raise JourneyError(
                f"the desk lists no sale for {buyer!r} on {event_name}: it lists "
                f"{[(row.get('saleId'), row.get('buyerName'), row.get('totalCents')) for row in before]}"
            )
        correct = page.get_by_test_id(f"correct-sale-{sale.get('saleId')}")
        if not correct.count():
            raise JourneyError(
                f"the desk offers no correction for {sale.get('saleId')} while {event_name} is reopened; "
                f"the screen says {page.locator('[role=alert]').all_inner_texts()}"
            )
        if not correct.is_enabled():
            raise JourneyError(
                f"the desk will not open a correction for {sale.get('saleId')} on {event_name}: "
                f"the row says {page.get_by_test_id(f'sale-row-{sale.get("saleId")}').all_inner_texts()}, "
                f"the screen says {page.locator('[role=alert]').all_inner_texts()}, "
                f"the event is {self.event_detail(str(self.plan['events'][event_name]['ref'])).get('status')}, "
                f"its finalization answers {_finalizations(self.sessions.token('alex'), event_id)}"
            )
        events.open_correction(str(sale.get("saleId")))
        reason = page.get_by_test_id("correction-reason")
        reason.fill(str(entry["reason"]))
        if reason.input_value() != str(entry["reason"]):
            raise JourneyError(f"the correction form kept {reason.input_value()!r}, not the reason the walk typed")
        field = page.get_by_test_id("correction-buyer-name")
        field.fill(str(entry["name"]))
        if field.input_value() != str(entry["name"]):
            raise JourneyError(f"the correction form kept {field.input_value()!r}, the walk typed {entry['name']!r}")
        if not page.get_by_test_id("save-correction").is_enabled():
            raise JourneyError(
                f"the correction form will not save: {page.locator('[role=alert]').all_inner_texts()}, "
                f"notes {page.get_by_test_id('sale-correction-note').all_inner_texts() + page.get_by_test_id('correction-warnings').all_inner_texts()}"
            )
        events.save_correction()
        after = _sales(self.sessions.token("alex"), event_id)
        moved = next((row for row in after if str(row.get("saleId")) == str(sale.get("saleId"))), None)
        if moved is None or str(moved.get("buyerName")) != str(entry["name"]):
            raise JourneyError(
                f"the correction wrote no revision: {event_name} answers "
                f"{[(row.get('saleId'), row.get('buyerName'), row.get('totalCents')) for row in after]}"
            )
        if _as_int(moved.get("totalCents")) != _as_int(sale.get("totalCents")):
            raise JourneyError(
                f"a name correction moved the money: {_as_int(sale.get('totalCents'))} -> {_as_int(moved.get('totalCents'))}"
            )
        self.record(
            "correction",
            event=event_name,
            saleId=str(sale.get("saleId")),
            buyer=str(entry["name"]),
            totalCents=_as_int(moved.get("totalCents")),
            linesBefore=[(row.get("productId"), row.get("immediateQty")) for row in (sale.get("lineItems") or [])],
            linesAfter=[(row.get("productId"), row.get("immediateQty")) for row in (moved.get("lineItems") or [])],
        )

    @staticmethod
    def _answer_returns(page: Page) -> dict[str, str]:
        fields = page.locator("[data-testid^='return-actual-']").evaluate_all(
            "els => els.map(el => el.getAttribute('data-testid'))"
        )
        answered: dict[str, str] = {}
        for test_id in fields:
            product = str(test_id).removeprefix("return-actual-")
            expected = (page.get_by_test_id(f"return-expected-{product}").inner_text() or "0").strip()
            page.get_by_test_id(str(test_id)).fill(expected)
            answered[str(test_id)] = f"{expected} of {expected}"
        return answered

    @staticmethod
    def _confirm_cash_counted(page: Page) -> int:
        expected_text = page.get_by_test_id("cash-expected").inner_text()
        figure = re.search(r"[-+]?\d[\d,]*\.\d{2}", expected_text)
        dollars = figure.group(0).replace(",", "") if figure else "0.00"
        counted = int(round(float(dollars) * 100))
        page.get_by_test_id("cash-actual").fill(dollars)
        if page.get_by_test_id("cash-actual").input_value() != dollars:
            raise JourneyError(
                f"the cash card kept {page.get_by_test_id('cash-actual').input_value()!r}, the walk typed {dollars}"
            )
        return counted

    @staticmethod
    def _choose_payment(page: Page, test_id: str) -> None:
        for _ in range(3):
            page.locator("[data-testid='sale-payment-method'] .MuiSelect-select").click()
            with contextlib.suppress(Exception):
                page.locator("[role='listbox']").first.wait_for(state="visible", timeout=5_000)
            with contextlib.suppress(Exception):
                page.wait_for_function(
                    "() => document.querySelectorAll(\"[data-testid^='payment-method-']\").length > 0",
                    timeout=15_000,
                )
            option = page.get_by_test_id(test_id)
            if option.count():
                option.click()
                return
            page.keyboard.press("Escape")
        offered = page.locator("[data-testid^='payment-method-']").evaluate_all(
            "els => els.map(el => el.getAttribute('data-testid'))"
        )
        notes = page.locator("[data-testid='sale-entry-error']").all_inner_texts()
        raise JourneyError(
            f"the desk does not offer {test_id!r}; it offers {offered}, the form said {notes}, "
            f"the desk said {page.locator("[data-testid='sale-desk-error']").all_inner_texts()}"
        )

    def _payment_codes(self) -> dict[str, str]:
        token = self.sessions.token("alex")
        listed = api.gql(
            token,
            "query Methods($unitId: ID!) { unitPaymentMethods(unitId: $unitId) { paymentMethodId displayName isActive } }",
            {"unitId": self._ids["unit"]},
        )["unitPaymentMethods"]
        by_name = {str(row.get("displayName")): str(row.get("paymentMethodId")) for row in listed}
        codes: dict[str, str] = {}
        for key, spec in self.plan["paymentMethods"].items():
            display = str(spec["name"])
            if key == "cash":
                built_in = next((pid for name, pid in by_name.items() if name.upper() == "CASH"), "")
                if not built_in:
                    raise JourneyError(f"the Unit offers no built-in cash method; it lists {sorted(by_name)}")
                codes[key] = built_in
                continue
            method_id = by_name.get(display)
            if not method_id:
                created = api.gql(
                    token,
                    "mutation Add($input: CreateUnitPaymentMethodInput!) { createUnitPaymentMethod(input: $input) { paymentMethodId displayName isActive } }",
                    {
                        "input": {
                            "unitId": self._ids["unit"],
                            "displayName": display,
                            "idempotency": {"idempotencyKey": self.key("createPaymentMethod", key)},
                        }
                    },
                )["createUnitPaymentMethod"]
                method_id = str(created.get("paymentMethodId") or "")
                if not method_id:
                    raise JourneyError(f"createUnitPaymentMethod answered no id for {display!r}")
            self.bind(str(spec["ref"]), method_id)
            codes[key] = method_id if _is_builtin_method(method_id) else f"CUSTOM:{method_id}"
        self.record("paymentCodes", codes=codes)
        return codes

    def step_needs(self) -> None:
        name = str(next(sale["product"] for sale in self.plan["sales"] if int(sale.get("weOwe", 0)) > 0))
        product_id = self.product_ids().get(str(self.plan["catalog"]["products"][name]["name"]), "")
        if not product_id:
            raise JourneyError(f"the Council Needs oracle has no product id for {name}: {sorted(self.product_ids())}")
        event_id = self._ids[
            str(
                self.plan["events"][str(next(s["event"] for s in self.plan["sales"] if str(s["product"]) == name))][
                    "ref"
                ]
            )
        ]
        on_order = self._put_council_stock_on_order(name, product_id)
        readings: list[dict[str, Any]] = []
        for stage in ("sales", "kernelFulfillment", "councilFulfillment"):
            if stage == "kernelFulfillment":
                self._fulfill_we_owe(event_id, product_id, "KERNEL_STOCK", 0)
            if stage == "councilFulfillment":
                self._fulfill_we_owe(event_id, product_id, "EXTERNAL_COUNCIL", 1)
            position = self.positions().get(product_id, {})
            obligation = self._we_owe_obligation(event_id, product_id)
            demand = obligation["openQty"]
            figures = slice6.council_needs(
                demand_qty=demand,
                sellable_kernel_qty=_as_int(position.get("sellableKernelQty")),
                unassigned_kernel_qty=_as_int(position.get("unassignedKernelQty")),
                with_scout_qty=_as_int(position.get("withScoutQty")),
                council_on_order_qty=_as_int(position.get("councilOnOrderQty")),
            )
            want = next(row for row in self.plan["councilNeeds"] if str(row["after"]) == stage)
            observed = {
                "demand": demand,
                "sellable": _as_int(position.get("sellableKernelQty")),
                "unassigned": _as_int(position.get("unassignedKernelQty")),
                "onOrder": _as_int(position.get("councilOnOrderQty")),
                "physical": figures["physical"],
                "afterAssignments": figures["afterAssignments"],
            }
            self.record(
                "needs",
                stage=stage,
                product=name,
                observed=observed,
                shownSeparately={
                    "withScoutQty": _as_int(position.get("withScoutQty")),
                    "councilOnOrderQty": _as_int(position.get("councilOnOrderQty")),
                    "kernelPhysicalQty": _as_int(position.get("kernelPhysicalQty")),
                },
            )
            wrong = {
                k: (want[k], observed[k])
                for k in ("demand", "sellable", "unassigned", "physical", "afterAssignments")
                if int(want[k]) != observed[k]
            }
            if wrong:
                raise JourneyError(
                    f"Council Needs after {stage} is not the pair RPT-06 answers (expected, observed): {wrong}; "
                    f"position {position}, obligation {obligation}"
                )
            if _as_int(position.get("withScoutQty")) <= 0:
                raise JourneyError(
                    f"the Council Needs read for {name} sees withScoutQty {_as_int(position.get('withScoutQty'))}: "
                    f"with the owed product held wholly off the shelf, RPT-09's 'never subtracted' claim "
                    f"could not fail. The custody this slice issued: {self._custody_key('toffee', 'avery')}"
                )
            readings.append(observed)
        missing = [read for read in readings if int(read.get("onOrder", 0)) != slice6.COUNCIL_ON_ORDER_QTY]
        if missing:
            raise JourneyError(
                f"the Council put {on_order['quantity']} of {name} on order and these Needs readings did not "
                f"carry it (expected councilOnOrderQty {slice6.COUNCIL_ON_ORDER_QTY}): {missing}"
            )
        self.record("needs.ladder", readings=readings, onOrder=on_order["detail"])

    def _we_owe_obligation(self, event_id: str, product_id: str) -> dict[str, Any]:
        rows = (
            (
                api.gql(
                    self.sessions.token("alex"),
                    _WE_OWE,
                    {"unitCampaignId": self._ids["unit-campaign"], "showAndSellId": event_id, "productId": product_id},
                ).get("weOweObligations")
                or {}
            ).get("items")
        ) or []
        if not rows:
            raise JourneyError(f"no We Owe obligation was written for {product_id} on {event_id}")
        open_qty = sum(
            _as_int(r.get("originalQty")) - _as_int(r.get("fulfilledQty")) - _as_int(r.get("cancelledQty"))
            for r in rows
        )
        return {"rows": [dict(r) for r in rows], "openQty": open_qty}

    def _put_council_stock_on_order(self, product_ref: str, product_id: str) -> dict[str, Any]:
        try:
            answered = api.gql(
                self.sessions.token("alex"),
                "mutation OnOrder($input: AdjustCouncilOnOrderInput!) { adjustCouncilOnOrder(input: $input) "
                "{ productId councilOnOrderQty } }",
                {
                    "input": {
                        "unitCampaignId": self._ids["unit-campaign"],
                        "productId": product_id,
                        "quantityDelta": slice6.COUNCIL_ON_ORDER_QTY,
                        "reason": "Stage 6 acceptance: a non-zero on-order figure beside the Needs ladder",
                        "idempotency": {"idempotencyKey": self.key("adjustCouncilOnOrder", product_ref)},
                    }
                },
            )
            row = answered.get("adjustCouncilOnOrder") or {}
            if _as_int(row.get("councilOnOrderQty")) != slice6.COUNCIL_ON_ORDER_QTY:
                raise JourneyError(
                    f"the Council on-order write answered councilOnOrderQty={row.get('councilOnOrderQty')}, not "
                    f"{slice6.COUNCIL_ON_ORDER_QTY}, for product {product_id}: {row}"
                )
            return {"quantity": slice6.COUNCIL_ON_ORDER_QTY, "detail": f"adjusted to {row.get('councilOnOrderQty')}"}
        except JourneyError:
            raise
        except Exception as exc:  # noqa: BLE001 - a refused precondition is a failed run, in the product's words
            raise JourneyError(
                f"the Council Needs ladder needs a non-zero councilOnOrderQty to test RPT-09 with; "
                f"adjustCouncilOnOrder refused it: {exc}"
            ) from exc

    def _fulfill_we_owe(self, event_id: str, product_id: str, source: str, index: int) -> None:
        obligation = self._we_owe_obligation(event_id, product_id)
        row = obligation["rows"][0]
        entry = self.plan["weOweFulfillments"][index]
        if str(entry["source"]) != source:
            raise JourneyError(
                f"weOweFulfillments[{index}] names {entry['source']!r} and the walk asked for {source!r}: "
                f"the figures read after this write would come from the wrong source"
            )
        reserved = int(entry.get("reservedQty", 0))
        if reserved > 0:
            reserved_payload = api.gql(
                self.sessions.token("alex"),
                _RESERVE_WE_OWE,
                {
                    "weOweId": str(row.get("weOweId")),
                    "targetReservedQty": reserved,
                    "version": {"expectedVersion": _as_int(row.get("version"))},
                    "idempotency": {"idempotencyKey": self.key("setWeOweReservation", str(entry["source"]))},
                },
            )
            self.record(
                "weOwe.reserved",
                source=str(entry["source"]),
                payload=reserved_payload,
                position={
                    key: value for key, value in self.positions().get(product_id, {}).items() if key.endswith("Qty")
                },
            )
            row = dict(self._we_owe_obligation(event_id, product_id)["rows"][0])
        payload = api.gql(
            self.sessions.token("alex"),
            _FULFILL_WE_OWE,
            {
                "weOweId": str(row.get("weOweId")),
                "quantity": int(entry["quantity"]),
                "source": str(entry["source"]),
                "version": {"expectedVersion": _as_int(row.get("version"))},
                "idempotency": {"idempotencyKey": self.key("fulfillWeOwe", str(entry["source"]))},
            },
        )
        self.record(
            "weOwe.fulfilled", source=str(entry["source"]), openQtyBefore=obligation["openQty"], payload=payload
        )

    def _open_event_panel(self, events: ShowSellEventPage, event_id: str, event_name: str) -> None:
        for attempt in range(2):
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            try:
                events.open_event(event_id)
                events.open_tab("tab-finalization")
                return
            except PlaywrightTimeout:
                if attempt == 0:
                    continue
                page = events.page
                rows = [
                    (node.get_attribute("data-testid") or "").removeprefix("event-row-")
                    for node in page.locator("[data-testid^='event-row-']").all()
                ]
                page.screenshot(path=str(self.evidence / f"finalization-list-{event_name}.png"), full_page=True)
                (self.evidence / f"finalization-list-{event_name}.html").write_text(page.content(), encoding="utf-8")
                notes = (
                    page.locator("[role='alert']").all_inner_texts() + page.locator("[role='status']").all_inner_texts()
                )
                raise JourneyError(
                    f"the event list for {self._ids['unit-campaign']} never offered open-event-{event_id} "
                    f"({event_name}); it renders {rows} and says {notes} at {page.url}"
                ) from None

    def step_finalization(self) -> None:
        for state in self.plan["finalizationStates"]:
            event_name = str(state["event"])
            ref = str(self.plan["events"][event_name]["ref"])
            event_id = self._ids[ref]
            page = self.sessions.page("alex")
            events = ShowSellEventPage(page)
            self._open_event_panel(events, event_id, event_name)
            since = self.sessions.mark()
            observed = {"preview": _preview_of(events)}
            event_ref = str(self.plan["events"][event_name]["ref"])
            if str(self.event_detail(event_ref).get("status") or "") in ("SCHEDULED", "ACTIVE"):
                closed_state, waited = self._wait_for_closed_event(event_ref)
                self.record("finalization.wait", event=event_name, status=closed_state, reads=waited)
                self._open_event_panel(events, event_id, event_name)
            for sequence, want in enumerate(state["sequence"], start=1):
                events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
                events.open_event(event_id)
                events.open_tab("tab-finalization")
                if want == "FINALIZED":
                    if not getattr(self, "_forced_warning_done", False):
                        preview_body = api.gql(
                            self.sessions.token("alex"),
                            _FINALIZATION_PREVIEW_Q,
                            {"showAndSellId": event_id},
                        )["showAndSellFinalizationPreview"]
                        issues_body = list(preview_body.get("issues") or [])
                        if issues_body:
                            self._forced_warning_done = True
                            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
                            events.open_event(event_id)
                            events.open_tab("tab-finalization")
                            issues_loc = page.get_by_test_id("finalization-issues")
                            try:
                                issues_loc.first.wait_for(state="visible", timeout=20000)
                            except PlaywrightTimeout:
                                raise JourneyError(
                                    "the finalization panel never mounted its blockers warning within "
                                    f"20s although the preview names {[i.get('code') for i in issues_body]} "
                                    "- either the browser answer lost the issues the API just named, "
                                    "or the fetch is slower than the walk's bound"
                                )
                            counts = page.evaluate(_WARNINGS_LIVE_EVAL)
                            rendered = int(counts["rendered"])
                            announced = int(counts["announced"])
                            issues_texts = issues_loc.all_inner_texts()
                            rendered_all = (
                                issues_texts + page.locator("[role='alert'], [role='status']").all_inner_texts()
                            )
                            issues_live = issues_loc.get_attribute("aria-live") if issues_loc.count() else None
                            named = [
                                str(issue.get("message") or "")
                                for issue in issues_body
                                if any(str(issue.get("message") or "")[:40] in t for t in rendered_all)
                            ]
                            if not named:
                                raise JourneyError(
                                    "the preview named issues the panel never rendered as a warning: "
                                    f"preview {[i.get('code') for i in issues_body]} vs panel {rendered_all}"
                                )
                            if rendered < 1 or announced != rendered:
                                raise JourneyError(
                                    f"the rendered finalization warning is not announced: {rendered} rendered, "
                                    f"{announced} inside aria-live regions"
                                )
                            if issues_live != "polite":
                                raise JourneyError(
                                    f"the issues warning renders with aria-live={issues_live!r}, not polite"
                                )
                            self.record(
                                "finalization.guidance",
                                event=event_name,
                                phase="forced-warning",
                                warningsRendered=rendered,
                                warningsAnnounced=announced,
                                issuesPanelPresent=True,
                                issuesAriaLive=issues_live,
                                knownWarningNamed=",".join(sorted(str(i.get("code")) for i in issues_body)),
                                warningTexts=[t[:120] for t in issues_texts][:3],
                            )
                    typed = self._confirm_cash_counted(page)
                    returned = self._answer_returns(page)
                    rounding = self._answer_rounding(
                        page, event_name, _as_int(len([w for w in state["sequence"][:sequence] if w == "FINALIZED"]))
                    )
                    self.record(
                        "finalization.answers",
                        event=event_name,
                        countedCashCents=typed,
                        returnsAnswered=returned,
                        roundingAnswered=rounding,
                    )
                    since = self.sessions.mark()
                    if not page.get_by_test_id("finalize-event").is_enabled():
                        raise JourneyError(
                            f"{event_name} will not offer approval: "
                            f"issues {page.get_by_test_id('finalization-issues').all_inner_texts()}, "
                            f"notes {page.get_by_test_id('finalization-stale-note').all_inner_texts() + page.get_by_test_id('finalization-picture-stale-note').all_inner_texts()}, "
                            f"preview {observed.get('preview')}, "
                            f"unassigned {page.get_by_test_id('finalization-unassigned').all_inner_texts()}, "
                            f"roundingRemaining {page.get_by_test_id('rounding-remaining').all_inner_texts()}"
                        )
                    guidance_counts = page.evaluate(_WARNINGS_LIVE_EVAL)
                    warnings_rendered = int(guidance_counts["rendered"])
                    warnings_announced = int(guidance_counts["announced"])
                    issues_present = page.get_by_test_id("finalization-issues").count() > 0
                    issues_live = (
                        page.get_by_test_id("finalization-issues").get_attribute("aria-live")
                        if issues_present
                        else None
                    )
                    if issues_present and issues_live != "polite":
                        raise JourneyError(
                            "the finalization guidance warning renders without its accessible live "
                            f"region: aria-live={issues_live!r}"
                        )
                    if warnings_rendered and warnings_announced < warnings_rendered:
                        raise JourneyError(
                            f"the finalization panel renders {warnings_rendered} warning(s) and announces "
                            f"only {warnings_announced}"
                        )
                    self.record(
                        "finalization.guidance",
                        event=event_name,
                        sequence=sequence,
                        warningsRendered=warnings_rendered,
                        warningsAnnounced=warnings_announced,
                        issuesPanelPresent=issues_present,
                        issuesAriaLive=issues_live,
                        cashGuidance=page.get_by_test_id("cash-guidance").count() > 0,
                    )
                    reduce_rows_before = self._movement_rows()
                    reduce_positions_before = self.positions()
                    reduce_assigned_before = {
                        str(item["event"]): _assigned_by_event(
                            self.sessions.token("alex"),
                            self._ids["unit-campaign"],
                            self._ids[str(self.plan["events"][str(item["event"])]["ref"])],
                        )
                        for item in self.plan.get("reductions", [])
                        if str(item["sharesWith"]) == event_name and int(item["sequence"]) == sequence
                    }
                    events.finalize()
                elif want == "REOPENED":
                    chip = events.reopen()
                    reopened, reads = self._read_until(
                        lambda: str(self.event_detail(event_ref).get("status") or ""),
                        lambda seen: seen == "REOPENED",
                        attempts=6,
                    )
                    if reopened != "REOPENED":
                        notes = (
                            page.locator("[role='alert']").all_inner_texts()
                            + page.locator("[role='status']").all_inner_texts()
                        )
                        self.record(
                            "finalization.reopenRefused",
                            event=event_name,
                            chip=chip,
                            status=reopened,
                            reads=reads,
                            notes=notes,
                        )
                        self._open_event_panel(events, event_id, event_name)
                        chip = events.reopen()
                        reopened, reads = self._read_until(
                            lambda: str(self.event_detail(event_ref).get("status") or ""),
                            lambda seen: seen == "REOPENED",
                            attempts=6,
                        )
                    if reopened != "REOPENED":
                        raise JourneyError(
                            f"{event_name} would not reopen: the stored status reads {reopened!r} after two "
                            f"requests; the panel's chip said {chip!r} and its notes were "
                            f"{page.locator('[role=alert]').all_inner_texts() + page.locator('[role=status]').all_inner_texts()}"
                        )
                    self.record("finalization.reopened", event=event_name, chip=chip, reads=reads)
                    if any(str(entry["event"]) == event_name for entry in self.plan.get("corrections", [])):
                        self._correct_a_sale(event_name)
                else:
                    raise JourneyError(f"the slice does not know how to reach {want!r}")
                if want == "FINALIZED":
                    self._assert_finalization_reductions(
                        event_name, sequence, reduce_rows_before, reduce_positions_before, reduce_assigned_before
                    )
                want_status = _STORED_STATE[want]
                rows, _ = self._read_until(
                    lambda: _finalization_statuses(self.sessions.token("alex"), event_id),
                    lambda seen: bool(seen) and seen[-1][1] == want_status,
                    attempts=10,
                )
                if not rows or rows[-1][1] != want_status:
                    page.screenshot(
                        path=str(self.evidence / f"finalization-{event_name}-{sequence}.png"), full_page=True
                    )
                    (self.evidence / f"finalization-{event_name}-{sequence}.html").write_text(
                        page.content(), encoding="utf-8"
                    )
                    notes = (
                        page.locator("[role='alert']").all_inner_texts()
                        + page.locator("[role='status']").all_inner_texts()
                    )
                    panel = {
                        test_id: page.get_by_test_id(test_id).all_inner_texts()
                        for test_id in (
                            "finalization-state-chip",
                            "finalization-issues",
                            "finalization-stale-note",
                            "finalization-picture-stale-note",
                            "finalization-picture-moved",
                            "finalization-pool",
                            "finalization-expected-cash",
                            "finalization-unassigned",
                            "finalization-participants",
                            "finalization-version-note",
                            "cash-card",
                            "cash-expected",
                            "cash-discrepancy",
                            "cash-guidance",
                            "rounding-help-text",
                            "return-nothing-note",
                        )
                    }
                    raise JourneyError(
                        f"{event_name} answers {rows} after the panel was asked for {want}: "
                        f"the notes say {notes}, the panel shows {panel}, "
                        f"cash counted field {page.get_by_test_id('cash-actual').input_value()!r}, "
                        f"approve enabled {page.get_by_test_id('finalize-event').is_enabled()}, "
                        f"calls {[(c.get('operations'), c.get('status'), c.get('codes'), str(c.get('answered'))[:200]) for c in self.sessions.calls_since(since)]}"
                    )
                if want == "FINALIZED":
                    self._assert_shares(event_name, event_id)
                chip = _chip_text(page)
                versions: list[str] = []
                with contextlib.suppress(Exception):
                    events.open_tab("finalization-history-tab")
                    page.locator("[data-testid^='history-row-']").first.wait_for(state="visible", timeout=10_000)
                    versions = events.history_versions()
                    events.open_tab("tab-finalization")
                observed[f"step{sequence}"] = {"state": chip, "versions": versions}
                self.record(
                    "finalization", event=event_name, sequence=sequence, want=want, **observed[f"step{sequence}"]
                )
            finalizations = _finalizations(self.sessions.token("alex"), event_id)
            if len(finalizations) != len([w for w in state["sequence"] if w == "FINALIZED"]):
                raise JourneyError(
                    f"{event_name} records {[(f.get('versionNumber'), f.get('status')) for f in finalizations]}, "
                    f"the slice declared {state['sequence']}"
                )
            for record in finalizations:
                self.bind(
                    f"finalization.{event_name}.{record.get('versionNumber')}",
                    str(record.get("finalizationId")),
                    version=_as_int(record.get("versionNumber")),
                )
            self.record(
                "finalizations.read",
                event=event_name,
                rows=[
                    (
                        f.get("versionNumber"),
                        f.get("status"),
                        f.get("approvedAt"),
                        f.get("previousFinalizationId"),
                    )
                    for f in finalizations
                ],
            )
        if not getattr(self, "_forced_warning_done", False):
            raise JourneyError(
                "no event in this walk rendered a finalization warning for the accessibility probe: "
                "every event answered an issue-free panel"
            )

    def _movement_rows(self) -> dict[str, dict[str, Any]]:
        rows: dict[str, dict[str, Any]] = {}
        cursor: str | None = None
        for _ in range(20):
            payload = api.gql(
                self.sessions.token("alex"),
                _MOVEMENT_ROWS,
                {"unitCampaignId": self._ids["unit-campaign"], "cursor": cursor},
            )
            connection = payload.get("inventoryMovements") or {}
            for row in connection.get("items") or []:
                rows[str(row.get("movementId"))] = dict(row)
            info = connection.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                break
            cursor = str(info.get("endCursor") or "") or None
        return rows

    def _assert_finalization_reductions(
        self,
        event_name: str,
        sequence: int,
        movements_before: dict[str, dict[str, Any]],
        positions_before: dict[str, dict[str, Any]],
        assigned_before: Mapping[str, Mapping[str, int]],
    ) -> None:
        fresh_rows = [
            row for row in self._movement_rows().values() if str(row.get("movementId")) not in movements_before
        ]
        fresh = [row for row in fresh_rows if str(row.get("movementType")) == "EVENT_AUTO_REDUCE"]
        auto = fresh
        positions_after = self.positions()
        event_id = str(self._ids[str(self.plan["events"][event_name]["ref"])])
        history = _finalizations(self.sessions.token("alex"), event_id)
        approvals = [
            str(entry.get("finalizationId") or "") for entry in history if str(entry.get("status") or "") == "APPROVED"
        ]
        approval_id = approvals[-1] if approvals else ""
        if not approval_id:
            raise JourneyError(
                f"the {event_name} approval left no APPROVED finalization to attribute its movements to: {history}"
            )
        for row in auto:
            target = str(row.get("showAndSellId") or "")
            finalization = str(row.get("finalizationId") or "")
            if finalization != approval_id:
                raise JourneyError(
                    f"an EVENT_AUTO_REDUCE written at the {event_name} approval names finalization "
                    f"{finalization!r}, but the approval this click created is {approval_id}"
                )
            if not finalization:
                raise JourneyError(
                    f"an EVENT_AUTO_REDUCE written by the {event_name} approval names no finalization: {row}"
                )
            if not target or target == event_id:
                raise JourneyError(
                    f"the reduction the {event_name} approval wrote names showAndSellId {target!r}; it has to "
                    f"name the other event whose stock it freed, never the event being finalized"
                )
            product_id = str(row.get("productId"))
            moved = _as_int((positions_after.get(product_id) or {}).get("assignedOpenQty")) - _as_int(
                (positions_before.get(product_id) or {}).get("assignedOpenQty")
            )
            written = sum(
                _as_int(row.get("assignedDelta")) for row in fresh_rows if str(row.get("productId")) == product_id
            )
            planned = next(
                (
                    item
                    for item in self.plan.get("reductions", [])
                    if str(item["sharesWith"]) == event_name
                    and str(self._ids.get(str(self.plan["events"][str(item["event"])]["ref"]), "?"))
                    == str(row.get("showAndSellId"))
                    and str(self._ids.get(f"product.{item['product']}")) == product_id
                ),
                None,
            )
            if planned is None:
                raise JourneyError(
                    f"the {event_name} approval wrote an EVENT_AUTO_REDUCE on event "
                    f"{row.get('showAndSellId')} for product {product_id} that the slice never declared "
                    f"(declared: {[(i['event'], i['product'], i['delta']) for i in self.plan.get('reductions', [])]}); "
                    "an unattributed reduction is not a smaller oracle, it is a different event being drained"
                )
            if _as_int(row.get("assignedDelta")) != int(planned["delta"]):
                raise JourneyError(
                    f"the {event_name} approval wrote an EVENT_AUTO_REDUCE on product {product_id} of "
                    f"{_as_int(row.get('assignedDelta'))}, but the slice declares that reduction at "
                    f"{planned['delta']}: a balance that adds up around a misattributed audit row is still "
                    "a misattributed audit row"
                )
            if moved != written:
                raise JourneyError(
                    f"at the {event_name} approval the campaign's assigned box moved {moved} for product "
                    f"{product_id}, but the movements written then sum to {written}: "
                    f"{[(row.get('movementType'), row.get('assignedDelta'), row.get('showAndSellId')) for row in fresh_rows if str(row.get('productId')) == product_id]}"
                )
        want = [
            item
            for item in self.plan.get("reductions", [])
            if str(item["sharesWith"]) == event_name and int(item["sequence"]) == sequence
        ]
        for item in want:
            target_id = str(self._ids[str(self.plan["events"][str(item["event"])]["ref"])])
            product_id = str(self._ids[f"product.{item['product']}"])
            hits = [
                row
                for row in auto
                if str(row.get("showAndSellId")) == target_id and str(row.get("productId")) == product_id
            ]
            if len(hits) != 1:
                raise JourneyError(
                    f"the {event_name} approval was to reduce {item['event']}'s {item['product']} by "
                    f"{-int(item['delta'])}: {len(hits)} attributed movement row(s) answer it "
                    f"(fresh rows: {[(r.get('movementType'), r.get('showAndSellId'), r.get('assignedDelta')) for r in fresh]})"
                )
            before, after = int(item["before"]), int(item["after"])
            got_before = _as_int((assigned_before.get(str(item["event"])) or {}).get(product_id))
            got_after = _assigned_by_event(self.sessions.token("alex"), self._ids["unit-campaign"], target_id).get(
                product_id, 0
            )
            if (got_before, got_after) != (before, after):
                raise JourneyError(
                    f"{item['event']}'s {item['product']} assignment at the {event_name} approval read "
                    f"({got_before}, {got_after}), not the declared ({before}, {after})"
                )
            self.record(
                "finalization.reduction",
                approved=event_name,
                reduced=item["event"],
                product=item["product"],
                assigned=[got_before, got_after],
                movementId=hits[0].get("movementId"),
                finalizationId=hits[0].get("finalizationId"),
            )

    def step_oracles(self) -> None:
        token = self.sessions.token("alex")
        campaign_id = self._ids["unit-campaign"]
        caramel = self._ids["product.caramel"]
        morning_id = self._ids[str(self.plan["events"]["morning"]["ref"])]
        afternoon_id = self._ids[str(self.plan["events"]["afternoon"]["ref"])]

        positions = self.positions()
        physical = {pid: _as_int((row or {}).get("kernelPhysicalQty")) for pid, row in positions.items()}
        assigned = {
            "morning": _assigned_by_event(token, campaign_id, morning_id),
            "afternoon": _assigned_by_event(token, campaign_id, afternoon_id),
        }
        movements = list(
            (
                (
                    api.gql(
                        token, stage2.STAGE_TWO_DOCUMENTS["inventoryMovements"], {"unitCampaignId": campaign_id}
                    ).get("inventoryMovements")
                    or {}
                ).get("items")
            )
            or []
        )
        auto = [dict(row) for row in movements if str(row.get("movementType")) == "EVENT_AUTO_REDUCE"]
        balances = list(
            (
                (
                    api.gql(
                        token, stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"], {"unitCampaignId": campaign_id}
                    ).get("scoutCustodyBalances")
                    or {}
                ).get("items")
            )
            or []
        )
        observed_custody = {
            f"{str(row.get('profileId')).split('#')[-1]}|{row.get('productId')}": _as_int(row.get("withScoutQty"))
            for row in balances
        }
        declared_custody = {
            f"{str(self._ids[f'profile.{entry["profile"]}']).split('#')[-1]}|{self._ids[f'product.{entry["product"]}']}": int(
                entry["quantity"]
            )
            for entry in self.plan["custody"]
        }

        self.record(
            "oracles.fourBox",
            physicalCaramel=physical.get(caramel),
            physicalAll=physical,
            assignedByEvent=assigned,
            autoReduceMovements=[
                {
                    "productId": row.get("productId"),
                    "assignedDelta": row.get("assignedDelta"),
                    "reason": row.get("reason"),
                }
                for row in auto
            ],
        )
        at_allocations = self._recorded("stock.afterAllocations").get("positions", {}).get(caramel, {})
        sold_caramel = sum(int(entry["quantity"]) for entry in self.plan["sales"] if str(entry["product"]) == "caramel")
        if _as_int(at_allocations.get("kernelPhysicalQty")) != 4:
            raise JourneyError(f"the four boxes were not four when the allocations were saved: {at_allocations}")
        asked = sum(int(row["quantity"]) for row in self.plan["allocations"] if str(row["product"]) == "caramel")
        if (
            _as_int(at_allocations.get("assignedOpenQty")) != asked
            or _as_int(at_allocations.get("assignmentOverageQty")) != asked - 4
        ):
            raise JourneyError(
                f"the four-box over-assignment is not the shape ALLOC-04 describes "
                f"({asked} assigned against 4 on the shelf, {asked - 4} over): {at_allocations}"
            )
        if physical.get(caramel) != 4 - sold_caramel:
            raise JourneyError(
                f"the box count after the ladder answers {physical.get(caramel)!r}, expected {4 - sold_caramel} "
                f"(four boxes, {sold_caramel} sold and carried away by their buyers); every product answers {physical}"
            )
        if _as_int(assigned["afternoon"].get(caramel)) != 2:
            raise JourneyError(
                f"Afternoon's caramel assignment answers {assigned['afternoon'].get(caramel)!r}; ALLOC-06 requires 2 "
                f"once Morning sold two of four boxes and was finalized. Morning answers {assigned['morning']}, "
                f"the reduction movements are {auto}"
            )
        caramel_moves = [row for row in auto if str(row.get("productId")) == caramel]
        deltas = [_as_int(row.get("assignedDelta")) for row in caramel_moves]
        if not caramel_moves or any(delta >= 0 for delta in deltas):
            raise JourneyError(
                f"the caramel reductions are not the ones ALLOC-06 writes: {[(m.get('movementType'), m.get('assignedDelta')) for m in caramel_moves]}; "
                f"trail {[(m.get('movementType'), m.get('productId'), m.get('assignedDelta')) for m in movements]}"
            )
        expected_delta = _as_int(assigned["morning"].get(caramel)) + _as_int(assigned["afternoon"].get(caramel)) - asked
        if sum(deltas) != expected_delta:
            raise JourneyError(
                f"the caramel trail sums to {sum(deltas)} but the assignment fell by {-expected_delta} "
                f"({asked} asked, {assigned['morning'].get(caramel)} + {assigned['afternoon'].get(caramel)} standing): {caramel_moves}"
            )
        if _as_int(assigned["morning"].get(caramel)) != 3:
            raise JourneyError(
                f"Morning's own caramel assignment moved from 3 to {assigned['morning'].get(caramel)!r}; ALLOC-06 "
                f"reduces the events still open, not the one that was finalized: {assigned}"
            )
        self.record("oracles.custody", balances=observed_custody, declared=declared_custody)
        moved = {
            k: (declared_custody[k], observed_custody.get(k))
            for k in declared_custody
            if observed_custody.get(k) != declared_custody[k]
        }
        if moved:
            raise JourneyError(f"Scout custody moved somewhere it must not: {moved} (declared, observed)")
        self.record("balances.ledger", **self._balance_ledger())

    def _balance_ledger(self) -> dict[str, Any]:
        token = self.sessions.token("alex")
        campaign_id = self._ids["unit-campaign"]
        opening = self._recorded("balances.opening")
        events: dict[str, dict[str, Any]] = {}
        for name, entry in (self.plan.get("events") or {}).items():
            event_id = self._ids[str(entry["ref"])]
            history = _finalizations(token, event_id)
            credits: dict[str, list[dict[str, Any]]] = {}
            for finalization in history:
                answered = api.gql(
                    token,
                    _CREDITS,
                    {"showAndSellId": event_id, "finalizationId": str(finalization.get("finalizationId"))},
                )
                credits[str(finalization.get("finalizationId"))] = [
                    dict(row) for row in ((answered.get("showAndSellFinalizationCredits") or {}).get("items")) or []
                ]
            events[name] = {
                "eventId": event_id,
                "sales": _sales(token, event_id),
                "finalizations": [dict(row) for row in history],
                "credits": credits,
                "assigned": _assigned_by_event(token, campaign_id, event_id),
            }
        return {
            "opening": dict(opening.get("positions") or {}),
            "openingCustody": dict(opening.get("custody") or {}),
            "closing": {pid: dict(row) for pid, row in self.positions().items()},
            "closingCustody": _custody_balances(token, campaign_id),
            "movements": [row for _, row in sorted(self._movement_rows().items())],
            "events": events,
        }

    def _answer_rounding(self, page: Page, event_name: str, version: int) -> dict[str, int]:
        declared = [
            entry
            for entry in self.plan.get("rounding", [])
            if str(entry["event"]) == event_name and int(entry["version"]) == version
        ]
        if not declared:
            return {}
        fields = page.locator("[data-testid^='rounding-cents-']").evaluate_all(
            "els => els.map(el => el.getAttribute('data-testid'))"
        )
        if not fields:
            raise JourneyError(
                f"{event_name} v{version} leaves {page.get_by_test_id('finalization-unassigned').all_inner_texts()} "
                f"unassigned, and the rounding card drew no cents fields to assign it with: {self.plan['rounding']}"
            )
        typed: dict[str, int] = {}
        for test_id in fields:
            suffix = str(test_id).removeprefix("rounding-cents-").split("#")[-1]
            cents = next(
                (
                    int(entry["cents"])
                    for entry in declared
                    if str(self._ids[f"profile.{entry['profile']}"]).split("#")[-1] == suffix
                ),
                0,
            )
            page.get_by_test_id(str(test_id)).fill(str(cents))
            typed[str(test_id)] = _as_int(page.get_by_test_id(str(test_id)).input_value())
        save = page.get_by_test_id("save-rounding-draft")
        saved = False
        if save.count() > 0 and save.is_enabled():
            save.click()
            saved = True
            page.wait_for_timeout(1_200)
        remaining = page.get_by_test_id("rounding-remaining").all_inner_texts()
        unassigned = page.get_by_test_id("finalization-unassigned").all_inner_texts()
        self.record(
            "rounding.typed",
            event=event_name,
            version=version,
            typed=typed,
            saved=saved,
            remaining=remaining,
            unassigned=unassigned,
        )
        return typed

    def _assert_shares(self, event_name: str, event_id: str) -> dict[str, Any]:
        rows = _finalizations(self.sessions.token("alex"), event_id)
        approved = [row for row in rows if str(row.get("status")) == "APPROVED"]
        if not approved:
            raise JourneyError(f"{event_name} answers no APPROVED finalization to read credits from: {rows}")
        version = approved[-1]
        version_number = _as_int(version.get("versionNumber"))
        credits = list(
            (
                (
                    api.gql(
                        self.sessions.token("alex"),
                        _CREDITS,
                        {"showAndSellId": event_id, "finalizationId": str(version.get("finalizationId"))},
                    ).get("showAndSellFinalizationCredits")
                    or {}
                ).get("items")
            )
            or []
        )
        observed = {
            str(row.get("profileId")).split("#")[-1]: {
                "base": _as_int(row.get("baseAmountCents")),
                "rounding": _as_int(row.get("roundingCreditCents")),
                "amount": _as_int(row.get("amountCents")),
            }
            for row in credits
        }
        want = next(
            (
                row
                for row in self.plan.get("expectedShares", [])
                if str(row["event"]) == event_name and int(row["version"]) == version_number
            ),
            None,
        )
        self.record(
            "shares",
            event=event_name,
            version=version_number,
            credits=observed,
            expected=dict((want or {}).get("shares") or {}),
        )
        if want is None:
            return observed
        expected = {
            str(self._ids[f"profile.{profile}"]).split("#")[-1]: int(cents)
            for profile, cents in dict(want["shares"]).items()
        }
        wrong = {
            p: (expected[p], observed.get(p, {}).get("amount"))
            for p in expected
            if observed.get(p, {}).get("amount") != expected[p]
        }
        if wrong:
            raise JourneyError(
                f"{event_name} v{version_number} credits the wrong cents (expected, observed): {wrong}; "
                f"the version's rows are {observed}"
            )
        if sum(row["amount"] for row in observed.values()) != sum(expected.values()):
            raise JourneyError(f"{event_name} v{version_number}: the rows and the plan do not add to the same pool")
        torn = {
            profile: (row["base"], row["rounding"], row["amount"])
            for profile, row in observed.items()
            if row["base"] + row["rounding"] != row["amount"]
        }
        if torn:
            raise JourneyError(
                f"{event_name} v{version_number} writes rows where base + rounding is not the amount: {torn}"
            )
        declared_rounding = {
            str(self._ids[f"profile.{entry['profile']}"]).split("#")[-1]: int(entry["cents"])
            for entry in self.plan.get("rounding", [])
            if str(entry["event"]) == event_name and int(entry["version"]) == version_number
        }
        rounding_drift = {
            profile: (declared_rounding.get(profile, 0), row["rounding"])
            for profile, row in observed.items()
            if row["rounding"] != declared_rounding.get(profile, 0)
        }
        if rounding_drift:
            raise JourneyError(
                f"{event_name} v{version_number} placed the rounding cents elsewhere than the plan answered "
                f"(declared, stored): {rounding_drift}; the version's rows are {observed}"
            )
        return observed

    def step_outsider(self) -> None:
        unit = self.plan["outsiderUnit"]
        created = (
            api.gql(
                self.sessions.token("riley"),
                "mutation C($i: CreateUnitInput!) { createUnit(input: $i) { unit { unitId displayName } grant { accountId } } }",
                {
                    "i": {
                        "unitType": str(unit["type"]),
                        "unitNumber": int(unit["number"]),
                        "city": str(unit["city"]),
                        "state": str(unit["state"]),
                        "displayName": str(unit["displayName"]),
                        "timezone": self.unit_timezone,
                        "idempotency": {"idempotencyKey": f"stage6-outsider-unit-{self.plan['dataId']}"},
                    }
                },
            ).get("createUnit")
            or {}
        )
        created = dict(created.get("unit") or {})
        if not created.get("unitId"):
            raise JourneyError(f"the outside identity's Unit was not answered: {created}")
        self.bind(str(unit["ref"]), str(created["unitId"]))
        self.record(
            "outsider.unit",
            unitId=str(created["unitId"]),
            via="createUnit mutation",
            reason="the app serves the marketing page to a signed-in identity with no Unit, so the dialog is unreachable to it",
        )
        token = self.sessions.token("riley")
        event_id = self._ids[str(self.plan["events"]["morning"]["ref"])]
        campaign_id = self._ids["unit-campaign"]
        attempts = {
            "showAndSell": (stage3.STAGE_THREE_DOCUMENTS["showAndSell"], {"showAndSellId": event_id}),
            "showAndSellSales": (_SALE_ROWS, {"showAndSellId": event_id}),
            "showAndSellFinalizations": (_FINALIZATION_HISTORY, {"showAndSellId": event_id}),
        }
        refused: dict[str, Any] = {}
        leaked: dict[str, Any] = {}
        for name, (document, variables) in attempts.items():
            try:
                answered = api.gql(token, document, variables)
            except api.GraphQLError as exc:
                message = str(exc).lower()
                if not any(denial in message for denial in _DOCUMENTED_DENIALS):
                    raise JourneyError(
                        f"{name} refused the outside identity with something other than a documented "
                        f"denial ({sorted(_DOCUMENTED_DENIALS)}): {str(exc)[:300]}"
                    ) from exc
                refused[name] = str(exc)[:200]
                continue
            except Exception as exc:  # noqa: BLE001 - any other failure is a run that learned nothing
                raise JourneyError(
                    f"{name} did not answer the outside identity with a refusal at all: {type(exc).__name__}: {exc}"
                ) from exc
            payload = answered.get(name) or {}
            if payload.get("items") or (name == "showAndSell" and payload):
                leaked[name] = str(payload)[:200]
            else:
                raise JourneyError(
                    f"{name} answered the outside identity with an empty payload rather than the "
                    f"documented denial; the row it should have refused to read is {variables}"
                )
        self.record("outsider", campaignId=campaign_id, refused=refused, leaked=leaked)
        if leaked:
            raise JourneyError(
                f"the outside identity was answered by {sorted(leaked)} on a Unit it does not belong to: "
                f"{ {name: str(answer)[:200] for name, answer in leaked.items()} }"
            )

    def _recorded(self, step_name: str) -> dict[str, Any]:
        for entry in reversed(self.steps):
            if str(entry.get("step")) == step_name:
                return dict(entry.get("observed") or {})
        return {}

    def _owed_cleanup(self) -> dict[str, Any]:
        keys = list(slice6.idempotency_keys(self.plan, self.clock))
        try:
            return dict(slice6.cleanup_manifest(self.plan, self.manifest, keys))
        except slice6.SliceError as exc:
            return {"unavailable": str(exc)}

    def _verify_cleanup(self) -> dict[str, Any]:
        if self.keep:
            return {"kept": True, "reason": "--keep was asked for; the rows stay on the stack"}
        if not self._ids:
            return {"clean": True, "reason": "the walk bound no ids, so it wrote nothing to sweep"}

        def answered() -> dict[str, int]:
            units = [
                row
                for row in _owned_units(self.sessions.token("alex"))
                if str(row.get("unitId")) == self._ids.get("unit")
            ]
            profiles = [
                row
                for row in _owned_profiles(self.sessions.token("morgan"))
                if str(row.get("profileId"))
                in {str(self._ids.get(str(spec["ref"]))) for spec in self.plan["profiles"].values()}
            ]
            return {"unitsStillListed": len(units), "profilesStillListed": len(profiles)}

        seen = answered()
        for _ in range(3):
            if not seen["unitsStillListed"] and not seen["profilesStillListed"]:
                break
            time.sleep(15)
            seen = answered()
        return {**seen, "clean": not seen["unitsStillListed"] and not seen["profilesStillListed"]}

    def teardown(self) -> dict[str, Any]:
        rows: list[dict[str, str]] = []
        canary_unit = self._create_canary_unit()
        lane_before = self._canary_lane_state(canary_unit)
        before = self._canary()
        census_counts = self._census_counts()
        with contextlib.suppress(Exception):
            for entry in self.plan["signups"]:
                rows.append(
                    stage2.run_cleanup_step(
                        "SIGN-M-02",
                        lambda entry=entry: self._cancel_signup(entry["profile"]),
                    )
                )
        for name in sorted(self.plan["events"]):
            ref = str(self.plan["events"][name]["ref"])
            if ref not in self._ids:
                continue
            rows.append(stage2.run_cleanup_step("SLOT-M-02", lambda ref=ref: self._delete_slots(ref)))
            rows.append(stage2.run_cleanup_step("SS-EVT-11", lambda ref=ref: self._cancel_event(ref)))
        rows.append(stage2.cleanup_row("PROFILE-TEARDOWN-01", self._delete_profiles()))
        rows.append(stage2.cleanup_row("UNIT-UNLINK-01", self._unlink_units()))
        tokens = [] if self.keep else self._sweep_tokens()
        findings: dict[str, Any] = {}
        if tokens:
            code, blocked, lines = stage2.fixture_sweep(tokens)
            classes = _classify_sweep(lines)
            census = self._residue_statements(classes["blocked"], census_counts)

            unproven = [
                line for line in classes["blocked"] if not _enumerated_statement(census.get(_table_of_line(line)))
            ]
            verdict = stage2.sweep_verdict(
                left=classes["left"],
                failed=classes["failed"],
                unknown=classes["unknown"],
                history=classes["history"],
                blocked=classes["blocked"],
                unproven=unproven,
                exit_code=code,
            )
            findings = {
                "exit": code,
                "verdict": verdict,
                "classes": {name: rows[:8] for name, rows in classes.items()},
                "counts": {name: len(rows) for name, rows in classes.items()},
                "report": lines[:20],
                "blockedLines": blocked[:6],
                "residueCensus": census,
                "censusReads": census_counts,
                "unproven": unproven,
            }
            rows.append(
                stage2.cleanup_row(
                    "FIX-CLEANUP-01",
                    f"exit={code} verdict={verdict} left={findings['counts']['left']} blocked={findings['counts']['blocked']} lines={len(lines)}",
                )
            )
        rows.append(stage2.run_cleanup_step("CATALOG-TEARDOWN-01", self._delete_catalog))
        after = self._canary()
        lane_after = self._canary_lane_state(canary_unit)
        rows += self._canary_findings(before, canary_unit, lane_before, lane_after)
        rows += self._canary_lane_sweep(canary_unit)
        foreign = [
            name
            for name in list(before.get("units", {}).values()) + list(before.get("profiles", {}).values())
            if str(self.plan["dataId"]) in name and name not in {lane_before.get("displayName", "")}
        ]
        if foreign:
            raise JourneyError(
                f"the canary is not a separate lane: {len(foreign)} row(s) it counted carry this attempt's "
                f"data id {self.plan['dataId']}: {foreign[:4]}"
            )
        return {
            "cleanupRows": rows,
            "sweepTokens": tokens,
            "sweepFindings": findings,
            "canary": {
                "laneUnitId": canary_unit,
                "laneSweepTokens": self._canary_sweep_tokens(canary_unit),
                "laneBefore": lane_before,
                "laneAfter": lane_after,
                "before": before,
                "after": after,
                "disturbed": _canary_drift(before, after),
                "ownedIds": len(self._ids),
            },
        }

    def _delete_catalog(self) -> str:
        catalog_id = self._ids.get("catalog") or ""
        if not catalog_id:
            raise stage2.CleanupBlocked("no catalog id was bound; the row cannot be named for removal")
        answered: Mapping[str, Any] = {}
        deadline = time.monotonic() + 30.0
        while True:
            try:
                answered = api.gql(
                    self.sessions.token("alex"),
                    "mutation StageSixDeleteCatalog($id: ID!) { deleteCatalog(catalogId: $id) }",
                    {"id": catalog_id},
                )
                break
            except api.GraphQLError as exc:
                in_use = "CatalogInUse" in exc.codes
                if not in_use or time.monotonic() >= deadline:
                    raise
                time.sleep(1.0)
        if answered.get("deleteCatalog") is not True:
            raise JourneyError(
                f"deleteCatalog({catalog_id}) answered {answered.get('deleteCatalog')!r}; the catalog this "
                f"attempt created is still standing"
            )
        live = [
            str(row.get("catalogId"))
            for row in (api.gql(self.sessions.token("alex"), _MY_CATALOGS, {}).get("listMyCatalogs") or [])
            if str(row.get("catalogId")) == catalog_id and not row.get("isDeleted")
        ]
        if live:
            raise JourneyError(
                f"deleteCatalog({catalog_id}) said true, but the owner's catalog list still answers it as live"
            )
        return f"soft-deleted catalog {catalog_id}; the owner's list no longer answers it"

    def _census_counts(self) -> dict[str, Any]:
        events = [str(spec["ref"]) for spec in self.plan["events"].values() if str(spec["ref"]) in self._ids]
        token = self.sessions.token("alex")
        campaign_id = self._ids.get("unit-campaign")
        counts: dict[str, Any] = {}

        def read(name: str, fn: Callable[[], int]) -> None:
            if not campaign_id:
                counts[name] = {"error": "this attempt created no Unit Campaign to scope the read"}
                return
            try:
                counts[name] = fn()
            except Exception as exc:
                counts[name] = {"error": f"{type(exc).__name__}: {exc}"}

        def read_scoped_by_event(name: str, fn: Callable[[], int]) -> None:
            if not events:
                counts[name] = 0
                return
            read(name, fn)

        read_scoped_by_event(
            "show-and-sell",
            lambda: len(
                [
                    row
                    for row in _paged(token, _EVENT_ROWS, {"unitCampaignId": str(campaign_id)}, "showAndSells")
                    if str(row.get("showAndSellId") or "") in {str(self._ids[ref]) for ref in events}
                ]
            ),
        )
        read("inventory", lambda: len(self.positions()))

        def sales() -> int:
            total = 0
            for ref in events:
                total += len(_sales(token, self._ids[ref]))
            return total

        read_scoped_by_event("sale", sales)

        def finalizations() -> int:
            total = 0
            for ref in events:
                total += len(_finalizations(token, self._ids[ref]))
            return total

        read_scoped_by_event("credit", lambda: sum(_credit_rows(token, self._ids[ref]) for ref in events))

        def orders() -> int:
            rows: list[dict[str, Any]] = []
            for campaign in self._attempt_campaign_ids():
                answered = api.gql(
                    token,
                    stage2.STAGE_TWO_DOCUMENTS["unitScoutCampaignOrders"],
                    {"unitCampaignId": str(campaign_id), "campaignId": campaign},
                )
                rows.extend(((answered.get("unitScoutCampaignOrders") or {}).get("items")) or [])
            self._census_order_ids = [str(row.get("orderId")) for row in rows if row.get("orderId")]
            return len(rows)

        read("order", orders)

        def fulfillments() -> int:
            total = 0
            for order_id in getattr(self, "_census_order_ids", []):
                answered = api.gql(token, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order_id})
                total += len(((answered.get("orderFulfillments") or {}).get("items")) or [])
            return total

        read("fulfillment", fulfillments)
        return counts

    def _residue_statements(self, blocked_lines: Sequence[str], counts: Mapping[str, int]) -> dict[str, str]:
        families = {
            "fulfillment": (
                "fulfillment",
                "orderFulfillments(orderId) for every order unitScoutCampaignOrders(unitCampaignId, "
                "campaignId) answers for this attempt's Unit Campaign",
            ),
            "order": (
                "order",
                "unitScoutCampaignOrders(unitCampaignId, campaignId) for every campaign this attempt's roster names",
            ),
            "inventory": ("inventory", "inventoryPositions(unitCampaignId) for this attempt's Unit Campaign"),
            "credit": (
                "credit",
                "showAndSellFinalizationCredits(showAndSellId, finalizationId) for every finalization "
                "version this attempt wrote",
            ),
            "show-and-sell": (
                "show-and-sell",
                "showAndSells(unitCampaignId, campaignId) for this attempt's Unit Campaign",
            ),
            "sale": ("sale", "showAndSellSales(showAndSellId) for each of this attempt's events"),
        }
        census: dict[str, str] = {}
        for line in blocked_lines:
            table = _table_of_line(line)
            key, read = next((families[name] for name in families if name in table), ("", ""))
            if not key:
                continue
            answered = counts.get(key)
            if isinstance(answered, dict):
                census[table] = f"unproven: {read} answered {answered.get('error')!r}"
                continue
            census[table] = (
                f"{answered} row(s) still answer this attempt's own ids through {read}; retained because "
                "no shipped path removes them, enumerated here instead of reported as cleaned"
            )
        return census

    @staticmethod
    def _canary_findings(
        before: Mapping[str, Any], canary_unit: str, lane_before: Mapping[str, Any], lane_after: Mapping[str, Any]
    ) -> list[dict[str, str]]:
        if lane_after != lane_before:
            raise JourneyError(
                f"the sweep disturbed the attempt's canary lane {canary_unit}: before {lane_before}, after {lane_after}"
            )
        rows = [
            stage2.cleanup_row(
                "CANARY-LANE-01",
                f"provisioned Unit {canary_unit} before the lane sweep and read it back unchanged after it "
                f"({lane_after['displayName']}, {lane_after['unitNumber']}): the sweep left a row it was "
                f"never given a token for",
            )
        ]
        if not before.get("units") and not before.get("profiles"):
            rows.append(
                stage2.cleanup_row(
                    "CANARY-AMBIENT-01",
                    "no standing rows outside this attempt's ids: the provisioned lane carries the "
                    "isolation claim, the ambient snapshot adds nothing either way",
                )
            )
        return rows

    def _canary_sweep_tokens(self, canary_unit: str) -> list[str]:
        return [
            slice6.sweep_token("unit", canary_unit),
            slice6.sweep_token("idem", slice6.canary_marker_key(self.plan, self.clock)),
        ]

    def _canary_lane_present(self, canary_unit: str) -> bool:
        token = self.sessions.token(str(self.plan["canaryUnit"]["creator"]))
        return any(str(row.get("unitId")) == canary_unit for row in _owned_units(token))

    def _canary_lane_sweep(self, canary_unit: str) -> list[dict[str, str]]:
        tokens = self._canary_sweep_tokens(canary_unit)
        if self.keep:
            return [
                stage2.cleanup_row(
                    "CANARY-LANE-02",
                    f"--keep asked for the rows to stay: no canary sweep run ({', '.join(tokens)})",
                    result=stage2.CLEANUP_BLOCKED,
                )
            ]
        code, blocked, lines = stage2.fixture_sweep(tokens)
        classes = _classify_sweep(lines)
        present = self._canary_lane_present(canary_unit)
        verdict = stage2.sweep_verdict(
            left=classes["left"],
            failed=classes["failed"],
            unknown=classes["unknown"],
            history=classes["history"],
            blocked=classes["blocked"],
            exit_code=code,
        )
        summary = (
            f"tokens=[{', '.join(tokens)}] exit={code} lines={len(lines)} verdict={verdict} "
            f"kept={len(classes['kept'])} left={len(classes['left'])} failed={len(classes['failed'])} "
            f"unknown={len(classes['unknown'])} blocked={len(blocked)} "
            f"unitStillAnswers={present}"
        )
        if verdict != "observed":
            offenders = (classes["left"] + classes["failed"] + classes["unknown"])[:4]
            return [
                stage2.cleanup_row(
                    "CANARY-LANE-02",
                    f"{summary} :: verdict {verdict} — a Unit vanishing from its owner's list does not "
                    f"cancel a delete that failed or a row that stayed: {offenders}",
                    result=stage2.CLEANUP_FAILED,
                )
            ]
        if present:
            return [
                stage2.cleanup_row(
                    "CANARY-LANE-02",
                    f"{summary} :: the canary Unit still answers to its owner",
                    result=stage2.CLEANUP_FAILED,
                )
            ]
        return [stage2.cleanup_row("CANARY-LANE-02", summary)]

    def _create_canary_unit(self) -> str:
        bound = self._ids.get(str(self.plan["canaryUnit"]["ref"]))
        if bound:
            return str(bound)
        unit = self.plan["canaryUnit"]
        created = (
            api.gql(
                self.sessions.token(str(unit["creator"])),
                "mutation C($i: CreateUnitInput!) { createUnit(input: $i) { unit { unitId displayName } } }",
                {
                    "i": {
                        "unitType": str(unit["type"]),
                        "unitNumber": int(unit["number"]),
                        "city": str(unit["city"]),
                        "state": str(unit["state"]),
                        "displayName": str(unit["displayName"]),
                        "timezone": self.unit_timezone,
                        "idempotency": {"idempotencyKey": slice6.canary_marker_key(self.plan, self.clock)},
                    }
                },
            ).get("createUnit")
            or {}
        )
        unit_id = str((created.get("unit") or {}).get("unitId") or "")
        if not unit_id:
            raise JourneyError(f"the canary lane Unit was not answered: {created}")
        self.bind(str(unit["ref"]), unit_id)
        return unit_id

    def _canary_lane_state(self, unit_id: str) -> dict[str, Any]:
        row = next(
            (
                item
                for item in _owned_units(self.sessions.token(str(self.plan["canaryUnit"]["creator"])))
                if str(item.get("unitId")) == unit_id
            ),
            {},
        )
        if not row:
            raise JourneyError(
                f"the canary lane Unit {unit_id} answers no row to its own owner: the isolation claim has "
                f"nothing to compare, so the run does not get to report a clean sweep"
            )
        return {
            "unitId": unit_id,
            "displayName": str(row.get("displayName") or ""),
            "unitNumber": str(row.get("unitNumber") or ""),
            "city": str(row.get("city") or ""),
            "state": str(row.get("state") or ""),
        }

    def _canary(self) -> dict[str, Any]:
        own = {str(value) for value in self._ids.values()}
        token = self.sessions.token("alex")
        units = {
            str(row.get("unitId")): str(row.get("displayName") or "")
            for row in _owned_units(token)
            if str(row.get("unitId")) not in own
        }
        profiles = {
            str(row.get("profileId")): str(row.get("sellerName") or "")
            for row in _owned_profiles(token)
            if str(row.get("profileId")) not in own
        }
        return {
            "units": units,
            "profiles": profiles,
            "unitsCount": len(units),
            "profilesCount": len(profiles),
            "excludedOwnIds": len(own),
        }

    def _unlink_units(self) -> str:
        revoked, refused = 0, []
        for persona, key in (("alex", "unit"), ("riley", "unit.outsider")):
            unit_id = self._ids.get(key)
            if not unit_id:
                continue
            token = self.sessions.token(persona)
            detail = (
                api.gql(
                    token,
                    "query U($id: ID!) { unit(unitId: $id) { unitId version adminCount createdByAccountId } }",
                    {"id": unit_id},
                ).get("unit")
                or {}
            )
            if not detail:
                refused.append(f"{key}: no Unit answered")
                continue
            try:
                api.gql(
                    token,
                    "mutation R($i: RevokeUnitAccessGrantInput!) { revokeUnitAccessGrant(input: $i) { unitId adminCount } }",
                    {
                        "i": {
                            "unitId": unit_id,
                            "accountId": str(detail.get("createdByAccountId")),
                            "version": {"expectedVersion": detail.get("version")},
                            "idempotency": {"idempotencyKey": f"stage6-unlink-{self.clock.attempt_id}-{key}"},
                        }
                    },
                )
                revoked += 1
            except Exception as exc:  # noqa: BLE001 - a refused revoke is reported, never retried blind
                refused.append(f"{key}: {str(exc)[:120]}")
        return f"revoked={revoked} refused={refused}"

    def _delete_profiles(self) -> str:
        token = self.sessions.token("morgan")
        deleted, refused = 0, 0
        for spec in self.plan["profiles"].values():
            profile_id = self._ids.get(str(spec["ref"]))
            if not profile_id:
                continue
            try:
                api.gql(token, "mutation Delete($id: ID!) { deleteSellerProfile(profileId: $id) }", {"id": profile_id})
                deleted += 1
            except Exception:  # noqa: BLE001 - a refused delete is reported, not retried blind
                refused += 1
        return f"deleted={deleted} refused={refused}"

    def _sweep_tokens(self) -> list[str]:
        keys = list(slice6.idempotency_keys(self.plan, self.clock))
        reserved = [slice6.canary_marker_key(self.plan, self.clock)]
        try:
            return list(slice6.cleanup_manifest(self.plan, self.manifest, keys, reserved)["sweepTokens"])
        except slice6.SliceError as exc:
            bound = [("unit", "unit"), ("unit-campaign", "unit-campaign")]
            partial = [f"data-id={self.plan['dataId']}"] + [
                slice6.sweep_token(kind, self._ids[key]) for kind, key in bound if key in self._ids
            ]
            if str(self.plan["unitCampaign"]["joinCodeRef"]) in self._ids:
                partial.append(f"join-code={self._ids[str(self.plan['unitCampaign']['joinCodeRef'])]}")
            partial += [
                slice6.sweep_token("profile", str(self._ids[spec["ref"]]))
                for spec in self.plan["profiles"].values()
                if spec["ref"] in self._ids
            ]
            partial += [
                slice6.sweep_token("campaign", str(self._ids[spec["ref"]]))
                for spec in self.plan["campaigns"].values()
                if spec["ref"] in self._ids
            ]
            print(
                f"[stage6] the full cleanup manifest is not owed yet ({exc}); sweeping what this attempt wrote",
                flush=True,
            )
            return partial

    _LIFECYCLE_CLOSURES = (
        "This event is finalized. Reopen it before correcting a signup",
        "Slots can only be changed while the event is scheduled",
        "Only an event that has not started can be cancelled",
    )

    def _blocked_by_lifecycle(self, step: str, exc: Exception) -> stage2.CleanupBlocked:
        words = str(exc)
        return stage2.CleanupBlocked(
            f"{step} is closed by the event's own lifecycle, not by a missing path: {words!r}. The row is "
            f"left to the sweep, and the residue census says what still answers this attempt's ids."
        )

    def _cancel_signup(self, scout: str) -> str:
        row = self._signups.get(self._ids["profile." + scout])
        if not row:
            return "skipped: no signup row was answered for that profile"
        profile_id, event_id, slot_id = str(row["profileId"]), str(row["showAndSellId"]), str(row["slotId"])
        errors: list[str] = []
        for _ in range(4):
            current = next(
                (r for r in _signups(self.sessions.token("alex"), event_id) if str(r.get("profileId")) == profile_id),
                None,
            )
            if current is None:
                return "already cancelled: the signup no longer answers this profile"
            try:
                api.gql(
                    self.sessions.token("morgan"),
                    stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSellSignup"],
                    {
                        "input": stage3.cancel_signup_input(
                            event_id,
                            slot_id,
                            profile_id,
                            int(current.get("version") or 0),
                            idempotency_key=self.key("cancelSignup", scout),
                        )
                    },
                )
                return "cancelled"
            except api.GraphQLError as exc:
                errors.append(f"attempt {len(errors) + 1}: {exc}")
                if any(closure in str(exc) for closure in self._LIFECYCLE_CLOSURES):
                    raise self._blocked_by_lifecycle("cancelling a signup", exc) from exc
        raise JourneyError(
            f"the signup of {scout} on {event_id} would not cancel, re-reading its version each time: "
            + " | ".join(errors)
        )

    def _delete_slots(self, event_ref: str) -> str:
        try:
            return self._delete_slots_now(event_ref)
        except api.GraphQLError as exc:
            if any(closure in str(exc) for closure in self._LIFECYCLE_CLOSURES):
                raise self._blocked_by_lifecycle("deleting a slot", exc) from exc
            raise

    def _delete_slots_now(self, event_ref: str) -> str:
        detail = self.event_detail(event_ref)
        version = int(detail.get("version") or 0)
        for slot in detail.get("slots") or []:
            api.gql(
                self.sessions.token("alex"),
                stage3.STAGE_THREE_DOCUMENTS["deleteShowAndSellSlot"],
                {
                    "input": stage3.delete_slot_input(
                        self._ids[event_ref],
                        str(slot["slotId"]),
                        version,
                        idempotency_key=self.key("deleteSlot", str(slot["slotId"])),
                    )
                },
            )
        return "deleted"

    def _cancel_event(self, event_ref: str) -> str:
        try:
            return self._cancel_event_now(event_ref)
        except api.GraphQLError as exc:
            if any(closure in str(exc) for closure in self._LIFECYCLE_CLOSURES):
                raise self._blocked_by_lifecycle("cancelling the event", exc) from exc
            raise

    def _cancel_event_now(self, event_ref: str) -> str:
        detail = self.event_detail(event_ref)
        api.gql(
            self.sessions.token("alex"),
            stage3.STAGE_THREE_DOCUMENTS["cancelShowAndSell"],
            {
                "input": stage3.cancel_event_input(
                    self._ids[event_ref],
                    int(detail.get("version") or 0),
                    "stage6 lane teardown",
                    idempotency_key=self.key("cancelEvent", event_ref),
                )
            },
        )
        return "cancelled"

    def walk(self, upto: str) -> dict[str, Any]:
        if upto not in STEPS:
            raise JourneyError(f"--upto must be one of {', '.join(STEPS)}")
        stopped: Exception | None = None
        try:
            self.step_unit()
            for step in STEPS:
                if step == "unit":
                    continue
                getattr(self, f"step_{step}")()
                if step == upto:
                    break
        except Exception as exc:  # noqa: BLE001 - recorded, torn down, then re-raised below
            stopped = exc
        record = self._finish()
        if stopped is not None:
            record["stopped"] = f"{type(stopped).__name__}: {stopped}"
            (self.evidence / "journey.json").write_text(
                json.dumps(record, indent=2, sort_keys=True, default=str), encoding="utf-8"
            )
            raise stopped
        return record

    def _finish(self) -> dict[str, Any]:
        owed = self._owed_cleanup()
        try:
            cleanup = self.teardown()
        except Exception as exc:  # noqa: BLE001 - a teardown that dies mid-flight is evidence, not a lost run
            cleanup = {
                "cleanupRows": [],
                "teardownError": f"{type(exc).__name__}: {str(exc)[:400]}",
                "sweepTokens": [],
                "sweepFindings": {"verdict": stage2.CLEANUP_FAILED, "reason": "the teardown itself raised"},
                "canary": {},
            }
        self.deployment = deployment_identity(self.app_url)
        try:
            verification = self._verify_cleanup()
        except Exception as exc:  # noqa: BLE001 - the record is written so the failure can be read
            verification = {"clean": False, "verifyError": f"{type(exc).__name__}: {str(exc)[:400]}"}
        record = {
            "runId": self.clock.run_id,
            "scenarioId": self.clock.scenario_id,
            "laneId": self.clock.lane_id,
            "attemptId": self.clock.attempt_id,
            "app": self.app_url,
            "t0": self.clock.t0.isoformat(),
            "dataId": self.plan["dataId"],
            "runManifest": self.run_manifest,
            "deployment": self.deployment,
            "deploymentStart": self.deployment_start,
            "laneToken": self.plan["lane"],
            "steps": self.steps,
            "ids": self.manifest.as_dict(),
            "cleanupOwed": owed,
            "cleanupVerified": verification,
            **cleanup,
        }
        (self.evidence / "journey.json").write_text(
            json.dumps(record, indent=2, sort_keys=True, default=str), encoding="utf-8"
        )
        return record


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
            f"no run manifest at {path}; generate one first — python -m tests.e2e.show_sell_stage6_run_manifest "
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
    parser = argparse.ArgumentParser(prog="python -m tests.e2e.show_sell_stage6_journey")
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
    except Exception as exc:  # noqa: BLE001 - a lane reports its stop; a traceback is not the report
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
