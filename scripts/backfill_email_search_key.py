from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Dict, Iterator, List, Tuple

import boto3
from botocore.exceptions import ClientError

EMAIL_SEARCH_KEY = "EMAIL"

ScanResult = Tuple[int, int]


def scan_accounts(table: Any) -> Iterator[Dict[str, Any]]:
    last_key: Dict[str, Any] | None = None
    while True:
        params: Dict[str, Any] = {"ProjectionExpression": "accountId, email, emailSearchKey"}
        if last_key:
            params["ExclusiveStartKey"] = last_key
        response = table.scan(**params)
        yield from response.get("Items", [])
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            return


def needs_search_key(item: Dict[str, Any]) -> bool:
    return item.get("emailSearchKey") != EMAIL_SEARCH_KEY


def backfill(table: Any) -> ScanResult:
    scanned = 0
    updated = 0
    for item in scan_accounts(table):
        scanned += 1
        if not needs_search_key(item):
            continue
        try:
            table.update_item(
                Key={"accountId": item["accountId"]},
                UpdateExpression="SET emailSearchKey = :searchKey",
                ConditionExpression="attribute_not_exists(emailSearchKey)",
                ExpressionAttributeValues={":searchKey": EMAIL_SEARCH_KEY},
            )
            updated += 1
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                continue
            print(f"Failed to update {item['accountId']}: {e}")
    return scanned, updated


def verify(table: Any) -> int:
    remaining = sum(1 for item in scan_accounts(table) if needs_search_key(item))
    print(f"Accounts still missing {EMAIL_SEARCH_KEY}: {remaining}")
    return remaining


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Index accounts missing emailSearchKey into the EMAIL search key.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="report accounts still missing the search key without writing anything",
    )
    args = parser.parse_args(argv)

    table_name = os.getenv("ACCOUNTS_TABLE_NAME")
    if not table_name:
        raise RuntimeError("ACCOUNTS_TABLE_NAME is not set; aborting backfill")

    table = boto3.resource("dynamodb").Table(table_name)

    if args.verify:
        return 1 if verify(table) else 0

    scanned, updated = backfill(table)
    print(f"Scanned {scanned} accounts; indexed {updated} missing {EMAIL_SEARCH_KEY}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
