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


def _legacy_strict_differences(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """A snapshot without ``alexUnitIds`` cannot tell a temporary Unit from a standing one.

    Identity is the only thing that separates another lane's temporary Unit lifecycle from a
    standing Unit losing a campaign, so a pre-identity snapshot gets no exemption at all: every
    difference is a disturbance. A record that wants churn tolerated must carry the id maps.
    """
    problems: list[str] = []
    if _as_list(before, "morganProfiles") != _as_list(after, "morganProfiles"):
        problems.append("the standing Scout profile census moved")
    for key, label in (
        ("alexUnits", "a Unit appeared or disappeared"),
        ("alexCampaigns", "a campaign row moved"),
        ("alexPositions", "an inventory position moved"),
    ):
        if set(_as_list(before, key)) != set(_as_list(after, key)):
            problems.append(f"{label} in a census without unitId keying ({key})")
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
    if not b_ids or not a_ids:
        return _legacy_strict_differences(before, after)
    problems: list[str] = []
    if _as_list(before, "morganProfiles") != _as_list(after, "morganProfiles"):
        problems.append("the standing Scout profile census moved")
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
