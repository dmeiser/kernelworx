from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, TypeVar

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from src.utils.dynamodb_errors import (  # noqa: E402
    RETRYABLE_TX_CANCEL_CODES,
    TOP_LEVEL_TX_CONTENTION_CODES,
    cancellation_codes,
    is_transient_client_error,
)

LEGACY_PRODUCT_PREFIX = "PRODUCT#"
LEGACY_MOVEMENT_MARKER = "#MOVEMENT#"
MOVEMENT_PREFIX = "MOVEMENT#"
MOVEMENT_ENTITY_TYPE = "InventoryMovement"
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_BASE_DELAY_SECONDS = 0.05

_T = TypeVar("_T")
_serializer = TypeSerializer()
_deserializer = TypeDeserializer()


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


def _deserialize_item(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {k: _deserializer.deserialize(v) for k, v in raw.items()}


def _is_retryable_client_error(exc: ClientError) -> bool:
    if is_transient_client_error(exc):
        return True
    code = exc.response.get("Error", {}).get("Code", "")
    if code in TOP_LEVEL_TX_CONTENTION_CODES:
        return True
    if code == "TransactionCanceledException":
        return any(reason in RETRYABLE_TX_CANCEL_CODES for reason in cancellation_codes(exc, missing_code="None"))
    return False


def _call_with_backoff(
    operation: Callable[[], _T],
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    base_delay_seconds: float = DEFAULT_BASE_DELAY_SECONDS,
) -> _T:
    for attempt in range(1, max_attempts + 1):
        try:
            return operation()
        except ClientError as exc:
            if attempt >= max_attempts or not _is_retryable_client_error(exc):
                raise
            time.sleep(base_delay_seconds * (2 ** (attempt - 1)))
    raise AssertionError("unreachable retry loop termination")


def _recover_already_migrated(
    client: Any,
    table_name: str,
    old_key: Dict[str, Any],
    new_key: Dict[str, Any],
    *,
    max_attempts: int,
    base_delay_seconds: float,
) -> str:
    try:
        existing = _call_with_backoff(
            lambda: client.get_item(TableName=table_name, Key=_serialize_item(new_key), ConsistentRead=True),
            max_attempts=max_attempts,
            base_delay_seconds=base_delay_seconds,
        ).get("Item")
    except ClientError as exc:
        print(f"Failed to verify migrated row {new_key['pk']}::{new_key['sk']}: {exc}")
        return "failed"
    if not existing:
        return "failed"
    try:
        _call_with_backoff(
            lambda: client.delete_item(
                TableName=table_name,
                Key=_serialize_item(old_key),
                ConditionExpression="attribute_exists(#sk) AND #entityType = :movement",
                ExpressionAttributeNames={"#sk": "sk", "#entityType": "entityType"},
                ExpressionAttributeValues={":movement": {"S": MOVEMENT_ENTITY_TYPE}},
            ),
            max_attempts=max_attempts,
            base_delay_seconds=base_delay_seconds,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return "already_migrated"
        print(f"Failed to delete legacy row {old_key['pk']}::{old_key['sk']}: {exc}")
        return "failed"
    return "already_migrated"


def _migrate_item(
    client: Any,
    table_name: str,
    item: Dict[str, Any],
    *,
    max_attempts: int,
    base_delay_seconds: float,
) -> str:
    migrated = build_migrated_item(item)
    old_key = {"pk": item["pk"], "sk": item["sk"]}
    new_key = {"pk": migrated["pk"], "sk": migrated["sk"]}
    transact_items = [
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
                "ConditionExpression": "attribute_exists(#pk) AND attribute_exists(#sk) AND #entityType = :movement",
                "ExpressionAttributeNames": {
                    "#pk": "pk",
                    "#sk": "sk",
                    "#entityType": "entityType",
                },
                "ExpressionAttributeValues": {":movement": {"S": MOVEMENT_ENTITY_TYPE}},
            }
        },
    ]
    try:
        _call_with_backoff(
            lambda: client.transact_write_items(TransactItems=transact_items),
            max_attempts=max_attempts,
            base_delay_seconds=base_delay_seconds,
        )
        return "migrated"
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        reasons = cancellation_codes(exc, missing_code="None")
        if code == "TransactionCanceledException" and "ConditionalCheckFailed" in reasons:
            return _recover_already_migrated(
                client,
                table_name,
                old_key,
                new_key,
                max_attempts=max_attempts,
                base_delay_seconds=base_delay_seconds,
            )
        print(f"Failed to migrate {old_key['pk']}::{old_key['sk']}: {exc}")
        return "failed"


def migrate(
    table_name: str,
    *,
    apply: bool = False,
    dynamodb_client: Any = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    base_delay_seconds: float = DEFAULT_BASE_DELAY_SECONDS,
) -> Dict[str, int]:
    client = dynamodb_client or boto3.client("dynamodb")
    counts = {"scanned": 0, "matched": 0, "migrated": 0, "already_migrated": 0, "failed": 0}
    last_key: Dict[str, Any] | None = None

    while True:
        params: Dict[str, Any] = {"TableName": table_name, "ConsistentRead": True}
        if last_key:
            params["ExclusiveStartKey"] = last_key
        response = _call_with_backoff(
            lambda: client.scan(**params),
            max_attempts=max_attempts,
            base_delay_seconds=base_delay_seconds,
        )
        raw_items = response.get("Items", [])
        counts["scanned"] += len(raw_items)

        for raw_item in raw_items:
            item = _deserialize_item(raw_item)
            if not is_legacy_movement(item):
                continue
            counts["matched"] += 1
            if not apply:
                continue
            outcome = _migrate_item(
                client,
                table_name,
                item,
                max_attempts=max_attempts,
                base_delay_seconds=base_delay_seconds,
            )
            counts[outcome] += 1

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
