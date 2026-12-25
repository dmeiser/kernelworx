"""Test-only Unit cascade for lane cleanup (WORK-193 §9.2.2).

A lane's fixture Unit is created through the product's ``createUnit`` by a
fixture identity, and the product carries no ``deleteUnit`` mutation: the only
supported way to remove access is ``revokeUnitAccessGrant``, and that refuses a
Unit's last grant with ``CONFLICT`` ("This is the last Unit Admin; grant another
Unit Admin before revoking one.", ``src/handlers/unit_operations.py``). A lane
therefore cannot clean up its own fixture Unit through the product API — the
creator's grant cannot be revoked, and leaving it behind orphans the Unit.

This module is the test-only answer: ``cascade_fixture_unit`` deletes a fixture
Unit's ``METADATA`` row and every ``GRANT#`` row under it together, in one
transaction, so the Unit and its grants disappear atomically — a failed
transaction leaves the Unit intact with its grants rather than half-deleted.

Three rules the mechanism keeps, because breaking any of them is a defect this
stage exists to prevent:

1. **No production mutation.** Nothing here is exposed to the product: no SDL
   change, no resolver, no handler. The cascade is test code that removes rows
   the lane's own fixture created, row-level the same way the sanctioned sweep
   removes them — the product's API surface is untouched.
2. **Final-grant protection is not weakened.** The product's guard lives on its
   revocation path and stays exactly there: ``revokeUnitAccessGrant`` still
   CONFLICTs on a Unit's last grant. The cascade never calls it and never
   changes it; deleting a Unit and all of its grants together is safe *because*
   the Unit itself is going away — the invariant protects live Units, and a
   cascaded Unit is not one.
3. **Fixture Units only.** The target's ``createdByAccountId`` must name one of
   the run's fixture identities; a Unit the cascade cannot attribute to a
   fixture identity is refused with ``CleanupBlocked`` and nothing is deleted.
   A partial cascade is never offered: rows that exceed one transaction's write
   budget are refused for the same reason — a split would leave a Unit without
   its metadata, or grants without their Unit.

Idempotent by construction: a cascade over an already-absent Unit reports
absence and deletes nothing, so a retried lane cleanup reads the same as a
first one.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from botocore.exceptions import ClientError

from src.utils import unit_auth, unit_deletion, unit_models
from src.utils.dynamodb import get_dynamodb_client, tables
from src.utils.dynamodb_errors import cancellation_codes
from src.utils.errors import AppError
from src.utils.mutations import WritePlan, wire_key
from tests.e2e.utils import show_sell_inventory_support as stage2

__all__ = [
    "STATUS_ABSENT",
    "STATUS_DELETED",
    "UnitCascadeError",
    "UnitCascadeOutcome",
    "cascade_action",
    "cascade_fixture_unit",
]

STATUS_DELETED = "deleted"
STATUS_ABSENT = "absent"


class UnitCascadeError(RuntimeError): ...


@dataclass(frozen=True)
class UnitCascadeOutcome:
    """What one cascade did: the Unit's id, its status, and the rows it removed."""

    unit_id: str
    status: str
    deleted: tuple[str, ...]
    note: str


def _delete_item(key: Mapping[str, str]) -> dict[str, Any]:
    """Existence-conditioned delete — the shape grant rows take."""
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(dict(key)),
        "ConditionExpression": "attribute_exists(#pk) AND attribute_exists(#sk)",
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk"},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def _delete_metadata_item(key: Mapping[str, str], *, expected_version: int) -> dict[str, Any]:
    """Metadata delete pinned to the version the cascade read.

    Grant creation (invite redemption) and revocation bump ``version`` in the
    same transaction that writes or removes the grant row, so pinning the
    metadata condition to the read version makes any concurrent grant/revoke
    activity abort the whole cascade instead of half-deleting the Unit and
    orphaning a grant row added after the list — the same pin
    ``unit_deletion._decrement_admin_action`` uses.
    """
    return {
        "TableName": tables.units.table_name,
        "Key": wire_key(dict(key)),
        "ConditionExpression": "attribute_exists(#pk) AND attribute_exists(#sk) AND #version = :expectedVersion",
        "ExpressionAttributeNames": {"#pk": "pk", "#sk": "sk", "#version": "version"},
        "ExpressionAttributeValues": {":expectedVersion": {"N": str(expected_version)}},
        "ReturnValuesOnConditionCheckFailure": "ALL_OLD",
    }


def cascade_fixture_unit(unit_id: str, *, fixture_subs: Sequence[str]) -> UnitCascadeOutcome:
    """Delete a fixture Unit's metadata row and every grant row under it, together.

    The Unit must be attributable to a fixture identity (its ``createdByAccountId``
    names one of ``fixture_subs``); anything else is refused with
    ``CleanupBlocked`` and nothing is deleted. A Unit that is already absent is
    observed, not failed — the cascade is idempotent. Rows are removed in one
    transaction conditioned on each key still existing and, for the metadata
    row, on the version the cascade read, so a concurrent grant or revoke
    activity fails the whole cascade rather than leaving a half-deleted Unit
    or orphaning a grant row added after the list.
    """
    unit = unit_models.read_unit(unit_id)
    if unit is None:
        return UnitCascadeOutcome(
            unit_id=unit_id,
            status=STATUS_ABSENT,
            deleted=(),
            note=f"Unit {unit_id} was already absent; the cascade deleted nothing",
        )
    created_by = unit_deletion.bare_account_sub(str(unit.get("createdByAccountId") or ""))
    subs = {unit_deletion.bare_account_sub(sub) for sub in fixture_subs}
    if not created_by or created_by not in subs:
        raise stage2.CleanupBlocked(
            f"Unit {unit_id} carries no createdByAccountId naming a fixture identity; "
            "the cascade only removes fixture Units, never production ones"
        )
    grants = unit_auth.list_unit_grants(unit_id)
    plan = WritePlan()
    try:
        plan.add(
            "Delete",
            _delete_metadata_item(
                unit_models.unit_metadata_key(unit_id), expected_version=int(unit.get("version") or 1)
            ),
        )
        for grant in grants:
            plan.add("Delete", _delete_item({"pk": str(grant["pk"]), "sk": str(grant["sk"])}))
    except AppError as exc:
        raise stage2.CleanupBlocked(
            f"Unit {unit_id} with {len(grants)} grant row(s) exceeds the {plan.max_actions}-action "
            "write budget; a split cascade is never offered because a partial delete would leave "
            f"the Unit without its metadata: {exc}"
        ) from exc
    try:
        get_dynamodb_client().transact_write_items(TransactItems=cast(Any, plan.transact_items()))
    except Exception as exc:
        # transact_write_items reports a failed condition as a top-level
        # TransactionCanceledException with per-item CancellationReasons —
        # never as ConditionalCheckFailedException, which is the single-item
        # shape. Matching the wrong code would let every real condition
        # failure fall through to the generic message and lose the retry
        # guidance.
        code = ""
        cancelled: list[str] = []
        if isinstance(exc, ClientError):
            code = str(exc.response.get("Error", {}).get("Code") or "")
            if code == "TransactionCanceledException":
                cancelled = cancellation_codes(exc)
        if code == "TransactionCanceledException" and "ConditionalCheckFailed" in cancelled:
            raise UnitCascadeError(
                f"Unit {unit_id} or one of its {len(grants)} grant row(s) changed while the cascade "
                "was building; the transaction deleted nothing — retry the cascade"
            ) from exc
        if code == "TransactionCanceledException":
            raise UnitCascadeError(
                f"the Unit cascade for {unit_id} was canceled without a condition failure "
                f"(items: {cancelled}); the transaction deleted nothing"
            ) from exc
        raise UnitCascadeError(f"the Unit cascade for {unit_id} failed: {type(exc).__name__}: {exc}") from exc
    return UnitCascadeOutcome(
        unit_id=unit_id,
        status=STATUS_DELETED,
        deleted=("METADATA", *(str(grant["sk"]) for grant in grants)),
        note=f"deleted Unit {unit_id} metadata and {len(grants)} grant row(s) together in one transaction",
    )


def cascade_action(unit_id: str, *, fixture_subs: Sequence[str]) -> Callable[[], str]:
    """The §9.2.1 cleanup-step shape: returns the observed note, raises on refusal or failure."""

    def action() -> str:
        return cascade_fixture_unit(unit_id, fixture_subs=fixture_subs).note

    return action
