# cspell:ignore cust manualadjustment movs weowe
from __future__ import annotations

import base64
import json
import re
import urllib.parse
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.live_api.test_floci_phase1_security import (
    LiveUser,
    _eventually,
    _seg,
    admin_mfa,
    clients,
    floci_stack,
)
from tests.live_api.test_floci_phase1_security import (
    security_contract as _security_contract,
)
from tests.live_api.test_floci_phase2_ui_security import _assert_html_ok, _form_request
from tests.live_api.test_floci_phase4_inventory_security import (
    _assert_no_pii_in_json,
)
from tests.live_api.test_floci_phase5_show_and_sell_security import (
    ShowAndSellLiveContext,
    ShowSellScenario,
)

__all__ = ["admin_mfa", "clients", "ctx", "floci_stack"]

_ORDER_FORBIDDEN_KEYS = frozenset(
    {
        "customerName",
        "customerPhone",
        "customerEmail",
        "customerAddress",
        "notes",
        "receiptToken",
    }
)
_SCOUT_FORBIDDEN_KEYS = frozenset(
    {
        "createdByAccountId",
        "updatedByAccountId",
        "confirmedByAccountId",
        "approvedByAccountId",
        "suspendedByAccountId",
        "enteredByAccountId",
        "actorAccountId",
        "buyerName",
        "buyerPhone",
        "buyerEmail",
    }
)
_SCOUT_FORBIDDEN_KEY_SUBSTRINGS = ("cash", "discrepancy", "manualadjustment", "weowe")


def security_contract(*routes: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    decorator: Callable[[Callable[..., Any]], Callable[..., Any]] = _security_contract(*routes)
    return decorator


def _iso_offset(hours: float) -> str:
    return (datetime.now(UTC) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _share_target_ready(resp: Any) -> bool:
    return not (resp.status == 404 and "Target account not found" in resp.raw)


def _assert_no_store(resp: Any) -> None:
    assert "no-store" in resp.headers.get("cache-control", ""), resp.headers


class DatasetLiveContext(ShowAndSellLiveContext):
    def event_version(self, owner: LiveUser, event_id: str) -> int:
        resp = self.request("GET", f"/api/v1/show-and-sells/{_seg(event_id)}", token=owner.id_token)
        assert resp.status == 200, resp.raw
        return int(resp.body["event"]["version"])

    def grant_share(self, owner: LiveUser, profile_id: str, target: LiveUser, permissions: list[str]) -> None:
        path = f"/api/v1/profiles/{_seg(profile_id)}/shares"
        body = {"targetAccountEmail": target.email, "permissions": permissions}

        def _call() -> Any:
            return self.request("POST", path, token=owner.id_token, body=body)

        resp = _eventually(_call, _share_target_ready, timeout=8.0)
        assert resp.status in (200, 201), resp.raw

    def revoke_share(self, owner: LiveUser, profile_id: str, target: LiveUser) -> None:
        path = f"/api/v1/profiles/{_seg(profile_id)}/shares/{_seg(target.account_id)}"
        resp = self.request("DELETE", path, token=owner.id_token)
        assert resp.status == 200, resp.raw

    def allocate(self, owner: LiveUser, event_id: str, product_id: str, qty: int) -> None:
        resp = self.request(
            "PUT",
            f"/api/v1/show-and-sells/{_seg(event_id)}/allocations",
            token=owner.id_token,
            body={
                "expectedVersion": self.event_version(owner, event_id),
                "allocations": [{"productId": product_id, "allocatedQty": qty}],
            },
        )
        assert resp.status == 200, resp.raw

    def signup_and_work(self, owner: LiveUser, event_id: str, slot_id: str, profile_id: str, minutes: int) -> None:
        signup = self.request(
            "POST",
            f"/api/v1/show-and-sells/{_seg(event_id)}/slots/{_seg(slot_id)}/signups",
            token=owner.id_token,
            body={"profileId": profile_id},
        )
        assert signup.status == 201, signup.raw
        work = self.request(
            "PUT",
            f"/api/v1/show-and-sells/{_seg(event_id)}/slots/{_seg(slot_id)}/signups/{_seg(profile_id)}/work",
            token=owner.id_token,
            body={"actualMinutes": minutes, "expectedVersion": 1},
        )
        assert work.status == 200, work.raw

    def add_sale(
        self,
        owner: LiveUser,
        event_id: str,
        product_id: str,
        *,
        immediate_qty: int,
        we_owe_qty: int = 0,
        buyer_name: str = "Booth Buyer",
        buyer_phone: str = "3035550191",
        buyer_email: str = "booth-buyer-secret@example.com",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "expectedVersion": self.event_version(owner, event_id),
            "saleAt": _iso_offset(-2),
            "paymentMethod": "Cash",
            "buyerName": buyer_name,
            "buyerPhone": buyer_phone,
            "buyerEmail": buyer_email,
            "items": [{"productId": product_id, "immediateQty": immediate_qty, "weOweQty": we_owe_qty}],
        }
        resp = self.request(
            "POST", f"/api/v1/show-and-sells/{_seg(event_id)}/sales", token=owner.id_token, body=payload
        )
        assert resp.status == 201, resp.raw
        for owe in resp.body.get("createdWeOwe") or []:
            self.track_we_owe(str(owe["weOweId"]))
        return dict(resp.body)

    def finalize_event(
        self,
        owner: LiveUser,
        uc_id: str,
        event_id: str,
        returns: list[dict[str, Any]],
        *,
        actual_cash_cents: int = 0,
        rounding: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "expectedVersion": self.event_version(owner, event_id),
            "returnLines": returns,
            "actualCashCents": actual_cash_cents,
            "discrepancyExplanation": "Phase 6 dataset test cash count note",
        }
        if rounding is not None:
            body["roundingAssignments"] = rounding
        resp = self.request(
            "POST", f"/api/v1/show-and-sells/{_seg(event_id)}/finalize", token=owner.id_token, body=body
        )
        assert resp.status == 200, resp.raw
        return dict(resp.body)


@pytest.fixture
def ctx(floci_stack: dict[str, str], clients: dict[str, Any]) -> Iterator[DatasetLiveContext]:
    context = DatasetLiveContext(floci_stack, clients)
    try:
        yield context
    finally:
        context.cleanup()


def _admin_dataset_paths(uc_id: str, event_id: str) -> list[str]:
    return [
        f"/api/v1/datasets/unit-campaigns/{_seg(uc_id)}/dataset",
        f"/api/v1/datasets/unit-campaigns/{_seg(uc_id)}/order-lines",
        f"/api/v1/datasets/show-and-sells/{_seg(event_id)}/dataset",
        f"/api/ui/datasets/unit-campaigns/{_seg(uc_id)}/reports",
        f"/api/ui/datasets/show-and-sells/{_seg(event_id)}/report",
    ]


def _seed_admin_event(ctx_obj: DatasetLiveContext, sc: ShowSellScenario) -> tuple[str, str]:
    ctx_obj.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 12)
    event = ctx_obj.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Dataset Admin Booth",
        start_at=_iso_offset(24),
        end_at=_iso_offset(28),
        product_ids=[sc.inv.product_id],
    )
    eid = str(event["showAndSellId"])
    return sc.inv.uc_id, eid


@security_contract("GET /api/v1/datasets/unit-campaigns/{unitCampaignId}/dataset")
def test_datasets_anonymous_401_all_routes(ctx: DatasetLiveContext) -> None:
    paths = [
        "/api/v1/datasets/unit-campaigns/UC%23anon-probe/dataset",
        "/api/v1/datasets/unit-campaigns/UC%23anon-probe/order-lines",
        "/api/v1/datasets/show-and-sells/EVENT%23anon-probe/dataset",
        "/api/v1/datasets/scout-campaigns/CAMP%23anon-probe/dataset",
        "/api/v1/datasets/scout-campaigns/CAMP%23anon-probe/calendar-data",
        "/api/ui/datasets/unit-campaigns/UC%23anon-probe/reports",
        "/api/ui/datasets/show-and-sells/EVENT%23anon-probe/report",
    ]
    assert len(paths) == 7
    for path in paths:
        anon = ctx.request("GET", path, token=None)
        assert anon.status == 401, f"Anonymous GET {path} -> {anon.status}: {anon.raw}"
        assert anon.body.get("errorCode") == "UNAUTHORIZED" or anon.body.get("message") == "Unauthorized", anon.raw


def _assert_admin_200(ctx_obj: DatasetLiveContext, path: str, body: Any) -> None:
    assert body.status == 200, f"{path} -> {body.status}: {body.raw}"
    _assert_no_store(body)
    if path.startswith("/api/ui/"):
        _assert_html_ok(body)
        assert "<kw-report-viewer" in body.raw, body.raw[:500]
    else:
        assert isinstance(body.body, dict), body.raw


def _assert_admin_404(resp: Any) -> None:
    assert resp.status == 404, f"Expected 404, got {resp.status}: {resp.raw}"
    assert resp.body.get("errorCode") == "NOT_FOUND", resp.raw


@security_contract("GET /api/ui/datasets/unit-campaigns/{unitCampaignId}/reports")
def test_datasets_unit_admin_authorization_matrix(ctx: DatasetLiveContext, admin_mfa: LiveUser) -> None:
    sc = ctx.setup_show_sell_scenario()
    uc_id, eid = _seed_admin_event(ctx, sc)
    other_admin = ctx.make_user()
    ctx.create_unit(other_admin)
    unrelated_scout = ctx.make_user()

    paths = _admin_dataset_paths(uc_id, eid)
    assert len(paths) == 5
    for path in paths:
        ok = ctx.request("GET", path, token=sc.inv.owner.id_token)
        _assert_admin_200(ctx, path, ok)

    unit_ok = ctx.request("GET", paths[0], token=sc.inv.owner.id_token)
    assert unit_ok.body["unit"]["unitId"] == sc.inv.unit_id
    assert unit_ok.body["unitCampaign"]["unitCampaignId"] == uc_id
    lines_ok = ctx.request("GET", paths[1], token=sc.inv.owner.id_token)
    assert isinstance(lines_ok.body["orderLines"], list)
    event_ok = ctx.request("GET", paths[2], token=sc.inv.owner.id_token)
    assert event_ok.body["mode"] == "live"
    assert event_ok.body["event"]["showAndSellId"] == eid

    uc_ui = ctx.request("GET", paths[3], token=sc.inv.owner.id_token)
    assert f'data-unit-campaign-id="{uc_id}"' in uc_ui.raw, uc_ui.raw
    assert 'data-mode="unit-campaign"' in uc_ui.raw, uc_ui.raw
    ss_ui = ctx.request("GET", paths[4], token=sc.inv.owner.id_token)
    assert f'data-show-and-sell-id="{eid}"' in ss_ui.raw, ss_ui.raw
    assert 'data-mode="show-and-sell"' in ss_ui.raw, ss_ui.raw

    for label, actor in (
        ("Unrelated Unit B admin", other_admin),
        ("Scout parent without Unit grant", unrelated_scout),
        ("Scout owner parent", sc.inv.scout_parent),
        ("Global ADMIN without Unit grant", admin_mfa),
    ):
        for path in paths:
            denied = ctx.request("GET", path, token=actor.id_token)
            assert denied.status == 404, f"{label} {path} -> {denied.status}: {denied.raw}"
            assert denied.body["errorCode"] == "NOT_FOUND", denied.raw


@security_contract("GET /api/v1/datasets/unit-campaigns/{unitCampaignId}/order-lines")
def test_datasets_order_lines_pagination_pii_and_cursors(ctx: DatasetLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    inv = sc.inv
    secret_customer = "Secret Customer Floci"
    order_a1 = ctx.create_order(
        inv.scout_parent,
        inv.campaign_id,
        [{"productId": inv.product_id, "quantity": 2}],
        customerName=secret_customer,
        customerPhone="3035550199",
        notes="private gate code 7711",
        orderDate="2026-10-12",
    )
    order_a2 = ctx.create_order(
        inv.scout_parent,
        inv.campaign_id,
        [{"productId": inv.second_product_id, "quantity": 1}],
        customerName="Another Private Buyer",
        orderDate="2026-10-13",
    )
    order_b1 = ctx.create_order(
        sc.scout_b_parent,
        sc.scout_b_campaign_id,
        [{"productId": inv.product_id, "quantity": 1}],
        customerName="Scout B Private Buyer",
        orderDate="2026-10-14",
    )
    expected_ids = {str(order_a1["orderId"]), str(order_a2["orderId"]), str(order_b1["orderId"])}
    assert len(expected_ids) == 3

    base = f"/api/v1/datasets/unit-campaigns/{_seg(inv.uc_id)}/order-lines"
    drained: list[str] = []
    pages = 0
    token: str | None = None
    while True:
        query = urllib.parse.urlencode({"limit": "1", **({"nextToken": token} if token else {})})
        page = ctx.request("GET", f"{base}?{query}", token=inv.owner.id_token)
        assert page.status == 200, page.raw
        _assert_no_store(page)
        _assert_no_pii_in_json(
            page.body,
            _ORDER_FORBIDDEN_KEYS,
            (
                "secret customer floci",
                "3035550199",
                "private gate code",
                "another private buyer",
                "scout b private buyer",
            ),
        )
        rows = page.body["orderLines"]
        assert len(rows) <= 1, page.raw
        for row in rows:
            drained.append(str(row["orderId"]))
            assert isinstance(row["lineItems"], list) and row["lineItems"]
            assert row["sellerName"]
        token = page.body.get("nextToken")
        pages += 1
        if token is None:
            break
        assert pages <= 10, "Cursor did not terminate"

    assert pages >= 3, f"Expected multi-page cursor drain, got {pages} pages"
    assert set(drained) == expected_ids and len(drained) == 3, (drained, expected_ids)

    tampered = ctx.request("GET", f"{base}?limit=1&nextToken=not-a-valid-cursor%21%21", token=inv.owner.id_token)
    assert tampered.status == 400 and tampered.body["errorCode"] == "INVALID_INPUT", tampered.raw
    wrong_shape = base64.urlsafe_b64encode(json.dumps({"unexpected": "keys"}).encode()).decode()
    bad_shape = ctx.request(
        "GET",
        f"{base}?limit=1&nextToken={urllib.parse.quote(wrong_shape, safe='')}",
        token=inv.owner.id_token,
    )
    assert bad_shape.status == 400 and bad_shape.body["errorCode"] == "INVALID_INPUT", bad_shape.raw

    uc2 = ctx.create_unit_campaign(inv.owner, inv.unit_id, inv.catalog_id)
    uc2_id = str(uc2["unitCampaignId"])
    pid3 = str(ctx.create_profile(inv.scout_parent, seller_name="UC2 Scout")["profileId"])
    mem2 = ctx.join_scout(inv.scout_parent, str(uc2["joinCode"]), pid3)
    cid3 = str(mem2["campaignId"])
    for day in ("2026-10-15", "2026-10-16"):
        ctx.create_order(
            inv.scout_parent,
            cid3,
            [{"productId": inv.product_id, "quantity": 1}],
            orderDate=day,
        )
    uc2_p1 = ctx.request(
        "GET", f"/api/v1/datasets/unit-campaigns/{_seg(uc2_id)}/order-lines?limit=1", token=inv.owner.id_token
    )
    assert uc2_p1.status == 200 and uc2_p1.body.get("nextToken"), uc2_p1.raw
    cross_token = str(uc2_p1.body["nextToken"])
    cross = ctx.request(
        "GET",
        f"{base}?limit=1&nextToken={urllib.parse.quote(cross_token, safe='')}",
        token=inv.owner.id_token,
    )
    assert cross.status == 400 and cross.body["errorCode"] == "INVALID_INPUT", cross.raw


@security_contract("GET /api/v1/datasets/show-and-sells/{showAndSellId}/dataset")
def test_datasets_show_and_sell_snapshot_cache_and_validation(ctx: DatasetLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    inv = sc.inv
    ctx.receive_stock(inv.owner, inv.uc_id, inv.product_id, 10)
    event = ctx.create_event(
        inv.owner,
        inv.uc_id,
        location_name="Snapshot Booth",
        start_at=_iso_offset(-4),
        end_at=_iso_offset(-1),
        product_ids=[inv.product_id],
    )
    eid = str(event["showAndSellId"])
    slot_id = str(event["slots"][0]["slotId"])
    ctx.allocate(inv.owner, eid, inv.product_id, 5)
    ctx.signup_and_work(inv.owner, eid, slot_id, inv.profile_id, 60)
    ctx.add_sale(inv.owner, eid, inv.product_id, immediate_qty=2, buyer_name="Snapshot Booth Buyer")
    fin = ctx.finalize_event(
        inv.owner,
        inv.uc_id,
        eid,
        [{"productId": inv.product_id, "actualReturnQty": 3}],
        actual_cash_cents=3000,
    )
    assert fin["finalization"]["versionNumber"] == 1, fin

    url = f"/api/v1/datasets/show-and-sells/{_seg(eid)}/dataset"
    live = ctx.request("GET", url, token=inv.owner.id_token)
    assert live.status == 200 and live.body["mode"] == "live", live.raw
    assert "no-store" in live.headers.get("cache-control", ""), live.headers
    live_allocs = live.body["allocations"]
    assert live_allocs, live.raw
    for alloc in live_allocs:
        alloc_product = alloc.get("productName") or ""
        assert alloc_product and not alloc_product.startswith("PRODUCT#"), alloc

    # ARCH-4: APPROVED snapshots are never cached shared/persistent; only SUPERSEDED are immutable.
    snap_v1_approved = ctx.request("GET", f"{url}?finalizationVersion=1", token=inv.owner.id_token)
    assert snap_v1_approved.status == 200 and snap_v1_approved.body["mode"] == "snapshot", snap_v1_approved.raw
    _assert_no_store(snap_v1_approved)
    assert snap_v1_approved.body["finalizationVersion"] == 1
    fin_v1 = snap_v1_approved.body["selectedFinalization"]
    assert fin_v1["versionNumber"] == 1 and fin_v1["status"] == "APPROVED", fin_v1
    sale_snaps = fin_v1["saleSnapshots"]
    assert sale_snaps and all(s.get("status") == "ACTIVE" for s in sale_snaps), sale_snaps
    assert [s.get("buyerName") for s in sale_snaps] == ["Snapshot Booth Buyer"], sale_snaps

    reopen = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid)}/reopen",
        token=inv.owner.id_token,
        body={"expectedVersion": ctx.event_version(inv.owner, eid), "reason": "Phase 6 cache-control reopen"},
    )
    assert reopen.status == 200, reopen.raw
    fin_v2 = ctx.finalize_event(
        inv.owner,
        inv.uc_id,
        eid,
        [{"productId": inv.product_id, "actualReturnQty": 3}],
        actual_cash_cents=3000,
    )
    assert fin_v2["finalization"]["versionNumber"] == 2, fin_v2

    snap = ctx.request("GET", f"{url}?finalizationVersion=1", token=inv.owner.id_token)
    assert snap.status == 200 and snap.body["mode"] == "snapshot", snap.raw
    assert snap.headers.get("cache-control") == "private, max-age=86400, immutable", snap.headers
    assert "authorization" in snap.headers.get("vary", "").lower(), snap.headers
    assert snap.body["finalizationVersion"] == 1
    assert snap.body["selectedFinalization"]["versionNumber"] == 1
    assert snap.body["selectedFinalization"]["status"] == "SUPERSEDED", snap.body["selectedFinalization"]

    snap2 = ctx.request("GET", f"{url}?finalizationVersion=2", token=inv.owner.id_token)
    assert snap2.status == 200 and snap2.body["mode"] == "snapshot", snap2.raw
    _assert_no_store(snap2)
    assert snap2.body["selectedFinalization"]["versionNumber"] == 2
    assert snap2.body["selectedFinalization"]["status"] == "APPROVED"

    for bad in ("abc", "0", "-1", "9" * 7):
        resp = ctx.request("GET", f"{url}?finalizationVersion={bad}", token=inv.owner.id_token)
        assert resp.status == 400, f"{bad[:20]} -> {resp.status}: {resp.raw}"
        assert resp.body["errorCode"] == "INVALID_INPUT", resp.raw
        assert "no-store" in resp.headers.get("cache-control", ""), resp.headers

    huge = ctx.request("GET", f"{url}?finalizationVersion={'9' * 5000}", token=inv.owner.id_token)
    assert huge.status in (400, 414), f"5000-digit -> {huge.status}: {huge.raw}"
    if huge.status == 400:
        assert huge.body["errorCode"] == "INVALID_INPUT", huge.raw

    missing = ctx.request("GET", f"{url}?finalizationVersion=999", token=inv.owner.id_token)
    assert missing.status == 404 and missing.body["errorCode"] == "NOT_FOUND", missing.raw
    assert "no-store" in missing.headers.get("cache-control", ""), missing.headers


def _assert_keys_absent_recursive(
    obj: Any, forbidden_keys: frozenset[str], key_substrings: tuple[str, ...] = ()
) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_str = str(key)
            assert key_str not in forbidden_keys, f"Forbidden key {key_str} present"
            lowered_key = key_str.lower()
            for sub in key_substrings:
                assert sub not in lowered_key, f"Forbidden key substring {sub} found in {key_str}"
            _assert_keys_absent_recursive(value, forbidden_keys, key_substrings)
    elif isinstance(obj, list):
        for item in obj:
            _assert_keys_absent_recursive(item, forbidden_keys, key_substrings)


@security_contract("GET /api/v1/datasets/scout-campaigns/{campaignId}/dataset")
def test_datasets_scout_campaign_dataset_access_and_redaction(ctx: DatasetLiveContext, admin_mfa: LiveUser) -> None:
    sc = ctx.setup_show_sell_scenario(seller_a="Alpha Public Scout", seller_b="Other Scout Secret Name")
    inv = sc.inv
    ctx.receive_stock(inv.owner, inv.uc_id, inv.product_id, 10)
    # Issue custody to Scout B so another Scout's custody row exists in the UC partition.
    issue_b = ctx.request(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{_seg(inv.uc_id)}/custody/issue",
        token=inv.owner.id_token,
        body={
            "profileId": sc.scout_b_profile_id,
            "productId": inv.product_id,
            "quantity": 2,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 0,
        },
    )
    assert issue_b.status == 201, issue_b.raw

    # Issue non-empty custody to Scout A as well (after Scout B, so balance version advanced).
    issue_a = ctx.request(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{_seg(inv.uc_id)}/custody/issue",
        token=inv.owner.id_token,
        body={
            "profileId": inv.profile_id,
            "productId": inv.product_id,
            "quantity": 3,
            "expectedBalanceVersion": int(issue_b.body["balance"]["version"]),
            "expectedCustodyVersion": 0,
        },
    )
    assert issue_a.status == 201, issue_a.raw

    event = ctx.create_event(
        inv.owner,
        inv.uc_id,
        location_name="Scout Credit Booth",
        start_at=_iso_offset(-4),
        end_at=_iso_offset(-1),
        product_ids=[inv.product_id],
        we_owe_enabled=True,
    )
    eid = str(event["showAndSellId"])
    slot_id = str(event["slots"][0]["slotId"])
    ctx.allocate(inv.owner, eid, inv.product_id, 4)
    ctx.signup_and_work(inv.owner, eid, slot_id, inv.profile_id, 60)
    ctx.signup_and_work(inv.owner, eid, slot_id, sc.scout_b_profile_id, 30)
    ctx.add_sale(
        inv.owner,
        eid,
        inv.product_id,
        immediate_qty=1,
        we_owe_qty=2,
        buyer_name="Confidential Event Buyer",
        buyer_phone="3035550166",
        buyer_email="confidential-buyer@example.com",
    )
    url = f"/api/v1/datasets/scout-campaigns/{_seg(inv.campaign_id)}/dataset"

    # FUNC-1: prior to the first finalized Show & Sell, creditSummary is cleanly None.
    pre_fin = ctx.request("GET", url, token=inv.scout_parent.id_token)
    assert pre_fin.status == 200, pre_fin.raw
    assert pre_fin.body["creditSummary"] is None, pre_fin.raw
    assert isinstance(pre_fin.body["custody"], list) and len(pre_fin.body["custody"]) >= 1, pre_fin.raw
    assert isinstance(pre_fin.body["mySignups"], list) and pre_fin.body["mySignups"], pre_fin.raw

    ctx.finalize_event(
        inv.owner,
        inv.uc_id,
        eid,
        [{"productId": inv.product_id, "actualReturnQty": 1, "varianceReason": "Missing booth boxes"}],
        actual_cash_cents=1500,
    )
    own_order = ctx.create_order(
        inv.scout_parent,
        inv.campaign_id,
        [{"productId": inv.product_id, "quantity": 2}],
        customerName="Private Door Customer",
        orderDate="2026-10-15",
    )
    # Scout B also gets a credit summary and an order in their own campaign.
    ctx.create_order(
        sc.scout_b_parent,
        sc.scout_b_campaign_id,
        [{"productId": inv.product_id, "quantity": 1}],
        orderDate="2026-10-15",
    )

    writer = ctx.make_user()
    reader = ctx.make_user()
    ctx.grant_share(inv.scout_parent, inv.profile_id, writer, ["WRITE"])
    ctx.grant_share(inv.scout_parent, inv.profile_id, reader, ["READ"])
    stranger = ctx.make_user()

    live_ss = ctx.request("GET", f"/api/v1/datasets/show-and-sells/{_seg(eid)}/dataset", token=inv.owner.id_token)
    assert live_ss.status == 200 and live_ss.body["mode"] == "live", live_ss.raw
    live_allocs = live_ss.body["allocations"]
    assert live_allocs, live_ss.raw
    for alloc in live_allocs:
        alloc_product = alloc.get("productName") or ""
        assert alloc_product and not alloc_product.startswith("PRODUCT#"), alloc

    # PERF-1: ?includeOrders=false skips loading and returns an empty orders list.
    no_orders = ctx.request("GET", f"{url}?includeOrders=false", token=inv.scout_parent.id_token)
    assert no_orders.status == 200 and no_orders.body["orders"] == [], no_orders.raw
    _assert_no_store(no_orders)

    for label, user in (
        ("Owner", inv.scout_parent),
        ("WRITE share", writer),
        ("READ share", reader),
    ):
        resp = ctx.request("GET", url, token=user.id_token)
        assert resp.status == 200, f"{label} -> {resp.status}: {resp.raw}"
        _assert_no_store(resp)
        body = resp.body
        assert body["campaign"]["campaignId"] == inv.campaign_id
        assert body["campaign"]["profileId"] == inv.profile_id
        _assert_keys_absent_recursive(body, _SCOUT_FORBIDDEN_KEYS, _SCOUT_FORBIDDEN_KEY_SUBSTRINGS)
        _assert_no_pii_in_json(
            body,
            _SCOUT_FORBIDDEN_KEYS,
            (
                sc.scout_b_profile_id.lower(),
                sc.scout_b_profile_id.removeprefix("PROFILE#").lower(),
                "other scout secret name",
                "confidential event buyer",
                "3035550166",
                "confidential-buyer@example.com",
                "private door customer",
                sc.scout_b_parent.sub.lower(),
                sc.scout_b_parent.email.lower(),
            ),
        )
        own_ids = {str(o["orderId"]) for o in body["orders"]}
        assert str(own_order["orderId"]) in own_ids, body["orders"]
        credit_summary = body["creditSummary"]
        assert credit_summary is not None and int(credit_summary["approvedAmountCents"]) > 0
        event_credit = credit_summary["byShowAndSellId"][eid]
        credit_loc = event_credit.get("locationName") or ""
        assert credit_loc and not credit_loc.startswith("EVENT#"), event_credit
        assert body["mySignups"] and all(s["profileId"] == inv.profile_id for s in body["mySignups"])
        custody = body["custody"]
        assert len(custody) >= 1, custody
        own_custody = [row for row in custody if row["productId"] == inv.product_id]
        assert own_custody, custody
        for row in own_custody:
            assert row["profileId"] == sc.inv.profile_id, row
            assert row["withScoutQty"] > 0, row
        assert all(c["profileId"] == inv.profile_id for c in custody)

    for label, user in (("Unrelated user", stranger), ("Global ADMIN", admin_mfa)):
        denied = ctx.request("GET", url, token=user.id_token)
        assert denied.status == 404, f"{label} -> {denied.status}: {denied.raw}"
        assert denied.body["errorCode"] == "NOT_FOUND", denied.raw


@security_contract("GET /api/v1/datasets/scout-campaigns/{campaignId}/calendar-data")
def test_datasets_calendar_data_access_and_live_share_downgrade(ctx: DatasetLiveContext, admin_mfa: LiveUser) -> None:
    sc = ctx.setup_show_sell_scenario()
    inv = sc.inv
    event = ctx.create_event(
        inv.owner,
        inv.uc_id,
        location_name="Calendar Booth",
        start_at=_iso_offset(20),
        end_at=_iso_offset(24),
        product_ids=[inv.product_id],
    )
    eid = str(event["showAndSellId"])
    slot_id = str(event["slots"][0]["slotId"])
    signup = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid)}/slots/{_seg(slot_id)}/signups",
        token=inv.owner.id_token,
        body={"profileId": inv.profile_id},
    )
    assert signup.status == 201, signup.raw

    writer = ctx.make_user()
    downgraded = ctx.make_user()
    reader = ctx.make_user()
    stranger = ctx.make_user()
    ctx.grant_share(inv.scout_parent, inv.profile_id, writer, ["WRITE"])
    ctx.grant_share(inv.scout_parent, inv.profile_id, downgraded, ["WRITE"])
    ctx.grant_share(inv.scout_parent, inv.profile_id, reader, ["READ"])

    url = f"/api/v1/datasets/scout-campaigns/{_seg(inv.campaign_id)}/calendar-data"
    for label, user in (
        ("Profile Owner", inv.scout_parent),
        ("WRITE share", writer),
        ("Unit Admin", inv.owner),
        ("Live downgrade WRITE user before downgrade", downgraded),
    ):
        ok = ctx.request("GET", url, token=user.id_token)
        assert ok.status == 200, f"{label} -> {ok.status}: {ok.raw}"
        _assert_no_store(ok)
        assert ok.body["profileId"] == inv.profile_id
        assert ok.body["campaignId"] == inv.campaign_id
        assert any(entry["showAndSellId"] == eid for entry in ok.body["entries"]), ok.raw
        uid_values = [str(entry["uid"]) for entry in ok.body["entries"] if entry["showAndSellId"] == eid]
        assert uid_values, ok.raw
        for uid in uid_values:
            assert "EVENT_23" in uid and "#" not in uid, uid
            assert re.search(r"EVENT_(?!23)", uid) is None, uid

    denied_read = ctx.request("GET", url, token=reader.id_token)
    assert denied_read.status == 403 and denied_read.body["errorCode"] == "FORBIDDEN", denied_read.raw

    # Downgrade WRITE -> READ and immediately replay the still-valid JWT.
    ctx.revoke_share(inv.scout_parent, inv.profile_id, downgraded)
    ctx.grant_share(inv.scout_parent, inv.profile_id, downgraded, ["READ"])
    replay = ctx.request("GET", url, token=downgraded.id_token)
    assert replay.status == 403 and replay.body["errorCode"] == "FORBIDDEN", replay.raw

    for label, user in (("Unrelated user", stranger), ("Global ADMIN without grant", admin_mfa)):
        denied = ctx.request("GET", url, token=user.id_token)
        assert denied.status == 404 and denied.body["errorCode"] == "NOT_FOUND", f"{label}: {denied.raw}"

    # SEC-4: removing the Scout from the Unit Campaign is blocked while signed up,
    # and once the signup is cancelled it revokes the Unit Admin's calendar grant path.
    member_row = ctx.table("units").get_item(
        Key={"pk": inv.uc_id, "sk": f"MEMBER#{inv.profile_id}"}, ConsistentRead=True
    )["Item"]
    member_path = f"/api/v1/units/{_seg(inv.unit_id)}/campaigns/{_seg(inv.uc_id)}/members/{_seg(inv.profile_id)}"
    blocked = ctx.request(
        "DELETE",
        member_path,
        token=inv.owner.id_token,
        body={"expectedVersion": int(member_row["version"])},
    )
    assert blocked.status == 409 and blocked.body["error"]["details"]["subcode"] == "ACTIVE_SHOW_AND_SELL_SIGNUPS", (
        blocked.raw
    )
    cancel_signup = ctx.request(
        "DELETE",
        f"/api/v1/show-and-sells/{_seg(eid)}/slots/{_seg(slot_id)}/signups/{_seg(inv.profile_id)}",
        token=inv.owner.id_token,
    )
    assert cancel_signup.status == 200, cancel_signup.raw
    removed = ctx.request(
        "DELETE",
        member_path,
        token=inv.owner.id_token,
        body={"expectedVersion": int(member_row["version"])},
    )
    assert removed.status == 200 and removed.body["status"] == "REMOVED", removed.raw

    ex_admin_none = ctx.request("GET", url, token=inv.owner.id_token)
    assert ex_admin_none.status == 404 and ex_admin_none.body["errorCode"] == "NOT_FOUND", ex_admin_none.raw
    _assert_no_store(ex_admin_none)

    ctx.grant_share(inv.scout_parent, inv.profile_id, inv.owner, ["READ"])
    ex_admin_read = ctx.request("GET", url, token=inv.owner.id_token)
    assert ex_admin_read.status == 403 and ex_admin_read.body["errorCode"] == "FORBIDDEN", ex_admin_read.raw
    _assert_no_store(ex_admin_read)


@security_contract("GET /api/ui/datasets/show-and-sells/{showAndSellId}/report")
def test_datasets_unit_admin_revocation_replay(ctx: DatasetLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    inv = sc.inv
    uc_id, eid = _seed_admin_event(ctx, sc)
    unit_admin_2 = ctx.make_user()
    invite = ctx.create_unit_invite(inv.owner, inv.unit_id, expiresInDays=7)
    redeemed = ctx.request(
        "POST",
        "/api/v1/units/invites/redeem",
        token=unit_admin_2.id_token,
        body={"inviteCode": invite["inviteCode"]},
    )
    assert redeemed.status == 200, redeemed.raw

    paths = [
        f"/api/v1/datasets/unit-campaigns/{_seg(uc_id)}/dataset",
        f"/api/v1/datasets/unit-campaigns/{_seg(uc_id)}/order-lines",
        f"/api/v1/datasets/show-and-sells/{_seg(eid)}/dataset",
        f"/api/ui/datasets/unit-campaigns/{_seg(uc_id)}/reports",
        f"/api/ui/datasets/show-and-sells/{_seg(eid)}/report",
    ]
    for path in paths:
        ok = ctx.request("GET", path, token=unit_admin_2.id_token)
        assert ok.status == 200, f"Pre-revocation {path} -> {ok.status}: {ok.raw}"

    revoked = ctx.request(
        "DELETE",
        f"/api/v1/units/{_seg(inv.unit_id)}/admins/{_seg(unit_admin_2.account_id)}",
        token=inv.owner.id_token,
    )
    assert revoked.status == 200 and revoked.body["deleted"] is True, revoked.raw

    for path in paths:
        replay = ctx.request("GET", path, token=unit_admin_2.id_token)
        assert replay.status == 404, f"Post-revocation {path} -> {replay.status}: {replay.raw}"
        assert replay.body["errorCode"] == "NOT_FOUND", replay.raw
        assert "no-store" in replay.headers.get("cache-control", ""), replay.headers


@security_contract("GET /api/ui/datasets/campaign-reports")
def test_datasets_campaign_reports_hub_anonymous_401_and_authenticated_200(ctx: DatasetLiveContext) -> None:
    path = "/api/ui/datasets/campaign-reports"
    anon = ctx.request("GET", path, token=None)
    assert anon.status == 401, f"Anonymous GET {path} -> {anon.status}: {anon.raw}"

    viewer = ctx.make_user()
    authed = _form_request(ctx, "GET", path, token=viewer.id_token)
    _assert_html_ok(authed)
    _assert_no_store(authed)
    assert 'id="kw-campaign-reports-hub"' in authed.raw, authed.raw[:500]


def test_datasets_scout_cross_partition_recovery_after_removal_and_pii_redaction(ctx: DatasetLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    inv = sc.inv
    ctx.receive_stock(inv.owner, inv.uc_id, inv.product_id, 10)
    issue_a = ctx.request(
        "POST",
        f"/api/v1/inventory/unit-campaigns/{_seg(inv.uc_id)}/custody/issue",
        token=inv.owner.id_token,
        body={
            "profileId": inv.profile_id,
            "productId": inv.product_id,
            "quantity": 3,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 0,
        },
    )
    assert issue_a.status == 201, issue_a.raw

    event = ctx.create_event(
        inv.owner,
        inv.uc_id,
        location_name="Recovery Credit Booth",
        start_at=_iso_offset(-4),
        end_at=_iso_offset(-1),
        product_ids=[inv.product_id],
        we_owe_enabled=True,
    )
    eid = str(event["showAndSellId"])
    slot_id = str(event["slots"][0]["slotId"])
    ctx.allocate(inv.owner, eid, inv.product_id, 4)
    ctx.signup_and_work(inv.owner, eid, slot_id, inv.profile_id, 60)
    ctx.add_sale(
        inv.owner,
        eid,
        inv.product_id,
        immediate_qty=1,
        we_owe_qty=2,
        buyer_name="We Owe Buyer Name",
        buyer_phone="3035550166",
        buyer_email="we-owe-secret@example.com",
    )
    ctx.finalize_event(
        inv.owner,
        inv.uc_id,
        eid,
        [{"productId": inv.product_id, "actualReturnQty": 1, "varianceReason": "Missing booth boxes"}],
        actual_cash_cents=1500,
    )
    own_order = ctx.create_order(
        inv.scout_parent,
        inv.campaign_id,
        [{"productId": inv.product_id, "quantity": 2}],
        customerName="Secret Door Customer",
        customerPhone="3035550177",
        customerAddress={"street": "123 Private Lane", "city": "Denver", "state": "CO", "zipCode": "80202"},
        notes="gate code 9911",
        orderDate="2026-10-15",
    )

    scout_url = f"/api/v1/datasets/scout-campaigns/{_seg(inv.campaign_id)}/dataset"
    baseline = ctx.request("GET", scout_url, token=inv.scout_parent.id_token)
    assert baseline.status == 200, baseline.raw
    base_credit = int(baseline.body["creditSummary"]["approvedAmountCents"])
    assert base_credit > 0 and baseline.body["creditSummary"]["byShowAndSellId"], baseline.raw
    base_custody = list(baseline.body["custody"])
    assert not [c for c in base_custody if c["productId"] == inv.second_product_id], base_custody

    # Seed a second historical UC partition with cross-partition CREDIT_SUMMARY# and positive CUSTODY# rows.
    uc2 = ctx.create_unit_campaign(inv.owner, inv.unit_id, inv.catalog_id)
    uc2_id = str(uc2["unitCampaignId"])
    hist_eid = f"EVENT#{uuid.uuid4().hex}"
    hist_cents = 2500
    ledger = ctx.ledger_table()
    ledger.put_item(
        Item={
            "pk": uc2_id,
            "sk": hist_eid,
            "showAndSellId": hist_eid,
            "unitId": inv.unit_id,
            "unitCampaignId": uc2_id,
            "locationName": "Historical Recovery Booth",
            "startAt": _iso_offset(-40),
            "endAt": _iso_offset(-38),
            "status": "FINALIZED",
            "version": 1,
        }
    )
    ledger.put_item(
        Item={
            "pk": uc2_id,
            "sk": f"CREDIT_SUMMARY#{inv.campaign_id}",
            "campaignId": inv.campaign_id,
            "profileId": inv.profile_id,
            "unitCampaignId": uc2_id,
            "approvedAmountCents": hist_cents,
            "byShowAndSellId": {hist_eid: {"amountCents": hist_cents, "actualMinutes": 50}},
            "version": 1,
        }
    )
    ledger.put_item(
        Item={
            "pk": uc2_id,
            "sk": f"CUSTODY#{inv.profile_id}#{inv.second_product_id}",
            "profileId": inv.profile_id,
            "unitCampaignId": uc2_id,
            "campaignId": inv.campaign_id,
            "productId": inv.second_product_id,
            "withScoutQty": 7,
            "version": 1,
        }
    )

    expected_cents = base_credit + hist_cents
    active_custody_before = sorted(
        (c["productId"], int(c["withScoutQty"])) for c in base_custody if c["unitCampaignId"] == inv.uc_id
    )

    def _merged_ok(resp: Any) -> bool:
        if resp.status != 200 or not resp.body.get("creditSummary"):
            return False
        body = resp.body
        if int(body["creditSummary"]["approvedAmountCents"]) != expected_cents:
            return False
        hist_cust = [
            c for c in body["custody"] if c["unitCampaignId"] == uc2_id and c["productId"] == inv.second_product_id
        ]
        return len(hist_cust) == 1 and int(hist_cust[0]["withScoutQty"]) == 7

    while_active = _eventually(
        lambda: ctx.request("GET", scout_url, token=inv.scout_parent.id_token),
        _merged_ok,
        timeout=10.0,
    )
    assert _merged_ok(while_active), while_active.raw
    assert hist_eid in while_active.body["creditSummary"]["byShowAndSellId"]
    assert len(while_active.body["custody"]) == len(base_custody) + 1
    active_custody_now = sorted(
        (c["productId"], int(c["withScoutQty"]))
        for c in while_active.body["custody"]
        if c["unitCampaignId"] == inv.uc_id
    )
    assert active_custody_now == active_custody_before, (active_custody_now, active_custody_before)

    # Remove Scout from Unit Campaign, then confirm cross-partition recovery persists without double-counting.
    member_row = ctx.table("units").get_item(
        Key={"pk": inv.uc_id, "sk": f"MEMBER#{inv.profile_id}"}, ConsistentRead=True
    )["Item"]
    removed = ctx.request(
        "DELETE",
        f"/api/v1/units/{_seg(inv.unit_id)}/campaigns/{_seg(inv.uc_id)}/members/{_seg(inv.profile_id)}",
        token=inv.owner.id_token,
        body={"expectedVersion": int(member_row["version"])},
    )
    assert removed.status == 200 and removed.body["status"] == "REMOVED", removed.raw

    post_removal = _eventually(
        lambda: ctx.request("GET", scout_url, token=inv.scout_parent.id_token),
        _merged_ok,
        timeout=10.0,
    )
    assert _merged_ok(post_removal), post_removal.raw
    body = post_removal.body
    assert int(body["creditSummary"]["approvedAmountCents"]) == expected_cents
    assert len(body["custody"]) == len(base_custody) + 1
    active_custody_after = sorted(
        (c["productId"], int(c["withScoutQty"])) for c in body["custody"] if c["unitCampaignId"] == inv.uc_id
    )
    assert active_custody_after == active_custody_before

    # Zero customer PII in Scout dataset orders.
    assert body["orders"], body
    own_ids = {str(o["orderId"]) for o in body["orders"]}
    assert str(own_order["orderId"]) in own_ids, body["orders"]
    _assert_no_pii_in_json(
        body["orders"],
        frozenset({"customerName", "customerPhone", "customerEmail", "customerAddress", "notes"}),
        ("secret door customer", "3035550177", "123 private lane", "gate code 9911"),
    )

    # Zero buyerPhone/buyerEmail in Unit and Event dataset weOwe.
    for we_owe_url in (
        f"/api/v1/datasets/unit-campaigns/{_seg(inv.uc_id)}/dataset",
        f"/api/v1/datasets/show-and-sells/{_seg(eid)}/dataset",
    ):
        ds = ctx.request("GET", we_owe_url, token=inv.owner.id_token)
        assert ds.status == 200, ds.raw
        assert isinstance(ds.body.get("weOwe"), list) and ds.body["weOwe"], ds.raw
        _assert_no_pii_in_json(
            ds.body["weOwe"],
            frozenset({"buyerPhone", "buyerEmail"}),
            ("3035550166", "we-owe-secret@example.com"),
        )


def test_datasets_campaign_reports_hub_smart_defaults_and_unauthorized_ids(ctx: DatasetLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    inv = sc.inv

    admin_default = _form_request(ctx, "GET", "/api/ui/datasets/campaign-reports", token=inv.owner.id_token)
    _assert_html_ok(admin_default)
    _assert_no_store(admin_default)
    assert 'data-mode="unit"' in admin_default.raw, admin_default.raw[:500]
    assert 'data-kw-replace-url="/campaign-reports/unit/' in admin_default.raw, admin_default.raw[:500]

    scout_default = _form_request(ctx, "GET", "/api/ui/datasets/campaign-reports", token=inv.scout_parent.id_token)
    _assert_html_ok(scout_default)
    _assert_no_store(scout_default)
    assert 'data-mode="scout"' in scout_default.raw, scout_default.raw[:500]
    assert 'data-kw-replace-url="/campaign-reports/scout/' in scout_default.raw, scout_default.raw[:500]

    unauthorized_urls = (
        (
            f"/api/ui/datasets/campaign-reports?mode=unit&unitId={_seg(inv.unit_id)}",
            inv.scout_parent.id_token,
        ),
        (
            f"/api/ui/datasets/campaign-reports?mode=unit&unitCampaignId={_seg(inv.uc_id)}",
            inv.scout_parent.id_token,
        ),
        (
            f"/api/ui/datasets/campaign-reports?mode=scout&profileId={_seg(inv.profile_id)}",
            inv.owner.id_token,
        ),
        (
            f"/api/ui/datasets/campaign-reports?mode=scout&campaignId={_seg(inv.campaign_id)}",
            inv.owner.id_token,
        ),
    )
    for url, token in unauthorized_urls:
        resp = _form_request(ctx, "GET", url, token=token)
        assert resp.status == 404, f"{url} -> {resp.status}: {resp.raw}"
        assert resp.headers.get("x-kw-swap-404") == "1", resp.headers
        assert 'id="kw-campaign-reports-not-found"' in resp.raw, resp.raw[:500]
        assert "no-store" in resp.headers.get("cache-control", ""), resp.headers
