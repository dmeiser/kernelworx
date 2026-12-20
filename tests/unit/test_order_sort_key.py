"""Contract tests for the Unit Campaign order-line reporting GSI (WORK-580).

Pins ``unitCampaignId-orderSortKey-index`` in OpenTofu and ``table_schemas.py``,
proves the normalized sort key orders identically to the report comparator
(``unit_operations._order_line_position``), and exercises the sparse index in
moto so a page query by ``unitCampaignId`` seeks past returned rows without
reading the base-table Scout Campaign partitions.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import boto3
import hcl2
import pytest
from boto3.dynamodb.conditions import Key
from moto import mock_aws

from src.handlers.unit_operations import _order_line_position
from src.utils.order_keys import MIN_ORDER_INSTANT_ISO, ORDER_SORT_KEY_ATTRIBUTE, build_order_sort_key
from tests.unit.table_schemas import create_orders_table_schema

REPO_ROOT = Path(__file__).resolve().parents[2]
DYNAMODB_TF = REPO_ROOT / "tofu" / "application" / "modules" / "dynamodb" / "main.tf"
IAM_TF = REPO_ROOT / "tofu" / "application" / "modules" / "iam" / "main.tf"
INDEX_NAME = "unitCampaignId-orderSortKey-index"


def _norm(value: Any) -> Any:
    if isinstance(value, dict):
        return {_norm(k): _norm(v) for k, v in value.items() if k not in ("__is_block__", "__comments__")}
    if isinstance(value, list):
        return [_norm(v) for v in value]
    if isinstance(value, str) and value.startswith('"') and value.endswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    return value


def _resource(doc: dict[str, Any], resource_type: str, name: str) -> dict[str, Any]:
    for block in doc.get("resource", []):
        if resource_type in block and name in block[resource_type]:
            return block[resource_type][name]
    raise AssertionError(f"missing {resource_type}.{name}")


def _load(path: Path) -> dict[str, Any]:
    with path.open() as handle:
        return _norm(hcl2.load(handle))


def _row(order_id: str, order_date: Any = None, created_at: str = "2026-01-01T00:00:00Z") -> Dict[str, Any]:
    row: Dict[str, Any] = {"campaignId": "CAMPAIGN#c1", "orderId": order_id, "unitCampaignId": "UC#1"}
    if order_date is not None:
        row["orderDate"] = order_date
    if created_at:
        row["createdAt"] = created_at
    return row


def _key_for(row: Dict[str, Any]) -> str:
    moment = row["orderDate"] if row.get("orderDate") else row.get("createdAt")
    return build_order_sort_key(moment, row["orderId"])


class TestNormalizedSortKey:
    def test_mixed_offsets_render_one_fixed_width_utc_instant(self) -> None:
        expected = "2026-12-09T13:30:00.000000Z"
        assert build_order_sort_key("2026-12-09T13:30:00Z", "ORDER#c1#a") == f"{expected}#ORDER#c1#a"
        assert build_order_sort_key("2026-12-09T13:30:00+00:00", "ORDER#c1#a") == f"{expected}#ORDER#c1#a"
        assert build_order_sort_key("2026-12-09T08:30:00-05:00", "ORDER#c1#a") == f"{expected}#ORDER#c1#a"
        assert build_order_sort_key("2026-12-09T13:30:00", "ORDER#c1#a") == f"{expected}#ORDER#c1#a"

    def test_microseconds_and_pre_1970_instants_keep_chronological_order(self) -> None:
        assert build_order_sort_key("2026-12-09T13:30:00.123456Z", "o") == "2026-12-09T13:30:00.123456Z#o"
        assert build_order_sort_key("2026-12-09T08:30:00.123456-05:00", "o") == "2026-12-09T13:30:00.123456Z#o"
        assert build_order_sort_key("1969-12-31T23:59:59.999999Z", "o") == "1969-12-31T23:59:59.999999Z#o"
        assert build_order_sort_key("0001-01-01T00:00:00.000500Z", "o") == "0001-01-01T00:00:00.000500Z#o"

    @pytest.mark.parametrize("bad", [None, "", "not-a-date", " 2026-12-09T00:00:00Z ", "0000-01-01T00:00:00Z", 7])
    def test_unparseable_dates_sort_at_datetime_min(self, bad: Any) -> None:
        assert build_order_sort_key(bad, "o") == f"{MIN_ORDER_INSTANT_ISO}#o"

    def test_index_key_order_matches_the_report_comparator_over_the_same_rows(self) -> None:
        rows = [
            _row("ORDER#c1#z", "2026-12-09T13:30:00Z"),
            _row("ORDER#c1#plus", "2026-12-09T13:30:00+00:00"),
            _row("ORDER#c1#minus", "2026-12-09T08:30:00-05:00"),
            _row("ORDER#c1#micro-z", "2026-12-09T13:30:00.000001Z"),
            _row("ORDER#c1#micro-plus", "2026-12-09T13:30:00.000001+00:00"),
            _row("ORDER#c1#newest", "2026-12-10T00:00:00Z"),
            _row("ORDER#c1#fallback", None, "2026-12-08T00:00:00+00:00"),
            _row("ORDER#c1#bad", "roughly tuesday"),
            _row("ORDER#c1#epoch", "0001-01-01T00:00:00Z"),
        ]
        by_report = sorted(
            rows,
            key=lambda r: _order_line_position(r, {"lineItemId": "L1"}, 0, "")[:2],
            reverse=True,
        )
        by_index_key = sorted(rows, key=_key_for, reverse=True)
        assert [r["orderId"] for r in by_index_key] == [r["orderId"] for r in by_report]
        # Descending text order on the raw orderDate would put Z ahead of +00:00
        # ahead of -05:00; the normalized key must not.
        assert [r["orderId"] for r in by_index_key[:5]] == [
            "ORDER#c1#newest",
            "ORDER#c1#micro-z",
            "ORDER#c1#micro-plus",
            "ORDER#c1#z",
            "ORDER#c1#plus",
        ]


class TestOrdersTableGsiContract:
    def test_opentofu_declares_the_reporting_index_and_attributes(self) -> None:
        doc = _load(DYNAMODB_TF)
        table = _resource(doc, "aws_dynamodb_table", "orders")
        attributes = {a["name"]: a["type"] for a in table["attribute"]}
        assert attributes["unitCampaignId"] == "S"
        assert attributes["orderSortKey"] == "S"
        (gsi,) = [g for g in table["global_secondary_index"] if g["name"] == INDEX_NAME]
        assert gsi["projection_type"] == "ALL"
        keys = {(k["attribute_name"], k["key_type"]) for k in gsi["key_schema"]}
        assert keys == {("unitCampaignId", "HASH"), ("orderSortKey", "RANGE")}

    def test_opentofu_matches_table_schemas(self) -> None:
        doc = _load(DYNAMODB_TF)
        table = _resource(doc, "aws_dynamodb_table", "orders")
        schema = create_orders_table_schema()
        expected = next(g for g in schema["GlobalSecondaryIndexes"] if g["IndexName"] == INDEX_NAME)
        (gsi,) = [g for g in table["global_secondary_index"] if g["name"] == INDEX_NAME]
        assert gsi["projection_type"] == expected["Projection"]["ProjectionType"]
        assert {(k["attribute_name"], k["key_type"]) for k in gsi["key_schema"]} == {
            (k["AttributeName"], k["KeyType"]) for k in expected["KeySchema"]
        }

    def test_unit_operations_lambda_role_can_query_orders_indexes(self) -> None:
        doc = _load(IAM_TF)
        (policy,) = [
            d["aws_iam_policy_document"]["lambda_unit_tenant_dynamodb"]
            for d in doc["data"]
            if "lambda_unit_tenant_dynamodb" in d.get("aws_iam_policy_document", {})
        ]
        statements = policy["statement"] if isinstance(policy["statement"], list) else [policy["statement"]]
        (orders_stmt,) = [
            s
            for s in statements
            if "dynamodb:UpdateItem" in s["actions"] and any("orders" in r for r in s["resources"])
        ]
        resources = orders_stmt["resources"]
        assert '${var.dynamodb_table_arns["orders"]}' in resources
        assert '${var.dynamodb_table_arns["orders"]}/index/*' in resources

    def test_sparse_gsi_seeks_across_pages_without_base_table_reads(self) -> None:
        with mock_aws():
            client = boto3.client("dynamodb", region_name="us-east-1")
            client.create_table(**create_orders_table_schema())
            rows = [
                _row("ORDER#c1#z", "2026-12-09T13:30:00Z"),
                _row("ORDER#c1#plus", "2026-12-09T13:30:00+00:00"),
                _row("ORDER#c1#older", "2026-12-08T08:30:00-05:00"),
                _row("ORDER#c1#bad", "not-a-date"),
                # Independent and foreign Unit Campaign rows are outside the partition.
                {"campaignId": "CAMPAIGN#c1", "orderId": "ORDER#c1#independent", "orderDate": "2026-12-11T00:00:00Z"},
                {
                    "campaignId": "CAMPAIGN#c1",
                    "orderId": "ORDER#c1#foreign",
                    "unitCampaignId": "UC#other",
                    ORDER_SORT_KEY_ATTRIBUTE: build_order_sort_key("2026-12-12T00:00:00Z", "ORDER#c1#foreign"),
                },
            ]
            for row in rows:
                item = dict(row)
                item[ORDER_SORT_KEY_ATTRIBUTE] = _key_for(row)
                client.put_item(
                    TableName="kernelworx-orders-v2-ue1-dev",
                    Item={k: {"S": str(v)} for k, v in item.items()},
                )

            # Page 1: newest two Orders in report order.
            page1 = client.query(
                TableName="kernelworx-orders-v2-ue1-dev",
                IndexName=INDEX_NAME,
                KeyConditionExpression="#uc = :uc",
                ExpressionAttributeNames={"#uc": "unitCampaignId"},
                ExpressionAttributeValues={":uc": {"S": "UC#1"}},
                ScanIndexForward=False,
                Limit=2,
            )
            assert [i["orderId"]["S"] for i in page1["Items"]] == ["ORDER#c1#z", "ORDER#c1#plus"]
            assert page1["LastEvaluatedKey"]

            # Page 2: strictly after page 1's boundary, never re-reading page 1.
            page2 = client.query(
                TableName="kernelworx-orders-v2-ue1-dev",
                IndexName=INDEX_NAME,
                KeyConditionExpression="#uc = :uc AND #sk < :boundary",
                ExpressionAttributeNames={"#uc": "unitCampaignId", "#sk": ORDER_SORT_KEY_ATTRIBUTE},
                ExpressionAttributeValues={
                    ":uc": {"S": "UC#1"},
                    ":boundary": page1["LastEvaluatedKey"][ORDER_SORT_KEY_ATTRIBUTE],
                },
                ScanIndexForward=False,
                Limit=2,
            )
            assert [i["orderId"]["S"] for i in page2["Items"]] == ["ORDER#c1#older", "ORDER#c1#bad"]
            assert "LastEvaluatedKey" not in page2

            # No item lacking unitCampaignId entered the index.
            table = boto3.resource("dynamodb", region_name="us-east-1").Table("kernelworx-orders-v2-ue1-dev")
            count = table.query(
                IndexName=INDEX_NAME,
                KeyConditionExpression=Key("unitCampaignId").eq("UC#1"),
                Select="COUNT",
            )
            assert count["Count"] == 4
