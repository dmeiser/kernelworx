from __future__ import annotations

import argparse
import os
from typing import Any, Dict

import boto3
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

LEGACY_PRODUCT_PREFIX = "PRODUCT#"
LEGACY_MOVEMENT_MARKER = "#MOVEMENT#"
MOVEMENT_PREFIX = "MOVEMENT#"
MOVEMENT_ENTITY_TYPE = "InventoryMovement"

_serializer = TypeSerializer()


def is_legacy_movement(item: Dict[str, Any]) -> bool:
    sk = item.get("sk")
    return (
        item.get("entityType") == MOVEMENT_ENTITY_TYPE
        and isinstance(sk, str)
        and sk.startswith(LEGACY_PRODUCT_PREFIX)
        and LEGACY_MOVEMENT_MARKER in sk
    )


def build_migrated_item(item: Dict[str, Any]) -> Dict[str, Any]:
    occurred_at = str(item["occurredAt"])
    movement_id = str(item["movementId"])
    unit_campaign_id = str(item["unitCampaignId"])
    product_id = str(item["productId"])
    migrated = dict(item)
    migrated["sk"] = f"{MOVEMENT_PREFIX}{occurred_at}#{movement_id}"
    migrated["campaignProductId"] = f"{unit_campaign_id}#{product_id}"
    return migrated


def _serialize_item(item: Dict[str, Any]) -> Dict[str, Any]:
    return {k: _serializer.serialize(v) for k, v in item.items()}


def migrate(table_name: str, *, apply: bool = False, dynamodb_client: Any = None) -> Dict[str, int]:
    client = dynamodb_client or boto3.client("dynamodb")
    resource = boto3.resource("dynamodb")
    table = resource.Table(table_name)

    counts = {"scanned": 0, "matched": 0, "migrated": 0, "already_migrated": 0, "failed": 0}
    last_key: Dict[str, Any] | None = None

    while True:
        params: Dict[str, Any] = {"ConsistentRead": True}
        if last_key:
            params["ExclusiveStartKey"] = last_key
        response = table.scan(**params)
        items = response.get("Items", [])
        counts["scanned"] += len(items)

        for item in items:
            if not is_legacy_movement(item):
                continue
            counts["matched"] += 1
            if not apply:
                continue

            migrated = build_migrated_item(item)
            old_key = {"pk": item["pk"], "sk": item["sk"]}
            new_key = {"pk": migrated["pk"], "sk": migrated["sk"]}
            try:
                client.transact_write_items(
                    TransactItems=[
                        {
                            "Put": {
                                "TableName": table_name,
                                "Item": _serialize_item(migrated),
                                "ConditionExpression": "attribute_not_exists(#pk) AND attribute_not_exists(#sk)",
                                "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
                            }
                        },
                        {
                            "Delete": {
                                "TableName": table_name,
                                "Key": _serialize_item(old_key),
                                "ConditionExpression": (
                                    "attribute_exists(#pk) AND attribute_exists(#sk) AND #entityType = :movement"
                                ),
                                "ExpressionAttributeNames": {
                                    "#pk": "pk",
                                    "#sk": "sk",
                                    "#entityType": "entityType",
                                },
                                "ExpressionAttributeValues": {
                                    ":movement": {"S": MOVEMENT_ENTITY_TYPE},
                                },
                            }
                        },
                    ]
                )
                counts["migrated"] += 1
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code")
                if code == "TransactionCanceledException":
                    existing = client.get_item(
                        TableName=table_name, Key=_serialize_item(new_key), ConsistentRead=True
                    ).get("Item")
                    if existing:
                        client.delete_item(
                            TableName=table_name,
                            Key=_serialize_item(old_key),
                            ConditionExpression="attribute_exists(#sk) AND #entityType = :movement",
                            ExpressionAttributeNames={"#sk": "sk", "#entityType": "entityType"},
                            ExpressionAttributeValues={":movement": {"S": MOVEMENT_ENTITY_TYPE}},
                        )
                        counts["already_migrated"] += 1
                        continue
                counts["failed"] += 1
                print(f"Failed to migrate {old_key['pk']}::{old_key['sk']}: {exc}")

        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break

    mode = "APPLIED" if apply else "DRY-RUN"
    print(
        f"[{mode}] scanned={counts['scanned']} matched={counts['matched']} "
        f"migrated={counts['migrated']} already_migrated={counts['already_migrated']} failed={counts['failed']}"
    )
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Atomically re-key legacy PRODUCT#<productId>#MOVEMENT#... rows to MOVEMENT#<occurredAt>#<id>."
    )
    parser.add_argument(
        "--table-name",
        default=os.getenv("INVENTORY_TABLE_NAME"),
        help="DynamoDB inventory table name (or INVENTORY_TABLE_NAME env var).",
    )
    parser.add_argument("--apply", action="store_true", help="Write changes (default is dry-run).")
    args = parser.parse_args()
    if not args.table_name:
        raise RuntimeError("INVENTORY_TABLE_NAME or --table-name is required; aborting migration")
    counts = migrate(args.table_name, apply=args.apply)
    if counts["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
