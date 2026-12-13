"""Stage 6 standing-fixture canary: compare the fixture without blaming concurrent lane Units.

Security lanes on shared dev create and delete their own temporary Units under the shared fixture
accounts, and another Stage 6 lane may be doing the same at the same moment. A temporary Unit's
appearance or removal (with its own campaigns and positions) is lane lifecycle, not a disturbance of
the standing fixture. Any change to the standing Scout profiles, a standing Unit's name, or a
campaign/position inside a Unit that exists in both censuses is disturbance.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

TEMPORARY_UNIT = re.compile(r"Stage \d+ security w\d+sec-[0-9]+-[0-9a-f]+")


def _as_list(census: Mapping[str, Any], key: str) -> list[str]:
    value = census.get(key)
    return [str(v) for v in value] if isinstance(value, list) else []


def census_differences(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> list[str]:
    """Return why two security-lane censuses disturbed the standing fixture (empty when unchanged)."""
    if not isinstance(before, Mapping) or not isinstance(after, Mapping) or not before or not after:
        return ["the canary before/after census is missing"]
    if "alexUnits" not in before and "alexUnits" not in after:
        return [] if before == after else ["the canary census moved"]
    problems: list[str] = []
    if _as_list(before, "morganProfiles") != _as_list(after, "morganProfiles"):
        problems.append("the standing Scout profile census moved")
    b_units, a_units = set(_as_list(before, "alexUnits")), set(_as_list(after, "alexUnits"))
    removed_units = {u for u in (b_units - a_units) if TEMPORARY_UNIT.match(u)}
    added_units = {u for u in (a_units - b_units) if TEMPORARY_UNIT.match(u)}
    for unit in sorted((b_units - a_units) - removed_units | ((a_units - b_units) - added_units)):
        problems.append(f"standing Unit {unit!r} appeared or disappeared")
    b_camp, a_camp = set(_as_list(before, "alexCampaigns")), set(_as_list(after, "alexCampaigns"))
    b_units_of_camp = {_campaign_owner(e) for e in b_camp}
    a_units_of_camp = {_campaign_owner(e) for e in a_camp}
    b_camp_ids = {_campaign_id(e) for e in b_camp}
    a_camp_ids = {_campaign_id(e) for e in a_camp}
    removed_camp_units = {_campaign_owner(e) for e in (b_camp - a_camp)}
    added_camp_units = {_campaign_owner(e) for e in (a_camp - b_camp)}
    if (
        len(removed_camp_units) > len(removed_units)
        or removed_camp_units - (b_units_of_camp - a_units_of_camp)
        or len(added_camp_units) > len(added_units)
        or added_camp_units - (a_units_of_camp - b_units_of_camp)
    ):
        problems.append("a standing Unit's campaign rows moved")
    b_pos, a_pos = set(_as_list(before, "alexPositions")), set(_as_list(after, "alexPositions"))
    removed_pos_camps = {_position_campaign(e) for e in (b_pos - a_pos)}
    added_pos_camps = {_position_campaign(e) for e in (a_pos - b_pos)}
    if not removed_pos_camps <= (b_camp_ids - a_camp_ids) or not added_pos_camps <= (a_camp_ids - b_camp_ids):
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
