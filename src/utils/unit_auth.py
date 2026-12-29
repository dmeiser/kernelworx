from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, cast

from boto3.dynamodb.conditions import Key

if TYPE_CHECKING:  # pragma: no cover
    from src.utils.dynamodb import batch_get_chunked, tables
    from src.utils.errors import AppError, ErrorCode
    from src.utils.ids import (
        ensure_account_id,
        ensure_unit_campaign_id,
        ensure_unit_id,
        strip_prefix,
        unit_grant_sk,
    )
    from src.utils.pagination import query_all_items
else:  # pragma: no cover
    try:
        from utils.dynamodb import batch_get_chunked, tables
        from utils.errors import AppError, ErrorCode
        from utils.ids import (
            ensure_account_id,
            ensure_unit_campaign_id,
            ensure_unit_id,
            strip_prefix,
            unit_grant_sk,
        )
        from utils.pagination import query_all_items
    except ModuleNotFoundError:
        from .dynamodb import batch_get_chunked, tables
        from .errors import AppError, ErrorCode
        from .ids import (
            ensure_account_id,
            ensure_unit_campaign_id,
            ensure_unit_id,
            strip_prefix,
            unit_grant_sk,
        )
        from .pagination import query_all_items

UNIT_ADMIN_ROLE = "UNIT_ADMIN"


def _normalize_non_empty_unit_pk(unit_id: Any) -> str | None:
    if not isinstance(unit_id, str):
        return None
    unit_pk = ensure_unit_id(unit_id.strip())
    if not unit_pk or not strip_prefix(unit_pk):
        return None
    return unit_pk


def _normalize_non_empty_account_and_grant(caller_account_id: Any) -> tuple[str, str] | None:
    if not isinstance(caller_account_id, str):
        return None
    cleaned = caller_account_id.strip()
    db_account_id = ensure_account_id(cleaned)
    grant_sk = unit_grant_sk(cleaned)
    if not db_account_id or not strip_prefix(db_account_id) or not grant_sk:
        return None
    return db_account_id, grant_sk


def _load_verified_unit_pair(unit_pk: str, grant_sk: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    # Always verify against the base table so revoked grants cannot pass via GSI lag.
    grant = tables.units.get_item(Key={"pk": unit_pk, "sk": grant_sk}, ConsistentRead=True).get("Item")
    if not isinstance(grant, dict) or grant.get("role") != UNIT_ADMIN_ROLE:
        return None
    metadata = tables.units.get_item(Key={"pk": unit_pk, "sk": "METADATA"}, ConsistentRead=True).get("Item")
    if not isinstance(metadata, dict):
        return None
    return dict(metadata), dict(grant)


def verify_unit_admin(caller_account_id: str, unit_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    unit_pk = _normalize_non_empty_unit_pk(unit_id)
    account_pair = _normalize_non_empty_account_and_grant(caller_account_id)
    if unit_pk is None or account_pair is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    _, grant_sk = account_pair
    pair = _load_verified_unit_pair(unit_pk, grant_sk)
    if pair is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    return pair


def _extract_candidate_unit_pks(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    seen: set[str] = set()
    candidates: list[str] = []
    for row in rows:
        unit_pk = _normalize_non_empty_unit_pk(row.get("unitId"))
        if unit_pk is not None and unit_pk not in seen:
            seen.add(unit_pk)
            candidates.append(unit_pk)
    return candidates


def _batch_load_verified_units(
    candidate_pks: Sequence[str],
    grant_sk: str,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    keys = [key for pk in candidate_pks for key in ({"pk": pk, "sk": grant_sk}, {"pk": pk, "sk": "METADATA"})]
    grants: dict[str, dict[str, Any]] = {}
    metas: dict[str, dict[str, Any]] = {}

    def _on_item(item: dict[str, Any]) -> None:
        pk = str(item.get("pk", ""))
        sk = item.get("sk")
        if sk == grant_sk and item.get("role") == UNIT_ADMIN_ROLE:
            grants[pk] = dict(item)
        elif sk == "METADATA":
            metas[pk] = dict(item)

    batch_get_chunked(tables.units.table_name, keys, _on_item, consistent_read=True)
    return [(metas[pk], grants[pk]) for pk in candidate_pks if pk in grants and pk in metas]


def list_caller_unit_grants(caller_account_id: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    account_pair = _normalize_non_empty_account_and_grant(caller_account_id)
    if account_pair is None:
        return []
    db_account_id, grant_sk = account_pair
    rows = query_all_items(
        tables.units,
        {
            "IndexName": "accountId-unitId-index",
            "KeyConditionExpression": Key("accountId").eq(db_account_id),
        },
    )
    candidate_pks = _extract_candidate_unit_pks(rows)
    if not candidate_pks:
        return []
    verified = _batch_load_verified_units(candidate_pks, grant_sk)
    verified.sort(key=lambda item: (str(item[0].get("displayName", "")).casefold(), str(item[0].get("unitId", ""))))
    return verified


def _unit_id_from_metadata(uc_id: str) -> str | None:
    item = tables.units.get_item(Key={"pk": uc_id, "sk": "METADATA"}, ConsistentRead=True).get("Item")
    if not item or not item.get("unitId"):
        return None
    return str(item["unitId"])


def _get_campaign_join_guard(db_campaign_id: str) -> dict[str, Any] | None:
    item = tables.units.get_item(
        Key={"pk": f"CAMPAIGN_JOIN#{db_campaign_id}", "sk": "GUARD"},
        ConsistentRead=True,
    ).get("Item")
    return dict(item) if isinstance(item, Mapping) else None


def has_active_campaign_join_guard(db_campaign_id: str) -> bool:
    guard = _get_campaign_join_guard(db_campaign_id)
    return bool(guard and guard.get("activeUnitCampaignId"))


def resolve_active_unit_origin(db_campaign_id: str, campaign: Mapping[str, Any]) -> dict[str, Any]:
    guard = _get_campaign_join_guard(db_campaign_id)
    if not guard or not guard.get("activeUnitCampaignId"):
        return {}
    uc_id = cast(str, ensure_unit_campaign_id(str(guard["activeUnitCampaignId"])))
    raw_unit_id = guard.get("unitId") or _unit_id_from_metadata(uc_id) or campaign.get("unitId")
    unit_id = ensure_unit_id(str(raw_unit_id)) if raw_unit_id else None
    return {"unitId": unit_id, "unitCampaignId": uc_id}
