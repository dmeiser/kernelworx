# cspell:ignore reswap retarget tablist
from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

import pytest
from boto3.dynamodb.conditions import Key

from tests.live_api.test_floci_phase1_security import (
    LiveUser,
    _decode_jwt_payload,
    _eventually,
    _query_all,
    _seg,
    admin_mfa,
    clients,
    floci_stack,
    security_contract,
)
from tests.live_api.test_floci_phase2_ui_security import (
    _assert_html_ok,
    _form_request,
)
from tests.live_api.test_floci_phase3_units_security import (
    UnitLiveContext,
    _assert_no_store,
)

__all__ = ["admin_mfa", "clients", "ctx", "floci_stack"]

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_REVERSE_BTN_RE = re.compile(r'data-testid="reverse-btn-([^"]+)"')
_NEXT_TOKEN_RE = re.compile(r"nextToken=([^&\"']+)")
_ORDER_ERROR_ID_RE = re.compile(r'id="(kw-order-error-[^"]+)"')
_FORBIDDEN_PII_KEYS = frozenset(
    {
        "customerName",
        "customerPhone",
        "customerEmail",
        "customerAddress",
        "notes",
        "receiptToken",
    }
)
_FORBIDDEN_PII_SUBSTRINGS = (
    "secret customer",
    "3035550199",
    "555-0199",
    "5550199",
    "999 secret ln",
    "80202",
    "private gate code",
    "secret-buyer@example.com",
    "secret-receipt-token-999",
)
_XSS_RECEIPT_REASON = "<script>alert('inv')</script>"
_XSS_RECEIPT_ESCAPED = "&lt;script&gt;alert(&#39;inv&#39;)&lt;/script&gt;"
_XSS_ADJUSTMENT_REASON = "<script>alert('inv-adj')</script>"
_XSS_ADJUSTMENT_ESCAPED = "&lt;script&gt;alert(&#39;inv-adj&#39;)&lt;/script&gt;"


@dataclass(frozen=True)
class InventoryScenario:
    owner: LiveUser
    scout_parent: LiveUser
    unit_id: str
    uc_id: str
    join_code: str
    catalog_id: str
    product_id: str
    second_product_id: str
    profile_id: str
    campaign_id: str


class InventoryLiveContext(UnitLiveContext):
    def track_ledger_idempotency(
        self,
        actor_account_id: str,
        operation: str,
        unit_campaign_id: str,
        key: str,
    ) -> str:
        self.ledger_keys.add((f"IDEM#{actor_account_id}#{operation}#{unit_campaign_id}#{key}", "IDEM"))
        return key

    def join_scout(self, scout_parent: LiveUser, join_code: str, profile_id: str) -> dict[str, Any]:
        resp = self.request(
            "POST",
            "/api/v1/units/join",
            token=scout_parent.id_token,
            body={"joinCode": join_code, "profileId": profile_id},
        )
        assert resp.status == 201, resp.raw
        _assert_no_store(resp)
        self.campaign_keys.add((profile_id, str(resp.body["campaignId"])))
        return dict(resp.body)

    def create_order(
        self,
        user: LiveUser,
        campaign_id: str,
        line_items: list[dict[str, Any]],
        **overrides: Any,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "customerName": "Test Customer",
            "orderDate": "2026-10-15",
            "paymentMethod": "Cash",
            "lineItems": line_items,
            **overrides,
        }
        resp = self.request(
            "POST",
            f"/api/v1/campaigns/{_seg(campaign_id)}/orders",
            token=user.id_token,
            body=payload,
        )
        assert resp.status == 201, resp.raw
        return dict(resp.body)

    def setup_inventory_scenario(
        self,
        *,
        council_need_basis: str = "PHYSICAL_STOCK",
        seller_name: str = "Scout Alpha",
    ) -> InventoryScenario:
        owner = self.make_user()
        scout_parent = self.make_user()
        unit = self.create_unit(owner, councilNeedBasis=council_need_basis)
        unit_id = str(unit["unitId"])
        catalog = self.create_catalog(
            owner,
            products=[
                {"productName": "Butter Popcorn", "priceCents": 2000, "sortOrder": 0},
                {"productName": "Caramel Corn", "priceCents": 1500, "sortOrder": 1},
            ],
        )
        catalog_id = str(catalog["catalogId"])
        products = catalog["products"]
        product_id = str(products[0]["productId"])
        second_product_id = str(products[1]["productId"])
        unit_campaign = self.create_unit_campaign(owner, unit_id, catalog_id)
        uc_id = str(unit_campaign["unitCampaignId"])
        join_code = str(unit_campaign["joinCode"])
        profile = self.create_profile(scout_parent, seller_name=seller_name)
        profile_id = str(profile["profileId"])
        membership = self.join_scout(scout_parent, join_code, profile_id)
        campaign_id = str(membership["campaignId"])
        return InventoryScenario(
            owner=owner,
            scout_parent=scout_parent,
            unit_id=unit_id,
            uc_id=uc_id,
            join_code=join_code,
            catalog_id=catalog_id,
            product_id=product_id,
            second_product_id=second_product_id,
            profile_id=profile_id,
            campaign_id=campaign_id,
        )


def _find_product(inventory_body: dict[str, Any], product_id: str) -> dict[str, Any]:
    return next(product for product in inventory_body["products"] if product["productId"] == product_id)


def _assert_no_pii_in_json(
    obj: Any,
    forbidden_keys: frozenset[str],
    forbidden_substrings: tuple[str, ...],
) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            assert str(key) not in forbidden_keys, f"Forbidden PII key {key!r} leaked in JSON"
            _assert_no_pii_in_json(value, forbidden_keys, forbidden_substrings)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_pii_in_json(item, forbidden_keys, forbidden_substrings)
    elif isinstance(obj, str):
        lowered = obj.lower()
        for secret in forbidden_substrings:
            assert secret not in lowered, f"Forbidden PII value {secret!r} leaked in JSON string {obj!r}"


def _send_tiered(
    ctx_obj: InventoryLiveContext,
    tier: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    payload: Any = None,
    csrf: bool = True,
) -> Any:
    if tier == "ui":
        return _form_request(
            ctx_obj,
            method,
            path,
            token=token,
            form=payload,
            csrf=csrf,
            htmx=csrf,
        )
    return ctx_obj.request(method, path, token=token, body=payload, csrf=csrf)


def _route_matrix(
    scenario: InventoryScenario,
    order_id: str,
    line_item_id: str,
    fulfillment_id: str,
) -> list[tuple[str, str, str, Any]]:
    uid = _seg(scenario.unit_id)
    uc_id = _seg(scenario.uc_id)
    oid = _seg(order_id)
    fid = _seg(fulfillment_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_id}"
    ui_base = f"/api/ui/inventory/unit-campaigns/{uc_id}"
    return [
        ("ui", "GET", f"/api/ui/units/{uid}/campaigns/{uc_id}/shell?tab=inventory", None),
        ("v1", "GET", v1_base, None),
        (
            "v1",
            "POST",
            f"{v1_base}/receipts",
            {"productId": scenario.product_id, "quantity": 1, "expectedVersion": 0},
        ),
        (
            "v1",
            "POST",
            f"{v1_base}/adjustments",
            {"productId": scenario.product_id, "quantityDelta": 1, "reason": "Probe", "expectedVersion": 0},
        ),
        (
            "v1",
            "PATCH",
            f"{v1_base}/council-on-order",
            {"productId": scenario.product_id, "quantityDelta": 1, "expectedVersion": 0},
        ),
        (
            "v1",
            "POST",
            f"{v1_base}/custody/issue",
            {
                "profileId": scenario.profile_id,
                "productId": scenario.product_id,
                "quantity": 1,
                "expectedBalanceVersion": 0,
                "expectedCustodyVersion": 0,
            },
        ),
        (
            "v1",
            "POST",
            f"{v1_base}/custody/return",
            {
                "profileId": scenario.profile_id,
                "productId": scenario.product_id,
                "quantity": 1,
                "expectedBalanceVersion": 0,
                "expectedCustodyVersion": 0,
            },
        ),
        ("v1", "GET", f"{v1_base}/movements", None),
        ("v1", "GET", f"{v1_base}/unit-orders", None),
        (
            "v1",
            "POST",
            f"{v1_base}/orders/{oid}/fulfill",
            {
                "lineItemId": line_item_id,
                "source": "KERNEL_STOCK",
                "quantity": 1,
                "expectedFulfillmentVersion": 1,
            },
        ),
        (
            "v1",
            "POST",
            f"{v1_base}/orders/{oid}/fulfillments/{fid}/reverse",
            {"expectedFulfillmentVersion": 1},
        ),
        ("ui", "GET", f"{ui_base}/stock", None),
        ("ui", "GET", f"{ui_base}/custody", None),
        (
            "ui",
            "POST",
            f"{ui_base}/receipts",
            {"productId": scenario.product_id, "quantity": "1", "expectedVersion": "0"},
        ),
        (
            "ui",
            "POST",
            f"{ui_base}/adjustments",
            {"productId": scenario.product_id, "quantityDelta": "1", "reason": "Probe", "expectedVersion": "0"},
        ),
        (
            "ui",
            "POST",
            f"{ui_base}/council-on-order",
            {"productId": scenario.product_id, "quantityDelta": "1", "expectedVersion": "0"},
        ),
        (
            "ui",
            "POST",
            f"{ui_base}/custody/issue",
            {
                "profileId": scenario.profile_id,
                "productId": scenario.product_id,
                "quantity": "1",
                "expectedBalanceVersion": "0",
                "expectedCustodyVersion": "0",
            },
        ),
        (
            "ui",
            "POST",
            f"{ui_base}/custody/return",
            {
                "profileId": scenario.profile_id,
                "productId": scenario.product_id,
                "quantity": "1",
                "expectedBalanceVersion": "0",
                "expectedCustodyVersion": "0",
            },
        ),
        ("ui", "GET", f"{ui_base}/movements", None),
        ("ui", "GET", f"{ui_base}/fulfillment", None),
        (
            "ui",
            "POST",
            f"{ui_base}/orders/{oid}/fulfill",
            {
                "lineItemId": line_item_id,
                "source": "KERNEL_STOCK",
                "quantity": "1",
                "expectedFulfillmentVersion": "1",
            },
        ),
        (
            "ui",
            "POST",
            f"{ui_base}/orders/{oid}/fulfillments/{fid}/reverse",
            {"expectedFulfillmentVersion": "1"},
        ),
    ]


@pytest.fixture
def ctx(floci_stack: dict[str, str], clients: dict[str, Any]) -> Iterator[InventoryLiveContext]:
    context = InventoryLiveContext(floci_stack, clients)
    try:
        yield context
    finally:
        context.cleanup()


def test_inventory_auth_csrf_cross_tenant_and_global_admin_isolation(
    ctx: InventoryLiveContext,
    admin_mfa: LiveUser,
) -> None:
    scenario = ctx.setup_inventory_scenario()
    other_admin = ctx.make_user()
    other_unit = ctx.create_unit(other_admin)
    other_uid = str(other_unit["unitId"])
    uc_seg = _seg(scenario.uc_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"

    receipt = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.product_id, "quantity": 5, "expectedVersion": 0},
    )
    assert receipt.status == 201, receipt.raw

    issued = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=scenario.owner.id_token,
        body={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 2,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 0,
        },
    )
    assert issued.status == 201, issued.raw

    order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 3}],
    )
    order_id = str(order["orderId"])
    line_item_id = str(order["lineItems"][0]["lineItemId"])

    fulfilled = ctx.request(
        "POST",
        f"{v1_base}/orders/{_seg(order_id)}/fulfill",
        token=scenario.owner.id_token,
        body={
            "lineItemId": line_item_id,
            "source": "KERNEL_STOCK",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
        },
    )
    assert fulfilled.status == 200, fulfilled.raw
    fulfillment_id = str(fulfilled.body["fulfillment"]["fulfillmentId"])

    admin_claims = _decode_jwt_payload(admin_mfa.id_token)
    assert admin_claims.get("mfa") is True, admin_claims
    assert "ADMIN" in admin_claims.get("cognito:groups", []), admin_claims

    routes = _route_matrix(scenario, order_id, line_item_id, fulfillment_id)
    assert len(routes) == 22
    assert sum(1 for _, method, _, _ in routes if method in _MUTATING_METHODS) == 14

    for tier, method, path, payload in routes:
        anon = _send_tiered(ctx, tier, method, path, payload=payload)
        assert anon.status == 401, f"Anonymous {method} {path} returned {anon.status}: {anon.raw}"

        wrong_token = _send_tiered(ctx, tier, method, path, token=scenario.owner.access_token, payload=payload)
        assert wrong_token.status == 401, (
            f"Access-token {method} {path} returned {wrong_token.status}: {wrong_token.raw}"
        )

        if method in _MUTATING_METHODS:
            no_csrf = _send_tiered(ctx, tier, method, path, token=scenario.owner.id_token, payload=payload, csrf=False)
            assert no_csrf.status == 403, f"No-CSRF {method} {path} returned {no_csrf.status}: {no_csrf.raw}"
            assert no_csrf.body["message"] == "Missing CSRF header", no_csrf.raw

        for label, actor_token in (
            ("Scout parent", scenario.scout_parent.id_token),
            ("Cross-unit admin", other_admin.id_token),
            ("Global ADMIN", admin_mfa.id_token),
        ):
            denied = _send_tiered(ctx, tier, method, path, token=actor_token, payload=payload)
            assert denied.status == 404, f"{label} {method} {path} returned {denied.status}: {denied.raw}"
            assert denied.body["errorCode"] == "NOT_FOUND", denied.raw

    mismatched_shell = _form_request(
        ctx,
        "GET",
        f"/api/ui/units/{_seg(other_uid)}/campaigns/{uc_seg}/shell?tab=inventory",
        token=other_admin.id_token,
    )
    assert mismatched_shell.status == 404, mismatched_shell.raw
    assert mismatched_shell.body["errorCode"] == "NOT_FOUND", mismatched_shell.raw

    malformed_form = {
        "productId": scenario.product_id,
        "profileId": scenario.profile_id,
        "quantity": "not-an-int",
        "quantityDelta": "not-an-int",
        "expectedVersion": "bad",
        "expectedBalanceVersion": "bad",
        "expectedCustodyVersion": "bad",
        "expectedFulfillmentVersion": "bad",
    }
    for tier, method, path, _ in routes:
        if tier != "ui" or method not in _MUTATING_METHODS:
            continue
        for label, actor_token in (
            ("Cross-unit admin", other_admin.id_token),
            ("Scout parent", scenario.scout_parent.id_token),
        ):
            denied = _form_request(ctx, method, path, token=actor_token, form=malformed_form)
            assert denied.status == 404, f"{label} malformed {method} {path} returned {denied.status}: {denied.raw}"
            assert denied.body["errorCode"] == "NOT_FOUND", denied.raw

    after = ctx.request("GET", v1_base, token=scenario.owner.id_token)
    assert after.status == 200, after.raw
    product_state = _find_product(after.body, scenario.product_id)
    assert product_state["kernelPhysicalQty"] == 2
    assert product_state["version"] == 3

    stored_order = ctx.table("orders").get_item(
        Key={"campaignId": scenario.campaign_id, "orderId": order_id},
        ConsistentRead=True,
    )["Item"]
    assert int(stored_order["fulfillmentVersion"]) == 1


def test_inventory_immediate_revocation_replay(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario()
    admin_b = ctx.make_user()
    uid_seg = _seg(scenario.unit_id)
    uc_seg = _seg(scenario.uc_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"
    ui_base = f"/api/ui/inventory/unit-campaigns/{uc_seg}"

    receipt = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.product_id, "quantity": 5, "expectedVersion": 0},
    )
    assert receipt.status == 201, receipt.raw
    order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 2}],
    )
    order_id = str(order["orderId"])
    line_item_id = str(order["lineItems"][0]["lineItemId"])

    invite = ctx.create_unit_invite(scenario.owner, scenario.unit_id, expiresInDays=7)
    redeemed = ctx.request(
        "POST",
        "/api/v1/units/invites/redeem",
        token=admin_b.id_token,
        body={"inviteCode": invite["inviteCode"]},
    )
    assert redeemed.status == 200, redeemed.raw

    read_targets = [
        ("v1", v1_base),
        ("v1", f"{v1_base}/movements"),
        ("v1", f"{v1_base}/unit-orders"),
        ("ui", f"{ui_base}/stock"),
        ("ui", f"{ui_base}/custody"),
        ("ui", f"{ui_base}/fulfillment"),
        ("ui", f"/api/ui/units/{uid_seg}/campaigns/{uc_seg}/shell?tab=inventory"),
    ]
    for tier, path in read_targets:
        allowed = _send_tiered(ctx, tier, "GET", path, token=admin_b.id_token)
        assert allowed.status == 200, f"Granted {path} returned {allowed.status}: {allowed.raw}"
        _assert_no_store(allowed)

    revoked = ctx.request(
        "DELETE",
        f"/api/v1/units/{uid_seg}/admins/{_seg(admin_b.account_id)}",
        token=scenario.owner.id_token,
    )
    assert revoked.status == 200, revoked.raw
    assert revoked.body["deleted"] is True

    for tier, path in read_targets:
        denied = _send_tiered(ctx, tier, "GET", path, token=admin_b.id_token)
        assert denied.status == 404, f"Revoked replay GET {path} returned {denied.status}: {denied.raw}"

    mutation_replays = [
        (
            "v1",
            "POST",
            f"{v1_base}/receipts",
            {"productId": scenario.product_id, "quantity": 1, "expectedVersion": 1},
        ),
        (
            "v1",
            "POST",
            f"{v1_base}/orders/{_seg(order_id)}/fulfill",
            {
                "lineItemId": line_item_id,
                "source": "KERNEL_STOCK",
                "quantity": 1,
                "expectedFulfillmentVersion": 0,
            },
        ),
        (
            "ui",
            "POST",
            f"{ui_base}/receipts",
            {"productId": scenario.product_id, "quantity": "1", "expectedVersion": "1"},
        ),
    ]
    for tier, method, path, payload in mutation_replays:
        denied = _send_tiered(ctx, tier, method, path, token=admin_b.id_token, payload=payload)
        assert denied.status == 404, f"Revoked replay {method} {path} returned {denied.status}: {denied.raw}"


@security_contract("GET /api/v1/inventory/unit-campaigns/{unitCampaignId}/unit-orders")
def test_unit_orders_pii_redaction_json_and_html(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario(seller_name="Redacted Test Scout")
    order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 2}],
        customerName="Secret Customer",
        customerPhone="3035550199",
        customerAddress={"street": "999 Secret Ln", "city": "Denver", "state": "CO", "zipCode": "80202"},
        notes="Private gate code",
    )
    order_id = str(order["orderId"])

    ctx.table("orders").update_item(
        Key={"campaignId": scenario.campaign_id, "orderId": order_id},
        UpdateExpression="SET customerEmail = :email, receiptToken = :rtok",
        ExpressionAttributeValues={
            ":email": "secret-buyer@example.com",
            ":rtok": "secret-receipt-token-999",
        },
    )

    uc_seg = _seg(scenario.uc_id)

    def _fetch_orders() -> Any:
        return ctx.request(
            "GET", f"/api/v1/inventory/unit-campaigns/{uc_seg}/unit-orders", token=scenario.owner.id_token
        )

    orders_resp = _eventually(
        _fetch_orders,
        lambda r: r.status == 200 and any(row["orderId"] == order_id for row in r.body.get("orders", [])),
    )
    assert orders_resp.status == 200, orders_resp.raw
    _assert_no_store(orders_resp)
    assert any(row["orderId"] == order_id for row in orders_resp.body["orders"]), orders_resp.raw
    _assert_no_pii_in_json(orders_resp.body, _FORBIDDEN_PII_KEYS, _FORBIDDEN_PII_SUBSTRINGS)

    fulfillment_html = _form_request(
        ctx,
        "GET",
        f"/api/ui/inventory/unit-campaigns/{uc_seg}/fulfillment",
        token=scenario.owner.id_token,
    )
    _assert_html_ok(fulfillment_html)
    _assert_no_store(fulfillment_html)
    assert order_id in fulfillment_html.raw
    assert "Redacted Test Scout" in fulfillment_html.raw
    lowered_html = fulfillment_html.raw.lower()
    for pii_key in _FORBIDDEN_PII_KEYS:
        assert pii_key.lower() not in lowered_html, f"Forbidden PII key {pii_key!r} appeared in fulfillment HTML"
    for secret in _FORBIDDEN_PII_SUBSTRINGS:
        assert secret not in lowered_html, f"Forbidden PII string {secret!r} appeared in fulfillment HTML"


@security_contract("GET /api/v1/inventory/unit-campaigns/{unitCampaignId}/movements")
def test_inventory_xss_auto_escaping(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario()
    uc_seg = _seg(scenario.uc_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"
    ui_base = f"/api/ui/inventory/unit-campaigns/{uc_seg}"

    receipt = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.product_id, "quantity": 3, "reason": _XSS_RECEIPT_REASON, "expectedVersion": 0},
    )
    assert receipt.status == 201, receipt.raw

    adjustment = ctx.request(
        "POST",
        f"{v1_base}/adjustments",
        token=scenario.owner.id_token,
        body={
            "productId": scenario.product_id,
            "quantityDelta": 1,
            "reason": _XSS_ADJUSTMENT_REASON,
            "expectedVersion": 1,
        },
    )
    assert adjustment.status == 201, adjustment.raw

    movements_json = ctx.request("GET", f"{v1_base}/movements", token=scenario.owner.id_token)
    assert movements_json.status == 200, movements_json.raw
    _assert_no_store(movements_json)
    assert len(movements_json.body["movements"]) == 2

    stock_html = _form_request(ctx, "GET", f"{ui_base}/stock", token=scenario.owner.id_token)
    _assert_html_ok(stock_html)
    _assert_no_store(stock_html)
    assert "<script>alert" not in stock_html.raw
    movements_path = f"{ui_base}/movements"
    html_resp = _form_request(ctx, "GET", movements_path, token=scenario.owner.id_token)
    _assert_html_ok(html_resp)
    _assert_no_store(html_resp)
    assert "<script>alert" not in html_resp.raw
    assert _XSS_RECEIPT_ESCAPED in html_resp.raw
    assert _XSS_ADJUSTMENT_ESCAPED in html_resp.raw


@security_contract(
    "GET /api/v1/inventory/unit-campaigns/{unitCampaignId}",
    "POST /api/v1/inventory/unit-campaigns/{unitCampaignId}/receipts",
    "POST /api/v1/inventory/unit-campaigns/{unitCampaignId}/adjustments",
    "PATCH /api/v1/inventory/unit-campaigns/{unitCampaignId}/council-on-order",
    "POST /api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/issue",
    "POST /api/v1/inventory/unit-campaigns/{unitCampaignId}/custody/return",
    "POST /api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfill",
    "POST /api/v1/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfillments/{fulfillmentId}/reverse",
)
def test_inventory_idempotency_replay_and_payload_mismatch(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario()
    uc_seg = _seg(scenario.uc_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"
    order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 4}],
    )
    order_id = str(order["orderId"])
    line_item_id = str(order["lineItems"][0]["lineItemId"])
    oid_seg = _seg(order_id)

    def _run_idem_check(
        *,
        operation: str,
        method: str,
        path: str,
        payload: dict[str, Any],
        altered_payload: dict[str, Any],
        expected_status: int,
        assert_state: Any,
        idem_key: str | None = None,
    ) -> Any:
        key = idem_key or ctx.track_ledger_idempotency(
            scenario.owner.account_id,
            operation,
            scenario.uc_id,
            f"idem-{uuid.uuid4().hex}",
        )
        body = {**payload, "idempotencyKey": key}
        first = ctx.request(method, path, token=scenario.owner.id_token, body=body)
        assert first.status == expected_status, first.raw
        _assert_no_store(first)

        replay = ctx.request(method, path, token=scenario.owner.id_token, body=body)
        assert replay.status == expected_status, replay.raw
        assert replay.body == first.body

        inventory = ctx.request("GET", v1_base, token=scenario.owner.id_token)
        assert inventory.status == 200, inventory.raw
        _assert_no_store(inventory)
        assert_state(_find_product(inventory.body, scenario.product_id))

        mismatch = ctx.request(
            method,
            path,
            token=scenario.owner.id_token,
            body={**altered_payload, "idempotencyKey": key},
        )
        assert mismatch.status == 400, mismatch.raw
        assert mismatch.body["errorCode"] == "INVALID_INPUT", mismatch.raw
        return first

    _run_idem_check(
        operation="recordReceipt",
        method="POST",
        path=f"{v1_base}/receipts",
        payload={"productId": scenario.product_id, "quantity": 6, "expectedVersion": 0},
        altered_payload={"productId": scenario.product_id, "quantity": 7, "expectedVersion": 0},
        expected_status=201,
        assert_state=lambda p: p["kernelPhysicalQty"] == 6 and p["version"] == 1 or pytest.fail(str(p)),
    )
    _run_idem_check(
        operation="recordAdjustment",
        method="POST",
        path=f"{v1_base}/adjustments",
        payload={
            "productId": scenario.product_id,
            "quantityDelta": 2,
            "reason": "Count found",
            "expectedVersion": 1,
        },
        altered_payload={
            "productId": scenario.product_id,
            "quantityDelta": 3,
            "reason": "Count found",
            "expectedVersion": 1,
        },
        expected_status=201,
        assert_state=lambda p: p["kernelPhysicalQty"] == 8 and p["version"] == 2 or pytest.fail(str(p)),
    )
    _run_idem_check(
        operation="updateCouncilOnOrder",
        method="PATCH",
        path=f"{v1_base}/council-on-order",
        payload={"productId": scenario.product_id, "quantityDelta": 5, "expectedVersion": 2},
        altered_payload={"productId": scenario.product_id, "quantityDelta": 6, "expectedVersion": 2},
        expected_status=200,
        assert_state=lambda p: p["councilOnOrderQty"] == 5 and p["version"] == 3 or pytest.fail(str(p)),
    )
    _run_idem_check(
        operation="issueCustody",
        method="POST",
        path=f"{v1_base}/custody/issue",
        payload={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 3,
            "expectedBalanceVersion": 3,
            "expectedCustodyVersion": 0,
        },
        altered_payload={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 4,
            "expectedBalanceVersion": 3,
            "expectedCustodyVersion": 0,
        },
        expected_status=201,
        assert_state=lambda p: (
            p["kernelPhysicalQty"] == 5 and p["withScoutQty"] == 3 and p["version"] == 4 or pytest.fail(str(p))
        ),
    )
    _run_idem_check(
        operation="returnCustody",
        method="POST",
        path=f"{v1_base}/custody/return",
        payload={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 1,
            "expectedBalanceVersion": 4,
            "expectedCustodyVersion": 1,
        },
        altered_payload={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 2,
            "expectedBalanceVersion": 4,
            "expectedCustodyVersion": 1,
        },
        expected_status=201,
        assert_state=lambda p: (
            p["kernelPhysicalQty"] == 6 and p["withScoutQty"] == 2 and p["version"] == 5 or pytest.fail(str(p))
        ),
    )
    fulfill_key = ctx.track_ledger_idempotency(
        scenario.owner.account_id,
        "fulfillOrder",
        scenario.uc_id,
        f"idem-{uuid.uuid4().hex}",
    )
    fulfilled = _run_idem_check(
        operation="fulfillOrder",
        method="POST",
        path=f"{v1_base}/orders/{oid_seg}/fulfill",
        payload={
            "lineItemId": line_item_id,
            "source": "KERNEL_STOCK",
            "quantity": 2,
            "expectedFulfillmentVersion": 0,
        },
        altered_payload={
            "lineItemId": line_item_id,
            "source": "KERNEL_STOCK",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
        },
        expected_status=200,
        assert_state=lambda p: p["kernelPhysicalQty"] == 4 and p["version"] == 6 or pytest.fail(str(p)),
        idem_key=fulfill_key,
    )
    assert fulfilled.body["order"]["fulfillmentVersion"] == 1
    assert fulfilled.body["order"]["lineItems"][0]["fulfilledQuantity"] == 2

    fulfillment_id = str(fulfilled.body["fulfillment"]["fulfillmentId"])
    reverse_key = ctx.track_ledger_idempotency(
        scenario.owner.account_id,
        "reverseFulfillment",
        scenario.uc_id,
        f"idem-{uuid.uuid4().hex}",
    )
    reversed_resp = _run_idem_check(
        operation="reverseFulfillment",
        method="POST",
        path=f"{v1_base}/orders/{oid_seg}/fulfillments/{_seg(fulfillment_id)}/reverse",
        payload={"expectedFulfillmentVersion": 1, "reason": "Reverse via idem"},
        altered_payload={"expectedFulfillmentVersion": 1, "reason": "Different"},
        expected_status=200,
        assert_state=lambda p: p["kernelPhysicalQty"] == 6 and p["version"] == 7 or pytest.fail(str(p)),
        idem_key=reverse_key,
    )
    assert reversed_resp.body["order"]["fulfillmentVersion"] == 2
    assert reversed_resp.body["order"]["lineItems"][0]["fulfilledQuantity"] == 0

    second_order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 4}],
    )
    second_oid = str(second_order["orderId"])
    second_line_id = str(second_order["lineItems"][0]["lineItemId"])
    second_oid_seg = _seg(second_oid)

    for fulfill_body in (
        {
            "lineItemId": line_item_id,
            "source": "KERNEL_STOCK",
            "quantity": 2,
            "expectedFulfillmentVersion": 0,
            "idempotencyKey": fulfill_key,
        },
        {
            "orderId": order_id,
            "lineItemId": line_item_id,
            "source": "KERNEL_STOCK",
            "quantity": 2,
            "expectedFulfillmentVersion": 0,
            "idempotencyKey": fulfill_key,
        },
    ):
        cross_fulfill = ctx.request(
            "POST",
            f"{v1_base}/orders/{second_oid_seg}/fulfill",
            token=scenario.owner.id_token,
            body=fulfill_body,
        )
        assert cross_fulfill.status == 400, cross_fulfill.raw
        assert cross_fulfill.body["errorCode"] == "INVALID_INPUT", cross_fulfill.raw

    second_fulfilled = ctx.request(
        "POST",
        f"{v1_base}/orders/{second_oid_seg}/fulfill",
        token=scenario.owner.id_token,
        body={
            "lineItemId": second_line_id,
            "source": "KERNEL_STOCK",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
        },
    )
    assert second_fulfilled.status == 200, second_fulfilled.raw
    second_fid = str(second_fulfilled.body["fulfillment"]["fulfillmentId"])

    for reverse_body in (
        {
            "expectedFulfillmentVersion": 1,
            "reason": "Cross reverse",
            "idempotencyKey": reverse_key,
        },
        {
            "expectedFulfillmentVersion": 1,
            "reason": "Cross reverse",
            "idempotencyKey": reverse_key,
            "orderId": order_id,
            "fulfillmentId": fulfillment_id,
        },
    ):
        cross_reverse = ctx.request(
            "POST",
            f"{v1_base}/orders/{second_oid_seg}/fulfillments/{_seg(second_fid)}/reverse",
            token=scenario.owner.id_token,
            body=reverse_body,
        )
        assert cross_reverse.status == 400, cross_reverse.raw
        assert cross_reverse.body["errorCode"] == "INVALID_INPUT", cross_reverse.raw

    second_a_fulfilled = ctx.request(
        "POST",
        f"{v1_base}/orders/{oid_seg}/fulfill",
        token=scenario.owner.id_token,
        body={
            "lineItemId": line_item_id,
            "source": "KERNEL_STOCK",
            "quantity": 1,
            "expectedFulfillmentVersion": 2,
        },
    )
    assert second_a_fulfilled.status == 200, second_a_fulfilled.raw
    second_a_fid = str(second_a_fulfilled.body["fulfillment"]["fulfillmentId"])
    spoofed_same_order_reverse = ctx.request(
        "POST",
        f"{v1_base}/orders/{oid_seg}/fulfillments/{_seg(second_a_fid)}/reverse",
        token=scenario.owner.id_token,
        body={
            "expectedFulfillmentVersion": 1,
            "reason": "Cross reverse",
            "idempotencyKey": reverse_key,
            "fulfillmentId": fulfillment_id,
        },
    )
    assert spoofed_same_order_reverse.status == 400, spoofed_same_order_reverse.raw
    assert spoofed_same_order_reverse.body["errorCode"] == "INVALID_INPUT", spoofed_same_order_reverse.raw


def test_season_closeout_removed_scout_return_and_consume_scout_custody(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario()
    removed_profile = ctx.create_profile(scenario.scout_parent, seller_name="Scout Removed")
    removed_pid = str(removed_profile["profileId"])
    ctx.join_scout(scenario.scout_parent, scenario.join_code, removed_pid)

    uid_seg = _seg(scenario.unit_id)
    uc_seg = _seg(scenario.uc_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"

    receipt = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.product_id, "quantity": 10, "expectedVersion": 0},
    )
    assert receipt.status == 201, receipt.raw

    issue_active = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=scenario.owner.id_token,
        body={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 3,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 0,
        },
    )
    assert issue_active.status == 201, issue_active.raw

    issue_removed = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=scenario.owner.id_token,
        body={
            "profileId": removed_pid,
            "productId": scenario.product_id,
            "quantity": 2,
            "expectedBalanceVersion": 2,
            "expectedCustodyVersion": 0,
        },
    )
    assert issue_removed.status == 201, issue_removed.raw

    short_order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 5}],
        fulfillmentMode="CONSUME_SCOUT_CUSTODY",
    )
    assert short_order["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert short_order["fulfillmentVersion"] == 1
    assert short_order["lineItems"][0]["quantity"] == 5
    assert short_order["lineItems"][0]["fulfilledQuantity"] == 3
    assert len(short_order["fulfillments"]) == 1
    assert short_order["fulfillments"][0]["source"] == "SCOUT_CUSTODY"
    assert short_order["fulfillments"][0]["quantity"] == 3

    after_consume = _eventually(
        lambda: ctx.request("GET", v1_base, token=scenario.owner.id_token),
        lambda r: r.status == 200 and _find_product(r.body, scenario.product_id)["unfulfilledIndividualOrderQty"] == 2,
    )
    product_after_consume = _find_product(after_consume.body, scenario.product_id)
    assert product_after_consume["kernelPhysicalQty"] == 5
    assert product_after_consume["withScoutQty"] == 2
    assert product_after_consume["unfulfilledIndividualOrderQty"] == 2

    personal_catalog = ctx.create_catalog(scenario.scout_parent)
    personal_prod_id = str(personal_catalog["products"][0]["productId"])
    unjoined_campaign = ctx.create_campaign(
        scenario.scout_parent,
        scenario.profile_id,
        str(personal_catalog["catalogId"]),
    )
    unjoined_resp = ctx.request(
        "POST",
        f"/api/v1/campaigns/{_seg(str(unjoined_campaign['campaignId']))}/orders",
        token=scenario.scout_parent.id_token,
        body={
            "customerName": "Unjoined Buyer",
            "orderDate": "2026-10-15",
            "paymentMethod": "Cash",
            "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
            "lineItems": [{"productId": personal_prod_id, "quantity": 1}],
        },
    )
    assert unjoined_resp.status == 201, unjoined_resp.raw
    assert unjoined_resp.body["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert unjoined_resp.body["fulfillmentVersion"] == 0
    assert unjoined_resp.body["fulfillments"] == []
    assert unjoined_resp.body["lineItems"][0]["fulfilledQuantity"] == 0
    assert "unitCampaignId" not in unjoined_resp.body

    removed_member = ctx.request(
        "DELETE",
        f"/api/v1/units/{uid_seg}/campaigns/{uc_seg}/members/{_seg(removed_pid)}?expectedVersion=1",
        token=scenario.owner.id_token,
    )
    assert removed_member.status == 200, removed_member.raw
    assert removed_member.body["status"] == "REMOVED"

    issue_to_removed = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=scenario.owner.id_token,
        body={
            "profileId": removed_pid,
            "productId": scenario.product_id,
            "quantity": 1,
            "expectedBalanceVersion": 3,
            "expectedCustodyVersion": 1,
        },
    )
    assert issue_to_removed.status == 409, issue_to_removed.raw
    assert issue_to_removed.body["error"]["details"]["subcode"] == "SCOUT_NOT_ACTIVE", issue_to_removed.raw

    deactivated = ctx.request(
        "PATCH",
        f"/api/v1/units/{uid_seg}/campaigns/{uc_seg}",
        token=scenario.owner.id_token,
        body={"expectedVersion": 1, "isActive": False},
    )
    assert deactivated.status == 200, deactivated.raw
    assert deactivated.body["isActive"] is False

    issue_inactive = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=scenario.owner.id_token,
        body={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 1,
            "expectedBalanceVersion": 3,
            "expectedCustodyVersion": 2,
        },
    )
    assert issue_inactive.status == 201, issue_inactive.raw
    assert issue_inactive.body["balance"]["kernelPhysicalQty"] == 4
    assert issue_inactive.body["balance"]["version"] == 4
    assert issue_inactive.body["custody"]["withScoutQty"] == 1
    assert issue_inactive.body["custody"]["version"] == 3

    consume_inactive = ctx.request(
        "POST",
        f"/api/v1/campaigns/{_seg(scenario.campaign_id)}/orders",
        token=scenario.scout_parent.id_token,
        body={
            "customerName": "Inactive Custody Buyer",
            "orderDate": "2026-10-15",
            "paymentMethod": "Cash",
            "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
            "lineItems": [{"productId": scenario.product_id, "quantity": 1}],
        },
    )
    assert consume_inactive.status == 201, consume_inactive.raw
    assert consume_inactive.body["fulfillmentMode"] == "CONSUME_SCOUT_CUSTODY"
    assert consume_inactive.body["fulfillmentVersion"] == 0
    assert consume_inactive.body["fulfillments"] == []
    assert consume_inactive.body["lineItems"][0]["fulfilledQuantity"] == 0
    assert "unitCampaignId" not in consume_inactive.body

    inactive_standard = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 1}],
        customerName="Inactive Standard Buyer",
        fulfillmentMode="STANDARD",
    )
    assert "unitId" not in inactive_standard, inactive_standard
    assert "unitCampaignId" not in inactive_standard, inactive_standard
    stored_inactive_standard = ctx.table("orders").get_item(
        Key={"campaignId": scenario.campaign_id, "orderId": str(inactive_standard["orderId"])},
        ConsistentRead=True,
    )["Item"]
    assert "unitId" not in stored_inactive_standard, stored_inactive_standard
    assert "unitCampaignId" not in stored_inactive_standard, stored_inactive_standard

    closeout_receipt = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.product_id, "quantity": 4, "expectedVersion": 4},
    )
    assert closeout_receipt.status == 201, closeout_receipt.raw
    assert closeout_receipt.body["balance"]["kernelPhysicalQty"] == 8
    assert closeout_receipt.body["balance"]["version"] == 5

    closeout_adjustment = ctx.request(
        "POST",
        f"{v1_base}/adjustments",
        token=scenario.owner.id_token,
        body={
            "productId": scenario.product_id,
            "quantityDelta": -1,
            "reason": "Close-out count",
            "expectedVersion": 5,
        },
    )
    assert closeout_adjustment.status == 201, closeout_adjustment.raw
    assert closeout_adjustment.body["balance"]["kernelPhysicalQty"] == 7
    assert closeout_adjustment.body["balance"]["version"] == 6

    removed_return = ctx.request(
        "POST",
        f"{v1_base}/custody/return",
        token=scenario.owner.id_token,
        body={
            "profileId": removed_pid,
            "productId": scenario.product_id,
            "quantity": 2,
            "expectedBalanceVersion": 6,
            "expectedCustodyVersion": 1,
        },
    )
    assert removed_return.status == 201, removed_return.raw
    assert removed_return.body["balance"]["kernelPhysicalQty"] == 9
    assert removed_return.body["balance"]["version"] == 7
    assert removed_return.body["custody"]["withScoutQty"] == 0


def test_inventory_concurrency_races(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario()
    uc_seg = _seg(scenario.uc_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"
    racer_profiles = [scenario.profile_id]
    for index in range(3):
        profile = ctx.create_profile(scenario.scout_parent, seller_name=f"Racer Scout {index}")
        pid = str(profile["profileId"])
        ctx.join_scout(scenario.scout_parent, scenario.join_code, pid)
        racer_profiles.append(pid)

    receipt_a = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.product_id, "quantity": 3, "expectedVersion": 0},
    )
    assert receipt_a.status == 201, receipt_a.raw

    issue_barrier = threading.Barrier(4)

    def _issue_for(profile_id: str) -> Any:
        issue_barrier.wait()
        return ctx.request(
            "POST",
            f"{v1_base}/custody/issue",
            token=scenario.owner.id_token,
            body={
                "profileId": profile_id,
                "productId": scenario.product_id,
                "quantity": 2,
                "expectedBalanceVersion": 1,
                "expectedCustodyVersion": 0,
            },
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        issue_results = [future.result() for future in [pool.submit(_issue_for, pid) for pid in racer_profiles]]

    issue_statuses = [resp.status for resp in issue_results]
    assert issue_statuses.count(201) == 1, [resp.raw for resp in issue_results]
    assert issue_statuses.count(409) == 3, [resp.raw for resp in issue_results]

    after_issue = ctx.request("GET", v1_base, token=scenario.owner.id_token)
    assert after_issue.status == 200, after_issue.raw
    prod_a = _find_product(after_issue.body, scenario.product_id)
    assert prod_a["sellableKernelQty"] == 1
    assert prod_a["kernelPhysicalQty"] == 1
    assert prod_a["withScoutQty"] == 2
    assert prod_a["kernelPhysicalQty"] + prod_a["withScoutQty"] == 3

    over_issue = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=scenario.owner.id_token,
        body={
            "profileId": racer_profiles[0],
            "productId": scenario.product_id,
            "quantity": 2,
            "expectedBalanceVersion": 2,
            "expectedCustodyVersion": 0 if issue_results[0].status != 201 else 1,
        },
    )
    assert over_issue.status == 409, over_issue.raw
    assert over_issue.body["error"]["details"]["subcode"] == "INSUFFICIENT_SELLABLE_STOCK", over_issue.raw

    receipt_b = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.second_product_id, "quantity": 5, "expectedVersion": 0},
    )
    assert receipt_b.status == 201, receipt_b.raw
    issued_b = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=scenario.owner.id_token,
        body={
            "profileId": scenario.profile_id,
            "productId": scenario.second_product_id,
            "quantity": 2,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 0,
        },
    )
    assert issued_b.status == 201, issued_b.raw

    race_b_barrier = threading.Barrier(3)
    campaign_orders_path = f"/api/v1/campaigns/{_seg(scenario.campaign_id)}/orders"

    def _consume_order() -> Any:
        race_b_barrier.wait()
        return ctx.request(
            "POST",
            campaign_orders_path,
            token=scenario.scout_parent.id_token,
            body={
                "customerName": "Race Buyer",
                "orderDate": "2026-10-15",
                "paymentMethod": "Cash",
                "fulfillmentMode": "CONSUME_SCOUT_CUSTODY",
                "lineItems": [{"productId": scenario.second_product_id, "quantity": 2}],
            },
        )

    def _return_stock() -> Any:
        race_b_barrier.wait()
        return ctx.request(
            "POST",
            f"{v1_base}/custody/return",
            token=scenario.owner.id_token,
            body={
                "profileId": scenario.profile_id,
                "productId": scenario.second_product_id,
                "quantity": 2,
                "expectedBalanceVersion": 2,
                "expectedCustodyVersion": 1,
            },
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        order_f1 = pool.submit(_consume_order)
        order_f2 = pool.submit(_consume_order)
        return_f = pool.submit(_return_stock)
        order_responses = [order_f1.result(), order_f2.result()]
        return_resp = return_f.result()

    assert all(resp.status in (201, 409) for resp in (*order_responses, return_resp)), (
        [r.raw for r in order_responses],
        return_resp.raw,
    )
    consumed_by_orders = sum(
        resp.body["lineItems"][0]["fulfilledQuantity"] for resp in order_responses if resp.status == 201
    )
    returned_qty = 2 if return_resp.status == 201 else 0
    assert consumed_by_orders + returned_qty == 2

    custody_row = ctx.ledger_table().get_item(
        Key={"pk": scenario.uc_id, "sk": f"CUSTODY#{scenario.profile_id}#{scenario.second_product_id}"},
        ConsistentRead=True,
    )["Item"]
    assert int(custody_row["withScoutQty"]) == 0
    after_race_b = ctx.request("GET", v1_base, token=scenario.owner.id_token)
    assert after_race_b.status == 200, after_race_b.raw
    prod_b = _find_product(after_race_b.body, scenario.second_product_id)
    assert prod_b["withScoutQty"] == 0
    assert prod_b["kernelPhysicalQty"] == 3 + returned_qty

    race_c_scenario = ctx.setup_inventory_scenario()
    c_uc_seg = _seg(race_c_scenario.uc_id)
    c_base = f"/api/v1/inventory/unit-campaigns/{c_uc_seg}"
    receipt_c = ctx.request(
        "POST",
        f"{c_base}/receipts",
        token=race_c_scenario.owner.id_token,
        body={"productId": race_c_scenario.product_id, "quantity": 5, "expectedVersion": 0},
    )
    assert receipt_c.status == 201, receipt_c.raw
    order_c = ctx.create_order(
        race_c_scenario.scout_parent,
        race_c_scenario.campaign_id,
        [{"productId": race_c_scenario.product_id, "quantity": 4}],
    )
    order_c_id = str(order_c["orderId"])
    line_c_id = str(order_c["lineItems"][0]["lineItemId"])
    fulfilled_c = ctx.request(
        "POST",
        f"{c_base}/orders/{_seg(order_c_id)}/fulfill",
        token=race_c_scenario.owner.id_token,
        body={
            "lineItemId": line_c_id,
            "source": "KERNEL_STOCK",
            "quantity": 2,
            "expectedFulfillmentVersion": 0,
        },
    )
    assert fulfilled_c.status == 200, fulfilled_c.raw
    fulfillment_c_id = str(fulfilled_c.body["fulfillment"]["fulfillmentId"])
    reverse_path = f"{c_base}/orders/{_seg(order_c_id)}/fulfillments/{_seg(fulfillment_c_id)}/reverse"

    rev_barrier = threading.Barrier(2)

    def _reverse() -> Any:
        rev_barrier.wait()
        return ctx.request(
            "POST",
            reverse_path,
            token=race_c_scenario.owner.id_token,
            body={"expectedFulfillmentVersion": 1, "reason": "Race reverse"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        rev_f1 = pool.submit(_reverse)
        rev_f2 = pool.submit(_reverse)
        rev_r1, rev_r2 = rev_f1.result(), rev_f2.result()

    assert sorted([rev_r1.status, rev_r2.status]) == [200, 409], (rev_r1.raw, rev_r2.raw)
    after_race_c = ctx.request("GET", c_base, token=race_c_scenario.owner.id_token)
    assert after_race_c.status == 200, after_race_c.raw
    assert _find_product(after_race_c.body, race_c_scenario.product_id)["kernelPhysicalQty"] == 5

    orders_c = _eventually(
        lambda: ctx.request("GET", f"{c_base}/unit-orders", token=race_c_scenario.owner.id_token),
        lambda r: r.status == 200 and any(row["orderId"] == order_c_id for row in r.body.get("orders", [])),
    )
    projected_c = next(row for row in orders_c.body["orders"] if row["orderId"] == order_c_id)
    assert projected_c["fulfillmentVersion"] == 2
    assert projected_c["lineItems"][0]["fulfilledQuantity"] == 0
    assert sum(1 for entry in projected_c["fulfillments"] if entry["recordType"] == "REVERSAL") == 1

    replay_reversed = ctx.request(
        "POST",
        reverse_path,
        token=race_c_scenario.owner.id_token,
        body={"expectedFulfillmentVersion": 2, "reason": "Duplicate reverse"},
    )
    assert replay_reversed.status == 409, replay_reversed.raw
    assert replay_reversed.body["error"]["details"]["subcode"] == "ALREADY_REVERSED", replay_reversed.raw


@security_contract(
    "GET /api/ui/units/{unitId}/campaigns/{unitCampaignId}/shell",
    "GET /api/ui/inventory/unit-campaigns/{unitCampaignId}/stock",
    "GET /api/ui/inventory/unit-campaigns/{unitCampaignId}/custody",
    "POST /api/ui/inventory/unit-campaigns/{unitCampaignId}/receipts",
    "POST /api/ui/inventory/unit-campaigns/{unitCampaignId}/adjustments",
    "POST /api/ui/inventory/unit-campaigns/{unitCampaignId}/council-on-order",
    "POST /api/ui/inventory/unit-campaigns/{unitCampaignId}/custody/issue",
    "POST /api/ui/inventory/unit-campaigns/{unitCampaignId}/custody/return",
    "GET /api/ui/inventory/unit-campaigns/{unitCampaignId}/movements",
    "GET /api/ui/inventory/unit-campaigns/{unitCampaignId}/fulfillment",
    "POST /api/ui/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfill",
    "POST /api/ui/inventory/unit-campaigns/{unitCampaignId}/orders/{orderId}/fulfillments/{fulfillmentId}/reverse",
)
def test_ui_inventory_shell_mutations_and_ledger_council_need_math(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario(council_need_basis="AFTER_ASSIGNMENTS", seller_name="UI Flow Scout")
    order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 7}],
    )
    order_id = str(order["orderId"])
    line_item_id = str(order["lineItems"][0]["lineItemId"])
    uid_seg = _seg(scenario.unit_id)
    uc_seg = _seg(scenario.uc_id)
    oid_seg = _seg(order_id)
    ui_base = f"/api/ui/inventory/unit-campaigns/{uc_seg}"
    pid = scenario.product_id

    shell = _form_request(
        ctx,
        "GET",
        f"/api/ui/units/{uid_seg}/campaigns/{uc_seg}/shell?tab=inventory",
        token=scenario.owner.id_token,
    )
    _assert_html_ok(shell)
    _assert_no_store(shell)
    assert 'role="tablist"' in shell.raw
    assert 'id="kw-uc-tab-panel"' in shell.raw
    assert 'aria-selected="true"' in shell.raw
    assert "Stock" in shell.raw
    assert "Scout Custody" in shell.raw

    bare_pid = pid.split("#", 1)[-1]
    bare_profile = scenario.profile_id.split("#", 1)[-1]
    stock_view = _form_request(ctx, "GET", f"{ui_base}/stock", token=scenario.owner.id_token)
    _assert_html_ok(stock_view)
    _assert_no_store(stock_view)
    assert "data-kw-unit-campaign-panel" in stock_view.raw
    assert f'data-testid="kernel-physical-{bare_pid}"' in stock_view.raw
    custody_view = _form_request(ctx, "GET", f"{ui_base}/custody", token=scenario.owner.id_token)
    _assert_html_ok(custody_view)
    _assert_no_store(custody_view)
    assert 'id="kw-issue-custody-dialog"' in custody_view.raw
    assert "UC%23" not in custody_view.raw

    receipt_html = _form_request(
        ctx,
        "POST",
        f"{ui_base}/receipts",
        token=scenario.owner.id_token,
        form={"productId": pid, "quantity": "10", "expectedVersion": "0", "reason": "UI Opening Receipt"},
    )
    _assert_html_ok(receipt_html)
    _assert_no_store(receipt_html)
    assert "Receipt recorded" in receipt_html.raw
    assert f'data-testid="kernel-physical-{bare_pid}">10<' in receipt_html.raw

    adjust_html = _form_request(
        ctx,
        "POST",
        f"{ui_base}/adjustments",
        token=scenario.owner.id_token,
        form={"productId": pid, "quantityDelta": "-2", "reason": "UI Count Check", "expectedVersion": "1"},
    )
    _assert_html_ok(adjust_html)
    _assert_no_store(adjust_html)
    assert "Inventory adjustment recorded" in adjust_html.raw
    assert f'data-testid="kernel-physical-{bare_pid}">8<' in adjust_html.raw

    council_html = _form_request(
        ctx,
        "POST",
        f"{ui_base}/council-on-order",
        token=scenario.owner.id_token,
        form={"productId": pid, "quantityDelta": "6", "expectedVersion": "2", "reason": "UI Council PO"},
    )
    _assert_html_ok(council_html)
    _assert_no_store(council_html)
    assert "Council on order updated" in council_html.raw
    assert f'data-testid="council-on-order-{bare_pid}">6<' in council_html.raw

    ui_issue_key = ctx.track_ledger_idempotency(
        scenario.owner.account_id,
        "issueCustody",
        scenario.uc_id,
        f"ui-idem-{uuid.uuid4().hex}",
    )
    issue_form = {
        "profileId": scenario.profile_id,
        "productId": pid,
        "quantity": "3",
        "expectedBalanceVersion": "3",
        "reason": "UI Issue",
        "idempotencyKey": ui_issue_key,
    }
    issue_html = _form_request(
        ctx,
        "POST",
        f"{ui_base}/custody/issue",
        token=scenario.owner.id_token,
        form=issue_form,
    )
    _assert_html_ok(issue_html)
    _assert_no_store(issue_html)
    assert "Scout custody issued" in issue_html.raw
    assert f'id="kw-custody-scout-{bare_profile}"' in issue_html.raw
    assert '<td class="kw-text-right kw-mono" data-label="With Scout">3</td>' in issue_html.raw

    issue_replay = _form_request(
        ctx,
        "POST",
        f"{ui_base}/custody/issue",
        token=scenario.owner.id_token,
        form=issue_form,
    )
    _assert_html_ok(issue_replay)
    _assert_no_store(issue_replay)
    assert f'id="kw-custody-scout-{bare_profile}"' in issue_replay.raw
    assert '<td class="kw-text-right kw-mono" data-label="With Scout">3</td>' in issue_replay.raw
    after_ui_issue_replay = ctx.request(
        "GET", f"/api/v1/inventory/unit-campaigns/{uc_seg}", token=scenario.owner.id_token
    )
    assert after_ui_issue_replay.status == 200, after_ui_issue_replay.raw
    replayed_prod = _find_product(after_ui_issue_replay.body, pid)
    assert replayed_prod["withScoutQty"] == 3
    assert replayed_prod["kernelPhysicalQty"] == 5
    assert replayed_prod["version"] == 4

    return_html = _form_request(
        ctx,
        "POST",
        f"{ui_base}/custody/return",
        token=scenario.owner.id_token,
        form={
            "profileId": scenario.profile_id,
            "productId": pid,
            "quantity": "1",
            "expectedBalanceVersion": "4",
            "expectedCustodyVersion": "1",
            "reason": "UI Return",
        },
    )
    _assert_html_ok(return_html)
    _assert_no_store(return_html)
    assert "Scout custody returned" in return_html.raw
    assert f'id="kw-custody-scout-{bare_profile}"' in return_html.raw
    assert '<td class="kw-text-right kw-mono" data-label="With Scout">2</td>' in return_html.raw

    movements_html = _form_request(ctx, "GET", f"{ui_base}/movements", token=scenario.owner.id_token)
    _assert_html_ok(movements_html)
    _assert_no_store(movements_html)
    for marker in ("UI Opening Receipt", "UI Count Check", "Custody Issued", "Custody Returned"):
        assert marker in movements_html.raw

    fulfillment_html = _eventually(
        lambda: _form_request(ctx, "GET", f"{ui_base}/fulfillment", token=scenario.owner.id_token),
        lambda r: r.status == 200 and order_id in r.raw,
    )
    _assert_html_ok(fulfillment_html)
    _assert_no_store(fulfillment_html)
    assert "Order Fulfillment" in fulfillment_html.raw
    assert order_id in fulfillment_html.raw
    assert "UI Flow Scout" in fulfillment_html.raw

    fulfill_html = _form_request(
        ctx,
        "POST",
        f"{ui_base}/orders/{oid_seg}/fulfill",
        token=scenario.owner.id_token,
        form={
            "lineItemId": line_item_id,
            "source": "KERNEL_STOCK",
            "quantity": "2",
            "expectedFulfillmentVersion": "0",
            "reason": "UI Fulfill",
        },
    )
    _assert_html_ok(fulfill_html)
    _assert_no_store(fulfill_html)
    assert "Order line fulfilled" in fulfill_html.raw
    assert "KERNEL_STOCK" in fulfill_html.raw
    match = _REVERSE_BTN_RE.search(fulfill_html.raw)
    assert match is not None, fulfill_html.raw[:500]
    fulfillment_id = match.group(1)

    reverse_html = _form_request(
        ctx,
        "POST",
        f"{ui_base}/orders/{oid_seg}/fulfillments/{_seg(fulfillment_id)}/reverse",
        token=scenario.owner.id_token,
        form={"expectedFulfillmentVersion": "1", "reason": "UI Reverse"},
    )
    _assert_html_ok(reverse_html)
    _assert_no_store(reverse_html)
    assert "Fulfillment reversed" in reverse_html.raw
    assert "REVERSAL" in reverse_html.raw

    stale_html = _form_request(
        ctx,
        "POST",
        f"{ui_base}/receipts",
        token=scenario.owner.id_token,
        form={"productId": pid, "quantity": "1", "expectedVersion": "0"},
    )
    assert stale_html.status == 409, stale_html.raw
    _assert_no_store(stale_html)
    assert stale_html.headers.get("hx-retarget") is None
    assert "kw-callout--error" in stale_html.raw

    ledger = ctx.ledger_table()
    ledger_rows = [
        {
            "pk": scenario.uc_id,
            "sk": f"ALLOC#{pid}#EVENT#open-1",
            "productId": pid,
            "status": "OPEN",
            "remainingQty": 4,
        },
        {
            "pk": scenario.uc_id,
            "sk": f"ALLOC#{pid}#EVENT#released-1",
            "productId": pid,
            "status": "RELEASED",
            "remainingQty": 99,
        },
        {
            "pk": scenario.uc_id,
            "sk": "WE_OWE#open-1",
            "productId": pid,
            "status": "OPEN",
            "remainingQty": 5,
            "reservedQty": 2,
        },
        {
            "pk": scenario.uc_id,
            "sk": "WE_OWE#closed-1",
            "productId": pid,
            "status": "CLOSED",
            "remainingQty": 50,
            "reservedQty": 0,
        },
    ]
    for row in ledger_rows:
        ledger.put_item(Item=row)
        ctx.ledger_keys.add((row["pk"], row["sk"]))

    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"
    math_resp = _eventually(
        lambda: ctx.request("GET", v1_base, token=scenario.owner.id_token),
        lambda r: r.status == 200 and _find_product(r.body, pid)["unfulfilledIndividualOrderQty"] == 7,
    )
    assert math_resp.status == 200, math_resp.raw
    _assert_no_store(math_resp)
    pos = _find_product(math_resp.body, pid)
    assert pos["kernelPhysicalQty"] == 6
    assert pos["sellableKernelQty"] == 6
    assert pos["withScoutQty"] == 2
    assert pos["totalUnitOwnedUndeliveredQty"] == 8
    assert pos["assignedOpenQty"] == 4
    assert pos["unassignedKernelQty"] == 2
    assert pos["unfulfilledIndividualOrderQty"] == 7
    assert pos["openWeOweRemainingQty"] == 5
    assert pos["openWeOweReservedQty"] == 2
    assert pos["actualCouncilDemandQty"] == 10
    assert pos["physicalStockCouncilNeed"] == 4
    assert pos["afterAssignmentsCouncilNeed"] == 8

    math_stock = _form_request(ctx, "GET", f"{ui_base}/stock", token=scenario.owner.id_token)
    _assert_html_ok(math_stock)
    _assert_no_store(math_stock)
    assert f'data-testid="compact-council-need-{bare_pid}">After Assignments: 8<' in math_stock.raw


def test_custody_validation_participant_redaction_and_ledger_schema(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario(seller_name="Scout Alpha")
    uc_seg = _seg(scenario.uc_id)
    cid_seg = _seg(scenario.campaign_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"

    receipt = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.product_id, "quantity": 10, "expectedVersion": 0},
    )
    assert receipt.status == 201, receipt.raw

    issued = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=scenario.owner.id_token,
        body={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 4,
            "expectedBalanceVersion": 1,
            "expectedCustodyVersion": 0,
        },
    )
    assert issued.status == 201, issued.raw

    crafted_return = ctx.request(
        "POST",
        f"{v1_base}/custody/return",
        token=scenario.owner.id_token,
        body={
            "profileId": f"{scenario.profile_id}#PRODUCT",
            "productId": scenario.product_id,
            "quantity": 1,
            "expectedBalanceVersion": 2,
            "expectedCustodyVersion": 1,
        },
    )
    assert crafted_return.status == 400, crafted_return.raw
    assert crafted_return.body["errorCode"] == "INVALID_INPUT", crafted_return.raw

    non_member = ctx.create_profile(scenario.scout_parent, seller_name="Outsider Scout")
    non_member_return = ctx.request(
        "POST",
        f"{v1_base}/custody/return",
        token=scenario.owner.id_token,
        body={
            "profileId": str(non_member["profileId"]),
            "productId": scenario.product_id,
            "quantity": 1,
            "expectedBalanceVersion": 2,
            "expectedCustodyVersion": 0,
        },
    )
    assert non_member_return.status == 404, non_member_return.raw
    assert non_member_return.body["errorCode"] == "NOT_FOUND", non_member_return.raw

    returned = ctx.request(
        "POST",
        f"{v1_base}/custody/return",
        token=scenario.owner.id_token,
        body={
            "profileId": scenario.profile_id,
            "productId": scenario.product_id,
            "quantity": 1,
            "expectedBalanceVersion": 2,
            "expectedCustodyVersion": 1,
        },
    )
    assert returned.status == 201, returned.raw

    custody_order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 2}],
        fulfillmentMode="CONSUME_SCOUT_CUSTODY",
    )
    custody_order_id = str(custody_order["orderId"])

    movements_resp = ctx.request("GET", f"{v1_base}/movements", token=scenario.owner.id_token)
    assert movements_resp.status == 200, movements_resp.raw
    _assert_no_store(movements_resp)
    consume_mov = next(
        row
        for row in movements_resp.body["movements"]
        if row["movementType"] == "SCOUT_CUSTODY_ORDER_FULFILLMENT" and row.get("orderId") == custody_order_id
    )
    assert consume_mov["actorLabel"] == "Scout Alpha", consume_mov
    _assert_no_pii_in_json(consume_mov, frozenset(), (scenario.scout_parent.email.lower(),))

    std_order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 3}],
    )
    std_oid = str(std_order["orderId"])
    std_line_id = str(std_order["lineItems"][0]["lineItemId"])
    fulfilled = ctx.request(
        "POST",
        f"{v1_base}/orders/{_seg(std_oid)}/fulfill",
        token=scenario.owner.id_token,
        body={
            "lineItemId": std_line_id,
            "source": "KERNEL_STOCK",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
        },
    )
    assert fulfilled.status == 200, fulfilled.raw
    fid = str(fulfilled.body["fulfillment"]["fulfillmentId"])

    reversed_resp = ctx.request(
        "POST",
        f"{v1_base}/orders/{_seg(std_oid)}/fulfillments/{_seg(fid)}/reverse",
        token=scenario.owner.id_token,
        body={"expectedFulfillmentVersion": 1, "reason": "Admin reverse"},
    )
    assert reversed_resp.status == 200, reversed_resp.raw

    forbidden_actor_keys = frozenset({"actorLabel", "actorAccountId"})
    forbidden_admin_values = (
        scenario.owner.email.lower(),
        scenario.owner.account_id.lower(),
        scenario.owner.sub.lower(),
    )

    orders_list = ctx.request("GET", f"/api/v1/campaigns/{cid_seg}/orders", token=scenario.scout_parent.id_token)
    assert orders_list.status == 200, orders_list.raw
    _assert_no_store(orders_list)
    listed_std = next(row for row in orders_list.body["orders"] if row["orderId"] == std_oid)
    assert len(listed_std["fulfillments"]) == 2
    _assert_no_pii_in_json(orders_list.body, forbidden_actor_keys, forbidden_admin_values)

    order_detail = ctx.request("GET", f"/api/v1/campaigns/orders/{_seg(std_oid)}", token=scenario.scout_parent.id_token)
    assert order_detail.status == 200, order_detail.raw
    _assert_no_store(order_detail)
    assert len(order_detail.body["fulfillments"]) == 2
    _assert_no_pii_in_json(order_detail.body, forbidden_actor_keys, forbidden_admin_values)

    mov_rows = _query_all(
        ctx.ledger_table(),
        KeyConditionExpression=Key("pk").eq(scenario.uc_id) & Key("sk").begins_with("MOV#"),
        ConsistentRead=True,
    )
    expected_types = {
        "RECEIPT",
        "CUSTODY_ISSUE",
        "CUSTODY_RETURN",
        "SCOUT_CUSTODY_ORDER_FULFILLMENT",
        "ORDER_FULFILLMENT_KERNEL_STOCK",
        "ORDER_FULFILLMENT_REVERSAL",
    }
    assert {str(row["movementType"]) for row in mov_rows} == expected_types
    for mov in mov_rows:
        assert "profileId" not in mov, mov
        if mov["movementType"] != "RECEIPT":
            assert mov.get("scoutProfileId") == scenario.profile_id, mov


def test_ui_fulfillment_stale_409_and_pagination_append(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario(seller_name="Pagination Scout")
    uc_seg = _seg(scenario.uc_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"
    ui_base = f"/api/ui/inventory/unit-campaigns/{uc_seg}"

    receipt = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=scenario.owner.id_token,
        body={"productId": scenario.product_id, "quantity": 5, "expectedVersion": 0},
    )
    assert receipt.status == 201, receipt.raw

    order_1 = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 2}],
        orderDate="2026-10-10",
    )
    order_2 = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": scenario.product_id, "quantity": 2}],
        orderDate="2026-10-11",
    )
    order_1_id = str(order_1["orderId"])
    order_2_id = str(order_2["orderId"])
    order_2_line_id = str(order_2["lineItems"][0]["lineItemId"])

    page_1 = _eventually(
        lambda: _form_request(ctx, "GET", f"{ui_base}/fulfillment?limit=1", token=scenario.owner.id_token),
        lambda r: r.status == 200 and order_2_id in r.raw and "nextToken=" in r.raw,
    )
    _assert_html_ok(page_1)
    _assert_no_store(page_1)
    token_match = _NEXT_TOKEN_RE.search(page_1.raw)
    assert token_match is not None, page_1.raw[:800]
    next_token = unquote(token_match.group(1))

    page_2 = _form_request(
        ctx,
        "GET",
        f"{ui_base}/fulfillment?limit=1&append=1&nextToken={_seg(next_token)}",
        token=scenario.owner.id_token,
    )
    _assert_html_ok(page_2)
    _assert_no_store(page_2)
    assert order_1_id in page_2.raw
    assert 'id="kw-orders-load-more" hx-swap-oob="outerHTML"' in page_2.raw
    assert 'id="kw-fulfillment-error"' not in page_2.raw
    page_1_error_ids = _ORDER_ERROR_ID_RE.findall(page_1.raw)
    page_2_error_ids = _ORDER_ERROR_ID_RE.findall(page_2.raw)
    assert len(page_1_error_ids) == 1 and len(page_2_error_ids) == 1
    assert set(page_1_error_ids).isdisjoint(page_2_error_ids)

    fulfilled = ctx.request(
        "POST",
        f"{v1_base}/orders/{_seg(order_2_id)}/fulfill",
        token=scenario.owner.id_token,
        body={
            "lineItemId": order_2_line_id,
            "source": "KERNEL_STOCK",
            "quantity": 1,
            "expectedFulfillmentVersion": 0,
        },
    )
    assert fulfilled.status == 200, fulfilled.raw

    stale = _form_request(
        ctx,
        "POST",
        f"{ui_base}/orders/{_seg(order_2_id)}/fulfill",
        token=scenario.owner.id_token,
        form={
            "lineItemId": order_2_line_id,
            "source": "KERNEL_STOCK",
            "quantity": "1",
            "expectedFulfillmentVersion": "0",
        },
    )
    assert stale.status == 409, stale.raw
    _assert_no_store(stale)
    assert stale.headers.get("hx-retarget") is None
    assert "kw-callout--error" in stale.raw
    assert "Order fulfillment was modified concurrently" in stale.raw


def test_phase8_inventory_unassigned_guards_sources_and_batch_return(ctx: InventoryLiveContext) -> None:
    scenario = ctx.setup_inventory_scenario()
    uc_pk = scenario.uc_id
    uc_seg = _seg(uc_pk)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"
    prof = scenario.profile_id
    pid_a = scenario.product_id
    pid_b = scenario.second_product_id
    owner_token = scenario.owner.id_token

    def _ledger_row(sk: str) -> dict[str, Any]:
        item = ctx.ledger_table().get_item(Key={"pk": uc_pk, "sk": sk}, ConsistentRead=True).get("Item")
        return dict(item) if item else {}

    def _bal_ver(pid: str) -> int:
        return int(_ledger_row(f"BAL#{pid}").get("version", 0))

    def _custody_ver(pid: str) -> int:
        return int(_ledger_row(f"CUSTODY#{prof}#{pid}").get("version", 0))

    def _pos(pid: str) -> dict[str, Any]:
        resp = ctx.request("GET", v1_base, token=owner_token)
        assert resp.status == 200, resp.raw
        return _find_product(resp.body, pid)

    receipt_a = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=owner_token,
        body={"productId": pid_a, "quantity": 10, "expectedVersion": 0},
    )
    assert receipt_a.status == 201, receipt_a.raw

    alloc_sk = f"ALLOC#{pid_a}#EVENT#alloc-phase8-unassigned"
    ctx.ledger_table().put_item(
        Item={
            "pk": uc_pk,
            "sk": alloc_sk,
            "productId": pid_a,
            "status": "OPEN",
            "remainingQty": 8,
            "version": 1,
        }
    )
    ctx.ledger_keys.add((uc_pk, alloc_sk))

    short_issue = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=owner_token,
        body={
            "profileId": prof,
            "productId": pid_a,
            "quantity": 3,
            "expectedBalanceVersion": _bal_ver(pid_a),
            "expectedCustodyVersion": 0,
        },
    )
    assert short_issue.status == 409, short_issue.raw
    assert short_issue.body["errorCode"] == "CONFLICT"
    assert short_issue.body["error"]["details"]["subcode"] == "INSUFFICIENT_UNASSIGNED_STOCK", short_issue.raw

    order = ctx.create_order(
        scenario.scout_parent,
        scenario.campaign_id,
        [{"productId": pid_a, "quantity": 5}],
    )
    order_id = str(order["orderId"])
    line_id = str(order["lineItems"][0]["lineItemId"])
    fulfill_url = f"{v1_base}/orders/{_seg(order_id)}/fulfill"

    short_fulfill = ctx.request(
        "POST",
        fulfill_url,
        token=owner_token,
        body={"lineItemId": line_id, "source": "KERNEL_STOCK", "quantity": 3, "expectedFulfillmentVersion": 0},
    )
    assert short_fulfill.status == 409, short_fulfill.raw
    assert short_fulfill.body["error"]["details"]["subcode"] == "INSUFFICIENT_UNASSIGNED_STOCK", short_fulfill.raw
    assert _pos(pid_a)["kernelPhysicalQty"] == 10

    ctx.ledger_table().delete_item(Key={"pk": uc_pk, "sk": alloc_sk})
    ctx.ledger_keys.discard((uc_pk, alloc_sk))

    issue_a = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=owner_token,
        body={
            "profileId": prof,
            "productId": pid_a,
            "quantity": 3,
            "expectedBalanceVersion": _bal_ver(pid_a),
            "expectedCustodyVersion": _custody_ver(pid_a),
        },
    )
    assert issue_a.status == 201, issue_a.raw
    receipt_b = ctx.request(
        "POST",
        f"{v1_base}/receipts",
        token=owner_token,
        body={"productId": pid_b, "quantity": 6, "expectedVersion": 0},
    )
    assert receipt_b.status == 201, receipt_b.raw
    issue_b = ctx.request(
        "POST",
        f"{v1_base}/custody/issue",
        token=owner_token,
        body={
            "profileId": prof,
            "productId": pid_b,
            "quantity": 4,
            "expectedBalanceVersion": _bal_ver(pid_b),
            "expectedCustodyVersion": _custody_ver(pid_b),
        },
    )
    assert issue_b.status == 201, issue_b.raw

    scout_src = ctx.request(
        "POST",
        fulfill_url,
        token=owner_token,
        body={"lineItemId": line_id, "source": "SCOUT_CUSTODY", "quantity": 1, "expectedFulfillmentVersion": 0},
    )
    assert scout_src.status == 400, scout_src.raw
    assert scout_src.body["errorCode"] == "INVALID_INPUT"

    fv = 0
    for source, expected_source in (
        ("EXTERNAL_COUNCIL", "COUNCIL_DIRECT"),
        ("COUNCIL_DIRECT", "COUNCIL_DIRECT"),
        ("KERNEL_STOCK", "KERNEL_STOCK"),
    ):
        ful = ctx.request(
            "POST",
            fulfill_url,
            token=owner_token,
            body={
                "lineItemId": line_id,
                "source": source,
                "quantity": 1,
                "expectedFulfillmentVersion": fv,
            },
        )
        assert ful.status == 200, ful.raw
        assert ful.body["fulfillment"]["source"] == expected_source, ful.raw
        assert "totalAmountCents" not in ful.body["order"] and "status" not in ful.body["order"]
        fv = int(ful.body["order"]["fulfillmentVersion"])
        fid = str(ful.body["fulfillment"]["fulfillmentId"])

    reverse_url = f"{v1_base}/orders/{_seg(order_id)}/fulfillments/{_seg(fid)}/reverse"
    for blank_body in (
        {"expectedFulfillmentVersion": fv},
        {"expectedFulfillmentVersion": fv, "reason": ""},
        {"expectedFulfillmentVersion": fv, "reason": "   "},
    ):
        bad_rev = ctx.request("POST", reverse_url, token=owner_token, body=blank_body)
        assert bad_rev.status == 400, bad_rev.raw
        assert bad_rev.body["errorCode"] == "INVALID_INPUT"

    rev_ok = ctx.request(
        "POST",
        reverse_url,
        token=owner_token,
        body={"expectedFulfillmentVersion": fv, "reason": "Undo kernel fulfillment"},
    )
    assert rev_ok.status == 200, rev_ok.raw

    def _core(pos: dict[str, Any]) -> tuple[int, int, int]:
        return (int(pos["kernelPhysicalQty"]), int(pos["withScoutQty"]), int(pos["version"]))

    before_a = _core(_pos(pid_a))
    before_b = _core(_pos(pid_b))
    mov_before = ctx.request("GET", f"{v1_base}/movements?limit=100", token=owner_token)
    assert mov_before.status == 200, mov_before.raw
    mov_count_before = len(mov_before.body["movements"])

    valid_items = [
        {
            "productId": pid_a,
            "quantity": 1,
            "expectedBalanceVersion": _bal_ver(pid_a),
            "expectedCustodyVersion": _custody_ver(pid_a),
        },
        {
            "productId": pid_b,
            "quantity": 2,
            "expectedBalanceVersion": _bal_ver(pid_b),
            "expectedCustodyVersion": _custody_ver(pid_b),
        },
    ]
    stale_items = [
        dict(valid_items[0]),
        {**valid_items[1], "expectedBalanceVersion": int(valid_items[1]["expectedBalanceVersion"]) + 99},
    ]
    stale_batch = ctx.request(
        "POST",
        f"{v1_base}/custody/return",
        token=owner_token,
        body={"profileId": prof, "items": stale_items, "reason": "Atomic batch rollback probe"},
    )
    assert stale_batch.status == 409, stale_batch.raw
    assert stale_batch.body["error"]["details"]["subcode"] == "VERSION_MISMATCH", stale_batch.raw
    assert _core(_pos(pid_a)) == before_a
    assert _core(_pos(pid_b)) == before_b
    mov_after_failed = ctx.request("GET", f"{v1_base}/movements?limit=100", token=owner_token)
    assert mov_after_failed.status == 200, mov_after_failed.raw
    assert len(mov_after_failed.body["movements"]) == mov_count_before

    batch_ok = ctx.request(
        "POST",
        f"{v1_base}/custody/return",
        token=owner_token,
        body={"profileId": prof, "items": valid_items, "reason": "Atomic scout batch return"},
    )
    assert batch_ok.status == 201, batch_ok.raw
    assert len(batch_ok.body["balances"]) == 2
    assert len(batch_ok.body["custodies"]) == 2
    assert len(batch_ok.body["movements"]) == 2
    assert "balance" not in batch_ok.body
    after_a = _core(_pos(pid_a))
    after_b = _core(_pos(pid_b))
    assert after_a[0] == before_a[0] + 1 and after_a[1] == before_a[1] - 1 and after_a[2] == before_a[2] + 1
    assert after_b[0] == before_b[0] + 2 and after_b[1] == before_b[1] - 2 and after_b[2] == before_b[2] + 1


def test_phase8_unit_orders_filter_movement_deltas_and_clean_stock_custody_ui(
    ctx: InventoryLiveContext,
    admin_mfa: LiveUser,
) -> None:
    scenario = ctx.setup_inventory_scenario(seller_name="Phase Eight Scout")
    owner_token = scenario.owner.id_token
    uc_seg = _seg(scenario.uc_id)
    v1_base = f"/api/v1/inventory/unit-campaigns/{uc_seg}"
    ui_base = f"/api/ui/inventory/unit-campaigns/{uc_seg}"

    second_profile = ctx.create_profile(scenario.scout_parent, seller_name="Second Joined Scout")
    second_pid = str(second_profile["profileId"])
    second_membership = ctx.join_scout(scenario.scout_parent, scenario.join_code, second_pid)
    second_cid = str(second_membership["campaignId"])

    order_a = ctx.create_order(
        scenario.scout_parent, scenario.campaign_id, [{"productId": scenario.product_id, "quantity": 2}]
    )
    order_b = ctx.create_order(scenario.scout_parent, second_cid, [{"productId": scenario.product_id, "quantity": 1}])
    oid_a, oid_b = str(order_a["orderId"]), str(order_b["orderId"])

    listed = _eventually(
        lambda: ctx.request("GET", f"{v1_base}/unit-orders", token=owner_token),
        lambda r: r.status == 200 and {oid_a, oid_b}.issubset({row["orderId"] for row in r.body.get("orders", [])}),
    )
    assert listed.status == 200, listed.raw
    _assert_no_store(listed)
    for row in listed.body["orders"]:
        assert "totalAmountCents" not in row and "status" not in row, row
    _assert_no_pii_in_json(listed.body, _FORBIDDEN_PII_KEYS, _FORBIDDEN_PII_SUBSTRINGS)

    filtered = ctx.request("GET", f"{v1_base}/unit-orders?campaignId={_seg(second_cid)}", token=owner_token)
    assert filtered.status == 200, filtered.raw
    _assert_no_store(filtered)
    filtered_ids = {row["orderId"] for row in filtered.body["orders"]}
    assert oid_b in filtered_ids and oid_a not in filtered_ids, filtered.raw
    assert all(row["campaignId"] == second_cid for row in filtered.body["orders"])

    mov_scenario = ctx.setup_inventory_scenario()
    m_uc = _seg(mov_scenario.uc_id)
    m_v1 = f"/api/v1/inventory/unit-campaigns/{m_uc}"
    m_pid = mov_scenario.product_id
    m_owner = mov_scenario.owner.id_token

    def _m_bal_ver() -> int:
        row = ctx.ledger_table().get_item(Key={"pk": mov_scenario.uc_id, "sk": f"BAL#{m_pid}"}, ConsistentRead=True)[
            "Item"
        ]
        return int(row["version"])

    r1 = ctx.request(
        "POST", f"{m_v1}/receipts", token=m_owner, body={"productId": m_pid, "quantity": 10, "expectedVersion": 0}
    )
    assert r1.status == 201, r1.raw
    c1 = ctx.request(
        "PATCH",
        f"{m_v1}/council-on-order",
        token=m_owner,
        body={"productId": m_pid, "quantityDelta": 4, "expectedVersion": _m_bal_ver(), "reason": "Phase8 PO"},
    )
    assert c1.status == 200, c1.raw
    i1 = ctx.request(
        "POST",
        f"{m_v1}/custody/issue",
        token=m_owner,
        body={
            "profileId": mov_scenario.profile_id,
            "productId": m_pid,
            "quantity": 3,
            "expectedBalanceVersion": _m_bal_ver(),
            "expectedCustodyVersion": 0,
        },
    )
    assert i1.status == 201, i1.raw

    all_mov = ctx.request("GET", f"{m_v1}/movements?limit=50", token=m_owner)
    assert all_mov.status == 200, all_mov.raw
    assert len(all_mov.body["movements"]) == 3

    by_product = ctx.request("GET", f"{m_v1}/movements?productId={_seg(m_pid)}", token=m_owner)
    assert by_product.status == 200 and len(by_product.body["movements"]) == 3, by_product.raw
    other_product = ctx.request(
        "GET", f"{m_v1}/movements?productId={_seg(mov_scenario.second_product_id)}", token=m_owner
    )
    assert other_product.status == 200 and other_product.body["movements"] == [], other_product.raw

    by_type_issue = ctx.request("GET", f"{m_v1}/movements?movementType=CUSTODY_ISSUE", token=m_owner)
    assert by_type_issue.status == 200 and len(by_type_issue.body["movements"]) == 1, by_type_issue.raw
    issue_mov = by_type_issue.body["movements"][0]
    assert issue_mov["quantityDelta"] == -3
    assert issue_mov["physicalDelta"] == -3
    assert issue_mov["custodyDelta"] == 3
    assert issue_mov["soldInPossessionDelta"] == 0
    assert issue_mov["councilOnOrderDelta"] == 0
    assert issue_mov["profileId"] == mov_scenario.profile_id

    by_type_council = ctx.request("GET", f"{m_v1}/movements?movementType=COUNCIL_ON_ORDER_ADJUSTMENT", token=m_owner)
    assert by_type_council.status == 200 and len(by_type_council.body["movements"]) == 1
    council_mov = by_type_council.body["movements"][0]
    assert council_mov["councilOnOrderDelta"] == 4 and council_mov["physicalDelta"] == 0

    by_type_receipt = ctx.request("GET", f"{m_v1}/movements?movementType=RECEIPT", token=m_owner)
    assert by_type_receipt.status == 200 and len(by_type_receipt.body["movements"]) == 1
    receipt_mov = by_type_receipt.body["movements"][0]
    assert receipt_mov["physicalDelta"] == 10 and receipt_mov["custodyDelta"] == 0

    by_profile = ctx.request("GET", f"{m_v1}/movements?profileId={_seg(mov_scenario.profile_id)}", token=m_owner)
    assert by_profile.status == 200, by_profile.raw
    assert [row["movementType"] for row in by_profile.body["movements"]] == ["CUSTODY_ISSUE"]

    ts = str(issue_mov["occurredAt"])
    by_window = ctx.request("GET", f"{m_v1}/movements?startAt={_seg(ts)}&endAt={_seg(ts)}", token=m_owner)
    assert by_window.status == 200, by_window.raw
    assert issue_mov["movementId"] in {row["movementId"] for row in by_window.body["movements"]}
    assert all(row["occurredAt"] == ts for row in by_window.body["movements"])

    bad_window = ctx.request(
        "GET",
        f"{m_v1}/movements?startAt={_seg('2026-12-02T00:00:00Z')}&endAt={_seg('2026-12-01T00:00:00Z')}",
        token=m_owner,
    )
    assert bad_window.status == 400 and bad_window.body["errorCode"] == "INVALID_INPUT", bad_window.raw
    bad_type = ctx.request("GET", f"{m_v1}/movements?movementType=NOT_A_TYPE", token=m_owner)
    assert bad_type.status == 400 and bad_type.body["errorCode"] == "INVALID_INPUT", bad_type.raw

    page1 = ctx.request("GET", f"{m_v1}/movements?limit=2", token=m_owner)
    assert page1.status == 200 and len(page1.body["movements"]) == 2, page1.raw
    token1 = page1.body["nextToken"]
    assert token1
    page2 = ctx.request("GET", f"{m_v1}/movements?limit=2&nextToken={_seg(str(token1))}", token=m_owner)
    assert page2.status == 200 and len(page2.body["movements"]) == 1, page2.raw
    assert not page2.body["nextToken"]
    paged_ids = [row["movementId"] for row in (*page1.body["movements"], *page2.body["movements"])]
    assert len(set(paged_ids)) == 3
    assert set(paged_ids) == {row["movementId"] for row in all_mov.body["movements"]}

    stock_url = f"{ui_base}/stock"
    custody_url = f"{ui_base}/custody"
    legacy_url = f"{ui_base}/panel"

    stock_ok = _form_request(ctx, "GET", stock_url, token=owner_token)
    _assert_html_ok(stock_ok)
    _assert_no_store(stock_ok)
    for modal_id in ("kw-stock-receipt-dialog", "kw-stock-adjust-dialog", "kw-stock-on-order-dialog"):
        assert f'id="{modal_id}"' in stock_ok.raw, modal_id
    assert 'id="kw-stock-heading"' in stock_ok.raw
    for bad in ("UC%23", "ORDER%23", "style=", legacy_url):
        assert bad not in stock_ok.raw, bad

    custody_ok = _form_request(ctx, "GET", custody_url, token=owner_token)
    _assert_html_ok(custody_ok)
    _assert_no_store(custody_ok)
    assert 'id="kw-issue-custody-dialog"' in custody_ok.raw
    assert 'id="kw-custody-heading"' in custody_ok.raw
    for bad in ("UC%23", "ORDER%23", "style=", legacy_url):
        assert bad not in custody_ok.raw, bad

    for url in (stock_url, custody_url):
        assert _form_request(ctx, "GET", url, token=None).status == 401
        assert _form_request(ctx, "GET", url, token=scenario.owner.access_token).status == 401

    outsider_admin = ctx.make_user()
    ctx.create_unit(outsider_admin)
    for label, token in (
        ("cross-unit admin", outsider_admin.id_token),
        ("scout parent", scenario.scout_parent.id_token),
        ("global admin", admin_mfa.id_token),
    ):
        for url in (stock_url, custody_url):
            denied = _form_request(ctx, "GET", url, token=token)
            assert denied.status == 404, f"{label} {url}: {denied.raw[:300]}"

    legacy = _form_request(ctx, "GET", legacy_url, token=owner_token)
    assert legacy.status == 404, legacy.raw
