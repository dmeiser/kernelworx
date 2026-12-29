# cspell:ignore Arvada crossorigin kw Littleton referrerpolicy worktrees
import base64
import json
import os
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import boto3
import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.pages.units_page import UnitsPage

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_QR_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "payment_qr.png"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_AXE_TAGS = ["wcag2a", "wcag2aa", "wcag2aaa", "wcag21a", "wcag21aa", "wcag21aaa"]


def _seg(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def _browser_id_token(page: Page) -> str:
    token = page.evaluate(
        """() => {
            const keys = Object.keys(window.localStorage);
            const lastAuthKey = keys.find(k => k.endsWith('.LastAuthUser'));
            if (!lastAuthKey) return '';
            const prefix = lastAuthKey.slice(0, -'.LastAuthUser'.length);
            const username = window.localStorage.getItem(lastAuthKey);
            return window.localStorage.getItem(`${prefix}.${username}.idToken`) || '';
        }"""
    )
    assert isinstance(token, str) and token, "Missing Cognito idToken in browser localStorage"
    return token


def _browser_account_id(page: Page) -> str:
    payload_b64 = _browser_id_token(page).split(".")[1]
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    claims = json.loads(base64.urlsafe_b64decode(padded))
    sub = str(claims["sub"])
    return sub if sub.startswith("ACCOUNT#") else f"ACCOUNT#{sub}"


def _browser_api_fetch(
    page: Page,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    token = _browser_id_token(page)
    result = page.evaluate(
        """async ({ method, path, body, token }) => {
            const headers = {
                Authorization: `Bearer ${token}`,
                'X-Requested-With': 'fetch',
            };
            const init = { method, headers };
            if (body !== null) {
                headers['Content-Type'] = 'application/json';
                init.body = JSON.stringify(body);
            }
            const res = await fetch(path, init);
            const text = await res.text();
            let parsed = text;
            try {
                parsed = JSON.parse(text);
            } catch {
                // Return raw text for non-JSON responses.
            }
            return { status: res.status, body: parsed };
        }""",
        {"method": method, "path": path, "body": body, "token": token},
    )
    return int(result["status"]), result["body"]


def _assert_qr_img_loaded(page: Page, img: Locator) -> None:
    expect(img).to_be_visible(timeout=15_000)
    expect(img).to_have_attribute("referrerpolicy", "no-referrer")
    expect(img).to_have_attribute("crossorigin", "anonymous")
    UnitsPage(page).wait_for_image_loaded(img, timeout=15_000)


def _is_loopback_endpoint(url: str) -> bool:
    if not url:
        return False
    candidate = url if "://" in url else f"http://{url}"
    return (urllib.parse.urlparse(candidate).hostname or "").lower() in _LOOPBACK_HOSTS


def _ddb_table(logical_name: str) -> Any:
    dashed = logical_name.replace("_", "-")
    table_name = os.getenv(f"{logical_name.upper()}_TABLE_NAME", "").strip()
    if not table_name:
        catalogs = os.getenv("CATALOGS_TABLE_NAME", "").strip()
        table_name = (
            catalogs.replace("-catalogs-", f"-{dashed}-", 1)
            if "-catalogs-" in catalogs
            else f"kernelworx-{dashed}-ue1-floci"
        )
    region = os.getenv("AWS_REGION") or os.getenv("TEST_REGION") or "us-east-1"
    endpoint = os.getenv("AWS_ENDPOINT_URL", "").strip()
    kwargs: dict[str, str] = {"region_name": region}
    if _is_loopback_endpoint(endpoint):
        kwargs.update(endpoint_url=endpoint, aws_access_key_id="test", aws_secret_access_key="test")
    return boto3.resource("dynamodb", **kwargs).Table(table_name)


def _load_axe_source() -> str:
    candidates = [_REPO_ROOT / "frontend" / "node_modules" / "axe-core" / "axe.min.js"]
    candidates.extend(sorted(_REPO_ROOT.parent.glob("*/frontend/node_modules/axe-core/axe.min.js")))
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    raise AssertionError("axe-core/axe.min.js not found in repo or sibling worktrees")


def _run_axe_aaa(page: Page, selector: str | None = None) -> list[dict[str, Any]]:
    axe_source = _load_axe_source()
    # Evaluate directly instead of injecting a script tag because index.html enforces script-src 'self'.
    page.evaluate(axe_source)
    result = page.evaluate(
        """async ({ tags, selector }) => {
            const root = selector ? document.querySelector(selector) : document;
            if (!root) {
                throw new Error(`Axe target selector not found: ${selector}`);
            }
            const report = await window.axe.run(root, {
                runOnly: { type: 'tag', values: tags },
            });
            return report.violations.map((v) => ({
                id: v.id,
                impact: v.impact,
                help: v.help,
                nodes: v.nodes.slice(0, 5).map((n) => ({
                    target: n.target,
                    failureSummary: n.failureSummary,
                })),
            }));
        }""",
        {"tags": _AXE_TAGS, "selector": selector},
    )
    return list(result)


def _create_profile(page: Page, seller_name: str) -> dict[str, Any]:
    status, body = _browser_api_fetch(page, "POST", "/api/v1/profiles", {"sellerName": seller_name})
    assert status == 201, f"Profile creation failed ({status}): {body}"
    return dict(body)


def _assert_unit_campaign_shell_loaded(page: Page) -> None:
    expect(page.locator("#kw-uc-shell-header")).to_be_visible(timeout=15_000)
    tablist = page.locator('[role="tablist"][aria-label="Unit campaign tabs"]')
    expect(tablist).to_be_visible(timeout=15_000)
    expect(tablist.get_by_role("tab", name="Overview", exact=True)).to_have_attribute("aria-selected", "true")
    panel = page.locator("#kw-uc-tab-panel")
    expect(panel).to_be_visible(timeout=15_000)
    expect(panel.locator('[data-testid="unit-campaign-join-code"]')).to_be_visible(timeout=15_000)
    UnitsPage(page).wait_for_settled()


def _assert_shared_payment_methods(page: Page, section: Locator) -> None:
    for built_in in ("Cash (Built-in)", "Check (Built-in)", "Other (Built-in)"):
        expect(section.get_by_text(built_in, exact=True)).to_be_visible(timeout=15_000)

    venmo_row = section.get_by_role("row").filter(has=page.get_by_role("cell", name="Venmo", exact=True))
    expect(venmo_row).to_be_visible(timeout=15_000)
    _assert_qr_img_loaded(page, venmo_row.get_by_alt_text("QR code for Venmo"))

    zelle_row = section.get_by_role("row").filter(has=page.get_by_role("cell", name="Zelle", exact=True))
    expect(zelle_row).to_be_visible(timeout=15_000)
    expect(zelle_row.get_by_text("None", exact=True)).to_be_visible(timeout=10_000)
    expect(zelle_row.locator("img")).to_have_count(0)


@pytest.mark.smoke
def test_ss_sm_01_units_invites_duplicates_and_admin_guards(
    contributor_page: Page,
    smoke_page: Page,
    owner_page: Page,
) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Denver-{run}"
    alex_email = os.environ["TEST_CONTRIBUTOR_EMAIL"]
    casey_email = os.environ["TEST_SMOKE_EMAIL"]
    alex_account_id = _browser_account_id(contributor_page)

    alex = UnitsPage(contributor_page)
    alex.goto_units()
    alex.submit_create_unit("Pack", 3149, city, "CO")
    pack_3149_id = alex.open_unit_card(f"{city}, CO")
    invite_code = alex.create_admin_invite(14)
    assert len(invite_code) == 16

    casey = UnitsPage(smoke_page)
    alert = casey.accept_unit_invite(invite_code)
    expect(alert).to_contain_text("Pack 3149")
    alert.get_by_role("link", name="Open Unit", exact=True).click()
    expect(smoke_page.locator("#kw-unit-detail-root")).to_be_visible(timeout=15_000)
    casey.wait_for_settled()
    expect(casey.admin_row(alex_email)).to_be_visible(timeout=15_000)
    expect(casey.admin_row(casey_email)).to_be_visible(timeout=15_000)

    alex.goto_units()
    dup_alert = alex.submit_create_unit("Pack", 3149, city, "CO", expect_duplicate=True)
    assert dup_alert is not None
    expect(dup_alert).to_contain_text("A similar Unit already exists")
    alex.confirm_duplicate_unit_creation()
    dup_ids = alex.get_unit_ids(f"{city}, CO")
    assert len(dup_ids) == 2 and len(set(dup_ids)) == 2 and pack_3149_id in dup_ids

    denver_city = f"Denver {run}"
    boulder_city = f"Boulder {run}"
    alex.submit_create_unit("Pack", 149, denver_city, "CO")
    alex.submit_create_unit("Pack", 149, boulder_city, "CO")
    expect(alex.unit_cards(f"{denver_city}, CO")).to_have_count(1)
    expect(alex.unit_cards(f"{boulder_city}, CO")).to_have_count(1)

    troop_city = f"Lakewood-{run}"
    alex.submit_create_unit("Troop", 7150, troop_city, "CO")
    troop_id = alex.open_unit_card(f"{troop_city}, CO")
    alex_row = alex.admin_row(alex_email)
    expect(alex_row).to_contain_text("You")
    expect(alex_row.get_by_role("button")).to_have_count(0)
    del_status, del_body = _browser_api_fetch(
        contributor_page,
        "DELETE",
        f"/api/v1/units/{_seg(troop_id)}/admins/{_seg(alex_account_id)}",
    )
    assert del_status == 409, f"Expected 409 SOLE_UNIT_ADMIN, got {del_status}: {del_body}"
    assert del_body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"

    owner = UnitsPage(owner_page)
    owner.goto_unit(pack_3149_id, expect_loaded=False)
    owner_alert = owner_page.locator('#kw-main-content [role="alert"]')
    expect(owner_alert).to_be_visible(timeout=15_000)
    assert "not found" in owner_alert.inner_text().lower()
    expect(owner_page.locator("#kw-unit-detail-root")).to_have_count(0)
    expect(owner_page.get_by_text("Unit Settings", exact=True)).to_have_count(0)
    get_status, get_body = _browser_api_fetch(owner_page, "GET", f"/api/v1/units/{_seg(pack_3149_id)}")
    assert get_status == 404, f"Expected 404 for global admin without grant, got {get_status}: {get_body}"


@pytest.mark.smoke
def test_ss_sm_02_unit_campaign_join_roster_and_removal(
    contributor_page: Page,
    smoke_page: Page,
    owner_page: Page,
    ensure_managed_catalog: None,
) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Aurora-{run}"
    alex = UnitsPage(contributor_page)
    alex.goto_units()
    alex.submit_create_unit("Pack", 3149, city, "CO")
    unit_id = alex.open_unit_card(f"{city}, CO")
    uc_id = alex.create_unit_campaign("Fall 2026", 2026)
    alex.open_unit_campaign("Fall 2026", 2026)
    join_code = alex.get_join_code()
    assert len(join_code) == 8

    uc_status, uc_body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}",
    )
    assert uc_status == 200, uc_body
    catalog_id = str(uc_body["catalogId"])

    avery = _create_profile(contributor_page, f"Avery-{run}")
    blake = _create_profile(contributor_page, f"Blake-{run}")
    charlie = _create_profile(smoke_page, f"Charlie-{run}")
    devon = _create_profile(smoke_page, f"Devon-{run}")
    emery = _create_profile(owner_page, f"Emery-{run}")
    emery_camp_status, emery_camp_body = _browser_api_fetch(
        owner_page,
        "POST",
        "/api/v1/campaigns",
        {
            "profileId": emery["profileId"],
            "catalogId": catalog_id,
            "campaignName": "Fall 2026",
            "campaignYear": 2026,
            "unitType": "Pack",
            "unitNumber": 3149,
            "city": city,
            "state": "CO",
        },
    )
    assert emery_camp_status == 201, emery_camp_body

    alex.join_scout(join_code, profile_id=str(avery["profileId"]))
    alex.join_scout(join_code, profile_id=str(blake["profileId"]))
    casey = UnitsPage(smoke_page)
    casey.join_scout(join_code, profile_id=str(charlie["profileId"]))
    casey.join_scout(join_code, profile_id=str(devon["profileId"]))

    alex.goto_unit_campaign(unit_id, uc_id)
    _assert_unit_campaign_shell_loaded(contributor_page)
    for scout in (avery, blake, charlie, devon):
        row = alex.roster_row(str(scout["sellerName"]))
        expect(row).to_be_visible(timeout=15_000)
        expect(row.get_by_text("ACTIVE", exact=True)).to_be_visible(timeout=10_000)
    expect(alex.roster_row(str(emery["sellerName"]))).to_have_count(0)

    emery_uc_status, _ = _browser_api_fetch(
        owner_page,
        "GET",
        f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}",
    )
    assert emery_uc_status == 404
    memberships_status, memberships_body = _browser_api_fetch(owner_page, "GET", "/api/v1/units/memberships")
    assert memberships_status == 200, memberships_body
    assert all(m["profileId"] != emery["profileId"] for m in memberships_body["memberships"])

    roster_status, roster_body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}",
    )
    assert roster_status == 200, roster_body
    blake_member = next(m for m in roster_body["members"] if m["profileId"] == blake["profileId"])
    blake_campaign_id = str(blake_member["campaignId"])

    ledger = _ddb_table("unit_campaign_ledger")
    units = _ddb_table("units")
    signup_key = {"pk": uc_id, "sk": f"SIGNUP#{uuid.uuid4()}#{blake['profileId']}"}
    custody_key = {"pk": uc_id, "sk": f"CUSTODY#{blake['profileId']}#PROD#1"}
    signup_row = {**signup_key, "profileId": blake["profileId"], "amountCents": 1500}
    custody_row = {**custody_key, "profileId": blake["profileId"], "withScoutQty": 4}
    ledger.put_item(Item=signup_row)
    ledger.put_item(Item=custody_row)

    alex.remove_from_roster(str(blake["sellerName"]))

    guard_after_remove = units.get_item(
        Key={"pk": f"CAMPAIGN_JOIN#{blake_campaign_id}", "sk": "GUARD"},
        ConsistentRead=True,
    )["Item"]
    assert guard_after_remove["activeUnitCampaignId"] is None
    assert ledger.get_item(Key=signup_key, ConsistentRead=True)["Item"] == signup_row
    assert ledger.get_item(Key=custody_key, ConsistentRead=True)["Item"] == custody_row

    alex.join_scout(join_code, profile_id=str(blake["profileId"]))
    rejoin_status, rejoin_body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}",
    )
    assert rejoin_status == 200, rejoin_body
    rejoined = next(m for m in rejoin_body["members"] if m["profileId"] == blake["profileId"])
    assert rejoined["status"] == "ACTIVE"
    assert rejoined["campaignId"] == blake_campaign_id
    guard_after_rejoin = units.get_item(
        Key={"pk": f"CAMPAIGN_JOIN#{blake_campaign_id}", "sk": "GUARD"},
        ConsistentRead=True,
    )["Item"]
    assert guard_after_rejoin["activeUnitCampaignId"] == uc_id


@pytest.mark.smoke
def test_ss_sm_03_shared_unit_payment_methods_and_qr(
    contributor_page: Page,
    ensure_managed_catalog: None,
) -> None:
    assert _QR_FIXTURE_PATH.is_file(), f"Missing QR fixture: {_QR_FIXTURE_PATH}"
    run = uuid.uuid4().hex[:6]
    city = f"Arvada-{run}"
    alex = UnitsPage(contributor_page)
    alex.goto_units()
    alex.submit_create_unit("Pack", 3149, city, "CO")
    unit_id = alex.open_unit_card(f"{city}, CO")

    pm_section = alex.payment_methods_section()
    for built_in in ("Cash (Built-in)", "Check (Built-in)", "Other (Built-in)"):
        expect(pm_section.get_by_text(built_in, exact=True)).to_be_visible(timeout=15_000)

    alex.add_payment_method("Venmo")
    alex.upload_payment_method_qr("Venmo", _QR_FIXTURE_PATH)
    _assert_qr_img_loaded(contributor_page, alex.payment_method_row("Venmo").get_by_alt_text("QR code for Venmo"))

    alex.add_payment_method("Zelle")
    zelle_row = alex.payment_method_row("Zelle")
    expect(zelle_row.get_by_text("None", exact=True)).to_be_visible(timeout=10_000)
    expect(zelle_row.locator("img")).to_have_count(0)

    dup_alert = alex.add_payment_method("venmo", expect_error=True)
    assert dup_alert is not None
    expect(dup_alert).to_be_visible(timeout=10_000)

    fall_uc_id = alex.create_unit_campaign("Fall 2026", 2026)
    spring_uc_id = alex.create_unit_campaign("Spring 2027", 2027)
    for uc_id in (fall_uc_id, spring_uc_id):
        alex.goto_unit_campaign(unit_id, uc_id)
        _assert_unit_campaign_shell_loaded(contributor_page)
        _assert_shared_payment_methods(contributor_page, alex.campaign_payment_methods_section())

    uc_post_suffix = f"/api/ui/units/{_seg(unit_id)}/campaigns/{_seg(spring_uc_id)}"
    panel = contributor_page.locator("#kw-uc-tab-panel")
    header = contributor_page.locator("#kw-uc-shell-header")
    panel.locator("#kw-uc-edit-name").fill("Spring 2027 Renamed")
    with contributor_page.expect_response(
        lambda r: r.request.method == "POST" and uc_post_suffix in r.url and r.status != 401,
        timeout=15_000,
    ) as rename_resp:
        panel.get_by_role("button", name="Save Campaign", exact=True).click()
    assert rename_resp.value.status == 200
    expect(header.get_by_role("heading", name="Spring 2027 Renamed (2027)", exact=True)).to_be_visible(timeout=15_000)
    expect(header.locator('.kw-breadcrumbs__current[aria-current="page"]')).to_contain_text(
        "Spring 2027 Renamed",
        timeout=15_000,
    )
    expect(panel.locator('[data-testid="unit-campaign-join-code"]')).to_be_visible(timeout=15_000)
    alex.wait_for_settled()

    with contributor_page.expect_response(
        lambda r: r.request.method == "POST" and uc_post_suffix in r.url and r.status != 401,
        timeout=15_000,
    ) as deactivate_resp:
        panel.get_by_role("button", name="Deactivate Campaign", exact=True).click()
    assert deactivate_resp.value.status == 200
    expect(header.get_by_text("Inactive", exact=True)).to_be_visible(timeout=15_000)
    expect(panel.get_by_role("button", name="Reactivate Campaign", exact=True)).to_be_visible(timeout=15_000)
    alex.wait_for_settled()

    with contributor_page.expect_response(
        lambda r: r.request.method == "POST" and uc_post_suffix in r.url and r.status != 401,
        timeout=15_000,
    ) as reactivate_resp:
        panel.get_by_role("button", name="Reactivate Campaign", exact=True).click()
    assert reactivate_resp.value.status == 200
    expect(header.get_by_text("Active", exact=True)).to_be_visible(timeout=15_000)
    expect(panel.get_by_role("button", name="Deactivate Campaign", exact=True)).to_be_visible(timeout=15_000)
    alex.wait_for_settled()


@pytest.mark.smoke
def test_units_wcag_aaa_accessibility(
    contributor_page: Page,
    smoke_page: Page,
    owner_page: Page,
    ensure_managed_catalog: None,
) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Littleton-{run}"
    alex = UnitsPage(contributor_page)
    alex.goto_units()
    alex.submit_create_unit("Pack", 3149, city, "CO")
    unit_id = alex.open_unit_card(f"{city}, CO")
    invite_code = alex.create_admin_invite(14)
    alex.add_payment_method("Venmo")
    uc_id = alex.create_unit_campaign("Fall 2026", 2026)
    alex.open_unit_campaign("Fall 2026", 2026)
    join_code = alex.get_join_code()
    scout = _create_profile(contributor_page, f"Jordan-{run}")
    scout_name = str(scout["sellerName"])
    alex.join_scout(join_code, profile_id=str(scout["profileId"]))

    failures: dict[str, list[dict[str, Any]]] = {}

    def _audit(label: str, target_page: Page, selector: str | None = None) -> None:
        violations = _run_axe_aaa(target_page, selector=selector)
        if violations:
            failures[label] = violations

    owner = UnitsPage(owner_page)
    owner.goto_units()
    expect(owner_page.get_by_text("No Units Yet", exact=True)).to_be_visible(timeout=15_000)
    expect(owner.unit_cards()).to_have_count(0)
    _audit("/units (empty state)", owner_page)

    alex.goto_units()
    _audit("/units", contributor_page)

    dup_alert = alex.submit_create_unit("Pack", 3149, city, "CO", expect_duplicate=True)
    assert dup_alert is not None
    expect(dup_alert).to_contain_text("A similar Unit already exists")
    expect(alex.duplicate_confirm_button()).to_be_visible(timeout=10_000)
    _audit("/units (duplicate warning modal)", contributor_page)
    alex.close_create_unit_dialog()

    alex.goto_unit(unit_id)
    _audit(f"/units/{unit_id}", contributor_page)

    alex.payment_method_row("Venmo").get_by_role("button", name="Upload QR", exact=True).click()
    qr_dialog = contributor_page.locator('dialog[id^="kw-unit-qr-dialog-"][open]')
    expect(qr_dialog).to_be_visible(timeout=10_000)
    expect(qr_dialog.get_by_role("heading", name="Upload QR Code for Venmo", exact=True)).to_be_visible(timeout=10_000)
    alex.wait_for_settled()
    _audit(f"/units/{unit_id} (QR upload modal)", contributor_page)
    qr_dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(qr_dialog).to_be_hidden(timeout=10_000)
    alex.wait_for_settled()

    alex.goto_unit_campaign(unit_id, uc_id)
    _assert_unit_campaign_shell_loaded(contributor_page)
    expect(alex.roster_row(scout_name)).to_be_visible(timeout=15_000)
    _audit(f"/units/{unit_id}/campaigns/{uc_id}", contributor_page)

    alex.goto_join()
    alex.lookup_join_code(join_code)
    expect(alex.memberships_section().get_by_role("cell", name=scout_name, exact=True)).to_be_visible(timeout=15_000)
    _audit("/join", contributor_page)

    casey = UnitsPage(smoke_page)
    redeem_alert = casey.accept_unit_invite(invite_code)
    expect(redeem_alert).to_contain_text("Pack 3149")
    expect(redeem_alert.get_by_role("link", name="Open Unit", exact=True)).to_be_visible(timeout=15_000)
    # Scope to the redeem_success fragment because /accept-invite keeps frozen Phase 0 shell styles.
    _audit("/accept-invite (redeem success)", smoke_page, selector="#kw-accept-invite-result")

    assert not failures, f"WCAG AAA axe violations detected: {json.dumps(failures, indent=2)}"
