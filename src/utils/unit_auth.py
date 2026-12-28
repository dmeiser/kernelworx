"""Unit-admin authorization reads and the account-deletion grant sweep.

The units table stores one METADATA row per unit (``pk=UNIT#<unitId>``,
``sk=METADATA``) and one GRANT row per account-with-access
(``pk=UNIT#<unitId>``, ``sk=GRANT#<accountId>``). The ``accountId-unitId-index``
GSI carries ``accountId``/``unitId`` on every row it indexes, and the
``profileId-unitCampaignId-index`` GSI lists a profile's unit campaigns.

Every read here is strongly consistent: authorization must never ride an
eventually-consistent replica, and the deletion preflight must see
acknowledged state before it decides whether an account may leave.

The sweep is check-then-write, all-or-nothing per chunk: it reads the
admin count of EVERY granted unit first and refuses with CONFLICT before
mutating anything when the account is a sole Unit Admin; only then does
one transaction per chunk (TransactWriteItems caps a batch at 100
operations; one unit costs a grant delete plus a metadata update, so a
chunk holds 50 units) delete the grants and decrement the metadata
counters together.
"""

from datetime import datetime, timezone
from typing import Any

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from utils.dynamodb import tables
    from utils.errors import AppError, ErrorCode
    from utils.ids import ensure_account_id, ensure_profile_id
    from utils.pagination import query_all_items
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.dynamodb import tables
    from ..utils.errors import AppError, ErrorCode
    from ..utils.ids import ensure_account_id, ensure_profile_id
    from ..utils.pagination import query_all_items

# Handle both Lambda (absolute) and unit test (relative) imports for the
# shared transactional write unit (sibling package under src/).
try:  # pragma: no cover
    from storage.uow import TransactUnitOfWork
except ModuleNotFoundError:  # pragma: no cover
    from ..storage.uow import TransactUnitOfWork

_GRANT_SK_PREFIX = "GRANT#"
_METADATA_SK = "METADATA"

# TransactWriteItems carries at most 100 operations; a unit costs a grant
# delete plus a metadata update, so one chunk holds 50 units.
_REVOCATION_CHUNK_SIZE = 50

_GRANT_DELETE_CONDITION = "attribute_exists(pk)"
_METADATA_UPDATE_EXPRESSION = "SET adminCount = adminCount - :one, #v = #v + :one"
_METADATA_UPDATE_CONDITION = "adminCount > :one"

_SOLE_ADMIN_MESSAGE = "Cannot delete account while you are the sole Unit Admin of a Unit. Add another Unit Admin first."

# The unit-campaign ledger's row-key vocabulary for one Scout's shift signups
# (SHOULD-5): the commitments live under ``SCOUT_COMMIT#<profileId>`` with
# ``COMMIT#`` sort keys, and each references the Show & Sell event row under
# the Unit Campaign's own ``UC#...`` ledger partition.
_SCOUT_COMMIT_PK_PREFIX = "SCOUT_COMMIT#"
_COMMIT_SK_PREFIX = "COMMIT#"
_EVENT_SK_PREFIX = "EVENT#"
_UC_LEDGER_PREFIX = "UC#"
_ACTIVE_SIGNUP_STATUS = "ACTIVE"
_LOCKED_EVENT_STATUSES = ("CANCELLED", "FINALIZED")
_ACTIVE_SIGNUPS_MESSAGE = (
    "Cannot remove membership while this Scout has active Show & Sell shift "
    "signups in this Unit Campaign. Cancel their upcoming shifts first."
)


def _resolve_units_table(units_table: Any) -> Any:
    """The injected table, or the shared accessor's units table."""
    return units_table if units_table is not None else tables.units


def _require_unit_id(unit_id: str) -> str:
    """Return the stripped unit id; blank is refused."""
    cleaned = unit_id.strip()
    if not cleaned:
        raise AppError(ErrorCode.INVALID_INPUT, "Unit id must not be blank")
    return cleaned


def _require_account_id(account_id: str) -> str:
    """Return the ACCOUNT#-prefixed account id; blank is refused."""
    db_account_id = ensure_account_id(account_id) or ""
    if not db_account_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Account id must not be blank")
    return db_account_id


def _require_profile_id(profile_id: str) -> str:
    """Return the PROFILE#-prefixed profile id; blank is refused."""
    db_profile_id = ensure_profile_id(profile_id) or ""
    if not db_profile_id:
        raise AppError(ErrorCode.INVALID_INPUT, "Profile id must not be blank")
    return db_profile_id


def _require_item(table: Any, unit_id: str, sort_key: str) -> dict[str, Any]:
    """Strongly consistent base-table read; a missing row is NOT_FOUND."""
    response: dict[str, Any] = table.get_item(
        Key={"pk": f"UNIT#{unit_id}", "sk": sort_key},
        ConsistentRead=True,
    )
    item: dict[str, Any] | None = response.get("Item")
    if item is None:
        raise AppError(ErrorCode.NOT_FOUND, "Unit not found")
    return item


def require_unit_admin(unit_id: str, caller_account_id: str, *, units_table: Any = None) -> dict[str, Any]:
    """Authorize one caller against one unit and return its metadata row.

    The caller must hold a GRANT row for the unit -- the grant's existence
    is the membership proof, checked with a strongly consistent read so a
    just-revoked grant can never authorize -- and the unit must carry its
    METADATA row. Either row missing is NOT_FOUND ("Unit not found"), for
    every caller: there is no global-admin bypass here. The unit id is
    stripped and the caller id normalized with ``ensure_account_id``, so the
    raw Cognito sub and the ``ACCOUNT#``-prefixed spelling both resolve.
    """
    table = _resolve_units_table(units_table)
    clean_unit_id = _require_unit_id(unit_id)
    db_caller_id = _require_account_id(caller_account_id)
    _require_item(table, clean_unit_id, f"{_GRANT_SK_PREFIX}{db_caller_id}")
    return _require_item(table, clean_unit_id, _METADATA_SK)


def _granted_unit_ids(grants: list[dict[str, Any]]) -> list[str]:
    """The unit ids of the index rows that are grants (sk starts with GRANT#)."""
    return [str(item["unitId"]) for item in grants if str(item.get("sk", "")).startswith(_GRANT_SK_PREFIX)]


def _read_unit_metadata(table: Any, unit_id: str) -> dict[str, Any]:
    """Strongly consistent METADATA read for one unit; missing counts as empty.

    A grant whose METADATA row is gone is unverifiable: the caller reads it
    as zero admins, which the sole-admin check refuses -- an orphaned grant
    must block the deletion, never pass it.
    """
    response: dict[str, Any] = table.get_item(
        Key={"pk": f"UNIT#{unit_id}", "sk": _METADATA_SK},
        ConsistentRead=True,
    )
    item: dict[str, Any] | None = response.get("Item")
    return item if item is not None else {}


def _assert_not_sole_admin(table: Any, unit_ids: list[str]) -> None:
    """Strongly consistent read of every granted unit's metadata before any write.

    Any unit whose ``adminCount`` is at most 1 refuses the whole sweep with
    CONFLICT -- the account may not leave while it is a sole Unit Admin --
    and nothing has been mutated at that point.
    """
    for unit_id in unit_ids:
        meta = _read_unit_metadata(table, unit_id)
        if int(meta.get("adminCount", 0)) <= 1:
            raise AppError(ErrorCode.CONFLICT, _SOLE_ADMIN_MESSAGE)


def _queue_grant_removal(unit: TransactUnitOfWork, table_name: str, unit_id: str, db_account_id: str) -> None:
    """Queue one unit's grant delete and its metadata counter decrement together."""
    pk = f"UNIT#{unit_id}"
    unit.delete(
        table_name,
        {"pk": pk, "sk": f"{_GRANT_SK_PREFIX}{db_account_id}"},
        condition=_GRANT_DELETE_CONDITION,
    )
    unit.update(
        table_name,
        {"pk": pk, "sk": _METADATA_SK},
        _METADATA_UPDATE_EXPRESSION,
        condition=_METADATA_UPDATE_CONDITION,
        expr_names={"#v": "version"},
        expr_values={":one": 1},
    )


def _revoke_grants(table_name: str, unit_ids: list[str], db_account_id: str, client: Any) -> None:
    """One transaction per chunk of units; each chunk is all-or-nothing."""
    for start in range(0, len(unit_ids), _REVOCATION_CHUNK_SIZE):
        chunk = unit_ids[start : start + _REVOCATION_CHUNK_SIZE]
        unit = TransactUnitOfWork()
        for unit_id in chunk:
            _queue_grant_removal(unit, table_name, unit_id, db_account_id)
        unit.commit(client=client)


def _verified_grant_unit_ids(table: Any, db_account_id: str) -> list[str]:
    """The account's granted unit ids whose GRANT rows still exist on the base table.

    The ``accountId-unitId-index`` GSI is eventually consistent and can keep
    projecting a grant that was just revoked, so every candidate grant row is
    re-read strongly against the base table and only the grants that still
    exist count. A retry after a partial sweep therefore treats an absent
    grant as gone instead of failing or double-revoking it.
    """
    grants = query_all_items(
        table,
        {
            "IndexName": "accountId-unitId-index",
            "KeyConditionExpression": "accountId = :accountId",
            "ExpressionAttributeValues": {":accountId": db_account_id},
        },
    )
    verified: list[str] = []
    for unit_id in _granted_unit_ids(grants):
        response: dict[str, Any] = table.get_item(
            Key={"pk": f"UNIT#{unit_id}", "sk": f"{_GRANT_SK_PREFIX}{db_account_id}"},
            ConsistentRead=True,
        )
        if response.get("Item") is not None:
            verified.append(unit_id)
    return verified


def assert_not_sole_unit_admin(account_id: str, *, units_table: Any = None) -> list[str]:
    """Read-only sole-Unit-Admin preflight; returns the account's verified grants.

    Queries ``accountId-unitId-index`` for the account's rows, keeps the grant
    rows whose GRANT still exists on the base table (strongly consistent --
    a just-revoked grant the GSI still projects is treated as gone), and
    refuses with CONFLICT when any verified unit is at ``adminCount`` <= 1.
    Nothing is revoked: the caller decides what the verified set means (the
    deletion sweep revokes it). An account with no surviving grants returns an
    empty list -- a no-op, never a failure.
    """
    table = _resolve_units_table(units_table)
    db_account_id = _require_account_id(account_id)
    verified_unit_ids = _verified_grant_unit_ids(table, db_account_id)
    if not verified_unit_ids:
        return []
    _assert_not_sole_admin(table, verified_unit_ids)
    return verified_unit_ids


def preflight_and_revoke_unit_grants(account_id: str, *, units_table: Any = None, client: Any = None) -> int:
    """Sweep one account's unit grants ahead of account deletion.

    Queries the account's rows on ``accountId-unitId-index`` (paginated),
    keeps the grant rows whose GRANT still exists on the base table (the GSI
    is eventually consistent and can project a just-revoked grant; the strong
    base-table re-read is the membership proof), and strongly consistent-reads
    the METADATA of every verified grant BEFORE mutating anything: any unit at
    ``adminCount`` <= 1 refuses the whole sweep with CONFLICT (the account is
    a sole Unit Admin and may not leave). Otherwise one transaction per chunk
    of 50 units deletes each ``GRANT#<accountId>`` row (conditioned on the row
    existing) and decrements each METADATA ``adminCount``/bumps ``version``
    (conditioned on ``adminCount > 1``), so a concurrent admin change cancels
    the batch as CONFLICT instead of half-applying. Returns the number of
    grants revoked; an account with no index rows -- or none whose grant still
    exists -- returns 0 without touching the table.
    """
    table = _resolve_units_table(units_table)
    db_account_id = _require_account_id(account_id)
    unit_ids = _verified_grant_unit_ids(table, db_account_id)
    if not unit_ids:
        return 0
    _assert_not_sole_admin(table, unit_ids)
    _revoke_grants(table.table_name, unit_ids, db_account_id, client)
    return len(unit_ids)


def has_active_unit_campaign_membership(profile_id: str, *, units_table: Any = None) -> bool:
    """True when any of the profile's unit campaigns is ACTIVE.

    Normalizes the profile id with ``ensure_profile_id``, pages through the
    ``profileId-unitCampaignId-index`` GSI, and reports True on the first
    row whose ``status`` is ``ACTIVE`` -- an empty result, or rows with any
    other status (or no status), is False.
    """
    table = _resolve_units_table(units_table)
    db_profile_id = _require_profile_id(profile_id)
    campaigns = query_all_items(
        table,
        {
            "IndexName": "profileId-unitCampaignId-index",
            "KeyConditionExpression": "profileId = :profileId",
            "ExpressionAttributeValues": {":profileId": db_profile_id},
        },
    )
    return any(item.get("status") == "ACTIVE" for item in campaigns)


def _resolve_ledger_table(ledger_table: Any) -> Any:
    """The injected ledger table, or the shared accessor's unit-campaign ledger."""
    return ledger_table if ledger_table is not None else tables.unit_campaign_ledger


def _unit_campaign_ledger_pk(unit_campaign_id: str) -> str:
    """The UC#-prefixed ledger partition key of one unit campaign id."""
    cleaned = unit_campaign_id.strip()
    if not cleaned.startswith(_UC_LEDGER_PREFIX):
        return f"{_UC_LEDGER_PREFIX}{cleaned}"
    return cleaned


def _is_live_signup(row: dict[str, Any], now_iso: str) -> bool:
    """True when an ACTIVE commitment row's shift has not ended yet."""
    return row.get("status") == _ACTIVE_SIGNUP_STATUS and str(row.get("endAt", "")) > now_iso


def _live_signup_event_ids(rows: list[dict[str, Any]], now_iso: str) -> list[str]:
    """The distinct event ids of the Scout's commitments whose shift is still live."""
    event_ids = {str(row.get("showAndSellId", "")) for row in rows if _is_live_signup(row, now_iso)}
    return sorted(event_id for event_id in event_ids if event_id)


def _assert_event_shift_open(table: Any, uc_pk: str, event_id: str) -> None:
    """Refuse while the signup's event row is neither CANCELLED nor FINALIZED.

    A missing event row under this Unit Campaign's partition means the signup
    belongs to another campaign (or the event is gone), so it cannot block;
    a stored row that is still SCHEDULED or ACTIVE means the Scout has a shift
    to cancel first.
    """
    response: dict[str, Any] = table.get_item(
        Key={"pk": uc_pk, "sk": f"{_EVENT_SK_PREFIX}{event_id}"},
        ConsistentRead=True,
    )
    item: dict[str, Any] | None = response.get("Item")
    if item is not None and item.get("status") not in _LOCKED_EVENT_STATUSES:
        raise AppError(ErrorCode.CONFLICT, _ACTIVE_SIGNUPS_MESSAGE)


def assert_no_active_unit_campaign_signups(unit_campaign_id: str, profile_id: str, *, ledger_table: Any = None) -> None:
    """Refuse a membership removal while the Scout holds a live shift signup.

    Queries the ledger's ``SCOUT_COMMIT#<profileId>`` partition (strongly
    consistent) for the Scout's ACTIVE commitment rows whose shift has not
    ended yet, then reads each referenced ``EVENT#`` row under this Unit
    Campaign's own ``UC#...`` ledger partition: a row that exists and is
    neither CANCELLED nor FINALIZED means the Scout still has a Show & Sell
    shift to cancel, and the removal refuses with CONFLICT. Commitments to
    other campaigns (no event row here), ended shifts, and cancelled or
    finalized events never block.
    """
    table = _resolve_ledger_table(ledger_table)
    db_profile_id = _require_profile_id(profile_id)
    rows = query_all_items(
        table,
        {
            "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
            "ExpressionAttributeValues": {
                ":pk": f"{_SCOUT_COMMIT_PK_PREFIX}{db_profile_id}",
                ":prefix": _COMMIT_SK_PREFIX,
            },
            "ConsistentRead": True,
        },
    )
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    uc_pk = _unit_campaign_ledger_pk(unit_campaign_id)
    for event_id in _live_signup_event_ids(rows, now_iso):
        _assert_event_shift_open(table, uc_pk, event_id)
