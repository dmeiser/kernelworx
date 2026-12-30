"""Behavioral scope check for the inventory & order-operations execution role.

The inventory-operations and order-operations Lambdas run under the scoped
per-domain role in ``tofu/application/modules/iam/main.tf``
(``lambda_inventory_ops_execution``): full CRUD plus ConditionCheckItem on
``unit_campaign_ledger`` and ``orders`` (the ledger balances/custody/movements
and the order rows with their fulfillment records), reads plus a conditioned
UpdateItem on ``campaigns`` (the fulfillment totals counter -- no PutItem, no
DeleteItem), read-only joins on ``units``, ``catalogs``, ``profiles``,
``shares``, and ``accounts``, and NO S3 or Cognito grants at all: neither
handler touches the exports bucket and both read identity from the AppSync
event. Scan is outside every statement of the policy.

The behavioral tests invoke the real ``lambda_handler`` routers against moto
DynamoDB while recording every API call at the botocore layer, then assert the
recorded (operation, table) pairs stay within what the scoped role permits.
TransactWriteItems is expanded into the per-item actions IAM actually
authorizes (PutItem/UpdateItem/DeleteItem/ConditionCheckItem with the item's
TableName), so a transaction that escapes the scope fails loudly. S3 and
Cognito calls are recorded separately and asserted absent -- the exact signal
needed to re-scope the domain role if a handler ever escapes it.

The static tie-in tests parse the tofu policy document itself, so a grant that
drifts from what the handlers actually need (or a new Scan statement) fails the
suite.
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import botocore.client
import pytest

from src.handlers import inventory_operations as inv_router
from src.handlers import order_operations as order_router
from src.utils.dynamodb import tables

REPO_ROOT = Path(__file__).resolve().parents[2]
IAM_MAIN_TF = REPO_ROOT / "tofu" / "application" / "modules" / "iam" / "main.tf"
LAMBDA_MAIN_TF = REPO_ROOT / "tofu" / "application" / "modules" / "lambda" / "main.tf"

LEDGER_TABLE = "kernelworx-unit-campaign-ledger-ue1-dev"
ORDERS_TABLE = "kernelworx-orders-v2-ue1-dev"
CAMPAIGNS_TABLE = "kernelworx-campaigns-v2-ue1-dev"
UNITS_TABLE = "kernelworx-units-ue1-dev"
CATALOGS_TABLE = "kernelworx-catalogs-ue1-dev"
PROFILES_TABLE = "kernelworx-profiles-v2-ue1-dev"
SHARES_TABLE = "kernelworx-shares-ue1-dev"
ACCOUNTS_TABLE = "kernelworx-accounts-ue1-dev"

# The role's action sets, mirroring the four statements of
# data.aws_iam_policy_document.lambda_inventory_ops_dynamodb.
WRITE_ACTIONS = {"GetItem", "PutItem", "UpdateItem", "DeleteItem", "ConditionCheckItem", "Query", "BatchGetItem"}
CAMPAIGN_ACTIONS = {"GetItem", "UpdateItem", "ConditionCheckItem", "Query", "BatchGetItem"}
UNIT_ACTIONS = {"GetItem", "ConditionCheckItem", "Query", "BatchGetItem"}
READ_ONLY_ACTIONS = {"GetItem", "Query", "BatchGetItem"}
WRITE_TABLES = {LEDGER_TABLE, ORDERS_TABLE}
READ_ONLY_TABLES = {CATALOGS_TABLE, PROFILES_TABLE, SHARES_TABLE, ACCOUNTS_TABLE}

SUB = "inv-scope-sub-1"
DB_CALLER = f"ACCOUNT#{SUB}"
UNIT = "inv-scope-unit"
UC_ID = f"UC#{UNIT}#row-1"
UC_SK = "UC#row-1"
LEDGER_PK = UC_ID  # ledger_pk keeps the UC# prefix as-is
PROFILE_ID = "PROFILE#p1"
CAMPAIGN_ID = "CAMPAIGN#camp-1"
CATALOG_ID = "CATALOG#cat-1"
PRODUCT = "PROD#widget-1"
PRODUCT_2 = "PROD#widget-2"
ORDER_ID = "ORDER#camp-1#suffix-1"
LINE_ID = "line-1"
FULFILLMENT_ID = "fulfill-1"
TS = "2026-01-02T00:00:00.000000Z"
ORDER_DATE = "2026-01-15T10:00:00+00:00"
PRICE_CENTS = 1500
IDEM = "inv-scope-idem-1"


class ApiCallRecorder:
    """Records DynamoDB, S3, and Cognito API calls once ``attach()`` is invoked.

    Hooks botocore's ``BaseClient._make_api_call`` so resource-style and
    client-style calls are captured with their real operation names.
    TransactWriteItems expands into the per-item actions IAM actually
    authorizes (PutItem/UpdateItem/DeleteItem/ConditionCheckItem with the
    item's TableName -- which rides INSIDE the operation dict, not at the
    item's top level). Seeding performed before ``attach()`` is not recorded.
    """

    _TWI_ACTIONS = {
        "Put": "PutItem",
        "Update": "UpdateItem",
        "Delete": "DeleteItem",
        "ConditionCheck": "ConditionCheckItem",
    }
    _COGNITO_SERVICES = {"cognito-idp", "cognito-identity"}

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dynamodb_calls: List[Tuple[str, str]] = []
        self.s3_calls: List[Tuple[str, str]] = []
        self.cognito_calls: List[str] = []
        self._monkeypatch = monkeypatch

    def attach(self) -> None:
        original = botocore.client.BaseClient._make_api_call
        dynamodb_calls = self.dynamodb_calls
        s3_calls = self.s3_calls
        cognito_calls = self.cognito_calls

        def recording_call(self: Any, operation_name: str, params: Any) -> Any:
            service = self.meta.service_model.service_name
            if service == "dynamodb" and isinstance(params, dict):
                if operation_name == "TransactWriteItems":
                    for item in params.get("TransactItems", []):
                        for op_key, action in ApiCallRecorder._TWI_ACTIONS.items():
                            if op_key in item:
                                operation = item[op_key]
                                table = operation.get("TableName") if isinstance(operation, dict) else None
                                if isinstance(table, str):
                                    dynamodb_calls.append((action, table))
                else:
                    call_tables: List[str] = []
                    if isinstance(params.get("TableName"), str):
                        call_tables.append(params["TableName"])
                    if isinstance(params.get("RequestItems"), dict):
                        call_tables.extend(params["RequestItems"].keys())
                    for table in call_tables:
                        dynamodb_calls.append((operation_name, table))
            elif service == "s3" and isinstance(params, dict):
                key = params.get("Key")
                if isinstance(key, str):
                    s3_calls.append((operation_name, key))
            elif service in ApiCallRecorder._COGNITO_SERVICES:
                cognito_calls.append(operation_name)
            return original(self, operation_name, params)

        self._monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", recording_call)


@pytest.fixture
def api_calls(monkeypatch: pytest.MonkeyPatch) -> ApiCallRecorder:
    """Provide an API call recorder; call ``attach()`` after seeding data."""
    return ApiCallRecorder(monkeypatch)


def assert_within_inventory_ops_role_scope(recorder: ApiCallRecorder) -> None:
    """Assert recorded calls stay within the inventory-ops scoped role policy."""
    assert recorder.dynamodb_calls, "expected the handler to issue DynamoDB calls"
    assert not recorder.s3_calls, f"the role grants no S3, but S3 calls were recorded: {recorder.s3_calls}"
    assert not recorder.cognito_calls, (
        f"the role grants no Cognito, but Cognito calls were recorded: {recorder.cognito_calls}"
    )
    for op, table in recorder.dynamodb_calls:
        assert op != "Scan", f"Scan is outside every statement of the inventory-ops role: {table}"
        if table in WRITE_TABLES:
            assert op in WRITE_ACTIONS, f"ledger/orders action beyond the role's CRUD set: {op} on {table}"
        elif table == CAMPAIGNS_TABLE:
            assert op not in {"PutItem", "DeleteItem"}, f"campaigns table write beyond reads/condition-update: {op}"
            assert op in CAMPAIGN_ACTIONS, f"campaigns table action beyond the role's grant: {op}"
        elif table == UNITS_TABLE:
            assert op not in {"PutItem", "UpdateItem", "DeleteItem"}, f"units write beyond reads/condition-check: {op}"
            assert op in UNIT_ACTIONS, f"units table action beyond the role's grant: {op}"
        elif table in READ_ONLY_TABLES:
            assert op in READ_ONLY_ACTIONS, f"write action on a read-only joined table: {op} on {table}"
        else:
            pytest.fail(f"handler touched a table outside the inventory-ops role scope: {table}")


def assert_read_only_path(recorder: ApiCallRecorder) -> None:
    """A query path must not mutate anything: only GetItem/Query/BatchGetItem ride along."""
    writes = {op for op, _ in recorder.dynamodb_calls if op not in READ_ONLY_ACTIONS}
    assert not writes, f"query path issued writes: {writes}"


def _seed_unit() -> None:
    """Seed the caller's unit: METADATA plus their GRANT row (the admin proof)."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": "METADATA",
            "unitType": "Pack",
            "unitNumber": 158,
            "city": "Springfield",
            "state": "IL",
            "displayName": "Pack 158",
            "adminCount": 1,
            "createdAt": TS,
        }
    )
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"GRANT#{DB_CALLER}",
            "accountId": DB_CALLER,
            "unitId": UNIT,
            "role": "ADMIN",
            "createdAt": TS,
        }
    )


def _seed_uc_row() -> None:
    """Seed the active unit-campaign row under the unit's partition."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": UC_SK,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "campaignName": "Spring",
            "campaignYear": 2026,
            "catalogId": CATALOG_ID,
            "isActive": True,
            "version": 1,
            "createdAt": TS,
        }
    )


def _seed_catalog() -> None:
    """Seed the priced catalog the unit campaign sells from."""
    tables.catalogs.put_item(
        Item={
            "catalogId": CATALOG_ID,
            "products": [{"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS}],
        }
    )


def _seed_catalog_two_products() -> None:
    """Seed the catalog with a second product so the batch writes have two lines to carry."""
    tables.catalogs.put_item(
        Item={
            "catalogId": CATALOG_ID,
            "products": [
                {"productId": PRODUCT, "productName": "Widget", "priceCents": PRICE_CENTS},
                {"productId": PRODUCT_2, "productName": "Gadget", "priceCents": PRICE_CENTS + 500},
            ],
        }
    )


def _seed_balance_for(product_id: str, qty: int = 10, version: int = 1) -> None:
    """Seed one product's kernel balance row in the ledger."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{product_id}",
            "productId": product_id,
            "kernelPhysicalQty": qty,
            "soldInPossessionQty": 0,
            "councilOnOrderQty": 0,
            "version": version,
            "updatedAt": TS,
        }
    )


def _seed_profile() -> None:
    """Seed the caller-owned profile row (the authz owner proof)."""
    tables.profiles.put_item(Item={"ownerAccountId": DB_CALLER, "profileId": PROFILE_ID, "sellerName": "Sam Seller"})


def _seed_account() -> None:
    """Seed the caller's account with a named payment method."""
    tables.accounts.put_item(Item={"accountId": DB_CALLER, "preferences": {"paymentMethods": [{"name": "Visa"}]}})


def _seed_campaign() -> None:
    """Seed the seller campaign row the order writes resolve through."""
    tables.campaigns.put_item(
        Item={
            "profileId": PROFILE_ID,
            "campaignId": CAMPAIGN_ID,
            "catalogId": CATALOG_ID,
            "campaignName": "Fall",
            "totalOrders": 0,
            "totalRevenueCents": 0,
        }
    )


def _seed_guard() -> None:
    """Seed the seller campaign's single-membership guard row."""
    tables.units.put_item(Item={"pk": f"CAMPAIGN_JOIN#{CAMPAIGN_ID}", "sk": "GUARD", "activeUnitCampaignId": UC_ID})


def _seed_membership() -> None:
    """Seed the scout's ACTIVE membership row inside the unit campaign."""
    tables.units.put_item(
        Item={
            "pk": f"UNIT#{UNIT}",
            "sk": f"{UC_SK}#MEMBER#{PROFILE_ID}",
            "profileId": PROFILE_ID,
            "unitCampaignId": UC_ID,
            "unitId": UNIT,
            "campaignId": CAMPAIGN_ID,
            "status": "ACTIVE",
            "version": 1,
        }
    )


def _seed_balance(qty: int = 10, version: int = 1) -> None:
    """Seed the product's kernel balance row."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"BAL#{PRODUCT}",
            "productId": PRODUCT,
            "kernelPhysicalQty": qty,
            "soldInPossessionQty": 0,
            "councilOnOrderQty": 0,
            "version": version,
            "updatedAt": TS,
        }
    )


def _seed_custody(qty: int = 5, version: int = 1) -> None:
    """Seed the scout's custody row for the product."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"CUSTODY#{PROFILE_ID}#{PRODUCT}",
            "productId": PRODUCT,
            "profileId": PROFILE_ID,
            "campaignId": CAMPAIGN_ID,
            "withScoutQty": qty,
            "version": version,
            "updatedAt": TS,
        }
    )


def _seed_movement() -> None:
    """Seed one movement row inside the queryable MOV# range."""
    tables.unit_campaign_ledger.put_item(
        Item={
            "pk": LEDGER_PK,
            "sk": f"MOV#{TS}#mov-1",
            "movementId": "mov-1",
            "unitCampaignId": UC_ID,
            "productId": PRODUCT,
            "movementType": "RECEIPT",
            "occurredAt": TS,
            "physicalDelta": 5,
            "soldInPossessionDelta": 0,
            "councilOnOrderDelta": 0,
            "custodyDelta": 0,
            "actorAccountId": DB_CALLER,
            "idempotencyKey": "seed-mov-1",
        }
    )


def _seed_order(
    *,
    unit_linked: bool = False,
    fulfillment_version: Optional[int] = None,
    fulfillments: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Seed one orders row with a controlled schema (unit link / fv / fulfillments optional)."""
    item: Dict[str, Any] = {
        "orderId": ORDER_ID,
        "profileId": PROFILE_ID,
        "campaignId": CAMPAIGN_ID,
        "customerName": "Jane Buyer",
        "paymentMethod": "Visa",
        "orderDate": ORDER_DATE,
        "totalAmountCents": PRICE_CENTS * 2,
        "lineItems": [{"lineItemId": LINE_ID, "productId": PRODUCT, "quantity": 2, "fulfilledQuantity": 0}],
        "orderSortKey": f"{TS}#{ORDER_ID}",
    }
    if unit_linked:
        item["unitCampaignId"] = UC_ID
    if fulfillment_version is not None:
        item["fulfillmentVersion"] = fulfillment_version
    if fulfillments is not None:
        item["fulfillments"] = fulfillments
    tables.orders.put_item(Item=item)


_FULFILLMENT_RECORD = {
    "fulfillmentId": FULFILLMENT_ID,
    "lineItemId": LINE_ID,
    "productId": PRODUCT,
    "quantity": 1,
    "source": "KERNEL_STOCK",
    "recordType": "FULFILLMENT",
    "reversalOfFulfillmentId": None,
    "occurredAt": TS,
    "actorAccountId": DB_CALLER,
    "movementId": "mov-fulfill-1",
}


def _seed_inventory_stack() -> None:
    """The unit admin grant, the unit-campaign row, the catalog, and the profile."""
    _seed_unit()
    _seed_uc_row()
    _seed_catalog()
    _seed_profile()


def _seed_plain_order_stack() -> None:
    """The inventory stack plus the account and campaign rows order writes resolve through."""
    _seed_inventory_stack()
    _seed_account()
    _seed_campaign()


def _seed_unit_order_stack() -> None:
    """The plain order stack plus the membership guard and custody rows."""
    _seed_plain_order_stack()
    _seed_guard()
    _seed_custody()


# The inventory router's query fields take their arguments at the top level;
# every other field is a mutation whose payload rides under "input".
_INV_QUERY_FIELDS = frozenset({"unitCampaignInventory", "inventoryMovements", "unitScoutCampaignOrders"})


def _inv_event(field: str, arguments: Dict[str, Any], sub: str = SUB) -> Dict[str, Any]:
    """A minimal AppSync event for one inventory field, wrapped the way the router expects."""
    payload: Dict[str, Any] = arguments if field in _INV_QUERY_FIELDS else {"input": arguments}
    return {"arguments": payload, "identity": {"sub": sub}, "info": {"fieldName": field}}


def _inv_dispatch(field: str, arguments: Dict[str, Any]) -> Any:
    """Dispatch one inventory field through the router, failing loudly on an error payload."""
    result = inv_router.lambda_handler(_inv_event(field, arguments), None)
    if isinstance(result, dict) and result.get("__isError") is True:
        pytest.fail(f"{field} errored: {result}")
    return result


def _order_event(field: str, arguments: Dict[str, Any], sub: str = SUB) -> Dict[str, Any]:
    """A minimal AppSync event for one order field (deleteOrder takes top-level arguments)."""
    payload: Dict[str, Any] = arguments if field == "deleteOrder" else {"input": arguments}
    return {"arguments": payload, "identity": {"sub": sub}, "info": {"fieldName": field}}


def _order_dispatch(field: str, arguments: Dict[str, Any]) -> Any:
    """Dispatch one order field through the router, failing loudly on an error payload."""
    result = order_router.lambda_handler(_order_event(field, arguments), None)
    if isinstance(result, dict) and result.get("__isError") is True:
        pytest.fail(f"{field} errored: {result}")
    return result


class TestInventoryQueries:
    """The three read fields never write; they stay inside the read-only grants."""

    def test_unit_campaign_inventory(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        api_calls.attach()
        snapshot = _inv_dispatch("unitCampaignInventory", {"unitCampaignId": UC_ID})
        assert snapshot["unitCampaignId"] == UC_ID
        assert snapshot["positions"][0]["productId"] == PRODUCT
        assert snapshot["scoutCustody"] == []
        assert_within_inventory_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)

    def test_inventory_movements(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_movement()
        api_calls.attach()
        page = _inv_dispatch("inventoryMovements", {"unitCampaignId": UC_ID})
        assert page["items"][0]["movementType"] == "RECEIPT"
        assert page["items"][0]["productId"] == PRODUCT
        assert page["nextToken"] is None
        assert_within_inventory_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)

    def test_unit_scout_campaign_orders(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_order(unit_linked=True)
        api_calls.attach()
        page = _inv_dispatch("unitScoutCampaignOrders", {"unitCampaignId": UC_ID, "campaignId": CAMPAIGN_ID})
        assert page["items"][0]["orderId"] == ORDER_ID
        assert page["items"][0]["sellerName"] == "Sam Seller"
        assert "customerName" not in page["items"][0], "the order list must stay PII-redacted"
        assert_within_inventory_ops_role_scope(api_calls)
        assert_read_only_path(api_calls)


class TestInventoryMutations:
    """The nine replay-guarded mutations: ledger/orders writes, read-only joins."""

    def test_record_inventory_receipt(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        api_calls.attach()
        view = _inv_dispatch(
            "recordInventoryReceipt",
            {"unitCampaignId": UC_ID, "productId": PRODUCT, "quantity": 5, "idempotencyKey": IDEM},
        )
        assert view["productId"] == PRODUCT
        assert view["kernelPhysicalQty"] == 5
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_record_inventory_receipts(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_catalog_two_products()
        api_calls.attach()
        positions = _inv_dispatch(
            "recordInventoryReceipts",
            {
                "unitCampaignId": UC_ID,
                "items": [
                    {"productId": PRODUCT, "quantity": 3},
                    {"productId": PRODUCT_2, "quantity": 5},
                ],
                "idempotencyKey": IDEM,
            },
        )
        assert [position["productId"] for position in positions] == [PRODUCT, PRODUCT_2]
        assert positions[0]["kernelPhysicalQty"] == 3
        assert positions[1]["kernelPhysicalQty"] == 5
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_adjust_inventory(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_balance(qty=10, version=3)
        api_calls.attach()
        view = _inv_dispatch(
            "adjustInventory",
            {
                "unitCampaignId": UC_ID,
                "productId": PRODUCT,
                "quantityDelta": -2,
                "reason": "damaged stock",
                "idempotencyKey": IDEM,
            },
        )
        assert view["kernelPhysicalQty"] == 8
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_adjust_council_on_order(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_balance(qty=10)
        api_calls.attach()
        view = _inv_dispatch(
            "adjustCouncilOnOrder",
            {"unitCampaignId": UC_ID, "productId": PRODUCT, "quantityDelta": 4, "idempotencyKey": IDEM},
        )
        assert view["councilOnOrderQty"] == 4
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_issue_stock_to_scout(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_balance(qty=10)
        _seed_membership()
        api_calls.attach()
        view = _inv_dispatch(
            "issueStockToScout",
            {
                "unitCampaignId": UC_ID,
                "profileId": "p1",
                "campaignId": "camp-1",
                "productId": PRODUCT,
                "quantity": 2,
                "idempotencyKey": IDEM,
            },
        )
        assert view["withScoutQty"] == 2
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("GetItem", UNITS_TABLE) in api_calls.dynamodb_calls, "the membership proof read must be recorded"
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_issue_stock_batch_to_scout(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_catalog_two_products()
        _seed_balance(qty=10)
        _seed_balance_for(PRODUCT_2, qty=10)
        _seed_membership()
        api_calls.attach()
        result = _inv_dispatch(
            "issueStockBatchToScout",
            {
                "unitCampaignId": UC_ID,
                "profileId": "p1",
                "campaignId": "camp-1",
                "items": [
                    {"productId": PRODUCT, "quantity": 2},
                    {"productId": PRODUCT_2, "quantity": 3},
                ],
                "idempotencyKey": IDEM,
            },
        )
        assert [position["productId"] for position in result["positions"]] == [PRODUCT, PRODUCT_2]
        assert result["positions"][0]["kernelPhysicalQty"] == 8
        assert result["custodyBalances"][0]["withScoutQty"] == 2
        assert result["custodyBalances"][1]["withScoutQty"] == 3
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("GetItem", UNITS_TABLE) in api_calls.dynamodb_calls, "the membership proof read must be recorded"
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_return_stock_from_scout(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_balance(qty=10)
        _seed_membership()
        _seed_custody(qty=5, version=1)
        api_calls.attach()
        result = _inv_dispatch(
            "returnStockFromScout",
            {
                "unitCampaignId": UC_ID,
                "profileId": "p1",
                "campaignId": "camp-1",
                "items": [{"productId": PRODUCT, "quantity": 2}],
                "idempotencyKey": IDEM,
            },
        )
        assert result["positions"][0]["kernelPhysicalQty"] == 12
        assert result["custodyBalances"][0]["withScoutQty"] == 3
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_fulfill_individual_order_line(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_balance(qty=10)
        _seed_order(unit_linked=True)
        api_calls.attach()
        view = _inv_dispatch(
            "fulfillIndividualOrderLine",
            {
                "unitCampaignId": UC_ID,
                "orderId": ORDER_ID,
                "lineItemId": LINE_ID,
                "quantity": 1,
                "source": "KERNEL_STOCK",
                "expectedFulfillmentVersion": 0,
                "idempotencyKey": IDEM,
            },
        )
        assert view["fulfillmentVersion"] == 1
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("UpdateItem", ORDERS_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_reverse_individual_order_fulfillment(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_inventory_stack()
        _seed_balance(qty=10)
        _seed_order(unit_linked=True, fulfillment_version=1, fulfillments=[dict(_FULFILLMENT_RECORD)])
        api_calls.attach()
        view = _inv_dispatch(
            "reverseIndividualOrderFulfillment",
            {
                "unitCampaignId": UC_ID,
                "orderId": ORDER_ID,
                "fulfillmentId": FULFILLMENT_ID,
                "reason": "customer returned the item",
                "expectedFulfillmentVersion": 1,
                "idempotencyKey": IDEM,
            },
        )
        assert view["fulfillmentVersion"] == 2
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("UpdateItem", ORDERS_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls


class TestOrderOperations:
    """The three order-write fields: orders/campaigns writes, ledger custody draws."""

    def _create_payload(self, **overrides: Any) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "profileId": "p1",
            "campaignId": "camp-1",
            "paymentMethod": "Visa",
            "customerName": "Jane Buyer",
            "orderDate": ORDER_DATE,
            "lineItems": [{"productId": PRODUCT, "quantity": 2}],
        }
        payload.update(overrides)
        return payload

    def test_create_order_standalone(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_plain_order_stack()
        api_calls.attach()
        view = _order_dispatch("createOrder", self._create_payload())
        assert view["totalAmountCents"] == PRICE_CENTS * 2
        assert view["orderId"].startswith("ORDER#camp-1#")
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("PutItem", ORDERS_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls
        assert ("PutItem", LEDGER_TABLE) not in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) not in api_calls.dynamodb_calls

    def test_create_order_consume_scout_custody(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_unit_order_stack()
        api_calls.attach()
        view = _order_dispatch(
            "createOrder", self._create_payload(fulfillmentMode="CONSUME_SCOUT_CUSTODY", idempotencyKey=IDEM)
        )
        assert len(view["fulfillments"]) == 1
        assert view["lineItems"][0]["fulfilledQuantity"] == 2
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("PutItem", ORDERS_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", LEDGER_TABLE) in api_calls.dynamodb_calls, "the custody decrement rides the transaction"
        assert ("PutItem", LEDGER_TABLE) in api_calls.dynamodb_calls

    def test_update_order(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_plain_order_stack()
        _seed_order()
        api_calls.attach()
        view = _order_dispatch("updateOrder", {"orderId": ORDER_ID, "customerName": "Renamed Buyer"})
        assert view["customerName"] == "Renamed Buyer"
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("UpdateItem", ORDERS_TABLE) in api_calls.dynamodb_calls

    def test_delete_order(self, dynamodb_table: Any, api_calls: ApiCallRecorder) -> None:
        _seed_plain_order_stack()
        _seed_order()
        api_calls.attach()
        deleted = _order_dispatch("deleteOrder", {"orderId": ORDER_ID})
        assert deleted is True
        assert_within_inventory_ops_role_scope(api_calls)
        assert ("DeleteItem", ORDERS_TABLE) in api_calls.dynamodb_calls
        assert ("UpdateItem", CAMPAIGNS_TABLE) in api_calls.dynamodb_calls


# The policy document's statement resources, mapped to the action set each
# statement must carry; parsing the real tofu file catches any drift in either
# direction (a handler escaping its scope, or a grant widening silently).
STATEMENT_ACTION_EXPECTATIONS = {
    "inventory_ops_write_arns": WRITE_ACTIONS,
    "inventory_ops_campaign_arns": CAMPAIGN_ACTIONS,
    "inventory_ops_units_arns": UNIT_ACTIONS,
    "inventory_ops_read_arns": READ_ONLY_ACTIONS,
}


def _inventory_ops_policy_block() -> str:
    """The lambda_inventory_ops_dynamodb policy document, from opening brace to role policy."""
    text = IAM_MAIN_TF.read_text()
    marker = 'data "aws_iam_policy_document" "lambda_inventory_ops_dynamodb"'
    assert marker in text, "the inventory-ops DynamoDB policy document is gone"
    start = text.index(marker)
    end = text.index('resource "aws_iam_role_policy" "lambda_inventory_ops_dynamodb"', start)
    return text[start:end]


class TestTofuRoleScopeTieIn:
    """The static half: the tofu grants match the behavioral scope asserted above."""

    def test_table_key_scopes(self) -> None:
        normalized = " ".join(IAM_MAIN_TF.read_text().split())
        assert 'inventory_ops_write_table_keys = ["unit_campaign_ledger", "orders"]' in normalized
        assert 'inventory_ops_campaign_table_keys = ["campaigns"]' in normalized
        assert 'inventory_ops_units_table_keys = ["units"]' in normalized
        assert 'inventory_ops_read_table_keys = ["catalogs", "profiles", "shares", "accounts"]' in normalized

    def test_statement_action_sets(self) -> None:
        block = _inventory_ops_policy_block()
        found: Dict[str, Set[str]] = {}
        for match in re.finditer(r"statement \{(.*?)\n  \}", block, re.S):
            body = match.group(1)
            actions = set(re.findall(r'"dynamodb:(\w+)"', body))
            for token in STATEMENT_ACTION_EXPECTATIONS:
                if token in body:
                    found[token] = actions
        assert set(found) == set(STATEMENT_ACTION_EXPECTATIONS), (
            "the policy statements drifted from the expected table scopes"
        )
        for token, expected in STATEMENT_ACTION_EXPECTATIONS.items():
            assert found[token] == expected, f"the {token} statement's actions drifted: {found[token] ^ expected}"

    def test_no_scan_no_s3_no_cognito(self) -> None:
        block = _inventory_ops_policy_block()
        assert "dynamodb:Scan" not in block, "Scan slipped into the inventory-ops policy"
        assert '"s3:' not in block, "an S3 grant slipped into the inventory-ops policy"
        assert "cognito" not in block.lower(), "a Cognito grant slipped into the inventory-ops policy"

    def test_lambda_wiring(self) -> None:
        text = LAMBDA_MAIN_TF.read_text()
        assert '"inventory-operations"' in text
        assert "handlers.inventory_operations.lambda_handler" in text
        assert '"order-operations"' in text
        assert "handlers.order_operations.lambda_handler" in text
