# cspell:ignore collab movs opps
from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from boto3.dynamodb.conditions import Key

from tests.live_api.test_floci_phase1_security import (
    LiveUser,
    _decode_jwt_payload,
    _query_all,
    _seg,
    admin_mfa,
    clients,
    floci_stack,
    security_contract,
)
from tests.live_api.test_floci_phase2_ui_security import (
    XSS_ESCAPED,
    XSS_PAYLOAD,
    _assert_html_ok,
    _form_request,
)
from tests.live_api.test_floci_phase3_units_security import _assert_no_store
from tests.live_api.test_floci_phase4_inventory_security import (
    InventoryLiveContext,
    InventoryScenario,
    _assert_no_pii_in_json,
    _find_product,
    _send_tiered,
)

__all__ = ["admin_mfa", "clients", "ctx", "floci_stack"]

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_FORBIDDEN_OPP_KEYS = frozenset(
    {
        "buyerName",
        "buyerPhone",
        "buyerEmail",
        "enteredByAccountId",
        "createdByAccountId",
        "updatedByAccountId",
        "confirmedByAccountId",
        "approvedByAccountId",
        "cashExpectedCents",
        "totalSalesCents",
        "totalCents",
        "splitPreview",
        "roundingDraftByProfileId",
        "allocations",
        "sales",
        "weOwe",
        "finalizations",
        "signups",
        "activeRosterMembers",
        "paymentMethods",
        "cancellationReason",
        "voidReason",
        "otherDetails",
        "priorRevisions",
        "accountId",
        "email",
    }
)


def _iso_offset(hours: float) -> str:
    dt = datetime.now(UTC) + timedelta(hours=hours)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class ShowSellScenario:
    inv: InventoryScenario
    scout_b_parent: LiveUser
    scout_b_profile_id: str
    scout_b_campaign_id: str


class ShowAndSellLiveContext(InventoryLiveContext):
    def __init__(self, stack: dict[str, str], clients_map: dict[str, Any]) -> None:
        super().__init__(stack, clients_map)
        self.event_ids: set[str] = set()
        self.we_owe_ids: set[str] = set()
        self.scout_commit_profile_ids: set[str] = set()

    def track_event(self, event_id: str) -> str:
        self.event_ids.add(event_id)
        return event_id

    def track_we_owe(self, we_owe_id: str) -> str:
        self.we_owe_ids.add(we_owe_id)
        return we_owe_id

    def track_profile_commits(self, profile_id: str) -> str:
        self.scout_commit_profile_ids.add(profile_id)
        return profile_id

    def receive_stock(
        self,
        owner: LiveUser,
        uc_id: str,
        product_id: str,
        quantity: int,
        *,
        expected_version: int = 0,
    ) -> dict[str, Any]:
        resp = self.request(
            "POST",
            f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}/receipts",
            token=owner.id_token,
            body={"productId": product_id, "quantity": quantity, "expectedVersion": expected_version},
        )
        assert resp.status == 201, resp.raw
        _assert_no_store(resp)
        return dict(resp.body)

    def create_event(
        self,
        owner: LiveUser,
        uc_id: str,
        *,
        location_name: str = "Corner Market",
        address: str | None = "123 Main St",
        start_at: str,
        end_at: str,
        product_ids: list[str],
        slots: list[dict[str, Any]] | None = None,
        split_method: str = "EQUAL",
        we_owe_enabled: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "locationName": location_name,
            "startAt": start_at,
            "endAt": end_at,
            "productIds": product_ids,
            "splitMethod": split_method,
            "weOweEnabled": we_owe_enabled,
            "slots": slots
            if slots is not None
            else [{"label": "Shift 1", "startAt": start_at, "endAt": end_at, "capacity": 5}],
        }
        if address is not None:
            payload["address"] = address
        if idempotency_key is not None:
            payload["idempotencyKey"] = self.track_ledger_idempotency(
                owner.account_id,
                "createShowAndSell",
                uc_id,
                idempotency_key,
            )
        resp = self.request(
            "POST",
            f"/api/v1/show-and-sells/unit-campaigns/{_seg(uc_id)}",
            token=owner.id_token,
            body=payload,
        )
        assert resp.status == 201, resp.raw
        _assert_no_store(resp)
        event = dict(resp.body["event"])
        self.track_event(str(event["showAndSellId"]))
        return event

    def share_profile(
        self,
        owner: LiveUser,
        profile_id: str,
        target: LiveUser,
        permissions: list[str],
    ) -> None:
        resp = self.request(
            "POST",
            f"/api/v1/profiles/{_seg(profile_id)}/shares",
            token=owner.id_token,
            body={"targetAccountEmail": target.email, "permissions": permissions},
        )
        assert resp.status in (200, 201), resp.raw

    def setup_show_sell_scenario(
        self,
        *,
        seller_a: str = "Scout Alpha",
        seller_b: str = "Scout Beta",
    ) -> ShowSellScenario:
        inv = self.setup_inventory_scenario(seller_name=seller_a)
        self.track_profile_commits(inv.profile_id)
        scout_b_parent = self.make_user()
        prof_b = self.create_profile(scout_b_parent, seller_name=seller_b)
        pid_b = str(prof_b["profileId"])
        self.track_profile_commits(pid_b)
        mem_b = self.join_scout(scout_b_parent, inv.join_code, pid_b)
        cid_b = str(mem_b["campaignId"])
        return ShowSellScenario(
            inv=inv,
            scout_b_parent=scout_b_parent,
            scout_b_profile_id=pid_b,
            scout_b_campaign_id=cid_b,
        )

    def _event_version(self, uc_id: str, event_id: str) -> int:
        item = self.ledger_table().get_item(Key={"pk": uc_id, "sk": event_id}, ConsistentRead=True).get("Item")
        assert item is not None, f"Event {event_id} missing"
        return int(item["version"])

    def _we_owe_version(self, uc_id: str, we_owe_id: str) -> int:
        item = self.ledger_table().get_item(Key={"pk": uc_id, "sk": we_owe_id}, ConsistentRead=True).get("Item")
        assert item is not None, f"We Owe {we_owe_id} missing"
        return int(item["version"])

    def _cleanup_show_sell_pointers_and_commits(self) -> None:
        ledger = self.ledger_table()
        discovered_events = set(self.event_ids)
        discovered_we_owe = set(self.we_owe_ids)
        for uc_id in set(self.uc_ids):
            rows = self._swallow_result(lambda u=uc_id: _query_all(ledger, KeyConditionExpression=Key("pk").eq(u)))
            for row in rows:
                sk = str(row.get("sk", ""))
                if sk.startswith("EVENT#"):
                    discovered_events.add(sk)
                elif sk.startswith("WE_OWE#"):
                    discovered_we_owe.add(sk)

        for eid in discovered_events:
            self._swallow(lambda pk=f"EVENT_LOOKUP#{eid}": ledger.delete_item(Key={"pk": pk, "sk": "POINTER"}))
        for wid in discovered_we_owe:
            self._swallow(lambda pk=f"WE_OWE_LOOKUP#{wid}": ledger.delete_item(Key={"pk": pk, "sk": "POINTER"}))

        _, _, discovered_profiles = self._discover_cleanup_targets()
        commit_profiles = discovered_profiles | self.scout_commit_profile_ids
        for pid in commit_profiles:
            cpk = f"SCOUT_COMMIT#{pid}"
            rows = self._swallow_result(lambda pk=cpk: _query_all(ledger, KeyConditionExpression=Key("pk").eq(pk)))
            for row in rows:
                self._swallow(lambda pk=row["pk"], sk=row["sk"]: ledger.delete_item(Key={"pk": pk, "sk": sk}))

    def cleanup(self) -> None:
        self._swallow(self._cleanup_show_sell_pointers_and_commits)
        super().cleanup()


@pytest.fixture
def ctx(floci_stack: dict[str, str], clients: dict[str, Any]) -> Iterator[ShowAndSellLiveContext]:
    context = ShowAndSellLiveContext(floci_stack, clients)
    try:
        yield context
    finally:
        context.cleanup()


def _admin_route_matrix(
    sc: ShowSellScenario,
    event_id: str,
    slot_id: str,
    sale_id: str,
    we_owe_id: str,
    *,
    event_version: int,
    we_owe_version: int,
    start_at: str,
    sale_at: str,
) -> list[tuple[str, str, str, Any]]:
    uc_seg = _seg(sc.inv.uc_id)
    eid_seg = _seg(event_id)
    sid_seg = _seg(slot_id)
    pid_seg = _seg(sc.inv.profile_id)
    sale_seg = _seg(sale_id)
    wid_seg = _seg(we_owe_id)
    v1_ss = "/api/v1/show-and-sells"
    ui_ss = "/api/ui/show-and-sells"
    return [
        ("v1", "GET", f"{v1_ss}/unit-campaigns/{uc_seg}", None),
        (
            "v1",
            "POST",
            f"{v1_ss}/unit-campaigns/{uc_seg}",
            {
                "locationName": "Probe Market",
                "startAt": start_at,
                "endAt": _iso_offset(28),
                "productIds": [sc.inv.product_id],
                "slots": [{"label": "P1", "startAt": start_at, "endAt": _iso_offset(28), "capacity": 2}],
            },
        ),
        ("v1", "GET", f"{v1_ss}/unit-campaigns/{uc_seg}/we-owe", None),
        ("v1", "POST", f"{v1_ss}/we-owe/{wid_seg}/reserve", {"expectedVersion": we_owe_version, "quantity": 1}),
        ("v1", "POST", f"{v1_ss}/we-owe/{wid_seg}/release", {"expectedVersion": we_owe_version, "quantity": 1}),
        (
            "v1",
            "POST",
            f"{v1_ss}/we-owe/{wid_seg}/fulfill",
            {"expectedVersion": we_owe_version, "quantity": 1, "source": "EXTERNAL_COUNCIL"},
        ),
        ("v1", "POST", f"{v1_ss}/we-owe/{wid_seg}/cancel", {"expectedVersion": we_owe_version, "quantity": 1}),
        ("v1", "GET", f"{v1_ss}/{eid_seg}", None),
        ("v1", "PATCH", f"{v1_ss}/{eid_seg}", {"expectedVersion": event_version, "locationName": "Probe Patch"}),
        ("v1", "POST", f"{v1_ss}/{eid_seg}/cancel", {"expectedVersion": event_version, "reason": "Probe cancel"}),
        (
            "v1",
            "PUT",
            f"{v1_ss}/{eid_seg}/slots",
            {
                "expectedVersion": event_version,
                "slots": [
                    {"slotId": slot_id, "label": "Shift 1", "startAt": start_at, "endAt": sale_at, "capacity": 5}
                ],
            },
        ),
        (
            "v1",
            "PUT",
            f"{v1_ss}/{eid_seg}/slots/{sid_seg}/signups/{pid_seg}/work",
            {"actualMinutes": 30, "expectedVersion": 1},
        ),
        (
            "v1",
            "PUT",
            f"{v1_ss}/{eid_seg}/allocations",
            {"expectedVersion": event_version, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 1}]},
        ),
        (
            "v1",
            "POST",
            f"{v1_ss}/{eid_seg}/sales",
            {
                "expectedVersion": event_version,
                "saleAt": sale_at,
                "paymentMethod": "Cash",
                "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
            },
        ),
        (
            "v1",
            "PUT",
            f"{v1_ss}/{eid_seg}/sales/{sale_seg}",
            {
                "expectedVersion": event_version,
                "saleAt": sale_at,
                "paymentMethod": "Cash",
                "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
            },
        ),
        (
            "v1",
            "POST",
            f"{v1_ss}/{eid_seg}/sales/{sale_seg}/void",
            {"expectedVersion": event_version, "reason": "Probe void"},
        ),
        (
            "v1",
            "PUT",
            f"{v1_ss}/{eid_seg}/rounding-draft",
            {"expectedVersion": event_version, "roundingAssignments": {sc.inv.profile_id: 0}},
        ),
        ("v1", "POST", f"{v1_ss}/{eid_seg}/finalize", {"expectedVersion": event_version, "actualCashCents": 0}),
        ("v1", "POST", f"{v1_ss}/{eid_seg}/reopen", {"expectedVersion": event_version, "reason": "Probe reopen"}),
        ("ui", "GET", f"{ui_ss}/unit-campaigns/{uc_seg}", None),
        (
            "ui",
            "POST",
            f"{ui_ss}/unit-campaigns/{uc_seg}",
            {"locationName": "UI Probe", "startAt": start_at, "endAt": _iso_offset(28)},
        ),
        ("ui", "GET", f"{ui_ss}/unit-campaigns/{uc_seg}/we-owe", None),
        ("ui", "POST", f"{ui_ss}/we-owe/{wid_seg}/reserve", {"expectedVersion": str(we_owe_version), "quantity": "1"}),
        ("ui", "POST", f"{ui_ss}/we-owe/{wid_seg}/release", {"expectedVersion": str(we_owe_version), "quantity": "1"}),
        (
            "ui",
            "POST",
            f"{ui_ss}/we-owe/{wid_seg}/fulfill",
            {"expectedVersion": str(we_owe_version), "quantity": "1", "source": "EXTERNAL_COUNCIL"},
        ),
        ("ui", "POST", f"{ui_ss}/we-owe/{wid_seg}/cancel", {"expectedVersion": str(we_owe_version), "quantity": "1"}),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/shell", None),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/slots", None),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/settings", {"expectedVersion": str(event_version), "locationName": "Probe"}),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/cancel", {"expectedVersion": str(event_version), "reason": "Probe cancel"}),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/slots", {"expectedVersion": str(event_version), "slotsJson": "[]"}),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/slots/{sid_seg}/signups", {"profileId": sc.inv.profile_id}),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/slots/{sid_seg}/signups/{pid_seg}/cancel", {}),
        (
            "ui",
            "POST",
            f"{ui_ss}/{eid_seg}/slots/{sid_seg}/signups/{pid_seg}/work",
            {"actualMinutes": "30", "expectedVersion": "1"},
        ),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/allocations", None),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/allocations", {"expectedVersion": str(event_version)}),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/sales", None),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/print", None),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/finalization", None),
    ]


def _participant_route_matrix(sc: ShowSellScenario, event_id: str, slot_id: str) -> list[tuple[str, str, str, Any]]:
    cid_seg = _seg(sc.inv.campaign_id)
    eid_seg = _seg(event_id)
    sid_seg = _seg(slot_id)
    pid_seg = _seg(sc.inv.profile_id)
    return [
        ("v1", "GET", f"/api/v1/show-and-sells/campaigns/{cid_seg}/opportunities", None),
        ("v1", "POST", f"/api/v1/show-and-sells/{eid_seg}/slots/{sid_seg}/signups", {"profileId": sc.inv.profile_id}),
        ("v1", "DELETE", f"/api/v1/show-and-sells/{eid_seg}/slots/{sid_seg}/signups/{pid_seg}", None),
        ("ui", "GET", f"/api/ui/show-and-sells/campaigns/{cid_seg}/opportunities", None),
        (
            "ui",
            "POST",
            f"/api/ui/show-and-sells/campaigns/{cid_seg}/opportunities/{eid_seg}/slots/{sid_seg}/signup",
            {},
        ),
        (
            "ui",
            "POST",
            f"/api/ui/show-and-sells/campaigns/{cid_seg}/opportunities/{eid_seg}/slots/{sid_seg}/cancel",
            {},
        ),
    ]


@security_contract(
    "GET /api/v1/show-and-sells/unit-campaigns/{unitCampaignId}",
    "POST /api/v1/show-and-sells/unit-campaigns/{unitCampaignId}",
    "GET /api/v1/show-and-sells/campaigns/{campaignId}/opportunities",
    "GET /api/v1/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe",
    "POST /api/v1/show-and-sells/we-owe/{weOweId}/reserve",
    "POST /api/v1/show-and-sells/we-owe/{weOweId}/release",
    "POST /api/v1/show-and-sells/we-owe/{weOweId}/fulfill",
    "POST /api/v1/show-and-sells/we-owe/{weOweId}/cancel",
    "GET /api/v1/show-and-sells/{showAndSellId}",
    "PATCH /api/v1/show-and-sells/{showAndSellId}",
    "POST /api/v1/show-and-sells/{showAndSellId}/cancel",
    "PUT /api/v1/show-and-sells/{showAndSellId}/slots",
    "POST /api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups",
    "DELETE /api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}",
    "PUT /api/v1/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/work",
    "PUT /api/v1/show-and-sells/{showAndSellId}/allocations",
    "POST /api/v1/show-and-sells/{showAndSellId}/sales",
    "PUT /api/v1/show-and-sells/{showAndSellId}/sales/{saleId}",
    "POST /api/v1/show-and-sells/{showAndSellId}/sales/{saleId}/void",
    "PUT /api/v1/show-and-sells/{showAndSellId}/rounding-draft",
    "POST /api/v1/show-and-sells/{showAndSellId}/finalize",
    "POST /api/v1/show-and-sells/{showAndSellId}/reopen",
    "GET /api/ui/show-and-sells/unit-campaigns/{unitCampaignId}",
    "POST /api/ui/show-and-sells/unit-campaigns/{unitCampaignId}",
    "GET /api/ui/show-and-sells/unit-campaigns/{unitCampaignId}/we-owe",
    "POST /api/ui/show-and-sells/we-owe/{weOweId}/reserve",
    "POST /api/ui/show-and-sells/we-owe/{weOweId}/release",
    "POST /api/ui/show-and-sells/we-owe/{weOweId}/fulfill",
    "POST /api/ui/show-and-sells/we-owe/{weOweId}/cancel",
    "GET /api/ui/show-and-sells/campaigns/{campaignId}/opportunities",
    "POST /api/ui/show-and-sells/campaigns/{campaignId}/opportunities/{showAndSellId}/slots/{slotId}/signup",
    "POST /api/ui/show-and-sells/campaigns/{campaignId}/opportunities/{showAndSellId}/slots/{slotId}/cancel",
    "GET /api/ui/show-and-sells/{showAndSellId}/shell",
    "GET /api/ui/show-and-sells/{showAndSellId}/slots",
    "POST /api/ui/show-and-sells/{showAndSellId}/settings",
    "POST /api/ui/show-and-sells/{showAndSellId}/cancel",
    "POST /api/ui/show-and-sells/{showAndSellId}/slots",
    "POST /api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups",
    "POST /api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/cancel",
    "POST /api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/signups/{profileId}/work",
    "GET /api/ui/show-and-sells/{showAndSellId}/allocations",
    "POST /api/ui/show-and-sells/{showAndSellId}/allocations",
    "GET /api/ui/show-and-sells/{showAndSellId}/sales",
    "GET /api/ui/show-and-sells/{showAndSellId}/print",
    "GET /api/ui/show-and-sells/{showAndSellId}/finalization",
)
def test_show_and_sell_auth_csrf_tenancy_read_collab_and_redaction(
    ctx: ShowAndSellLiveContext,
    admin_mfa: LiveUser,
) -> None:
    sc = ctx.setup_show_sell_scenario(seller_a="Alpha Visible", seller_b="Other Private Scout")
    other_admin = ctx.make_user()
    ctx.create_unit(other_admin)
    read_collab = ctx.make_user()
    unjoined_parent = ctx.make_user()
    ctx.share_profile(sc.inv.scout_parent, sc.inv.profile_id, read_collab, ["READ"])

    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 6)
    active_start = _iso_offset(-2)
    active_end = _iso_offset(2)
    sale_at = _iso_offset(-1)
    active_ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Active Booth",
        start_at=active_start,
        end_at=active_end,
        product_ids=[sc.inv.product_id],
        we_owe_enabled=True,
    )
    active_eid = str(active_ev["showAndSellId"])
    active_slot_id = str(active_ev["slots"][0]["slotId"])

    signup_b = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(active_eid)}/slots/{_seg(active_slot_id)}/signups",
        token=sc.inv.owner.id_token,
        body={"profileId": sc.scout_b_profile_id},
    )
    assert signup_b.status == 201, signup_b.raw

    sale_resp = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(active_eid)}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": int(signup_b.body["eventVersion"]),
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "buyerName": "Secret Booth Buyer",
            "buyerPhone": "3035550188",
            "buyerEmail": "booth-secret@example.com",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 2}],
        },
    )
    assert sale_resp.status == 201, sale_resp.raw
    sale_id = str(sale_resp.body["sale"]["saleId"])
    we_owe_id = str(sale_resp.body["createdWeOwe"][0]["weOweId"])
    ctx.track_we_owe(we_owe_id)

    event_ver_before = ctx._event_version(sc.inv.uc_id, active_eid)
    we_owe_ver_before = ctx._we_owe_version(sc.inv.uc_id, we_owe_id)

    admin_claims = _decode_jwt_payload(admin_mfa.id_token)
    assert admin_claims.get("mfa") is True, admin_claims
    assert "ADMIN" in admin_claims.get("cognito:groups", []), admin_claims

    admin_routes = _admin_route_matrix(
        sc,
        active_eid,
        active_slot_id,
        sale_id,
        we_owe_id,
        event_version=event_ver_before,
        we_owe_version=we_owe_ver_before,
        start_at=active_start,
        sale_at=sale_at,
    )
    participant_routes = _participant_route_matrix(sc, active_eid, active_slot_id)
    assert len(admin_routes) + len(participant_routes) == 45

    for tier, method, path, payload in (*admin_routes, *participant_routes):
        anon = _send_tiered(ctx, tier, method, path, payload=payload)
        assert anon.status == 401, f"Anonymous {method} {path} -> {anon.status}: {anon.raw}"
        wrong_use = _send_tiered(ctx, tier, method, path, token=sc.inv.owner.access_token, payload=payload)
        assert wrong_use.status == 401, f"Access-token {method} {path} -> {wrong_use.status}: {wrong_use.raw}"
        if method in _MUTATING_METHODS:
            no_csrf = _send_tiered(ctx, tier, method, path, token=sc.inv.owner.id_token, payload=payload, csrf=False)
            assert no_csrf.status == 403, f"No-CSRF {method} {path} -> {no_csrf.status}: {no_csrf.raw}"
            assert no_csrf.body["message"] == "Missing CSRF header", no_csrf.raw

    # SS-API-03 / SS-API-04: non-admin parent, cross-Unit admin, and global ADMIN without Unit grant all get 404.
    for tier, method, path, payload in admin_routes:
        for label, actor_token in (
            ("Scout parent", sc.inv.scout_parent.id_token),
            ("Cross-unit admin", other_admin.id_token),
            ("Global ADMIN", admin_mfa.id_token),
        ):
            denied = _send_tiered(ctx, tier, method, path, token=actor_token, payload=payload)
            assert denied.status == 404, f"{label} {method} {path} -> {denied.status}: {denied.raw}"
            assert denied.body["errorCode"] == "NOT_FOUND", denied.raw

    # READ collaborator denied 403 on participant opportunities and signup/cancel (REST v1 + HTMX UI).
    for tier, method, path, payload in participant_routes:
        denied_read = _send_tiered(ctx, tier, method, path, token=read_collab.id_token, payload=payload)
        assert denied_read.status == 403, f"READ collab {method} {path} -> {denied_read.status}: {denied_read.raw}"
        assert denied_read.body["errorCode"] == "FORBIDDEN", denied_read.raw

    # Parent cannot sign up or cancel another Scout's profile.
    other_signup = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(active_eid)}/slots/{_seg(active_slot_id)}/signups",
        token=sc.inv.scout_parent.id_token,
        body={"profileId": sc.scout_b_profile_id},
    )
    assert other_signup.status == 404, other_signup.raw
    other_cancel = ctx.request(
        "DELETE",
        f"/api/v1/show-and-sells/{_seg(active_eid)}/slots/{_seg(active_slot_id)}/signups/{_seg(sc.scout_b_profile_id)}",
        token=sc.inv.scout_parent.id_token,
    )
    assert other_cancel.status == 404, other_cancel.raw

    # Unjoined parent receives empty opportunities response with zero Unit leak.
    unjoined_cat = ctx.create_catalog(unjoined_parent)
    unjoined_prof = ctx.create_profile(unjoined_parent, seller_name="Solo Scout")
    unjoined_camp = ctx.create_campaign(
        unjoined_parent,
        str(unjoined_prof["profileId"]),
        str(unjoined_cat["catalogId"]),
    )
    unjoined_resp = ctx.request(
        "GET",
        f"/api/v1/show-and-sells/campaigns/{_seg(str(unjoined_camp['campaignId']))}/opportunities",
        token=unjoined_parent.id_token,
    )
    assert unjoined_resp.status == 200, unjoined_resp.raw
    _assert_no_store(unjoined_resp)
    assert unjoined_resp.body["joined"] is False
    assert unjoined_resp.body["unitCampaignId"] is None
    assert unjoined_resp.body["unitDisplayName"] is None
    assert unjoined_resp.body["events"] == []
    assert sc.inv.unit_id not in unjoined_resp.raw
    assert sc.inv.uc_id not in unjoined_resp.raw

    # Joined parent opportunities response must redact all admin/audit/buyer/cash/other-Scout PII.
    future_ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Future Booth",
        start_at=_iso_offset(24),
        end_at=_iso_offset(28),
        product_ids=[sc.inv.product_id],
    )
    opps_resp = ctx.request(
        "GET",
        f"/api/v1/show-and-sells/campaigns/{_seg(sc.inv.campaign_id)}/opportunities",
        token=sc.inv.scout_parent.id_token,
    )
    assert opps_resp.status == 200, opps_resp.raw
    _assert_no_store(opps_resp)
    assert opps_resp.body["joined"] is True
    event_ids = {ev["showAndSellId"] for ev in opps_resp.body["events"]}
    assert future_ev["showAndSellId"] in event_ids
    _assert_no_pii_in_json(
        opps_resp.body,
        _FORBIDDEN_OPP_KEYS,
        (
            "secret booth buyer",
            "3035550188",
            "5550188",
            "booth-secret@example.com",
            "other private scout",
            sc.scout_b_profile_id.lower(),
            sc.inv.owner.email.lower(),
            sc.inv.owner.account_id.lower(),
            sc.inv.owner.sub.lower(),
            sc.scout_b_parent.email.lower(),
            sc.scout_b_parent.sub.lower(),
        ),
    )

    # Confirm negative auth probes did NOT advance aggregate versions.
    assert ctx._event_version(sc.inv.uc_id, active_eid) == event_ver_before
    assert ctx._we_owe_version(sc.inv.uc_id, we_owe_id) == we_owe_ver_before


def test_show_and_sell_immediate_revocation_replay(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    unit_admin_2 = ctx.make_user()
    writer = ctx.make_user()
    uid_seg = _seg(sc.inv.unit_id)
    uc_seg = _seg(sc.inv.uc_id)

    invite = ctx.create_unit_invite(sc.inv.owner, sc.inv.unit_id, expiresInDays=7)
    redeemed = ctx.request(
        "POST",
        "/api/v1/units/invites/redeem",
        token=unit_admin_2.id_token,
        body={"inviteCode": invite["inviteCode"]},
    )
    assert redeemed.status == 200, redeemed.raw

    ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Revocation Booth",
        start_at=_iso_offset(24),
        end_at=_iso_offset(28),
        product_ids=[sc.inv.product_id],
    )
    eid = str(ev["showAndSellId"])
    slot_id = str(ev["slots"][0]["slotId"])

    ctx.share_profile(sc.inv.scout_parent, sc.inv.profile_id, writer, ["WRITE"])

    # Confirm granted actors succeed before revocation.
    assert (
        ctx.request("GET", f"/api/v1/show-and-sells/unit-campaigns/{uc_seg}", token=unit_admin_2.id_token).status == 200
    )
    assert ctx.request("GET", f"/api/v1/show-and-sells/{_seg(eid)}", token=unit_admin_2.id_token).status == 200
    assert (
        ctx.request(
            "GET",
            f"/api/v1/show-and-sells/campaigns/{_seg(sc.inv.campaign_id)}/opportunities",
            token=writer.id_token,
        ).status
        == 200
    )

    # Revoke UnitAdmin2 grant and downgrade WRITE share -> READ.
    revoked = ctx.request(
        "DELETE",
        f"/api/v1/units/{uid_seg}/admins/{_seg(unit_admin_2.account_id)}",
        token=sc.inv.owner.id_token,
    )
    assert revoked.status == 200 and revoked.body["deleted"] is True, revoked.raw

    deleted_share = ctx.request(
        "DELETE",
        f"/api/v1/profiles/{_seg(sc.inv.profile_id)}/shares/{_seg(writer.account_id)}",
        token=sc.inv.scout_parent.id_token,
    )
    assert deleted_share.status == 200, deleted_share.raw
    ctx.share_profile(sc.inv.scout_parent, sc.inv.profile_id, writer, ["READ"])

    # Immediately replay still-valid Cognito JWTs against REST v1.
    assert (
        ctx.request("GET", f"/api/v1/show-and-sells/unit-campaigns/{uc_seg}", token=unit_admin_2.id_token).status == 404
    )
    assert ctx.request("GET", f"/api/v1/show-and-sells/{_seg(eid)}", token=unit_admin_2.id_token).status == 404
    assert (
        ctx.request(
            "PATCH",
            f"/api/v1/show-and-sells/{_seg(eid)}",
            token=unit_admin_2.id_token,
            body={"expectedVersion": 1, "locationName": "Should Fail"},
        ).status
        == 404
    )
    assert (
        ctx.request(
            "GET",
            f"/api/v1/show-and-sells/campaigns/{_seg(sc.inv.campaign_id)}/opportunities",
            token=writer.id_token,
        ).status
        == 403
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{_seg(eid)}/slots/{_seg(slot_id)}/signups",
            token=writer.id_token,
            body={"profileId": sc.inv.profile_id},
        ).status
        == 403
    )


def test_ss_api_01_overlapping_allocation_race(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 4)

    ev_a = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Overlap A",
        start_at=_iso_offset(24),
        end_at=_iso_offset(28),
        product_ids=[sc.inv.product_id],
    )
    ev_b = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Overlap B",
        start_at=_iso_offset(25),
        end_at=_iso_offset(29),
        product_ids=[sc.inv.product_id],
    )
    ev_seq = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Sequential Later",
        start_at=_iso_offset(30),
        end_at=_iso_offset(34),
        product_ids=[sc.inv.product_id],
    )

    barrier = threading.Barrier(2)

    def _allocate(event_id: str) -> Any:
        barrier.wait()
        return ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{_seg(event_id)}/allocations",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 1, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 3}]},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_a = pool.submit(_allocate, str(ev_a["showAndSellId"]))
        f_b = pool.submit(_allocate, str(ev_b["showAndSellId"]))
        r_a, r_b = f_a.result(), f_b.result()

    assert sorted([r_a.status, r_b.status]) == [200, 409], (r_a.raw, r_b.raw)
    loser_resp = r_a if r_a.status == 409 else r_b
    loser_eid = str(ev_a["showAndSellId"]) if r_a.status == 409 else str(ev_b["showAndSellId"])
    assert loser_resp.body["errorCode"] == "CONFLICT", loser_resp.raw
    assert loser_resp.body["error"]["details"]["subcode"] in {"CONCURRENT_OVER_ASSIGNMENT", "VERSION_MISMATCH"}

    # Deterministic replay against loser confirms concurrent over-assignment rejection.
    retry_loser = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{_seg(loser_eid)}/allocations",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 3}]},
    )
    assert retry_loser.status == 409, retry_loser.raw
    assert retry_loser.body["error"]["details"]["subcode"] == "CONCURRENT_OVER_ASSIGNMENT", retry_loser.raw

    # Non-overlapping sequential event succeeds with SEQUENTIAL_OVER_ASSIGNMENT warning.
    seq_resp = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{_seg(str(ev_seq['showAndSellId']))}/allocations",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 3}]},
    )
    assert seq_resp.status == 200, seq_resp.raw
    assert seq_resp.body["warnings"][0]["code"] == "SEQUENTIAL_OVER_ASSIGNMENT", seq_resp.raw


def test_ss_api_02_last_unit_sale_race(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 2)
    sale_at = _iso_offset(-1)
    ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Last Unit Booth",
        start_at=_iso_offset(-2),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
        we_owe_enabled=False,
    )
    eid = str(ev["showAndSellId"])
    eid_seg = _seg(eid)

    alloc = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{eid_seg}/allocations",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 2}]},
    )
    assert alloc.status == 200, alloc.raw

    first_sale = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{eid_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 2,
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert first_sale.status == 201, first_sale.raw

    barrier = threading.Barrier(2)

    def _sell_last() -> Any:
        barrier.wait()
        return ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{eid_seg}/sales",
            token=sc.inv.owner.id_token,
            body={
                "expectedVersion": 3,
                "saleAt": sale_at,
                "paymentMethod": "Cash",
                "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_sell_last)
        f2 = pool.submit(_sell_last)
        r1, r2 = f1.result(), f2.result()

    assert sorted([r1.status, r2.status]) == [201, 409], (r1.raw, r2.raw)
    loser = r1 if r1.status == 409 else r2
    assert loser.body["errorCode"] == "CONFLICT", loser.raw

    detail = ctx.request("GET", f"/api/v1/show-and-sells/{eid_seg}", token=sc.inv.owner.id_token)
    assert detail.status == 200, detail.raw
    assert detail.body["allocations"][0]["remainingQty"] == 0

    inv_after = ctx.request(
        "GET",
        f"/api/v1/inventory/unit-campaigns/{_seg(sc.inv.uc_id)}",
        token=sc.inv.owner.id_token,
    )
    assert inv_after.status == 200, inv_after.raw
    prod = _find_product(inv_after.body, sc.inv.product_id)
    assert prod["kernelPhysicalQty"] == 0
    assert prod["kernelPhysicalQty"] >= 0

    over_sell = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{eid_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 4,
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert over_sell.status == 409, over_sell.raw
    assert over_sell.body["error"]["details"]["subcode"] == "EXCEEDS_REMAINING_ALLOCATION", over_sell.raw


def test_capacity_one_and_cross_unit_overlap_signup_races(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    s1_start = _iso_offset(24)
    s1_end = _iso_offset(26)
    ev_cap = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="One Seat Booth",
        start_at=s1_start,
        end_at=s1_end,
        product_ids=[sc.inv.product_id],
        slots=[{"label": "Solo", "startAt": s1_start, "endAt": s1_end, "capacity": 1}],
    )
    cap_eid = str(ev_cap["showAndSellId"])
    cap_slot_id = str(ev_cap["slots"][0]["slotId"])

    cap_barrier = threading.Barrier(2)

    def _race_cap(token: str, profile_id: str) -> Any:
        cap_barrier.wait()
        return ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{_seg(cap_eid)}/slots/{_seg(cap_slot_id)}/signups",
            token=token,
            body={"profileId": profile_id},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_a = pool.submit(_race_cap, sc.inv.scout_parent.id_token, sc.inv.profile_id)
        f_b = pool.submit(_race_cap, sc.scout_b_parent.id_token, sc.scout_b_profile_id)
        r_a, r_b = f_a.result(), f_b.result()

    assert sorted([r_a.status, r_b.status]) == [201, 409], (r_a.raw, r_b.raw)
    cap_detail = ctx.request("GET", f"/api/v1/show-and-sells/{_seg(cap_eid)}", token=sc.inv.owner.id_token)
    assert cap_detail.status == 200, cap_detail.raw
    assert cap_detail.body["event"]["slots"][0]["activeCount"] == 1

    # Cross-Unit overlap race for the same Scout profile joined to two Units.
    unit2_owner = ctx.make_user()
    unit2 = ctx.create_unit(unit2_owner)
    cat2 = ctx.create_catalog(unit2_owner)
    uc2 = ctx.create_unit_campaign(unit2_owner, str(unit2["unitId"]), str(cat2["catalogId"]))
    uc2_id = str(uc2["unitCampaignId"])
    ctx.join_scout(sc.scout_b_parent, str(uc2["joinCode"]), sc.scout_b_profile_id)

    u1_start, u1_end = _iso_offset(40), _iso_offset(44)
    u2_start, u2_end = _iso_offset(41), _iso_offset(45)
    ev_u1 = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Unit 1 Overlap",
        start_at=u1_start,
        end_at=u1_end,
        product_ids=[sc.inv.product_id],
        slots=[{"label": "U1", "startAt": u1_start, "endAt": u1_end, "capacity": 2}],
    )
    ev_u2 = ctx.create_event(
        unit2_owner,
        uc2_id,
        location_name="Unit 2 Overlap",
        start_at=u2_start,
        end_at=u2_end,
        product_ids=[str(cat2["products"][0]["productId"])],
        slots=[{"label": "U2", "startAt": u2_start, "endAt": u2_end, "capacity": 2}],
    )

    cross_barrier = threading.Barrier(2)

    def _race_cross(event: dict[str, Any]) -> Any:
        eid = str(event["showAndSellId"])
        sid = str(event["slots"][0]["slotId"])
        cross_barrier.wait()
        return ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{_seg(eid)}/slots/{_seg(sid)}/signups",
            token=sc.scout_b_parent.id_token,
            body={"profileId": sc.scout_b_profile_id},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fu1 = pool.submit(_race_cross, ev_u1)
        fu2 = pool.submit(_race_cross, ev_u2)
        ru1, ru2 = fu1.result(), fu2.result()

    assert sorted([ru1.status, ru2.status]) == [201, 409], (ru1.raw, ru2.raw)
    winner_end = u1_end if ru1.status == 201 else u2_end
    adj_end = (datetime.fromisoformat(winner_end.replace("Z", "+00:00")) + timedelta(hours=2)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    ev_adj = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Adjacent Slot Booth",
        start_at=winner_end,
        end_at=adj_end,
        product_ids=[sc.inv.product_id],
        slots=[{"label": "Adjacent", "startAt": winner_end, "endAt": adj_end, "capacity": 2}],
    )
    adj_resp = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(str(ev_adj['showAndSellId']))}/slots/{_seg(str(ev_adj['slots'][0]['slotId']))}/signups",
        token=sc.scout_b_parent.id_token,
        body={"profileId": sc.scout_b_profile_id},
    )
    assert adj_resp.status == 201, adj_resp.raw


def test_ss_api_05_idempotent_sale_and_finalize_replay(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 5)
    sale_at = _iso_offset(-1)
    ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Idem Booth",
        start_at=_iso_offset(-3),
        end_at=_iso_offset(1),
        product_ids=[sc.inv.product_id],
        split_method="EQUAL",
    )
    eid = str(ev["showAndSellId"])
    eid_seg = _seg(eid)
    slot_id = str(ev["slots"][0]["slotId"])

    signup = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{eid_seg}/slots/{_seg(slot_id)}/signups",
        token=sc.inv.owner.id_token,
        body={"profileId": sc.inv.profile_id},
    )
    assert signup.status == 201, signup.raw
    work = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{eid_seg}/slots/{_seg(slot_id)}/signups/{_seg(sc.inv.profile_id)}/work",
        token=sc.inv.owner.id_token,
        body={"actualMinutes": 60, "expectedVersion": 1},
    )
    assert work.status == 200, work.raw

    alloc = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{eid_seg}/allocations",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 2, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 4}]},
    )
    assert alloc.status == 200, alloc.raw

    sale_key = ctx.track_ledger_idempotency(
        sc.inv.owner.account_id,
        "createSale",
        sc.inv.uc_id,
        f"sale-idem-{uuid.uuid4().hex}",
    )
    sale_payload = {
        "expectedVersion": 3,
        "saleAt": sale_at,
        "paymentMethod": "Cash",
        "idempotencyKey": sale_key,
        "items": [{"productId": sc.inv.product_id, "immediateQty": 2, "weOweQty": 0}],
    }
    sale_barrier = threading.Barrier(2)

    def _post_sale() -> Any:
        sale_barrier.wait()
        return ctx.request(
            "POST", f"/api/v1/show-and-sells/{eid_seg}/sales", token=sc.inv.owner.id_token, body=sale_payload
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        sf1 = pool.submit(_post_sale)
        sf2 = pool.submit(_post_sale)
        sr1, sr2 = sf1.result(), sf2.result()

    assert sr1.status == 201 and sr2.status == 201, (sr1.raw, sr2.raw)
    assert sr1.body["sale"]["saleId"] == sr2.body["sale"]["saleId"]

    inv_mid = ctx.request("GET", f"/api/v1/inventory/unit-campaigns/{_seg(sc.inv.uc_id)}", token=sc.inv.owner.id_token)
    assert inv_mid.status == 200, inv_mid.raw
    assert _find_product(inv_mid.body, sc.inv.product_id)["kernelPhysicalQty"] == 3

    fin_key = ctx.track_ledger_idempotency(
        sc.inv.owner.account_id,
        "finalizeShowAndSell",
        sc.inv.uc_id,
        f"fin-idem-{uuid.uuid4().hex}",
    )
    fin_payload = {
        "expectedVersion": 4,
        "returnsByProductId": [{"productId": sc.inv.product_id, "actualReturnQty": 2}],
        "actualCashCents": 4000,
        "idempotencyKey": fin_key,
    }
    fin_barrier = threading.Barrier(2)

    def _post_finalize() -> Any:
        fin_barrier.wait()
        return ctx.request(
            "POST", f"/api/v1/show-and-sells/{eid_seg}/finalize", token=sc.inv.owner.id_token, body=fin_payload
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        ff1 = pool.submit(_post_finalize)
        ff2 = pool.submit(_post_finalize)
        fr1, fr2 = ff1.result(), ff2.result()

    assert fr1.status == 200 and fr2.status == 200, (fr1.raw, fr2.raw)
    assert fr1.body["finalization"]["finalizationId"] == fr2.body["finalization"]["finalizationId"]

    credit_row = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"CREDIT_SUMMARY#{sc.inv.campaign_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(credit_row["approvedAmountCents"]) == 4000


def test_reopen_02_deferred_stock_and_auto_reduction(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 4)

    morning_start = _iso_offset(-6)
    morning_end = _iso_offset(-3)
    morning_sale_at = _iso_offset(-5)
    morning = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Morning Booth",
        start_at=morning_start,
        end_at=morning_end,
        product_ids=[sc.inv.product_id],
        split_method="EQUAL",
    )
    afternoon = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Afternoon Booth",
        start_at=_iso_offset(2),
        end_at=_iso_offset(5),
        product_ids=[sc.inv.product_id],
    )
    m_id = str(morning["showAndSellId"])
    m_seg = _seg(m_id)
    m_slot = str(morning["slots"][0]["slotId"])
    a_id = str(afternoon["showAndSellId"])
    a_seg = _seg(a_id)

    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{m_seg}/allocations",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 1, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 3}]},
        ).status
        == 200
    )
    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{a_seg}/allocations",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 1, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 3}]},
        ).status
        == 200
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{m_seg}/slots/{_seg(m_slot)}/signups",
            token=sc.inv.owner.id_token,
            body={"profileId": sc.inv.profile_id},
        ).status
        == 201
    )
    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{m_seg}/slots/{_seg(m_slot)}/signups/{_seg(sc.inv.profile_id)}/work",
            token=sc.inv.owner.id_token,
            body={"actualMinutes": 60, "expectedVersion": 1},
        ).status
        == 200
    )
    sale1 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{m_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 3,
            "saleAt": morning_sale_at,
            "paymentMethod": "Cash",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert sale1.status == 201, sale1.raw

    fin1 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{m_seg}/finalize",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 4,
            "returnsByProductId": [{"productId": sc.inv.product_id, "actualReturnQty": 1}],
            "actualCashCents": 4000,
        },
    )
    assert fin1.status == 200, fin1.raw
    fin1_id = str(fin1.body["finalization"]["finalizationId"])
    assert fin1.body["warnings"][0]["code"] == "AUTOMATIC_ALLOCATION_REDUCTION"
    assert (fin1.body["warnings"][0]["previousRemainingQty"], fin1.body["warnings"][0]["newRemainingQty"]) == (3, 2)

    aft_alloc = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"ALLOC#{sc.inv.product_id}#{a_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(aft_alloc["remainingQty"]) == 2

    bal_before_reopen = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(bal_before_reopen["kernelPhysicalQty"]) == 2
    movs_before_reopen = _query_all(
        ctx.ledger_table(),
        KeyConditionExpression=Key("pk").eq(sc.inv.uc_id) & Key("sk").begins_with("MOV#"),
        ConsistentRead=True,
    )

    reopened = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{m_seg}/reopen",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 5, "reason": "Add missed cash sale"},
    )
    assert reopened.status == 200, reopened.raw
    assert reopened.body["event"]["status"] == "REOPENED"
    assert reopened.body["suspendedFinalization"]["status"] == "SUSPENDED"

    credit_after_reopen = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"CREDIT_SUMMARY#{sc.inv.campaign_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(credit_after_reopen["approvedAmountCents"]) == 0

    bal_after_reopen = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(bal_after_reopen["kernelPhysicalQty"]) == 2
    assert int(bal_after_reopen["version"]) == int(bal_before_reopen["version"])

    # Modify sale while REOPENED: BAL# remains untouched.
    sale2 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{m_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 6,
            "saleAt": morning_sale_at,
            "paymentMethod": "Cash",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
        },
    )
    assert sale2.status == 201, sale2.raw
    bal_while_reopened = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(bal_while_reopened["kernelPhysicalQty"]) == 2
    assert int(bal_while_reopened["version"]) == int(bal_before_reopen["version"])

    movs_while_reopened = _query_all(
        ctx.ledger_table(),
        KeyConditionExpression=Key("pk").eq(sc.inv.uc_id) & Key("sk").begins_with("MOV#"),
        ConsistentRead=True,
    )
    assert len(movs_while_reopened) == len(movs_before_reopen)

    # Re-finalize applies single net stock delta (-1) and marks prior snapshot SUPERSEDED.
    fin2 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{m_seg}/finalize",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 7,
            "returnsByProductId": [{"productId": sc.inv.product_id, "actualReturnQty": 0}],
            "actualCashCents": 6000,
        },
    )
    assert fin2.status == 200, fin2.raw
    assert fin2.body["finalization"]["versionNumber"] == 2

    bal_final = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(bal_final["kernelPhysicalQty"]) == 1
    assert int(bal_final["version"]) == int(bal_before_reopen["version"]) + 1

    fin1_row = ctx.ledger_table().get_item(Key={"pk": sc.inv.uc_id, "sk": fin1_id}, ConsistentRead=True)["Item"]
    assert fin1_row["status"] == "SUPERSEDED"

    credit_final = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"CREDIT_SUMMARY#{sc.inv.campaign_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(credit_final["approvedAmountCents"]) == 6000


def test_we_owe_lifecycle_cancel_rules_price_rejection_and_ui_xss(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 5)
    sale_at = _iso_offset(-1)

    ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name=XSS_PAYLOAD,
        address=XSS_PAYLOAD,
        start_at=_iso_offset(-2),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
        slots=[{"label": XSS_PAYLOAD, "startAt": _iso_offset(-2), "endAt": _iso_offset(2), "capacity": 4}],
        we_owe_enabled=True,
    )
    eid = str(ev["showAndSellId"])
    eid_seg = _seg(eid)

    # Reject event cancel after startAt (409).
    late_cancel = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{eid_seg}/cancel",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "reason": "Too late"},
    )
    assert late_cancel.status == 409, late_cancel.raw
    assert late_cancel.body["error"]["details"]["subcode"] == "EVENT_ALREADY_STARTED", late_cancel.raw

    # Reject client-supplied price fields (400).
    for bad_sale_body in (
        {
            "expectedVersion": 1,
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "totalCents": 1,
            "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
        },
        {
            "expectedVersion": 1,
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0, "priceCents": 1}],
        },
    ):
        rejected = ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{eid_seg}/sales",
            token=sc.inv.owner.id_token,
            body=bad_sale_body,
        )
        assert rejected.status == 400, rejected.raw
        assert rejected.body["errorCode"] == "INVALID_INPUT", rejected.raw

    # Create We Owe sale of 4 units with XSS buyerName.
    sale = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{eid_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 1,
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "buyerName": XSS_PAYLOAD,
            "items": [{"productId": sc.inv.product_id, "immediateQty": 0, "weOweQty": 4}],
        },
    )
    assert sale.status == 201, sale.raw
    wid = str(sale.body["createdWeOwe"][0]["weOweId"])
    ctx.track_we_owe(wid)
    wid_seg = _seg(wid)

    # Reserve 3, release 1 -> reserved=2, uncovered=2.
    reserved = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/reserve",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "quantity": 3},
    )
    assert reserved.status == 200, reserved.raw
    assert reserved.body["obligation"]["reservedQty"] == 3

    released = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/release",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 2, "quantity": 1},
    )
    assert released.status == 200, released.raw
    assert released.body["obligation"]["reservedQty"] == 2

    # Fulfill 2 from KERNEL_STOCK, fulfill 1 from EXTERNAL_COUNCIL, cancel remaining 1 -> CLOSED.
    ful_kernel = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 3, "quantity": 2, "source": "KERNEL_STOCK"},
    )
    assert ful_kernel.status == 200, ful_kernel.raw
    assert ful_kernel.body["obligation"]["fulfilledQty"] == 2
    assert ful_kernel.body["balance"]["kernelPhysicalQty"] == 3

    ful_ext = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 4, "quantity": 1, "source": "EXTERNAL_COUNCIL"},
    )
    assert ful_ext.status == 200, ful_ext.raw
    assert ful_ext.body["obligation"]["fulfilledQty"] == 3

    cancelled_ow = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/cancel",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 5, "quantity": 1, "reason": "Buyer reduced order"},
    )
    assert cancelled_ow.status == 200, cancelled_ow.raw
    assert cancelled_ow.body["obligation"]["status"] == "CLOSED"
    assert cancelled_ow.body["obligation"]["cancelledQty"] == 1

    # Future SCHEDULED event can be cancelled before startAt and renders XSS safely in UI.
    future_ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name=XSS_PAYLOAD,
        address=XSS_PAYLOAD,
        start_at=_iso_offset(24),
        end_at=_iso_offset(28),
        product_ids=[sc.inv.product_id],
        slots=[{"label": XSS_PAYLOAD, "startAt": _iso_offset(24), "endAt": _iso_offset(28), "capacity": 2}],
    )
    future_eid_seg = _seg(str(future_ev["showAndSellId"]))

    # Verify HTML XSS auto-escape and Cache-Control: no-store across all UI GET views.
    uc_seg = _seg(sc.inv.uc_id)
    ui_get_paths = (
        (f"/api/ui/show-and-sells/unit-campaigns/{uc_seg}", sc.inv.owner.id_token),
        (f"/api/ui/show-and-sells/unit-campaigns/{uc_seg}/we-owe", sc.inv.owner.id_token),
        (f"/api/ui/show-and-sells/campaigns/{_seg(sc.inv.campaign_id)}/opportunities", sc.inv.scout_parent.id_token),
        (f"/api/ui/show-and-sells/{eid_seg}/shell", sc.inv.owner.id_token),
        (f"/api/ui/show-and-sells/{eid_seg}/slots", sc.inv.owner.id_token),
        (f"/api/ui/show-and-sells/{eid_seg}/allocations", sc.inv.owner.id_token),
        (f"/api/ui/show-and-sells/{eid_seg}/sales", sc.inv.owner.id_token),
        (f"/api/ui/show-and-sells/{eid_seg}/print", sc.inv.owner.id_token),
        (f"/api/ui/show-and-sells/{eid_seg}/finalization", sc.inv.owner.id_token),
    )
    for path, token in ui_get_paths:
        html_resp = _form_request(ctx, "GET", path, token=token)
        _assert_html_ok(html_resp)
        _assert_no_store(html_resp)
        assert XSS_PAYLOAD not in html_resp.raw, f"Unescaped XSS payload on {path}"
        if path.endswith(
            ("/unit-campaigns/" + uc_seg, "/we-owe", "/opportunities", "/shell", "/slots", "/sales", "/print")
        ):
            assert XSS_ESCAPED in html_resp.raw, f"Expected escaped XSS payload on {path}"

    # Cancel future event cleanly before startAt.
    cancelled_ev = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{future_eid_seg}/cancel",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "reason": "Weather cancellation"},
    )
    assert cancelled_ev.status == 200, cancelled_ev.raw
    assert cancelled_ev.body["event"]["status"] == "CANCELLED"
