"""The Stage 6 golden path (§6.2.1), driven through the shipped UI against a deployed stack.

Checklist §6.2.1 asks for one vertical slice — Unit creation and invite redemption, campaign and catalog
setup, Scout joins, a stock receipt, allocation/signup/work, a sale, a finalization, a reopen, a
correction and a re-finalization — walked through the UI, with the persisted state read back after every
transition and the authorization checks made against the API directly.  This module is that walk: the
slice it walks is the §6.1.2 fixture (``utils/show_sell_stage6_slice.py``), the screens it drives are
``pages/show_sell_page.py`` and ``pages/show_sell_event_page.py``, and every step records what the UI
answered *and* what the API says is stored, so a green screen over an unwritten row cannot pass.

Run it as a lane, not as a pytest spec::

    uv run python -m tests.e2e.show_sell_stage6_journey --upto work --evidence test-results/stage6

``--upto`` exists because the journey is long and a lane that can only run whole is a lane that gets
debugged by re-running everything.  A partial run still tears down what it wrote.

What is *not* here: the Stage 6 oracles (§6.2.2 – §6.2.4) read this run's records; they do not live in the
walk.  And a defect found by the walk does not move the walk's numbers — the walk asserts the
specification's values, so a mismatch fails the run and goes back to the card that shipped the rule.

Secrets: none.  Identities come from ``tests/e2e/utils/show_sell_graphql.py`` (the standing fixture
identities in the environment), the app's public config is captured with
:func:`tests.e2e.show_sell_stage6_run_manifest.capture_deployed_app_config` when the environment does not
name it, and traces start after login so a Playwright trace never carries a password.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.catalogs_page import CatalogsPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.show_sell_event_page import ShowSellEventPage
from tests.e2e.pages.show_sell_page import ShowSellPage, profile_key
from tests.e2e.show_sell_stage6_run_manifest import capture_deployed_app_config
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_stage2_support as stage2
from tests.e2e.utils import show_sell_stage3_support as stage3
from tests.e2e.utils import show_sell_stage6_slice as slice6
from tests.e2e.utils.auth import login

__all__ = ["STEPS", "JourneyError", "main", "run_journey"]

#: The transitions in the order §6.2.1 walks them.  A step name is what ``--upto`` stops after.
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

#: The slice's personas and the standing fixture identity each one is played by.
PERSONA_OF: dict[str, str] = {"alex": "admin", "casey": "admin2", "morgan": "scout", "riley": "outside"}

#: Minutes the walk reports working in each signup slot.  The slot the walk adds carries the event's
#: window — the slot dialog is label and capacity only — so this number is bounded by how long the
#: slice's event runs, and the board says so: "This slot is N minutes long, so a Scout cannot have
#: worked more than that."
SLOT_MINUTES = 8

#: The slice's Unit zone: the walk types ``datetime-local`` fields in it and reads them back in it.
UNIT_TIMEZONE = "America/Denver"


class JourneyError(RuntimeError):
    """A transition the app did not answer the way the slice declared it."""


# ---------------------------------------------------------------------------
# the environment the lane runs against
# ---------------------------------------------------------------------------


def load_fixture_secrets(path: str | None = None) -> list[str]:
    """Put the fixture identities in the environment from the file that holds them.

    ``scripts/qa_fixture.py`` writes the four fixture passwords to a private file and the runbook sources
    it with ``set -a``.  Reading it here is the same act with one more guard: only the keys the
    environment does not already carry are set, and no value is ever printed — a lane that echoed its own
    environment would put the fixture passwords in the run record.

    Args:
        path: the secrets file; defaults to ``$SS_QA_SECRETS_FILE`` or ``~/.kernelworx/qa-fixture-secrets.json``.

    Returns:
        The key *names* this added, for the run record.
    """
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
    """Name the stack the walk drives, publishing it for the browser and the API alike.

    ``TEST_QA_SHOW_SELL_*`` is what the GraphQL helper reads; ``E2E_BASE_URL`` is what the page objects
    navigate.  One origin drives both, which is what makes a persisted-state read describe the same rows
    the browser just changed.  The app's pool and client ids are public values served in its own bundle:
    capturing them keeps a lane from picking one of the eighteen app clients named ``KernelWorx-Web`` by
    name lookup (``#567``).

    Args:
        app_url: the deployment origin, e.g. ``https://dev.kernelworx.app``.

    Returns:
        The values published, for the run record.
    """
    captured = capture_deployed_app_config(app_url)
    # The GraphQL helper appends /graphql itself: the origin is what belongs in its base URL.
    #
    # These are set, not defaulted.  A value inherited from a previous run's shell survives a
    # setdefault, and then the browser walks one deployment while the persisted-state reads answer from
    # another — a walk whose two halves describe different rows, which is the one failure mode that makes
    # every assertion in it meaningless.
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
    """Which commit the deployment under the walk was built from, and which run put it there.

    An acceptance run proves something about a tree.  Without the deployed SHA and the ``Deploy Dev``
    run that published it, the record says only that some app answered, and a review cannot tell a
    run against the code under review from a run against whatever dev happened to be serving.
    """
    argv = [
        "gh",
        "run",
        "list",
        "--workflow",
        "Deploy Dev",
        "--branch",
        "dev",
        "--status",
        "success",
        "--limit",
        "1",
        "--json",
        "databaseId,headSha,updatedAt,url,event",
    ]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=90)
    except Exception as exc:  # noqa: BLE001 - the identity is recorded, and its absence is recorded too
        return {"ok": False, "refused": f"{type(exc).__name__}: {exc}"}
    if done.returncode != 0:
        return {"ok": False, "refused": (done.stderr or done.stdout).strip()[:400]}
    try:
        latest = (json.loads(done.stdout) or [{}])[0]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "refused": f"unreadable gh output: {exc}: {done.stdout[:200]}"}
    origin = (urlsplit(app_url).netloc or app_url).lower()
    if origin not in str(latest.get("url", "")).lower() and "dev" not in origin:
        return {"ok": False, "refused": f"the Deploy Dev run does not name {app_url}: {latest}"}
    event = str(latest.get("event") or "")
    return {
        "ok": True,
        "runId": str(latest.get("databaseId") or ""),
        "headSha": str(latest.get("headSha") or ""),
        "deployedAt": str(latest.get("updatedAt") or ""),
        "url": str(latest.get("url") or ""),
        "event": event,
    }


# ---------------------------------------------------------------------------
# one browser session per persona, held open across the walk
# ---------------------------------------------------------------------------


class Sessions:
    """Authenticated browser sessions for the slice's personas, plus API tokens for the same identities.

    A persona's context opens on first use and stays open: the walk interleaves the admin's screens with
    the Scout's join and signup, and a session that had to be rebuilt would lose the state the previous
    step left on screen.
    """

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
        """The persona's page, signed in through the shipped login."""
        if persona not in self._pages:
            identity = self._identities[PERSONA_OF[persona]]
            # The browser sits in the Unit's zone: a datetime-local field has to mean the same wall clock
            # to the page and to the product, and a UTC browser typing a Denver clock is an hour of drift.
            context = self._browser.new_context(viewport={"width": 1440, "height": 1000}, timezone_id=UNIT_TIMEZONE)
            context.on("download", lambda download: self.downloads.append(download.suggested_filename))
            page = context.new_page()
            login(page, identity["email"], identity["password"])
            # Tracing starts after login: a trace records request bodies, and login posts the password.
            context.tracing.start(title=f"stage6-{persona}", screenshots=True, snapshots=True, sources=False)
            page.on("response", self._observe)
            self._contexts[persona] = context
            self._pages[persona] = page
        return self._pages[persona]

    def _observe(self, response: Any) -> None:
        """Note every GraphQL call the pages made, by operation and answer code.

        Screenshots show what a screen looked like; only the request log says whether the screen asked the
        stack to do anything at all.  A step that wrote nothing and a step whose write was refused look the
        same on a screen, and the trace files are not readable from inside the run.  No response body is
        kept: the operation, the HTTP status and the GraphQL error codes are the finding.
        """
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
            # An AppSync 200 can carry null data with nothing in errors: the answer, not the status, is
            # what says whether a write landed.
            echoed = json.dumps(answer.get("data") or {}, separators=(",", ":"))[:240]
        except Exception:  # noqa: BLE001 - an unreadable response is still a call that happened
            body, status, codes, echoed = "", 0, [], ""
        operations = re.findall(r"(?:mutation|query)\s+([A-Za-z]+)", body)
        self.calls.append({"operations": operations, "status": status, "codes": codes, "answered": echoed})
        del self.calls[:-200]

    def calls_since(self, mark: int) -> list[dict[str, Any]]:
        """Every GraphQL call since *mark* — the read side of a step's own evidence."""
        return list(self.calls[mark:])

    def mark(self) -> int:
        """Where the call log stands now, for :meth:`calls_since`."""
        return len(self.calls)

    def email_for(self, persona: str) -> str:
        """The fixture email a persona plays, for reading a grant back by who it names."""
        return self._identities[PERSONA_OF[persona]]["email"]

    def token(self, persona: str) -> str:
        """A fresh ID token for the persona, for the API read that follows a UI step."""
        identity = self._identities[PERSONA_OF[persona]]
        self._tokens[persona] = api.sign_in(identity["email"], identity["password"], api.client_id(), api.region())
        return self._tokens[persona]

    def close(self) -> None:
        """Stop every trace into the evidence directory and close the contexts."""
        for persona, context in self._contexts.items():
            with contextlib.suppress(Exception):
                context.tracing.stop(path=str(self._evidence / f"trace-{persona}.zip"))
            context.close()
        self._contexts.clear()
        self._pages.clear()


# ---------------------------------------------------------------------------
# the walk
# ---------------------------------------------------------------------------


class Journey:
    """One attempt at the golden path: the slice, the sessions, and the record of both."""

    def __init__(self, clock: stage3.ScenarioClock, evidence: Path) -> None:
        self.clock = clock
        self.plan = slice6.slice_plan(clock)
        self.evidence = evidence
        self.manifest = slice6.IdVersionManifest()
        self.steps: list[dict[str, Any]] = []
        self._ids: dict[str, str] = {}
        self._signups: dict[str, dict[str, Any]] = {}
        self.sessions: Sessions
        # Set by the entry point: --keep leaves the rows, and the Unit's zone is read back from the stack
        # in step_unit rather than assumed from the browser.
        self.keep = False
        self.run_manifest: dict[str, Any] = {}
        self.deployment: dict[str, Any] = {}
        self.deployment_start: dict[str, Any] = {}
        self.app_url: str = ""
        self.unit_timezone = UNIT_TIMEZONE
        self.walk_start = time.monotonic()

    # -- helpers ---------------------------------------------------------

    def key(self, op: str, step: str = "") -> str:
        """An idempotency key in the §6.1.2 slice's own shape."""
        return f"stage6-{self.plan['lane']}-{op}" + (f"-{step}" if step else "")

    def record(self, step: str, **observed: Any) -> None:
        """Append one step's observation to the run record, stamped with where the walk had got to.

        The elapsed seconds are not decoration: the status ladder (slots while SCHEDULED, minutes once
        open, finalization once closed) is a race against the walk's own pacing, and a plan window set
        without the clock in the record is set by guesswork.
        """
        self.steps.append({"step": step, "atSeconds": round(time.monotonic() - self.walk_start), "observed": observed})
        print(f"[stage6] {step}: {json.dumps(observed, sort_keys=True, default=str)[:400]}", flush=True)

    def bind(self, ref: str, entity_id: str, *, version: int | None = None) -> None:
        """Bind a plan ref to the id the build answered, and remember it for the screens."""
        self.manifest.record(ref, entity_id=entity_id, version=version)
        self._ids[ref] = entity_id

    def product_ids(self) -> dict[str, str]:
        """Product name → product id, read from the Unit Campaign's own catalog.

        Inventory is keyed ``(unitCampaignId, productId)`` and no product id crosses catalogs, so the
        walk's product references are always read back, never assumed from the catalog it created.
        """
        data = api.gql(
            self.sessions.token("alex"),
            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["catalogProducts"],
            {"unitCampaignId": self._ids["unit-campaign"]},
        )
        products = ((data.get("unitCampaignCatalog") or {}).get("products")) or []
        return {str(row["productName"]): str(row["productId"]) for row in products}

    def positions(self) -> dict[str, dict[str, Any]]:
        """``inventoryPositions`` keyed by product id, with the §5.2 formulas checked on the way in."""
        payload = api.gql(
            self.sessions.token("alex"),
            stage2.STAGE_TWO_DOCUMENTS["inventoryPositions"],
            {"unitCampaignId": self._ids["unit-campaign"]},
        )
        # ``gql`` answers the whole data object: the connection is under its field name, and reading
        # ``items`` off the outer object finds nothing and looks exactly like a campaign with no stock.
        rows = list(((payload.get("inventoryPositions") or {}).get("items")) or [])
        problems = stage2.position_arithmetic_violations(rows)
        if problems:
            raise JourneyError(f"the deployed positions break §5.2: {problems}")
        return {str(row["productId"]): row for row in rows}

    def _wait_for_open_event(self, event_ref: str, cap_seconds: int = 900) -> tuple[str, int]:
        """Wait for one event to reach a state the work board accepts, counting the reads."""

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
                # Sleep to the event's own start, then re-read: the stack decides when the status turns,
                # and the row carries the instant it is waiting for.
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
        """Wait for one event to pass its own endAt, counting the reads.

        Finalization waits for the clock — the panel says so, and blocks approval until the event has
        reached its endAt — so the wait is measured against the row's endAt rather than a retry budget.
        """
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
        """The status each screen was told, straight out of its own GraphQL answer.

        The board's lock and the API's status can disagree only if they are reading different things, so
        the pair that decides where the defect lives is the value the page holds and the value the admin
        read holds — not a guess at either.
        """
        seen: list[str] = []
        for call in self.sessions.calls_since(mark):
            for match in re.finditer(r'"(?:status|eventStatus)":\s*"([A-Z_]+)"', str(call.get("answered", ""))):
                seen.append(f"{'/'.join(call.get('operations') or ['anon'])} -> {match.group(1)}")
        return seen[:12]

    @staticmethod
    def _row_status(page: Page, work_test_id: str) -> str:
        """What the board calls this signup row."""
        row = page.get_by_test_id("signup-status-" + work_test_id.removeprefix("work-minutes-"))
        return row.inner_text() if row.count() else "?"

    def _read_until(self, read: Any, is_ready: Any, attempts: int = 8) -> tuple[Any, int]:
        """Read a persisted answer until it appears, counting the reads it took.

        The UI's write is answered by the mutation, but the read the acceptance run checks is a different
        query over a different index, and on this stack that read has been seen to answer empty in the
        second after the write it is meant to prove.  A retry with the count recorded keeps a consistency
        window from being filed as a defect, and keeps a real absence from being hidden: the last read is
        what the step asserts, and the attempt count says how long the stack took to agree.
        """
        value = None
        for attempt in range(1, attempts + 1):
            value = read()
            if is_ready(value):
                return value, attempt
            time.sleep(1.5 * attempt)
        return value, attempts

    def event_detail(self, event_ref: str) -> dict[str, Any]:
        """``showAndSell`` for one event ref, as the API stores it."""
        data = api.gql(
            self.sessions.token("alex"),
            stage3.STAGE_THREE_DOCUMENTS["showAndSell"],
            {"showAndSellId": self._ids[event_ref]},
        )
        payload = data.get("showAndSell") or {}
        if not payload:
            raise JourneyError(f"{event_ref} answers no Show & Sell to its own Unit Admin")
        return dict(payload)

    # -- the transitions -------------------------------------------------

    def _units_screen(self, persona: str) -> ShowSellPage:
        """Open the Unit screen as one identity, answering the marketing page if the app served it.

        The deployed app sometimes answers a signed-in browser at ``/`` with the public landing page —
        its own aria snapshot says the session is live (Dashboard, Sign out) while the body is the
        marketing page.  Following the page's own way in is what a person does; failing on it is how a
        walk dies at step one for a reason that has nothing to do with the code under test.
        """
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
        """Create the Unit, and read back that the API stores it for the same admin."""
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
        # The zone the Unit carries is the zone the event dialog's wall clock means: the walk types a
        # datetime-local value, and the stack turns it into an instant by the Unit's zone, not the
        # browser's.  Reading it back is what keeps a one-hour drift from being filed against the product.
        detail = api.gql(
            self.sessions.token("alex"),
            "query Zone($id: ID!) { unit(unitId: $id) { unitId timezone } }",
            {"id": created},
        )
        self.unit_timezone = str(((detail.get("unit") or {}).get("timezone")) or UNIT_TIMEZONE)
        self.record("unit", unitId=created, storedDisplayName=stored[0].get("displayName"), timezone=self.unit_timezone)

    def step_campaign(self) -> None:
        """Create the catalog and the Unit Campaign through the UI; read both back."""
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
        # The catalog is bound here, by its own owner read, before the Unit Campaign exists.  Bound only
        # after the campaign create, a campaign step that fails halfway leaves the catalog this attempt
        # wrote with no id anywhere — and a row with no id in the cleanup manifest is a row that is never
        # removed, in every run after the one that failed.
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
        # The catalog was created through the catalog screen by name; the campaign answers its id, and
        # an id is the only thing a teardown can act on.
        catalog_id, catalog_name = self._catalog_link()
        if catalog_name and catalog_name != str(self.plan["catalog"]["name"]):
            # The teardown deletes by id.  An id that names a catalog this attempt did not write is a
            # neighboring fixture's row, so the link is checked before the id is ever bound.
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
        """Every campaign this Unit Campaign's own roster rows name.

        ``unitScoutCampaignOrders`` is scoped by the Unit Campaign *and* a campaign, and a Scout's join
        carries the second id — so a roster of joined Scouts answers one per membership, all of them
        this attempt's.  Reading only the first would report one membership's orders as the whole
        attempt's; guessing at them would read somebody else's.
        """
        answered = api.gql(
            self.sessions.token("alex"),
            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"],
            {"unitCampaignId": str(self._ids["unit-campaign"])},
        )
        items = ((answered.get("unitCampaignRoster") or {}).get("items")) or []
        return sorted({str(row.get("campaignId")) for row in items if row.get("campaignId")})

    def _own_catalog_id(self, name: str) -> str:
        """The id of this account's catalog of the given name, read from the account's own catalog list.

        The catalog screen shows the row; the account list names it.  Either way the read is the product's,
        and it is taken before any campaign points at the row.
        """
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
        """The catalog this attempt's Unit Campaign sells from, bound by id.

        The walk created it by name through the catalog screen; the id is what a teardown has to name,
        and a row that is never identified is a row that is never removed.
        """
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
        """Invite the second Unit Admin through the UI, redeem it, and read the two equal grants back."""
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
        # The grant is read back by the email the invite was sent to: an invite names a person, and the
        # answer's accountId is storage's spelling of that account, not the token's own subject.
        expected_email = self.sessions.email_for("casey")
        granted = {str(row.get("email")): str(row.get("accountId")) for row in admins}
        if expected_email not in granted:
            raise JourneyError(f"the redemption was not stored: {self._ids['unit']} answers admins {admins!r}")
        # A UnitAccessGrant has no id of its own: it is the pair (unit, account).  That pair is what the
        # manifest names, so a later step can say which grant it revoked rather than which email it saw.
        self.bind("grant.casey", f"{self._ids['unit']}|{granted[expected_email]}")
        if len(admins) != 2 or {str(row.get("role")) for row in admins} != {"UNIT_ADMIN"}:
            raise JourneyError(
                f"the invite was meant to add one second Unit Admin to {self._ids['unit']}; it answers "
                f"{[(row.get('email'), row.get('role')) for row in admins]}"
            )
        self.record("invite", admins=sorted(str(row.get("email")) for row in admins), grant=self._ids["grant.casey"])

    def step_joins(self) -> None:
        """Create the Scout profiles and their campaigns, join the Unit Campaign by code, read the roster."""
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
        """The profile id in the spelling the join page's option test id carries: bare, not ``PROFILE#``."""
        stored = self._ids[str(self.plan["profiles"][scout]["ref"])]
        return stored.split("#", 1)[-1]

    def _wait_for_join_option(self, joiner: ShowSellPage, scout: str, attempts: int = 10) -> bool:
        """Wait for the join page's picker to list this profile, however it spells the id."""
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
        """Join one profile, re-opening the join page when its picker has not caught up.

        The picker lists the Scout Campaigns a profile can attach, read when the page loads.  The
        campaign was created seconds earlier by this same run, so a picker answering "nothing to attach"
        is a read that has not landed yet, not the rule "a profile with no current campaign cannot join".
        The page is re-opened a bounded number of times before the lane calls it a defect, and the same
        page is re-opened per profile because a finished join ends on the Unit Campaign's roster.
        """
        last = ""
        for attempt in range(5):
            joiner.goto_join()  # noqa: PLR0401
            # The picker is filled by the page's own profile read, which resolves after the lookup form is
            # already on screen.  Opening the picker before that read lands is how a join of a profile the
            # run created seconds earlier reads as "no Scout profiles found": the wait is for the page's
            # read, not for the row, which the API already answers.
            # Match the option the way the page object matches it: the test id suffix has been seen bare
            # and PROFILE#-prefixed, and waiting on one spelling times out while the option sits there.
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
                # What the picker actually held, so the stop names the state instead of guessing at it:
                # the marker means zero candidate profiles reached the page, not that this profile's
                # campaign was offered and disabled.
                options = joiner.page.locator("[data-testid^='join-profile-option-']").count()
                # The row is proved to exist on the server side before the page is tried again: that is
                # what separates "the join page has not read it yet" from "the join rule excludes it".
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
        """Record every receipt through the inventory panel, then read the campaign's positions."""
        page = self.sessions.page("alex")
        show_sell = ShowSellPage(page)
        show_sell.goto_unit_campaign(self._ids["unit"], self._ids["unit-campaign"])
        show_sell.open_stage_two_tab("tab-inventory")
        since = self.sessions.mark()
        product_ids = self.product_ids()
        for product_ref, product in self.plan["catalog"]["products"].items():
            # The read is keyed by the product's *name*: the catalog mints the id, so the only honest
            # join between the slice and the stack is the name the slice asked the UI to type.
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
        # The beginning balances §6.5.2 reconciles against, read while they are still the beginning: every
        # field of the four-box and custody as the stack stores it, before a slot, an assignment, a sale or
        # a custody move exists. The walk cannot re-read this state later, so the walk records it here and
        # the gate re-adds the trail to it (``tests/e2e/show_sell_stage6_gate.py``).
        self.record(
            "balances.opening",
            positions={pid: dict(row) for pid, row in self.positions().items()},
            custody=_custody_balances(self.sessions.token("alex"), self._ids["unit-campaign"]),
        )

    def _custody_key(self, product: str, profile: str) -> str:
        """The key the custody oracle records against: ``profile|product``, both bare ids."""
        return f"{profile_key(self._ids[f'profile.{profile}'])}|{self._ids[f'product.{product}']}"

    def step_custody(self) -> None:
        """Move stock into Scout custody and read both balances back.

        Custody is issued through the API here, not the screens: the shipped custody tab reads
        ``scoutCustodyBalances`` and offers no issue control, and the issue path the product exposes is
        ``issueStockToScout`` (``INV-M-04``) — the same call the Scout-custody oracle reads.
        """
        for entry in self.plan["custody"]:
            # Issuing more than the campaign holds unassigned is a refusal, not a partial write: without
            # this probe the custody oracle could be reading a balance the product never agreed to give.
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
        # ``withScoutQty`` is the balance field; an invented name reads as zero custody and looks like a
        # write the stack refused.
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
        """Create each Show & Sell through the event list's dialog; read status and version back."""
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
                # We Owe is off unless a Kernel turns it on for the event, and the desk refuses an owe
                # line on an event that does not offer it.  The switch answers through its own state.
                switch = page.get_by_test_id("event-we-owe-switch")
                switch.click()
                # The state is the input's own `checked` value: a fixed sleep races the re-render and
                # reports a correctly toggled switch as off.
                page.wait_for_function(
                    "() => document.querySelector('[data-testid=\"event-we-owe-switch\"] input')?.checked === true",
                    timeout=5_000,
                )
                # The test id sits on the control's root; the state lives on its input and in the root's
                # Mui-checked class, so the read-back is taken from where the state actually is.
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
        """Pick the event's earnings split in the dialog, and return what the control then shows.

        The options carry labels rather than test ids, so the join is the label the dialog renders.
        Reading the control back matters: an event that silently inherits the Unit's default divides
        the pool equally no matter how many minutes anybody worked.
        """
        page.locator("[data-testid='event-split-select'] .MuiSelect-select").click()
        page.get_by_role("option", name=_SPLIT_LABELS[method], exact=True).click()
        page.wait_for_timeout(400)
        return page.locator("[data-testid='event-split-select'] .MuiSelect-select").inner_text()

    def step_slots(self) -> None:
        """Add the signup event's slot through the slot board and read the board back."""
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
        """Set the allocations on the allocation tab and read the four-box numbers back per event."""
        page = self.sessions.page("alex")
        events = ShowSellEventPage(page)
        # One event can hold several products; each save is read back against everything the slice has
        # asked that event to hold so far, not against the row it just typed.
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
        """Take the two signup slots from the Scout view, and read the roster of signups back."""
        scout_page = self.sessions.page("morgan")
        for entry in self.plan["signups"]:
            scout = entry["profile"]
            spec = self.plan["events"][str(entry["event"])]
            slot_id = self._ids[f"slot.{entry['event']}"]
            # The Scout tree sits under /show-sell like every other Show & Sell route: the bare origin
            # answers the marketing page, which renders no test ids at all.
            # A fresh mount per attempt: the screen itself asks for a reload when the data behind a
            # take has moved, and the walk takes that instruction literally rather than clicking a row
            # its earlier signups made stale.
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
            # The picker's options are keyed by the id the browser's own read answered, and that id has
            # been seen both bare and PROFILE#-prefixed.  The name the slice typed is the join that holds.
            # The picker fills from the browser's own profile read, which is a different read than the
            # API proof the joins step already has: a profile created minutes ago can be absent from the
            # page while the API names it.  Reload until the page agrees, and record what it offered.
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
            # A take that wrote nothing is the screen refusing, and the screen says why: read the roster
            # back per attempt so the refusal is named at the attempt that made it, not in a count at the end.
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
        # Read every event's roster back: the count the slice declared, and nothing else standing on it.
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
        """Confirm worked minutes on every event the slice put Scouts on."""
        for event_name in sorted({str(entry["event"]) for entry in self.plan["signups"]}):
            self._confirm_work(event_name)

    def _confirm_work(self, event_name: str) -> None:
        """Confirm one event's worked minutes on its work board and read the rows back."""
        page = self.sessions.page("alex")
        spec = self.plan["events"][event_name]
        event_id = self._ids[str(spec["ref"])]
        events = ShowSellEventPage(page)
        events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
        events.open_event(event_id)
        since = self.sessions.mark()
        events.open_tab("tab-signups")
        # Three events run one after another now, so an event can still be scheduled when the walk reaches
        # its board: the wait is per event, measured against that event's own startAt, and the screen is
        # re-mounted afterwards the way a user returning to a started event re-mounts it.
        if str(self.event_detail(str(spec["ref"])).get("status") or "") == "SCHEDULED":
            started_state, started_reads = self._wait_for_open_event(str(spec["ref"]))
            self.record("work.status", event=event_name, status=started_state, reads=started_reads)
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            events.open_event(event_id)
            events.open_tab("tab-signups")
        # The board keys a row slotId#profileId, and the profile half arrives in whichever spelling the
        # read that filled the board used.  Read the rows the board actually drew and join on the bare id.
        # The board writes minutes for an event that is open or closed, never one still scheduled.  The
        # walk's signup event is open when the walk arrives; if the board is locked when it gets here, the
        # event has closed and the walk waits for the stack to call it closed rather than typing into a
        # disabled field.
        board = page.locator("[data-testid^='work-minutes-']").first
        with contextlib.suppress(Exception):
            board.wait_for(state="visible", timeout=15_000)
        if not board.is_editable():
            # A locked board means the event has not started yet — the board writes minutes for an open or
            # closed event, never a scheduled one — and the wait is measured against the event's own
            # startAt rather than a blind retry budget.  A fixed budget is how this lane previously walked
            # into a disabled field: the reads ran out 35 seconds before the event opened.
            open_state, waited = self._wait_for_open_event(str(spec["ref"]))
            self.record("work.status", event=open_state, reads=waited)
            # The board locks on the status its own read answered, and that read can predate the event
            # starting: the trace has the page told SCHEDULED while the admin read names the same event
            # ACTIVE.  A reload is not a re-read (the screen answers from cache), so the walk re-mounts the
            # screen the way a user navigating back into an event does, and only calls the lock a defect if
            # a fresh mount still holds it.
            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
            events.open_event(event_id)
            events.open_tab("tab-signups")
            with contextlib.suppress(Exception):
                page.locator("[data-testid^='work-minutes-']").first.wait_for(state="visible", timeout=15_000)
        # The board fills from its own read, so the rows are not there the moment the tab is clicked.
        with contextlib.suppress(Exception):
            page.locator("[data-testid^='work-minutes-']").first.wait_for(state="visible", timeout=20_000)
        drawn = page.locator("[data-testid^='work-minutes-']").evaluate_all(
            "els => els.map(el => el.getAttribute('data-testid'))"
        )
        if not drawn:
            # One read of what the screen did draw, rather than one guess per component: the board is
            # either not mounted, mounted without rows, or mounted under a different key, and the page's
            # own attribute list says which.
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
                # A disabled minutes field is a product answer, and the answer is in the attributes: the
                # row's own state, the board's note, and the status the API carries for the event.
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
            # The board answers a rejected save with its own error, not with a count: the notes, the
            # board's own control ids, and the calls it made say which of the two this was.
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

    # -- sales and finalization ----------------------------------------

    def step_sale(self) -> None:
        """Enter each sale through the event's own sales desk, then read the desk and the ledger back.

        Two rules shape this step, both the screen's: a sale's instant has to fall inside the event's own
        immutable hours (the desk refuses anything else), and the payment a sale names is a code out of the
        Unit's methods — a built-in answers its own id, a custom method answers ``CUSTOM:<id>``.  The desk
        accepts ACTIVE, ENDED and REOPENED events, so the slice's past events take sales, and the walk types
        their sale times in the Unit's zone rather than the runner's.
        """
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
            # A sale's id belongs in the manifest: the cleanup the slice owes names an order token per
            # sale, and it refuses to invent one the build was never answered.
            named = {_buyer_name(str(entry["buyer"])): str(entry["buyer"]) for entry in self.plan["sales"]}
            for row in rows:
                key = named.get(str(row.get("buyerName")))
                if key:
                    self.bind(f"sale.{name}.{key}", str(row.get("saleId")), version=_as_int(row.get("revision")))

        self.record("stock.afterSales", positions=self.positions())

    def _compare_stored_sales(
        self, event_name: str, rows: list[dict[str, Any]], codes: Mapping[str, str]
    ) -> list[dict[str, Any]]:
        """Compare one event's stored sales against the values this attempt intended, field by field.

        Recording what the ledger answered and moving on proves the walk reached the row.  The oracle is the
        comparison: the total the plan's prices imply, the quantities the desk was typed, the price the sale
        froze at the moment of sale rather than today's catalogue, the payment method the Unit answers by
        code (never by display name, which an admin can rename), the status, and the revision the next
        correction has to condition on.
        """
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
        """Correct one sale through the desk while the event is reopened, and read the revision back.

        The correction the golden path walks is a name written wrong at the table: the sale keeps its id
        and its money, and only the buyer's name moves.  A correction that also moved the total would
        test a different rule and would move the numbers the cent oracles read.
        """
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
            # A row that will not open its correction is the desk stating a rule, and it states it in text:
            # the sale's own row, the panel's notes and the event's status are what say which rule.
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
        """Answer every return line the panel asks about, including the ones that came back empty-handed.

        A return line with no number typed is an unusable answer — the panel names the product and says
        "including zero" — and an unusable answer means the approval is never sent at all: the click
        answers nothing and no request leaves the browser.
        """
        fields = page.locator("[data-testid^='return-actual-']").evaluate_all(
            "els => els.map(el => el.getAttribute('data-testid'))"
        )
        answered: dict[str, str] = {}
        for test_id in fields:
            # A number that differs from what the event expected has to carry a reason; the boxes the walk
            # did not sell come back to the Unit, so the honest answer is the figure the panel expected.
            product = str(test_id).removeprefix("return-actual-")
            expected = (page.get_by_test_id(f"return-expected-{product}").inner_text() or "0").strip()
            page.get_by_test_id(str(test_id)).fill(expected)
            answered[str(test_id)] = f"{expected} of {expected}"
        return answered

    @staticmethod
    def _confirm_cash_counted(page: Page) -> int:
        """Type the counted cash the panel expects, and return the cents it typed.

        An empty cash field is an unusable answer, not a missing optional: the approval sends nothing
        and says so only in an unlabeled note, which is why the walk fills the panel's own figure first.
        A count that matches the expected figure needs no adjustment and no explanation.
        """
        expected_text = page.get_by_test_id("cash-expected").inner_text()
        figure = re.search(r"[-+]?\d[\d,]*\.\d{2}", expected_text)
        counted = int(round(float(figure.group(0).replace(",", "")) * 100)) if figure else 0
        page.get_by_test_id("cash-actual").fill(str(counted))
        if page.get_by_test_id("cash-actual").input_value() != str(counted):
            raise JourneyError(
                f"the cash card kept {page.get_by_test_id('cash-actual').input_value()!r}, the walk typed {counted}"
            )
        return counted

    @staticmethod
    def _choose_payment(page: Page, test_id: str) -> None:
        """Open the desk's payment select and pick one option, or say what the select was doing.

        A MUI Select opens only when its control is enabled: an empty menu is the form refusing the draft
        it was handed, and the form's own error note is the answer, so the walk reports that rather than
        an empty option list.
        """
        for _ in range(3):
            page.locator("[data-testid='sale-payment-method'] .MuiSelect-select").click()
            with contextlib.suppress(Exception):
                page.locator("[role='listbox']").first.wait_for(state="visible", timeout=5_000)
            # The options are the Unit's payment methods, fetched when the desk opens.  An empty menu is
            # just as likely to be that fetch not having landed as a form that refuses its draft, and the
            # two look identical for the length of one read: give the fetch its moment before judging.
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
        """The code the desk names each slice payment by, creating the custom methods it needs.

        The desk offers the Unit's methods, and a sale snapshots the *code*: a built-in answers its own id,
        a custom method answers ``CUSTOM:<id>``.  Cash has to stay the built-in, because expected cash is
        counted from that code alone and no display name is ever parsed for cash.
        """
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
        """RPT-06's two Council Needs figures, read from the rows at three moments.

        The report screen that shows these numbers belongs to a later stage, so the walk reads the raw
        quantities the report is assembled from — the position row's sellable and unassigned Kernel
        counts and the obligation's open owed quantity — and applies the specification's two formulas
        itself.  With Scout custody and the Council's on-order quantity are read and recorded alongside
        every figure and never enter it (RPT-08, RPT-09): that is what a later screen cannot quietly
        change.
        """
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
        # RPT-09 says the Council's on-order quantity never enters either figure.  A zero sitting in the
        # position row cannot prove that: 0 subtracted and 0 ignored look identical.  Put a real quantity
        # on order for the owed product first, so the same three figures have to survive a non-zero one.
        # The plan's product key, not the runtime id: the cleanup manifest derives this write's
        # idempotency key from the plan, and a key built from a runtime id could never be declared there.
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
        # Judged over the whole ladder, not inside it: a stage of the ladder has not seen the on-order
        # figure yet, and a claim about all three readings cannot be settled by the first one.
        # Every reading, not one of them: an on-order figure that appears once and vanishes is a
        # precondition the ladder did not hold, and RPT-09 would have been asserted against a zero.
        missing = [read for read in readings if int(read.get("onOrder", 0)) != slice6.COUNCIL_ON_ORDER_QTY]
        if missing:
            raise JourneyError(
                f"the Council put {on_order['quantity']} of {name} on order and these Needs readings did not "
                f"carry it (expected councilOnOrderQty {slice6.COUNCIL_ON_ORDER_QTY}): {missing}"
            )
        self.record("needs.ladder", readings=readings, onOrder=on_order["detail"])

    def _we_owe_obligation(self, event_id: str, product_id: str) -> dict[str, Any]:
        """The owed rows this event wrote for one product, with the open quantity computed from the record."""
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
        """Record a real Council on-order balance for the owed product, or the product's refusal.

        ``adjustCouncilOnOrder`` is the only path to that balance and it never touches Kernel stock, which
        is exactly the property RPT-09 claims of the Needs figures: a quantity that exists on the row and
        changes nothing is a stronger claim than a zero that could not have.
        """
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
        """Record one fulfillment against the event's owed rows, in the source the oracle names."""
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
            # Kernel stock has to be reserved against the obligation before it can be fulfilled from it;
            # the write says so: 'Only 0 kernels are reserved for this obligation; fulfill Kernel stock up
            # to that or record the rest as EXTERNAL_COUNCIL.'  The reservation is its own write and it
            # moves stock out of sellable and unassigned, so what it did to the shelf is recorded next to
            # the figures that depend on it.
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
            # The reservation is a write against the same row, so the version read before it is already
            # stale — the fulfillment says so: 'This obligation changed since you read it.'  The version
            # sent is the one the shelf now answers.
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
        """Open this event's panel from the list, and say what the list answered if it is not on it.

        A Playwright timeout on the row's link reports the selector and nothing else: it cannot tell a
        slow list from a list that filtered the event out, and the second is a product question. The
        walk therefore re-navigates once, and on the second miss records the rows and notes the list
        actually rendered before it stops.
        """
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
        """Finalize, reopen and re-finalize through the event's own panel, keeping every version."""
        for state in self.plan["finalizationStates"]:
            event_name = str(state["event"])
            ref = str(self.plan["events"][event_name]["ref"])
            event_id = self._ids[ref]
            page = self.sessions.page("alex")
            events = ShowSellEventPage(page)
            self._open_event_panel(events, event_id, event_name)
            since = self.sessions.mark()
            observed = {"preview": _preview_of(events)}
            # Approval waits for the clock: the panel blocks it until the event has passed its own endAt,
            # so the walk waits on the row's endAt and re-mounts the panel the way a user returning to a
            # closed event does, instead of clicking a button the panel has not unlocked yet.
            event_ref = str(self.plan["events"][event_name]["ref"])
            if str(self.event_detail(event_ref).get("status") or "") in ("SCHEDULED", "ACTIVE"):
                closed_state, waited = self._wait_for_closed_event(event_ref)
                self.record("finalization.wait", event=event_name, status=closed_state, reads=waited)
                self._open_event_panel(events, event_id, event_name)
            for sequence, want in enumerate(state["sequence"], start=1):
                # Every transition starts by re-mounting the panel: the correction walks over to the sales
                # desk, the history tab swaps the card away, and a control read from a screen the walk has
                # since navigated out of answers as a timeout, not as a rule.
                events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
                events.open_event(event_id)
                events.open_tab("tab-finalization")
                if want == "FINALIZED":
                    if not getattr(self, "_forced_warning_done", False):
                        # The accessibility gate needs a fixture that RENDS a warning, not a step
                        # that might find none. Approval waits for the clock, so the panel the walk
                        # opens first on the first not-yet-ended event already renders the shipped
                        # blockers list (EVENT_NOT_ENDED names the rule on its face) - no writes,
                        # no fixture churn. Verify the rendered warning is announced through a live
                        # region and pin the issues panel's polite promise, then name the codes.
                        preview_body = api.gql(
                            self.sessions.token("alex"),
                            _FINALIZATION_PREVIEW_Q,
                            {"showAndSellId": event_id},
                        )["showAndSellFinalizationPreview"]
                        issues_body = list(preview_body.get("issues") or [])
                        if issues_body:
                            self._forced_warning_done = True
                            # re-mount so the panel answers with this preview, not an earlier mount
                            events.goto_events(self._ids["unit"], self._ids["unit-campaign"])
                            events.open_event(event_id)
                            events.open_tab("tab-finalization")
                            # the panel fetches its own preview asynchronously (measured: the
                            # blockers Alert mounts only once that fetch lands, and a locator
                            # evaluated during the gap reads an empty page), so the walk waits
                            # for the warning to mount before counting anything.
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
                            # announced means live semantics reach the screen reader: a warning
                            # is announced when its element carries an implicit live role (alert
                            # and status ARE live regions per ARIA), an aria-live attribute on
                            # itself, or an aria-live ancestor (measured: the issues Alert carries
                            # role=alert plus its own aria-live=polite - a descendant-only selector
                            # matched none of those and accused the product of silence it did not
                            # have). RENDERED and ANNOUNCED come from the ONE warnings array, so
                            # the comparison is apples-to-apples: a warning row inside an explicit
                            # live region counts in both; a plain non-live row counts rendered only.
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
                    # The panel's approval is computed over three drafts — counted cash, the return counts,
                    # and who holds the rounding cents — so all three are answered before the walk asks
                    # whether approval is offered.  Asking first reads a blocker that the walk itself caused
                    # by leaving a draft blank; the blockers the panel names after a full answer are the
                    # product's answer, and those are the finding.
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
                        # The panel refuses the approval and names why; the blockers are the finding.
                        raise JourneyError(
                            f"{event_name} will not offer approval: "
                            f"issues {page.get_by_test_id('finalization-issues').all_inner_texts()}, "
                            f"notes {page.get_by_test_id('finalization-stale-note').all_inner_texts() + page.get_by_test_id('finalization-picture-stale-note').all_inner_texts()}, "
                            f"preview {observed.get('preview')}, "
                            f"unassigned {page.get_by_test_id('finalization-unassigned').all_inner_texts()}, "
                            f"roundingRemaining {page.get_by_test_id('rounding-remaining').all_inner_texts()}"
                        )
                    # The accessibility warnings are gated evidence, not a coverage note: every
                    # warning the guidance panel actually renders must be announced through an
                    # accessible live region, and the panel's own issues warning carries the
                    # promise on its face (aria-live=polite in FinalizationPanel.tsx). Count the
                    # rendered warnings at the approval point and name them in the record.
                    # the same single-array count as the forced-warning probe above: rendered
                    # and announced from one warnings array, so "renders warnings and announces
                    # none" stays a check that can actually fire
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
                    # The event-level shares have to be read before the approval too: the plan's numbers
                    # are one event's boxes, and the only way to know the approval moved them is to have
                    # seen them standing where they were.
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
                        # A reopen that did not land is not a state the walk can correct inside: the desk
                        # refuses with the event's stored status, and correcting against a finalized event
                        # would be a walk inventing its own precondition.  Say what the panel said, retry
                        # once from a fresh mount, then stop.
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
                # The stored version is the truth of the transition; the chip is what the panel chose to
                # call it, and the walk records that word rather than asserting on it.  Reopen suspends
                # the version that stands; re-finalizing supersedes it and appends the next one.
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
                # The chip first, because opening the history tab swaps the panel and unmounts it: a
                # handle taken after that read is a node that no longer exists.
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
            # Both finalizations of a reopened event have to survive the run: a historical report names
            # the version it was assembled from, so the ids go into the manifest, not just the screen.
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
        """Every movement the campaign answers, keyed by id, with the fields that attribute it.

        ``showAndSellId`` and ``finalizationId`` are the whole point of reading movements: a row that
        changes a balance without naming the event it belongs to can be credited to any transition in
        the ladder, which is exactly how a late reduction passes an oracle that only sums the product.
        """
        # A page is at most 100 rows and a ladder writes more than that, so the read follows the cursor
        # to the end: a movement read that stops at page one silently drops the rows an oracle needs.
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
        """What the approval just wrote, read against what the plan says it had to write."""
        fresh_rows = [
            row for row in self._movement_rows().values() if str(row.get("movementId")) not in movements_before
        ]
        fresh = [row for row in fresh_rows if str(row.get("movementType")) == "EVENT_AUTO_REDUCE"]
        auto = fresh
        positions_after = self.positions()
        event_id = str(self._ids[str(self.plan["events"][event_name]["ref"])])
        # The approval this click created, by id.  A movement naming an older version — or none — is not
        # this approval's evidence, however well the balances add up around it.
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
            # assignedOpenQty is the campaign's box: the sum over every event's reservation.  An approval
            # writes more than the reduction — the event's own reservation is released in the same breath —
            # so the balance has to equal the sum of every row the approval wrote, each of them attributed.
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
                    # The plan names the event by ref; the row names the id the create answered.  A ref
                    # never equals an id, so this comparison found no plan row and the delta went unchecked.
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
        """The four-box and Scout-custody oracles, read from the balances and the movement trail.

        ALLOC-06 is why the slice's caramel is four boxes: three assigned to Morning and three to
        Afternoon is over the count by two, allowed because the two events do not run at the same
        instant, Morning sells two and is finalized, and Afternoon's assignment becomes the two boxes
        that physically remain — written as an ``EVENT_AUTO_REDUCE`` movement, not as a quieter
        recomputation nobody can point at.  Scout custody is read beside it: nothing in finalization
        may move a box a Scout is holding.
        """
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
        # Keyed 'profile|product': the evidence is written as JSON, and a tuple key stops the walk in
        # the middle of recording itself.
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
        # Four boxes answered at the moment the allocations were saved, two boxes fewer once Morning sold
        # two of them and the buyers walked off with them: the boxes the sale moved are the only ones that
        # left the location, and an allocation that was never sold never went anywhere.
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
        # The trail is the oracle, not a decoration: the reduction has to name this product, carry a
        # negative assigned delta, and account for exactly the boxes that stopped being assignable.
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
        # §6.5.2's evidence, written at the walk's own read sites.
        self.record("balances.ledger", **self._balance_ledger())

    def _balance_ledger(self) -> dict[str, Any]:
        """Both ends of every balance and the whole movement trail between them.

        The walk does no arithmetic here on purpose. It records what the stack answers at the start of the
        ladder, what it answers at the end, and every ``inventoryMovements`` row in between, and the stage
        gate re-adds them independently: a reconciliation computed by the code that made the writes only
        ever agrees with itself, which is the defect §6.5.2's word *independent* names.
        """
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
        """Type the Kernel's answer to the cent the split cannot place.

        A three-way split of $100 is 3333 cents each with one cent standing over, and the approval is not
        complete until somebody says who holds that cent.  The plan names the Scout for each approval of
        the event, which is how the reopening's answer — the cent on a different Scout — is a different
        answer rather than the same one retyped.
        """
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
        # The card keeps the answer as a draft until somebody says so, and the approval reads the saved
        # draft: a Save button left alone leaves the cent unassigned and the panel says exactly that.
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
        """Read the credit rows the newest approved version wrote, and hold them to the plan's cents."""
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
        # Every cent has to be in the column that names it.  A row whose amount is right but whose base
        # and rounding are not is a split that will not survive a reopen, and a total-only check passes it.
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
        """Try the administrative reads of this Unit's event as an identity that owns a different Unit.

        The card asks for direct API authorization checks, which means the reads sent without a browser
        in front of them: the walk's own ids, someone else's token, and the answer the stack gives.
        """
        # The outsider owns a Unit of its own, created the same way alex created ours: an identity with no
        # Unit anywhere is a weaker authorization test than one that administers a different Unit, and the
        # cleanup manifest the slice owes names this Unit too.
        unit = self.plan["outsiderUnit"]
        # The Unit is written through the API, and the reason is recorded rather than smoothed over: the
        # deployed app answers a signed-in identity that owns no Unit with the public marketing page on
        # every route — /show-sell/units redirects to /, and the page carries no test id at all — so the
        # create dialog is unreachable to it in this build.  That is a finding about onboarding, not a
        # step of this golden path: what this step needs is an identity that administers a different Unit,
        # and the product mutation it would have used is the same one the dialog sends.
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
                # A refusal is only a refusal when the product says the reason it documents.  A network
                # timeout, an invalid document or an unrelated server error is a run that learned
                # nothing, and calling it a denial is how an access-control hole passes review.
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
                # An empty page is not the documented refusal: it is what a read that never checked
                # scope answers when the caller is not on the Unit.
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

    # -- teardown --------------------------------------------------------

    def _recorded(self, step_name: str) -> dict[str, Any]:
        """The observed payload of an earlier record from this walk, newest match first."""
        for entry in reversed(self.steps):
            if str(entry.get("step")) == step_name:
                return dict(entry.get("observed") or {})
        return {}

    def _owed_cleanup(self) -> dict[str, Any]:
        """The teardown this slice owes, as the fixture module computes it, before anything is swept."""
        keys = list(slice6.idempotency_keys(self.plan, self.clock))
        try:
            return dict(slice6.cleanup_manifest(self.plan, self.manifest, keys))
        except slice6.SliceError as exc:
            return {"unavailable": str(exc)}

    def _verify_cleanup(self) -> dict[str, Any]:
        """What the stack still answers after the teardown ran — the sweep's own receipt.

        A walk that only claims it cleaned up proves nothing: the Unit and the Scout profiles are read
        back from the same paged reads that found them in the first place.  The sweep is eventually
        visible, so one short retry pass distinguishes "not yet" from "still there".
        """
        if self.keep:
            return {"kept": True, "reason": "--keep was asked for; the rows stay on the stack"}
        if not self._ids:
            # Nothing was ever answered with an id, so there is nothing to look for: the record says the
            # walk stopped before it wrote a row rather than claiming a clean sweep.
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
        """Cancel what the walk wrote, in the order the rules require, then run the sanctioned sweeper.

        The sweep is the only thing that removes a row: this walk never deletes from a table directly, so
        a blocked sweep is reported rather than worked around.
        """
        rows: list[dict[str, str]] = []
        # Residue evidence comes first, before a single mutation.  The product's scoped reads are keyed by
        # the Unit and Campaign grants this teardown revokes, and by the campaign the sweep deletes: a
        # census taken after them answers "Unit not found" and the run loses the only proof it has that a
        # table it cannot scan holds nothing of this attempt.  A read that fails is recorded as failed
        # and leaves its table unproven; it never cancels the cleanup that follows.
        # A canary that counts whatever rows a shared stack happens to hold is a canary that cannot run
        # on a fresh pool: the walk would finish, sweep, and then have nothing to compare.  This attempt
        # therefore writes its own lane — a Unit of its own, touched by no step of the walk and named by
        # no sweep token — and compares that row's persisted state across the sweep.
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
        # --keep exists for a live diagnosis: the rows stay, and the record says so, so the next reader
        # knows the stack still carries this attempt rather than assuming a sweep ran.
        # The walk created Scout profiles on a shared fixture identity, and the sweeper does not remove a
        # profile.  Left behind, they push the join and signup pickers past their page of 50 and the next
        # run cannot see the profile it just created — the walk's own runs did that to this stack twice.
        rows.append(stage2.cleanup_row("PROFILE-TEARDOWN-01", self._delete_profiles()))
        # A Unit has no delete path in the product — deletion is out of scope for this capability — and the
        # sweeper removes its grants and markers but not the row, so every attempt leaves a Unit on its
        # creator's list until the list runs past its page of 50 and the create dialog's own row check
        # stops seeing the new row.  Revoking the creator's grant is a product mutation the admin can make,
        # and it takes the Unit off the tenant's screen: the row remains, the record says so, and the
        # sweeper's missing scans on four tables are reported rather than papered over.
        rows.append(stage2.cleanup_row("UNIT-UNLINK-01", self._unlink_units()))
        # The catalog is the one row this walk creates that the sweeper deliberately preserves
        # ("catalogs are preserved" on account deletion).  The product's own soft-delete is the path.
        rows.append(stage2.run_cleanup_step("CATALOG-TEARDOWN-01", self._delete_catalog))
        tokens = [] if self.keep else self._sweep_tokens()
        findings: dict[str, Any] = {}
        if tokens:
            code, blocked, lines = stage2.fixture_sweep(tokens)
            # The sweep's own words are the evidence.  Counts alone let a run that removed nothing look
            # identical to a run that removed everything: BLOCKED names the tables the fixture identity
            # cannot read, LEFT names the rows that survived this lane's tokens.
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
                # The report verbatim, not its shape: the first lines of a refused sweep say which
                # token the sweeper refused, and a count cannot say that.
                "report": lines[:20],
                "blockedLines": blocked[:6],
                "residueCensus": census,
                # What each scoped read answered, failures included: a table left unproven has to say
                # what was tried and what it got back, or a missing read and a refused one are the same
                # mystery to whoever reads this next.
                "censusReads": census_counts,
                "unproven": unproven,
            }
            rows.append(
                stage2.cleanup_row(
                    "FIX-CLEANUP-01",
                    f"exit={code} verdict={verdict} left={findings['counts']['left']} blocked={findings['counts']['blocked']} lines={len(lines)}",
                )
            )
        after = self._canary()
        lane_after = self._canary_lane_state(canary_unit)
        rows += self._canary_findings(before, canary_unit, lane_before, lane_after)
        # Survival proven, the lane still has to go home.  Leaving a fixture behind because it was useful
        # for one comparison is how a stack fills with rows nobody owns, so the canary gets its own sweep,
        # aimed at exactly the two rows this attempt wrote for it — the Unit and the marker its create
        # sent — after the comparison that needed it standing.  Stage 2's lane does the same thing.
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
        """Soft-delete the catalog this attempt created, as its owner, and prove the row is gone.

        A catalog is a removable row: unlike a finalized event, the product offers a path.  So a
        timeout, a refusal or a ``false`` answer is this lane's work not done and travels upward as a
        failure, and the read-back has to agree — the owner's catalog list no longer answers the id.
        Turning any of that into a "blocked" observation is how a stack quietly keeps a row and the run
        still exits zero.
        """
        catalog_id = self._ids.get("catalog") or ""
        if not catalog_id:
            raise stage2.CleanupBlocked("no catalog id was bound; the row cannot be named for removal")
        answered = api.gql(
            self.sessions.token("alex"),
            "mutation StageSixDeleteCatalog($id: ID!) { deleteCatalog(catalogId: $id) }",
            {"id": catalog_id},
        )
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
        """One product read per table the sweep cannot open, taken while this attempt's rows exist.

        Each entry is the count that read answers for this attempt's own ids, or the error it answered.
        A count is what lets a blocked table be enumerated under the cleanup amendment; an error leaves
        that table unproven, which keeps the run from calling itself clean.
        """
        events = [str(spec["ref"]) for spec in self.plan["events"].values() if str(spec["ref"]) in self._ids]
        token = self.sessions.token("alex")
        campaign_id = self._ids.get("unit-campaign")
        counts: dict[str, Any] = {}

        def read(name: str, fn: Callable[[], int]) -> None:
            # Every one of these reads is scoped to this attempt's own ids, so an attempt that stopped
            # before it wrote the rows answers zero — which is a statement about the blocked table, not
            # a gap in it.  Only a missing scope is an error.
            if not campaign_id:
                counts[name] = {"error": "this attempt created no Unit Campaign to scope the read"}
                return
            try:
                counts[name] = fn()
            except Exception as exc:  # recorded, not raised: the cleanup below still has to run
                counts[name] = {"error": f"{type(exc).__name__}: {exc}"}

        def read_scoped_by_event(name: str, fn: Callable[[], int]) -> None:
            """A read keyed by this attempt's events: with no events written, the answer is zero rows."""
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
        """A scoped product read behind every table the sweep could not open.

        The cleanup amendment accepts residue that is enumerated and attributed, and refuses residue
        that is simply unread ("nothing may be reported as cleaned that a re-read still answers").
        These are the reads the product itself gives for this attempt's own ids; a blocked table with no
        read behind it stays unproven and keeps the run from calling itself clean.
        """
        # The table's own name decides which read stands in for it.  Mapping a sale count onto the
        # individual-orders table, or a finalization count onto the order-fulfillments table, would
        # enumerate the wrong rows and still read as a full accounting.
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
                # The read exists and failed: the table stays unproven, and the record says which read
                # and what it answered, so a missing read and a refused one are not the same mystery.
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
        """What the canary comparison earns: the survival row, and the note an empty pool deserves.

        The provisioned lane is the claim now.  A pool with no other rows in it says the stack is clean,
        not that the sweep disturbed something it should not have, so an empty ambient snapshot is
        recorded and carried on — the lane row is what a run lives or dies on.
        """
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
        """The two tokens that account for the canary lane, and nothing else."""
        return [
            slice6.sweep_token("unit", canary_unit),
            slice6.sweep_token("idem", slice6.canary_marker_key(self.plan, self.clock)),
        ]

    def _canary_lane_present(self, canary_unit: str) -> bool:
        """Does the canary Unit still answer to its own owner?"""
        token = self.sessions.token(str(self.plan["canaryUnit"]["creator"]))
        return any(str(row.get("unitId")) == canary_unit for row in _owned_units(token))

    def _canary_lane_sweep(self, canary_unit: str) -> list[dict[str, str]]:
        """The sanctioned sweeper, scoped to the canary lane alone, then the read-back that settles it."""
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
        # The read-back alone is not a verdict.  ``myUnits`` drops a Unit whose METADATA row is gone even
        # when a GRANT row of that Unit survived or its delete errored, so a partial deletion looks
        # exactly like a clean one.  The shared sweep verdict judges what the sweeper reported — left,
        # failed and unknown fatal; the four scan-denied tables accepted and named, as in the lane sweep
        # — and the Unit read-back is the second of two answers, not the only one.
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
            # The sweep was aimed at this Unit and it still answers: that is a cleanup that did not
            # happen, and the row says so rather than letting the record read clean.
            return [
                stage2.cleanup_row(
                    "CANARY-LANE-02",
                    f"{summary} :: the canary Unit still answers to its owner",
                    result=stage2.CLEANUP_FAILED,
                )
            ]
        return [stage2.cleanup_row("CANARY-LANE-02", summary)]

    def _create_canary_unit(self) -> str:
        """Write the lane the sweep must leave alone, under an identity that touches nothing else here.

        Riley owns this Unit and no step of the walk reads or writes it.  Its data id is this attempt's
        with a ``-canary`` marker, and no sweep token names it, which is the point: it is the row the
        cleanup has to survive untouched.  Riley writes it because Riley is the one fixture identity the
        walk's own Unit grants never cover.
        """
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
                        # The key the slice declares, not a local spelling: a marker the cleanup manifest
                        # does not name is a row the sweep cannot find, and the run would report a lane it
                        # cannot account for.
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
        """The canary Unit's persisted row, read through its owner."""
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
        """The standing pool's own rows, excluding every id this attempt wrote.

        Counting only this attempt's rows proves the sweep removed what it should.  The canary is what
        proves it removed nothing else: rows under the same fixture identities that belong to other
        attempts, captured before any cleanup mutation and again after the sweep.

        This cannot be an unused persona.  The fixture ships four lane identities and this attempt writes
        under three of them — Riley creates the outsider Unit the denial step needs — so independence is
        carried by the rows, not by the caller: every id this attempt created is excluded, and what is
        left is the previous attempts' Units and profiles the sweep must not disturb.
        """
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
        """Revoke this attempt's Unit grants, so the attempt stops being visible to the identities that wrote it."""
        revoked, refused = 0, []
        # The canary Unit is not in this list on purpose.  Its only admin is the fixture identity that
        # created it, and the product refuses the removal outright — "This is the last Unit admin" — so a
        # hand revoke here would record a refusal the sweep then resolves: the lane sweep deletes a
        # fixture-owned Unit's METADATA and GRANT rows directly.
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
        """Delete the Scout profiles this attempt created, as their owner."""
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
        """The typed tokens this attempt can honestly name, or the reason it cannot name them all."""
        keys = list(slice6.idempotency_keys(self.plan, self.clock))
        # The canary's marker is reserved for the canary sweep.  Left in this list, the lane's sweep
        # deletes part of the canary before the comparison that needs it intact: the Unit row survives
        # because no token names it, but the marker beside it does not, and the record would describe a
        # lane the isolation check never saw whole.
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

    #: Sentences the product uses when a removal is closed by the event's own lifecycle rather than
    #: refused as a defect. A Stage 6 ladder finalizes its events, and finalization is what closes them.
    _LIFECYCLE_CLOSURES = (
        "This event is finalized. Reopen it before correcting a signup",
        "Slots can only be changed while the event is scheduled",
        "Only an event that has not started can be cancelled",
    )

    def _blocked_by_lifecycle(self, step: str, exc: Exception) -> stage2.CleanupBlocked:
        """Turn a lifecycle closure into a blocked cleanup row that carries the product's sentence."""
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
        # The ladder itself moves the signup's version under the row it recorded at signup time — a
        # finalization, a reopen, a correction all touch it — and the product says so in one sentence:
        # "The signup changed since you read it. Re-read it and retry with the version the read
        # answered."  That is what this does.  Reusing the attempt's own idempotency key is safe: a
        # refused mutation wrote nothing, so the retry is the same write, not a second one.
        errors: list[str] = []
        for _ in range(4):
            # The version is read through the Unit Admin's signup read — the same read the ladder used
            # to count these rows.  Ask the Scout for it and the read answers the outsider's sentence,
            # "Unit not found", and the cleanup row reports that instead of the refusal it is retrying.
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
                # Every attempt is kept, oldest first: a retry with a re-read version is a different
                # mutation, and the answer that explains the row is the first one, not the replay's.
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

    # -- the whole walk ---------------------------------------------------

    def walk(self, upto: str) -> dict[str, Any]:
        """Run the transitions through ``upto``, then tear down what was written."""
        if upto not in STEPS:
            raise JourneyError(f"--upto must be one of {', '.join(STEPS)}")
        # A walk that stopped halfway still wrote rows: the teardown is what keeps a debugging run from
        # leaving a Unit, a campaign and a join on the shared stack for the next lane to trip on.  The
        # stop is re-raised after the record, because the reason a walk stopped is the finding.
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


# ---------------------------------------------------------------------------
# reads and small UI mechanics shared by the steps
# ---------------------------------------------------------------------------


def _datetime_local(iso_utc: str, zone: str = UNIT_TIMEZONE) -> str:
    """The value a ``datetime-local`` field carries for one UTC instant, in the Unit's zone."""
    moment = dt.datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(ZoneInfo(zone))
    return moment.strftime("%Y-%m-%dT%H:%M")


ALL_TEST_IDS_JS = "() => [...document.querySelectorAll('[data-testid]')].map(el => el.getAttribute('data-testid'))"


def _canary_drift(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """What the teardown did to the standing fixture's own rows, by id and by state."""
    drift: dict[str, Any] = {}
    for kind in ("units", "profiles"):
        wanted, got = dict(before.get(kind) or {}), dict(after.get(kind) or {})
        drift[f"{kind}Removed"] = sorted(set(wanted) - set(got))
        drift[f"{kind}Added"] = sorted(set(got) - set(wanted))
        drift[f"{kind}Renamed"] = sorted(key for key in set(wanted) & set(got) if wanted[key] != got[key])
    return drift


def _enumerated_statement(statement: str | None) -> bool:
    """Whether a census entry closes a blocked table: only a count of rows that still answer.

    A statement that the read itself failed names what was tried, which is worth recording, but it does
    not prove the table holds nothing for this attempt — so the table stays unproven and the verdict
    keeps the run from calling itself clean.
    """
    text = statement or ""
    return bool(text) and not text.startswith("unproven:")


def _table_of_line(blocked_line: str) -> str:
    """The physical table one ``BLOCKED`` sweep line names."""
    _word, _space, rest = blocked_line.partition(" ")
    table, _colon, _reason = rest.partition(":")
    # The sweeper writes "BLOCKED table <name>: <reason>"; the name is what a census key and a
    # per-table read have to agree on, so the leading word comes off here rather than at every use.
    return table.strip().removeprefix("table ").strip()


def _classify_sweep(lines: Sequence[str]) -> dict[str, list[str]]:
    """Split a sweeper report into the classes the shared cleanup verdict judges.

    The same bucket names the stage 2/3 lanes use, so a Stage 6 residue and a Stage 3 residue mean the
    same thing to whoever reads the record.
    """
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
    """Every Unit the identity can see, page by page — one page is not the answer on a shared stack."""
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
    """Every profile the identity owns, page by page.

    The shared helper asks for one page.  On a fixture identity that later lanes have also used, one page is
    not the answer: the walk created a profile the write accepted, and the read still named another lane's
    hundred.  Paging is what makes "not answered" mean what it says.
    """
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
    """Wait for a profile the write just accepted to answer to its owner.

    A read made in the same second as a write is not a second write: on this stack the owner read has been
    seen to answer without a profile the mutation returned a moment before.  Waiting is what keeps that
    from being reported as a product defect, and the names seen on the way are recorded so a real absence
    still says what the stack answered.
    """
    seen: list[str] = []
    for attempt in range(attempts):
        seen = sorted(str(row.get("sellerName")) for row in _owned_profiles(token))
        if name in seen:
            return _profile_id_named(token, name), seen
        time.sleep(2.0 * (attempt + 1))
    return "", seen


def _profile_id_named(token: str, seller_name: str) -> str:
    """The profile id the API answers for one seller name, read after the UI created it."""
    return next(
        (str(row["profileId"]) for row in _owned_profiles(token) if str(row.get("sellerName")) == seller_name),
        "",
    )


def _campaign_id_named(token: str, profile_id: str, name: str) -> str:
    """The Scout Campaign id the API answers for one profile and name."""
    rows = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["scoutCampaigns"], {"profileId": profile_id})
    items = (rows.get("listCampaignsByProfile") or {}).get("campaigns") or []
    return next((str(row["campaignId"]) for row in items if str(row.get("campaignName")) == name), "")


def _record_receipt_through_ui(page: Page, *, name: str, quantity: int, evidence: Path) -> dict[str, Any]:
    """Record one receipt through the inventory panel's own dialog.

    The panel's test ids sit on the MUI field wrappers, not on the control inside: the wrapper is a div,
    so the click and the fill have to reach the select and the input the wrapper renders.  What the menu
    actually offered and what the dialog answered back are returned for the run record, because a receipt
    that wrote nothing looks identical to a receipt whose dialog refused the draft — only the dialog says
    which one happened, and only in pixels if the record does not carry it.
    """
    page.get_by_test_id("record-receipt").click()
    page.locator("[data-testid='stock-product'] .MuiSelect-select").click()
    offered = [option.inner_text() for option in page.get_by_role("option").all()]
    page.get_by_role("option", name=re.compile(re.escape(name))).click()
    page.locator("[data-testid='stock-quantity'] input").fill(str(quantity))
    # The footer button by its own label: a test id on a MUI Dialog footer can sit under the modal
    # overlay, and a click that lands on the overlay closes the dialog without sending anything — which
    # looks exactly like a receipt the stack refused, with no request to read.
    page.get_by_role("button", name="Record receipt").click()
    page.get_by_test_id("form-dialog-confirm").wait_for(state="detached", timeout=20_000)
    panel = page.locator("[data-testid^='position-count-']").all_inner_texts()
    page.wait_for_timeout(500)
    alerts = page.locator("[role='alert']").all_inner_texts()
    if alerts:
        page.screenshot(path=str(evidence / "receipt-refused.png"), full_page=True)
    return {"offered": offered[:6], "alerts": alerts, "panelCounts": panel[:6]}


def _events_listed(token: str, unit_campaign_id: str) -> list[dict[str, Any]]:
    """The Unit Campaign's Show & Sells, newest page first."""
    rows = api.gql(token, stage3.STAGE_THREE_DOCUMENTS["showAndSells"], {"unitCampaignId": unit_campaign_id})
    return [dict(row) for row in (rows.get("showAndSells") or {}).get("items") or []]


def _event_named(token: str, unit_campaign_id: str, location: str) -> str:
    """The event the create dialog just wrote, matched on the location the walk typed.

    The slice gives a location its data id, so exactly one event on this campaign can carry it — which is
    a steadier join than the start instant: the stored ``startAt`` comes back with a ``+00:00`` offset, and
    comparing an ISO ``Z`` to it says "no event" when the event is sitting in the list.
    """
    matches = [row for row in _events_listed(token, unit_campaign_id) if str(row.get("locationName")) == location]
    if len(matches) > 1:
        # Two events sharing a place-name would bind two refs to one event id, and every oracle downstream
        # would then read one event twice and call it two.
        raise JourneyError(
            f"{len(matches)} events on this campaign carry the location {location!r}; the slice gives every "
            "event its own place-name so each ref joins to exactly one event"
        )
    return str(matches[-1]["showAndSellId"]) if matches else ""


def _allocation_rows(token: str, unit_campaign_id: str, show_and_sell_id: str) -> list[dict[str, Any]]:
    """``eventInventoryAllocations`` items for one event."""
    data = api.gql(
        token,
        stage3.STAGE_THREE_DOCUMENTS["eventInventoryAllocations"],
        {"unitCampaignId": unit_campaign_id, "showAndSellId": show_and_sell_id},
    )
    payload = data.get("eventInventoryAllocations") or {}
    return [dict(row) for row in payload.get("items") or []]


def _assigned_by_event(token: str, unit_campaign_id: str, show_and_sell_id: str) -> dict[str, int]:
    """One event's assignments, keyed by product id — the shape the four-box oracle reads."""
    return stage3.assigned_by_product(_allocation_rows(token, unit_campaign_id, show_and_sell_id))


def _signups(token: str, show_and_sell_id: str) -> list[dict[str, Any]]:
    """``showAndSellSignups`` items for one event."""
    data = api.gql(token, stage3.STAGE_THREE_DOCUMENTS["showAndSellSignups"], {"showAndSellId": show_and_sell_id})
    payload = data.get("showAndSellSignups") or {}
    return [dict(row) for row in payload.get("items") or []]


# ---------------------------------------------------------------------------
# sales and finalization reads: the ledger behind the desk, the versions behind the chip
# ---------------------------------------------------------------------------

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

#: What the product answers when a caller asks for a Unit it does not belong to.  Anything else — a
#: timeout, a malformed document, an unrelated server fault — is not a refusal and must not be counted
#: as one.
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


#: What the stored version is called for each state the slice walks: the panel's chip is a label over
#: these, and an approval that never lands leaves the chip reading "Pending" forever.
_STORED_STATE = {"FINALIZED": "APPROVED", "REOPENED": "SUSPENDED"}


def _texts(page: Page, test_id: str) -> list[str]:
    """A test id's texts, or nothing at all when the panel has since re-mounted away from it."""
    with contextlib.suppress(Exception):
        return page.get_by_test_id(test_id).all_inner_texts()
    return []


def _chip_text(page: Page) -> str:
    """The panel's word for the finalization state, whichever card is showing it."""
    for test_id in ("finalization-state-chip", "reopen-state-chip"):
        with contextlib.suppress(Exception):
            return page.get_by_test_id(test_id).inner_text()
    return ""


def _finalization_statuses(token: str, show_and_sell_id: str) -> list[tuple[int, str]]:
    """One event's finalization versions ordered by version number, as ``(version, status)``."""
    return sorted(
        (_as_int(row.get("versionNumber")), str(row.get("status"))) for row in _finalizations(token, show_and_sell_id)
    )


def _custody_balances(token: str, unit_campaign_id: str) -> dict[str, int]:
    """Scout custody exactly as the stack stores it, keyed ``profileId|productId`` verbatim.

    The ledger keys are the API's own strings rather than the walk's shorter display keys: the stage gate
    re-adds the custody trail against these, and a key the reconciliation cannot join on is a balance
    nobody can check.
    """
    payload = api.gql(token, stage2.STAGE_TWO_DOCUMENTS["scoutCustodyBalances"], {"unitCampaignId": unit_campaign_id})
    return {
        f"{row.get('profileId')}|{row.get('productId')}": _as_int(row.get("withScoutQty"))
        for row in ((payload.get("scoutCustodyBalances") or {}).get("items")) or []
    }


def _sales(token: str, show_and_sell_id: str) -> list[dict[str, Any]]:
    """One event's sales as the ledger stores them, not as the desk rendered them."""
    payload = api.gql(token, _SALE_ROWS, {"showAndSellId": show_and_sell_id})
    return [dict(row) for row in ((payload.get("showAndSellSales") or {}).get("items")) or []]


def _paged(token: str, document: str, variables: Mapping[str, Any], field: str) -> list[dict[str, Any]]:
    """Every row a paged connection answers, following its own cursor to the end.

    The schema caps a page at 100 rows, and a Stage 6 ladder writes more movements than that.  A read
    that stops at page one does not fail: it answers fewer rows, and an oracle built on the sum then
    agrees with the wrong number.
    """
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
    """How many credit lines this event's finalization versions answer, across every version."""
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
    """One event's finalization history: every version, appended and never replaced."""
    payload = api.gql(token, _FINALIZATION_HISTORY, {"showAndSellId": show_and_sell_id})
    return [dict(row) for row in ((payload.get("showAndSellFinalizations") or {}).get("items")) or []]


def _middle_of(detail: Mapping[str, Any]) -> str:
    """An instant inside the event's own hours — the only instants a sale may name."""
    start = dt.datetime.fromisoformat(str(detail["startAt"]).replace("Z", "+00:00"))
    end = dt.datetime.fromisoformat(str(detail["endAt"]).replace("Z", "+00:00"))
    middle = start + (end - start) / 2
    return middle.isoformat().replace("+00:00", "Z")


def _buyer_name(key: str) -> str:
    """The buyer's name as the slice typed it (buyers have no application account)."""
    return next(name for code, name in slice6.BUYERS if code == key)


def _is_builtin_method(method_id: str) -> bool:
    """Whether a payment method id is one of the stack's built-ins."""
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
    """The pending picture the finalization panel computed before anything was approved."""
    with contextlib.suppress(Exception):
        return {"minutes": events.preview_minutes(), "people": events.preview_people(), "pool": events.preview_pool()}
    return {}


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def _env_paths_in_argv(argv: list[str]) -> list[str]:
    """The env file paths a manifest step names, in the order the step names them.

    The two generators spell their outputs differently — ``--out``/``--frontend-out`` on the
    integration tool, ``--integration-env``/``--frontend-env`` on the check step — and a binder that
    understood only one spelling would silently check one of the two files the run drives.
    """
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
    """Read an env file the run wrote, without importing anything that touches the network."""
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
    """Adopt the run identity the deployment step recorded, rather than minting a second one.

    The manifest written by ``tests/e2e/show_sell_stage6_run_manifest.py`` is what generated the env
    files this run drives, which smoke request passed, and which values were captured from the stack.
    A walk that invents its own ``run_id`` next to that document is two runs on one stack: the cleanup
    tokens, the evidence directory and the env file name three different attempts, and nobody can tell
    which rows belong to which.
    """
    target = path
    if path.is_dir():
        # The manifest tool writes one document per run, named <RUN_ID>.json; the newest is this run's.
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
    # The manifest's own shape: <epoch-seconds>-<6 hex>, the same id the env files are named by.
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
    # Each file names the pool and the client under the key its own generator writes: the API lane's
    # file spells them TEST_USER_POOL_ID / TEST_USER_POOL_CLIENT_ID, the deployed app's file spells them
    # VITE_COGNITO_*.  Looking for one invented name in both means the real values are never compared,
    # and an env file pointing at another stack would drive this run anyway.
    generated = sorted(
        set(_env_paths_in_argv([str(part) for part in (env_files.get("generate") or {}).get("argv", [])]))
    )
    if generated != sorted(set(checked)):
        raise JourneyError(
            f"the manifest generated env files {generated} but verified {sorted(set(checked))}: the file the "
            f"run drives has to be the file that was checked against the capture"
        )
    # The env files are compared to the capture, so the capture itself has to be the deployment this
    # process is about to drive.  A manifest written against another pool can carry this site URL and this
    # Deploy Dev run id, generate and check both files, and still be a different stack: the walk would
    # authenticate against the pool it read from the served app while the record names the other one.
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
    """Publish the environment, open the browser, and walk the slice through ``upto``."""
    added = load_fixture_secrets()
    config = publish_environment(app_url)
    evidence.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc)
    # Provenance is bound at both ends of the run: a newer Deploy Dev that publishes mid-walk
    # would change `dev` under the walk, so the start stamp and the end stamp must agree.
    deployment_start = deployment_identity(app_url)
    deployment = deployment_identity(app_url)
    run_manifest = bind_run_manifest(manifest or (evidence / "run-manifest.json"), app_url, deployment, config)
    # The manifest travels with the record it produced.  A journey.json that names a runId, a deployed
    # SHA and env files, with none of those documents attached, asks the reader to trust a description.
    manifest_source = Path(run_manifest["path"])
    if manifest_source.is_file():
        shutil.copyfile(manifest_source, evidence / "run-manifest.json")
        run_manifest["attached"] = "run-manifest.json"
    run_id = run_manifest["runId"]
    clock = stage3.ScenarioClock(
        t0=stamp,
        run_id=run_id,
        scenario_id="ss6",  # lower-case: the sweepers data-id shape refuses an upper-case segment
        lane_id="L01",
        attempt_id=secrets.token_hex(3),
    )
    journey = Journey(clock, evidence)
    journey.keep = keep
    journey.run_manifest = run_manifest
    journey.deployment = deployment
    journey.deployment_start = deployment_start
    journey.app_url = app_url
    print(f"[stage6] {json.dumps(config, sort_keys=True)} fixture keys loaded from file: {added}", flush=True)
    print(f"[stage6] run manifest: {json.dumps(run_manifest, sort_keys=True)}", flush=True)
    print(f"[stage6] deployment: {json.dumps(deployment, sort_keys=True)}", flush=True)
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
                open_contexts = len(browser.contexts)
                browser.close()
                # Observed browser-context and download outcome on both success and failure paths, so
                # §6.5.3's gate reads a measured zero rather than an assumed one on any record.
                journey.record(
                    "browser.cleanup",
                    contextsClosed=contexts_closed,
                    openContexts=open_contexts,
                    downloads=list(journey.sessions.downloads),
                )
                # Persist the step on both paths: on success `record` is walk's dict; on failure walk
                # caught the error, wrote `_finish()`'s record (including `stopped`) and re-raised, so
                # `record` is None here and the already-written file must be updated in place.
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
                            # The walk's own exception is the finding; losing it to a secondary
                            # evidence-write error would replace the diagnostic the record exists for.
                            print(f"[stage6] the failure record could not be rewritten: {exc}", file=sys.stderr)
    return record


def main(argv: list[str] | None = None) -> int:
    """Run the walk; a nonzero exit means the walk, a read-back, or the teardown failed."""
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
    # An acceptance run that leaves its rows behind has not finished: the next run inherits this one's
    # pickers, pages and grants, and the stack stops distinguishing runs from each other.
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
        # The sweep is only clean if it left the neighboring fixture exactly as it found it: a shared
        # pool where each run quietly changes the next run's starting state is not a test environment.
        print(
            f"[stage6] CLEANUP DISTURBED THE STANDING FIXTURE: {json.dumps(disturbed, default=str)[:600]}",
            file=sys.stderr,
        )
        return 1
    # The same rule the shared cleanup gate uses: a step the lane failed to do is always fatal, and a
    # step the environment or the product's lifecycle made impossible is fatal only under
    # SS_STRICT_CLEANUP. A finalized event cannot have its signups, slots or itself removed by any
    # shipped path — that is what finalizing means — and a Stage 6 ladder that ran to finalization is
    # not going to be beaten for obeying the rule it was measuring.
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
        # The amendment decides which residues a lane may leave standing; anything else is a run that
        # ended with its own rows on the stack.
        print(
            f"[stage6] CLEANUP VERDICT {verdict}: {json.dumps(findings.get('counts') or findings, default=str)[:500]}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
