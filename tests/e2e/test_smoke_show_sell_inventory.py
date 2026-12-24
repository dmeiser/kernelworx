from __future__ import annotations

import contextlib
import datetime
import http.client
import json
import os
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Locator, Page

from tests.e2e.pages.campaign_page import CampaignPage
from tests.e2e.pages.dashboard_page import DashboardPage
from tests.e2e.pages.show_sell_page import (
    ID_TAB_CUSTODY,
    ID_TAB_INVENTORY,
    ID_TAB_ORDERS,
    ShowSellPage,
    code_mask_locators,
    profile_key,
)
from tests.e2e.utils import show_sell_graphql as api
from tests.e2e.utils import show_sell_inventory_support as stage2
from tests.e2e.utils.auth import login
from tests.e2e.utils.show_sell_evidence import redact_and_scan

pytestmark = pytest.mark.slow

UNIT_TYPE = "Pack"
UNIT_CITY = "Denver"
UNIT_STATE = "CO"
CAMPAIGN_YEAR = "2026"

PREFERRED_PRODUCT = "Cheese Popcorn"

RECEIVED_QTY = 10
FIRST_ISSUE_QTY = 4
FIRST_SALE_QTY = 3
SECOND_SALE_QTY = 2
SECOND_ISSUE_QTY = 2
RETURN_QTY = 1
EXPECTED_FINAL_KERNEL = 5
EXPECTED_FINAL_WITH_SCOUT = 1
EXPECTED_FINAL_OWNED = 6

SIDE_PRODUCT = "Caramel Corn"
SIDE_RECEIVED_QTY = 4
SIDE_ADJUST_UP = 2
SIDE_ADJUST_DOWN = -1
ON_ORDER_QTY = 3
SIDE_ISSUE_QTY = 1
SIDE_SALE_QTY = 2

DEMAND_SALE_QTY = 8
COUNCIL_FILL = 1
STOCK_FILL = 2

SECOND_CAMPAIGN_QTY = 3

SCOUT_NAME_TEMPLATE = "Avery Stage2 {data_id}"
CAMPAIGN_TEMPLATE = "Stage 2 Stock {data_id}"
SALE_CUSTOMER = "Taylor Door"


def _data_id() -> str:
    pinned = os.environ.get("SS_DATA_ID", "").strip()
    if pinned:
        return pinned
    return f"stage2-{datetime.datetime.now(datetime.timezone.utc).strftime('%m%d%H%M%S')}"


def _data_digits(data_id: str) -> str:
    return "".join(character for character in data_id if character.isdigit()) or "900001"


def _unit_number(data_id: str) -> str:
    digits = "".join(character for character in data_id if character.isdigit())
    return (digits or "900001")[-6:]


@pytest.fixture(scope="session", autouse=True)
def global_setup() -> None:
    return None


@pytest.fixture(scope="session", autouse=True)
def global_cleanup() -> None:
    return None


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
        "unit_display_name": f"Stage 2 Pack {data_id}",
        "campaign_name": CAMPAIGN_TEMPLATE.format(data_id=data_id),
        "scout_name": SCOUT_NAME_TEMPLATE.format(data_id=data_id),
    }


@pytest.fixture(scope="session")
def evidence_dir(lane: dict[str, str]) -> Path:
    configured = os.environ.get("SS_ACCEPTANCE_EVIDENCE_DIR", "").strip()
    path = Path(configured) if configured else Path("test-results") / f"show-sell-stage2-{lane['data_id']}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _screenshot(page: Page, name: str, evidence_dir: Path, masks: list[Locator]) -> str:
    path = evidence_dir / f"{name}.png"
    page.screenshot(path=str(path), full_page=True, mask=masks)
    return path.name


def _record_failure(page: Page, label: str, exc: Exception, evidence_dir: Path) -> None:
    record: dict[str, Any] = {"step": label, "error": f"{type(exc).__name__}: {exc}", "url": page.url}
    with contextlib.suppress(Exception):
        record["alerts"] = page.locator("[role='alert']").all_inner_texts()
        path = evidence_dir / f"failure-{label}.png"
        page.screenshot(path=str(path), full_page=True, mask=code_mask_locators(page))
        record["screenshot"] = path.name
    (evidence_dir / f"failure-{label}.json").write_text(json.dumps(record, indent=2, sort_keys=True), encoding="utf-8")


@contextlib.contextmanager
def _persona_session(
    browser: Browser,
    label: str,
    identity: dict[str, str],
    evidence_dir: Path,
) -> Iterator[tuple[Page, str]]:
    context: BrowserContext = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = context.new_page()
    tracing = False
    try:
        login(page, identity["email"], identity["password"])
        token = api.sign_in(identity["email"], identity["password"], api.client_id(), api.region())
        context.tracing.start(title=f"show-sell-stage2-{label}", screenshots=False, snapshots=True, sources=False)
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


def _token_for(identity: dict[str, str]) -> str:
    return api.sign_in(identity["email"], identity["password"], api.client_id(), api.region())


def _endpoint_gate(token: str) -> dict[str, Any]:
    schema = api.gql(token, "query { __schema { queryType { fields { name } } mutationType { fields { name } } } }")
    answered = stage2.stage_two_fields_in_schema(schema)
    absent = [field for field in (*stage2.STAGE_TWO_WRITES, *stage2.STAGE_TWO_READS) if field not in answered]
    if answered and not absent:
        return {"answered": answered, "absent": absent}
    raise pytest.skip(
        f"{stage2.MISSING_ENDPOINT_NOTE}; this API answers {answered or 'none of them'} and is missing {absent}"
    )


def _roster_row(token: str, unit_campaign_id: str, profile_id: str) -> dict[str, Any]:
    data = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["roster"], {"unitCampaignId": unit_campaign_id})
    rows = list((data.get("unitCampaignRoster") or {}).get("items") or [])
    wanted = profile_key(profile_id)
    matches = [row for row in rows if profile_key(str(row.get("profileId", ""))) == wanted]
    assert matches, f"the roster does not list {profile_id!r}; it lists {[row.get('profileId') for row in rows]}"
    return matches[0]


def _campaign_identities(token: str, unit_campaign_id: str) -> dict[str, str]:
    data = api.gql(
        token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["campaignCatalogIdentity"], {"unitCampaignId": unit_campaign_id}
    )
    campaign = data.get("unitCampaign") or {}
    return {
        "catalogId": str(campaign.get("catalogId") or ""),
        "campaignName": str(campaign.get("campaignName") or ""),
    }


def _scout_campaign_catalog(token: str, campaign_id: str) -> str:
    data = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["scoutCampaignCatalog"], {"campaignId": campaign_id})
    return str((data.get("getCampaign") or {}).get("catalogId") or "")


def _catalog_product_ids(token: str, unit_campaign_id: str) -> dict[str, str]:
    data = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["catalogProducts"], {"unitCampaignId": unit_campaign_id})
    products = ((data.get("unitCampaignCatalog") or {}).get("products")) or []
    return {str(product["productName"]): str(product["productId"]) for product in products}


def _traded_product(products: dict[str, str]) -> str:
    if PREFERRED_PRODUCT in products:
        return PREFERRED_PRODUCT
    return sorted(products)[0]


def _write(token: str, field: str, variables: dict[str, Any]) -> dict[str, Any]:
    data = api.gql(token, stage2.STAGE_TWO_DOCUMENTS[field], variables)
    payload = data.get(field)
    assert isinstance(payload, dict), f"{field} answered {payload!r}"
    return payload


def _read(token: str, field: str, variables: dict[str, Any]) -> dict[str, Any]:
    data = api.gql(token, stage2.STAGE_TWO_DOCUMENTS[field], variables)
    payload = data.get(field)
    assert isinstance(payload, dict), f"{field} answered {payload!r}"
    return payload


def _campaign_custody(token: str, unit_campaign_id: str) -> dict[str, int]:
    return {
        product_id: int(row["withScoutQty"] or 0)
        for product_id, row in _positions(token, unit_campaign_id).items()
        if int(row["withScoutQty"] or 0) > 0
    }


def _positions(token: str, unit_campaign_id: str) -> dict[str, dict[str, Any]]:
    payload = _read(token, "inventoryPositions", {"unitCampaignId": unit_campaign_id})
    rows = list(payload.get("items") or [])
    assert stage2.position_arithmetic_violations(rows) == [], f"the deployed positions break §5.2: {rows}"
    return {str(row["productId"]): row for row in rows}


def _trail(token: str, unit_campaign_id: str) -> list[dict[str, Any]]:
    return list(_read(token, "inventoryMovements", {"unitCampaignId": unit_campaign_id}).get("items") or [])


def _custody(token: str, unit_campaign_id: str) -> list[dict[str, Any]]:
    return list(_read(token, "scoutCustodyBalances", {"unitCampaignId": unit_campaign_id}).get("items") or [])


def _my_custody(token: str, unit_campaign_id: str, profile_id: str) -> list[dict[str, Any]]:
    data = api.gql(
        token,
        stage2.STAGE_TWO_DOCUMENTS["myScoutCustody"],
        {"unitCampaignId": unit_campaign_id, "profileId": profile_id},
    )
    return list(data.get("myScoutCustody") or [])


def _fulfillments(token: str, order_id: str) -> list[dict[str, Any]]:
    return list(_read(token, "orderFulfillments", {"orderId": order_id}).get("items") or [])


def _scout_orders(token: str, unit_campaign_id: str, campaign_id: str) -> list[dict[str, Any]]:
    payload = _read(token, "unitScoutCampaignOrders", {"unitCampaignId": unit_campaign_id, "campaignId": campaign_id})
    return list(payload.get("items") or [])


def _refused(token: str, field: str, variables: dict[str, Any]) -> list[dict[str, str]]:
    payload = api.gql_raw(token, stage2.STAGE_TWO_DOCUMENTS[field], variables)
    return api.error_summaries(payload)


def _demand(orders: list[dict[str, Any]], product_id: str) -> dict[str, int]:
    ordered = fulfilled = 0
    for order in orders:
        for line in order.get("lineItems") or []:
            if str(line.get("productId")) != product_id:
                continue
            ordered += int(line.get("quantity") or 0)
            fulfilled += int(line.get("fulfilledQuantity") or 0)
    return {"orderedQty": ordered, "fulfilledQty": fulfilled, "unfulfilledQty": ordered - fulfilled}


def _shared_catalog(token: str) -> dict[str, Any]:
    data = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["managedCatalogs"], {})
    rows = list(data.get("listManagedCatalogs") or [])
    named = os.environ.get("SS_SHARED_CATALOG", "").strip()
    usable = [row for row in rows if (row.get("products") or [])]
    if named:
        usable = [row for row in usable if str(row.get("catalogName")) == named]
    if not usable:
        raise pytest.skip(
            "no ADMIN_MANAGED catalog with products on this stack: a Stage 2 lane needs one catalog "
            "both Campaigns are created on, createCatalog writes a USER_CREATED catalog the other "
            "identity cannot select, and createManagedCatalog is FORBIDDEN for a Unit admin"
        )
    chosen = usable[0]
    return {
        "catalogId": str(chosen["catalogId"]),
        "catalogName": str(chosen["catalogName"]),
        "products": [str(product["productName"]) for product in chosen["products"]],
    }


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


def _profile_id_for(token: str, seller_name: str, *, seconds: float = 60.0) -> str:
    deadline = time.monotonic() + seconds
    names: list[str] = []
    while True:
        profiles = api.my_profiles(token)
        names = [str(profile.get("sellerName")) for profile in profiles]
        matches = [profile for profile in profiles if profile.get("sellerName") == seller_name]
        if matches:
            return str(matches[0]["profileId"])
        if time.monotonic() >= deadline:
            raise AssertionError(f"no owned profile is named {seller_name!r}; the server lists {names}")
        time.sleep(2.0)


def _scout_campaign_id_for(token: str, profile_id: str, name: str) -> str:
    data = api.gql(token, stage2.STAGE_TWO_SUPPORT_DOCUMENTS["scoutCampaigns"], {"profileId": profile_id})
    campaigns = ((data.get("listCampaignsByProfile") or {}).get("campaigns")) or []
    matches = [campaign for campaign in campaigns if campaign.get("campaignName") == name]
    assert matches, f"no campaign is named {name!r}; the server lists {[c.get('campaignName') for c in campaigns]}"
    return str(matches[0]["campaignId"])


def _unit_for_key(token: str, unit_number: str) -> str | None:
    wanted = int(unit_number)
    for unit in api.my_units(token):
        if (
            str(unit.get("unitType")) == UNIT_TYPE
            and int(unit.get("unitNumber", 0)) == wanted
            and str(unit.get("city")) == UNIT_CITY
            and str(unit.get("state")) == UNIT_STATE
        ):
            return str(unit["unitId"])
    return None


def _write_evidence(
    evidence_dir: Path,
    evidence: dict[str, Any],
    steps: list[dict[str, Any]],
    passwords: list[str],
    codes: list[str],
) -> None:
    evidence = {**evidence, "steps": steps}
    (evidence_dir / "evidence.json").write_text(json.dumps(evidence, indent=2, sort_keys=True), encoding="utf-8")
    lines = [
        "# Show & Sell Stage 2 acceptance record",
        "",
        f"- target: `{evidence['target']}`",
        f"- DATA_ID: `{evidence['data_id']}`",
        f"- started: `{evidence['started']}`",
        f"- unitCampaignId: `{evidence['lane']['unitCampaignId']}`",
        "",
        "| # | acceptance | result | observations |",
        "| --- | --- | --- | --- |",
    ]
    for step in evidence["steps"]:
        lines.append(f"| {step['order']} | {step['acceptance']} | {step['result']} | {step['summary']} |")
    (evidence_dir / "evidence.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    redact_and_scan(evidence_dir, passwords=passwords, codes=codes)


def _sale_line(sale: dict[str, Any], product_id: str, ordered: int) -> tuple[str, str]:
    order_id = str(sale.get("orderId") or "")
    assert order_id, f"the sale answered no Order: {sale!r}"
    lines = [item for item in sale.get("lineItems") or [] if str(item.get("productId")) == product_id]
    assert len(lines) == 1, f"the sale answered {len(lines)} line(s) for {product_id}: {sale!r}"
    assert int(lines[0].get("quantity") or 0) == ordered, lines[0]
    line_item_id = str(lines[0].get("lineItemId") or "")
    assert line_item_id, f"the sale answered no line identity; §5.19 says the write mints it: {sale!r}"
    return order_id, line_item_id


_RESIDUE_READS: dict[str, tuple[str, ...]] = {
    "inventory": ("inventoryPositions", "scoutCustodyBalances", "inventoryMovements"),
    "orders": ("unitScoutCampaignOrders",),
    "order-fulfillments": ("orderFulfillments",),
}


def _swept_table_key(table: str) -> str:
    name = table.lower()
    for key in _RESIDUE_READS:
        if key in name:
            return key
    return ""


def _residue_probe(
    identities: dict[str, dict[str, str]],
    unit_campaign_ids: Sequence[str],
    scout_pairs: Sequence[tuple[str, str]],
    order_ids: Sequence[str] = (),
) -> Callable[[str], str]:
    units = [str(item) for item in unit_campaign_ids if item]
    pairs = [(str(unit), str(scout)) for unit, scout in scout_pairs if unit]
    orders = sorted({str(item) for item in order_ids if item})
    signed_in: list[str] = []

    def read_rows(document: str, variables: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        try:
            if not signed_in:
                signed_in.append(_token_for(identities["admin"]))
            payload = api.gql_raw(signed_in[0], stage2.STAGE_TWO_DOCUMENTS[document], variables)
        except (
            api.GraphQLError,
            http.client.HTTPException,
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
        ):
            return "", []
        if api.error_summaries(payload):
            return "", []
        data = (payload.get("data") or {}).get(document)
        items = data.get("items") if isinstance(data, dict) else data
        rows = [row for row in (items or []) if isinstance(row, dict)]
        return f"{document} answered {len(rows)} row(s)", rows

    def probe(table: str) -> str:
        key = _swept_table_key(table)
        if not key:
            return ""
        answers: list[str] = []
        for document in _RESIDUE_READS[key]:
            if document == "unitScoutCampaignOrders":
                for unit, scout in pairs:
                    statement, _ = read_rows(document, {"unitCampaignId": unit, "campaignId": scout})
                    if statement:
                        answers.append(statement)
            elif document == "orderFulfillments":
                named = list(orders)
                for unit, scout in pairs:
                    _, rows = read_rows("unitScoutCampaignOrders", {"unitCampaignId": unit, "campaignId": scout})
                    named += [str(row.get("orderId") or "") for row in rows]
                ids = sorted({item for item in named if item})
                if not ids:
                    answers.append(
                        "unitScoutCampaignOrders answers no Order for this lane, and an Order id is the only "
                        "key an orderFulfillments row can have"
                    )
                for order_id in ids:
                    statement, _ = read_rows(document, {"orderId": order_id})
                    if statement:
                        answers.append(f"{statement} for Order {order_id}")
            else:
                for unit in units:
                    statement, _ = read_rows(document, {"unitCampaignId": unit})
                    if statement:
                        answers.append(statement)
        return "; ".join(answers)

    return probe


def _lane_residue_probe(identities: dict[str, dict[str, str]], built: dict[str, Any]) -> Callable[[str], str]:
    unit_ids = [str(built.get("unitCampaignId") or ""), *(str(item) for item in built.get("extraCampaignIds") or [])]
    scout = str(built.get("scoutCampaignId") or "")
    return _residue_probe(
        identities,
        [item for item in unit_ids if item],
        [(item, scout) for item in unit_ids if item],
        [str(item) for item in built.get("orderIds") or []],
    )


def _residue_census(identities: dict[str, dict[str, str]], built: dict[str, Any]) -> dict[str, str]:
    probe = _lane_residue_probe(identities, built)
    return {key: probe(key) for key in _RESIDUE_READS}


def _residue_row(lane_label: str, census: Mapping[str, str]) -> dict[str, str]:
    return stage2.cleanup_row(
        f"§2.8.7 residue census / {lane_label}",
        "read before the teardown, through the endpoints the application ships for the three tables "
        "``kernelworx-qa-ue1-dev`` cannot Scan: "
        + "; ".join(f"{key}: {value or 'no read answers this lane'}" for key, value in sorted(census.items()))
        + " — the append-only ``InventoryMovement`` rows and the position rows those movements explain stay "
        "by design (``SHOW_AND_SELL_DATA_MODEL.md`` §5.8), and the Orders and fulfillment records in that "
        "count are refused with ``CONFLICT`` by ``deleteOrder`` and removed by the lane table sweep",
    )


def _lane_table_sweep(label: str, tokens: list[str], residue: Mapping[str, str] | None = None) -> list[dict[str, str]]:
    argv_tail = " ".join(tokens)
    code, blocked, lines = stage2.fixture_sweep(tokens)
    deleted = sum(1 for line in lines if line.startswith("deleted row"))
    left = [line for line in lines if line.startswith("LEFT")]
    failed_rows = [line for line in lines if line.startswith("FAILED")]
    kept = [line for line in lines if line.startswith("kept")]
    unknown = [line for line in lines if line.startswith("UNKNOWN")]
    history = [line for line in lines if line.startswith("HISTORY")]

    def by_table(prefix: str, index: int) -> str:
        counts: dict[str, int] = {}
        for line in lines:
            if not line.startswith(prefix):
                continue
            parts = line.split()
            if len(parts) > index:
                counts[parts[index]] = counts.get(parts[index], 0) + 1
        return ", ".join(f"{label} {count}" for label, count in sorted(counts.items()))

    def shapes() -> str:
        counts: dict[str, int] = {}
        for line in lines:
            if not line.startswith("row ") or "[" not in line:
                continue
            reason = line[line.find("[") + 1 : line.rfind("]")].lower()
            for shape in (
                "metadata",
                "grant",
                "membership",
                "guard",
                "pointer",
                "marker",
                "custody",
                "balance",
                "movement",
                "allocation",
                "fulfillment",
                "order",
            ):
                if shape in reason:
                    counts[shape] = counts.get(shape, 0) + 1
                    break
        return ", ".join(f"{count} {shape}" for shape, count in sorted(counts.items()))

    def unreadable() -> list[tuple[str, str, str]]:
        found: list[tuple[str, str, str]] = []
        for line in blocked:
            table, sep, rest = line[len("BLOCKED") :].strip().partition(": ")
            action = rest.split(" is not granted")[0] if sep else "read failed"
            answer = (residue or {}).get(_swept_table_key(table), "")
            found.append((table, action, answer))
        return found

    blocked_tables = unreadable()
    unproven = [f"{table} ({action})" for table, action, answer in blocked_tables if not answer]
    proven = [f"{table}: {answer}" for table, action, answer in blocked_tables if answer]

    counts = (
        f"{deleted} row(s) deleted ({by_table('deleted row', 2) or 'none'}; shapes: {shapes() or 'none'}), "
        f"{len(left)} left, {len(failed_rows)} delete(s) failed, "
        f"{len(kept)} row(s) reviewed as another tenant's ({by_table('kept', 1) or 'none'}), "
        f"{len(unknown)} unresolved residue row(s) ({by_table('UNKNOWN', 1) or 'none'}), "
        f"{len(history)} lane history row(s) retained ({by_table('HISTORY', 1) or 'none'})"
        + (f", {len(blocked)} table(s) unreadable" if blocked else ", 0 table(s) unreadable")
        + (f" ({'; '.join(f'{table}: {action}' for table, action, _ in blocked_tables)})" if blocked_tables else "")
        + (
            f"; residue counted by the application's own read before the teardown took it down: "
            f"{'; '.join(proven)} (the inventory rows stay by design; the Order and fulfillment counts are "
            "refused by ``deleteOrder`` and removed by the table sweep)"
            if proven
            else ""
        )
        + (f"; residue no product read can prove: {'; '.join(unproven)}" if unproven else "")
    )

    verdict = stage2.sweep_verdict(
        left=left,
        failed=failed_rows,
        unknown=unknown,
        history=history,
        blocked=blocked,
        unproven=unproven,
        exit_code=code,
    )

    if verdict == stage2.CLEANUP_OBSERVED:
        return [
            stage2.cleanup_row(
                f"§2.8.7 fixture sweep / {label}",
                f"scripts/qa_fixture.py sweep --lane {argv_tail} exited {code}: {counts}; the re-scan finds no "
                "row these rules call this lane's, and every survivor is a row a reviewed rule attributed to "
                "another tenant or one of the two residues Amendment B accepts, counted above (the report lines "
                "are not echoed here: an idempotency marker's key carries a join code, and the sweeper masks "
                "payloads for the same reason)",
            )
        ]
    detail = "; ".join(
        [
            *(line[:160] for line in (left + failed_rows + unknown)[:4]),
            *(line[:200] for line in (history + blocked)[:4]),
        ]
    )
    why = (
        "a row this lane wrote is still there"
        if left or failed_rows
        else "a row this lane's tokens named could not be attributed either way, so the sweep fails closed"
        if unknown
        else "a table this identity cannot read has no product read standing in for it, so its rows are "
        "neither removed nor provable"
        if unproven
        else "the lane's append-only movement rows are retained by decision (WORK-162, Amendment B) — "
        "counted and attributed here, never reported as cleaned"
        if history
        else "tables this identity cannot scan, with this lane's rows in each one counted by the "
        "application's own read before the teardown took them down (WORK-162, Amendment B)"
    )
    return [
        stage2.cleanup_row(
            f"§2.8.7 fixture sweep / {label}",
            f"scripts/qa_fixture.py sweep --lane {argv_tail} exited {code}: {counts} — {why}"
            + (f"; {detail}" if detail else ""),
            result=verdict,
        )
    ]


def _teardown_lane(lane_key: str, built: dict[str, Any], identities: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    unit_campaign_id = str(built.get("unitCampaignId") or "")
    if not unit_campaign_id:
        return [
            stage2.cleanup_row(
                "§2.8.7 teardown",
                "nothing to take back: the lane never reached a Unit Campaign",
                result=stage2.CLEANUP_FAILED,
            )
        ]

    admin_token = _token_for(identities["admin"])
    scout_token = _token_for(identities["scout"])
    scout_profile_id = str(built.get("scoutProfileId") or "")
    scout_campaign_id = str(built.get("scoutCampaignId") or "")
    documents = stage2.STAGE_TWO_SUPPORT_DOCUMENTS
    rows: list[dict[str, str]] = []

    def step(acceptance: str, action: Callable[[], str]) -> None:
        rows.append(stage2.run_cleanup_step(acceptance, action))

    def return_custody() -> str:
        held = _campaign_custody(admin_token, unit_campaign_id)
        if not held:
            return "no position row on this Unit Campaign carries withScoutQty"
        items = [{"productId": product_id, "quantity": quantity} for product_id, quantity in sorted(held.items())]
        _write(
            admin_token,
            "returnStockFromScout",
            {
                "input": stage2.return_input(
                    unit_campaign_id,
                    scout_campaign_id,
                    scout_profile_id,
                    items,
                    idempotency_key=f"{lane_key}-teardown-return",
                )
            },
        )
        left = _campaign_custody(admin_token, unit_campaign_id)
        assert not left, f"custody balances still hold stock after the teardown return: {left}"
        return (
            f"returned {sum(int(item['quantity']) for item in items)} unit(s) across {len(items)} custody "
            f"line(s); no position row on this Unit Campaign carries withScoutQty, and "
            f"scoutCustodyBalances answers {stage2.custody_by_product(_custody(admin_token, unit_campaign_id))}"
        )

    def zero_balances() -> str:
        cleared: list[str] = []
        for index, (product_id, position) in enumerate(sorted(_positions(admin_token, unit_campaign_id).items())):
            kernel = int(position.get("kernelPhysicalQty") or 0)
            on_order = int(position.get("councilOnOrderQty") or 0)
            if kernel > 0:
                _write(
                    admin_token,
                    "adjustInventory",
                    {
                        "input": stage2.adjust_input(
                            unit_campaign_id,
                            product_id,
                            -kernel,
                            f"Stage 2 acceptance lane {lane_key} teardown",
                            idempotency_key=f"{lane_key}-teardown-kernel-{index}",
                        )
                    },
                )
            if on_order != 0:
                _write(
                    admin_token,
                    "adjustCouncilOnOrder",
                    {
                        "input": stage2.council_on_order_input(
                            unit_campaign_id,
                            product_id,
                            -on_order,
                            idempotency_key=f"{lane_key}-teardown-council-demand-{index}",
                        )
                    },
                )
            cleared.append(product_id)
        standing = {
            product_id: row
            for product_id, row in _positions(admin_token, unit_campaign_id).items()
            if any(
                int(row.get(field) or 0) != 0 for field in ("kernelPhysicalQty", "councilOnOrderQty", "withScoutQty")
            )
        }
        assert not standing, f"the lane left a balance standing: {standing}"
        return (
            f"zeroed kernelPhysicalQty and councilOnOrderQty on {len(cleared)} product row(s) of "
            f"{unit_campaign_id}; every position that Unit Campaign owns now reads 0"
        )

    def delete_orders() -> str:
        order_ids = [str(item) for item in built.get("orderIds") or []]
        if not order_ids:
            return "the lane wrote no Order"
        history_counts: list[int] = []
        for order_id in order_ids:
            raw = api.gql_raw(scout_token, documents["deleteOrder"], {"orderId": order_id})
            codes = [str(item.get("code") or "") for item in api.error_summaries(raw)]
            assert "CONFLICT" in codes, f"expected deleteOrder to refuse {order_id} with CONFLICT, got {raw!r}"
            assert (raw.get("data") or {}).get("deleteOrder") is not True, (
                f"deleteOrder unexpectedly deleted {order_id}: {raw!r}"
            )
            hist_raw = api.gql_raw(admin_token, stage2.STAGE_TWO_DOCUMENTS["orderFulfillments"], {"orderId": order_id})
            items = list(((hist_raw.get("data") or {}).get("orderFulfillments") or {}).get("items") or [])
            history_counts.append(len(items))
        left = _scout_orders(admin_token, unit_campaign_id, scout_campaign_id)
        left_ids = {str(row.get("orderId")) for row in left}
        missing = [order_id for order_id in order_ids if order_id not in left_ids]
        assert not missing, f"refused deleteOrder removed Order(s): {missing}"
        return (
            f"verified deleteOrder refused {len(order_ids)} Unit-linked/fulfilled Order(s) with CONFLICT; "
            f"all Orders remain and orderFulfillments keeps {history_counts} record(s) — rows go in the table sweep"
        )

    def revoke_share() -> str:
        account_id = str(built.get("shareAccountId") or "")
        if not account_id:
            return "the lane granted no share to revoke"
        answered = api.gql(
            scout_token, documents["revokeShare"], {"input": stage2.revoke_share_input(scout_profile_id, account_id)}
        )
        assert answered.get("revokeShare") is True, f"revokeShare answered {answered!r}"
        shares = (
            api.gql(scout_token, documents["shares"], {"profileId": scout_profile_id}).get("listSharesByProfile") or []
        )
        assert not shares, f"the profile still carries shares: {shares}"
        return f"revoked the READ share on {account_id}; listSharesByProfile answers none"

    def leave_roster() -> str:
        where = str(built.get("movedCampaignId") or unit_campaign_id)
        roster_row = _roster_row(admin_token, where, scout_profile_id)
        removed = api.gql(
            admin_token,
            documents["removeMembership"],
            {
                "input": stage2.remove_membership_input(
                    where,
                    scout_campaign_id,
                    int(roster_row.get("version") or 1),
                    int(roster_row.get("guardVersion") or 1),
                    idempotency_key=f"{lane_key}-teardown-roster",
                )
            },
        )
        status = str((removed.get("removeUnitCampaignMembership") or {}).get("status"))
        assert status == "REMOVED", removed
        return f"removed the Scout Campaign from {where}: roster row status {status}"

    def deactivate_lane_campaigns() -> str:
        created = {unit_campaign_id, *(str(item) for item in built.get("extraCampaignIds") or [])}
        rows_read = (
            api.gql(admin_token, documents["unitCampaigns"], {"unitId": str(built.get("unitId") or "")}).get(
                "unitCampaigns"
            )
            or {}
        ).get("items") or []
        off = 0
        not_ours = sorted(
            str(row.get("unitCampaignId")) for row in rows_read if str(row.get("unitCampaignId")) not in created
        )
        for row in rows_read:
            if str(row["unitCampaignId"]) not in created or not row.get("isActive"):
                continue
            api.gql(
                admin_token,
                documents["deactivateUnitCampaign"],
                {
                    "input": stage2.deactivate_unit_campaign_input(
                        str(row["unitCampaignId"]),
                        int(row.get("version") or 1),
                        idempotency_key=f"{lane_key}-teardown-deactivate-{off}",
                    )
                },
            )
            off += 1
        still_on = [
            str(row.get("unitCampaignId"))
            for row in _read_unit_campaigns(admin_token, built)
            if row.get("isActive") and str(row.get("unitCampaignId")) in created
        ]
        assert not still_on, f"the lane left one of its own Unit Campaigns active: {still_on}"
        left_alone = (
            f", and left {len(not_ours)} Campaign(s) on that Unit this run did not create untouched ({', '.join(not_ours)})"
            if not_ours
            else ", and every Campaign on that Unit belongs to this run"
        )
        return (
            f"deactivated {off} of the {len(created)} Unit Campaign(s) this run created on Unit "
            f"{built.get('unitId')} so nothing here can be picked up by another lane{left_alone}; the rows "
            "themselves go in the table sweep"
        )

    def history_is_immutable() -> str:
        written = int(built.get("movementCount") or 0)
        after = _trail(admin_token, unit_campaign_id)
        assert len(after) >= written, f"the trail shrank from {written} rows to {len(after)}: movements are append-only"
        return (
            f"{len(after)} movement rows answer the Unit Campaign, at or above the {written} the acceptance "
            "steps wrote: the teardown's own corrections were appended as new rows, and no history row vanished"
        )

    step("§2.8.7 teardown / INV-M-05", return_custody)
    step("§2.8.7 teardown / INV-M-02-03", zero_balances)
    step("§2.8.7 teardown / ORD-API", delete_orders)
    step("§2.8.7 teardown / AUTH-P", revoke_share)
    step("§2.8.7 teardown / API-FIX-02", leave_roster)
    step("§2.8.7 teardown / §2.6.1", deactivate_lane_campaigns)
    step("§2.8.7 audit immutability", history_is_immutable)
    return rows


def _delete_scout_campaign_and_profile(
    built: dict[str, Any], identities: dict[str, dict[str, str]]
) -> list[dict[str, str]]:
    """Run Scout Campaign and Profile deletion after the table sweep removes Unit-linked orders."""
    scout_profile_id = str(built.get("scoutProfileId") or "")
    scout_campaign_id = str(built.get("scoutCampaignId") or "")
    if not scout_profile_id and not scout_campaign_id:
        return []
    scout_token = _token_for(identities["scout"])
    documents = stage2.STAGE_TWO_SUPPORT_DOCUMENTS
    rows: list[dict[str, str]] = []

    def delete_scout_campaign() -> str:
        answered = api.gql(scout_token, documents["deleteCampaign"], {"campaignId": scout_campaign_id})
        assert answered.get("deleteCampaign") is True, f"deleteCampaign answered {answered!r}"
        gone = api.gql(scout_token, documents["scoutCampaign"], {"campaignId": scout_campaign_id}).get("getCampaign")
        assert gone is None, f"getCampaign still answers the deleted Scout Campaign: {gone!r}"
        listed = api.gql(scout_token, documents["scoutCampaigns"], {"profileId": scout_profile_id})
        rows_listed = (listed.get("listCampaignsByProfile") or {}).get("campaigns") or []
        assert scout_campaign_id not in {str(row.get("campaignId")) for row in rows_listed}, rows_listed
        return f"deleted Scout Campaign {scout_campaign_id}; getCampaign answers null and the profile lists none"

    def delete_profile() -> str:
        answered = api.gql(scout_token, documents["deleteProfile"], {"profileId": scout_profile_id})
        assert answered.get("deleteProfile") is True or answered.get("deleteSellerProfile") is True, answered
        profiles = api.gql(scout_token, documents["profiles"], {"limit": 200}).get("listMyProfiles") or {}
        names = [str(row.get("sellerName")) for row in profiles.get("profiles") or []]
        assert str(built.get("scoutName") or "") not in names, (
            f"profile {built.get('scoutName')} is still listed: {names}"
        )
        return (
            f"deleted seller profile {scout_profile_id} after its swept Campaigns and Orders; "
            "listMyProfiles no longer lists it"
        )

    if scout_campaign_id:
        rows.append(stage2.run_cleanup_step("§2.8.7 teardown / API-FIX-01-02", delete_scout_campaign))
    if scout_profile_id:
        rows.append(stage2.run_cleanup_step("§2.8.7 teardown / API-FIX-01", delete_profile))
    return rows


def _read_unit_campaigns(admin_token: str, built: dict[str, Any]) -> list[dict[str, Any]]:
    return list(
        (
            api.gql(
                admin_token,
                stage2.STAGE_TWO_SUPPORT_DOCUMENTS["unitCampaigns"],
                {"unitId": str(built.get("unitId") or "")},
            ).get("unitCampaigns")
            or {}
        ).get("items")
        or []
    )


def _bare_id(value: str, prefix: str) -> str:
    head, sep, rest = value.partition("#")
    return rest if sep and head == prefix else value


def _lane_sweep_tokens(data_id: str, built: dict[str, Any]) -> list[str]:
    tokens: list[str] = []

    def add(kind: str, raw: Any, prefix: str = "") -> None:
        value = _bare_id(str(raw or ""), prefix)
        if value and f"{kind}={value}" not in tokens:
            tokens.append(f"{kind}={value}")

    add("data-id", data_id)
    add("unit", built.get("unitId"), "UNIT")
    add("unit-campaign", built.get("unitCampaignId"), "CAMPAIGN")
    for extra in built.get("extraCampaignIds") or []:
        add("unit-campaign", extra, "CAMPAIGN")
    add("campaign", built.get("scoutCampaignId"), "CAMPAIGN")
    add("profile", built.get("scoutProfileId"), "PROFILE")
    add("join-code", built.get("joinCode"))
    for code in built.get("extraJoinCodes") or []:
        add("join-code", code)
    for order_id in built.get("orderIds") or []:
        add("order", order_id)
    return tokens


def _build_lane_records(
    browser: Browser,
    identities: dict[str, dict[str, str]],
    evidence_dir: Path,
    codes: list[str],
    names: dict[str, str],
    catalog_name: str,
    tag: str,
) -> dict[str, Any]:
    admin_token = _token_for(identities["admin"])
    with _persona_session(browser, f"{tag}-admin", identities["admin"], evidence_dir) as (admin_page, _):
        admin = ShowSellPage(admin_page)
        admin.goto_units()
        existing = _unit_for_key(admin_token, names["unit_number"])
        if existing:
            unit_id, unit_creation = existing, "reused"
        else:
            unit_id, duplicate_confirm = admin.create_unit(
                unit_type=UNIT_TYPE,
                unit_number=names["unit_number"],
                city=UNIT_CITY,
                state=UNIT_STATE,
                display_name=names["unit_display_name"],
            )
            unit_creation = "separate-duplicate" if duplicate_confirm else "created"
        admin.goto_unit(unit_id)
        admin.open_tab("tab-campaigns")
        campaign_id, join_code = admin.create_campaign(
            name=names["campaign_name"], year=CAMPAIGN_YEAR, catalog_name=catalog_name
        )
        codes.append(join_code)

    with _persona_session(browser, f"{tag}-scout", identities["scout"], evidence_dir) as (scout_page, scout_token):
        _ensure_scout_profile(scout_page, names["scout_name"])
        scout_profile_id = _profile_id_for(scout_token, names["scout_name"])
        campaigns = CampaignPage(scout_page)
        campaigns.goto(scout_profile_id)
        if not campaigns.has_campaign(names["campaign_name"]):
            campaigns.create_campaign_on_catalog(
                names["campaign_name"], profile_id=scout_profile_id, catalog_name=catalog_name
            )
        scout_campaign_id = _scout_campaign_id_for(scout_token, scout_profile_id, names["campaign_name"])

    with _persona_session(browser, f"{tag}-scout-join", identities["scout"], evidence_dir) as (scout_page, _):
        scout = ShowSellPage(scout_page)
        scout.goto_join()
        scout.join_unit_campaign(join_code, scout_profile_id)

    return {
        "unitId": unit_id,
        "unitCampaignId": campaign_id,
        "joinCode": join_code,
        "scoutProfileId": scout_profile_id,
        "scoutCampaignId": scout_campaign_id,
        "scoutName": names["scout_name"],
        "unitCreation": unit_creation,
    }


def _seed_records(data_id: str, built: dict[str, Any], identities: dict[str, dict[str, str]], quantity: int) -> None:
    admin_token = _token_for(identities["admin"])
    campaign_id = str(built["unitCampaignId"])
    products = _catalog_product_ids(admin_token, campaign_id)
    product_id = products[_traded_product(products)]
    built["productId"] = product_id
    _write(
        admin_token,
        "recordInventoryReceipt",
        {"input": stage2.receipt_input(campaign_id, product_id, quantity, idempotency_key=f"{data_id}-seed-receipt")},
    )
    _write(
        admin_token,
        "issueStockToScout",
        {
            "input": stage2.issue_input(
                campaign_id,
                str(built["scoutCampaignId"]),
                str(built["scoutProfileId"]),
                product_id,
                2,
                idempotency_key=f"{data_id}-seed-issue",
            )
        },
    )
    sale = _write(
        admin_token,
        "createOrder",
        {
            "input": stage2.custody_sale_input(
                str(built["scoutProfileId"]),
                str(built["scoutCampaignId"]),
                product_id,
                1,
                "Canary Door",
                idempotency_key=f"{data_id}-seed-sale",
            )
        },
    )
    built["orderIds"] = [str(sale["orderId"])]


def _lane_snapshot(built: dict[str, Any], identities: dict[str, dict[str, str]]) -> dict[str, Any]:
    admin_token = _token_for(identities["admin"])
    campaign_id = str(built["unitCampaignId"])
    positions = {
        product_id: {key: value for key, value in row.items() if key not in ("updatedAt", "version")}
        for product_id, row in _positions(admin_token, campaign_id).items()
    }
    orders = _scout_orders(admin_token, campaign_id, str(built["scoutCampaignId"]))
    ordered = 0
    for row in orders:
        lines = list(row.get("lineItems") or [])
        assert lines, f"unitScoutCampaignOrders answered an Order with no line items: {row!r}"
        for line in lines:
            ordered += int(line.get("quantity") or 0)
    fulfillments = []
    for row in orders:
        fulfillments.extend(_fulfillments(admin_token, str(row["orderId"])))
    active = [str(row.get("unitCampaignId")) for row in _read_unit_campaigns(admin_token, built) if row.get("isActive")]
    return {
        "unitCampaignId": campaign_id,
        "unitCampaignActive": campaign_id in active,
        "positions": positions,
        "custody": stage2.custody_by_product(_custody(admin_token, campaign_id)),
        "movementRows": len(_trail(admin_token, campaign_id)),
        "orders": sorted(str(row["orderId"]) for row in orders),
        "orderedQty": ordered,
        "fulfillmentRows": len(fulfillments),
        "rosterStatus": str(_roster_row(admin_token, campaign_id, str(built["scoutProfileId"])).get("status")),
    }


def _canary_survived(
    before: dict[str, Any], after: dict[str, Any], canary: dict[str, Any], identities: dict[str, dict[str, str]]
) -> dict[str, str]:
    changed = {key: (before[key], after[key]) for key in before if before[key] != after[key]}
    if changed:
        return stage2.cleanup_row(
            "§2.8.7 independent lane survived",
            f"the teardown disturbed the canary lane {canary['data_id']}: "
            + "; ".join(f"{key}: {value[0]!r} became {value[1]!r}" for key, value in sorted(changed.items())),
            result=stage2.CLEANUP_FAILED,
        )
    return stage2.cleanup_row(
        "§2.8.7 independent lane survived",
        f"canary lane {canary['data_id']} (Unit {canary['unitId']}, Unit Campaign {canary['unitCampaignId']}) "
        f"answers the same {len(before['positions'])} position row(s), {before['movementRows']} movement row(s), "
        f"{len(before['orders'])} Order(s) totalling {before['orderedQty']} units across their line items, "
        f"{before['fulfillmentRows']} fulfillment record(s), roster status {before['rosterStatus']} and "
        f"Unit Campaign isActive {before['unitCampaignActive']} after the lane's teardown as it did before it",
    )


def _sweep_prior_lanes(
    identities: dict[str, dict[str, str]],
    prior_ids: list[str],
    keep: str,
) -> list[dict[str, str]]:
    admin_token = _token_for(identities["admin"])
    scout_token = _token_for(identities["scout"])
    documents = stage2.STAGE_TWO_SUPPORT_DOCUMENTS
    wanted = [item for item in prior_ids if item and item != keep]
    if not wanted:
        return [stage2.cleanup_row("§2.8.7 prior-lane sweep", "no earlier DATA_IDs named, nothing to sweep")]

    def unit_rows() -> dict[int, str]:
        return {
            int(row.get("unitNumber") or 0): str(row.get("unitId"))
            for row in (api.gql(admin_token, documents["myUnits"], {"page": {"limit": 100}}).get("myUnits") or {}).get(
                "items"
            )
            or []
        }

    def scout_names() -> list[str]:
        listed = api.gql(scout_token, documents["profiles"], {"limit": 200}).get("listMyProfiles") or {}
        return [str(row.get("sellerName")) for row in listed.get("profiles") or []]

    rows: list[dict[str, str]] = []
    for data_id in wanted:
        number = int(_unit_number(data_id))
        wanted_name = SCOUT_NAME_TEMPLATE.format(data_id=data_id)
        campaign_prefix = CAMPAIGN_TEMPLATE.format(data_id=data_id)

        unit_id = unit_rows().get(number)
        campaign_ids: list[str] = []
        scout_campaign_ids: list[str] = []
        found_campaigns = 0
        active_off = 0
        if unit_id:
            campaign_rows = (
                api.gql(admin_token, documents["unitCampaigns"], {"unitId": unit_id}).get("unitCampaigns") or {}
            ).get("items") or []
            for row in campaign_rows:
                if not str(row.get("campaignName") or "").startswith(campaign_prefix):
                    continue
                found_campaigns += 1
                campaign_ids.append(str(row["unitCampaignId"]))
                roster_rows = (
                    api.gql(
                        admin_token,
                        documents["roster"],
                        {"unitCampaignId": str(row["unitCampaignId"])},
                    ).get("unitCampaignRoster")
                    or {}
                ).get("items") or []
                scout_campaign_ids += [_bare_id(str(r.get("campaignId") or ""), "CAMPAIGN") for r in roster_rows]
                if not row.get("isActive"):
                    continue
                api.gql(
                    admin_token,
                    documents["deactivateUnitCampaign"],
                    {
                        "input": stage2.deactivate_unit_campaign_input(
                            str(row["unitCampaignId"]),
                            int(row.get("version") or 1),
                            idempotency_key=f"{data_id}-sweep-{row['unitCampaignId']}",
                        )
                    },
                )
                active_off += 1
        profiles = [
            (str(row.get("profileId")), str(row.get("sellerName")))
            for row in (api.gql(scout_token, documents["profiles"], {"limit": 200}).get("listMyProfiles") or {}).get(
                "profiles"
            )
            or []
        ]
        profiles_found = [profile_id for profile_id, seller_name in profiles if seller_name == wanted_name]
        for profile_id in profiles_found:
            api.gql(scout_token, documents["deleteProfile"], {"profileId": profile_id})

        prior_tokens = _lane_sweep_tokens(data_id, {})
        if unit_id:
            prior_tokens.append(f"unit={_bare_id(unit_id, 'UNIT')}")
        prior_tokens += [f"unit-campaign={_bare_id(uc, 'CAMPAIGN')}" for uc in campaign_ids]
        prior_tokens += [f"campaign={cid}" for cid in dict.fromkeys(scout_campaign_ids) if cid]
        prior_tokens += [f"profile={_bare_id(p, 'PROFILE')}" for p in profiles_found]
        swept = _lane_table_sweep(f"prior lane {data_id}", prior_tokens, None)
        rows.extend(swept)
        unmet = [row for row in swept if row["result"] != stage2.CLEANUP_OBSERVED]
        if any(row["result"] == stage2.CLEANUP_FAILED for row in unmet):
            rows.append(
                stage2.cleanup_row(
                    "§2.8.7 prior-lane sweep",
                    f"{data_id}: Unit {unit_id} carried {found_campaigns} Unit Campaign(s) and {len(profiles_found)} "
                    "seller profile(s); the fixture sweep reported a row it could not remove",
                    result=stage2.CLEANUP_FAILED,
                )
            )
            continue
        if unmet:
            rows.append(
                stage2.cleanup_row(
                    "§2.8.7 prior-lane sweep",
                    f"{data_id}: the sweep could not read every Stage 2 table for this identity, so that part is "
                    "recorded as blocked rather than cleaned; the reads below still show what this run removed",
                    result=stage2.CLEANUP_BLOCKED,
                )
            )

        unit_after = unit_rows().get(number)
        name_after = wanted_name in scout_names()
        if unit_after or name_after:
            rows.append(
                stage2.cleanup_row(
                    "§2.8.7 prior-lane sweep",
                    f"{data_id}: still present after the sweep — Unit number {number} answers "
                    f"{unit_after or 'nothing'} and listMyProfiles answers "
                    f"{wanted_name if name_after else 'no such seller name'}",
                    result=stage2.CLEANUP_FAILED,
                )
            )
            continue
        if not unit_id and not found_campaigns and not profiles_found:
            rows.append(
                stage2.cleanup_row(
                    "§2.8.7 prior-lane sweep",
                    f"{data_id}: nothing to remove — no Unit row for number {number}, no Unit Campaign named "
                    f"{campaign_prefix!r}, no seller profile named {wanted_name!r}, and the re-read confirms all "
                    "three are still absent (this lane's rows were taken back earlier, and that is verified, not assumed)",
                )
            )
            continue
        rows.append(
            stage2.cleanup_row(
                "§2.8.7 prior-lane sweep",
                f"{data_id}: found {found_campaigns} Unit Campaign(s) on Unit {unit_id or 'no row for number ' + str(number)} "
                f"({active_off} deactivated, the rest already inactive), {len(dict.fromkeys(scout_campaign_ids))} "
                f"roster join(s) naming those Campaigns' Scout Campaigns, and {len(profiles_found)} seller "
                f"profile(s) named {wanted_name}; the profile delete cascaded that Scout Campaign and its Orders, "
                "the fixture sweep took the Unit, Unit Campaign, roster and named active-join guard rows, and the "
                "re-read answers no Unit for that number and no such seller name",
            )
        )
    return rows


def test_show_sell_stage2_journey(
    browser: Browser,
    identities: dict[str, dict[str, str]],
    lane: dict[str, str],
    evidence_dir: Path,
) -> None:
    steps: list[dict[str, Any]] = []
    cleanup: list[dict[str, str]] = []
    codes: list[str] = []
    passwords: list[str] = [identity["password"] for identity in identities.values()]
    started = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    built: dict[str, Any] = {}
    canary: dict[str, Any] = {}
    canary_before: dict[str, Any] = {}

    def record(acceptance: str, summary: str, result: str = "observed") -> None:
        steps.append({"order": len(steps) + 1, "acceptance": acceptance, "result": result, "summary": summary})

    try:
        admin_token = _token_for(identities["admin"])
        gate = _endpoint_gate(admin_token)
        record("§2.8.5 runnable gate", f"the API answers {len(gate['answered'])} Stage 2 fields")

        shared = _shared_catalog(admin_token)
        catalog_name = shared["catalogName"]
        built["sharedCatalog"] = shared
        record("UNIT-06 / shared catalog", f"{shared['catalogId']} ({catalog_name}) offers {shared['products']}")

        canary_id = f"stage2can-{_data_digits(lane['data_id'])}"
        canary_names = {
            "data_id": canary_id,
            "unit_number": str(int(lane["unit_number"]) + 1),
            "unit_display_name": f"Stage 2 Pack {canary_id}",
            "campaign_name": CAMPAIGN_TEMPLATE.format(data_id=canary_id),
            "scout_name": SCOUT_NAME_TEMPLATE.format(data_id=canary_id),
        }
        canary.update(
            _build_lane_records(browser, identities, evidence_dir, codes, canary_names, catalog_name, "00-canary")
        )
        canary["data_id"] = canary_names["data_id"]
        _seed_records(canary_names["data_id"], canary, identities, 4)
        canary_before = _lane_snapshot(canary, identities)
        built["canaryLane"] = {
            key: canary.get(key, "") for key in ("data_id", "unitId", "unitCampaignId", "scoutProfileId")
        }
        record(
            "§2.8.7 independent lane standing",
            f"canary lane {canary['data_id']}: Unit {canary['unitId']}, Unit Campaign {canary['unitCampaignId']}, "
            f"Scout Campaign {canary['scoutCampaignId']}; seeded with a receipt, a custody issue and one sale — "
            f"{canary_before['movementRows']} movement row(s), {canary_before['orderedQty']} unit(s) ordered",
        )

        built.update(_build_lane_records(browser, identities, evidence_dir, codes, lane, catalog_name, "01-lane"))
        unit_id = str(built["unitId"])
        campaign_id = str(built["unitCampaignId"])
        scout_profile_id = str(built["scoutProfileId"])
        scout_campaign_id = str(built["scoutCampaignId"])
        scout_token = _token_for(identities["scout"])
        record(
            "API-FIX-01",
            f"{UNIT_TYPE} {lane['unit_number']} → Unit {unit_id}, Unit Campaign {campaign_id} ({built['unitCreation']})",
        )
        record(
            "API-FIX-01/02",
            f"Scout profile {scout_profile_id} holds campaign {scout_campaign_id}",
        )
        record(
            "API-FIX-02",
            f"Scout Campaign {scout_campaign_id} joined Unit Campaign {campaign_id} on the roster screen using "
            f"join code {built['joinCode']} (this record is redacted before it is written)",
        )

        unit_catalog = _campaign_identities(admin_token, campaign_id)
        roster_row = _roster_row(admin_token, campaign_id, scout_profile_id)
        scout_catalog = _scout_campaign_catalog(scout_token, scout_campaign_id)
        assert unit_catalog["catalogId"] == str(roster_row.get("scoutCampaignCatalogId") or "") == scout_catalog, (
            f"the lane's Scout Campaign sells from {scout_catalog!r} while the Unit Campaign's stock keys on "
            f"{unit_catalog['catalogId']!r}: createOrder prices in the first and the balances live in the second, "
            "so the custody sale is refused with no Order written (AGENTS.md, 'A joined Scout Campaign and its "
            "Unit Campaign can sell from different catalogs')"
        )
        products = _catalog_product_ids(admin_token, campaign_id)
        traded = _traded_product(products)
        product_id = products[traded]
        others = [name for name in sorted(products) if name != traded]
        if not others:
            raise pytest.skip(
                f"{unit_catalog['catalogId']} carries one product only: the SS-SM-03 stock-only legs have "
                "to sit on a different product, or the canonical SS-SM-04 ending numbers stop being the "
                "smoke plan's"
            )
        side_name = SIDE_PRODUCT if SIDE_PRODUCT in others else others[0]
        side_product_id = products[side_name]
        built.update(
            {
                "catalogId": unit_catalog["catalogId"],
                "product": traded,
                "productId": product_id,
                "sideProduct": side_name,
                "sideProductId": side_product_id,
            }
        )
        record(
            "UNIT-06 / catalog identity",
            f"both Campaigns sell from {unit_catalog['catalogId']}; the lane trades {traded} ({product_id}) "
            f"and runs its stock-only legs on {side_name} ({side_product_id})",
        )

        side_receipt = _write(
            admin_token,
            "recordInventoryReceipt",
            {
                "input": stage2.receipt_input(
                    campaign_id, side_product_id, SIDE_RECEIVED_QTY, idempotency_key=f"{lane['data_id']}-side-receipt"
                )
            },
        )
        raise_adjust = _write(
            admin_token,
            "adjustInventory",
            {
                "input": stage2.adjust_input(
                    campaign_id,
                    side_product_id,
                    SIDE_ADJUST_UP,
                    "Trade with Troop 7150; money settled outside app",
                    idempotency_key=f"{lane['data_id']}-raise",
                )
            },
        )
        lower_adjust = _write(
            admin_token,
            "adjustInventory",
            {
                "input": stage2.adjust_input(
                    campaign_id,
                    side_product_id,
                    SIDE_ADJUST_DOWN,
                    "Gift to outgoing volunteer",
                    idempotency_key=f"{lane['data_id']}-lower",
                )
            },
        )
        council_adjust = _write(
            admin_token,
            "adjustCouncilOnOrder",
            {
                "input": stage2.council_on_order_input(
                    campaign_id, side_product_id, ON_ORDER_QTY, idempotency_key=f"{lane['data_id']}-council"
                )
            },
        )
        assert side_receipt["kernelPhysicalQty"] == SIDE_RECEIVED_QTY, side_receipt
        assert raise_adjust["kernelPhysicalQty"] == SIDE_RECEIVED_QTY + SIDE_ADJUST_UP, raise_adjust
        assert lower_adjust["kernelPhysicalQty"] == SIDE_RECEIVED_QTY + SIDE_ADJUST_UP + SIDE_ADJUST_DOWN, lower_adjust
        assert lower_adjust["soldInPossessionQty"] == 0, lower_adjust
        assert council_adjust["councilOnOrderQty"] == ON_ORDER_QTY, council_adjust
        assert council_adjust["kernelPhysicalQty"] == SIDE_RECEIVED_QTY + SIDE_ADJUST_UP + SIDE_ADJUST_DOWN, (
            f"the Council-on-order adjustment moved physical stock: {council_adjust}"
        )
        half_positions = _positions(admin_token, campaign_id)
        assert product_id not in half_positions, (
            f"the traded product answered a balance row before any stock was received for it: {half_positions[product_id]}"
        )
        record(
            "SS-SM-03 steps 4-6",
            f"{side_name}: receipt {side_receipt['kernelPhysicalQty']}, adjustments +{SIDE_ADJUST_UP}"
            f"/{SIDE_ADJUST_DOWN} → {lower_adjust['kernelPhysicalQty']}, on-order "
            f"{council_adjust['councilOnOrderQty']} with kernelPhysicalQty unchanged; {traded} still has no "
            "balance row at all",
        )

        receipt = _write(
            admin_token,
            "recordInventoryReceipt",
            {
                "input": stage2.receipt_input(
                    campaign_id, product_id, RECEIVED_QTY, idempotency_key=f"{lane['data_id']}-receipt"
                )
            },
        )
        receipt_replay = _write(
            admin_token,
            "recordInventoryReceipt",
            {
                "input": stage2.receipt_input(
                    campaign_id, product_id, RECEIVED_QTY, idempotency_key=f"{lane['data_id']}-receipt"
                )
            },
        )
        assert receipt_replay == receipt, f"the replay answered something other than the first call: {receipt_replay!r}"
        after_replay = _positions(admin_token, campaign_id)[product_id]
        assert after_replay["kernelPhysicalQty"] == RECEIVED_QTY, (
            f"the replayed receipt key wrote stock again: {after_replay}"
        )
        assert after_replay["version"] == receipt["version"], (
            f"the replayed receipt key rewrote the balance row: {after_replay!r} != {receipt!r}"
        )
        record(
            "IDEM-01",
            f"replayed receipt key answers the original v{receipt['version']} payload (kernel "
            f"{receipt['kernelPhysicalQty']}) and the row is still v{after_replay['version']} kernel "
            f"{after_replay['kernelPhysicalQty']}, not {RECEIVED_QTY * 2}",
        )

        first_issue = _write(
            admin_token,
            "issueStockToScout",
            {
                "input": stage2.issue_input(
                    campaign_id,
                    scout_campaign_id,
                    scout_profile_id,
                    product_id,
                    FIRST_ISSUE_QTY,
                    idempotency_key=f"{lane['data_id']}-issue-1",
                )
            },
        )
        assert first_issue["inventoryPosition"]["kernelPhysicalQty"] == RECEIVED_QTY - FIRST_ISSUE_QTY, first_issue
        assert first_issue["custodyBalance"]["withScoutQty"] == FIRST_ISSUE_QTY, first_issue
        side_issue = _write(
            admin_token,
            "issueStockToScout",
            {
                "input": stage2.issue_input(
                    campaign_id,
                    scout_campaign_id,
                    scout_profile_id,
                    side_product_id,
                    SIDE_ISSUE_QTY,
                    idempotency_key=f"{lane['data_id']}-issue-side",
                )
            },
        )
        assert side_issue["custodyBalance"]["productId"] == side_product_id, side_issue
        after_issues = _positions(admin_token, campaign_id)
        assert after_issues[product_id]["withScoutQty"] == FIRST_ISSUE_QTY, after_issues[product_id]
        assert after_issues[side_product_id]["withScoutQty"] == SIDE_ISSUE_QTY, after_issues[side_product_id]
        assert stage2.custody_by_product(_custody(admin_token, campaign_id)) == {
            product_id: FIRST_ISSUE_QTY,
            side_product_id: SIDE_ISSUE_QTY,
        }, "scoutCustodyBalances does not answer one row per product for this Scout"
        record(
            "SS-SM-04 step 1 / INV-M-04-01",
            f"issued {FIRST_ISSUE_QTY} of {traded} (kernel {RECEIVED_QTY}→{first_issue['inventoryPosition']['kernelPhysicalQty']}) "
            f"and {SIDE_ISSUE_QTY} of {side_name} as a second custody balance: the two balances answer "
            f"{FIRST_ISSUE_QTY} and {SIDE_ISSUE_QTY} separately",
        )

        other_admin_email = identities["admin2"]["email"]
        other_admin_token = _token_for(identities["admin2"])
        share = api.gql(
            scout_token,
            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["shareRead"],
            {"input": stage2.share_read_input(scout_profile_id, other_admin_email)},
        )
        share_row = share.get("shareProfileDirect") or {}
        share_account_id = str(share_row.get("targetAccountId") or "")
        assert list(share_row.get("permissions") or []) == ["READ"], share_row
        assert share_account_id, f"the share answered no account id: {share_row!r}"
        built["shareAccountId"] = share_account_id
        sale_input = stage2.custody_sale_input(
            scout_profile_id,
            scout_campaign_id,
            product_id,
            FIRST_SALE_QTY,
            SALE_CUSTOMER,
            idempotency_key=f"{lane['data_id']}-sale-1",
        )
        denial_codes = [item["code"] for item in _refused(other_admin_token, "createOrder", {"input": sale_input})]
        assert denial_codes, f"a READ-only account placed an Order on {scout_profile_id}"
        assert stage2.custody_by_product(_custody(admin_token, campaign_id)).get(product_id) == FIRST_ISSUE_QTY, (
            "the refused sale consumed Scout custody"
        )
        assert _scout_orders(admin_token, campaign_id, scout_campaign_id) == [], "the refused sale wrote an Order"
        record(
            "ORD-API-02-03-01",
            f"READ-only {other_admin_email} refused {denial_codes} on createOrder: custody still "
            f"{FIRST_ISSUE_QTY}, no Order in unitScoutCampaignOrders",
        )

        first_sale = _write(admin_token, "createOrder", {"input": sale_input})
        first_order_id, first_line_id = _sale_line(first_sale, product_id, FIRST_SALE_QTY)
        assert str(first_sale["unitCampaignId"]) == campaign_id, first_sale
        assert int(first_sale["lineItems"][0]["fulfilledQuantity"] or 0) == FIRST_SALE_QTY, first_sale
        after_first_sale = _positions(admin_token, campaign_id)[product_id]
        assert after_first_sale["withScoutQty"] == FIRST_ISSUE_QTY - FIRST_SALE_QTY, after_first_sale
        assert after_first_sale["kernelPhysicalQty"] == RECEIVED_QTY - FIRST_ISSUE_QTY, (
            f"a custody sale changed Kernel stock: {after_first_sale}"
        )
        record(
            "ORD-API-02-01/03-02",
            f"the entitled retry on key {lane['data_id']}-sale-1 wrote one Order {first_order_id} in "
            f"unitCampaignId={first_sale['unitCampaignId']}: ordered {FIRST_SALE_QTY}, fulfilled "
            f"{FIRST_SALE_QTY} from custody on line {first_line_id} (the write minted that id, §5.19), "
            f"custody {FIRST_ISSUE_QTY}→{after_first_sale['withScoutQty']}, Kernel untouched",
        )

        second_sale = _write(
            admin_token,
            "createOrder",
            {
                "input": stage2.custody_sale_input(
                    scout_profile_id,
                    scout_campaign_id,
                    product_id,
                    SECOND_SALE_QTY,
                    "Rowan Door",
                    idempotency_key=f"{lane['data_id']}-sale-2",
                )
            },
        )
        second_order_id, second_line_id = _sale_line(second_sale, product_id, SECOND_SALE_QTY)
        second_line = second_sale["lineItems"][0]
        assert int(second_line["fulfilledQuantity"] or 0) == FIRST_ISSUE_QTY - FIRST_SALE_QTY, (
            f"the partial sale consumed {second_line['fulfilledQuantity']} of the "
            f"{FIRST_ISSUE_QTY - FIRST_SALE_QTY} the Scout carried: {second_line}"
        )
        after_second_sale = _positions(admin_token, campaign_id)[product_id]
        assert after_second_sale["withScoutQty"] == 0, f"custody survived the sale that emptied it: {after_second_sale}"
        assert after_second_sale["kernelPhysicalQty"] == RECEIVED_QTY - FIRST_ISSUE_QTY, after_second_sale
        record(
            "ORD-API-02-02 partial",
            f"sale {second_order_id} ordered {SECOND_SALE_QTY} against "
            f"{FIRST_ISSUE_QTY - FIRST_SALE_QTY} of custody: fulfilled {second_line['fulfilledQuantity']}, "
            f"still owing {SECOND_SALE_QTY - int(second_line['fulfilledQuantity'] or 0)}, Kernel untouched",
        )

        second_issue = _write(
            admin_token,
            "issueStockToScout",
            {
                "input": stage2.issue_input(
                    campaign_id,
                    scout_campaign_id,
                    scout_profile_id,
                    product_id,
                    SECOND_ISSUE_QTY,
                    idempotency_key=f"{lane['data_id']}-issue-2",
                )
            },
        )
        assert (
            second_issue["inventoryPosition"]["kernelPhysicalQty"] == RECEIVED_QTY - FIRST_ISSUE_QTY - SECOND_ISSUE_QTY
        ), second_issue
        returned = _write(
            admin_token,
            "returnStockFromScout",
            {
                "input": stage2.return_input(
                    campaign_id,
                    scout_campaign_id,
                    scout_profile_id,
                    [{"productId": product_id, "quantity": RETURN_QTY}],
                    idempotency_key=f"{lane['data_id']}-return",
                )
            },
        )
        assert len(returned["custodyBalances"]) == 1 and len(returned["inventoryPositions"]) == 1, returned
        sequence_position = _positions(admin_token, campaign_id)[product_id]
        assert sequence_position["kernelPhysicalQty"] == EXPECTED_FINAL_KERNEL, sequence_position
        assert sequence_position["withScoutQty"] == EXPECTED_FINAL_WITH_SCOUT, sequence_position
        assert sequence_position["totalUnitOwnedUndeliveredQty"] == EXPECTED_FINAL_OWNED, sequence_position
        sequence_trail = _trail(admin_token, campaign_id)
        kernel_sum = sum(
            int(row["kernelPhysicalDelta"] or 0) for row in sequence_trail if str(row.get("productId")) == product_id
        )
        assert kernel_sum == RECEIVED_QTY - FIRST_ISSUE_QTY - SECOND_ISSUE_QTY + RETURN_QTY, (
            f"the {traded} trail sums to a Kernel movement of {kernel_sum}, so a step counted twice: "
            f"expected {RECEIVED_QTY - FIRST_ISSUE_QTY - SECOND_ISSUE_QTY + RETURN_QTY}"
        )
        record(
            "SS-SM-04 steps 2b-3 / §2.8.3",
            f"issue {SECOND_ISSUE_QTY} then return {RETURN_QTY} ends the named sequence at Kernel "
            f"{sequence_position['kernelPhysicalQty']}, With Scout {sequence_position['withScoutQty']}, total "
            f"owned {sequence_position['totalUnitOwnedUndeliveredQty']}; the product's trail sums to "
            f"{kernel_sum:+d} Kernel, so no step decremented stock twice",
        )

        positions = _positions(admin_token, campaign_id)
        traded_position = positions[product_id]
        side_position = positions[side_product_id]
        violations = stage2.position_arithmetic_violations([traded_position, side_position])
        assert violations == [], f"a derived balance disagrees with its formula: {violations}"
        built["tradedPosition"] = traded_position

        with _persona_session(browser, "04-admin-screens", identities["admin"], evidence_dir) as (admin_page, _):
            admin = ShowSellPage(admin_page)
            admin.goto_unit_campaign(unit_id, campaign_id)
            admin.open_stage_two_tab(ID_TAB_INVENTORY)
            screen = admin.wait_for_inventory_position(product_id)
            shot = _screenshot(admin_page, "01-stock-screen", evidence_dir, masks=admin.code_mask_locators())
            for quantity in ("kernelPhysicalQty", "sellableKernelQty", "withScoutQty", "councilOnOrderQty"):
                assert screen.get(quantity) == int(traded_position[quantity]), (
                    f"the Stock tab shows {quantity}={screen.get(quantity)} where the server answers "
                    f"{traded_position[quantity]}"
                )
            side_screen = admin.wait_for_inventory_position(side_product_id)
            assert side_screen.get("councilOnOrderQty") == int(side_position["councilOnOrderQty"]), (
                f"the Stock tab shows the Council-on-order balance on the wrong product: {side_screen}"
            )
            record(
                "INV-Q-01 / §2.6.1",
                f"screen and server agree on {sorted(screen)} for {traded}, and the on-order balance "
                f"{side_screen.get('councilOnOrderQty')} sits on {side_name}, not on {traded}; {shot}",
            )

            admin.open_stage_two_tab(ID_TAB_CUSTODY)
            held = admin.wait_for_custody_held(scout_profile_id)
            shot = _screenshot(admin_page, "02-custody-screen", evidence_dir, masks=admin.code_mask_locators())
            lines = {
                name: admin.custody_line_qty(scout_profile_id, ids)
                for name, ids in ((traded, product_id), (side_name, side_product_id))
            }
            expected_held = int(traded_position["withScoutQty"]) + int(side_position["withScoutQty"])
            assert held == expected_held, f"the custody tab shows {held} held, the balances answer {expected_held}"
            assert lines == {
                traded: int(traded_position["withScoutQty"]),
                side_name: int(side_position["withScoutQty"]),
            }, f"the custody tab's per-product lines read {lines}, the balances answer them differently"
            record("INV-Q-04 / §2.6.2", f"Scout holds {held} across {sorted(lines)}; {shot}")

            admin.open_stage_two_tab(ID_TAB_ORDERS)
            shot = _screenshot(admin_page, "03-orders-screen", evidence_dir, masks=admin.code_mask_locators())
            record("§2.6.3", f"fulfillment tab open, notes={admin.stage_two_notes()}; {shot}")

        scout_custody = _my_custody(scout_token, campaign_id, scout_profile_id)
        assert stage2.custody_by_product(scout_custody) == {
            product_id: int(traded_position["withScoutQty"]),
            side_product_id: int(side_position["withScoutQty"]),
        }, scout_custody
        record(
            "INV-Q-05-01",
            f"myScoutCustody answers {len(scout_custody)} line(s) for the Scout's own profile and no other's",
        )

        demand_sale = _write(
            admin_token,
            "createOrder",
            {
                "input": stage2.custody_sale_input(
                    scout_profile_id,
                    scout_campaign_id,
                    product_id,
                    DEMAND_SALE_QTY,
                    "Sasha Door",
                    idempotency_key=f"{lane['data_id']}-sale-3",
                )
            },
        )
        demand_order_id, demand_line_id = _sale_line(demand_sale, product_id, DEMAND_SALE_QTY)
        after_demand_sale = _positions(admin_token, campaign_id)[product_id]
        assert after_demand_sale["withScoutQty"] == 0, (
            f"the sale took custody the Scout was not holding: {after_demand_sale}"
        )
        assert after_demand_sale["kernelPhysicalQty"] == EXPECTED_FINAL_KERNEL, (
            f"a custody sale changed Kernel stock: {after_demand_sale}"
        )
        orders = _scout_orders(admin_token, campaign_id, scout_campaign_id)
        demand = _demand(orders, product_id)
        assert demand["orderedQty"] == FIRST_SALE_QTY + SECOND_SALE_QTY + DEMAND_SALE_QTY, orders
        needs = stage2.council_need_positions(
            demand=demand["unfulfilledQty"],
            sellable=int(after_demand_sale["sellableKernelQty"]),
            unassigned=int(after_demand_sale["unassignedKernelQty"]),
        )
        assert after_demand_sale["assignedOpenQty"] == 0, (
            f"Stage 2 has no Show & Sell event to assign stock, so assignedOpenQty must read 0: {after_demand_sale}"
        )
        assert needs["physicalStockNeed"] > 0 and needs["afterAssignmentsNeed"] > 0, (
            f"the lane arranged demand of {demand['unfulfilledQty']} against a shelf of "
            f"{after_demand_sale['sellableKernelQty']}, so both Needs numbers should be non-zero: {needs}"
        )
        assert needs["physicalStockNeed"] == needs["afterAssignmentsNeed"], (
            f"nothing is assigned to an event in Stage 2, so both Council Needs numbers must agree: {needs}"
        )
        built.update({"needs": needs, "demand": demand, "orderIds": [first_order_id, second_order_id, demand_order_id]})
        record(
            "SS-SM-10 steps 2, 5-6 / ORD-API-02-02 zero-custody",
            f"sale {demand_order_id} ordered {DEMAND_SALE_QTY} against 1 of custody and stayed owing the "
            f"rest; unfulfilled demand {demand['unfulfilledQty']} against sellable "
            f"{after_demand_sale['sellableKernelQty']} and assigned {after_demand_sale['assignedOpenQty']}: "
            f"physical-stock need {needs['physicalStockNeed']}, after-assignments need "
            f"{needs['afterAssignmentsNeed']}, one read",
        )

        version = int(second_sale["fulfillmentVersion"] or 0)
        council_fill = _write(
            admin_token,
            "fulfillIndividualOrderLine",
            {
                "input": stage2.fulfill_input(
                    second_order_id,
                    second_line_id,
                    COUNCIL_FILL,
                    version,
                    source="EXTERNAL_COUNCIL",
                    idempotency_key=f"{lane['data_id']}-council-fill",
                )
            },
        )
        council_record = council_fill["fulfillment"]
        assert council_record["inventoryMovementId"] is None, (
            f"a Council fulfillment named an inventory movement: {council_record}"
        )
        after_council_fill = _positions(admin_token, campaign_id)[product_id]
        assert after_council_fill["councilOnOrderQty"] == 0, (
            f"an external-Council fulfillment consumed the Council-on-order balance: {after_council_fill}. "
            "councilOnOrderQty is expected Council supply, is never subtracted automatically, and this "
            "product never had one (SHOW_AND_SELL_DATA_MODEL.md, the balance table)"
        )
        assert after_council_fill["kernelPhysicalQty"] == EXPECTED_FINAL_KERNEL, (
            f"an external-Council fulfillment moved Kernel stock: {after_council_fill}"
        )
        assert after_council_fill["version"] == after_demand_sale["version"], (
            f"an external-Council fulfillment wrote the balance row anyway: {after_council_fill}"
        )
        council_version = int(council_fill["order"]["fulfillmentVersion"] or version + 1)
        assert council_version > version, f"the fulfillment did not advance the Order version: {council_fill['order']}"
        record(
            "INV-M-06-02",
            f"EXTERNAL_COUNCIL fulfillment {council_record['fulfillmentId']} names no movement and writes no "
            f"inventory row at all: kernelPhysicalQty {after_council_fill['kernelPhysicalQty']} and the balance "
            f"row still at v{after_council_fill['version']}, while the Order's version moved to {council_version}",
        )

        reversal = _write(
            admin_token,
            "reverseIndividualOrderFulfillment",
            {
                "input": stage2.reverse_input(
                    second_order_id,
                    str(council_record["fulfillmentId"]),
                    council_version,
                    idempotency_key=f"{lane['data_id']}-reverse",
                )
            },
        )
        reversal_record = reversal["reversal"]
        assert str(reversal_record["reversalOfFulfillmentId"]) == str(council_record["fulfillmentId"]), reversal_record
        after_reversal = _positions(admin_token, campaign_id)[product_id]
        assert after_reversal["version"] == after_council_fill["version"], (
            f"reversing a Council fulfillment wrote the balance row: {after_reversal}"
        )
        assert after_reversal["kernelPhysicalQty"] == EXPECTED_FINAL_KERNEL, (
            f"a reversal of a Council fulfillment touched Kernel stock: {after_reversal}"
        )
        reversed_line = next(
            item for item in reversal["order"]["lineItems"] if str(item.get("lineItemId")) == second_line_id
        )
        assert int(reversed_line["fulfilledQuantity"] or 0) == FIRST_ISSUE_QTY - FIRST_SALE_QTY, reversed_line
        version = int(reversal["order"]["fulfillmentVersion"] or council_version + 1)
        record(
            "INV-M-07-01",
            f"reversal {reversal_record['fulfillmentId']} names {council_record['fulfillmentId']}, restores the "
            f"line to {reversed_line['fulfilledQuantity']}/{SECOND_SALE_QTY} fulfilled, and leaves the balance "
            f"row exactly where it was (kernel {after_reversal['kernelPhysicalQty']}, v{after_reversal['version']})",
        )

        stale = api.gql_raw(
            admin_token,
            stage2.STAGE_TWO_DOCUMENTS["fulfillIndividualOrderLine"],
            {
                "input": stage2.fulfill_input(
                    second_order_id,
                    second_line_id,
                    COUNCIL_FILL,
                    council_version,
                    idempotency_key=f"{lane['data_id']}-stale",
                )
            },
        )
        stale_codes = [item["code"] for item in api.error_summaries(stale)]
        assert stale_codes, f"the version the reversal spent was accepted: order v{council_version} then v{version}"
        after_stale = _positions(admin_token, campaign_id)[product_id]
        assert after_stale["unassignedKernelQty"] == after_reversal["unassignedKernelQty"], (
            f"the refused fulfillment moved stock: {after_stale}"
        )
        assert after_stale["version"] == after_reversal["version"], (
            f"the refused fulfillment wrote the position anyway: {after_stale}"
        )
        record(
            "VER-01",
            f"fulfillment pinned to the spent v{council_version} refused with {stale_codes}: position still "
            f"v{after_stale['version']} with {after_stale['unassignedKernelQty']} unassigned and the line "
            f"still {reversed_line['fulfilledQuantity']}/{SECOND_SALE_QTY}",
        )

        stock_fill = _write(
            admin_token,
            "fulfillIndividualOrderLine",
            {
                "input": stage2.fulfill_input(
                    demand_order_id,
                    demand_line_id,
                    STOCK_FILL,
                    int(demand_sale["fulfillmentVersion"] or 0),
                    idempotency_key=f"{lane['data_id']}-stock-fill",
                )
            },
        )
        stock_record = stock_fill["fulfillment"]
        assert stock_record["inventoryMovementId"], f"a KERNEL_STOCK fulfillment names no movement: {stock_record}"
        filled_line = next(
            item for item in stock_fill["order"]["lineItems"] if str(item.get("lineItemId")) == demand_line_id
        )
        assert int(filled_line["fulfilledQuantity"] or 0) == 1 + STOCK_FILL, filled_line
        after_stock_fill = _positions(admin_token, campaign_id)[product_id]
        assert after_stock_fill["kernelPhysicalQty"] == EXPECTED_FINAL_KERNEL - STOCK_FILL, (
            f"a Kernel-stock fulfillment did not take the stock it handed over: {after_stock_fill}"
        )
        assert after_stock_fill["unassignedKernelQty"] == after_reversal["unassignedKernelQty"] - STOCK_FILL, (
            f"the fulfillment did not consume unassigned stock: {after_stock_fill}"
        )
        assert after_stock_fill["totalUnitOwnedUndeliveredQty"] == (
            after_reversal["totalUnitOwnedUndeliveredQty"] - STOCK_FILL
        ), f"the Unit's owned-and-undelivered total did not follow the sale: {after_stock_fill}"
        record(
            "INV-M-06-01",
            f"KERNEL_STOCK fulfillment {stock_record['fulfillmentId']} names movement "
            f"{stock_record['inventoryMovementId']}; line {demand_line_id} now "
            f"{filled_line['fulfilledQuantity']}/{DEMAND_SALE_QTY}, kernelPhysicalQty "
            f"{EXPECTED_FINAL_KERNEL}→{after_stock_fill['kernelPhysicalQty']}",
        )

        with _persona_session(browser, "05-admin-orders", identities["admin"], evidence_dir) as (admin_page, _):
            admin = ShowSellPage(admin_page)
            admin.goto_unit_campaign(unit_id, campaign_id)
            admin.open_stage_two_tab(ID_TAB_ORDERS)
            admin.select_fulfillment_campaign(lane["campaign_name"])
            screen_orders = admin.order_block_ids()
            shot = _screenshot(
                admin_page, "04-orders-after-fulfillment", evidence_dir, masks=admin.code_mask_locators()
            )
            assert demand_order_id in screen_orders, (
                f"the fulfillment tab lists orders {screen_orders} for {lane['campaign_name']!r}, not "
                f"{demand_order_id}; the tab says {admin.fulfillment_notes() or 'nothing about being empty'}"
            )
            fulfilled, owed = admin.wait_for_order_line(demand_line_id, campaign_name=lane["campaign_name"])
            assert (fulfilled, owed) == (1 + STOCK_FILL, DEMAND_SALE_QTY - 1 - STOCK_FILL), (
                f"the tab shows line {demand_line_id} as {fulfilled} fulfilled / {owed} owed, the server "
                f"says {1 + STOCK_FILL}/{DEMAND_SALE_QTY}"
            )
            record(
                "INV-Q-03 / §2.6.3",
                f"the fulfillment tab shows line {demand_line_id} at {fulfilled} fulfilled and {owed} owed; {shot}",
            )

        trail = _trail(admin_token, campaign_id)
        expected_trail = [
            {"movementType": "RECEIPT", "productId": side_product_id, "kernelPhysicalDelta": SIDE_RECEIVED_QTY},
            {"movementType": "STOCK_ADJUSTMENT", "productId": side_product_id, "kernelPhysicalDelta": SIDE_ADJUST_UP},
            {"movementType": "STOCK_ADJUSTMENT", "productId": side_product_id, "kernelPhysicalDelta": SIDE_ADJUST_DOWN},
            {
                "movementType": "COUNCIL_ON_ORDER_ADJUST",
                "productId": side_product_id,
                "councilOnOrderDelta": ON_ORDER_QTY,
            },
            {
                "movementType": "SCOUT_ISSUE",
                "productId": side_product_id,
                "kernelPhysicalDelta": -SIDE_ISSUE_QTY,
                "withScoutDelta": SIDE_ISSUE_QTY,
            },
            {"movementType": "RECEIPT", "productId": product_id, "kernelPhysicalDelta": RECEIVED_QTY},
            {
                "movementType": "SCOUT_ISSUE",
                "productId": product_id,
                "kernelPhysicalDelta": -FIRST_ISSUE_QTY,
                "withScoutDelta": FIRST_ISSUE_QTY,
            },
            {
                "movementType": "SCOUT_SALE_CONSUME",
                "productId": product_id,
                "withScoutDelta": -FIRST_SALE_QTY,
                "kernelPhysicalDelta": 0,
                "profileId": scout_profile_id,
                "orderId": first_order_id,
            },
            {
                "movementType": "SCOUT_SALE_CONSUME",
                "productId": product_id,
                "withScoutDelta": -(FIRST_ISSUE_QTY - FIRST_SALE_QTY),
                "kernelPhysicalDelta": 0,
                "profileId": scout_profile_id,
                "orderId": second_order_id,
            },
            {
                "movementType": "SCOUT_ISSUE",
                "productId": product_id,
                "kernelPhysicalDelta": -SECOND_ISSUE_QTY,
                "withScoutDelta": SECOND_ISSUE_QTY,
            },
            {
                "movementType": "SCOUT_RETURN",
                "productId": product_id,
                "kernelPhysicalDelta": RETURN_QTY,
                "withScoutDelta": -RETURN_QTY,
            },
            {
                "movementType": "SCOUT_SALE_CONSUME",
                "productId": product_id,
                "withScoutDelta": -1,
                "kernelPhysicalDelta": 0,
                "profileId": scout_profile_id,
                "orderId": demand_order_id,
            },
            {"movementType": "INDIVIDUAL_FULFILL", "productId": product_id, "kernelPhysicalDelta": -STOCK_FILL},
        ]
        violations = stage2.movement_trail_violations(trail, expected_trail)
        assert violations == [], f"the trail does not hold the lane's writes: {violations}\n{trail}"
        assert len(trail) == len(expected_trail), (
            f"the Unit Campaign's trail answers {len(trail)} rows, the lane wrote {len(expected_trail)}: "
            f"something is in the audit that no step of this lane owns"
        )
        council_rows = [
            row for row in trail if str(row.get("fulfillmentId") or "") == str(council_record["fulfillmentId"])
        ]
        assert not council_rows, f"an EXTERNAL_COUNCIL fulfillment wrote inventory history: {council_rows}"
        linked = [
            row
            for row in trail
            if str(row.get("orderId") or "") == demand_order_id
            and str(row.get("fulfillmentId") or "") == str(stock_record["fulfillmentId"])
        ]
        assert linked, f"no movement names the fulfillment that filled the line: {demand_order_id}"
        built["movementCount"] = len(trail)
        record(
            "INV-Q-02 / AC-03",
            f"the trail answers exactly the {len(trail)} rows this lane wrote: both receipts, the adjustment pair, "
            f"the on-order adjustment, all three issues, the return, the custody each sale consumed and the Kernel "
            f"the fulfillment handed over; {len(linked)} names fulfillment {stock_record['fulfillmentId']}, none "
            f"names the Council fulfillment {council_record['fulfillmentId']}, and every stock adjustment carries "
            "its reason",
        )

        moved_name = f"{CAMPAIGN_TEMPLATE.format(data_id=lane['data_id'])} B"
        with _persona_session(browser, "06-admin-second-campaign", identities["admin"], evidence_dir) as (
            admin_page,
            _,
        ):
            admin = ShowSellPage(admin_page)
            admin.goto_unit(unit_id)
            admin.open_tab("tab-campaigns")
            moved_id, moved_join_code = admin.create_campaign(
                name=moved_name, year=CAMPAIGN_YEAR, catalog_name=catalog_name
            )
            codes.append(moved_join_code)
            built["movedCampaignId"] = moved_id
            built["extraCampaignIds"] = [moved_id]
            built["extraJoinCodes"] = [moved_join_code]
        moved_receipt = _write(
            admin_token,
            "recordInventoryReceipt",
            {
                "input": stage2.receipt_input(
                    moved_id,
                    product_id,
                    SECOND_CAMPAIGN_QTY,
                    idempotency_key=f"{lane['data_id']}-second-campaign-receipt",
                )
            },
        )
        assert moved_receipt["kernelPhysicalQty"] == SECOND_CAMPAIGN_QTY, moved_receipt

        expected_custody_at_move = {side_product_id: SIDE_ISSUE_QTY}
        custody_before_move = _campaign_custody(admin_token, campaign_id)
        custody_read_before = stage2.custody_by_product(_custody(admin_token, campaign_id))
        assert custody_before_move == expected_custody_at_move, (
            f"the lane reached its move holding {custody_before_move} instead of {expected_custody_at_move}"
        )
        roster_row = _roster_row(admin_token, campaign_id, scout_profile_id)
        removed = api.gql(
            admin_token,
            stage2.STAGE_TWO_SUPPORT_DOCUMENTS["removeMembership"],
            {
                "input": stage2.remove_membership_input(
                    campaign_id,
                    scout_campaign_id,
                    int(roster_row.get("version") or 1),
                    int(roster_row.get("guardVersion") or 1),
                    idempotency_key=f"{lane['data_id']}-remove",
                )
            },
        )
        assert str((removed.get("removeUnitCampaignMembership") or {}).get("status")) == "REMOVED", removed
        with _persona_session(browser, "07-scout-moves", identities["scout"], evidence_dir) as (scout_page, _):
            scout = ShowSellPage(scout_page)
            scout.goto_join()
            scout.join_unit_campaign(moved_join_code, scout_profile_id)

        still_there = _scout_orders(admin_token, campaign_id, scout_campaign_id)
        assert sorted(str(row["orderId"]) for row in still_there) == sorted(
            [first_order_id, second_order_id, demand_order_id]
        ), f"the sales did not stay with the Unit Campaign they were sold in: {still_there}"
        assert _demand(still_there, product_id)["orderedQty"] == (FIRST_SALE_QTY + SECOND_SALE_QTY + DEMAND_SALE_QTY), (
            still_there
        )
        history = []
        for order_id in (first_order_id, second_order_id, demand_order_id):
            records = _fulfillments(admin_token, order_id)
            assert records, f"Order {order_id}'s fulfillment records vanished"
            assert {str(row["unitCampaignId"]) for row in records} == {campaign_id}, records
            assert {str(row["campaignId"]) for row in records} == {scout_campaign_id}, records
            history.extend(records)
        still_linked = _trail(admin_token, campaign_id)
        assert [row for row in still_linked if str(row.get("orderId") or "") == first_order_id], (
            "the sale's movements stopped answering the Unit Campaign they were written under"
        )
        moved_orders = _scout_orders(admin_token, moved_id, scout_campaign_id)
        assert not moved_orders, f"the sales moved with the membership into {moved_id}: {moved_orders}"
        assert not _custody(admin_token, moved_id), f"custody moved into {moved_id}"
        moved_positions = _positions(admin_token, moved_id)
        assert int(moved_positions[product_id]["kernelPhysicalQty"]) == SECOND_CAMPAIGN_QTY, moved_positions[product_id]
        assert int(moved_positions[product_id]["withScoutQty"]) == 0, moved_positions[product_id]
        custody_after_move = _campaign_custody(admin_token, campaign_id)
        custody_read_after = stage2.custody_by_product(_custody(admin_token, campaign_id))
        assert custody_after_move == expected_custody_at_move, (
            f"the removal took the custody with it: {custody_after_move} against {expected_custody_at_move}"
        )
        assert custody_after_move == custody_before_move, (
            "the custody balances followed the membership into the new Unit Campaign instead of "
            "staying on the one that issued them"
        )
        assert all(int(row["withScoutQty"] or 0) == 0 for row in moved_positions.values()), (
            f"the move put custody on the destination campaign: {moved_positions}"
        )
        record(
            "ORD-API-02-04 / API-FIX-05",
            f"removed from {campaign_id} and joined {moved_id}: the three Orders, their {len(history)} "
            f"fulfillment record(s) and {FIRST_SALE_QTY + SECOND_SALE_QTY + DEMAND_SALE_QTY} of demand still "
            f"answer {campaign_id}, its trail still names the sale and its custody balances "
            f"{custody_before_move} are untouched, while the new campaign answers 0 Orders, no custody and "
            f"only its own {SECOND_CAMPAIGN_QTY} Kernels; ``scoutCustodyBalances`` answered {custody_read_before} "
            "before the removal and "
            f"{custody_read_after} after it",
        )

        outside_token = _token_for(identities["outside"])
        other_admin_token = _token_for(identities["admin2"])
        for label, token in (("outside", outside_token), ("admin with no grant on this Unit", other_admin_token)):
            codes_answered = [
                item["code"] for item in _refused(token, "inventoryPositions", {"unitCampaignId": campaign_id})
            ]
            assert codes_answered, f"{label} read {campaign_id}'s balances"
            codes_moved = [
                item["code"] for item in _refused(token, "scoutCustodyBalances", {"unitCampaignId": campaign_id})
            ]
            assert codes_moved, f"{label} read {campaign_id}'s custody balances"
        after_refusals = _positions(admin_token, campaign_id)[product_id]
        assert after_refusals["kernelPhysicalQty"] == after_stock_fill["kernelPhysicalQty"], (
            "a refused read changed a balance"
        )
        record(
            "AUTH-U-03/05", "outside and an admin with no grant here were refused on both reads, with no balance change"
        )

        built["finished"] = True
    finally:
        residue: dict[str, str] = {}
        if built.get("unitCampaignId"):
            residue = _residue_census(identities, built)
            cleanup.append(_residue_row(str(lane["data_id"]), residue))
        try:
            cleanup.extend(_teardown_lane(lane["data_id"], built, identities))
        except Exception as exc:  # a teardown that dies mid-step must still cost the run nothing but its verdict
            cleanup.append(
                stage2.cleanup_row(
                    "§2.8.7 teardown", f"stopped: {type(exc).__name__}: {exc}", result=stage2.CLEANUP_FAILED
                )
            )
        if built.get("unitCampaignId"):
            cleanup.extend(
                _lane_table_sweep(
                    lane["data_id"],
                    _lane_sweep_tokens(str(lane["data_id"]), built),
                    residue,
                )
            )
            cleanup.extend(_delete_scout_campaign_and_profile(built, identities))
        if canary_before and canary.get("unitCampaignId"):
            try:
                cleanup.append(_canary_survived(canary_before, _lane_snapshot(canary, identities), canary, identities))
            except Exception as exc:  # an unreadable canary is a failed canary
                cleanup.append(
                    stage2.cleanup_row(
                        "§2.8.7 independent lane survived", f"{type(exc).__name__}: {exc}", result=stage2.CLEANUP_FAILED
                    )
                )
        sweep_ids = [item.strip() for item in os.environ.get("SS_SWEEP_PRIOR", "").split(",") if item.strip()]
        if sweep_ids:
            cleanup.extend(_sweep_prior_lanes(identities, sweep_ids, lane["data_id"]))
        if canary.get("unitCampaignId"):
            canary_residue = _residue_census(identities, canary)
            cleanup.append(_residue_row(f"canary lane {canary['data_id']}", canary_residue))
            cleanup.extend(_teardown_lane(str(canary["data_id"]), canary, identities))
            cleanup.extend(
                _lane_table_sweep(
                    f"canary lane {canary['data_id']}",
                    _lane_sweep_tokens(str(canary["data_id"]), canary),
                    canary_residue,
                )
            )
            cleanup.extend(_delete_scout_campaign_and_profile(canary, identities))
        for row in cleanup:
            record(row["acceptance"], row["summary"], result=row["result"])
        _write_evidence(
            evidence_dir,
            {
                "data_id": lane["data_id"],
                "target": api.base_url(),
                "started": started,
                "lane": {
                    "unitCampaignId": built.get("unitCampaignId", ""),
                    "unitId": built.get("unitId", ""),
                    "catalogName": built.get("sharedCatalog", {}).get("catalogName", ""),
                    "catalogId": built.get("catalogId", ""),
                },
                "stoppedEarly": not built.get("finished", False),
                "teardown": "always",
                "cleanupRows": len(cleanup),
                "cleanupNotMet": stage2.cleanup_problems(cleanup),
                "cleanupBlocked": stage2.cleanup_blocked(cleanup),
                **{key: value for key, value in built.items() if key not in ("finished", "steps")},
            },
            steps,
            passwords,
            codes,
        )
        stage2.assert_cleanup_clean(cleanup)
