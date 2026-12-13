"""Stage 6 standing-fixture canary: compare the fixture without blaming concurrent lane Units.

Security lanes on shared dev create and delete their own temporary Units under the shared fixture
accounts, and another Stage 6 lane may be doing the same at the same moment. A temporary Unit's
appearance or removal (with its own campaigns and positions) is lane lifecycle, not a disturbance of
the standing fixture. The comparison is keyed by ``unitId``: only descendants of the exact temporary
Unit ids that appeared or vanished are exempted. A standing Unit that loses its only campaign while
an unrelated temporary Unit also churns is therefore still a disturbance - counting churn can never
mask campaign loss.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

TEMPORARY_UNIT = re.compile(r"Stage \d+ security w\d+sec-[0-9]+-[0-9a-f]+")


def _as_list(census: Mapping[str, Any], key: str) -> list[str]:
    value = census.get(key)
    return [str(v) for v in value] if isinstance(value, list) else []


def _as_ids(census: Mapping[str, Any]) -> dict[str, str]:
    value = census.get("alexUnitIds")
    if not isinstance(value, Mapping):
        return {}
    return {str(k): str(v) for k, v in value.items()}


def _name_keyed_differences(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """Legacy (pre-``alexUnitIds``) records: compare standing names and their campaign owners."""
    problems: list[str] = []
    if _as_list(before, "morganProfiles") != _as_list(after, "morganProfiles"):
        problems.append("the standing Scout profile census moved")
    b_units, a_units = set(_as_list(before, "alexUnits")), set(_as_list(after, "alexUnits"))
    removed = {u for u in (b_units - a_units) if TEMPORARY_UNIT.match(u)}
    added = {u for u in (a_units - b_units) if TEMPORARY_UNIT.match(u)}
    for unit in sorted((b_units ^ a_units) - removed - added):
        problems.append(f"standing Unit {unit!r} appeared or disappeared")
    b_camp, a_camp = set(_as_list(before, "alexCampaigns")), set(_as_list(after, "alexCampaigns"))
    removed_units_of_camp = {_campaign_owner(e) for e in (b_camp - a_camp)}
    added_units_of_camp = {_campaign_owner(e) for e in (a_camp - b_camp)}
    b_owner_ids = {_campaign_owner(e) for e in b_camp}
    a_owner_ids = {_campaign_owner(e) for e in a_camp}
    if (
        len(removed_units_of_camp) > len(removed)
        or removed_units_of_camp - (b_owner_ids - a_owner_ids)
        or len(added_units_of_camp) > len(added)
        or added_units_of_camp - (a_owner_ids - b_owner_ids)
    ):
        problems.append("a standing Unit's campaign rows moved")
    b_pos, a_pos = set(_as_list(before, "alexPositions")), set(_as_list(after, "alexPositions"))
    b_camp_ids = {_campaign_id(e) for e in b_camp}
    a_camp_ids = {_campaign_id(e) for e in a_camp}
    if (
        not {_position_campaign(e) for e in (b_pos - a_pos)} <= (b_camp_ids - a_camp_ids)
        or not {_position_campaign(e) for e in (a_pos - b_pos)} <= (a_camp_ids - b_camp_ids)
    ):
        problems.append("a standing campaign's inventory positions moved")
    return problems


def census_differences(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> list[str]:
    """Return why two security-lane censuses disturbed the standing fixture (empty when unchanged).

    Snapshots are keyed by ``unitId`` (``alexUnitIds`` carries the id -> display-name map). Only
    descendants of the exact temporary-Unit ids that appeared or vanished between the two
    snapshots are exempted; a campaign or position that moved inside a Unit present in both
    snapshots is a disturbance, however much unrelated temporary churn also happened.
    """
    if not isinstance(before, Mapping) or not isinstance(after, Mapping) or not before or not after:
        return ["the canary before/after census is missing"]
    if "alexUnits" not in before and "alexUnits" not in after:
        return [] if before == after else ["the canary census moved"]
    b_ids, a_ids = _as_ids(before), _as_ids(after)
    problems: list[str] = []
    if _as_list(before, "morganProfiles") != _as_list(after, "morganProfiles"):
        problems.append("the standing Scout profile census moved")
    if not b_ids or not a_ids:
        return problems + _name_keyed_differences(before, after)
    removed_temp = {uid for uid, name in b_ids.items() if uid not in a_ids and TEMPORARY_UNIT.match(name)}
    added_temp = {uid for uid, name in a_ids.items() if uid not in b_ids and TEMPORARY_UNIT.match(name)}
    for uid in sorted(b_ids.keys() - a_ids.keys()):
        if uid not in removed_temp:
            problems.append(f"standing Unit {b_ids[uid]!r} ('{uid}') disappeared")
    for uid in sorted(a_ids.keys() - b_ids.keys()):
        if uid not in added_temp:
            problems.append(f"standing Unit {a_ids[uid]!r} ('{uid}') appeared")
    for uid in sorted(b_ids.keys() & a_ids.keys()):
        if b_ids[uid] != a_ids[uid]:
            problems.append(f"standing Unit '{uid}' was renamed {b_ids[uid]!r} -> {a_ids[uid]!r}")
    b_camp = {e for e in _as_list(before, "alexCampaigns") if _campaign_owner(e) not in removed_temp}
    a_camp = {e for e in _as_list(after, "alexCampaigns") if _campaign_owner(e) not in added_temp}
    if b_camp != a_camp:
        problems.append("a standing Unit's campaign rows moved")
    b_camp_ids = {_campaign_id(e) for e in _as_list(before, "alexCampaigns")}
    a_camp_ids = {_campaign_id(e) for e in _as_list(after, "alexCampaigns")}
    removed_camp_ids = b_camp_ids - a_camp_ids
    added_camp_ids = a_camp_ids - b_camp_ids
    b_pos = set(_as_list(before, "alexPositions"))
    a_pos = set(_as_list(after, "alexPositions"))
    if (
        {_position_campaign(e) for e in (b_pos - a_pos)} - removed_camp_ids
        or {_position_campaign(e) for e in (a_pos - b_pos)} - added_camp_ids
    ):
        problems.append("a standing campaign's inventory positions moved")
    return problems


def _campaign_owner(entry: str) -> str:
    return entry.split("/", 1)[0]


def _campaign_id(entry: str) -> str:
    parts = entry.split("/", 2)
    if len(parts) < 2:
        return entry
    return parts[1].split(":", 1)[0]


def _position_campaign(entry: str) -> str:
    return entry.split("/", 1)[0]
