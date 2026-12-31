# cspell:ignore collab movs opps
from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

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
            {"expectedVersion": we_owe_version, "quantity": 1, "source": "COUNCIL_DIRECT"},
        ),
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
            "POST",
            f"{v1_ss}/{eid_seg}/slots/bulk",
            {"expectedVersion": event_version, "durationMinutes": 60, "capacity": 2},
        ),
        (
            "v1",
            "POST",
            f"{v1_ss}/{eid_seg}/slots",
            {"expectedVersion": event_version, "startAt": start_at, "endAt": sale_at, "capacity": 2},
        ),
        ("v1", "DELETE", f"{v1_ss}/{eid_seg}/slots/{sid_seg}", {"expectedVersion": event_version}),
        (
            "v1",
            "POST",
            f"{v1_ss}/{eid_seg}/work",
            {
                "expectedVersion": event_version,
                "entries": [{"profileId": sc.inv.profile_id, "slotId": slot_id, "actualMinutes": 30}],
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
                "reason": "Probe correction",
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
            {"expectedVersion": str(we_owe_version), "quantity": "1", "source": "COUNCIL_DIRECT"},
        ),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/shell", None),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/slots", None),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/settings", {"expectedVersion": str(event_version), "locationName": "Probe"}),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/cancel", {"expectedVersion": str(event_version), "reason": "Probe cancel"}),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/slots", {"expectedVersion": str(event_version), "slotsJson": "[]"}),
        (
            "ui",
            "POST",
            f"{ui_ss}/{eid_seg}/slots/bulk",
            {"expectedVersion": str(event_version), "durationMinutes": "60", "capacity": "2"},
        ),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/slots/{sid_seg}/delete", {"expectedVersion": str(event_version)}),
        ("ui", "GET", f"{ui_ss}/{eid_seg}/work", None),
        ("ui", "POST", f"{ui_ss}/{eid_seg}/work", {"expectedVersion": str(event_version)}),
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
        (
            "ui",
            "POST",
            f"/api/ui/show-and-sells/hub/{eid_seg}/slots/{sid_seg}/signup",
            {"profileId": sc.inv.profile_id},
        ),
        (
            "ui",
            "POST",
            f"/api/ui/show-and-sells/hub/{eid_seg}/slots/{sid_seg}/cancel",
            {"profileId": sc.inv.profile_id},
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
    "GET /api/v1/show-and-sells/{showAndSellId}",
    "PATCH /api/v1/show-and-sells/{showAndSellId}",
    "POST /api/v1/show-and-sells/{showAndSellId}/cancel",
    "PUT /api/v1/show-and-sells/{showAndSellId}/slots",
    "POST /api/v1/show-and-sells/{showAndSellId}/slots/bulk",
    "POST /api/v1/show-and-sells/{showAndSellId}/slots",
    "DELETE /api/v1/show-and-sells/{showAndSellId}/slots/{slotId}",
    "POST /api/v1/show-and-sells/{showAndSellId}/work",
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
    "GET /api/ui/show-and-sells/hub/{showAndSellId}",
    "POST /api/ui/show-and-sells/hub/{showAndSellId}/slots/{slotId}/signup",
    "POST /api/ui/show-and-sells/hub/{showAndSellId}/slots/{slotId}/cancel",
    "GET /api/ui/show-and-sells/{showAndSellId}/shell",
    "GET /api/ui/show-and-sells/{showAndSellId}/slots",
    "POST /api/ui/show-and-sells/{showAndSellId}/settings",
    "POST /api/ui/show-and-sells/{showAndSellId}/cancel",
    "POST /api/ui/show-and-sells/{showAndSellId}/slots",
    "POST /api/ui/show-and-sells/{showAndSellId}/slots/bulk",
    "POST /api/ui/show-and-sells/{showAndSellId}/slots/{slotId}/delete",
    "GET /api/ui/show-and-sells/{showAndSellId}/work",
    "POST /api/ui/show-and-sells/{showAndSellId}/work",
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

    alloc_resp = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{_seg(active_eid)}/allocations",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": ctx._event_version(sc.inv.uc_id, active_eid),
            "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 3}],
        },
    )
    assert alloc_resp.status == 200, alloc_resp.raw

    sale_resp = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(active_eid)}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": ctx._event_version(sc.inv.uc_id, active_eid),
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
    assert len(admin_routes) + len(participant_routes) == 50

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
            if tier == "ui" and path.endswith("/shell"):
                assert denied.headers.get("x-kw-swap-404") == "1" and "Not Found" in denied.raw, denied.raw
            else:
                assert denied.body["errorCode"] == "NOT_FOUND", denied.raw

    # READ collaborator denied 403 on v1 opportunities and HTMX UI hub signup/cancel.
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
    cross_loser = ru1 if ru1.status == 409 else ru2
    assert cross_loser.body["errorCode"] == "CONFLICT", cross_loser.raw
    assert cross_loser.body["error"]["details"]["subcode"] in (
        "SCOUT_SCHEDULE_CONFLICT",
        "VERSION_MISMATCH",
    ), cross_loser.raw
    assert "conflictEventId" not in cross_loser.body["error"]["details"], cross_loser.raw

    # Deterministic sequential cross-Unit overlap check asserts SCOUT_SCHEDULE_CONFLICT without conflictEventId.
    loser_event = ev_u2 if ru1.status == 201 else ev_u1
    seq_cross_resp = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(str(loser_event['showAndSellId']))}"
        f"/slots/{_seg(str(loser_event['slots'][0]['slotId']))}/signups",
        token=sc.scout_b_parent.id_token,
        body={"profileId": sc.scout_b_profile_id},
    )
    assert seq_cross_resp.status == 409, seq_cross_resp.raw
    assert seq_cross_resp.body["error"]["details"]["subcode"] == "SCOUT_SCHEDULE_CONFLICT", seq_cross_resp.raw
    assert "conflictEventId" not in seq_cross_resp.body["error"]["details"], seq_cross_resp.raw

    winner_event = ev_u1 if ru1.status == 201 else ev_u2
    winner_owner = sc.inv.owner if ru1.status == 201 else unit2_owner
    winner_uc_id = sc.inv.uc_id if ru1.status == 201 else uc2_id
    winner_prod_id = sc.inv.product_id if ru1.status == 201 else str(cat2["products"][0]["productId"])
    winner_start = u1_start if ru1.status == 201 else u2_start
    winner_end = u1_end if ru1.status == 201 else u2_end
    ev_same_unit = ctx.create_event(
        winner_owner,
        winner_uc_id,
        location_name="Same Unit Overlap",
        start_at=winner_start,
        end_at=winner_end,
        product_ids=[winner_prod_id],
        slots=[{"label": "SameUnit", "startAt": winner_start, "endAt": winner_end, "capacity": 2}],
    )
    same_unit_resp = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(str(ev_same_unit['showAndSellId']))}"
        f"/slots/{_seg(str(ev_same_unit['slots'][0]['slotId']))}/signups",
        token=sc.scout_b_parent.id_token,
        body={"profileId": sc.scout_b_profile_id},
    )
    assert same_unit_resp.status == 409, same_unit_resp.raw
    assert same_unit_resp.body["error"]["details"]["subcode"] == "SCOUT_SCHEDULE_CONFLICT", same_unit_resp.raw
    assert same_unit_resp.body["error"]["details"]["conflictEventId"] == str(winner_event["showAndSellId"]), (
        same_unit_resp.raw
    )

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
    sale_at = _iso_offset(-3)
    ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Idem Booth",
        start_at=_iso_offset(-4),
        end_at=_iso_offset(-2),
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
    assert int(aft_alloc["allocatedQty"]) == 3
    assert int(aft_alloc["releasedQty"]) == 1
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

    # Phase 9: unlocked ACTIVE events can be cancelled after startAt with a blank/optional reason.
    active_cancel_ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Unlocked Cancel Booth",
        start_at=_iso_offset(-2),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
    )
    cancel_blank = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(str(active_cancel_ev['showAndSellId']))}/cancel",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "reason": "   "},
    )
    assert cancel_blank.status == 200, cancel_blank.raw
    assert cancel_blank.body["event"]["status"] == "CANCELLED", cancel_blank.raw
    assert not cancel_blank.body["event"].get("cancellationReason"), cancel_blank.raw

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

    # Cancel with active sales / open We Owe is refused with 409.
    blocked_cancel = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{eid_seg}/cancel",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": ctx._event_version(sc.inv.uc_id, eid)},
    )
    assert blocked_cancel.status == 409, blocked_cancel.raw

    # Fulfill 2 from RESERVED_KERNEL and 1 from COUNCIL_DIRECT, then close remainder via sale correction.
    ful_kernel = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 3, "quantity": 2, "source": "RESERVED_KERNEL"},
    )
    assert ful_kernel.status == 200, ful_kernel.raw
    assert ful_kernel.body["obligation"]["fulfilledQty"] == 2
    assert ful_kernel.body["balance"]["kernelPhysicalQty"] == 3

    ful_ext = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 4, "quantity": 1, "source": "COUNCIL_DIRECT"},
    )
    assert ful_ext.status == 200, ful_ext.raw
    assert ful_ext.body["obligation"]["fulfilledQty"] == 3

    # Retired standalone We Owe cancel endpoints return 404 on both v1 and UI tiers.
    retired_v1_cancel = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/cancel",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 5, "quantity": 1},
    )
    assert retired_v1_cancel.status == 404, retired_v1_cancel.raw
    retired_ui_cancel = _form_request(
        ctx,
        "POST",
        f"/api/ui/show-and-sells/we-owe/{wid_seg}/cancel",
        token=sc.inv.owner.id_token,
        form={"expectedVersion": "5", "quantity": "1"},
    )
    assert retired_ui_cancel.status == 404, retired_ui_cancel.raw

    sale_obj = sale.body["sale"]
    line_id = str(sale_obj["lineItems"][0]["lineItemId"])
    corrected = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{eid_seg}/sales/{_seg(str(sale_obj['saleId']))}",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": ctx._event_version(sc.inv.uc_id, eid),
            "reason": "Buyer reduced order",
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "buyerName": XSS_PAYLOAD,
            "items": [{"lineItemId": line_id, "productId": sc.inv.product_id, "immediateQty": 0, "weOweQty": 3}],
        },
    )
    assert corrected.status == 200, corrected.raw
    ow_closed_row = ctx.ledger_table().get_item(Key={"pk": sc.inv.uc_id, "sk": wid}, ConsistentRead=True)["Item"]
    assert ow_closed_row["status"] == "CLOSED" and int(ow_closed_row["remainingQty"]) == 0, ow_closed_row
    assert int(ow_closed_row["fulfilledQty"]) == 3, ow_closed_row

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
        ("/api/ui/show-and-sells/hub", sc.inv.scout_parent.id_token),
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
        if path.endswith("/print"):
            assert "\\u003cscript\\u003ealert(1)\\u003c/script\\u003e" in html_resp.raw, (
                f"Expected JSON-escaped XSS payload on {path}"
            )
        elif path.endswith(("/unit-campaigns/" + uc_seg, "/we-owe", "/hub", "/shell", "/slots", "/sales")):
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


def test_we_owe_phase8_unassigned_reserve_and_external_source_rules(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 10)
    sale_at = _iso_offset(-1)

    ev = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="We Owe Phase8 Market",
        start_at=_iso_offset(-2),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
        slots=[{"label": "Shift P8", "startAt": _iso_offset(-2), "endAt": _iso_offset(2), "capacity": 4}],
        we_owe_enabled=True,
    )
    sale = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(str(ev['showAndSellId']))}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 1,
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "buyerName": "Phase8 We Owe Buyer",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 0, "weOweQty": 6}],
        },
    )
    assert sale.status == 201, sale.raw
    wid = str(sale.body["createdWeOwe"][0]["weOweId"])
    ctx.track_we_owe(wid)
    wid_seg = _seg(wid)
    pid = sc.inv.product_id
    uc_id = sc.inv.uc_id
    owner_token = sc.inv.owner.id_token

    alloc_sk = f"ALLOC#{pid}#EVENT#alloc-we-owe-phase8-reserve"
    ctx.ledger_table().put_item(
        Item={
            "pk": uc_id,
            "sk": alloc_sk,
            "productId": pid,
            "status": "OPEN",
            "remainingQty": 6,
            "version": 1,
        }
    )
    ctx.ledger_keys.add((uc_id, alloc_sk))

    reserve_over_unassigned = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/reserve",
        token=owner_token,
        body={"expectedVersion": 1, "quantity": 5},
    )
    assert reserve_over_unassigned.status == 409, reserve_over_unassigned.raw
    assert reserve_over_unassigned.body["errorCode"] == "CONFLICT"
    assert reserve_over_unassigned.body["error"]["details"]["subcode"] == "INSUFFICIENT_UNASSIGNED_STOCK", (
        reserve_over_unassigned.raw
    )

    uc_we_owe_url = f"/api/v1/show-and-sells/unit-campaigns/{_seg(uc_id)}/we-owe"
    listed_after_fail = ctx.request("GET", uc_we_owe_url, token=owner_token)
    assert listed_after_fail.status == 200, listed_after_fail.raw
    ow_after_fail = next(row for row in listed_after_fail.body["obligations"] if row["weOweId"] == wid)
    assert int(ow_after_fail["reservedQty"]) == 0
    assert int(ow_after_fail["version"]) == 1

    reserve_four = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/reserve",
        token=owner_token,
        body={"expectedVersion": 1, "quantity": 4},
    )
    assert reserve_four.status == 200, reserve_four.raw
    assert reserve_four.body["obligation"]["reservedQty"] == 4

    bad_source = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=owner_token,
        body={"expectedVersion": 2, "quantity": 1, "source": "COUNCIL_WAREHOUSE"},
    )
    assert bad_source.status == 400, bad_source.raw
    assert bad_source.body["errorCode"] == "INVALID_INPUT"
    scout_source = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=owner_token,
        body={"expectedVersion": 2, "quantity": 1, "source": "SCOUT_CUSTODY"},
    )
    assert scout_source.status == 400, scout_source.raw

    unreserved_kernel = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=owner_token,
        body={"expectedVersion": 2, "quantity": 5, "source": "RESERVED_KERNEL"},
    )
    assert unreserved_kernel.status == 409, unreserved_kernel.raw
    assert unreserved_kernel.body["error"]["details"]["subcode"] == "INSUFFICIENT_RESERVED_WE_OWE", (
        unreserved_kernel.raw
    )

    ext_fulfill = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=owner_token,
        body={"expectedVersion": 2, "quantity": 2, "source": "COUNCIL_DIRECT"},
    )
    assert ext_fulfill.status == 200, ext_fulfill.raw
    assert ext_fulfill.body["obligation"]["fulfilledQty"] == 2
    assert ext_fulfill.body["obligation"]["remainingQty"] == 4
    assert ext_fulfill.body["obligation"]["reservedQty"] == 4
    assert ext_fulfill.body["obligation"]["fulfillments"][-1]["source"] == "COUNCIL_DIRECT"
    assert ext_fulfill.body["balance"] is None
    assert ext_fulfill.body["movement"]["movementType"] == "WE_OWE_EXTERNAL_FULFILLMENT"
    assert ext_fulfill.body["movement"]["quantityDelta"] == 0
    assert ext_fulfill.body["movement"]["physicalDelta"] == 0
    assert ext_fulfill.body["movement"]["soldInPossessionDelta"] == 0

    inv_after_ext = ctx.request("GET", f"/api/v1/inventory/unit-campaigns/{_seg(uc_id)}", token=owner_token)
    assert inv_after_ext.status == 200, inv_after_ext.raw
    pos_ext = next(p for p in inv_after_ext.body["products"] if p["productId"] == pid)
    assert int(pos_ext["kernelPhysicalQty"]) == 10
    assert int(pos_ext["soldInPossessionQty"]) == 4

    kernel_fulfill = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{wid_seg}/fulfill",
        token=owner_token,
        body={"expectedVersion": 3, "quantity": 2, "source": "RESERVED_KERNEL"},
    )
    assert kernel_fulfill.status == 200, kernel_fulfill.raw
    assert kernel_fulfill.body["obligation"]["fulfilledQty"] == 4
    assert kernel_fulfill.body["obligation"]["fulfillments"][-1]["source"] == "RESERVED_KERNEL"
    assert kernel_fulfill.body["balance"]["kernelPhysicalQty"] == 8
    assert kernel_fulfill.body["balance"]["soldInPossessionQty"] == 2
    assert kernel_fulfill.body["movement"]["movementType"] == "WE_OWE_FULFILLMENT"

    ctx.ledger_table().delete_item(Key={"pk": uc_id, "sk": alloc_sk})
    ctx.ledger_keys.discard((uc_id, alloc_sk))


def test_wave1_sec1_uniform_404_pre_lookup_and_removed_member_cancel(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    unit_b_owner = ctx.make_user()
    unit_b = ctx.create_unit(unit_b_owner)
    cat_b = ctx.create_catalog(unit_b_owner)
    uc_b = ctx.create_unit_campaign(unit_b_owner, str(unit_b["unitId"]), str(cat_b["catalogId"]))
    unit_b_parent = ctx.make_user()
    prof_b = ctx.create_profile(unit_b_parent, seller_name="Unit B Scout")
    pid_b = str(prof_b["profileId"])
    ctx.track_profile_commits(pid_b)
    ctx.join_scout(unit_b_parent, str(uc_b["joinCode"]), pid_b)

    ev_a = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Unit A Booth",
        start_at=_iso_offset(24),
        end_at=_iso_offset(28),
        product_ids=[sc.inv.product_id],
    )
    eid_a = str(ev_a["showAndSellId"])
    slot_a = str(ev_a["slots"][0]["slotId"])
    missing_slot = "slot-does-not-exist"

    # Bad syntax is rejected 400 before DB lookup.
    bad_signup = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid_a)}/slots/{_seg(slot_a)}/signups",
        token=unit_b_parent.id_token,
        body={"profileId": "bad#profile"},
    )
    assert bad_signup.status == 400, bad_signup.raw
    assert bad_signup.body["errorCode"] == "INVALID_INPUT", bad_signup.raw

    # Unrelated Unit B parent probing Unit A event gets uniform 404 on valid & nonexistent slot.
    for probe_slot in (slot_a, missing_slot):
        v1_signup = ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{_seg(eid_a)}/slots/{_seg(probe_slot)}/signups",
            token=unit_b_parent.id_token,
            body={"profileId": pid_b},
        )
        assert v1_signup.status == 404, v1_signup.raw
        assert v1_signup.body["message"] == "Show & Sell event not found", v1_signup.raw

        v1_cancel = ctx.request(
            "DELETE",
            f"/api/v1/show-and-sells/{_seg(eid_a)}/slots/{_seg(probe_slot)}/signups/{_seg(pid_b)}",
            token=unit_b_parent.id_token,
        )
        assert v1_cancel.status == 404, v1_cancel.raw
        assert v1_cancel.body["message"] == "Show & Sell event not found", v1_cancel.raw

    # UI hub: unrelated Unit B parent gets uniform HTML 404 on drill-in and uniform 404 on signup/cancel.
    unauth_hub = _form_request(
        ctx,
        "GET",
        f"/api/ui/show-and-sells/hub/{_seg(eid_a)}",
        token=unit_b_parent.id_token,
        htmx=False,
    )
    assert unauth_hub.status == 404, unauth_hub.raw
    assert unauth_hub.headers.get("x-kw-swap-404") == "1", unauth_hub.headers
    missing_hub = _form_request(
        ctx,
        "GET",
        "/api/ui/show-and-sells/hub/EVENT%2300000000-0000-0000-0000-000000000000",
        token=unit_b_parent.id_token,
        htmx=False,
    )
    assert missing_hub.status == 404 and missing_hub.raw == unauth_hub.raw, missing_hub.raw

    for suffix in ("signup", "cancel"):
        unauth_participant = _form_request(
            ctx,
            "POST",
            f"/api/ui/show-and-sells/hub/{_seg(eid_a)}/slots/{_seg(slot_a)}/{suffix}",
            token=unit_b_parent.id_token,
            form={"profileId": pid_b},
            htmx=False,
        )
        assert unauth_participant.status == 404, unauth_participant.raw
        assert unauth_participant.body["message"] == "Show & Sell event not found", unauth_participant.raw

        cross_unit_profile = _form_request(
            ctx,
            "POST",
            f"/api/ui/show-and-sells/hub/{_seg(eid_a)}/slots/{_seg(slot_a)}/{suffix}",
            token=unit_b_parent.id_token,
            form={"profileId": sc.scout_b_profile_id},
            htmx=False,
        )
        assert cross_unit_profile.status == 404, cross_unit_profile.raw

    # REMOVED member calling cancel gets 403.
    member_row = ctx.table("units").get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"MEMBER#{sc.inv.profile_id}"}, ConsistentRead=True
    )["Item"]
    removed = ctx.request(
        "DELETE",
        f"/api/v1/units/{_seg(sc.inv.unit_id)}/campaigns/{_seg(sc.inv.uc_id)}/members/{_seg(sc.inv.profile_id)}",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": int(member_row["version"])},
    )
    assert removed.status == 200, removed.raw
    removed_cancel = ctx.request(
        "DELETE",
        f"/api/v1/show-and-sells/{_seg(eid_a)}/slots/{_seg(slot_a)}/signups/{_seg(sc.inv.profile_id)}",
        token=sc.inv.scout_parent.id_token,
    )
    assert removed_cancel.status == 403, removed_cancel.raw
    assert removed_cancel.body["errorCode"] == "FORBIDDEN", removed_cancel.raw

    # P5-R3 SEC-1: READ share on non-member profile returns uniform 404 (matching nonexistent event),
    # whereas READ share on an actual member profile returns 403.
    read_non_member = ctx.make_user()
    ctx.share_profile(unit_b_parent, pid_b, read_non_member, ["READ"])
    missing_event = "EVENT#00000000-0000-0000-0000-000000000000"
    for probe_eid in (eid_a, missing_event):
        non_mem_signup = ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{_seg(probe_eid)}/slots/{_seg(slot_a)}/signups",
            token=read_non_member.id_token,
            body={"profileId": pid_b},
        )
        assert non_mem_signup.status == 404, non_mem_signup.raw

    # Phase 10 R2: Uniform 404 "Show & Sell event not found" across nonexistent, active cross-Unit,
    # and cancelled cross-Unit events on UI hub signup/cancel, plus pre-lookup 422 on malformed idempotencyKey.
    ev_a_cancelled = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Unit A Cancelled Booth",
        start_at=_iso_offset(48),
        end_at=_iso_offset(52),
        product_ids=[sc.inv.product_id],
    )
    eid_a_cancelled = str(ev_a_cancelled["showAndSellId"])
    slot_a_cancelled = str(ev_a_cancelled["slots"][0]["slotId"])
    cancel_ev = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid_a_cancelled)}/cancel",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": int(ev_a_cancelled["version"]), "reason": "Weather"},
    )
    assert cancel_ev.status == 200, cancel_ev.raw

    for probe_eid, probe_slot in (
        (missing_event, slot_a),
        (eid_a, slot_a),
        (eid_a_cancelled, slot_a_cancelled),
    ):
        for suffix in ("signup", "cancel"):
            probe_resp = _form_request(
                ctx,
                "POST",
                f"/api/ui/show-and-sells/hub/{_seg(probe_eid)}/slots/{_seg(probe_slot)}/{suffix}",
                token=unit_b_parent.id_token,
                form={"profileId": pid_b},
                htmx=False,
            )
            assert probe_resp.status == 404, probe_resp.raw
            assert probe_resp.body["message"] == "Show & Sell event not found", probe_resp.raw

    for probe_eid in (eid_a, missing_event):
        bad_idem_json = _form_request(
            ctx,
            "POST",
            f"/api/ui/show-and-sells/hub/{_seg(probe_eid)}/slots/{_seg(slot_a)}/signup",
            token=unit_b_parent.id_token,
            form={"profileId": pid_b, "idempotencyKey": "bad#idem"},
            htmx=False,
        )
        assert bad_idem_json.status == 400, bad_idem_json.raw
        assert bad_idem_json.body["errorCode"] == "INVALID_INPUT", bad_idem_json.raw

        bad_idem_htmx = _form_request(
            ctx,
            "POST",
            f"/api/ui/show-and-sells/hub/{_seg(probe_eid)}/slots/{_seg(slot_a)}/signup",
            token=unit_b_parent.id_token,
            form={"profileId": pid_b, "idempotencyKey": "bad#idem"},
            htmx=True,
        )
        assert bad_idem_htmx.status == 422, bad_idem_htmx.raw
        assert "idempotencyKey contains invalid characters" in bad_idem_htmx.raw, bad_idem_htmx.raw
        assert non_mem_signup.body["message"] == "Show & Sell event not found", non_mem_signup.raw
        non_mem_cancel = ctx.request(
            "DELETE",
            f"/api/v1/show-and-sells/{_seg(probe_eid)}/slots/{_seg(slot_a)}/signups/{_seg(pid_b)}",
            token=read_non_member.id_token,
        )
        assert non_mem_cancel.status == 404, non_mem_cancel.raw
        assert non_mem_cancel.body["message"] == "Show & Sell event not found", non_mem_cancel.raw

    read_member = ctx.make_user()
    ctx.share_profile(sc.inv.scout_parent, sc.inv.profile_id, read_member, ["READ"])
    mem_signup = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid_a)}/slots/{_seg(slot_a)}/signups",
        token=read_member.id_token,
        body={"profileId": sc.inv.profile_id},
    )
    assert mem_signup.status == 403, mem_signup.raw
    assert mem_signup.body["errorCode"] == "FORBIDDEN", mem_signup.raw


def test_wave1_sec3_func1_and_perf1_auto_reduce_finalize_and_compact_snapshot(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 4)

    morning = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Morning AutoReduce",
        start_at=_iso_offset(-6),
        end_at=_iso_offset(-3),
        product_ids=[sc.inv.product_id],
        split_method="EQUAL",
    )
    afternoon = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Afternoon AutoReduce",
        start_at=_iso_offset(-2),
        end_at=_iso_offset(-0.5),
        product_ids=[sc.inv.product_id],
        split_method="EQUAL",
    )
    m_id, m_seg, m_slot = (
        str(morning["showAndSellId"]),
        _seg(str(morning["showAndSellId"])),
        str(morning["slots"][0]["slotId"]),
    )
    a_id, a_seg, a_slot = (
        str(afternoon["showAndSellId"]),
        _seg(str(afternoon["showAndSellId"])),
        str(afternoon["slots"][0]["slotId"]),
    )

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
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{m_seg}/sales",
            token=sc.inv.owner.id_token,
            body={
                "expectedVersion": 3,
                "saleAt": _iso_offset(-5),
                "paymentMethod": "Cash",
                "items": [{"productId": sc.inv.product_id, "immediateQty": 2, "weOweQty": 0}],
            },
        ).status
        == 201
    )

    # SEC-3: reject '#', control char, and out-of-event product IDs in returnsByProductId.
    for bad_returns in (
        {"bad#key": 0},
        {"bad\x00key": 0},
        {"PRODUCT#out-of-event": 0},
    ):
        bad_fin = ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{m_seg}/finalize",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 4, "returnsByProductId": bad_returns, "actualCashCents": 4000},
        )
        assert bad_fin.status == 400, (bad_returns, bad_fin.raw)
        assert bad_fin.body["errorCode"] == "INVALID_INPUT", bad_fin.raw

    fin_m = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{m_seg}/finalize",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 4,
            "returnsByProductId": {sc.inv.product_id: 1},
            "actualCashCents": 4000,
        },
    )
    assert fin_m.status == 200, fin_m.raw
    fin_m_id = str(fin_m.body["finalization"]["finalizationId"])

    # PERF-1: FINAL#.saleSnapshots omits pk/sk/priorRevisions; credits & workSnapshots include campaignId.
    fin_m_row = ctx.ledger_table().get_item(Key={"pk": sc.inv.uc_id, "sk": fin_m_id}, ConsistentRead=True)["Item"]
    assert fin_m_row["saleSnapshots"], fin_m_row
    for snap in fin_m_row["saleSnapshots"]:
        assert "pk" not in snap and "sk" not in snap and "priorRevisions" not in snap, snap
    assert fin_m_row["credits"] and all(c.get("campaignId") == sc.inv.campaign_id for c in fin_m_row["credits"]), (
        fin_m_row["credits"]
    )
    assert fin_m_row["workSnapshots"] and all(
        w.get("campaignId") == sc.inv.campaign_id for w in fin_m_row["workSnapshots"]
    ), fin_m_row["workSnapshots"]

    # FUNC-1: Afternoon auto-reduced remainingQty 3 -> 2 (allocatedQty preserved); sell 2, return 1 -> 0 variance.
    aft_alloc = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"ALLOC#{sc.inv.product_id}#{a_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(aft_alloc["allocatedQty"]) == 3
    assert int(aft_alloc["releasedQty"]) == 1
    assert int(aft_alloc["remainingQty"]) == 2

    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{a_seg}/slots/{_seg(a_slot)}/signups",
            token=sc.inv.owner.id_token,
            body={"profileId": sc.inv.profile_id},
        ).status
        == 201
    )
    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{a_seg}/slots/{_seg(a_slot)}/signups/{_seg(sc.inv.profile_id)}/work",
            token=sc.inv.owner.id_token,
            body={"actualMinutes": 60, "expectedVersion": 1},
        ).status
        == 200
    )
    sale_a = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{a_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 3,
            "saleAt": _iso_offset(-1),
            "paymentMethod": "Cash",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert sale_a.status == 201, sale_a.raw

    fin_a = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{a_seg}/finalize",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 4,
            "returnsByProductId": {sc.inv.product_id: 1},
            "actualCashCents": 4000,
        },
    )
    assert fin_a.status == 200, fin_a.raw
    assert fin_a.body["finalization"]["returnLines"][0]["varianceQty"] == 0, fin_a.raw
    bal_end = ctx.ledger_table().get_item(
        Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(bal_end["kernelPhysicalQty"]) == 0
    assert m_id != a_id


def test_wave1_func2_reopened_we_owe_and_non_we_owe_allocation_cap(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 4)

    # Part A: weOweEnabled=True allows immediateSoldQty > allocatedQty while REOPENED and deducts BAL# on v2 finalize.
    ev_ow = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Reopen WeOwe Cap",
        start_at=_iso_offset(-6),
        end_at=_iso_offset(-3),
        product_ids=[sc.inv.product_id],
        we_owe_enabled=True,
    )
    ow_seg, ow_slot = _seg(str(ev_ow["showAndSellId"])), str(ev_ow["slots"][0]["slotId"])
    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{ow_seg}/allocations",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 1, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 2}]},
        ).status
        == 200
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{ow_seg}/slots/{_seg(ow_slot)}/signups",
            token=sc.inv.owner.id_token,
            body={"profileId": sc.inv.profile_id},
        ).status
        == 201
    )
    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{ow_seg}/slots/{_seg(ow_slot)}/signups/{_seg(sc.inv.profile_id)}/work",
            token=sc.inv.owner.id_token,
            body={"actualMinutes": 60, "expectedVersion": 1},
        ).status
        == 200
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{ow_seg}/sales",
            token=sc.inv.owner.id_token,
            body={
                "expectedVersion": 3,
                "saleAt": _iso_offset(-5),
                "paymentMethod": "Cash",
                "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
            },
        ).status
        == 201
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{ow_seg}/finalize",
            token=sc.inv.owner.id_token,
            body={
                "expectedVersion": 4,
                "returnsByProductId": {sc.inv.product_id: 1},
                "actualCashCents": 2000,
            },
        ).status
        == 200
    )
    bal_after_v1 = int(
        ctx.ledger_table().get_item(
            Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
            ConsistentRead=True,
        )["Item"]["kernelPhysicalQty"]
    )
    assert bal_after_v1 == 3

    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{ow_seg}/reopen",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 5, "reason": "Add over-allocation immediate sale"},
        ).status
        == 200
    )
    over_sale_ow = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{ow_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 6,
            "saleAt": _iso_offset(-4),
            "paymentMethod": "Cash",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 3, "weOweQty": 0}],
        },
    )
    assert over_sale_ow.status == 201, over_sale_ow.raw
    bal_while_reopen = int(
        ctx.ledger_table().get_item(
            Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
            ConsistentRead=True,
        )["Item"]["kernelPhysicalQty"]
    )
    assert bal_while_reopen == 3

    fin_v2 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{ow_seg}/finalize",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 7,
            "returnsByProductId": {sc.inv.product_id: 0},
            "actualCashCents": 8000,
        },
    )
    assert fin_v2.status == 200, fin_v2.raw
    bal_after_v2 = int(
        ctx.ledger_table().get_item(
            Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
            ConsistentRead=True,
        )["Item"]["kernelPhysicalQty"]
    )
    assert bal_after_v2 == 0

    # Part B: weOweEnabled=False rejects REOPENED sale exceeding allocatedQty with 409.
    bal_ver = int(
        ctx.ledger_table().get_item(
            Key={"pk": sc.inv.uc_id, "sk": f"BAL#{sc.inv.product_id}"},
            ConsistentRead=True,
        )["Item"]["version"]
    )
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 4, expected_version=bal_ver)
    ev_no = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Reopen No-WeOwe Cap",
        start_at=_iso_offset(-3),
        end_at=_iso_offset(-1),
        product_ids=[sc.inv.product_id],
        we_owe_enabled=False,
    )
    no_seg, no_slot = _seg(str(ev_no["showAndSellId"])), str(ev_no["slots"][0]["slotId"])
    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{no_seg}/allocations",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 1, "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 2}]},
        ).status
        == 200
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{no_seg}/slots/{_seg(no_slot)}/signups",
            token=sc.inv.owner.id_token,
            body={"profileId": sc.inv.profile_id},
        ).status
        == 201
    )
    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{no_seg}/slots/{_seg(no_slot)}/signups/{_seg(sc.inv.profile_id)}/work",
            token=sc.inv.owner.id_token,
            body={"actualMinutes": 60, "expectedVersion": 1},
        ).status
        == 200
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{no_seg}/sales",
            token=sc.inv.owner.id_token,
            body={
                "expectedVersion": 3,
                "saleAt": _iso_offset(-2),
                "paymentMethod": "Cash",
                "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 0}],
            },
        ).status
        == 201
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{no_seg}/finalize",
            token=sc.inv.owner.id_token,
            body={
                "expectedVersion": 4,
                "returnsByProductId": {sc.inv.product_id: 1},
                "actualCashCents": 2000,
            },
        ).status
        == 200
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{no_seg}/reopen",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 5, "reason": "Check allocation cap"},
        ).status
        == 200
    )
    rejected_over = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{no_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 6,
            "saleAt": _iso_offset(-2),
            "paymentMethod": "Cash",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert rejected_over.status == 409, rejected_over.raw
    assert rejected_over.body["errorCode"] == "CONFLICT", rejected_over.raw

    # P5-R3 FUNC-2: Remaining We Owe actions fail 409 EVENT_REOPENED while the parent event is REOPENED.
    ev_ow_guard = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Reopen WeOwe Guard",
        start_at=_iso_offset(-10),
        end_at=_iso_offset(-7),
        product_ids=[sc.inv.product_id],
        we_owe_enabled=True,
    )
    g_seg, g_slot = _seg(str(ev_ow_guard["showAndSellId"])), str(ev_ow_guard["slots"][0]["slotId"])
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{g_seg}/slots/{_seg(g_slot)}/signups",
            token=sc.inv.owner.id_token,
            body={"profileId": sc.inv.profile_id},
        ).status
        == 201
    )
    assert (
        ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{g_seg}/slots/{_seg(g_slot)}/signups/{_seg(sc.inv.profile_id)}/work",
            token=sc.inv.owner.id_token,
            body={"actualMinutes": 60, "expectedVersion": 1},
        ).status
        == 200
    )
    g_sale = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{g_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 2,
            "saleAt": _iso_offset(-9),
            "paymentMethod": "Cash",
            "buyerName": "Reopen Guard Buyer",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 0, "weOweQty": 1}],
        },
    )
    assert g_sale.status == 201, g_sale.raw
    g_wid = str(g_sale.body["createdWeOwe"][0]["weOweId"])
    ctx.track_we_owe(g_wid)
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{g_seg}/finalize",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 3, "actualCashCents": 2000},
        ).status
        == 200
    )
    assert (
        ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{g_seg}/reopen",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 4, "reason": "Verify We Owe lock"},
        ).status
        == 200
    )
    for action, extra in (
        ("reserve", {}),
        ("release", {}),
        ("fulfill", {"source": "COUNCIL_DIRECT"}),
    ):
        blocked = ctx.request(
            "POST",
            f"/api/v1/show-and-sells/we-owe/{_seg(g_wid)}/{action}",
            token=sc.inv.owner.id_token,
            body={"expectedVersion": 1, "quantity": 1, **extra},
        )
        assert blocked.status == 409, f"{action}: {blocked.raw}"
        assert blocked.body["error"]["details"]["subcode"] == "EVENT_REOPENED", blocked.raw


def test_wave1_prin1_stale_conflict_codes_and_cross_resource_idempotency(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    ctx.receive_stock(sc.inv.owner, sc.inv.uc_id, sc.inv.product_id, 6)
    sale_at = _iso_offset(-1)
    ev1 = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Prin1 Event A",
        start_at=_iso_offset(-2),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
        slots=[
            {"label": "S1", "startAt": _iso_offset(-2), "endAt": _iso_offset(0), "capacity": 2},
            {"label": "S2", "startAt": _iso_offset(0), "endAt": _iso_offset(2), "capacity": 2},
        ],
        we_owe_enabled=True,
    )
    ev2 = ctx.create_event(
        sc.inv.owner,
        sc.inv.uc_id,
        location_name="Prin1 Event B",
        start_at=_iso_offset(-2),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
        we_owe_enabled=True,
    )
    e1_seg, e2_seg = _seg(str(ev1["showAndSellId"])), _seg(str(ev2["showAndSellId"]))
    slot1, slot2 = str(ev1["slots"][0]["slotId"]), str(ev1["slots"][1]["slotId"])

    shared_sale_key = ctx.track_ledger_idempotency(
        sc.inv.owner.account_id,
        "createSale",
        sc.inv.uc_id,
        f"shared-sale-{uuid.uuid4().hex}",
    )
    sale_body = {
        "expectedVersion": 1,
        "saleAt": sale_at,
        "paymentMethod": "Cash",
        "buyerName": "Prin1 Buyer",
        "idempotencyKey": shared_sale_key,
        "items": [{"productId": sc.inv.product_id, "immediateQty": 0, "weOweQty": 2}],
    }
    sale1 = ctx.request("POST", f"/api/v1/show-and-sells/{e1_seg}/sales", token=sc.inv.owner.id_token, body=sale_body)
    assert sale1.status == 201, sale1.raw
    sale_id = str(sale1.body["sale"]["saleId"])
    wid1 = str(sale1.body["createdWeOwe"][0]["weOweId"])
    ctx.track_we_owe(wid1)

    # Reusing same idempotencyKey on a different event returns 400 IDEMPOTENCY_CONFLICT.
    cross_ev_sale = ctx.request(
        "POST", f"/api/v1/show-and-sells/{e2_seg}/sales", token=sc.inv.owner.id_token, body=sale_body
    )
    assert cross_ev_sale.status == 400, cross_ev_sale.raw
    assert cross_ev_sale.body["errorCode"] == "INVALID_INPUT", cross_ev_sale.raw
    assert cross_ev_sale.body["error"]["details"]["subcode"] == "IDEMPOTENCY_CONFLICT", cross_ev_sale.raw

    # Create a second We Owe on Event B for cross-resource We Owe idempotency check.
    sale2 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{e2_seg}/sales",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 1,
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "buyerName": "Prin1 Buyer B",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 0, "weOweQty": 2}],
        },
    )
    assert sale2.status == 201, sale2.raw
    wid2 = str(sale2.body["createdWeOwe"][0]["weOweId"])
    ctx.track_we_owe(wid2)

    # WE_OWE_VERSION_STALE on stale expectedVersion.
    stale_ow = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{_seg(wid1)}/reserve",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 99, "quantity": 1},
    )
    assert stale_ow.status == 409, stale_ow.raw
    assert stale_ow.body["error"]["details"]["subcode"] == "WE_OWE_VERSION_STALE", stale_ow.raw

    # Reusing same idempotencyKey across two different We Owe obligations returns 400 IDEMPOTENCY_CONFLICT.
    shared_ow_key = ctx.track_ledger_idempotency(
        sc.inv.owner.account_id,
        "reserveWeOwe",
        sc.inv.uc_id,
        f"shared-ow-{uuid.uuid4().hex}",
    )
    res1 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{_seg(wid1)}/reserve",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "quantity": 1, "idempotencyKey": shared_ow_key},
    )
    assert res1.status == 200, res1.raw
    cross_ow = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/we-owe/{_seg(wid2)}/reserve",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 1, "quantity": 1, "idempotencyKey": shared_ow_key},
    )
    assert cross_ow.status == 400, cross_ow.raw
    assert cross_ow.body["error"]["details"]["subcode"] == "IDEMPOTENCY_CONFLICT", cross_ow.raw

    # Reusing same idempotencyKey across two different slots returns 400 IDEMPOTENCY_CONFLICT.
    shared_slot_key = ctx.track_ledger_idempotency(
        sc.inv.owner.account_id,
        "createSlotSignup",
        sc.inv.uc_id,
        f"shared-slot-{uuid.uuid4().hex}",
    )
    su1 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{e1_seg}/slots/{_seg(slot1)}/signups",
        token=sc.inv.owner.id_token,
        body={"profileId": sc.inv.profile_id, "idempotencyKey": shared_slot_key},
    )
    assert su1.status == 201, su1.raw
    cross_slot = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{e1_seg}/slots/{_seg(slot2)}/signups",
        token=sc.inv.owner.id_token,
        body={"profileId": sc.inv.profile_id, "idempotencyKey": shared_slot_key},
    )
    assert cross_slot.status == 400, cross_slot.raw
    assert cross_slot.body["error"]["details"]["subcode"] == "IDEMPOTENCY_CONFLICT", cross_slot.raw

    # STALE_SALE_REVISION on PUT .../sales/{saleId} and POST .../sales/{saleId}/void.
    stale_edit = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{e1_seg}/sales/{_seg(sale_id)}",
        token=sc.inv.owner.id_token,
        body={
            "expectedVersion": 3,
            "expectedRevision": 99,
            "reason": "Stale edit",
            "saleAt": sale_at,
            "paymentMethod": "Cash",
            "buyerName": "Prin1 Buyer",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 0, "weOweQty": 2}],
        },
    )
    assert stale_edit.status == 409, stale_edit.raw
    assert stale_edit.body["error"]["details"]["subcode"] == "STALE_SALE_REVISION", stale_edit.raw

    stale_void = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{e1_seg}/sales/{_seg(sale_id)}/void",
        token=sc.inv.owner.id_token,
        body={"expectedVersion": 3, "expectedRevision": 99, "reason": "Stale probe"},
    )
    assert stale_void.status == 409, stale_void.raw
    assert stale_void.body["error"]["details"]["subcode"] == "STALE_SALE_REVISION", stale_void.raw


@security_contract("GET /api/ui/show-and-sells/hub")
def test_ui_show_and_sells_hub_anonymous_401_and_authenticated_200(ctx: ShowAndSellLiveContext) -> None:
    viewer = ctx.make_user()
    cases = (
        ("/api/ui/show-and-sells/hub", "false"),
        ("/api/ui/show-and-sells/hub?past=1", "true"),
    )
    for path, past_flag in cases:
        anon = ctx.request("GET", path, token=None)
        assert anon.status == 401, f"Anonymous GET {path} -> {anon.status}: {anon.raw[:300]}"

        ok = _form_request(ctx, "GET", path, token=viewer.id_token)
        _assert_html_ok(ok)
        _assert_no_store(ok)
        assert f'data-include-past="{past_flag}"' in ok.raw, ok.raw[:500]


def test_show_and_sell_hub_aggregation_read_share_and_self_service_windows(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario(seller_a="Hub Owner Scout", seller_b="Hub Write Scout")
    inv = sc.inv
    parent = inv.scout_parent
    tag = uuid.uuid4().hex[:8]

    ctx.share_profile(sc.scout_b_parent, sc.scout_b_profile_id, parent, ["WRITE"])
    uc2 = ctx.create_unit_campaign(inv.owner, inv.unit_id, inv.catalog_id)
    uc2_id = str(uc2["unitCampaignId"])
    read_owner = ctx.make_user()
    prof_r = ctx.create_profile(read_owner, seller_name="Hub Read Scout")
    pid_r = str(prof_r["profileId"])
    ctx.track_profile_commits(pid_r)
    ctx.join_scout(read_owner, str(uc2["joinCode"]), pid_r)
    ctx.share_profile(read_owner, pid_r, parent, ["READ"])

    ev_active = ctx.create_event(
        inv.owner,
        inv.uc_id,
        location_name=f"Hub Active {tag}",
        start_at=_iso_offset(-1),
        end_at=_iso_offset(4),
        product_ids=[inv.product_id],
        slots=[
            {
                "label": "Started Shift",
                "startAt": _iso_offset(-1),
                "endAt": _iso_offset(1),
                "capacity": 5,
            },
            {
                "label": "Future Shift",
                "startAt": _iso_offset(1),
                "endAt": _iso_offset(2),
                "capacity": 5,
            },
        ],
    )
    eid_active = str(ev_active["showAndSellId"])
    future_sid = next(str(s["slotId"]) for s in ev_active["slots"] if s["label"] == "Future Shift")
    started_sid = next(str(s["slotId"]) for s in ev_active["slots"] if s["label"] == "Started Shift")

    ev_uc2 = ctx.create_event(
        inv.owner,
        uc2_id,
        location_name=f"Hub ReadUC {tag}",
        start_at=_iso_offset(2),
        end_at=_iso_offset(4),
        product_ids=[inv.product_id],
    )
    eid_uc2 = str(ev_uc2["showAndSellId"])
    sid_uc2 = str(ev_uc2["slots"][0]["slotId"])

    ctx.create_event(
        inv.owner,
        inv.uc_id,
        location_name=f"Hub Past {tag}",
        start_at=_iso_offset(-30),
        end_at=_iso_offset(-26),
        product_ids=[inv.product_id],
    )
    ev_canc = ctx.create_event(
        inv.owner,
        inv.uc_id,
        location_name=f"Hub Cancelled {tag}",
        start_at=_iso_offset(48),
        end_at=_iso_offset(50),
        product_ids=[inv.product_id],
    )
    eid_canc = str(ev_canc["showAndSellId"])
    cancelled = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid_canc)}/cancel",
        token=inv.owner.id_token,
        body={"expectedVersion": 1, "reason": "Storm cancellation"},
    )
    assert cancelled.status == 200 and cancelled.body["event"]["status"] == "CANCELLED", cancelled.raw

    # Parent hub list aggregates UC1 (OWNER + WRITE profiles) and UC2 (READ-only share profile).
    hub_up = _form_request(ctx, "GET", "/api/ui/show-and-sells/hub", token=parent.id_token)
    _assert_html_ok(hub_up)
    _assert_no_store(hub_up)
    assert 'data-include-past="false"' in hub_up.raw
    assert f'data-testid="hub-event-{eid_active.split("#", 1)[1]}"' in hub_up.raw
    assert f'data-testid="hub-event-{eid_uc2.split("#", 1)[1]}"' in hub_up.raw
    assert f"Hub Past {tag}" not in hub_up.raw and f"Hub Cancelled {tag}" not in hub_up.raw

    hub_past = _form_request(ctx, "GET", "/api/ui/show-and-sells/hub?past=1", token=parent.id_token)
    _assert_html_ok(hub_past)
    _assert_no_store(hub_past)
    assert 'data-include-past="true"' in hub_past.raw
    assert f"Hub Past {tag}" in hub_past.raw and f"Hub Active {tag}" in hub_past.raw
    assert f"Hub Cancelled {tag}" not in hub_past.raw

    # Drill-in uniform 404 for unrelated outsider, CANCELLED event, and nonexistent event.
    outsider = ctx.make_user()
    out_resp = _form_request(ctx, "GET", f"/api/ui/show-and-sells/hub/{_seg(eid_active)}", token=outsider.id_token)
    _assert_html_ok(out_resp, status=404)
    assert out_resp.headers.get("x-kw-swap-404") == "1", out_resp.headers

    canc_resp = _form_request(ctx, "GET", f"/api/ui/show-and-sells/hub/{_seg(eid_canc)}", token=parent.id_token)
    _assert_html_ok(canc_resp, status=404)
    assert canc_resp.headers.get("x-kw-swap-404") == "1", canc_resp.headers
    assert canc_resp.raw == out_resp.raw

    missing_resp = _form_request(
        ctx,
        "GET",
        f"/api/ui/show-and-sells/hub/{_seg('EVENT#00000000-0000-0000-0000-000000000000')}",
        token=parent.id_token,
    )
    _assert_html_ok(missing_resp, status=404)
    assert missing_resp.raw == out_resp.raw

    # READ-share sees ICS button for their signed-up profile, but cannot signup or cancel even with CSRF headers.
    pre_signup = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid_uc2)}/slots/{_seg(sid_uc2)}/signups",
        token=inv.owner.id_token,
        body={"profileId": pid_r},
    )
    assert pre_signup.status == 201, pre_signup.raw

    read_view = _form_request(ctx, "GET", f"/api/ui/show-and-sells/hub/{_seg(eid_uc2)}", token=parent.id_token)
    _assert_html_ok(read_view)
    _assert_no_store(read_view)
    assert "<kw-ics-button" in read_view.raw and f'data-profile-id="{pid_r}"' in read_view.raw

    for action in ("signup", "cancel"):
        action_url = f"/api/ui/show-and-sells/hub/{_seg(eid_uc2)}/slots/{_seg(sid_uc2)}/{action}"
        no_csrf = ctx.request("POST", action_url, token=parent.id_token, body={"profileId": pid_r}, csrf=False)
        assert no_csrf.status == 403 and no_csrf.body["message"] == "Missing CSRF header", no_csrf.raw

        denied = ctx.request("POST", action_url, token=parent.id_token, body={"profileId": pid_r})
        assert denied.status == 403 and denied.body["errorCode"] == "FORBIDDEN", denied.raw
        assert denied.body["message"] != "Missing CSRF header", denied.raw

    # OWNER and WRITE shares signup and cancel on ACTIVE event's future slot (slot.startAt > now).
    future_base = f"/api/ui/show-and-sells/hub/{_seg(eid_active)}/slots/{_seg(future_sid)}"
    for pid in (inv.profile_id, sc.scout_b_profile_id):
        su = ctx.request("POST", f"{future_base}/signup", token=parent.id_token, body={"profileId": pid})
        assert su.status == 200, su.raw
        assert "<kw-ics-button" in su.raw and f'data-profile-id="{pid}"' in su.raw
    for pid in (inv.profile_id, sc.scout_b_profile_id):
        ca = ctx.request("POST", f"{future_base}/cancel", token=parent.id_token, body={"profileId": pid})
        assert ca.status == 200, ca.raw

    # Started slot (slot.startAt <= now) fails 409 on participant signup and cancel.
    started_base = f"/api/ui/show-and-sells/hub/{_seg(eid_active)}/slots/{_seg(started_sid)}"
    st_su = ctx.request("POST", f"{started_base}/signup", token=parent.id_token, body={"profileId": inv.profile_id})
    assert st_su.status == 409 and st_su.body["errorCode"] == "CONFLICT", st_su.raw
    assert st_su.body["error"]["details"]["subcode"] == "SLOT_ALREADY_STARTED", st_su.raw

    admin_su = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(eid_active)}/slots/{_seg(started_sid)}/signups",
        token=inv.owner.id_token,
        body={"profileId": inv.profile_id},
    )
    assert admin_su.status == 201, admin_su.raw
    st_ca = ctx.request("POST", f"{started_base}/cancel", token=parent.id_token, body={"profileId": inv.profile_id})
    assert st_ca.status == 409 and st_ca.body["errorCode"] == "CONFLICT", st_ca.raw
    assert st_ca.body["error"]["details"]["subcode"] == "EVENT_ALREADY_STARTED", st_ca.raw


def _scout_commit_row(ledger: Any, profile_id: str, event_id: str, slot_id: str | None = None) -> dict[str, Any] | None:
    rows = _query_all(
        ledger,
        KeyConditionExpression=Key("pk").eq(f"SCOUT_COMMIT#{profile_id}"),
        ConsistentRead=True,
    )
    for row in rows:
        if (
            str(row.get("sk", "")).startswith("COMMIT#")
            and row.get("showAndSellId") == event_id
            and (slot_id is None or row.get("slotId") == slot_id)
        ):
            return dict(row)
    return None


def test_phase9_zero_slot_slots_bulk_reschedule_and_work(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    owner_token = sc.inv.owner.id_token
    uc_id = sc.inv.uc_id

    # Single-day create with 0 slots and 0 initial products (Denver daytime window avoids midnight wrap).
    denver = ZoneInfo("America/Denver")
    tomorrow = (datetime.now(denver) + timedelta(days=1)).date()
    ev0_start = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 9, 0, tzinfo=denver).astimezone(UTC)
    ev0_end = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 13, 0, tzinfo=denver).astimezone(UTC)
    ev0 = ctx.create_event(
        sc.inv.owner,
        uc_id,
        location_name="Phase 9 Zero Slot",
        start_at=ev0_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        end_at=ev0_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        product_ids=[],
        slots=[],
    )
    eid0 = str(ev0["showAndSellId"])
    e0_seg = _seg(eid0)
    assert ev0["slots"] == [] and ev0["productIds"] == [], ev0

    # Atomic bulk slot generation defaults to the event window and bumps version once.
    ver0 = ctx._event_version(uc_id, eid0)
    bulk_key = f"bulk-{uuid.uuid4().hex}"
    bulk_body = {"expectedVersion": ver0, "durationMinutes": 60, "capacity": 2, "idempotencyKey": bulk_key}
    bulk1 = ctx.request("POST", f"/api/v1/show-and-sells/{e0_seg}/slots/bulk", token=owner_token, body=bulk_body)
    assert bulk1.status == 200, bulk1.raw
    assert bulk1.body["generatedCount"] == 4 and len(bulk1.body["event"]["slots"]) == 4, bulk1.raw
    assert int(bulk1.body["eventVersion"]) == ver0 + 1
    bulk_replay = ctx.request("POST", f"/api/v1/show-and-sells/{e0_seg}/slots/bulk", token=owner_token, body=bulk_body)
    assert bulk_replay.status == 200 and int(bulk_replay.body["eventVersion"]) == ver0 + 1, bulk_replay.raw
    assert ctx._event_version(uc_id, eid0) == ver0 + 1

    # Non-admin parent cannot mutate bulk slots.
    bulk_forbidden = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{e0_seg}/slots/bulk",
        token=sc.inv.scout_parent.id_token,
        body={"durationMinutes": 60},
    )
    assert bulk_forbidden.status == 404, bulk_forbidden.raw

    # Unlocked single-slot delete down to 0, then time-only upsert with optional omitted label.
    last_slot = bulk1.body["event"]["slots"][-1]
    last_sid = str(last_slot["slotId"])
    del_resp = ctx.request(
        "DELETE",
        f"/api/v1/show-and-sells/{e0_seg}/slots/{_seg(last_sid)}?expectedVersion={ctx._event_version(uc_id, eid0)}",
        token=owner_token,
    )
    assert del_resp.status == 200, del_resp.raw
    assert len(del_resp.body["event"]["slots"]) == 3
    upsert_resp = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{e0_seg}/slots",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, eid0),
            "startAt": str(last_slot["startAt"]),
            "endAt": str(last_slot["endAt"]),
            "capacity": 3,
        },
    )
    assert upsert_resp.status == 200, upsert_resp.raw
    new_slot = next(s for s in upsert_resp.body["event"]["slots"] if s["startAt"] == last_slot["startAt"])
    assert new_slot.get("label") is None and int(new_slot["capacity"]) == 3, new_slot

    # Atomic cross-day reschedule shifts event and slot windows; partial pair fails 400.
    old_slot_start = str(upsert_resp.body["event"]["slots"][0]["startAt"])
    new_start_dt = datetime.fromisoformat(str(ev0["startAt"]).replace("Z", "+00:00")) + timedelta(hours=24)
    new_end_dt = datetime.fromisoformat(str(ev0["endAt"]).replace("Z", "+00:00")) + timedelta(hours=24)
    new_start_iso = new_start_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    new_end_iso = new_end_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    partial_patch = ctx.request(
        "PATCH",
        f"/api/v1/show-and-sells/{e0_seg}",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, eid0), "startAt": new_start_iso},
    )
    assert partial_patch.status == 400, partial_patch.raw
    reschedule_resp = ctx.request(
        "PATCH",
        f"/api/v1/show-and-sells/{e0_seg}",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, eid0),
            "startAt": new_start_iso,
            "endAt": new_end_iso,
        },
    )
    assert reschedule_resp.status == 200, reschedule_resp.raw
    assert reschedule_resp.body["event"]["startAt"] == new_start_iso
    assert reschedule_resp.body["event"]["endAt"] == new_end_iso
    assert str(reschedule_resp.body["event"]["slots"][0]["startAt"]) != old_slot_start

    # Batch work confirmation on ACTIVE event stamps confirmation metadata and bumps event version once.
    ev_work = ctx.create_event(
        sc.inv.owner,
        uc_id,
        location_name="Phase 9 Work Event",
        start_at=_iso_offset(-1),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
    )
    ew_id = str(ev_work["showAndSellId"])
    ew_seg = _seg(ew_id)
    slot_w = str(ev_work["slots"][0]["slotId"])
    for pid in (sc.inv.profile_id, sc.scout_b_profile_id):
        su = ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{ew_seg}/slots/{_seg(slot_w)}/signups",
            token=owner_token,
            body={"profileId": pid},
        )
        assert su.status == 201, su.raw
    ver_w = ctx._event_version(uc_id, ew_id)
    work_resp = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{ew_seg}/work",
        token=owner_token,
        body={
            "expectedVersion": ver_w,
            "entries": [
                {"profileId": sc.inv.profile_id, "slotId": slot_w, "actualMinutes": 50},
                {"profileId": sc.scout_b_profile_id, "slotId": slot_w, "actualMinutes": 40},
            ],
            "idempotencyKey": f"work-{uuid.uuid4().hex}",
        },
    )
    assert work_resp.status == 200, work_resp.raw
    assert work_resp.body["confirmedCount"] == 2 and int(work_resp.body["eventVersion"]) == ver_w + 1, work_resp.raw
    confirmed_by_pid = {str(r["profileId"]): r for r in work_resp.body["signups"]}
    assert int(confirmed_by_pid[sc.inv.profile_id]["actualMinutes"]) == 50
    assert int(confirmed_by_pid[sc.scout_b_profile_id]["actualMinutes"]) == 40
    assert all(r.get("confirmedAt") for r in confirmed_by_pid.values())

    work_forbidden = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{ew_seg}/work",
        token=sc.inv.scout_parent.id_token,
        body={"entries": [{"profileId": sc.inv.profile_id, "slotId": slot_w, "actualMinutes": 10}]},
    )
    assert work_forbidden.status == 404, work_forbidden.raw


def test_phase9_unlocked_cancel_commits_immediate_caps_and_finalize_gates(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    owner_token = sc.inv.owner.id_token
    uc_id = sc.inv.uc_id
    ledger = ctx.ledger_table()
    ctx.receive_stock(sc.inv.owner, uc_id, sc.inv.product_id, 10)

    # SCHEDULED and ACTIVE events refuse finalization with 409 EVENT_STATUS_DISALLOWS_FINALIZE.
    ev_sched = ctx.create_event(
        sc.inv.owner,
        uc_id,
        location_name="Scheduled No Finalize",
        start_at=_iso_offset(24),
        end_at=_iso_offset(26),
        product_ids=[sc.inv.product_id],
    )
    sched_fin = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{_seg(str(ev_sched['showAndSellId']))}/finalize",
        token=owner_token,
        body={"expectedVersion": 1, "actualCashCents": 0},
    )
    assert sched_fin.status == 409, sched_fin.raw
    assert sched_fin.body["error"]["details"]["subcode"] == "EVENT_STATUS_DISALLOWS_FINALIZE", sched_fin.raw

    # Unlocked cancel with omitted reason after startAt + physical COMMIT# deletion on signup/event cancel.
    ev_c = ctx.create_event(
        sc.inv.owner,
        uc_id,
        location_name="Phase 9 Cancel Cascade",
        start_at=_iso_offset(-2),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
    )
    ec_id = str(ev_c["showAndSellId"])
    ec_seg, slot_c = _seg(ec_id), str(ev_c["slots"][0]["slotId"])
    for pid in (sc.inv.profile_id, sc.scout_b_profile_id):
        su = ctx.request(
            "POST",
            f"/api/v1/show-and-sells/{ec_seg}/slots/{_seg(slot_c)}/signups",
            token=owner_token,
            body={"profileId": pid},
        )
        assert su.status == 201, su.raw
    assert _scout_commit_row(ledger, sc.inv.profile_id, ec_id) is not None
    assert _scout_commit_row(ledger, sc.scout_b_profile_id, ec_id) is not None

    active_fin = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{ec_seg}/finalize",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, ec_id), "actualCashCents": 0},
    )
    assert active_fin.status == 409, active_fin.raw

    cancel_signup_b = ctx.request(
        "DELETE",
        f"/api/v1/show-and-sells/{ec_seg}/slots/{_seg(slot_c)}/signups/{_seg(sc.scout_b_profile_id)}",
        token=owner_token,
    )
    assert cancel_signup_b.status == 200, cancel_signup_b.raw
    assert cancel_signup_b.body["signup"]["status"] == "CANCELLED"
    assert int(cancel_signup_b.body["signup"]["actualMinutes"]) == 0
    assert _scout_commit_row(ledger, sc.scout_b_profile_id, ec_id) is None
    assert _scout_commit_row(ledger, sc.inv.profile_id, ec_id) is not None

    cancel_ev = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{ec_seg}/cancel",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, ec_id)},
    )
    assert cancel_ev.status == 200, cancel_ev.raw
    assert cancel_ev.body["event"]["status"] == "CANCELLED"
    assert not cancel_ev.body["event"].get("cancellationReason")
    assert _scout_commit_row(ledger, sc.inv.profile_id, ec_id) is None
    su_a_row = ledger.get_item(
        Key={"pk": uc_id, "sk": f"SIGNUP#{ec_id}#{slot_c}#{sc.inv.profile_id}"}, ConsistentRead=True
    )["Item"]
    assert su_a_row["status"] == "CANCELLED" and int(su_a_row["actualMinutes"]) == 0

    repeat_cancel = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{ec_seg}/cancel",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, ec_id), "reason": "Again"},
    )
    assert repeat_cancel.status == 409, repeat_cancel.raw

    # Immediate cap applies even with weOweEnabled=True; edit and void require non-blank reason.
    ev_cap = ctx.create_event(
        sc.inv.owner,
        uc_id,
        location_name="Phase 9 Immediate Cap",
        start_at=_iso_offset(-2),
        end_at=_iso_offset(2),
        product_ids=[sc.inv.product_id],
        we_owe_enabled=True,
    )
    cap_event_id = str(ev_cap["showAndSellId"])
    cap_event_seg = _seg(cap_event_id)
    alloc = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{cap_event_seg}/allocations",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, cap_event_id),
            "allocations": [{"productId": sc.inv.product_id, "allocatedQty": 2}],
        },
    )
    assert alloc.status == 200, alloc.raw

    over_imm = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{cap_event_seg}/sales",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, cap_event_id),
            "saleAt": _iso_offset(-1),
            "paymentMethod": "Cash",
            "buyerName": "Cap Buyer",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 3, "weOweQty": 1}],
        },
    )
    assert over_imm.status == 409, over_imm.raw
    assert over_imm.body["error"]["details"]["subcode"] == "EXCEEDS_REMAINING_ALLOCATION", over_imm.raw

    sale_ok = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{cap_event_seg}/sales",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, cap_event_id),
            "saleAt": _iso_offset(-1),
            "paymentMethod": "Cash",
            "buyerName": "Cap Buyer",
            "items": [{"productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 2}],
        },
    )
    assert sale_ok.status == 201, sale_ok.raw
    sale_id = str(sale_ok.body["sale"]["saleId"])
    line_id = str(sale_ok.body["sale"]["lineItems"][0]["lineItemId"])
    s_seg = _seg(sale_id)

    edit_base = {
        "expectedVersion": ctx._event_version(uc_id, cap_event_id),
        "saleAt": _iso_offset(-1),
        "paymentMethod": "Cash",
        "buyerName": "Cap Buyer Edited",
        "items": [{"lineItemId": line_id, "productId": sc.inv.product_id, "immediateQty": 1, "weOweQty": 2}],
    }
    missing_reason = ctx.request(
        "PUT", f"/api/v1/show-and-sells/{cap_event_seg}/sales/{s_seg}", token=owner_token, body=edit_base
    )
    assert missing_reason.status == 400, missing_reason.raw
    blank_reason = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{cap_event_seg}/sales/{s_seg}",
        token=owner_token,
        body={**edit_base, "reason": "  "},
    )
    assert blank_reason.status == 400, blank_reason.raw
    edited = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{cap_event_seg}/sales/{s_seg}",
        token=owner_token,
        body={**edit_base, "reason": "Correct buyer name"},
    )
    assert edited.status == 200 and int(edited.body["sale"]["revision"]) == 2, edited.raw
    assert edited.body["sale"]["priorRevisions"][-1]["reason"] == "Correct buyer name"

    void_blank = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{cap_event_seg}/sales/{s_seg}/void",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, cap_event_id), "reason": " "},
    )
    assert void_blank.status == 400, void_blank.raw

    # Event with active sales and open We Owe refuses both reschedule and cancel with 409.
    reschedule_sales = ctx.request(
        "PATCH",
        f"/api/v1/show-and-sells/{cap_event_seg}",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, cap_event_id),
            "startAt": _iso_offset(-3),
            "endAt": _iso_offset(3),
        },
    )
    assert reschedule_sales.status == 409, reschedule_sales.raw
    cancel_sales = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{cap_event_seg}/cancel",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, cap_event_id)},
    )
    assert cancel_sales.status == 409, cancel_sales.raw

    void_ok = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{cap_event_seg}/sales/{s_seg}/void",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, cap_event_id), "reason": "Customer cancelled"},
    )
    assert void_ok.status == 200 and void_ok.body["sale"]["voidReason"] == "Customer cancelled", void_ok.raw


def test_phase9_later_event_auto_reduce_and_variance_reasons(ctx: ShowAndSellLiveContext) -> None:
    sc = ctx.setup_show_sell_scenario()
    owner_token = sc.inv.owner.id_token
    uc_id = sc.inv.uc_id
    pid = sc.inv.product_id
    ledger = ctx.ledger_table()
    ctx.receive_stock(sc.inv.owner, uc_id, pid, 4)

    ev_prev = ctx.create_event(
        sc.inv.owner,
        uc_id,
        location_name="Earlier Sibling",
        start_at=_iso_offset(-10),
        end_at=_iso_offset(-8),
        product_ids=[pid],
    )
    ev_fin = ctx.create_event(
        sc.inv.owner,
        uc_id,
        location_name="Finalize Source",
        start_at=_iso_offset(-6),
        end_at=_iso_offset(-4),
        product_ids=[pid],
    )
    ev_next = ctx.create_event(
        sc.inv.owner,
        uc_id,
        location_name="Later Sibling",
        start_at=_iso_offset(2),
        end_at=_iso_offset(4),
        product_ids=[pid],
    )
    f_seg = _seg(str(ev_fin["showAndSellId"]))
    # Allocate each with its own current version explicitly.
    for eid in (str(ev_prev["showAndSellId"]), str(ev_fin["showAndSellId"]), str(ev_next["showAndSellId"])):
        alloc = ctx.request(
            "PUT",
            f"/api/v1/show-and-sells/{_seg(eid)}/allocations",
            token=owner_token,
            body={
                "expectedVersion": ctx._event_version(uc_id, eid),
                "allocations": [{"productId": pid, "allocatedQty": 3}],
            },
        )
        assert alloc.status == 200, alloc.raw

    fin_eid = str(ev_fin["showAndSellId"])
    slot_fin = str(ev_fin["slots"][0]["slotId"])
    su = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{f_seg}/slots/{_seg(slot_fin)}/signups",
        token=owner_token,
        body={"profileId": sc.inv.profile_id},
    )
    assert su.status == 201, su.raw
    work = ctx.request(
        "PUT",
        f"/api/v1/show-and-sells/{f_seg}/slots/{_seg(slot_fin)}/signups/{_seg(sc.inv.profile_id)}/work",
        token=owner_token,
        body={"actualMinutes": 60, "expectedVersion": 1},
    )
    assert work.status == 200, work.raw
    sale = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{f_seg}/sales",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, fin_eid),
            "saleAt": _iso_offset(-5),
            "paymentMethod": "Cash",
            "items": [{"productId": pid, "immediateQty": 2, "weOweQty": 0}],
        },
    )
    assert sale.status == 201, sale.raw

    # Expected return is 1 (allocated 3 - sold 2); returning 0 requires varianceReason.
    no_reason_fin = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{f_seg}/finalize",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, fin_eid),
            "returnLines": [{"productId": pid, "actualReturnQty": 0}],
            "actualCashCents": 4000,
        },
    )
    assert no_reason_fin.status == 400, no_reason_fin.raw
    assert no_reason_fin.body["errorCode"] == "INVALID_INPUT", no_reason_fin.raw

    fin = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{f_seg}/finalize",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, fin_eid),
            "returnLines": [{"productId": pid, "actualReturnQty": 0, "varianceReason": "Crushed cartons"}],
            "actualCashCents": 4000,
        },
    )
    assert fin.status == 200, fin.raw
    ret_line = next(r for r in fin.body["finalization"]["returnLines"] if r["productId"] == pid)
    assert int(ret_line["varianceQty"]) == -1 and ret_line["varianceReason"] == "Crushed cartons", ret_line

    movs = _query_all(ledger, KeyConditionExpression=Key("pk").eq(uc_id) & Key("sk").begins_with("MOV#"))
    variance_movs = [m for m in movs if m.get("movementType") == "EVENT_RETURN_VARIANCE"]
    assert len(variance_movs) == 1 and variance_movs[0]["reason"] == "Crushed cartons", variance_movs
    assert not [m for m in movs if m.get("movementType") == "SHOW_AND_SELL_FINALIZATION_VARIANCE"], movs
    bal_v1 = ledger.get_item(Key={"pk": uc_id, "sk": f"BAL#{pid}"}, ConsistentRead=True)["Item"]
    assert sum(int(m.get("physicalDelta", 0)) for m in movs if m.get("productId") == pid) == int(
        bal_v1["kernelPhysicalQty"]
    )

    # Reopen + v2 unchanged actualReturnQty (pd == 0): 0 new variance MOV# rows.
    reopen_v2 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{f_seg}/reopen",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, fin_eid), "reason": "Verify unchanged return"},
    )
    assert reopen_v2.status == 200, reopen_v2.raw
    fin_v2 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{f_seg}/finalize",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, fin_eid),
            "returnLines": [{"productId": pid, "actualReturnQty": 0, "varianceReason": "Crushed cartons"}],
            "actualCashCents": 4000,
        },
    )
    assert fin_v2.status == 200, fin_v2.raw
    movs_v2 = _query_all(ledger, KeyConditionExpression=Key("pk").eq(uc_id) & Key("sk").begins_with("MOV#"))
    assert len([m for m in movs_v2 if m.get("movementType") == "EVENT_RETURN_VARIANCE"]) == 1, movs_v2
    assert not [m for m in movs_v2 if m.get("movementType") == "SHOW_AND_SELL_FINALIZATION_VARIANCE"], movs_v2
    bal_v2 = ledger.get_item(Key={"pk": uc_id, "sk": f"BAL#{pid}"}, ConsistentRead=True)["Item"]
    assert sum(int(m.get("physicalDelta", 0)) for m in movs_v2 if m.get("productId") == pid) == int(
        bal_v2["kernelPhysicalQty"]
    )

    # Reopen + v3 restoring expectedReturnQty (pd == +1): 1 new EVENT_RETURN_VARIANCE +1 matching balance.
    reopen_v3 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{f_seg}/reopen",
        token=owner_token,
        body={"expectedVersion": ctx._event_version(uc_id, fin_eid), "reason": "Recovered carton"},
    )
    assert reopen_v3.status == 200, reopen_v3.raw
    fin_v3 = ctx.request(
        "POST",
        f"/api/v1/show-and-sells/{f_seg}/finalize",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, fin_eid),
            "returnLines": [{"productId": pid, "actualReturnQty": 1}],
            "actualCashCents": 4000,
        },
    )
    assert fin_v3.status == 200, fin_v3.raw
    movs_v3 = _query_all(ledger, KeyConditionExpression=Key("pk").eq(uc_id) & Key("sk").begins_with("MOV#"))
    v3_vars = sorted(
        (m for m in movs_v3 if m.get("movementType") == "EVENT_RETURN_VARIANCE"),
        key=lambda m: int(m.get("physicalDelta", 0)),
    )
    assert [int(m["physicalDelta"]) for m in v3_vars] == [-1, 1], v3_vars
    assert not [m for m in movs_v3 if m.get("movementType") == "SHOW_AND_SELL_FINALIZATION_VARIANCE"], movs_v3
    bal_v3 = ledger.get_item(Key={"pk": uc_id, "sk": f"BAL#{pid}"}, ConsistentRead=True)["Item"]
    assert sum(int(m.get("physicalDelta", 0)) for m in movs_v3 if m.get("productId") == pid) == int(
        bal_v3["kernelPhysicalQty"]
    )

    # Only later-starting events auto-reduce: ev_next reduces to sellable 1 (4 - 2 sold - 1 variance loss).
    next_alloc = ledger.get_item(
        Key={"pk": uc_id, "sk": f"ALLOC#{pid}#{ev_next['showAndSellId']}"}, ConsistentRead=True
    )["Item"]
    assert int(next_alloc["allocatedQty"]) == 3 and int(next_alloc["remainingQty"]) == 1, next_alloc
    assert int(next_alloc["releasedQty"]) == 2, next_alloc
    prev_alloc = ledger.get_item(
        Key={"pk": uc_id, "sk": f"ALLOC#{pid}#{ev_prev['showAndSellId']}"}, ConsistentRead=True
    )["Item"]
    assert int(prev_alloc["remainingQty"]) == 3 and int(prev_alloc.get("releasedQty", 0)) == 0, prev_alloc

    # FINALIZED event cannot be rescheduled.
    reschedule_final = ctx.request(
        "PATCH",
        f"/api/v1/show-and-sells/{f_seg}",
        token=owner_token,
        body={
            "expectedVersion": ctx._event_version(uc_id, fin_eid),
            "startAt": _iso_offset(-6),
            "endAt": _iso_offset(-3),
        },
    )
    assert reschedule_final.status == 409, reschedule_final.raw
    assert reschedule_final.body["errorCode"] == "CONFLICT", reschedule_final.raw
