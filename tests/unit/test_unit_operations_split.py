"""WORK-575 regression tests: the 80-operation monolith is split by domain.

Before WORK-575, all 80 Unit-tenant GraphQL operations lived in one 12,957-line
``src/handlers/unit_operations.py`` behind one ``UnitOperationsDS`` and one
execution role. These tests fail against that tree (the four new handler modules
do not exist, and ``unit_operations`` still defines the moved resolvers) and
pass once every operation runs through its owning domain handler under its own
scoped IAM role:

1. the 80 fields partition across the five domain routers without overlap, and
   the Unit module no longer owns the moved domain resolvers;
2. each Lambda handler refuses a field owned by another domain with
   ``INTERNAL_ERROR`` before touching DynamoDB — a real boundary, not a facade;
3. every AppSync resolver is bound to the data source of the handler that owns
   its field;
4. Show & Sell writes and participant-safe reads stay inside their own scoped
   DynamoDB policies, with participant-data strictly read-only.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from src.handlers import (
    inventory_operations,
    participant_data,
    show_and_sell_operations,
    unit_campaign_operations,
)
from src.handlers import unit_operations as unit_operations_module
from src.handlers.inventory_operations import (
    _INVENTORY_RESOLVERS,
    RECORD_RECEIPT_FIELD,
    handle_inventory_operation,
)
from src.handlers.participant_data import _PARTICIPANT_DATA_RESOLVERS, handle_participant_data
from src.handlers.show_and_sell_operations import (
    _SHOW_AND_SELL_RESOLVERS,
    ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
    CREATE_SHOW_AND_SELL_FIELD,
    EVENT_INVENTORY_ALLOCATIONS_FIELD,
    SHOW_AND_SELL_SIGNUPS_FIELD,
    handle_show_and_sell_operation,
)
from src.handlers.unit_campaign_operations import _UNIT_CAMPAIGN_RESOLVERS, handle_unit_campaign_operation
from src.handlers.unit_operations import _RESOLVERS, MY_UNITS_FIELD, handle_unit_operation
from src.utils.errors import ErrorCode
from tests.unit import test_unit_tenant_role_scope as role_scope
from tests.unit.show_sell_fixtures import (
    PACK_3149_FALL,
    assert_is_error,
    seed_show_sell_fixtures,
    unit_operation_event,
)
from tests.unit.test_edge_security import TF_APP, load_hcl
from tests.unit.test_unit_tenant_role_scope import (
    DynamoDbCallRecorder,
    assert_within_role_scope,
    role_grants,
)


@pytest.fixture
def dynamodb_calls(monkeypatch: pytest.MonkeyPatch) -> DynamoDbCallRecorder:
    """A DynamoDB call recorder bound to the domain under test."""
    return DynamoDbCallRecorder(monkeypatch)


# Moved resolvers must no longer live on the Unit handler module.
MOVED_RESOLVERS = (
    "_create_campaign",
    "_join_unit_campaign",
    "_record_inventory_receipt",
    "_issue_stock",
    "_fulfill_line",
    "_create_show_and_sell",
    "_finalize_show_and_sell",
    "_create_show_and_sell_sale",
    "_fulfill_we_owe",
    "_unit_campaign_opportunities",
    "_my_scout_commitments",
)

# One foreign field each domain Lambda must refuse without touching DynamoDB.
FOREIGN_FIELD_BY_HANDLER = {
    handle_unit_operation: CREATE_SHOW_AND_SELL_FIELD,
    handle_unit_campaign_operation: RECORD_RECEIPT_FIELD,
    handle_inventory_operation: CREATE_SHOW_AND_SELL_FIELD,
    handle_show_and_sell_operation: MY_UNITS_FIELD,
    handle_participant_data: CREATE_SHOW_AND_SELL_FIELD,
}

EXPECTED_FIELD_COUNTS = {
    "unit_operations": 18,
    "unit_campaign_operations": 9,
    "inventory_operations": 14,
    "show_and_sell_operations": 32,
    "participant_data": 7,
}


@pytest.mark.parametrize(
    "module_name,router",
    [
        ("unit_operations", _RESOLVERS),
        ("unit_campaign_operations", _UNIT_CAMPAIGN_RESOLVERS),
        ("inventory_operations", _INVENTORY_RESOLVERS),
        ("show_and_sell_operations", _SHOW_AND_SELL_RESOLVERS),
        ("participant_data", _PARTICIPANT_DATA_RESOLVERS),
    ],
)
def test_domain_routers_partition_the_eighty_fields(module_name: str, router: Dict[str, Any]) -> None:
    assert len(router) == EXPECTED_FIELD_COUNTS[module_name]


def test_moved_resolvers_no_longer_live_in_unit_operations() -> None:
    for resolver_name in MOVED_RESOLVERS:
        assert not hasattr(unit_operations_module, resolver_name), (
            f"{resolver_name} still lives in unit_operations; move it to its domain handler"
        )
    assert not hasattr(inventory_operations, "_create_show_and_sell")
    assert not hasattr(unit_campaign_operations, "_create_show_and_sell")
    assert not hasattr(show_and_sell_operations, "_record_inventory_receipt")


@pytest.mark.parametrize(
    "handler,foreign_field", sorted(FOREIGN_FIELD_BY_HANDLER.items(), key=lambda kv: kv[0].__name__)
)
def test_domain_handler_refuses_foreign_field_without_storage_access(
    handler: Any, foreign_field: str, dynamodb_calls: DynamoDbCallRecorder
) -> None:
    """A Lambda that receives another domain's field refuses before any DynamoDB call."""
    dynamodb_calls.attach()
    answer = handler(unit_operation_event(foreign_field, "Avery", arguments={}), None)
    assert_is_error(answer, ErrorCode.INTERNAL_ERROR)
    assert dynamodb_calls.calls == [], f"{handler.__name__} touched DynamoDB for foreign field {foreign_field}"


def test_every_appsync_field_binds_to_its_owning_domain_datasource() -> None:
    """The deployed data source for each field is the handler whose router owns it."""
    owner_by_field = {
        **{field: "unit_operations" for field in _RESOLVERS},
        **{field: "unit_campaign_operations" for field in _UNIT_CAMPAIGN_RESOLVERS},
        **{field: "inventory_operations" for field in _INVENTORY_RESOLVERS},
        **{field: "show_and_sell_operations" for field in _SHOW_AND_SELL_RESOLVERS},
        **{field: "participant_data" for field in _PARTICIPANT_DATA_RESOLVERS},
    }
    assert len(owner_by_field) == 80
    bound: Dict[str, str] = {}
    for filename in ("resolvers_queries.tf", "resolvers_mutations.tf"):
        doc = load_hcl(TF_APP / "modules" / "appsync" / filename)
        for entry in doc.get("resource", []):
            for attrs in entry.get("aws_appsync_resolver", {}).values():
                field = attrs.get("field")
                if field in owner_by_field:
                    bound[field] = str(attrs.get("data_source"))
    assert len(bound) == 80
    mismatched = [
        (field, datasource)
        for field, datasource in bound.items()
        if datasource != f"${{aws_appsync_datasource.{owner_by_field[field]}.name}}"
    ]
    assert not mismatched, f"resolvers bound to the wrong domain data source: {mismatched}"


@pytest.mark.parametrize("key", ["units", "unit_campaigns", "inventory", "show_and_sells"])
def test_participant_data_role_is_strictly_read_only(key: str) -> None:
    """No statement in the participant-data policy grants a write or transaction API."""
    grants = role_grants("lambda_participant_data_dynamodb")
    for table, actions in grants.items():
        assert not actions & {
            "PutItem",
            "UpdateItem",
            "DeleteItem",
            "ConditionCheckItem",
            "TransactWriteItems",
            "TransactGetItems",
        }, f"participant-data role can mutate {table}: {sorted(actions)}"


def test_show_and_sell_mutations_and_reads_stay_inside_their_domain_role(
    units_table: Any,
    unit_campaigns_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    catalogs_table: Any,
    inventory_table: Any,
    show_and_sells_table: Any,
    dynamodb_calls: DynamoDbCallRecorder,
) -> None:
    """Drive an event create, stock assignment, and reads through ``show-and-sell-operations``."""
    from datetime import datetime, timedelta, timezone

    seed_show_sell_fixtures(
        units_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
    )
    from src.utils import inventory_models as inv

    now = datetime.now(timezone.utc)
    product_id = "CATALOG#fixture-default#prod-1"
    inventory_table.put_item(
        Item=inv.build_inventory_balance_item(
            unit_campaign_id=PACK_3149_FALL,
            product_id=product_id,
            kernel_physical_qty=6,
            sold_in_possession_qty=0,
            council_on_order_qty=0,
            now_iso=now.isoformat(),
        )
    )
    role_scope._ACTIVE_POLICY = "lambda_show_and_sell_dynamodb"
    dynamodb_calls.attach()

    created = handle_show_and_sell_operation(
        unit_operation_event(
            CREATE_SHOW_AND_SELL_FIELD,
            "Avery",
            input={
                "unitCampaignId": PACK_3149_FALL,
                "locationName": "Aurora armory lot",
                "startAt": (now + timedelta(hours=72)).isoformat(),
                "endAt": (now + timedelta(hours=76)).isoformat(),
                "idempotency": {"idempotencyKey": "split-sse-create"},
            },
        ),
        None,
    )
    assert not created.get("__isError"), created
    event_id = created["showAndSellId"]

    assigned = handle_show_and_sell_operation(
        unit_operation_event(
            ASSIGN_SHOW_AND_SELL_INVENTORY_FIELD,
            "Avery",
            input={
                "showAndSellId": event_id,
                "items": [{"productId": product_id, "quantity": 2}],
                "version": {"expectedVersion": 1},
                "idempotency": {"idempotencyKey": "split-sse-assign"},
            },
        ),
        None,
    )
    assert not assigned.get("__isError"), assigned
    allocations = handle_show_and_sell_operation(
        unit_operation_event(EVENT_INVENTORY_ALLOCATIONS_FIELD, "Avery", arguments={"unitCampaignId": PACK_3149_FALL}),
        None,
    )
    signups = handle_show_and_sell_operation(
        unit_operation_event(SHOW_AND_SELL_SIGNUPS_FIELD, "Avery", arguments={"showAndSellId": event_id}),
        None,
    )
    assert allocations["items"] and signups["items"] is not None
    assert set(dynamodb_calls.calls_by_policy) == {"lambda_show_and_sell_dynamodb"}
    assert_within_role_scope(dynamodb_calls)


def test_participant_data_reads_stay_inside_the_read_only_role(
    units_table: Any,
    unit_campaigns_table: Any,
    profiles_table: Any,
    campaigns_table: Any,
    shares_table: Any,
    catalogs_table: Any,
    dynamodb_calls: DynamoDbCallRecorder,
) -> None:
    """Participant-safe reads issue no writes and stay inside the read-only policy."""
    seed_show_sell_fixtures(
        units_table,
        profiles_table=profiles_table,
        campaigns_table=campaigns_table,
        shares_table=shares_table,
        unit_campaigns_table=unit_campaigns_table,
        catalogs_table=catalogs_table,
    )
    role_scope._ACTIVE_POLICY = "lambda_participant_data_dynamodb"
    dynamodb_calls.attach()

    mine = handle_participant_data(
        unit_operation_event("myScoutCustody", "Devon", arguments={"unitCampaignId": PACK_3149_FALL}),
        None,
    )
    opportunities = handle_participant_data(
        unit_operation_event("unitCampaignOpportunities", "Devon", arguments={"unitCampaignId": PACK_3149_FALL}),
        None,
    )
    commitments = handle_participant_data(
        unit_operation_event("myScoutCommitments", "Devon", arguments={"unitCampaignId": PACK_3149_FALL}),
        None,
    )
    assert mine is not None and opportunities is not None and commitments is not None
    assert set(dynamodb_calls.calls_by_policy) == {"lambda_participant_data_dynamodb"}
    assert not [
        pair
        for pair in dynamodb_calls.calls
        if pair[0] in {"PutItem", "UpdateItem", "DeleteItem", "TransactWriteItems"}
    ]
    assert_within_role_scope(dynamodb_calls)


def test_domain_entry_points_keep_the_monolith_fallback_error_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unexpected failures keep the monolith's client-facing message across the split."""
    cases = [
        (unit_operations_module, "_RESOLVERS", MY_UNITS_FIELD, handle_unit_operation),
        (
            unit_campaign_operations,
            "_UNIT_CAMPAIGN_RESOLVERS",
            "unitCampaigns",
            handle_unit_campaign_operation,
        ),
        (inventory_operations, "_INVENTORY_RESOLVERS", "inventoryPositions", handle_inventory_operation),
        (show_and_sell_operations, "_SHOW_AND_SELL_RESOLVERS", "showAndSell", handle_show_and_sell_operation),
        (
            participant_data,
            "_PARTICIPANT_DATA_RESOLVERS",
            "myScoutCustody",
            handle_participant_data,
        ),
    ]
    for module, table_attr, field, entry_point in cases:

        def _boom(event: Dict[str, Any], caller_id: str) -> Any:
            raise RuntimeError("unexpected boom")

        monkeypatch.setitem(getattr(module, table_attr), field, _boom)
        payload = entry_point(unit_operation_event(field, "Avery"), None)
        error = assert_is_error(payload, ErrorCode.INTERNAL_ERROR)
        assert error["message"] == "Failed to process the Unit request"
