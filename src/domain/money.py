"""Pure integer-cent split and rounding rules for Show & Sell payouts.

This module is deliberately dependency-free: no boto3, no botocore, and no
AWS service clients -- only the Python standard library plus the shared
error vocabulary (``utils.errors``), reached through the repo's dual-import
fallback so the module resolves under both the Lambda zip layout (top-level
``utils`` package) and the unit-test layout (``src`` package).

Money stays integer cents end to end: the whole pool is floor-divided into
base shares (SS-SM-05/08/09), the remainder becomes ``unassignedCents``
that the admin hands out through an explicit rounding draft, and the final
scout credits are base shares plus rounding cents. Nothing in this module
touches the network or a database.
"""

from collections.abc import Collection
from typing import Any

# Handle both Lambda (absolute) and unit test (relative) imports.
try:  # pragma: no cover
    from utils.errors import AppError, ErrorCode
except ModuleNotFoundError:  # pragma: no cover
    from ..utils.errors import AppError, ErrorCode

# How a finalized event's whole pool is divided among the eligible scouts.
SPLIT_EQUAL = "EQUAL"
SPLIT_TIME_WORKED = "TIME_WORKED"

_SPLIT_METHODS = frozenset({SPLIT_EQUAL, SPLIT_TIME_WORKED})

# The signup status whose confirmed minutes count toward the split.
_ACTIVE_SIGNUP_STATUS = "ACTIVE"


def _require_pool_cents(value: Any) -> int:
    """Require a non-negative true int -- bool is NOT an int here -- and return it."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AppError(ErrorCode.INVALID_INPUT, "Whole pool cents must be a non-negative integer")
    return value


def _require_split_method(value: Any) -> str:
    """Require one of the two known split methods and return it."""
    if not isinstance(value, str) or value not in _SPLIT_METHODS:
        raise AppError(
            ErrorCode.INVALID_INPUT,
            f"Split method must be one of: {', '.join(sorted(_SPLIT_METHODS))}",
        )
    return value


def _merge_signup_minutes(merged: dict[tuple[Any, Any], dict[str, Any]], signup: dict[str, Any]) -> None:
    """Add one ACTIVE signup's minutes into the per-scout accumulator.

    A scout signed into several slots of the same campaign has their minutes
    summed; ``sellerName`` rides along from the first slot seen for the scout.
    """
    key = (signup.get("profileId"), signup.get("campaignId"))
    row = merged.get(key)
    if row is None:
        row = {
            "profileId": key[0],
            "campaignId": key[1],
            "sellerName": signup.get("sellerName"),
            "actualMinutes": 0,
        }
        merged[key] = row
    row["actualMinutes"] += signup.get("actualMinutes", 0)


def _positive_minutes_rows(merged: dict[tuple[Any, Any], dict[str, Any]]) -> list[dict[str, Any]]:
    """The merged scouts that actually worked: summed minutes above zero."""
    return [row for row in merged.values() if row["actualMinutes"] > 0]


def aggregate_eligible_scouts(signups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The eligible scouts for one split: ACTIVE signups with worked minutes.

    Non-ACTIVE signups are dropped, minutes are summed per
    ``(profileId, campaignId)`` across slots, scouts whose total
    ``actualMinutes`` is zero or less are dropped, and the rows come back
    sorted deterministically by ``profileId``.
    """
    merged: dict[tuple[Any, Any], dict[str, Any]] = {}
    for signup in signups:
        if signup.get("status") != _ACTIVE_SIGNUP_STATUS:
            continue
        _merge_signup_minutes(merged, signup)
    return sorted(_positive_minutes_rows(merged), key=lambda row: row["profileId"])


def _equal_share_rows(pool: int, scouts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The EQUAL split: every scout gets the floor division of the pool."""
    base = pool // len(scouts)
    return [{**scout, "baseShareCents": base} for scout in scouts]


def _time_worked_share_rows(pool: int, scouts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The TIME_WORKED split: each scout's worked minutes weigh their share."""
    total_minutes = sum(scout["actualMinutes"] for scout in scouts)
    return [{**scout, "baseShareCents": (pool * scout["actualMinutes"]) // total_minutes} for scout in scouts]


def _share_rows(split_method: str, pool: int, scouts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dispatch the split method to its base-share planner."""
    if split_method == SPLIT_EQUAL:
        return _equal_share_rows(pool, scouts)
    return _time_worked_share_rows(pool, scouts)


def _assigned_total(rows: list[dict[str, Any]]) -> int:
    """The cents already handed out as base shares."""
    return sum(row["baseShareCents"] for row in rows)


def compute_base_shares(
    whole_pool_cents: int, split_method: str, eligible_scouts: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int]:
    """The base shares and leftover cents of one split (SS-SM-05/08/09).

    The pool is floor-divided among the eligible scouts and the leftover
    cents become ``unassigned_cents`` for the rounding draft to hand out.
    With no eligible scouts there are no shares at all: the whole pool stays
    unassigned (a zero pool stays zero).
    """
    pool = _require_pool_cents(whole_pool_cents)
    _require_split_method(split_method)
    if not eligible_scouts:
        return [], pool if pool > 0 else 0
    rows = _share_rows(split_method, pool, eligible_scouts)
    return rows, pool - _assigned_total(rows)


def _require_text(value: Any, field: str) -> str:
    """Require non-blank text and return it trimmed."""
    if not isinstance(value, str) or not value.strip():
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be non-blank text")
    return value.strip()


def _require_non_negative_cents(value: Any, field: str) -> int:
    """Require a non-negative true int -- bool is NOT an int here -- and return it."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AppError(ErrorCode.INVALID_INPUT, f"{field} must be a non-negative integer")
    return value


def _validate_rounding_item(item: Any, eligible_profile_ids: Collection[str]) -> tuple[str, int]:
    """Validate one rounding assignment against the eligible scouts."""
    if not isinstance(item, dict):
        raise AppError(ErrorCode.INVALID_INPUT, "Each rounding assignment must be an object")
    profile_id = _require_text(item.get("profileId"), "Rounding assignment profileId")
    if profile_id not in eligible_profile_ids:
        raise AppError(ErrorCode.INVALID_INPUT, f"Rounding assignment profile {profile_id} is not an eligible scout")
    return profile_id, _require_non_negative_cents(item.get("cents"), "Rounding assignment cents")


def _reject_duplicate_rounding_profiles(validated: list[tuple[str, int]]) -> None:
    """Refuse a draft that names the same scout twice."""
    seen: set[str] = set()
    for profile_id, _cents in validated:
        if profile_id in seen:
            raise AppError(ErrorCode.INVALID_INPUT, f"Rounding assignments contain duplicate profile: {profile_id}")
        seen.add(profile_id)


def _assignment_total(validated: list[tuple[str, int]]) -> int:
    """The cents the rounding draft hands out in total."""
    return sum(cents for _profile_id, cents in validated)


def _require_within_unassigned(total: int, unassigned_cents: int) -> None:
    """The draft may never hand out more cents than the split left over."""
    if total > unassigned_cents:
        raise AppError(ErrorCode.INVALID_INPUT, "Rounding assignments exceed unassigned cents")


def _require_complete_assignment(total: int, unassigned_cents: int, require_complete: bool) -> None:
    """A required-complete draft must cover every unassigned cent exactly."""
    if require_complete and total != unassigned_cents:
        raise AppError(
            ErrorCode.CONFLICT,
            f"{unassigned_cents - total} unassigned cent(s) remain; assign all rounding cents before finalizing",
        )


def _positive_assignment_map(validated: list[tuple[str, int]]) -> dict[str, int]:
    """The draft as a profile-to-cents map; zero-cent entries drop out."""
    return {profile_id: cents for profile_id, cents in validated if cents > 0}


def validate_rounding_assignments(
    raw_assignments: Any,
    eligible_profile_ids: Collection[str],
    unassigned_cents: int,
    *,
    require_complete: bool,
) -> dict[str, int]:
    """Validate the admin's rounding draft against the unassigned cents.

    Every assignment must name an eligible scout exactly once and carry a
    non-negative true int. Handing out more than ``unassigned_cents`` is
    INVALID_INPUT -- the draft is malformed. A draft that is merely
    incomplete is only refused when ``require_complete`` is set, and then as
    a CONFLICT: the request is well formed, the draft simply is not finished.
    """
    if not isinstance(raw_assignments, list):
        raise AppError(ErrorCode.INVALID_INPUT, "Rounding assignments must be a list")
    validated = [_validate_rounding_item(item, eligible_profile_ids) for item in raw_assignments]
    _reject_duplicate_rounding_profiles(validated)
    total = _assignment_total(validated)
    _require_within_unassigned(total, unassigned_cents)
    _require_complete_assignment(total, unassigned_cents, require_complete)
    return _positive_assignment_map(validated)


def _credit_row(row: dict[str, Any], rounding_map: dict[str, int] | None) -> dict[str, Any]:
    """One scout's credit row: base share plus rounding, summed to a total."""
    credit = dict(row)
    credit["roundingCents"] = (rounding_map or {}).get(row["profileId"], 0)
    credit["totalCreditCents"] = credit["baseShareCents"] + credit["roundingCents"]
    return credit


def build_scout_credits(
    whole_pool_cents: int,
    split_method: str,
    eligible_scouts: list[dict[str, Any]],
    rounding_map: dict[str, int] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """The final scout credit rows: base shares plus their rounding cents.

    ``rounding_map`` keys are profile ids; scouts the map does not name get
    zero rounding cents. The unassigned cents come back unchanged from the
    base-share computation -- credits never touch them, so a draft that left
    cents over still reports exactly how many remain.
    """
    rows, unassigned = compute_base_shares(whole_pool_cents, split_method, eligible_scouts)
    return [_credit_row(row, rounding_map) for row in rows], unassigned
