from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List

import boto3
import pytest
from botocore.exceptions import ClientError

from src.utils import inventory_models as inv
from src.utils.dynamodb import get_dynamodb_client, tables

CAMPAIGN = "uc-migrate-test"
PRODUCT = "CATALOG#fixture-default#prod-1"
SCOUT = "PROFILE#devon"
EVENT = "SSE#booth-1"
JS_MS = "2026-11-17T08:00:00.123+00:00"
NOW = "2026-11-17T07:00:00+00:00"
LATER = "2026-11-17T09:00:00+00:00"


def _load_migration_module() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts" / "migrate_inventory_movements.py"
    spec = importlib.util.spec_from_file_location("migrate_inventory_movements", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _legacy_movement(movement_id: str, occurred_at: str) -> Dict[str, Any]:
    item = inv.build_inventory_movement_item(
        movement_id=movement_id,
        unit_campaign_id=CAMPAIGN,
        product_id=PRODUCT,
        movement_type=inv.RECEIPT,
        actor_account_id="acct-avery",
        occurred_at=occurred_at,
        idempotency_key=f"idem-{movement_id}",
        kernel_physical_delta=1,
    )
    item["occurredAt"] = occurred_at
    item["sk"] = f"{inv.product_movement_prefix(PRODUCT)}{occurred_at}#{movement_id}"
    item.pop(inv.CAMPAIGN_PRODUCT_ID_ATTRIBUTE, None)
    return item


def test_migrate_inventory_movements_dry_run_apply_and_state_scan_isolation(
    inventory_table: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_migration_module()
    table_name = inventory_table.table_name

    # Seed state rows + legacy movements (incl. 3-digit JS millisecond timestamp) + 1 already-migrated row.
    tables.inventory.put_item(
        Item=inv.build_inventory_balance_item(
            unit_campaign_id=CAMPAIGN, product_id=PRODUCT, kernel_physical_qty=10, now_iso=NOW
        )
    )
    tables.inventory.put_item(
        Item=inv.build_scout_custody_balance_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            profile_id=SCOUT,
            campaign_id="CAMPAIGN#devon",
            with_scout_qty=2,
            now_iso=NOW,
        )
    )
    tables.inventory.put_item(
        Item=inv.build_event_inventory_allocation_item(
            unit_campaign_id=CAMPAIGN,
            product_id=PRODUCT,
            show_and_sell_id=EVENT,
            start_at=NOW,
            end_at=LATER,
            allocated_qty=3,
            now_iso=NOW,
        )
    )
    tables.inventory.put_item(Item=_legacy_movement("mov-leg-1", NOW))
    tables.inventory.put_item(Item=_legacy_movement("mov-leg-js", JS_MS))
    already_new = inv.build_inventory_movement_item(
        movement_id="mov-dup",
        unit_campaign_id=CAMPAIGN,
        product_id=PRODUCT,
        movement_type=inv.RECEIPT,
        actor_account_id="acct-avery",
        occurred_at=LATER,
        idempotency_key="idem-dup",
        kernel_physical_delta=1,
    )
    already_legacy = _legacy_movement("mov-dup", LATER)
    tables.inventory.put_item(Item=already_new)
    tables.inventory.put_item(Item=already_legacy)

    client = get_dynamodb_client()
    # Prove migrate() scans through the supplied dynamodb_client and never creates a default boto3 resource.
    monkeypatch.setattr(
        boto3,
        "resource",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected boto3.resource call")),
    )
    dry = mod.migrate(table_name, apply=False, dynamodb_client=client)
    assert dry == {"scanned": 7, "matched": 3, "migrated": 0, "already_migrated": 0, "failed": 0}

    applied = mod.migrate(table_name, apply=True, dynamodb_client=client)
    assert applied == {"scanned": 7, "matched": 3, "migrated": 2, "already_migrated": 1, "failed": 0}

    # Verify JS 3-digit millisecond occurredAt and SK preserved verbatim, and campaignProductId populated.
    migrated_js = tables.inventory.get_item(
        Key={"pk": inv.inventory_pk(CAMPAIGN), "sk": f"{inv.MOVEMENT_SK_PREFIX}{JS_MS}#mov-leg-js"},
        ConsistentRead=True,
    )["Item"]
    assert migrated_js["occurredAt"] == JS_MS
    assert migrated_js["campaignProductId"] == inv.campaign_product_key(CAMPAIGN, PRODUCT)

    # Second run is a clean no-op.
    second = mod.migrate(table_name, apply=True, dynamodb_client=client)
    assert second == {"scanned": 6, "matched": 0, "migrated": 0, "already_migrated": 0, "failed": 0}

    # After migration, state reads scan only the 3 state rows (zero movement rows).
    scanned: List[int] = []
    real_query = tables.inventory.query

    def _capture_query(**kwargs: Any) -> Dict[str, Any]:
        resp = real_query(**kwargs)
        scanned.append(int(resp["ScannedCount"]))
        return resp

    monkeypatch.setattr(tables.inventory, "query", _capture_query)

    scanned.clear()
    assert len(inv.read_campaign_inventory_rows(CAMPAIGN)) == 3
    assert scanned == [3]

    scanned.clear()
    assert len(inv.campaign_custody_rows(CAMPAIGN)) == 1
    assert scanned == [3]

    scanned.clear()
    assert len(inv.campaign_allocation_rows(CAMPAIGN)) == 1
    assert scanned == [3]


def _client_error(code: str, *, reasons: List[Dict[str, str]] | None = None) -> ClientError:
    payload: Dict[str, Any] = {"Error": {"Code": code, "Message": code}}
    if reasons is not None:
        payload["CancellationReasons"] = reasons
    return ClientError(payload, "TestOp")


def test_migrate_retries_transient_errors_and_handles_recovery_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_migration_module()
    monkeypatch.setattr(mod.time, "sleep", lambda _delay: None)

    raw_items = [
        mod._serialize_item(_legacy_movement("mov-retry", NOW)),
        mod._serialize_item(_legacy_movement("mov-concurrent", JS_MS)),
        mod._serialize_item(_legacy_movement("mov-get-err", LATER)),
        mod._serialize_item(_legacy_movement("mov-non-cond", "2026-11-17T10:00:00+00:00")),
    ]

    class StubClient:
        def __init__(self) -> None:
            self.scan_calls = 0
            self.tx_calls: Dict[str, int] = {}
            self.get_calls: List[str] = []

        def scan(self, **_kwargs: Any) -> Dict[str, Any]:
            self.scan_calls += 1
            if self.scan_calls == 1:
                raise _client_error("ThrottlingException")
            if self.scan_calls == 2:
                return {"Items": raw_items[:2], "LastEvaluatedKey": {"pk": {"S": "k"}}}
            return {"Items": raw_items[2:]}

        def transact_write_items(self, **kwargs: Any) -> Dict[str, Any]:
            sk = kwargs["TransactItems"][0]["Put"]["Item"]["sk"]["S"]
            self.tx_calls[sk] = self.tx_calls.get(sk, 0) + 1
            if "mov-retry" in sk:
                if self.tx_calls[sk] == 1:
                    raise _client_error("TransactionCanceledException", reasons=[{"Code": "TransactionConflict"}])
                return {}
            if "mov-non-cond" in sk:
                raise _client_error("TransactionCanceledException", reasons=[{"Code": "ValidationError"}])
            raise _client_error(
                "TransactionCanceledException", reasons=[{"Code": "ConditionalCheckFailed"}, {"Code": "None"}]
            )

        def get_item(self, **kwargs: Any) -> Dict[str, Any]:
            sk = kwargs["Key"]["sk"]["S"]
            self.get_calls.append(sk)
            if "mov-get-err" in sk:
                raise _client_error("AccessDeniedException")
            return {"Item": {"pk": {"S": inv.inventory_pk(CAMPAIGN)}, "sk": {"S": sk}}}

        def delete_item(self, **_kwargs: Any) -> Dict[str, Any]:
            raise _client_error("ConditionalCheckFailedException")

    stub = StubClient()
    counts = mod.migrate("test-table", apply=True, dynamodb_client=stub, max_attempts=3, base_delay_seconds=0.0)
    assert counts == {"scanned": 4, "matched": 4, "migrated": 1, "already_migrated": 1, "failed": 2}
    assert stub.scan_calls == 3
    assert len(stub.get_calls) == 2
    assert not any("mov-non-cond" in sk for sk in stub.get_calls)
