# cspell:ignore hrefs monkeypatched noaccess tname
from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import boto3
import pytest
from bs4 import BeautifulSoup

from src.handlers import rest_datasets, ui_datasets
from src.storage import unit_ledger as ledger
from src.utils.errors import AppError, ErrorCode
from src.utils.jinja import render_template
from tests.unit.table_schemas import TABLE_NAMES

ADMIN_SUB = "ui-ds-admin"
ADMIN_ACCOUNT = f"ACCOUNT#{ADMIN_SUB}"
PARENT_SUB = "ui-ds-parent"
PARENT_ACCOUNT = f"ACCOUNT#{PARENT_SUB}"
OTHER_OWNER_ACCOUNT = "ACCOUNT#ui-ds-other-owner"
UNIT_PK = "UNIT#u-ui-ds-1"
UC_PK = "UC#uc-ui-ds-1"
CAT_ID = "CATALOG#cat-ui-ds-1"
EID = "EVENT#ev-ui-ds-1"


@pytest.fixture(autouse=True)
def _aws(dynamodb_table: Any) -> None:
    pass


def _table(key: str) -> Any:
    return boto3.resource("dynamodb", region_name="us-east-1").Table(TABLE_NAMES[key])


def _get(
    path: str,
    *,
    query: dict[str, str] | None = None,
    sub: str | None = ADMIN_SUB,
    hx_request: bool = True,
) -> dict[str, Any]:
    claims: dict[str, Any] = {}
    headers: dict[str, str] = {"x-requested-with": "fetch"}
    if hx_request:
        headers["hx-request"] = "true"
    if sub is not None:
        claims = {"sub": sub, "token_use": "id", "mfa": False}
    event = {
        "httpMethod": "GET",
        "path": path,
        "queryStringParameters": query or {},
        "headers": headers,
        "body": "",
        "requestContext": {"requestId": "req-ui-ds", "authorizer": {"claims": claims}},
    }
    return rest_datasets.lambda_handler(event, None)


def _soup(resp: dict[str, Any]) -> BeautifulSoup:
    return BeautifulSoup(resp["body"], "html.parser")


def _seed_unit_and_event() -> None:
    _table("units").put_item(
        Item={
            "pk": UNIT_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "displayName": "Pack 42 Denver",
            "timezone": "America/Denver",
        }
    )
    _table("units").put_item(
        Item={
            "pk": UNIT_PK,
            "sk": f"GRANT#ACCOUNT#{ADMIN_SUB}",
            "unitId": UNIT_PK,
            "accountId": ADMIN_ACCOUNT,
            "role": "UNIT_ADMIN",
        }
    )
    _table("units").put_item(
        Item={
            "pk": UC_PK,
            "sk": "METADATA",
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
            "catalogId": CAT_ID,
            "campaignName": "Fall Sale",
            "campaignYear": 2026,
            "isActive": True,
        }
    )
    _put_mirror_uc(UNIT_PK, UC_PK, "Fall Sale", 2026)
    _table("catalogs").put_item(Item={"catalogId": CAT_ID, "catalogName": "Fall Catalog", "products": []})
    _table("unit_campaign_ledger").put_item(
        Item={
            "pk": ledger.event_lookup_pk(EID),
            "sk": "POINTER",
            "showAndSellId": EID,
            "unitCampaignId": UC_PK,
            "unitId": UNIT_PK,
        }
    )
    _table("unit_campaign_ledger").put_item(
        Item={
            "pk": UC_PK,
            "sk": EID,
            "showAndSellId": EID,
            "unitId": UNIT_PK,
            "unitCampaignId": UC_PK,
            "locationName": "Booth A",
            "startAt": "2027-03-10T15:00:00Z",
            "endAt": "2027-03-10T19:00:00Z",
            "status": "SCHEDULED",
            "splitMethod": "EQUAL",
            "productIds": [],
        }
    )


def _put_mirror_uc(unit_pk: str, uc_id: str, name: str, year: int) -> None:
    _table("units").put_item(
        Item={
            "pk": unit_pk,
            "sk": f"CAMPAIGN#{uc_id}",
            "unitCampaignId": uc_id,
            "unitId": unit_pk,
            "campaignName": name,
            "campaignYear": year,
            "catalogId": CAT_ID,
        }
    )


def _seed_second_admin_unit() -> tuple[str, str]:
    unit_b = "UNIT#u-ui-ds-zeta"
    uc_b = "UC#uc-ui-ds-zeta-1"
    _table("units").put_item(
        Item={
            "pk": unit_b,
            "sk": "METADATA",
            "unitId": unit_b,
            "displayName": "Zeta Troop",
            "councilNeedBasis": "ASSIGNED",
        }
    )
    _table("units").put_item(
        Item={
            "pk": unit_b,
            "sk": f"GRANT#{ADMIN_ACCOUNT}",
            "unitId": unit_b,
            "accountId": ADMIN_ACCOUNT,
            "role": "UNIT_ADMIN",
        }
    )
    _put_mirror_uc(unit_b, uc_b, "Zeta Sale", 2026)
    # Legacy sk=UC# row without unitCampaignId attribute exercises sk fallback discovery.
    _table("units").put_item(
        Item={"pk": unit_b, "sk": "UC#uc-ui-ds-legacy", "campaignName": "Legacy Sale", "campaignYear": 2024}
    )
    # Cross-unit decoy row under pk=unit_b that must be filtered by unitId mismatch.
    _table("units").put_item(
        Item={
            "pk": unit_b,
            "sk": "UC#uc-decoy-foreign",
            "unitCampaignId": "UC#uc-decoy-foreign",
            "unitId": "UNIT#other-unit-foreign",
            "campaignName": "Decoy",
            "campaignYear": 2030,
        }
    )
    return unit_b, uc_b


def _put_profile(pid: str, owner_account: str, seller_name: str | None) -> None:
    item: dict[str, Any] = {"ownerAccountId": owner_account, "profileId": pid}
    if seller_name is not None:
        item["sellerName"] = seller_name
    _table("profiles").put_item(Item=item)


def _put_campaign(pid: str, cid: str, name: str, year: int) -> None:
    _table("campaigns").put_item(
        Item={"profileId": pid, "campaignId": cid, "campaignName": name, "campaignYear": year, "isActive": True}
    )


def _put_share(pid: str, target_account: str, owner_account: str, perms: list[Any]) -> None:
    _table("shares").put_item(
        Item={
            "profileId": pid,
            "targetAccountId": target_account,
            "ownerAccountId": owner_account,
            "permissions": perms,
        }
    )


def _assert_clean_urls(soup: BeautifulSoup) -> None:
    for el in soup.select("[data-nav]"):
        nav = el.get("data-nav") or ""
        assert "#" not in nav and "%23" not in nav and "UNIT#" not in nav
    root = soup.select_one("#kw-campaign-reports-hub")
    assert root is not None
    canonical = root.get("data-kw-replace-url")
    if canonical is not None:
        assert "#" not in str(canonical) and "%23" not in str(canonical)
    for opt in soup.select("option"):
        val = str(opt.get("value", ""))
        assert "#" not in val and "%23" not in val and val.startswith("/campaign-reports/")
    assert soup.select("[style]") == []
    assert soup.select(".kw-callout--info") == []
    assert soup.select('[role="alert"]') == []


def test_campaign_reports_hub_route_contract() -> None:
    specs = [s for s in rest_datasets.router.list_routes() if s.pattern == "/api/ui/datasets/campaign-reports"]
    assert len(specs) == 1
    spec = specs[0]
    assert spec.method == "GET"
    assert spec.auth == "cognito"
    assert spec.require_mfa is False and spec.require_admin is False
    assert spec.cache_control == "no-store"
    patterns = [s.pattern for s in rest_datasets.router.list_routes()]
    assert len(patterns) == 8
    assert patterns.index("/api/ui/datasets/campaign-reports") < patterns.index(
        "/api/ui/datasets/unit-campaigns/{unitCampaignId}/reports"
    )


def test_campaign_reports_hub_unit_smart_default_and_selectors() -> None:
    _seed_unit_and_event()
    unit_b, uc_b = _seed_second_admin_unit()
    uc_alpha = "UC#uc-ui-ds-alpha"
    _put_mirror_uc(UNIT_PK, uc_alpha, "alpha camp", 2026)

    resp = _get("/api/ui/datasets/campaign-reports")
    assert resp["statusCode"] == 200
    assert resp["headers"]["Cache-Control"] == "no-store"
    assert resp["headers"]["Content-Type"].startswith("text/html")
    soup = _soup(resp)
    root = soup.select_one("#kw-campaign-reports-hub")
    assert root is not None
    assert root.get("data-testid") == "campaign-reports-hub" and root.get("data-mode") == "unit"
    assert root.get("data-kw-replace-url") == "/campaign-reports/unit/u-ui-ds-1/uc-ui-ds-alpha"
    h1 = soup.select_one("h1")
    assert h1 is not None and h1.get_text(strip=True) == "Campaign Reports"
    assert "Review unit and Scout campaign reports and exports." in soup.get_text(" ", strip=True)

    tablist = soup.select_one('[role="tablist"][aria-label="Report Mode Tabs"]')
    assert tablist is not None
    unit_tab = soup.select_one('[data-testid="report-mode-tab-unit"]')
    scout_tab = soup.select_one('[data-testid="report-mode-tab-scout"]')
    assert unit_tab is not None and scout_tab is not None
    assert "kw-tab--active" in str(unit_tab.get("class")) and unit_tab.get("aria-selected") == "true"
    assert "kw-tab--active" not in str(scout_tab.get("class")) and scout_tab.get("aria-selected") == "false"
    assert unit_tab.get("data-nav") == "/campaign-reports/unit/u-ui-ds-1/uc-ui-ds-alpha"
    assert scout_tab.get("data-nav") == "/campaign-reports/scout"
    assert unit_tab.get_text(strip=True) == "Unit Reports" and scout_tab.get_text(strip=True) == "My Scout Report"

    u_select = soup.select_one("select#report-unit-select.kw-select[data-nav-select]")
    uc_select = soup.select_one("select#report-unit-campaign-select.kw-select[data-nav-select]")
    assert u_select is not None and uc_select is not None
    u_opts = u_select.find_all("option")
    assert [o.get("value") for o in u_opts] == [
        "/campaign-reports/unit/u-ui-ds-1/uc-ui-ds-alpha",
        "/campaign-reports/unit/u-ui-ds-zeta/uc-ui-ds-zeta-1",
    ]
    uc_opts = uc_select.find_all("option")
    assert [o.get("value") for o in uc_opts] == [
        "/campaign-reports/unit/u-ui-ds-1/uc-ui-ds-alpha",
        f"/campaign-reports/unit/u-ui-ds-1/{UC_PK.removeprefix('UC#')}",
    ]
    assert uc_opts[0].has_attr("selected")
    viewer = soup.select_one("kw-report-viewer")
    assert viewer is not None
    assert viewer.get("data-mode") == "unit-campaign"
    assert viewer.get("data-unit-campaign-id") == uc_alpha and viewer.get("data-unit-id") == UNIT_PK
    assert viewer.get("data-council-need-basis") == "PHYSICAL_STOCK"
    _assert_clean_urls(soup)

    # Explicit mode only -> still auto-selects first unit/UC and replaces URL.
    r_mode = _soup(_get("/api/ui/datasets/campaign-reports", query={"mode": "unit"}))
    root_mode = r_mode.select_one("#kw-campaign-reports-hub")
    assert root_mode is not None
    assert root_mode.get("data-kw-replace-url") == "/campaign-reports/unit/u-ui-ds-1/uc-ui-ds-alpha"

    # Explicit unit B (bare id) + omitted UC -> auto first UC (which sorts by year then casefold name).
    r_b = _get("/api/ui/datasets/campaign-reports", query={"mode": "unit", "unitId": "u-ui-ds-zeta"})
    root_b = _soup(r_b).select_one("#kw-campaign-reports-hub")
    assert root_b is not None
    assert root_b.get("data-kw-replace-url") == "/campaign-reports/unit/u-ui-ds-zeta/uc-ui-ds-zeta-1"
    v_b = _soup(r_b).select_one("kw-report-viewer")
    assert v_b is not None and v_b.get("data-council-need-basis") == "ASSIGNED"

    # Explicit unit + explicit UC (prefixed ids) -> no canonical replacement, exact viewer target.
    r_exact = _get(
        "/api/ui/datasets/campaign-reports",
        query={"mode": "unit", "unitId": UNIT_PK, "unitCampaignId": UC_PK},
    )
    soup_exact = _soup(r_exact)
    root_exact = soup_exact.select_one("#kw-campaign-reports-hub")
    assert root_exact is not None and not root_exact.has_attr("data-kw-replace-url")
    v_exact = soup_exact.select_one("kw-report-viewer")
    assert v_exact is not None and v_exact.get("data-unit-campaign-id") == UC_PK
    _assert_clean_urls(soup_exact)
    assert unit_b != UNIT_PK and uc_b != UC_PK


def test_campaign_reports_hub_unit_zero_ucs_and_zero_units() -> None:
    # Administers one unit with zero UCs.
    _table("units").put_item(Item={"pk": UNIT_PK, "sk": "METADATA", "unitId": UNIT_PK, "displayName": "Empty Pack"})
    _table("units").put_item(
        Item={
            "pk": UNIT_PK,
            "sk": f"GRANT#{ADMIN_ACCOUNT}",
            "unitId": UNIT_PK,
            "accountId": ADMIN_ACCOUNT,
            "role": "UNIT_ADMIN",
        }
    )
    resp = _get("/api/ui/datasets/campaign-reports")
    soup = _soup(resp)
    root = soup.select_one("#kw-campaign-reports-hub")
    assert root is not None and root.get("data-mode") == "unit"
    assert root.get("data-kw-replace-url") == "/campaign-reports/unit/u-ui-ds-1"
    assert soup.select_one("kw-report-viewer") is None
    assert soup.select_one("p.kw-report-empty-note") is not None
    u_opts = soup.select("select#report-unit-select option")
    assert len(u_opts) == 1 and u_opts[0].get("value") == "/campaign-reports/unit/u-ui-ds-1"
    assert soup.select("select#report-unit-campaign-select option") == []
    assert soup.select_one('[data-testid="report-mode-tab-unit"]').get("data-nav") == (
        "/campaign-reports/unit/u-ui-ds-1"
    )
    _assert_clean_urls(soup)

    # Explicit unitId + omitted UC with 0 UCs -> no canonical URL needed.
    r_explicit = _soup(
        _get("/api/ui/datasets/campaign-reports", query={"mode": "unit", "unitId": "u-ui-ds-1"})
    ).select_one("#kw-campaign-reports-hub")
    assert r_explicit is not None and not r_explicit.has_attr("data-kw-replace-url")


def test_campaign_reports_hub_unit_mode_zero_units() -> None:
    # Zero administered units and zero profiles in explicit unit mode -> quiet unit empty state, no canonical.
    r_zero = _get("/api/ui/datasets/campaign-reports", query={"mode": "unit"})
    soup_zero = _soup(r_zero)
    root_zero = soup_zero.select_one("#kw-campaign-reports-hub")
    assert root_zero is not None and root_zero.get("data-mode") == "unit"
    assert not root_zero.has_attr("data-kw-replace-url")
    assert soup_zero.select_one("p.kw-report-empty-note") is not None
    assert soup_zero.select_one('[data-testid="report-mode-tab-unit"]').get("data-nav") == "/campaign-reports/unit"
    _assert_clean_urls(soup_zero)


def test_campaign_reports_hub_non_enumeration_and_auth_first() -> None:
    _seed_unit_and_event()
    unit_b, uc_b = _seed_second_admin_unit()
    foreign_unit = "UNIT#foreign-unit"
    foreign_uc = "UC#foreign-uc"
    _table("units").put_item(
        Item={"pk": foreign_unit, "sk": "METADATA", "unitId": foreign_unit, "displayName": "Foreign"}
    )
    _put_mirror_uc(foreign_unit, foreign_uc, "Foreign UC", 2026)

    bad_queries = [
        {"mode": "other"},
        {"mode": "UNIT"},
        {"mode": "unit", "unitId": "u-does-not-exist"},
        {"mode": "unit", "unitId": foreign_unit},
        {"mode": "unit", "unitId": foreign_unit, "unitCampaignId": foreign_uc},
        {"mode": "unit", "unitCampaignId": foreign_uc},
        {"mode": "unit", "unitId": "u-ui-ds-1", "unitCampaignId": uc_b},
        {"mode": "unit", "unitId": "u-ui-ds-1", "unitCampaignId": "UC#missing-uc"},
        {"mode": "scout", "profileId": "p-unknown"},
        {"mode": "scout", "campaignId": "c-unknown"},
    ]
    for q in bad_queries:
        resp = _get("/api/ui/datasets/campaign-reports", query=q, hx_request=False)
        assert resp["statusCode"] == 404, q
        assert resp["headers"]["Content-Type"].startswith("text/html")
        assert resp["headers"]["Cache-Control"] == "no-store"
        assert resp["headers"].get("X-KW-Swap-404") == "1"
        soup = _soup(resp)
        assert "Campaign Report Not Found" in soup.get_text(" ", strip=True)
        assert soup.select_one('[data-nav="/campaign-reports"]') is not None
        assert soup.select('[role="alert"]') == [] and soup.select(".kw-callout--info") == []

    # Auth runs before mode validation.
    assert _get("/api/ui/datasets/campaign-reports", query={"mode": "other"}, sub=None)["statusCode"] == 401


def _seed_scout_profiles_and_campaigns() -> dict[str, str]:
    p_zoe, p_alice, p_bob, p_no = "PROFILE#p-zoe", "PROFILE#p-alice", "PROFILE#p-bob", "PROFILE#p-noaccess"
    _put_profile(p_zoe, PARENT_ACCOUNT, "Zoe")
    _put_profile(p_alice, OTHER_OWNER_ACCOUNT, "alice")
    _put_profile(p_bob, OTHER_OWNER_ACCOUNT, "Bob")
    _put_profile(p_no, OTHER_OWNER_ACCOUNT, "No Access")
    _put_profile("PROFILE#p-foreign", OTHER_OWNER_ACCOUNT, "Foreign Scout")

    _put_share(p_alice, PARENT_ACCOUNT, OTHER_OWNER_ACCOUNT, ["read"])
    _put_share(p_bob, PARENT_ACCOUNT, OTHER_OWNER_ACCOUNT, [{"S": "WRITE"}])
    _put_share(p_zoe, PARENT_ACCOUNT, PARENT_ACCOUNT, ["READ"])  # owner + share precedence -> OWNER
    _put_share(p_no, PARENT_ACCOUNT, OTHER_OWNER_ACCOUNT, ["ADMIN"])
    _put_share("PROFILE#p-deleted-shared", PARENT_ACCOUNT, OTHER_OWNER_ACCOUNT, ["READ"])  # profile row missing

    c_alice_25 = "CAMPAIGN#c-alice-25"
    c_alice_26 = "CAMPAIGN#c-alice-26"
    _put_campaign(p_alice, c_alice_25, "Alpha 25", 2025)
    _put_campaign(p_alice, "CAMPAIGN#c-alice-26b", "Fall", 2026)
    _put_campaign(p_alice, c_alice_26, "alpha spring", 2026)
    _put_campaign(p_zoe, "CAMPAIGN#c-zoe-1", "Zoe Camp", 2026)
    return {
        "zoe": p_zoe,
        "alice": p_alice,
        "bob": p_bob,
        "no": p_no,
        "alice_first_c": c_alice_26,
        "zoe_c": "CAMPAIGN#c-zoe-1",
    }


def test_campaign_reports_hub_scout_mode_defaults_and_selection() -> None:
    ids = _seed_scout_profiles_and_campaigns()
    resp = _get("/api/ui/datasets/campaign-reports", sub=PARENT_SUB)
    assert resp["statusCode"] == 200
    soup = _soup(resp)
    root = soup.select_one("#kw-campaign-reports-hub")
    assert root is not None and root.get("data-mode") == "scout"
    assert root.get("data-kw-replace-url") == "/campaign-reports/scout/p-alice/c-alice-26"

    scout_tab = soup.select_one('[data-testid="report-mode-tab-scout"]')
    unit_tab = soup.select_one('[data-testid="report-mode-tab-unit"]')
    assert scout_tab is not None and "kw-tab--active" in str(scout_tab.get("class"))
    assert scout_tab.get("aria-selected") == "true"
    assert unit_tab is not None and "kw-tab--active" not in str(unit_tab.get("class"))
    assert scout_tab.get("data-nav") == "/campaign-reports/scout/p-alice/c-alice-26"
    assert unit_tab.get("data-nav") == "/campaign-reports/unit"

    p_opts = soup.select("select#report-profile-select option")
    assert [o.get("value") for o in p_opts] == [
        "/campaign-reports/scout/p-alice/c-alice-26",
        "/campaign-reports/scout/p-bob",
        "/campaign-reports/scout/p-zoe/c-zoe-1",
    ]
    assert [o.get_text(strip=True) for o in p_opts] == ["alice", "Bob", "Zoe"]
    c_opts = soup.select("select#report-campaign-select option")
    assert [o.get("value") for o in c_opts] == [
        "/campaign-reports/scout/p-alice/c-alice-26",
        "/campaign-reports/scout/p-alice/c-alice-26b",
        "/campaign-reports/scout/p-alice/c-alice-25",
    ]
    viewer = soup.select_one("kw-report-viewer")
    assert viewer is not None
    assert viewer.get("data-mode") == "scout-report"
    assert viewer.get("data-campaign-id") == ids["alice_first_c"]
    assert viewer.get("data-profile-id") == ids["alice"]
    assert viewer.get("data-can-calendar") == "true"
    _assert_clean_urls(soup)

    # Explicit scout mode + bare profileId, omitted campaignId -> auto first campaign and canonical URL.
    r_zoe = _get("/api/ui/datasets/campaign-reports", query={"mode": "scout", "profileId": "p-zoe"}, sub=PARENT_SUB)
    root_zoe = _soup(r_zoe).select_one("#kw-campaign-reports-hub")
    assert root_zoe is not None
    assert root_zoe.get("data-kw-replace-url") == "/campaign-reports/scout/p-zoe/c-zoe-1"

    # Profile with 0 campaigns -> quiet empty note and no viewer.
    r_bob = _get(
        "/api/ui/datasets/campaign-reports",
        query={"mode": "scout", "profileId": ids["bob"]},
        sub=PARENT_SUB,
    )
    soup_bob = _soup(r_bob)
    assert soup_bob.select_one("kw-report-viewer") is None
    assert soup_bob.select_one("p.kw-report-empty-note") is not None
    root_bob = soup_bob.select_one("#kw-campaign-reports-hub")
    assert root_bob is not None and not root_bob.has_attr("data-kw-replace-url")

    # Explicit profileId + explicit campaignId -> no canonical replacement.
    r_exact = _get(
        "/api/ui/datasets/campaign-reports",
        query={"mode": "scout", "profileId": "p-alice", "campaignId": ids["alice_first_c"]},
        sub=PARENT_SUB,
    )
    root_exact = _soup(r_exact).select_one("#kw-campaign-reports-hub")
    assert root_exact is not None and not root_exact.has_attr("data-kw-replace-url")
    assert _soup(r_exact).select_one("kw-report-viewer") is not None

    # Strict non-enumeration cases in scout mode.
    for q in (
        {"mode": "scout", "profileId": "p-noaccess"},
        {"mode": "scout", "profileId": "p-foreign"},
        {"mode": "scout", "profileId": "p-bob", "campaignId": ids["zoe_c"]},
        {"mode": "scout", "profileId": "p-alice", "campaignId": ids["zoe_c"]},
        {"mode": "scout", "campaignId": ids["zoe_c"]},
        {"mode": "scout", "profileId": "p-alice", "campaignId": "c-missing"},
    ):
        r_bad = _get("/api/ui/datasets/campaign-reports", query=q, sub=PARENT_SUB)
        assert r_bad["statusCode"] == 404, q
        assert _soup(r_bad).select_one("#kw-campaign-reports-not-found") is not None


def test_campaign_reports_hub_scout_zero_campaign_auto_and_zero_profiles() -> None:
    # Zero units, zero accessible profiles -> canonical /campaign-reports/scout and quiet note.
    r_none = _get("/api/ui/datasets/campaign-reports", sub=PARENT_SUB)
    soup_none = _soup(r_none)
    root_none = soup_none.select_one("#kw-campaign-reports-hub")
    assert root_none is not None and root_none.get("data-mode") == "scout"
    assert root_none.get("data-kw-replace-url") == "/campaign-reports/scout"
    assert soup_none.select_one("kw-report-viewer") is None
    assert soup_none.select_one("p.kw-report-empty-note") is not None
    assert soup_none.select("select#report-profile-select option") == []
    assert soup_none.select_one('[data-testid="report-mode-tab-scout"]').get("data-nav") == "/campaign-reports/scout"
    _assert_clean_urls(soup_none)

    # Zero units, first profile has zero campaigns, mode omitted -> canonical /campaign-reports/scout.
    _put_profile("PROFILE#p-solo-nocamp", PARENT_ACCOUNT, "Solo")
    r_solo = _get("/api/ui/datasets/campaign-reports", sub=PARENT_SUB)
    root_solo = _soup(r_solo).select_one("#kw-campaign-reports-hub")
    assert root_solo is not None and root_solo.get("data-mode") == "scout"
    assert root_solo.get("data-kw-replace-url") == "/campaign-reports/scout"
    assert _soup(r_solo).select_one("kw-report-viewer") is None


def test_campaign_reports_hub_error_handling_and_fallback_hrefs(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_busy(_req: Any, _caller: str) -> Any:
        raise AppError(ErrorCode.RESOURCE_BUSY, "busy")

    with monkeypatch.context() as mp:
        mp.setattr(ui_datasets, "_campaign_reports_hub_inner", _raise_busy)
        # Non-NOT_FOUND AppError propagates out of _campaign_reports_hub and maps to 503 via router.
        assert _get("/api/ui/datasets/campaign-reports")["statusCode"] == 503

    # Smart default prefers unit mode when caller administers >= 1 unit even if scout profiles exist.
    _seed_unit_and_event()
    _put_profile("PROFILE#p-parent-owned", ADMIN_ACCOUNT, "Parent Scout")
    r_pref = _get("/api/ui/datasets/campaign-reports")
    root_pref = _soup(r_pref).select_one("#kw-campaign-reports-hub")
    assert root_pref is not None and root_pref.get("data-mode") == "unit"


def test_hub_helper_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ui_datasets._opt_str(None) == "" and ui_datasets._opt_str(123) == "" and ui_datasets._opt_str(" x ") == "x"
    assert ui_datasets._uc_id_from_row({"unitCampaignId": "uc-1"}) == "UC#uc-1"
    assert ui_datasets._uc_id_from_row({"sk": "UC#uc-2"}) == "UC#uc-2"
    assert ui_datasets._uc_id_from_row({"sk": "CAMPAIGN#x"}) == ""
    assert ui_datasets._is_unit_uc_row({}, "UNIT#u1") is True
    assert ui_datasets._is_unit_uc_row({"unitId": "u1"}, "UNIT#u1") is True
    assert ui_datasets._is_unit_uc_row({"unitId": "UNIT#u2"}, "UNIT#u1") is False

    assert ui_datasets._share_access_level({"permissions": ["WRITE"]}) == "WRITE"
    assert ui_datasets._share_access_level({"permissions": ["read"]}) == "READ"
    assert ui_datasets._share_access_level({"permissions": ["ADMIN"]}) == ""
    assert ui_datasets._share_access_level({"permissions": None}) == ""

    assert ui_datasets._shared_profile_entries(
        [
            {"permissions": ["ADMIN"], "ownerAccountId": "a", "profileId": "p"},
            {"permissions": ["READ"], "ownerAccountId": "", "profileId": "p"},
            {"permissions": ["READ"], "ownerAccountId": "a", "profileId": ""},
            {"permissions": ["WRITE"], "ownerAccountId": "a", "profileId": "p"},
        ]
    ) == [("p", "WRITE", {"ownerAccountId": "a", "profileId": "p"})]
    assert ui_datasets._shared_profile_entries([]) == []

    # Precedence WRITE > READ upgrade path for the same profile in duplicate share entries.
    def _fake_query(table: Any, _kwargs: dict[str, Any]) -> list[dict[str, Any]]:
        if table is ui_datasets.tables.profiles:
            return []
        return [
            {"profileId": "PROFILE#dup", "ownerAccountId": "ACCOUNT#o", "permissions": ["READ"]},
            {"profileId": "PROFILE#dup", "ownerAccountId": "ACCOUNT#o", "permissions": ["WRITE"]},
        ]

    def _fake_batch(_tname: str, _keys: Any, on_item: Any, *, consistent_read: bool = True) -> None:
        assert consistent_read is True
        on_item({"profileId": "PROFILE#dup", "sellerName": "Dup"})

    with monkeypatch.context() as mp:
        mp.setattr(ui_datasets, "query_all_items", _fake_query)
        mp.setattr(ui_datasets, "batch_get_chunked", _fake_batch)
        merged = ui_datasets._accessible_profiles(ADMIN_ACCOUNT)
        assert merged == [{"profileId": "PROFILE#dup", "sellerName": "Dup", "permission": "WRITE"}]

        def _empty_batch(_tname: str, _keys: Any, _on: Any, *, consistent_read: bool = True) -> None:
            assert consistent_read is True

        mp.setattr(ui_datasets, "batch_get_chunked", _empty_batch)
        assert ui_datasets._accessible_profiles(ADMIN_ACCOUNT) == []

    # _unit_uc_options filters rows lacking valid uc_id via monkeypatched row query.
    with monkeypatch.context() as mp:
        mp.setattr(
            ui_datasets,
            "_query_unit_uc_rows",
            lambda _pk: [{"sk": "BAD#row"}, {"unitCampaignId": "UC#foreign", "unitId": "UNIT#other"}, {"sk": "UC#ok"}],
        )
        opts = ui_datasets._unit_uc_options("UNIT#u1")
        assert [o["unitCampaignId"] for o in opts] == ["UC#ok"]

    assert ui_datasets._unit_select_href("UNIT#u1", []) == "/campaign-reports/unit/u1"
    assert ui_datasets._profile_select_href("PROFILE#p1", []) == "/campaign-reports/scout/p1"
    assert ui_datasets._norm_query_id(None, lambda v: v) is None
    assert ui_datasets._norm_query_id("  ", lambda v: v) is None
    assert ui_datasets._unit_canonical_url(None, None) is None
    assert ui_datasets._scout_canonical_url(None, {"campaignId": "CAMPAIGN#c1"}) == "/campaign-reports/scout"


def test_unit_campaign_and_show_and_sell_report_ui_coverage() -> None:
    _seed_unit_and_event()
    uc_path = f"/api/ui/datasets/unit-campaigns/{quote(UC_PK, safe='')}/reports"
    resp_uc = _get(uc_path)
    assert resp_uc["statusCode"] == 200
    assert 'data-council-need-basis="PHYSICAL_STOCK"' in resp_uc["body"]

    _table("units").update_item(
        Key={"pk": UNIT_PK, "sk": "METADATA"},
        UpdateExpression="SET councilNeedBasis = :b",
        ExpressionAttributeValues={":b": "AFTER_ASSIGNMENTS"},
    )
    resp_bare = _get(f"/api/ui/datasets/unit-campaigns/{UC_PK.removeprefix('UC#')}/reports")
    assert resp_bare["statusCode"] == 200
    assert 'data-council-need-basis="AFTER_ASSIGNMENTS"' in resp_bare["body"]
    assert ui_datasets._council_basis({}) == "PHYSICAL_STOCK"
    assert ui_datasets._council_basis({"councilNeedBasis": ""}) == "PHYSICAL_STOCK"

    resp_ev = _get(f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report")
    assert resp_ev["statusCode"] == 200
    assert 'data-mode="show-and-sell"' in resp_ev["body"]
    assert 'data-finalization-version=""' in resp_ev["body"]
    soup = BeautifulSoup(resp_ev["body"], "html.parser")
    for el in soup.select("[data-nav]"):
        nav = el.get("data-nav") or ""
        assert "#" not in nav and "%23" not in nav and "UNIT#" not in nav and "EVENT#" not in nav
    assert soup.select_one("[data-nav='/units/u-ui-ds-1']") is not None
    assert soup.select_one("[data-nav='/units/u-ui-ds-1/campaigns/uc-ui-ds-1/show-sells']") is not None
    header = soup.select_one("#kw-ss-shell-header")
    assert header is not None
    assert "Scheduled" in header.get_text(" ", strip=True)
    assert "SCHEDULED" not in header.get_text(" ", strip=True)
    assert "America/Denver" in header.get_text(" ", strip=True)
    assert "Split: EQUAL" not in header.get_text(" ", strip=True)

    resp_v2 = _get(f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report", query={"version": "2"})
    assert resp_v2["statusCode"] == 200 and 'data-finalization-version="2"' in resp_v2["body"]
    for bad_ver in ("0", "-1", "abc", "2.5"):
        resp_bad = _get(
            f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report", query={"version": bad_ver}
        )
        assert resp_bad["statusCode"] == 200 and 'data-finalization-version=""' in resp_bad["body"]

    mismatch = _get(
        f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report",
        query={"unitId": "u-other"},
    )
    assert mismatch["statusCode"] == 404
    mismatch_uc = _get(
        f"/api/ui/datasets/show-and-sells/{EID.removeprefix('EVENT#')}/report",
        query={"unitCampaignId": "uc-other"},
    )
    assert mismatch_uc["statusCode"] == 404

    stranger = _get(uc_path, sub="someone-else")
    assert stranger["statusCode"] == 404


def test_campaign_report_template_has_no_inline_styles_or_unsafe_filters() -> None:
    for path in (
        "show_and_sell/hub.html",
        "show_and_sell/hub_detail.html",
        "datasets/campaign_reports.html",
    ):
        raw = Path(f"src/templates/{path}").read_text(encoding="utf-8")
        assert 'style="' not in raw and "| safe" not in raw and "{% autoescape" not in raw
        assert "kw-callout--info" not in raw and 'role="alert"' not in raw

    html = render_template("show_and_sell/hub.html", include_past=True, events=[])
    assert "Show &amp; Sells" in html
