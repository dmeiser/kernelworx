# cspell:ignore Arvada Broomfield crossorigin kw Littleton navs referrerpolicy worktrees
import json
import os
import re
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.floci_helpers import (
    browser_account_id as _browser_account_id,
)
from tests.e2e.floci_helpers import (
    browser_api_fetch as _browser_api_fetch,
)
from tests.e2e.floci_helpers import (
    ddb_table as _ddb_table,
)
from tests.e2e.floci_helpers import (
    run_axe_aaa as _run_axe_aaa,
)
from tests.e2e.floci_helpers import (
    seg as _seg,
)
from tests.e2e.pages.units_page import UnitsPage, assert_clean_page_url
from tests.e2e.ui_geometry import assert_buttons_have_spacing, assert_dialog_padding_clean

_QR_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "payment_qr.png"
_SOLE_ADMIN_CAPTION = (
    "You are the only unit admin, so access cannot be removed. Create an invite so another admin can take over first."
)


def _bare_id(value: Any) -> str:
    text = str(value)
    return text.split("#", 1)[1] if "#" in text else text


def _base_url() -> str:
    return os.environ.get("E2E_BASE_URL", "https://localhost:5173").rstrip("/")


def _assert_clean_url(page: Page, expected_path: str | None = None) -> None:
    assert_clean_page_url(page, expected_path)
    lowered = page.url.lower()
    for banned in ("?tab=", "?mode=", "?code=", "unit%23", "uc%23", "campaign%23", "profile%23", "account%23"):
        assert banned not in lowered, f"Forbidden URL token {banned!r} in {page.url!r}"


def _assert_qr_img_loaded(page: Page, img: Locator) -> None:
    expect(img).to_be_visible(timeout=15_000)
    expect(img).to_have_attribute("referrerpolicy", "no-referrer")
    expect(img).to_have_attribute("crossorigin", "anonymous")
    UnitsPage(page).wait_for_image_loaded(img, timeout=15_000)


def _create_profile(page: Page, seller_name: str) -> dict[str, Any]:
    status, body = _browser_api_fetch(page, "POST", "/api/v1/profiles", {"sellerName": seller_name})
    assert status == 201, f"Profile creation failed ({status}): {body}"
    return dict(body)


def _assert_unit_campaign_shell_loaded(page: Page) -> None:
    expect(page.locator("#kw-uc-shell-header")).to_be_visible(timeout=15_000)
    tablist = page.locator("#kw-uc-tablist")
    expect(tablist).to_be_visible(timeout=15_000)
    for tab_key in ("stock", "show-sells", "custody", "orders", "credits", "movements"):
        expect(page.locator(f"#kw-uc-tab-{tab_key}")).to_be_visible(timeout=10_000)
    expect(page.locator("#kw-uc-tab-stock")).to_have_attribute("aria-selected", "true")
    expect(page.locator('[data-testid="open-unit-campaign-reports-button"]')).to_be_visible(timeout=10_000)
    panel = page.locator("#kw-uc-tab-panel")
    expect(panel).to_be_visible(timeout=15_000)
    expect(panel.locator("#kw-stock-heading")).to_be_visible(timeout=15_000)
    UnitsPage(page).wait_for_settled()


def _assert_shared_payment_methods(page: Page, section: Locator) -> None:
    for built_in in ("Cash (Built-in)", "Check (Built-in)", "Other (Built-in)"):
        expect(section.get_by_text(built_in, exact=True)).to_be_visible(timeout=15_000)

    venmo_row = section.get_by_role("row").filter(has=page.get_by_role("cell", name="Venmo", exact=True))
    expect(venmo_row).to_be_visible(timeout=15_000)
    _assert_qr_img_loaded(page, venmo_row.get_by_alt_text("QR code for Venmo"))

    zelle_row = section.get_by_role("row").filter(has=page.get_by_role("cell", name="Zelle", exact=True))
    expect(zelle_row).to_be_visible(timeout=15_000)
    expect(zelle_row.get_by_text("Not uploaded", exact=True)).to_be_visible(timeout=10_000)
    expect(zelle_row.locator("img")).to_have_count(0)


def _assert_unit_detail_tab(page: Page, tab_key: str, expected_path: str) -> None:
    expect(page.locator("#kw-unit-detail-root")).to_be_visible(timeout=15_000)
    tab = page.locator(f"#kw-unit-tab-{tab_key}")
    expect(tab).to_have_attribute("aria-selected", "true", timeout=15_000)
    expect(page.locator('[role="tablist"][aria-label="Unit detail tabs"]')).to_be_visible(timeout=10_000)
    _assert_clean_url(page, expected_path)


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

    sidebar_navs = contributor_page.locator(".kw-nav-item[data-nav]").evaluate_all(
        "els => els.map(el => el.getAttribute('data-nav'))"
    )
    assert "/show-sells" in sidebar_navs and "/campaign-reports" in sidebar_navs
    assert "/join" not in sidebar_navs
    expect(contributor_page.locator('.kw-nav-item[data-nav="/show-sells"]')).to_contain_text("Show & Sells")
    expect(contributor_page.locator('.kw-nav-item[data-nav="/campaign-reports"]')).to_contain_text("Campaign Reports")
    expect(contributor_page.locator(".kw-nav-item", has_text="Unit Campaigns")).to_have_count(0)

    contributor_page.locator('.kw-nav-item[data-nav="/show-sells"]').click()
    contributor_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == "/show-sells", timeout=15_000)
    _assert_clean_url(contributor_page, "/show-sells")

    alex.goto_units()
    assert_buttons_have_spacing(contributor_page, "/units header actions")
    contributor_page.get_by_role("button", name="Create Unit", exact=True).first.click()
    create_dialog = contributor_page.locator("#kw-create-unit-dialog")
    expect(create_dialog).to_be_visible(timeout=10_000)
    assert_dialog_padding_clean(contributor_page, create_dialog, "Create Unit dialog")
    create_dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(create_dialog).to_be_hidden(timeout=10_000)
    alex.submit_create_unit("Pack", 3149, city, "CO")
    pack_3149_id = alex.open_unit_card(f"{city}, CO")
    assert "#" not in pack_3149_id

    for tab_key, tab_label in (
        ("settings", "Settings"),
        ("access", "Unit Admins & Invites"),
        ("payments", "Payment Methods"),
        ("campaigns", "Campaigns"),
    ):
        alex.goto_unit(pack_3149_id, tab=tab_key)
        assert tab_label == alex.page.locator(f"#kw-unit-tab-{tab_key}").inner_text().strip()
        _assert_unit_detail_tab(contributor_page, tab_key, f"/units/{pack_3149_id}/{tab_key}")

    alex.goto_unit(pack_3149_id, tab="settings")
    alex.open_unit_tab("access")
    _assert_clean_url(contributor_page)
    assert alex.invite_expiry_input().input_value() == "7"
    assert alex.invite_expiry_input().get_attribute("min") == "1"
    assert alex.invite_expiry_input().get_attribute("max") == "14"

    invite_code = alex.create_admin_invite()
    assert len(invite_code) == 16
    assert alex.invite_expiry_input().input_value() == "7"
    invite_row = alex.pending_invite_row(invite_code)
    copy_code = invite_row.get_by_role("button", name="Copy Code", exact=True)
    copy_link = invite_row.get_by_role("button", name="Copy Link", exact=True)
    expect(copy_code).to_be_visible()
    expect(copy_link).to_be_visible()
    assert copy_code.get_attribute("data-copy-value") == invite_code
    assert copy_link.get_attribute("data-copy-path") == f"/accept-invite/unit/{invite_code}"

    casey = UnitsPage(smoke_page)
    casey.goto_accept_invite("profile")
    tablist = smoke_page.locator('[role="tablist"][aria-label="Invite type"]')
    expect(tablist.get_by_role("tab")).to_have_count(3)
    casey.open_accept_invite_tab("unit")
    expect(smoke_page.get_by_label("Unit Admin Invite Code", exact=True)).to_be_visible()
    casey.goto_accept_invite("unit")

    result = casey.accept_unit_invite(invite_code)
    expect(result).to_contain_text("Successfully accepted! You are now a Unit Admin.")
    expect(result).to_contain_text("Pack 3149")
    open_link = result.get_by_role("link", name="Open Unit", exact=True)
    expect(open_link).to_be_visible()
    assert open_link.get_attribute("data-nav") == f"/units/{pack_3149_id}"
    target = result.get_attribute("data-auto-redirect")
    assert target == f"/units/{pack_3149_id}"
    smoke_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == target, timeout=15_000)
    casey.wait_for_settled()
    _assert_clean_url(smoke_page, f"/units/{pack_3149_id}")

    casey.goto_unit(pack_3149_id, tab="access")
    expect(casey.admin_row(alex_email)).to_be_visible(timeout=15_000)
    casey_row = casey.admin_row(casey_email)
    expect(casey_row).to_be_visible(timeout=15_000)
    expect(casey_row).to_contain_text("(You)")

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
    alex.goto_unit(troop_id, tab="access")
    alex_row = alex.admin_row(alex_email)
    expect(alex_row).to_contain_text("(You)")
    sole_revoke = alex_row.locator("button", has_text="Revoke")
    expect(sole_revoke).to_be_disabled()
    expect(
        contributor_page.locator('section[aria-labelledby="kw-unit-admins-heading"]').get_by_text(
            _SOLE_ADMIN_CAPTION, exact=True
        )
    ).to_be_visible()
    del_status, del_body = _browser_api_fetch(
        contributor_page,
        "DELETE",
        f"/api/v1/units/{_seg(troop_id)}/admins/{_seg(alex_account_id)}",
    )
    assert del_status == 409, f"Expected 409 SOLE_UNIT_ADMIN, got {del_status}: {del_body}"
    assert del_body["error"]["details"]["subcode"] == "SOLE_UNIT_ADMIN"

    casey.goto_unit(pack_3149_id, tab="access")
    casey.revoke_admin(casey_email, expect_self_redirect=True)
    _assert_clean_url(smoke_page, "/units")
    revoked_status, _ = _browser_api_fetch(smoke_page, "GET", f"/api/v1/units/{_seg(pack_3149_id)}")
    assert revoked_status in (403, 404), f"Self-revoked user still has unit access ({revoked_status})"

    owner = UnitsPage(owner_page)
    owner.goto_unit(pack_3149_id, expect_loaded=False)
    expect(owner_page.get_by_role("heading", name="Unit Not Found", exact=True)).to_be_visible(timeout=15_000)
    expect(owner_page.get_by_role("button", name="Back to Units", exact=True)).to_be_visible(timeout=10_000)
    expect(owner_page.locator("#kw-unit-detail-root")).to_have_count(0)
    expect(owner_page.get_by_text("Unit Settings", exact=True)).to_have_count(0)
    _assert_clean_url(owner_page)
    get_status, get_body = _browser_api_fetch(owner_page, "GET", f"/api/v1/units/{_seg(pack_3149_id)}")
    assert get_status == 404, f"Expected 404 for non-member, got {get_status}: {get_body}"


@pytest.mark.smoke
def test_units_legacy_url_normalization_and_404_page(contributor_page: Page) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Legacy-{run}"
    alex = UnitsPage(contributor_page)
    alex.goto_units()
    alex.submit_create_unit("Pack", 4250, city, "CO")
    unit_id = alex.open_unit_card(f"{city}, CO")
    alex.goto_unit(unit_id, tab="campaigns")
    uc_id = alex.create_unit_campaign("Fall 2026", 2026)
    _, uc_body = _browser_api_fetch(contributor_page, "GET", f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}")
    join_code = str(uc_body["joinCode"])
    alex.goto_unit(unit_id, tab="access")
    invite_code = alex.create_admin_invite()

    base_url = _base_url()
    contributor_page.goto(f"{base_url}/units/UNIT%23{unit_id}?tab=access", wait_until="domcontentloaded")
    alex.wait_for_settled()
    _assert_unit_detail_tab(contributor_page, "access", f"/units/{unit_id}/access")
    expect(alex.invites_section()).to_be_visible(timeout=15_000)

    def push_legacy(path: str) -> None:
        contributor_page.evaluate(
            "(p) => { window.history.pushState(null, '', p); window.dispatchEvent(new PopStateEvent('popstate')); }",
            path,
        )

    push_legacy(f"/units/UNIT%23{unit_id}?tab=campaigns")
    expect(alex.campaigns_section()).to_be_visible(timeout=15_000)
    alex.wait_for_settled()
    _assert_clean_url(contributor_page, f"/units/{unit_id}/campaigns")

    push_legacy(f"/join?code={join_code}")
    expect(contributor_page.locator("#kw-join-preview-heading")).to_be_visible(timeout=15_000)
    alex.wait_for_settled()
    _assert_clean_url(contributor_page, f"/join/{join_code}")

    push_legacy(f"/accept-invite?mode=unit&code={invite_code}")
    expect(alex.page.locator("#kw-invite-code")).to_be_visible(timeout=15_000)
    expect(alex.page.locator("#kw-invite-code")).to_have_value(invite_code, timeout=10_000)
    alex.wait_for_settled()
    _assert_clean_url(contributor_page, f"/accept-invite/unit/{invite_code}")

    push_legacy("/accept-invite?mode=profile")
    expect(alex.page.locator("#kw-invite-code")).to_be_visible(timeout=15_000)
    alex.wait_for_settled()
    _assert_clean_url(contributor_page, "/accept-invite/profile")

    push_legacy("/join?code=ABCD1234")
    alex.wait_for_settled()
    _assert_clean_url(contributor_page, "/join/ABCD1234")

    missing_id = str(uuid.uuid4())
    alex.goto_unit(missing_id, expect_loaded=False)
    expect(contributor_page.get_by_role("heading", name="Unit Not Found", exact=True)).to_be_visible(timeout=15_000)
    back_btn = contributor_page.get_by_role("button", name="Back to Units", exact=True)
    expect(back_btn).to_be_visible(timeout=10_000)
    _assert_clean_url(contributor_page, f"/units/{missing_id}/settings")

    status, body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/ui/units/{_seg(missing_id)}/shell?tab=settings",
    )
    assert status == 404, f"Expected API 404 for missing unit shell, got {status}"
    assert isinstance(body, str) and "Unit Not Found" in body and "Back to Units" in body
    back_btn.click()
    alex.wait_for_settled()
    expect(alex.page.locator("#kw-units-page")).to_be_visible(timeout=15_000)
    _assert_clean_url(contributor_page, "/units")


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
    assert_buttons_have_spacing(contributor_page, "/units header actions")
    contributor_page.get_by_role("button", name="Create Unit", exact=True).first.click()
    create_dialog = contributor_page.locator("#kw-create-unit-dialog")
    expect(create_dialog).to_be_visible(timeout=10_000)
    assert_dialog_padding_clean(contributor_page, create_dialog, "Create Unit dialog")
    create_dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(create_dialog).to_be_hidden(timeout=10_000)
    alex.submit_create_unit("Pack", 3149, city, "CO")
    unit_id = alex.open_unit_card(f"{city}, CO")
    alex.goto_unit(unit_id, tab="campaigns")
    uc_id = alex.create_unit_campaign("Fall 2026", 2026)
    alex.open_unit_campaign("Fall 2026", 2026)
    _assert_clean_url(contributor_page, f"/units/{unit_id}/campaigns/{uc_id}")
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

    alex.goto_join()
    _assert_clean_url(alex.page, "/join")
    alex.lookup_join_code(join_code)
    expect(alex.page.locator("#kw-join-preview-heading")).to_contain_text("Fall 2026")
    expect(alex.page.locator('select[name="campaignId"]')).to_have_count(0)

    alex.join_scout(join_code, profile_id=str(avery["profileId"]))
    blake_success = alex.join_scout(join_code, profile_id=str(blake["profileId"]))
    expect(blake_success).to_contain_text("Successfully joined Fall 2026!")
    casey = UnitsPage(smoke_page)
    casey.join_scout(join_code, profile_id=str(charlie["profileId"]))
    casey.join_scout(join_code, profile_id=str(devon["profileId"]))

    dup_join_status, dup_join_body = _browser_api_fetch(
        contributor_page,
        "POST",
        "/api/v1/units/join",
        {"joinCode": join_code, "profileId": avery["profileId"]},
    )
    assert dup_join_status == 409, (
        f"Expected 409 ALREADY_MEMBER on duplicate join, got {dup_join_status}: {dup_join_body}"
    )

    alex.goto_unit_campaign(unit_id, uc_id)
    _assert_unit_campaign_shell_loaded(contributor_page)
    expect(alex.page.locator("#kw-uc-tab-we-owe")).to_have_count(0)
    reports_nav = alex.page.locator('[data-testid="open-unit-campaign-reports-button"]').get_attribute("data-nav")
    assert reports_nav == f"/campaign-reports/unit/{unit_id}/{uc_id}"
    _assert_clean_url(contributor_page, f"/units/{unit_id}/campaigns/{uc_id}")

    alex.goto_unit(unit_id, tab="campaigns")
    for scout in (avery, blake, charlie, devon):
        row = alex.campaign_roster_row("Fall 2026", 2026, str(scout["sellerName"]))
        expect(row).to_be_visible(timeout=15_000)
        expect(row.get_by_text("Active", exact=True)).to_be_visible(timeout=10_000)
    expect(alex.campaign_roster_row("Fall 2026", 2026, str(emery["sellerName"]))).to_have_count(0)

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
    blake_version = int(blake_member["version"])

    ledger = _ddb_table("unit_campaign_ledger")
    units = _ddb_table("units")
    uc_pk = f"UC#{_bare_id(uc_id)}"
    signup_key = {"pk": uc_pk, "sk": f"SIGNUP#{uuid.uuid4()}#{blake['profileId']}"}
    custody_key = {"pk": uc_pk, "sk": f"CUSTODY#{blake['profileId']}#PROD#1"}
    signup_row = {**signup_key, "profileId": blake["profileId"], "amountCents": 1500}
    custody_row = {**custody_key, "profileId": blake["profileId"], "withScoutQty": 4}
    ledger.put_item(Item=signup_row)
    ledger.put_item(Item=custody_row)

    alex.remove_from_campaign_roster("Fall 2026", 2026, str(blake["sellerName"]))

    guard_after_remove = units.get_item(
        Key={"pk": f"CAMPAIGN_JOIN#{blake_campaign_id}", "sk": "GUARD"},
        ConsistentRead=True,
    )["Item"]
    assert guard_after_remove["activeUnitCampaignId"] is None
    assert ledger.get_item(Key=signup_key, ConsistentRead=True)["Item"] == signup_row
    assert ledger.get_item(Key=custody_key, ConsistentRead=True)["Item"] == custody_row

    after_remove_status, after_remove_body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}",
    )
    assert after_remove_status == 200
    blake_after = next(m for m in after_remove_body["members"] if m["profileId"] == blake["profileId"])
    assert blake_after["status"] == "REMOVED"
    assert int(blake_after["version"]) > blake_version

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
    assert _bare_id(guard_after_rejoin["activeUnitCampaignId"]) == _bare_id(uc_id)

    alex.goto_unit(unit_id, tab="campaigns")
    alex.remove_from_campaign_roster("Fall 2026", 2026, str(devon["sellerName"]))
    _assert_clean_url(contributor_page, f"/units/{unit_id}/campaigns")

    devon_status, devon_body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}",
    )
    assert devon_status == 200
    devon_member = next(m for m in devon_body["members"] if m["profileId"] == devon["profileId"])
    assert devon_member["status"] == "REMOVED"

    dialog = alex.open_join_invite_dialog("Fall 2026", 2026)
    qr_host = dialog.locator("kw-join-qr")
    assert qr_host.get_attribute("data-join-path") == f"/join/{join_code}"
    qr_img = dialog.locator("kw-join-qr img.kw-join-qr__img")
    expect(qr_img).to_be_visible(timeout=10_000)
    expect(qr_img).to_have_attribute("width", "220")
    expect(qr_img).to_have_attribute("height", "220")
    expect(qr_img).to_have_attribute("alt", "Join invite QR code for Fall 2026")
    expect(qr_img).to_have_attribute("src", re.compile(r"^data:image/png;base64,"))
    box = qr_img.bounding_box()
    assert box is not None and round(box["width"], 1) == 220 and round(box["height"], 1) == 220, box

    origin = f"{urllib.parse.urlsplit(alex.page.url).scheme}://{urllib.parse.urlsplit(alex.page.url).netloc}"
    invite_url_el = dialog.locator('[data-testid="join-invite-url"]')
    expect(invite_url_el).to_have_text(f"{origin}/join/{join_code}", timeout=10_000)
    expect(dialog.get_by_role("button", name="Copy Code", exact=True)).to_be_visible()
    expect(dialog.get_by_role("button", name="Copy Link", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Close", exact=True).first.click()
    expect(dialog).to_be_hidden(timeout=10_000)


@pytest.mark.smoke
def test_units_three_mode_invites_and_one_click_latest_campaign(
    contributor_page: Page,
    smoke_page: Page,
    ensure_managed_catalog: None,
) -> None:
    run = uuid.uuid4().hex[:6]
    city = f"Broomfield-{run}"
    alex = UnitsPage(contributor_page)
    alex.goto_units()
    alex.submit_create_unit("Pack", 2710, city, "CO")
    unit_id = alex.open_unit_card(f"{city}, CO")
    alex.goto_unit(unit_id, tab="campaigns")
    uc_id = alex.create_unit_campaign("Fall 2026", 2026)
    alex.open_unit_campaign("Fall 2026", 2026)
    join_code = alex.get_join_code()
    _assert_clean_url(contributor_page, f"/units/{unit_id}/campaigns/{uc_id}")

    shared_profile = _create_profile(contributor_page, f"Shared-{run}")
    prof_invite_status, prof_invite = _browser_api_fetch(
        contributor_page,
        "POST",
        f"/api/v1/profiles/{_seg(shared_profile['profileId'])}/invites",
        {"permissions": ["READ", "WRITE"]},
    )
    assert prof_invite_status == 201, prof_invite
    profile_invite_code = str(prof_invite["inviteCode"])

    casey = UnitsPage(smoke_page)
    casey.goto_accept_invite()
    _assert_clean_url(smoke_page, "/accept-invite")
    profile_result = casey.accept_profile_invite(profile_invite_code)
    expect(profile_result).to_contain_text("Successfully accepted!")
    smoke_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == "/scouts", timeout=15_000)
    casey.wait_for_settled()
    _assert_clean_url(smoke_page, "/scouts")

    casey.goto_join()
    casey.lookup_join_code(join_code)
    expect(smoke_page.locator('select[name="campaignId"]')).to_have_count(0)
    casey.select_join_profile(seller_name=str(shared_profile["sellerName"]))
    expect(smoke_page.locator("#kw-join-profile-select option:checked")).to_contain_text("(Shared)")
    join_result = casey.submit_join_and_verify(
        profile_id=str(shared_profile["profileId"]),
        scope=smoke_page.locator("#kw-join-page"),
        expected_url_path="/join",
    )
    expect(join_result).to_contain_text("Successfully joined Fall 2026!")

    smoke_page.locator("#kw-join-page").get_by_role("link", name="View My Scouts", exact=True).click()
    expect(smoke_page.locator("#kw-scouts-page")).to_be_visible(timeout=15_000)
    smoke_page.wait_for_url(lambda u: urllib.parse.urlsplit(u).path == "/scouts", timeout=15_000)
    casey.wait_for_settled()
    _assert_clean_url(smoke_page, "/scouts")
    profile_card = smoke_page.locator(".kw-profile-card").filter(
        has=smoke_page.get_by_role("heading", name=str(shared_profile["sellerName"]), exact=True)
    )
    expect(profile_card).to_contain_text("Latest Campaign:")
    expect(profile_card).to_contain_text("Fall 2026")
    expect(profile_card).to_contain_text("2026")

    uc_status, uc_body = _browser_api_fetch(
        contributor_page,
        "GET",
        f"/api/v1/units/{_seg(unit_id)}/campaigns/{_seg(uc_id)}",
    )
    assert uc_status == 200
    member = next(m for m in uc_body["members"] if _bare_id(m["profileId"]) == _bare_id(shared_profile["profileId"]))
    profile_item = (
        _ddb_table("profiles")
        .get_item(
            Key={"ownerAccountId": shared_profile["ownerAccountId"], "profileId": shared_profile["profileId"]},
            ConsistentRead=True,
        )
        .get("Item", {})
    )
    assert _bare_id(profile_item.get("latestCampaignId", "")) == _bare_id(member["campaignId"])

    embedded_profile = _create_profile(smoke_page, f"Embedded-{run}")
    casey.goto_accept_invite("unit-campaign")
    slot = smoke_page.locator("#kw-accept-invite-join-slot")
    expect(slot.locator("#kw-join-code-input")).to_be_visible(timeout=15_000)
    casey.lookup_join_code(join_code, scope=slot)
    embedded_success = casey.submit_join_and_verify(
        profile_id=str(embedded_profile["profileId"]),
        scope=slot,
        expected_url_path="/accept-invite/unit-campaign",
    )
    expect(embedded_success).to_contain_text("Successfully joined Fall 2026!")

    casey.goto_accept_invite("unit-campaign", code=join_code)
    expect(slot.locator("#kw-join-preview-heading")).to_be_visible(timeout=15_000)
    _assert_clean_url(smoke_page, f"/accept-invite/unit-campaign/{join_code}")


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
    assert_buttons_have_spacing(contributor_page, "/units header actions")
    contributor_page.get_by_role("button", name="Create Unit", exact=True).first.click()
    create_dialog = contributor_page.locator("#kw-create-unit-dialog")
    expect(create_dialog).to_be_visible(timeout=10_000)
    assert_dialog_padding_clean(contributor_page, create_dialog, "Create Unit dialog")
    create_dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(create_dialog).to_be_hidden(timeout=10_000)
    alex.submit_create_unit("Pack", 3149, city, "CO")
    unit_id = alex.open_unit_card(f"{city}, CO")
    alex.goto_unit(unit_id, tab="payments")

    pm_section = alex.payment_methods_section()
    for built_in in ("Cash (Built-in)", "Check (Built-in)", "Other (Built-in)"):
        expect(pm_section.get_by_text(built_in, exact=True)).to_be_visible(timeout=15_000)

    alex.add_payment_method("Venmo")
    alex.upload_payment_method_qr("Venmo", _QR_FIXTURE_PATH)
    _assert_qr_img_loaded(contributor_page, alex.payment_method_row("Venmo").get_by_alt_text("QR code for Venmo"))

    alex.add_payment_method("Zelle")
    zelle_row = alex.payment_method_row("Zelle")
    expect(zelle_row.get_by_text("Not uploaded", exact=True)).to_be_visible(timeout=10_000)
    expect(zelle_row.locator("img")).to_have_count(0)

    dup_alert = alex.add_payment_method("venmo", expect_error=True)
    assert dup_alert is not None
    expect(dup_alert).to_be_visible(timeout=10_000)

    alex.goto_unit(unit_id, tab="campaigns")
    fall_uc_id = alex.create_unit_campaign("Fall 2026", 2026)
    spring_uc_id = alex.create_unit_campaign("Spring 2027", 2027)
    for uc_id in (fall_uc_id, spring_uc_id):
        alex.goto_unit_campaign(unit_id, uc_id)
        _assert_unit_campaign_shell_loaded(contributor_page)
        _assert_clean_url(contributor_page, f"/units/{unit_id}/campaigns/{uc_id}")

    alex.goto_unit(unit_id, tab="payments")
    _assert_shared_payment_methods(contributor_page, alex.payment_methods_section())

    alex.goto_unit(unit_id, tab="campaigns")
    spring_card = alex.unit_campaign_card("Spring 2027", 2027).first
    expect(spring_card).to_be_visible(timeout=15_000)
    bare_spring_uc = _bare_id(spring_uc_id)
    spring_card.get_by_role("button", name="Edit", exact=True).click()
    edit_dialog = contributor_page.locator(f"#kw-uc-edit-dialog-{bare_spring_uc}")
    expect(edit_dialog).to_be_visible(timeout=10_000)
    edit_dialog.get_by_label("Campaign Name", exact=True).fill("Spring 2027 Renamed")

    uc_post_suffix = f"/api/ui/units/{_seg(unit_id)}/campaigns/{_seg(spring_uc_id)}"
    with contributor_page.expect_response(
        lambda r: r.request.method == "POST" and uc_post_suffix in r.url and r.status != 401,
        timeout=15_000,
    ) as rename_resp:
        edit_dialog.get_by_role("button", name="Save Campaign", exact=True).click()
    assert rename_resp.value.status == 200
    expect(edit_dialog).to_be_hidden(timeout=15_000)
    renamed_card = alex.unit_campaign_card("Spring 2027 Renamed", 2027).first
    expect(renamed_card).to_be_visible(timeout=15_000)
    alex.wait_for_settled()

    with contributor_page.expect_response(
        lambda r: r.request.method == "POST" and uc_post_suffix in r.url and r.status != 401,
        timeout=15_000,
    ) as deactivate_resp:
        renamed_card.get_by_role("button", name="Deactivate", exact=True).click()
    assert deactivate_resp.value.status == 200
    expect(renamed_card.get_by_text("Inactive", exact=True)).to_be_visible(timeout=15_000)
    expect(renamed_card.get_by_role("button", name="Activate", exact=True)).to_be_visible(timeout=15_000)
    alex.wait_for_settled()

    alex.goto_unit_campaign(unit_id, spring_uc_id)
    header = contributor_page.locator("#kw-uc-shell-header")
    expect(header.get_by_text("Inactive", exact=True)).to_be_visible(timeout=15_000)
    _assert_clean_url(contributor_page, f"/units/{unit_id}/campaigns/{spring_uc_id}")

    alex.goto_unit(unit_id, tab="campaigns")
    with contributor_page.expect_response(
        lambda r: r.request.method == "POST" and uc_post_suffix in r.url and r.status != 401,
        timeout=15_000,
    ) as reactivate_resp:
        alex.unit_campaign_card("Spring 2027 Renamed", 2027).first.get_by_role(
            "button", name="Activate", exact=True
        ).click()
    assert reactivate_resp.value.status == 200
    expect(renamed_card.get_by_text("Active", exact=True)).to_be_visible(timeout=15_000)
    expect(renamed_card.get_by_role("button", name="Deactivate", exact=True)).to_be_visible(timeout=15_000)
    alex.wait_for_settled()

    alex.goto_unit_campaign(unit_id, spring_uc_id)
    expect(header.get_by_text("Active", exact=True)).to_be_visible(timeout=15_000)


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
    assert_buttons_have_spacing(contributor_page, "/units header actions")
    contributor_page.get_by_role("button", name="Create Unit", exact=True).first.click()
    create_dialog = contributor_page.locator("#kw-create-unit-dialog")
    expect(create_dialog).to_be_visible(timeout=10_000)
    assert_dialog_padding_clean(contributor_page, create_dialog, "Create Unit dialog")
    create_dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(create_dialog).to_be_hidden(timeout=10_000)
    alex.submit_create_unit("Pack", 3149, city, "CO")
    unit_id = alex.open_unit_card(f"{city}, CO")
    alex.goto_unit(unit_id, tab="access")
    invite_code = alex.create_admin_invite()
    alex.goto_unit(unit_id, tab="payments")
    alex.add_payment_method("Venmo")
    alex.goto_unit(unit_id, tab="campaigns")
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

    alex.goto_unit(unit_id, tab="settings")
    _audit(f"/units/{unit_id}/settings", contributor_page)

    alex.goto_unit(unit_id, tab="access")
    _audit(f"/units/{unit_id}/access", contributor_page)

    alex.goto_unit(unit_id, tab="payments")
    alex.payment_method_row("Venmo").get_by_role("button", name="Upload QR", exact=True).click()
    qr_dialog = contributor_page.locator('dialog[id^="kw-unit-qr-dialog-"][open]')
    expect(qr_dialog).to_be_visible(timeout=10_000)
    expect(qr_dialog.get_by_role("heading", name="Upload QR Code for Venmo", exact=True)).to_be_visible(timeout=10_000)
    alex.wait_for_settled()
    _audit(f"/units/{unit_id}/payments (QR upload modal)", contributor_page)
    qr_dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(qr_dialog).to_be_hidden(timeout=10_000)
    alex.wait_for_settled()

    alex.goto_unit(unit_id, tab="campaigns")
    join_dialog = alex.open_join_invite_dialog("Fall 2026", 2026)
    _audit(
        f"/units/{unit_id}/campaigns (join invite modal)",
        contributor_page,
        selector=f"#{join_dialog.get_attribute('id')}",
    )
    join_dialog.get_by_role("button", name="Close", exact=True).first.click()
    expect(join_dialog).to_be_hidden(timeout=10_000)
    alex.wait_for_settled()

    alex.goto_unit_campaign(unit_id, uc_id)
    _assert_unit_campaign_shell_loaded(contributor_page)
    expect(alex.page.locator("#kw-uc-tab-we-owe")).to_have_count(0)
    _audit(f"/units/{unit_id}/campaigns/{uc_id} (stock tab)", contributor_page)

    uc_invite_dialog = alex.open_uc_shell_join_invite_dialog()
    _audit(
        f"/units/{unit_id}/campaigns/{uc_id} (shell join invite modal)",
        contributor_page,
        selector=f"#{uc_invite_dialog.get_attribute('id')}",
    )
    uc_invite_dialog.get_by_role("button", name="Close", exact=True).first.click()
    expect(uc_invite_dialog).to_be_hidden(timeout=10_000)
    alex.wait_for_settled()

    alex.goto_unit(unit_id, tab="campaigns")
    expect(alex.campaign_roster_row("Fall 2026", 2026, scout_name)).to_be_visible(timeout=15_000)

    alex.goto_join()
    alex.lookup_join_code(join_code)
    expect(alex.memberships_section().get_by_role("cell", name=scout_name, exact=True)).to_be_visible(timeout=15_000)
    _audit("/join", contributor_page)

    casey = UnitsPage(smoke_page)
    smoke_account_id = _browser_account_id(smoke_page)
    try:
        redeem_result = casey.accept_unit_invite(invite_code)
        expect(redeem_result).to_contain_text("Pack 3149")
        expect(redeem_result.get_by_role("link", name="Open Unit", exact=True)).to_be_visible(timeout=10_000)
        _audit("/accept-invite/unit (redeem success)", smoke_page, selector="#kw-accept-invite-result")
    finally:
        _browser_api_fetch(
            contributor_page,
            "DELETE",
            f"/api/v1/units/{_seg(unit_id)}/admins/{_seg(smoke_account_id)}",
        )

    assert not failures, f"WCAG AAA axe violations detected: {json.dumps(failures, indent=2)}"
