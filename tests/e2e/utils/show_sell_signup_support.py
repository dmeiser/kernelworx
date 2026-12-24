from __future__ import annotations

import hashlib
import http.client
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from datetime import time as wall_clock_time
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from src.utils import mutations, show_and_sell_models
from tests.e2e.utils import show_sell_graphql
from tests.e2e.utils import show_sell_inventory_support as stage_two

__all__ = [
    "BUILDER_ONLY_STATE_FIXTURE_NOTE",
    "CALENDAR_DTO_FIELDS",
    "DATA_ID_PARTS",
    "DEV_SHOW_AND_SELLS_TABLE",
    "FOUR_BOX_QUANTITY",
    "ICS_CHECKS",
    "ICS_CAPTURE_CLOCKS",
    "ICS_CAPTURE_DTO",
    "ICS_CAPTURE_NAMES",
    "ICS_FOLD_OCTETS",
    "ICS_MAX_LINE_OCTETS",
    "MARKER_TTL_ATTRIBUTE",
    "MARKER_TTL_SECONDS",
    "MAX_SLOT_CAPACITY",
    "MAX_SLOTS_PER_EVENT",
    "MAX_WORK_LINES",
    "MIN_SLOT_CAPACITY",
    "MISSING_ENDPOINT_NOTE",
    "NEVER_EXPIRING_ROW_CLASSES",
    "PRODUCT_CATALOG_SIZE",
    "QA_FIXTURE_IDENTITY",
    "STAGE_THREE_BUILDER_ONLY_STATE_FIXTURES",
    "STAGE_THREE_CLEANUP_READS",
    "UNBOUND_KEY_MARKER",
    "STAGE_THREE_CONFLICT_PAIRS",
    "STAGE_THREE_DOCUMENTS",
    "STAGE_THREE_LANE_TOKEN_KINDS",
    "STAGE_THREE_MOVEMENT_TYPES",
    "STAGE_THREE_READS",
    "STAGE_THREE_REFUSALS",
    "STAGE_THREE_REFUSAL_ANSWERS",
    "STAGE_THREE_STOCK_COLUMNS",
    "STAGE_THREE_SUPPORT_DOCUMENTS",
    "STAGE_THREE_WRITES",
    "UNIT_TIMEZONE",
    "ScenarioClock",
    "StageThreeCleanupError",
    "assert_stage_three_cleanup_clean",
    "assigned_by_product",
    "bind_ids",
    "calendar_dto_violations",
    "calendar_invite_dto",
    "calendar_invite_uid",
    "cleanup_row",
    "conflict_row",
    "create_event_input",
    "denver_wall_clock",
    "fixture_sweep",
    "ics_physical_line_octets",
    "ics_property_value",
    "ics_uid",
    "lane_token",
    "missing_stage_three_endpoints",
    "refusal_violations",
    "show_and_sells_table",
    "stage_three_cleanup_canary",
    "run_cleanup_step",
    "sample_clock",
    "spring_forward_date",
    "stage_three_cleanup_plan",
    "stage_three_contract_violations",
    "stage_three_fixture",
    "stage_three_ledger_invariants",
    "stage_three_refusal",
    "stage_three_selection_violations",
    "stage_three_lane_tokens",
    "stage_three_sweep_tokens",
    "stage_three_write_steps",
    "CENSUS_STATEMENT",
    "NO_ORDER_NOTE",
    "STAGE_THREE_RESIDUE_READS",
    "STAGE_THREE_RESIDUE_SCOPES",
    "STAGE_THREE_RESIDUE_TABLES",
    "STAGE_THREE_CENSUS_DOCUMENTS",
    "derived_marker_address",
    "plan_row_address",
    "is_census_statement",
    "stage_three_residue_census",
    "stage_three_residue_probe",
    "unit_campaigns_table",
    "MARKER_TABLE_KEY",
    "MARKER_SCOPE_ARGUMENT",
    "WriteLedger",
    "SWEEP_TOKEN_ID_FIELDS",
    "stage_three_ttl_expectation",
    "stock_snapshot",
    "sweep_verdict",
    "ttl_gate_violations",
    "update_event_input",
    "cancel_event_input",
    "assign_inventory_input",
    "upsert_slot_input",
    "delete_slot_input",
    "signup_input",
    "cancel_signup_input",
    "confirm_work_input",
    "validate_dst_pair",
    "validate_ics",
    "STRICT_CLEANUP",
    "CLEANUP_BLOCKED",
    "CLEANUP_FAILED",
    "CLEANUP_OBSERVED",
    "CleanupBlocked",
    "StageTwoCleanupError",
    "assert_cleanup_clean",
    "cleanup_blocked",
    "cleanup_failures",
    "cleanup_problems",
]


STRICT_CLEANUP = stage_two.STRICT_CLEANUP
CLEANUP_OBSERVED = stage_two.CLEANUP_OBSERVED
CLEANUP_BLOCKED = stage_two.CLEANUP_BLOCKED
CLEANUP_FAILED = stage_two.CLEANUP_FAILED
CleanupBlocked = stage_two.CleanupBlocked
StageTwoCleanupError = stage_two.StageTwoCleanupError
assert_cleanup_clean = stage_two.assert_cleanup_clean
cleanup_blocked = stage_two.cleanup_blocked
cleanup_failures = stage_two.cleanup_failures
cleanup_problems = stage_two.cleanup_problems
cleanup_row = stage_two.cleanup_row
run_cleanup_step = stage_two.run_cleanup_step
fixture_sweep = stage_two.fixture_sweep
sweep_verdict = stage_two.sweep_verdict

STAGE_THREE_LANE_TOKEN_KINDS: tuple[str, ...] = (*stage_two.LANE_TOKEN_KINDS, "idem")


STAGE_THREE_WRITES: tuple[str, ...] = (
    "createShowAndSell",
    "updateShowAndSell",
    "cancelShowAndSell",
    "assignShowAndSellInventory",
    "upsertShowAndSellSlot",
    "deleteShowAndSellSlot",
    "signupScoutForShowAndSellSlot",
    "cancelShowAndSellSignup",
    "confirmShowAndSellWork",
)

STAGE_THREE_READS: tuple[str, ...] = (
    "showAndSell",
    "showAndSells",
    "unitCampaignOpportunities",
    "showAndSellOpportunity",
    "eventInventoryAllocations",
    "showAndSellSignups",
    "myScoutCommitments",
    "showAndSellSignupCalendarData",
)

MISSING_ENDPOINT_NOTE = (
    "the deployed build answers no Stage 3 endpoint, so §3.6.2 cannot run against this stack: it "
    "waits on the Stage 3 merge SHA's `Deploy Dev` run"
)

UNIT_TIMEZONE = "America/Denver"

MAX_SLOTS_PER_EVENT = show_and_sell_models.MAX_SLOTS_PER_EVENT
MIN_SLOT_CAPACITY = show_and_sell_models.MIN_SLOT_CAPACITY
MAX_SLOT_CAPACITY = show_and_sell_models.MAX_SLOT_CAPACITY
MAX_WORK_LINES = show_and_sell_models.MAX_WORK_LINES

STAGE_THREE_MOVEMENT_TYPES: tuple[str, ...] = ("EVENT_ASSIGN", "EVENT_MANUAL_REDUCE", "EVENT_RELEASE")

STAGE_THREE_STOCK_COLUMNS: tuple[str, ...] = (
    "kernelPhysicalQty",
    "soldInPossessionQty",
    "councilOnOrderQty",
    "withScoutQty",
)

MARKER_TTL_SECONDS = 7 * 24 * 60 * 60
MARKER_TTL_ATTRIBUTE = "expiresAtEpoch"

NEVER_EXPIRING_ROW_CLASSES: tuple[str, ...] = (
    "event",
    "slot",
    "signup",
    "commitment",
    "commitment-guard",
    "allocation",
)


DATA_ID_PARTS: tuple[str, ...] = ("RUN_ID", "SCENARIO_ID", "LANE_ID", "ATTEMPT_ID")

FOUR_BOX_QUANTITY = 4

PRODUCT_CATALOG_SIZE = 16

_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_RUN_EPOCH = re.compile(r"^(\d{9,11})-[0-9a-z]{4,}$")


def spring_forward_date(year: int) -> date:
    first = date(year, 3, 1)
    first_sunday = 1 + ((6 - first.weekday()) % 7)
    return date(year, 3, first_sunday + 7)


def denver_wall_clock(iso_utc: str) -> str:
    moment = datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(ZoneInfo(UNIT_TIMEZONE))
    return f"{moment:%Y-%m-%d %H:%M} {moment:%Z}"


_ISO_Z_INSTANT = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")


def validate_dst_pair(pair: Mapping[str, Any]) -> tuple[str, ...]:
    problems: list[str] = []
    zone = ZoneInfo(UNIT_TIMEZONE)

    def as_date(value: Any) -> date | None:
        try:
            return date.fromisoformat(str(value))
        except ValueError:
            return None

    def as_instant(value: Any) -> datetime | None:
        text = str(value or "")
        if not _ISO_Z_INSTANT.match(text):
            return None
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

    boundary = as_date(pair.get("boundary"))
    saturday_date = as_date(pair.get("saturdayDate"))
    monday_date = as_date(pair.get("mondayDate"))
    if boundary is None:
        problems.append(f"boundary: {pair.get('boundary')!r} is not an ISO date, so nothing can be straddled")
    if saturday_date is None or monday_date is None:
        problems.append(
            f"saturdayDate/mondayDate: {pair.get('saturdayDate')!r} / {pair.get('mondayDate')!r} are not ISO dates"
        )
    if boundary is not None:
        expected = spring_forward_date(boundary.year)
        if boundary != expected:
            problems.append(
                f"boundary: {boundary} is not the second Sunday in March {boundary.year} ({expected}), "
                "so the pair around it straddles no spring-forward"
            )
        if saturday_date is not None and saturday_date != boundary - timedelta(days=1):
            problems.append(f"saturdayDate: {saturday_date} is not the day before the boundary {boundary}")
        if monday_date is not None and monday_date != boundary + timedelta(days=1):
            problems.append(f"mondayDate: {monday_date} is not the day after the boundary {boundary}")

    saturday = as_instant(pair.get("saturdayStartAt"))
    monday = as_instant(pair.get("mondayStartAt"))
    if saturday is None:
        problems.append(f"saturdayStartAt: {pair.get('saturdayStartAt')!r} is not a UTC instant with an explicit Z")
    if monday is None:
        problems.append(f"mondayStartAt: {pair.get('mondayStartAt')!r} is not a UTC instant with an explicit Z")
    if saturday is not None and monday is not None:
        for label, moment, day in (("saturday", saturday, saturday_date), ("monday", monday, monday_date)):
            local = moment.astimezone(zone)
            if (local.hour, local.minute) != (9, 0):
                problems.append(f"{label}StartAt: {local:%H:%M} is not 09:00 on the Unit's wall clock")
            if day is not None and local.date() != day:
                problems.append(f"{label}StartAt: {local.date()} in {UNIT_TIMEZONE} is not the planned date {day}")
        for label, moment in (("saturday", saturday), ("monday", monday)):
            if moment.astimezone(timezone.utc) != moment:
                problems.append(f"{label}StartAt: not held in UTC")
        shift = monday.astimezone(zone).utcoffset() - saturday.astimezone(zone).utcoffset()
        if shift != timedelta(hours=1):
            problems.append(
                f"the two 09:00 wall clocks are {shift} apart in UTC offset, not the one hour a "
                "spring-forward has to move them"
            )
        elapsed = monday - saturday
        if elapsed != timedelta(hours=47):
            problems.append(
                f"the pair is {elapsed} apart, not the 47 hours between 09:00 on the Saturday before a "
                "spring-forward and 09:00 on the Monday after it"
            )
        if boundary is not None:
            boundary_start = datetime.combine(boundary, wall_clock_time(0, 0), timezone.utc)
            if not saturday < boundary_start < monday:
                problems.append(f"the boundary {boundary} does not fall between the two instants")
    return tuple(problems)


class ScenarioClock:
    def __init__(self, *, t0: datetime, run_id: str, scenario_id: str, lane_id: str, attempt_id: str) -> None:
        if t0.tzinfo is None:
            raise ValueError(
                "T0 must carry a timezone; a naive scenario time is a scenario pinned to the writer's clock"
            )
        parts = {"RUN_ID": run_id, "SCENARIO_ID": scenario_id, "LANE_ID": lane_id, "ATTEMPT_ID": attempt_id}
        for name, value in parts.items():
            if not value or value.strip() != value or any(character in value for character in " \t/"):
                raise ValueError(f"{name} must be a non-empty token with no whitespace, got {value!r}")
        self.t0 = t0.astimezone(timezone.utc)
        self.run_id = run_id
        self.scenario_id = scenario_id
        self.lane_id = lane_id
        self.attempt_id = attempt_id
        self.timezone_name = UNIT_TIMEZONE

    @classmethod
    def from_run_id(
        cls, run_id: str, scenario_id: str, lane_id: str, attempt_id: str, *, t0: datetime | None = None
    ) -> ScenarioClock:
        if t0 is not None:
            return cls(t0=t0, run_id=run_id, scenario_id=scenario_id, lane_id=lane_id, attempt_id=attempt_id)
        match = _RUN_EPOCH.match(run_id)
        if match is None:
            raise ValueError(
                f"RUN_ID {run_id!r} does not start with the UTC epoch seconds §3.1 defines: 1735420800-a1b2c3"
            )
        return cls(
            t0=datetime.fromtimestamp(int(match.group(1)), timezone.utc),
            run_id=run_id,
            scenario_id=scenario_id,
            lane_id=lane_id,
            attempt_id=attempt_id,
        )

    @property
    def data_id(self) -> str:
        return "-".join((self.run_id, self.scenario_id, self.lane_id, self.attempt_id))

    @property
    def token(self) -> str:
        return _sha256_hex(f"stage3:{self.data_id}")[:12]

    def offset(self, *, days: int = 0, hours: int = 0, minutes: int = 0) -> datetime:
        return self.t0 + timedelta(days=days, hours=hours, minutes=minutes)

    def iso(self, *, days: int = 0, hours: int = 0, minutes: int = 0) -> str:
        return self.offset(days=days, hours=hours, minutes=minutes).strftime("%Y-%m-%dT%H:%M:%SZ")

    def epoch(self, *, days: int = 0, hours: int = 0, minutes: int = 0) -> int:
        return int(self.offset(days=days, hours=hours, minutes=minutes).timestamp())

    def local_date(self, day_offset: int = 0) -> date:
        return (self.t0.astimezone(ZoneInfo(self.timezone_name)) + timedelta(days=day_offset)).date()

    def at_unit_wall_clock(self, day_offset: int, hhmm: str) -> datetime:
        if not _TIME_PATTERN.match(hhmm):
            raise ValueError(f"{hhmm!r} is not a 24-hour wall clock such as 09:00")
        day = self.local_date(day_offset)
        moment = datetime(day.year, day.month, day.day, *_parse_wall_clock(hhmm), tzinfo=ZoneInfo(self.timezone_name))
        if moment.astimezone(timezone.utc).astimezone(ZoneInfo(self.timezone_name)).replace(
            tzinfo=None
        ) != moment.replace(tzinfo=None):
            raise ValueError(
                f"{day.isoformat()} {hhmm} does not exist in {self.timezone_name}: the DST gap has no answer"
            )
        return moment.astimezone(timezone.utc)

    def unit_window(self, day_offset: int, start: str, end: str) -> tuple[str, str]:
        return (
            self.at_unit_wall_clock(day_offset, start).strftime("%Y-%m-%dT%H:%M:%SZ"),
            self.at_unit_wall_clock(day_offset, end).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    def spring_forward(self) -> date:
        year = self.local_date().year
        boundary = spring_forward_date(year)
        if datetime(boundary.year, boundary.month, boundary.day, tzinfo=timezone.utc) < self.t0:
            boundary = spring_forward_date(year + 1)
        return boundary

    def dst_pair(self) -> dict[str, Any]:
        boundary = self.spring_forward()
        saturday_local = datetime.combine(
            boundary - timedelta(days=1), wall_clock_time(9, 0), ZoneInfo(self.timezone_name)
        )
        monday_local = datetime.combine(
            boundary + timedelta(days=1), wall_clock_time(9, 0), ZoneInfo(self.timezone_name)
        )
        saturday = saturday_local.astimezone(timezone.utc)
        monday = monday_local.astimezone(timezone.utc)
        return {
            "boundary": boundary.isoformat(),
            "saturdayDate": (boundary - timedelta(days=1)).isoformat(),
            "mondayDate": (boundary + timedelta(days=1)).isoformat(),
            "saturdayStartAt": saturday.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mondayStartAt": monday.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "saturdayOffset": saturday_local.strftime("%z"),
            "mondayOffset": monday_local.strftime("%z"),
            "saturdayWallClock": denver_wall_clock(saturday.strftime("%Y-%m-%dT%H:%M:%SZ")),
            "mondayWallClock": denver_wall_clock(monday.strftime("%Y-%m-%dT%H:%M:%SZ")),
            "elapsedHours": round((monday - saturday).total_seconds() / 3600, 3),
        }


def sample_clock() -> ScenarioClock:
    return ScenarioClock(
        t0=datetime(2026, 11, 15, 14, 30, tzinfo=timezone.utc),
        run_id="1794753000-a1b2c3",
        scenario_id="SS-SM-06",
        lane_id="L01",
        attempt_id="7d41d8cd",
    )


def _parse_wall_clock(hhmm: str) -> tuple[int, int]:
    hour, _, minute = hhmm.partition(":")
    return int(hour), int(minute)


STAGE_THREE_REFUSAL_ANSWERS: Mapping[str, Mapping[str, str]] = {
    "duplicate-signup": {
        "code": "CONFLICT",
        "subcode": "SIGNUP_DUPLICATE",
        "sentence": "This Scout already holds a place in this slot.",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "capacity-full": {
        "code": "CONFLICT",
        "subcode": "SLOT_CAPACITY",
        "sentence": "This slot is full: ",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "cross-campaign-overlap": {
        "code": "CONFLICT",
        "subcode": "COMMITMENT_OVERLAP",
        "sentence": "This Scout is already committed to another Show & Sell at these hours",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "stale-event-version": {
        "code": "CONFLICT",
        "subcode": "VERSION_MISMATCH",
        "sentence": "was updated elsewhere. Refresh and try again.",
        "source": "src/handlers/show_and_sell_common.py",
    },
    "slot-limit": {
        "code": "CONFLICT",
        "subcode": "SLOT_LIMIT",
        "sentence": "one event may hold at most ",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "capacity-range": {
        "code": "INVALID_INPUT",
        "subcode": "",
        "sentence": "must be between ",
        "source": "src/utils/show_and_sell_models.py",
    },
    "work-over-duration": {
        "code": "INVALID_INPUT",
        "subcode": "WORK_OVER_DURATION",
        "sentence": "is longer than this slot runs (",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "work-batch-cap": {
        "code": "INVALID_INPUT",
        "subcode": "",
        "sentence": "may be confirmed at once.",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "work-row-duplicated": {
        "code": "INVALID_INPUT",
        "subcode": "",
        "sentence": "confirm each Scout's slot once.",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "slot-board-closed": {
        "code": "CONFLICT",
        "subcode": "EVENT_STATE",
        "sentence": "Slots can only be changed while the event is scheduled.",
        "source": "src/utils/show_and_sell_models.py",
    },
    "signup-window-closed": {
        "code": "CONFLICT",
        "subcode": "EVENT_STATE",
        "sentence": "Signups close when the event starts. This event is ",
        "source": "src/utils/show_and_sell_models.py",
    },
    "work-window-closed": {
        "code": "CONFLICT",
        "subcode": "EVENT_STATE",
        "sentence": "Work can only be confirmed while the event is active, ended, or reopened.",
        "source": "src/utils/show_and_sell_models.py",
    },
    "edit-state-refusal": {
        "code": "CONFLICT",
        "subcode": "EVENT_STATE",
        "sentence": "A ",
        "source": "src/utils/show_and_sell_models.py",
    },
    "cancel-started-event": {
        "code": "CONFLICT",
        "subcode": "EVENT_STATE",
        "sentence": "Only an event that has not started can be cancelled.",
        "source": "src/utils/show_and_sell_models.py",
    },
    "slot-holds-scouts": {
        "code": "CONFLICT",
        "subcode": "SLOT_HAS_SIGNUPS",
        "sentence": "This slot has ",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "concurrent-over-assignment": {
        "code": "CONFLICT",
        "subcode": "CONCURRENT_OVER_ASSIGNMENT",
        "sentence": "",
        "source": "src/utils/allocation_models.py",
    },
    "idempotency-replayed": {
        "code": "REPLAYED",
        "subcode": "",
        "sentence": "",
        "source": "src/utils/mutations.py",
    },
    "idempotency-changed": {
        "code": "INVALID_INPUT",
        "subcode": "IDEMPOTENCY_FINGERPRINT_MISMATCH",
        "sentence": "This idempotencyKey was already used with different request content.",
        "source": "src/utils/mutations.py",
    },
    "assignment-empty-items": {
        "code": "INVALID_INPUT",
        "subcode": "",
        "sentence": "",
        "source": "src/handlers/show_and_sell_allocations.py",
    },
    "signup-not-found": {
        "code": "NOT_FOUND",
        "subcode": "",
        "sentence": "Show & Sell signup not found",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "removed-member-signup": {
        "code": "CONFLICT",
        "subcode": "MEMBERSHIP_REMOVED",
        "sentence": "This Scout's roster entry is REMOVED; rejoin before taking a place in a slot",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "unjoined-scout-signup": {
        "code": "NOT_FOUND",
        "subcode": "",
        "sentence": "This Scout is not on this event's Unit Campaign roster",
        "source": "src/handlers/show_and_sell_slots.py",
    },
    "cross-campaign-roster": {
        "code": "CONFLICT",
        "subcode": "MEMBERSHIP_CAMPAIGN",
        "sentence": "This Scout's roster entry belongs to a different Scout Campaign",
        "source": "src/handlers/show_and_sell_slots.py",
    },
}

STAGE_THREE_REFUSALS: Mapping[str, tuple[str, ...]] = {
    "duplicate-signup": ("SIGN-M-01-02", "SLOT-02", "SS-SM-06 step 3"),
    "capacity-full": ("SIGN-M-01-02", "SLOT-02-02", "SS-SM-06 step 3"),
    "cross-campaign-overlap": ("SIGN-M-01-02", "SLOT-04", "SS-SM-06 step 5"),
    "stale-event-version": ("VER-01", "EVT-M-02-03", "EVT-M-03-03", "SLOT-M-01-03", "SIGN-M-03-03", "API-FIX-03"),
    "slot-limit": ("SLOT-M-01-02", "§3.3.2's 20-slot cap", "SS-SM-06 step 5's 20-slot event"),
    "capacity-range": ("SLOT-M-01-01/02", "§3.3.2's 1-100 capacity"),
    "work-over-duration": ("SIGN-M-03-02", "SS-SM-06 step 9's 190 minutes in a 210-minute day"),
    "work-batch-cap": ("SIGN-M-03-03", "§3.3.3's 1-100 rows", "§3.4.3's 1-100 rows"),
    "work-row-duplicated": ("SIGN-M-03-02", "§3.4.3's unique (slotId, profileId) rows"),
    "slot-board-closed": ("SLOT-M-01-02", "EVT-M-02's state matrix"),
    "signup-window-closed": ("SIGN-M-01-01", "§3.4.1's SCHEDULED requirement"),
    "work-window-closed": ("SIGN-M-03-02", "§3.4.3's ACTIVE/ENDED/REOPENED window"),
    "edit-state-refusal": ("EVT-M-02-03", "§3.5's state matrix"),
    "cancel-started-event": ("EVT-M-03-02", "SS-SM-11 step 5"),
    "slot-holds-scouts": ("SLOT-M-02-02", "§3.3.3"),
    "concurrent-over-assignment": ("EVT-M-04-01", "ALLOC-02", "SS-SM-05 step 4"),
    "idempotency-replayed": ("IDEM-01", "EVT-M-01-03", "EVT-M-03-03", "SIGN-M-01-04"),
    "idempotency-changed": ("IDEM-01", "§6.3.4's changed-fingerprint INVALID_INPUT"),
    "assignment-empty-items": ("EVT-M-04", "§6.2's non-empty batch"),
    "signup-not-found": ("SIGN-M-03", "§3.4.3's signup-must-exist rule"),
    "removed-member-signup": ("SIGN-M-01-03", "§3.4.2's after-removal correction", "SS-SM-06 step 7's removal half"),
    "unjoined-scout-signup": ("SIGN-M-01-03", "SLOT-03", "SS-SM-06 step 7's Emery"),
    "cross-campaign-roster": ("SIGN-M-01-03", "§3.4.1's roster-Campaign match"),
}


FIXTURE_CATALOG: tuple[tuple[str, int], ...] = (
    ("Caramel Popcorn", 3000),
    ("Butter Popcorn", 2000),
    ("Chocolate Popcorn", 2500),
    ("Caramel Corn", 350),
    ("Butter Toffee", 425),
    ("Chocolate Bar", 175),
    ("Trail Mix", 600),
    ("Sunflower Seeds", 250),
    ("Pumpkin Seeds", 325),
    ("Caramel Pretzels", 550),
    ("Cheese Crisps", 480),
    ("Apple Cider", 400),
    ("Hot Cocoa Mix", 700),
    ("Cinnamon Sticks", 150),
    ("Maple Candy", 800),
    ("Holiday Tin", 1500),
)


def _fixture_event(clock: ScenarioClock, *, location: str, day_offset: int, start: str, end: str) -> dict[str, Any]:
    start_at, end_at = clock.unit_window(day_offset, start, end)
    return {"ref": "event", "locationName": f"{location} {clock.data_id}", "startAt": start_at, "endAt": end_at}


def _fixture_slot(start_at: str, end_at: str, label: str, capacity: int) -> dict[str, dict[str, Any]]:
    return {"ref": "slot", "label": label, "startAt": start_at, "endAt": end_at, "capacity": capacity}


def stage_three_fixture(clock: ScenarioClock) -> dict[str, Any]:
    lane = clock.token
    dst = clock.dst_pair()
    events: dict[str, dict[str, Any]] = {}

    def add_event(
        name: str,
        *,
        location: str,
        day_offset: int,
        start: str,
        end: str,
        stored_status: str,
        setup: dict[str, Any],
    ) -> None:
        event = dict(_fixture_event(clock, location=location, day_offset=day_offset, start=start, end=end))
        event["ref"] = f"event.{name}"
        event["storedStatus"] = stored_status
        event["setup"] = setup
        events[name] = event

    add_event(
        "past",
        location="Yesterday's Sale",
        day_offset=-3,
        start="09:00",
        end="12:00",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "clock", "note": "the interval is wholly before T0; the row stores SCHEDULED and reads ENDED"},
    )
    add_event(
        "ended",
        location="Ended Booth",
        day_offset=-1,
        start="09:00",
        end="12:00",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={
            "how": "clock",
            "note": "ended at T0 and waiting for finalization (SSE-04: an ended event is not a finalized one)",
        },
    )
    add_event(
        "active",
        location="Live Booth",
        day_offset=0,
        start="00:00",
        end="23:59",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "clock", "note": "T0 falls inside the interval, so the answer is ACTIVE with nothing stored"},
    )
    add_event(
        "future",
        location="Library on Main",
        day_offset=7,
        start="09:00",
        end="12:30",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "mutation", "op": "createShowAndSell", "note": "SS-SM-06's fixture: no address, three slots"},
    )
    add_event(
        "cancellation",
        location="Park Pavilion",
        day_offset=10,
        start="09:00",
        end="11:00",
        stored_status=show_and_sell_models.STATUS_CANCELLED,
        setup={
            "how": "mutation",
            "op": "cancelShowAndSell",
            "reason": "Vendor conflict",
            "note": "SS-SM-11 steps 2 and 4: cancelled before its start, which is the only state that allows it",
        },
    )
    add_event(
        "started",
        location="Started Pavilion",
        day_offset=-1,
        start="13:00",
        end="16:00",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "clock", "note": "SS-SM-11 step 5: already started, so cancel must be refused"},
    )
    add_event(
        "finalized",
        location="Finalized Sale",
        day_offset=-4,
        start="09:00",
        end="12:00",
        stored_status=show_and_sell_models.STATUS_FINALIZED,
        setup={
            "how": "fixture-builder",
            "builder": "finalize_event_fixture",
            "blockedWhenDenied": True,
            "note": "§5's finalizeShowAndSell is not in this SDL; API-FIX-01 still requires the fixture, so the "
            "scenario writes the row with the documented builder and reports BLOCKED naming the DynamoDB grant "
            "it is denied",
        },
    )
    add_event(
        "reopened",
        location="Reopened Sale",
        day_offset=-5,
        start="09:00",
        end="12:00",
        stored_status=show_and_sell_models.STATUS_REOPENED,
        setup={
            "how": "fixture-builder",
            "builder": "reopen_event_fixture",
            "blockedWhenDenied": True,
            "note": "§5's reopenShowAndSell is not in this SDL; same builder path, and ``approvedFinalizationId`` "
            "is cleared because the model refuses a REOPENED row that still points at an approved finalization",
        },
    )
    add_event(
        "four-box.morning",
        location="Kroger on Monroe",
        day_offset=-1,
        start="09:00",
        end="12:00",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "mutation", "op": "createShowAndSell", "note": "SS-SM-05 morning: 3 of the 4 boxes"},
    )
    add_event(
        "four-box.afternoon",
        location="Kroger on Monroe",
        day_offset=-1,
        start="13:00",
        end="16:00",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "mutation", "op": "createShowAndSell", "note": "SS-SM-05 afternoon: sequential over-assignment"},
    )
    add_event(
        "four-box.overlap",
        location="Kroger on Monroe",
        day_offset=-1,
        start="10:00",
        end="11:00",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "mutation", "op": "createShowAndSell", "note": "SS-SM-05 step 4: the assignment here is refused"},
    )
    add_event(
        "big",
        location="Twenty Slots",
        day_offset=9,
        start="09:00",
        end="10:00",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "mutation", "op": "createShowAndSell", "note": "the 20-slot boundary event"},
    )
    add_event(
        "confirm",
        location="Confirm Rows",
        day_offset=8,
        start="18:00",
        end="19:30",
        stored_status=show_and_sell_models.STATUS_SCHEDULED,
        setup={"how": "mutation", "op": "createShowAndSell", "note": "the 101-row confirm batch"},
    )
    events["dst"] = {
        "ref": "event.dst",
        "locationName": f"DST Straddle {clock.data_id}",
        "startAt": dst["saturdayStartAt"],
        "endAt": _add_minutes(dst["mondayStartAt"], 60),
        "storedStatus": show_and_sell_models.STATUS_SCHEDULED,
        "setup": {
            "how": "computed",
            "dst": dst,
            "note": "the pair is derived from the clock's own spring-forward date",
        },
    }

    slots: dict[str, dict[str, Any]] = {}
    future_start, future_end = events["future"]["startAt"], events["future"]["endAt"]
    slots.update(
        {
            "first-sales": dict(
                _fixture_slot(future_start, _add_minutes(future_start, 90), "First Sales", 1), ref="slot.first-sales"
            ),
            "midday": dict(_fixture_slot(_add_minutes(future_start, 90), future_end, "Midday", 1), ref="slot.midday"),
            "full-booth": dict(
                _fixture_slot(future_start, _add_minutes(future_start, 180), "Full Booth", 1), ref="slot.full-booth"
            ),
            "wide-booth": dict(
                _fixture_slot(future_start, _add_minutes(future_start, 180), "Wide Booth", MAX_SLOT_CAPACITY),
                ref="slot.wide-booth",
            ),
        }
    )
    morning_start = events["four-box.morning"]["startAt"]
    afternoon_start = events["four-box.afternoon"]["startAt"]
    slots.update(
        {
            "morning": dict(
                _fixture_slot(morning_start, _add_minutes(morning_start, 180), "Morning", 4), ref="slot.morning"
            ),
            "afternoon": dict(
                _fixture_slot(afternoon_start, _add_minutes(afternoon_start, 180), "Afternoon", 4),
                ref="slot.afternoon",
            ),
        }
    )
    confirm_start = events["confirm"]["startAt"]
    slots["confirm-row"] = dict(_fixture_slot(confirm_start, _add_minutes(confirm_start, 90), "Confirm Row", 100))
    slots["confirm-row"]["ref"] = "slot.confirm-row"
    slots["dst-saturday"] = dict(
        _fixture_slot(dst["saturdayStartAt"], _add_minutes(dst["saturdayStartAt"], 30), "DST Saturday", 1)
    )
    slots["dst-saturday"]["ref"] = "slot.dst-saturday"
    slots["dst-monday"] = dict(
        _fixture_slot(dst["mondayStartAt"], _add_minutes(dst["mondayStartAt"], 30), "DST Monday", 1)
    )
    slots["dst-monday"]["ref"] = "slot.dst-monday"
    big_start = events["big"]["startAt"]
    big_slots = [
        dict(
            _fixture_slot(big_start, _add_minutes(big_start, 60), f"Slot {index + 1}", MIN_SLOT_CAPACITY),
            ref=f"slot.big-{index:02d}",
        )
        for index in range(MAX_SLOTS_PER_EVENT)
    ]

    products: dict[str, dict[str, Any]] = {}
    for index, (name, cents) in enumerate(FIXTURE_CATALOG, start=1):
        key = f"p{index:02d}"
        products[key] = {
            "ref": f"product.{key}",
            "name": f"{name} {clock.data_id}",
            "cents": cents,
            "catalogIndex": index,
        }

    profiles: dict[str, dict[str, Any]] = {}
    for name, role in (
        ("avery", "joined"),
        ("blake", "joined"),
        ("charlie", "joined"),
        ("devon", "removed"),
        ("emery", "unjoined"),
        ("riley", "read-only non-member"),
    ):
        profiles[name] = {
            "ref": f"profile.{name}",
            "name": f"{name.capitalize()} Scout {clock.data_id}",
            "membership": role,
        }

    caramel = products["p01"]["ref"]
    butter = products["p02"]["ref"]
    allocations: dict[str, list[tuple[str, str, int]]] = {
        "four-box.morning": [("profile.avery", caramel, 3)],
        "four-box.afternoon": [("profile.blake", caramel, 3)],
        "four-box.overlap": [("profile.charlie", caramel, 3)],
        "first-sales": [("profile.avery", butter, 1)],
        "wide-booth": [("profile.avery", butter, MAX_SLOT_CAPACITY)],
    }
    slot_events = {
        "first-sales": "future",
        "midday": "future",
        "full-booth": "future",
        "wide-booth": "future",
        "morning": "four-box.morning",
        "afternoon": "four-box.afternoon",
        "confirm-row": "confirm",
        "dst-saturday": "dst",
        "dst-monday": "dst",
    }
    slot_events.update({f"big-{index:02d}": "big" for index in range(MAX_SLOTS_PER_EVENT)})
    signups = [
        {"event": "four-box.morning", "slot": "morning", "profile": "avery"},
        {"event": "four-box.morning", "slot": "morning", "profile": "blake"},
        {"event": "four-box.morning", "slot": "morning", "profile": "charlie"},
        {"event": "four-box.morning", "slot": "morning", "profile": "devon"},
        {"event": "future", "slot": "first-sales", "profile": "avery"},
        {"event": "future", "slot": "midday", "profile": "avery"},
        {"event": "future", "slot": "full-booth", "profile": "charlie"},
    ]
    race_barriers = {
        "allocation": {
            "threadRendezvous": True,
            "writes": ["assignShowAndSellInventory", "assignShowAndSellInventory"],
            "refusal": "concurrent-over-assignment",
            "note": "SS-SM-05 step 4 / SS-API-01: both threads pass validation, one write plan wins, the other "
            "is refused, and no partial allocation is saved",
        },
        "capacity": {
            "threadRendezvous": True,
            "writes": ["signupScoutForShowAndSellSlot", "signupScoutForShowAndSellSlot"],
            "refusal": "capacity-full",
            "note": "SLOT-02-02: two signups for the last place in a capacity-1 slot",
        },
        "version": {
            "threadRendezvous": True,
            "writes": ["updateShowAndSell", "updateShowAndSell"],
            "refusal": "stale-event-version",
            "note": "API-FIX-03 / VER-01: two writes that read the same version, one advances it",
        },
    }
    stale_versions = {
        "event": {
            "read": "showAndSell",
            "advance": "upsertShowAndSellSlot",
            "submit": "deleteShowAndSellSlot",
            "refusal": "stale-event-version",
        },
        "signup": {
            "read": "showAndSellSignups",
            "advance": "confirmShowAndSellWork",
            "submit": "cancelShowAndSellSignup",
            "refusal": "stale-event-version",
        },
    }
    return {
        "dataId": clock.data_id,
        "lane": lane,
        "timezone": clock.timezone_name,
        "t0": clock.iso(),
        "t0Epoch": clock.epoch(),
        "unit": {"ref": "unit", "name": f"Smoke Pack 3149 {clock.data_id}"},
        "unitCampaign": {"ref": "unit-campaign", "name": f"Fall Popcorn 2026 {clock.data_id}"},
        "campaigns": {
            name: {"ref": f"campaign.{name}", "name": profiles[name]["name"]}
            for name in ("avery", "blake", "charlie", "devon", "emery")
        },
        "events": events,
        "slots": slots,
        "bigSlots": big_slots,
        "profiles": profiles,
        "products": products,
        "allocations": allocations,
        "slotEvents": slot_events,
        "signups": signups,
        "fourBoxQuantity": FOUR_BOX_QUANTITY,
        "removedMembers": _removed_member_setup(clock, profiles),
        "staleVersions": stale_versions,
        "raceBarriers": race_barriers,
        "confirmRows": MAX_WORK_LINES + 1,
        "dst": dst,
    }


def _removed_member_setup(clock: ScenarioClock, profiles: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "profile": profiles["devon"]["ref"],
            "campaign": "campaign.devon",
            "steps": [
                {"read": "unitCampaignRoster", "expect": {"status": "ACTIVE"}},
                {
                    "write": "removeUnitCampaignMembership",
                    "versionSource": "unitCampaignRoster",
                    "note": "§3.4.2 keeps the row as removal audit; the status becomes REMOVED",
                },
                {"read": "unitCampaignRoster", "expect": {"status": "REMOVED"}},
                {"write": "signupScoutForShowAndSellSlot", "refusal": "removed-member-signup"},
            ],
        },
        {
            "profile": profiles["emery"]["ref"],
            "campaign": "campaign.emery",
            "steps": [
                {"read": "unitCampaignRoster", "expect": {"absent": True}},
                {"write": "signupScoutForShowAndSellSlot", "refusal": "unjoined-scout-signup"},
            ],
        },
    ]


def _add_minutes(iso_utc: str, minutes: int) -> str:
    moment = datetime.strptime(iso_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return (moment + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def bind_ids(payload: Any, ids: Mapping[str, str]) -> Any:
    if isinstance(payload, Mapping):
        bound: dict = {}
        for key, value in payload.items():
            if key == "ref" and value not in ids:
                raise KeyError(f"unbound fixture ref: {value!r}")
            bound[key] = bind_ids(value, ids)
        return bound
    if isinstance(payload, (list, tuple, set)):
        return type(payload)(bind_ids(value, ids) for value in payload)
    if isinstance(payload, str) and payload in ids:
        return ids[payload]
    return payload


def lane_token(seed: int) -> str:
    return _sha256_hex(f"stage3:{seed:04d}")[:12]


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest().rstrip()


_SAMPLE_CLOCK = sample_clock()


def idempotency_key_for(op: str, lane: str, step: str = "") -> str:
    key = f"stage3-{lane}-{op}"
    if step:
        key = f"{key}-{step}"
    return key


def _idempotency(key: str) -> dict[str, str]:
    return {"idempotencyKey": key}


def _version(expected: int) -> dict[str, int]:
    return {"expectedVersion": expected}


def create_event_input(
    unit_campaign_id: str,
    location_name: str,
    start_at: str,
    end_at: str,
    *,
    address: str | None = None,
    we_owe_enabled: bool | None = None,
    idempotency_key: str,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "unitCampaignId": unit_campaign_id,
        "locationName": location_name,
        "startAt": start_at,
        "endAt": end_at,
        "idempotency": _idempotency(idempotency_key),
    }
    if address is not None:
        body["address"] = address
    if we_owe_enabled is not None:
        body["weOweEnabled"] = we_owe_enabled
    return body


def update_event_input(
    show_and_sell_id: str,
    version: int,
    *,
    location_name: str | None = None,
    address: str | None = None,
    we_owe_enabled: bool | None = None,
    idempotency_key: str,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "showAndSellId": show_and_sell_id,
        "version": _version(version),
        "idempotency": _idempotency(idempotency_key),
    }
    if location_name is not None:
        body["locationName"] = location_name
    if address is not None:
        body["address"] = address
    if we_owe_enabled is not None:
        body["weOweEnabled"] = we_owe_enabled
    return body


def cancel_event_input(show_and_sell_id: str, version: int, reason: str, *, idempotency_key: str) -> dict[str, Any]:
    return {
        "showAndSellId": show_and_sell_id,
        "version": _version(version),
        "reason": reason,
        "idempotency": _idempotency(idempotency_key),
    }


def assign_inventory_input(
    show_and_sell_id: str,
    targets: Iterable[tuple[str, int]],
    version: int,
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "showAndSellId": show_and_sell_id,
        "items": [{"productId": product_id, "quantity": quantity} for product_id, quantity in targets],
        "version": _version(version),
        "idempotency": _idempotency(idempotency_key),
    }


def upsert_slot_input(
    show_and_sell_id: str,
    version: int,
    start_at: str,
    end_at: str,
    capacity: int,
    *,
    slot_id: str | None = None,
    label: str | None = None,
    slot_version: int | None = None,
    idempotency_key: str,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "showAndSellId": show_and_sell_id,
        "startAt": start_at,
        "endAt": end_at,
        "capacity": capacity,
        "version": _version(version),
        "idempotency": _idempotency(idempotency_key),
    }
    if slot_id is not None:
        body["slotId"] = slot_id
    if label is not None:
        body["label"] = label
    if slot_version is not None:
        body["slotVersion"] = _version(slot_version)
    return body


def delete_slot_input(show_and_sell_id: str, slot_id: str, version: int, *, idempotency_key: str) -> dict[str, Any]:
    return {
        "showAndSellId": show_and_sell_id,
        "slotId": slot_id,
        "version": _version(version),
        "idempotency": _idempotency(idempotency_key),
    }


def signup_input(
    show_and_sell_id: str,
    slot_id: str,
    campaign_id: str,
    profile_id: str,
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "showAndSellId": show_and_sell_id,
        "slotId": slot_id,
        "campaignId": campaign_id,
        "profileId": profile_id,
        "idempotency": _idempotency(idempotency_key),
    }


def cancel_signup_input(
    show_and_sell_id: str,
    slot_id: str,
    profile_id: str,
    version: int,
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "showAndSellId": show_and_sell_id,
        "slotId": slot_id,
        "profileId": profile_id,
        "version": _version(version),
        "idempotency": _idempotency(idempotency_key),
    }


def confirm_work_input(
    show_and_sell_id: str,
    version: int,
    rows: Iterable[tuple[str, str, int]],
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    return {
        "showAndSellId": show_and_sell_id,
        "work": [
            {"slotId": slot_id, "profileId": profile_id, "actualMinutes": minutes}
            for slot_id, profile_id, minutes in rows
        ],
        "version": _version(version),
        "idempotency": _idempotency(idempotency_key),
    }


_WRITE_INPUT_TYPES: dict[str, str] = {
    "createShowAndSell": "CreateShowAndSellInput",
    "updateShowAndSell": "UpdateShowAndSellInput",
    "cancelShowAndSell": "CancelShowAndSellInput",
    "assignShowAndSellInventory": "AssignShowAndSellInventoryInput",
    "upsertShowAndSellSlot": "UpsertShowAndSellSlotInput",
    "deleteShowAndSellSlot": "DeleteShowAndSellSlotInput",
    "signupScoutForShowAndSellSlot": "SignupShowAndSellSlotInput",
    "cancelShowAndSellSignup": "CancelShowAndSellSignupInput",
    "confirmShowAndSellWork": "ConfirmShowAndSellWorkInput",
}

_BUILDERS: dict[str, tuple[Callable[..., dict[str, Any]], str]] = {
    "createShowAndSell": (create_event_input, "CreateShowAndSellInput"),
    "updateShowAndSell": (update_event_input, "UpdateShowAndSellInput"),
    "cancelShowAndSell": (cancel_event_input, "CancelShowAndSellInput"),
    "assignShowAndSellInventory": (assign_inventory_input, "AssignShowAndSellInventoryInput"),
    "upsertShowAndSellSlot": (upsert_slot_input, "UpsertShowAndSellSlotInput"),
    "deleteShowAndSellSlot": (delete_slot_input, "DeleteShowAndSellSlotInput"),
    "signupScoutForShowAndSellSlot": (signup_input, "SignupShowAndSellSlotInput"),
    "cancelShowAndSellSignup": (cancel_signup_input, "CancelShowAndSellSignupInput"),
    "confirmShowAndSellWork": (confirm_work_input, "ConfirmShowAndSellWorkInput"),
}

_SAMPLES: dict[str, dict[str, Any]] = {
    "CreateShowAndSellInput": create_event_input(
        "UC#x",
        "Riverside Grange",
        _SAMPLE_CLOCK.iso(days=7),
        _SAMPLE_CLOCK.iso(days=7, hours=3, minutes=30),
        address="14 Grange Way",
        we_owe_enabled=True,
        idempotency_key=idempotency_key_for("createShowAndSell", _SAMPLE_CLOCK.token),
    ),
    "UpdateShowAndSellInput": update_event_input(
        "SHOW#x",
        1,
        location_name="Riverside Grange",
        we_owe_enabled=False,
        idempotency_key=idempotency_key_for("updateShowAndSell", _SAMPLE_CLOCK.token),
    ),
    "CancelShowAndSellInput": cancel_event_input(
        "SHOW#x", 1, "Vendor conflict", idempotency_key=idempotency_key_for("cancelShowAndSell", _SAMPLE_CLOCK.token)
    ),
    "AssignShowAndSellInventoryInput": assign_inventory_input(
        "SHOW#x",
        [("PROD#x", 12)],
        1,
        idempotency_key=idempotency_key_for("assignShowAndSellInventory", _SAMPLE_CLOCK.token),
    ),
    "UpsertShowAndSellSlotInput": upsert_slot_input(
        "SHOW#x",
        1,
        _SAMPLE_CLOCK.iso(days=7),
        _SAMPLE_CLOCK.iso(days=7, hours=1, minutes=30),
        2,
        slot_id="SLOT#x",
        label="First Sales",
        slot_version=1,
        idempotency_key=idempotency_key_for("upsertShowAndSellSlot", _SAMPLE_CLOCK.token),
    ),
    "DeleteShowAndSellSlotInput": delete_slot_input(
        "SHOW#x",
        "SLOT#x",
        1,
        idempotency_key=idempotency_key_for("deleteShowAndSellSlot", _SAMPLE_CLOCK.token),
    ),
    "SignupShowAndSellSlotInput": signup_input(
        "SHOW#x",
        "SLOT#x",
        "CAMP#x",
        "PROFILE#x",
        idempotency_key=idempotency_key_for("signupScoutForShowAndSellSlot", _SAMPLE_CLOCK.token),
    ),
    "CancelShowAndSellSignupInput": cancel_signup_input(
        "SHOW#x",
        "SLOT#x",
        "PROFILE#x",
        1,
        idempotency_key=idempotency_key_for("cancelShowAndSellSignup", _SAMPLE_CLOCK.token),
    ),
    "ConfirmShowAndSellWorkInput": confirm_work_input(
        "SHOW#x",
        1,
        [("SLOT#x", "PROFILE#x", 90)],
        idempotency_key=idempotency_key_for("confirmShowAndSellWork", _SAMPLE_CLOCK.token),
    ),
}


_ADMIN_FIELDS = """
    showAndSellId unitId unitCampaignId locationName address startAt endAt status
    splitMethod weOweEnabled productIds version createdAt updatedAt
    createdByAccountId updatedByAccountId cancelledByAccountId cancelledAt cancellationReason
    allocations {
      unitCampaignId productId showAndSellId startAt endAt status
      allocatedQty soldQty releasedQty remainingQty version
    }
    slots {
      showAndSellId slotId label startAt endAt capacity activeSignupCount version
    }
"""

_OPPORTUNITY_FIELDS = """
    showAndSellId locationName address startAt endAt status splitMethod weOweEnabled
    timezone eventVersion
    slots { slotId label startAt endAt capacity openCapacity }
    mySignups { showAndSellId slotId startAt endAt status actualMinutes signupVersion }
"""

_ALLOC_FIELDS = """
      unitCampaignId productId showAndSellId startAt endAt status
      allocatedQty soldQty releasedQty remainingQty version
"""

_SIGNUP_FIELDS = """
      showAndSellId slotId profileId unitCampaignId campaignId status actualMinutes
      signedUpByAccountId confirmedByAccountId confirmedAt version
"""

_COMMITMENT_FIELDS = """
      showAndSellId slotId startAt endAt status signupVersion
"""

_SLOT_FIELDS = """
      showAndSellId slotId label startAt endAt capacity activeSignupCount version
"""

_PARTICIPANT_FIELDS = """
      showAndSellId slotId startAt endAt status actualMinutes signupVersion
"""

_PAGE = "pageInfo { endCursor hasNextPage }"

_DOCUMENTS: dict[str, str] = {
    "showAndSell": (
        "query ShowAndSell($showAndSellId: ID!) {\n"
        "  showAndSell(showAndSellId: $showAndSellId) {" + _ADMIN_FIELDS + "  }\n}\n"
    ),
    "showAndSells": (
        "query ShowAndSells($unitCampaignId: ID!, $status: ShowAndSellStatus, $page: PageInput) {\n"
        "  showAndSells(unitCampaignId: $unitCampaignId, status: $status, page: $page) {\n"
        "    items {" + _ADMIN_FIELDS + "    }\n    " + _PAGE + "\n  }\n}\n"
    ),
    "unitCampaignOpportunities": (
        "query UnitCampaignOpportunities($unitCampaignId: ID!, $includePast: Boolean, $page: PageInput) {\n"
        "  unitCampaignOpportunities(unitCampaignId: $unitCampaignId, includePast: $includePast, page: $page) {\n"
        "    items {" + _OPPORTUNITY_FIELDS + "    }\n    " + _PAGE + "\n  }\n}\n"
    ),
    "showAndSellOpportunity": (
        "query ShowAndSellOpportunity($showAndSellId: ID!, $profileId: ID!) {\n"
        "  showAndSellOpportunity(showAndSellId: $showAndSellId, profileId: $profileId) {"
        + _OPPORTUNITY_FIELDS
        + "  }\n}\n"
    ),
    "eventInventoryAllocations": (
        "query EventInventoryAllocations($unitCampaignId: ID!, $productId: ID, $showAndSellId: ID, $status: AllocationStatus, $page: PageInput) {\n"
        "  eventInventoryAllocations(unitCampaignId: $unitCampaignId, productId: $productId, showAndSellId: $showAndSellId, status: $status, page: $page) {\n"
        "    items {" + _ALLOC_FIELDS + "    }\n    " + _PAGE + "\n  }\n}\n"
    ),
    "showAndSellSignups": (
        "query ShowAndSellSignups($showAndSellId: ID!, $status: SignupStatus, $page: PageInput) {\n"
        "  showAndSellSignups(showAndSellId: $showAndSellId, status: $status, page: $page) {\n"
        "    items {" + _SIGNUP_FIELDS + "    }\n    " + _PAGE + "\n  }\n}\n"
    ),
    "myScoutCommitments": (
        "query MyScoutCommitments($profileId: ID!, $unitId: ID, $includeCancelled: Boolean, $page: PageInput) {\n"
        "  myScoutCommitments(profileId: $profileId, unitId: $unitId, includeCancelled: $includeCancelled, page: $page) {\n"
        "    items {" + _COMMITMENT_FIELDS + "    }\n    " + _PAGE + "\n  }\n}\n"
    ),
    "showAndSellSignupCalendarData": (
        "query ShowAndSellSignupCalendarData($showAndSellId: ID!, $slotId: ID!, $profileId: ID!) {\n"
        "  showAndSellSignupCalendarData(showAndSellId: $showAndSellId, slotId: $slotId, profileId: $profileId) {\n"
        "    unitId unitDisplayName unitCampaignId unitCampaignName showAndSellId slotId\n"
        "    profileId slotLabel locationName address timezone slotStartAt slotEndAt\n"
        "  }\n}\n"
    ),
    "createShowAndSell": (
        "mutation CreateShowAndSell($input: CreateShowAndSellInput!) {\n"
        "  createShowAndSell(input: $input) {" + _ADMIN_FIELDS + "  }\n}\n"
    ),
    "updateShowAndSell": (
        "mutation UpdateShowAndSell($input: UpdateShowAndSellInput!) {\n"
        "  updateShowAndSell(input: $input) {" + _ADMIN_FIELDS + "  }\n}\n"
    ),
    "cancelShowAndSell": (
        "mutation CancelShowAndSell($input: CancelShowAndSellInput!) {\n"
        "  cancelShowAndSell(input: $input) {\n"
        "    event {" + _ADMIN_FIELDS + "    }\n"
        "    releasedAllocations {" + _ALLOC_FIELDS + "    }\n"
        "    cancelledSignups {" + _SIGNUP_FIELDS + "    }\n  }\n}\n"
    ),
    "assignShowAndSellInventory": (
        "mutation AssignShowAndSellInventory($input: AssignShowAndSellInventoryInput!) {\n"
        "  assignShowAndSellInventory(input: $input) {\n"
        "    allocations {" + _ALLOC_FIELDS + "    }\n"
        "    warnings { code productId currentStockQty assignedQty overageQty message }\n"
        "  }\n}\n"
    ),
    "upsertShowAndSellSlot": (
        "mutation UpsertShowAndSellSlot($input: UpsertShowAndSellSlotInput!) {\n"
        "  upsertShowAndSellSlot(input: $input) {" + _SLOT_FIELDS + "  }\n}\n"
    ),
    "deleteShowAndSellSlot": (
        "mutation DeleteShowAndSellSlot($input: DeleteShowAndSellSlotInput!) {\n"
        "  deleteShowAndSellSlot(input: $input)\n}\n"
    ),
    "signupScoutForShowAndSellSlot": (
        "mutation SignupScoutForShowAndSellSlot($input: SignupShowAndSellSlotInput!) {\n"
        "  signupScoutForShowAndSellSlot(input: $input) {" + _PARTICIPANT_FIELDS + "  }\n}\n"
    ),
    "cancelShowAndSellSignup": (
        "mutation CancelShowAndSellSignup($input: CancelShowAndSellSignupInput!) {\n"
        "  cancelShowAndSellSignup(input: $input) {" + _PARTICIPANT_FIELDS + "  }\n}\n"
    ),
    "confirmShowAndSellWork": (
        "mutation ConfirmShowAndSellWork($input: ConfirmShowAndSellWorkInput!) {\n"
        "  confirmShowAndSellWork(input: $input) {\n"
        "    work {" + _SIGNUP_FIELDS + "    }\n"
        "    preview {\n"
        "      eventVersion totalConfirmedMinutes confirmedWorkRows confirmedParticipants\n"
        "      minimumFinalizationActions\n"
        "    }\n  }\n}\n"
    ),
}

STAGE_THREE_DOCUMENTS: dict[str, str] = dict(_DOCUMENTS)

STAGE_THREE_SUPPORT_DOCUMENTS: dict[str, str] = dict(stage_two.STAGE_TWO_SUPPORT_DOCUMENTS)


def conflict_row(op: str, refusal: str) -> dict[str, object]:
    if op not in _WRITE_INPUT_TYPES:
        raise KeyError(f"{op!r} is not a Stage 3 write")
    answer = STAGE_THREE_REFUSAL_ANSWERS[refusal]
    return {
        "op": op,
        "refusal": refusal,
        "code": answer["code"],
        "subcode": answer["subcode"],
        "acceptance": STAGE_THREE_REFUSALS[refusal],
    }


STAGE_THREE_CONFLICT_PAIRS: tuple[dict[str, object], ...] = (
    conflict_row("signupScoutForShowAndSellSlot", "duplicate-signup"),
    conflict_row("signupScoutForShowAndSellSlot", "capacity-full"),
    conflict_row("signupScoutForShowAndSellSlot", "cross-campaign-overlap"),
    conflict_row("signupScoutForShowAndSellSlot", "signup-window-closed"),
    conflict_row("cancelShowAndSellSignup", "stale-event-version"),
    conflict_row("upsertShowAndSellSlot", "slot-limit"),
    conflict_row("upsertShowAndSellSlot", "capacity-range"),
    conflict_row("upsertShowAndSellSlot", "slot-board-closed"),
    conflict_row("deleteShowAndSellSlot", "slot-holds-scouts"),
    conflict_row("confirmShowAndSellWork", "work-over-duration"),
    conflict_row("confirmShowAndSellWork", "work-batch-cap"),
    conflict_row("confirmShowAndSellWork", "work-row-duplicated"),
    conflict_row("confirmShowAndSellWork", "work-window-closed"),
    conflict_row("updateShowAndSell", "edit-state-refusal"),
    conflict_row("cancelShowAndSell", "cancel-started-event"),
    conflict_row("assignShowAndSellInventory", "concurrent-over-assignment"),
    conflict_row("assignShowAndSellInventory", "assignment-empty-items"),
    conflict_row("signupScoutForShowAndSellSlot", "removed-member-signup"),
    conflict_row("signupScoutForShowAndSellSlot", "unjoined-scout-signup"),
    conflict_row("signupScoutForShowAndSellSlot", "cross-campaign-roster"),
)


def stage_three_refusal(name: str) -> Mapping[str, str]:
    return STAGE_THREE_REFUSAL_ANSWERS[name]


def refusal_violations(refusal: str, observed: Sequence[Mapping[str, str]]) -> list[str]:
    answer = STAGE_THREE_REFUSAL_ANSWERS[refusal]
    code, sentence = answer["code"], answer["sentence"]
    for row in observed:
        observed_code = str(row.get("code") or row.get("errorCode") or "")
        observed_message = str(row.get("message") or "")
        if observed_code == code and (not sentence or sentence in observed_message):
            return []
    return [
        f"{refusal}: expected {code}"
        + (f" with {sentence!r}" if sentence else "")
        + f", the lane observed {list(observed)}"
    ]


def refusal_violations_from_response(refusal: str, data: Mapping[str, Any]) -> list[str]:
    return refusal_violations(refusal, show_sell_graphql.error_summaries(data))


def assigned_by_product(rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for row in rows:
        totals[str(row.get("productId", ""))] = totals.get(str(row.get("productId", "")), 0) + int(
            row.get("allocatedQty", 0)
        )
    return totals


def stock_snapshot(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    snapshot: dict[str, dict[str, int]] = {}
    for row in rows:
        product = str(row.get("productId", ""))
        entry = snapshot.setdefault(product, {column: 0 for column in STAGE_THREE_STOCK_COLUMNS})
        for column in STAGE_THREE_STOCK_COLUMNS:
            entry[column] = int(row.get(column, 0))
    return snapshot


def stage_three_ledger_invariants(
    sold_units: list[dict[str, Any]],
    credits: list[dict[str, Any]],
    cash_cents: int,
    sold_cents: int,
) -> tuple[str, ...]:
    problems: list[str] = []
    total_units = sum(row["units"] for row in sold_units)
    total_cents = sum(row["units"] * row["cents"] for row in sold_units)
    if total_units < 0:
        problems.append("negative inventory: sold units < 0")
    if total_cents != sold_cents:
        problems.append(f"cash mismatch: ledger {total_cents} != recorded {sold_cents}")
    if cash_cents < 0:
        problems.append("negative cash: cash cents < 0")
    credit_total = sum(row["cents"] for row in credits)
    if credit_total < 0:
        problems.append("negative scout credit: credit cents < 0")
    if sold_cents - credit_total != cash_cents:
        problems.append(f"we-owe mismatch: sold {sold_cents} - credit {credit_total} != cash {cash_cents}")
    return tuple(problems)


STAGE_THREE_BUILDER_ONLY_STATE_FIXTURES: tuple[str, ...] = (
    show_and_sell_models.STATUS_FINALIZED,
    show_and_sell_models.STATUS_REOPENED,
)

BUILDER_ONLY_STATE_FIXTURE_NOTE = (
    "FINALIZED and REOPENED are §5's finalizeShowAndSell/reopenShowAndSell states, but §3.6.2 and "
    "API-FIX-01 need a deterministic fixture rather than a workflow run: the lane writes the row with "
    "the documented DynamoDB fixture builder and reports BLOCKED naming the grant it is denied — it "
    "never fakes the state and never drops it"
)

DEV_SHOW_AND_SELLS_TABLE = "kernelworx-show-and-sells-ue1-dev"


def show_and_sells_table() -> str:
    return os.environ.get("SHOW_AND_SELLS_TABLE_NAME") or DEV_SHOW_AND_SELLS_TABLE


CALENDAR_DTO_FIELDS: tuple[str, ...] = (
    "unitId",
    "unitDisplayName",
    "unitCampaignId",
    "unitCampaignName",
    "showAndSellId",
    "slotId",
    "profileId",
    "slotLabel",
    "locationName",
    "address",
    "timezone",
    "slotStartAt",
    "slotEndAt",
)

ICS_CHECKS: tuple[str, ...] = (
    "CAL-01: the file the lane validates is the one the browser produced and downloaded, and the UID is "
    "the same on every download of one signup",
    "CAL-02: one VCALENDAR with CALSCALE:GREGORIAN and METHOD:PUBLISH and exactly one VEVENT, date-times "
    "in UTC with an explicit Z and no TZID parameter and no VTIMEZONE block (what buildInvite emits), and "
    "every physical line inside RFC 5545's 75-octet limit",
    "RPT-00: no server artifact — no download URL, no stored file, no notification",
)

ICS_MAX_LINE_OCTETS = 75

ICS_FOLD_OCTETS = 73

ICS_CAPTURE_NAMES: tuple[str, ...] = ("show_sell_signup_invite_build.ics", "show_sell_signup_invite_build_repeat.ics")

ICS_CAPTURE_DTO: Mapping[str, Any] = {
    "unitId": "UNIT#pack-3149",
    "unitDisplayName": "Smoke Pack 3149",
    "unitCampaignId": "UNITCAMP#pack-3149-ss-sm-06-l01",
    "unitCampaignName": "Fall Popcorn 2026",
    "showAndSellId": "SSE#library-on-main",
    "slotId": "SLOT#first-sales",
    "profileId": "PROFILE#avery-scout",
    "slotLabel": "First Sales",
    "locationName": "Library on Main — 200 Main St & Elm",
    "address": "200 Main St, Elm Court, Apt 3",
    "timezone": "America/Denver",
    "slotStartAt": "2026-03-28T15:00:00.000Z",
    "slotEndAt": "2026-03-28T16:30:00.000Z",
}

ICS_CAPTURE_CLOCKS: tuple[str, ...] = ("2026-03-21T15:04:05Z", "2026-03-21T15:09:47Z")

_UTC_DATE_TIME = re.compile(r"\A\d{8}T\d{6}Z\Z")
_TEXT_PROPERTIES = ("SUMMARY", "LOCATION", "DESCRIPTION", "COMMENT")
_REQUIRED_VCALENDAR: tuple[tuple[str, str], ...] = (
    ("VERSION", "2.0"),
    ("CALSCALE", "GREGORIAN"),
    ("METHOD", "PUBLISH"),
)
_REQUIRED_VEVENT: tuple[str, ...] = ("UID", "DTSTAMP", "DTSTART", "DTEND")
_TEXT_ESCAPES = frozenset("\\;,nN")
_FORBIDDEN_COMPONENTS = ("VTIMEZONE", "VALARM", "VJOURNAL", "VTODO", "STANDARD", "DAYLIGHT")


class _IcsLine(NamedTuple):
    name: str
    params: tuple[str, ...]
    value: str


def _physical_lines(text: str) -> tuple[list[str], list[str]]:
    problems: list[str] = []
    if not text:
        return [], ["file: empty, so there is no calendar to validate"]
    if not text.endswith("\r\n"):
        problems.append("file: does not end with a CRLF line break")
    body = text[:-2] if text.endswith("\r\n") else text
    lines = body.split("\r\n")
    for line in lines:
        if "\r" in line:
            problems.append(f"a bare CR inside a line, which ends the property for any reader: {line[:40]!r}")
        if "\n" in line:
            problems.append(f"a line ends with a bare LF, not CRLF: {line[:40]!r}")
        octets = len(line.encode("utf-8"))
        if octets > ICS_MAX_LINE_OCTETS:
            problems.append(
                f"an unfolded line of {octets} octets exceeds RFC 5545's {ICS_MAX_LINE_OCTETS}-octet limit: {line[:32]!r}"
            )
    return lines, problems


def _unfold(physical: Sequence[str]) -> list[str]:
    logical: list[str] = []
    for line in physical:
        if line[:1] in (" ", "\t") and logical:
            logical[-1] += line[1:]
        else:
            logical.append(line)
    return logical


def _parse_property(line: str) -> _IcsLine | None:
    index = 0
    while index < len(line) and (line[index].isalnum() or line[index] in "-_"):
        index += 1
    if index == 0:
        return None
    name = line[:index].upper()
    params: list[str] = []
    buffer: list[str] = []
    quoted = False
    while index < len(line):
        character = line[index]
        if quoted:
            buffer.append(character)
            if character == '"':
                quoted = False
        elif character == '"':
            buffer.append(character)
            quoted = True
        elif character == ";":
            params.append("".join(buffer))
            buffer = []
        elif character == ":":
            params.append("".join(buffer))
            return _IcsLine(name, tuple(params), line[index + 1 :])
        else:
            buffer.append(character)
        index += 1
    return None


def _text_problems(name: str, value: str) -> list[str]:
    problems: list[str] = []
    index = 0
    while index < len(value):
        character = value[index]
        if character == "\\":
            if index + 1 >= len(value):
                problems.append(f"{name}: a trailing backslash escapes nothing")
                break
            following = value[index + 1]
            if following not in _TEXT_ESCAPES:
                problems.append(f"{name}: {character!r}{following!r} is not an escape buildInvite writes")
            index += 2
            continue
        if character in ";,":
            problems.append(f"{name}: an unescaped {character!r} inside a TEXT value")
        elif character in "\r\n\t":
            problems.append(f"{name}: a control character inside a TEXT value")
        index += 1
    return problems


def _parse_utc_date_time(value: str) -> datetime | None:
    if not _UTC_DATE_TIME.match(value):
        return None
    return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def validate_ics(text: str, uid: str) -> tuple[str, ...]:
    problems: list[str] = []
    physical, line_problems = _physical_lines(text)
    problems.extend(line_problems)

    stack: list[str] = []
    components: list[str] = []
    event_count = 0
    counts: dict[str, dict[str, int]] = {}
    values: dict[tuple[str, str], str] = {}

    for line in _unfold(physical):
        parsed = _parse_property(line)
        if parsed is None:
            problems.append(f"not a property line: {line[:40]!r}")
            continue
        name, params, value = parsed
        for param in params:
            key = param.split("=", 1)[0].strip().upper()
            if key == "TZID":
                problems.append(
                    f"{name}: a TZID parameter with no VTIMEZONE in this file — buildInvite writes UTC with "
                    "an explicit Z, and a TZID alone is the hour-out invite CAL-02 exists to catch"
                )
        if name == "BEGIN":
            if value.upper() in _FORBIDDEN_COMPONENTS:
                problems.append(f"BEGIN:{value} — the browser emits no {value} block in an invite")
            components.append(value)
            if value == "VEVENT":
                event_count += 1
            stack.append(value)
            continue
        if name == "END":
            if not stack:
                problems.append(f"END:{value} with no matching BEGIN")
            elif stack[-1] != value:
                problems.append(f"END:{value} closes {stack[-1]}, not {value}")
            else:
                stack.pop()
            continue
        if not stack:
            problems.append(f"{name} appears outside any component")
            continue
        component = stack[-1]
        per_component = counts.setdefault(component, {})
        per_component[name] = per_component.get(name, 0) + 1
        values.setdefault((component, name), value)
        if name in _TEXT_PROPERTIES:
            problems.extend(_text_problems(name, value))
        if name in ("DTSTART", "DTEND", "DTSTAMP") and component == "VEVENT":
            if _parse_utc_date_time(value) is None:
                problems.append(f"{name}: {value!r} is not a UTC date-time with an explicit Z (RFC 5545 §3.3.5)")

    if "VCALENDAR" not in components:
        problems.append("VCALENDAR: no BEGIN:VCALENDAR")
    if stack:
        problems.append(f"components left open at the end of the file: {stack}")
    if event_count != 1:
        problems.append(f"VEVENT: expected exactly one event, found {event_count}")

    for required_name, required_value in _REQUIRED_VCALENDAR:
        found = _value_at(values, "VCALENDAR", required_name)
        if found is None:
            problems.append(f"VCALENDAR: no {required_name}:{required_value}")
        elif found != required_value:
            problems.append(f"VCALENDAR: {required_name} is {found!r}, the invite writes {required_value!r}")
    for required_name in _REQUIRED_VEVENT:
        if _value_at(values, "VEVENT", required_name) is None:
            problems.append(f"VEVENT: no {required_name}")
    for component, per_component in counts.items():
        for name, seen in per_component.items():
            if seen > 1 and (component != "VEVENT" or name in _REQUIRED_VEVENT or name in _TEXT_PROPERTIES):
                problems.append(f"{component}.{name}: seen {seen} times, an invite carries one")

    found_uid = _value_at(values, "VEVENT", "UID")
    if found_uid is not None and found_uid != uid:
        problems.append(
            f"UID: expected {uid}, the file writes {found_uid} — CAL-01 makes the UID the signup's identity"
        )

    start = _parse_utc_date_time(_value_at(values, "VEVENT", "DTSTART") or "")
    end = _parse_utc_date_time(_value_at(values, "VEVENT", "DTEND") or "")
    if start and end and end <= start:
        problems.append(f"VEVENT: DTEND {end:%Y%m%dT%H%M%SZ} does not run after DTSTART {start:%Y%m%dT%H%M%SZ}")
    return tuple(problems)


def _value_at(values: Mapping[tuple[str, str], str], component: str, name: str) -> str | None:
    return values.get((component, name))


def ics_property_value(text: str, name: str) -> str:
    for line in _unfold(_physical_lines(text)[0]):
        parsed = _parse_property(line)
        if parsed is not None and parsed.name.upper() == name.upper():
            return parsed.value
    return ""


def ics_uid(text: str) -> str:
    return ics_property_value(text, "UID")


def ics_physical_line_octets(text: str) -> tuple[int, ...]:
    return tuple(len(line.encode("utf-8")) for line in _physical_lines(text)[0])


def calendar_invite_dto(
    *,
    unit_id: str,
    unit_campaign_id: str,
    unit_campaign_name: str,
    show_and_sell_id: str,
    slot_id: str,
    profile_id: str,
    location_name: str,
    slot_start_at: str,
    slot_end_at: str,
    unit_display_name: str | None = None,
    slot_label: str | None = None,
    address: str | None = None,
    timezone_name: str = UNIT_TIMEZONE,
) -> dict[str, Any]:
    return {
        "unitId": unit_id,
        "unitDisplayName": unit_display_name,
        "unitCampaignId": unit_campaign_id,
        "unitCampaignName": unit_campaign_name,
        "showAndSellId": show_and_sell_id,
        "slotId": slot_id,
        "profileId": profile_id,
        "slotLabel": slot_label,
        "locationName": location_name,
        "address": address,
        "timezone": timezone_name,
        "slotStartAt": slot_start_at,
        "slotEndAt": slot_end_at,
    }


def calendar_dto_violations(dto: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    for field in CALENDAR_DTO_FIELDS:
        value = dto.get(field)
        required = field not in ("unitDisplayName", "slotLabel", "address")
        if required and not value:
            problems.append(f"{field}: required and missing or empty")
    if dto.get("timezone"):
        try:
            ZoneInfo(str(dto["timezone"]))
        except Exception:
            problems.append(f"timezone: {dto.get('timezone')!r} is not an IANA zone")
    start, end = str(dto.get("slotStartAt", "")), str(dto.get("slotEndAt", ""))
    if start and end and end <= start:
        problems.append(f"slot interval: endAt {end} does not run after startAt {start}")
    return problems


def calendar_invite_uid(unit_campaign_id: str, show_and_sell_id: str, slot_id: str, profile_id: str) -> str:
    return f"kernelworx-show-and-sell-{unit_campaign_id}-{show_and_sell_id}-{slot_id}-{profile_id}@kernelworx.app"


STAGE_THREE_CLEANUP_READS: tuple[str, ...] = (
    "showAndSells",
    "showAndSellSignups",
    "eventInventoryAllocations",
    "myScoutCommitments",
)

UNBOUND_KEY_MARKER = "<"

QA_FIXTURE_IDENTITY = "kernelworx-qa-ue1-dev"


class StageThreeCleanupError(StageTwoCleanupError): ...


def stage_three_cleanup_plan(
    clock: ScenarioClock,
    fixture: Mapping[str, Any],
    *,
    ids: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    table = show_and_sells_table()
    lane = clock.token
    rows: list[dict[str, Any]] = []
    slot_events: Mapping[str, str] = fixture["slotEvents"]

    def resolve(value: str) -> str:
        key = f"<{value}>"
        if ids is None:
            return key
        return bind_ids(key, {f"<{name}>": bound for name, bound in ids.items()})

    for slot_name in sorted(fixture["slots"]):
        event_name = slot_events.get(slot_name)
        if event_name is None:
            continue
        rows.append(
            {
                "acceptance": "SLOT-M-02",
                "summary": f"delete the lane's slot {slot_name} once it holds nobody",
                "lane": lane,
                "kind": "slot",
                "table": table,
                "key": {
                    "pk": show_and_sell_models.show_and_sell_pk(resolve(f"event.{event_name}")),
                    "sk": show_and_sell_models.slot_sk(resolve(f"slot.{slot_name}")),
                },
            }
        )
    for signup in sorted(fixture["signups"], key=lambda row: (row["event"], row["slot"], row["profile"])):
        rows.append(
            {
                "acceptance": "SS-SM-06 step 6",
                "summary": f"delete the lane's signup for {signup['slot']} by {signup['profile']}",
                "lane": lane,
                "kind": "signup",
                "table": table,
                "key": {
                    "pk": show_and_sell_models.show_and_sell_pk(resolve(f"event.{signup['event']}")),
                    "sk": show_and_sell_models.signup_sk(
                        resolve(f"slot.{signup['slot']}"), resolve(f"profile.{signup['profile']}")
                    ),
                },
            }
        )
    for event_name in sorted(fixture["events"]):
        rows.append(
            {
                "acceptance": "SS-SM-11 step 2",
                "summary": f"delete the lane's event {event_name}",
                "lane": lane,
                "kind": "event",
                "table": table,
                "key": show_and_sell_models.event_metadata_key(resolve(f"event.{event_name}")),
            }
        )
    for step in stage_three_write_steps(fixture, lane):
        rows.append(_marker_row(step, lane=lane, table=table, resolve=resolve))
    rows.append(
        {
            "acceptance": "§2.8.7",
            "summary": (
                "sweep by typed token — "
                + ", ".join(stage_three_sweep_tokens(lane))
                + " — refusing free text and reporting every row it refused"
            ),
            "lane": lane,
            "kind": "sweep",
            "table": "",
            "key": {},
        }
    )
    return rows


def _marker_row(step: Mapping[str, str], *, lane: str, table: str, resolve: Callable[[str], str]) -> dict[str, Any]:
    actor, scope = resolve(_actor_ref(step)), resolve(step["scopeField"])
    key = idempotency_key_for(step["op"], lane, step["step"])
    if UNBOUND_KEY_MARKER in actor or UNBOUND_KEY_MARKER in scope:
        address = {"pk": f"IDEM#{actor}#{step['op']}#{scope}", "sk": f"IDEM#{key}"}
    else:
        marker = mutations.marker_keys(
            table_key=MARKER_TABLE_KEYS[step["op"]],
            table_name=table,
            actor_id=actor,
            operation=step["op"],
            scope=scope,
            idempotency_key=key,
        )
        address = {"pk": marker.pk, "sk": marker.sk}
    return {
        "acceptance": "API-FIX-03",
        "summary": (
            f"delete the {step['op']} marker this lane wrote with key {key}; the table's TTL would sweep it "
            f"after {MARKER_TTL_SECONDS // 3600} hours, and a lane that waits for the TTL has not cleaned"
        ),
        "lane": lane,
        "kind": "marker",
        "table": table,
        "key": address,
        "idempotencyKey": key,
        "operation": step["op"],
        "actorField": _actor_ref(step),
        "scopeField": step["scopeField"],
    }


MARKER_TABLE_KEYS: dict[str, str] = dict.fromkeys(STAGE_THREE_WRITES, "show_and_sells")

SINGLE_STEP_WRITES: tuple[dict[str, str], ...] = (
    {"op": "updateShowAndSell", "step": "address", "actor": "account.admin", "scopeField": "event.future"},
    {"op": "deleteShowAndSellSlot", "step": "drop", "actor": "account.admin", "scopeField": "event.future"},
    {"op": "cancelShowAndSellSignup", "step": "leave", "actor": "account.charlie", "scopeField": "event.future"},
    {"op": "confirmShowAndSellWork", "step": "rows", "actor": "account.admin", "scopeField": "event.confirm"},
)


def _step_slug(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "-", str(value))


def stage_three_write_steps(fixture: Mapping[str, Any], lane: str) -> tuple[dict[str, str], ...]:
    slot_events: Mapping[str, str] = fixture["slotEvents"]
    steps: list[dict[str, str]] = []
    for name in sorted(fixture["events"]):
        steps.append(
            {
                "op": "createShowAndSell",
                "step": f"create-{_step_slug(name)}",
                "actor": "account.admin",
                "scopeField": "unit-campaign",
            }
        )
        if fixture["events"][name]["setup"].get("op") == "cancelShowAndSell":
            steps.append(
                {
                    "op": "cancelShowAndSell",
                    "step": f"cancel-{_step_slug(name)}",
                    "actor": "account.admin",
                    "scopeField": f"event.{name}",
                }
            )
    for slot in sorted(slot_events):
        steps.append(
            {
                "op": "upsertShowAndSellSlot",
                "step": f"slot-{_step_slug(slot)}",
                "actor": "account.admin",
                "scopeField": f"event.{slot_events[slot]}",
            }
        )
    for group in sorted(fixture["allocations"]):
        event = group if group in fixture["events"] else slot_events.get(group, "")
        for profile_ref, _product, _qty in fixture["allocations"][group]:
            steps.append(
                {
                    "op": "assignShowAndSellInventory",
                    "step": f"assign-{_step_slug(group)}-{_step_slug(str(profile_ref).split('.')[-1])}",
                    "actor": "account.admin",
                    "scopeField": f"event.{event}",
                }
            )
    for entry in fixture["signups"]:
        steps.append(
            {
                "op": "signupScoutForShowAndSellSlot",
                "step": f"signup-{_step_slug(entry['event'])}-{_step_slug(entry['slot'])}-{_step_slug(entry['profile'])}",
                "actor": f"account.{entry['profile']}",
                "scopeField": f"event.{entry['event']}",
            }
        )
    steps += [dict(entry) for entry in SINGLE_STEP_WRITES]
    for step in steps:
        step["idempotencyKey"] = idempotency_key_for(step["op"], lane, step["step"])
    seen: set[str] = set()
    for step in steps:
        key = step["idempotencyKey"]
        if key in seen:
            raise AssertionError(f"two writes share one idempotency address: {key}")
        seen.add(key)
    return tuple(steps)


def _actor_ref(step: Mapping[str, str]) -> str:
    return step.get("actorField") or step["actor"]


def stage_three_cleanup_canary(other_lane: str) -> dict[str, Any]:
    return {
        "acceptance": "SS-SM-11 lane cleanup canary",
        "summary": f"the row lane {other_lane} owns must still be present after this lane's teardown",
        "lane": other_lane,
        "kind": "canary",
        "table": show_and_sells_table(),
        "key": show_and_sell_models.event_metadata_key("canary-event-of-another-lane"),
    }


def stage_three_sweep_tokens(lane: str) -> tuple[str, ...]:
    return tuple(f"{kind}={lane}" for kind in (*stage_two.LANE_TOKEN_KINDS, "idem"))


SWEEP_TOKEN_ID_FIELDS: tuple[tuple[str, str], ...] = (("unit", "unit"), ("unit-campaign", "unit-campaign"))
SWEEP_TOKEN_REF_KINDS: tuple[tuple[str, str], ...] = (("profile", "profile."), ("campaign", "campaign."))


def stage_three_lane_tokens(
    fixture: Mapping[str, Any], ids: Mapping[str, str], keys: Sequence[str] = ()
) -> tuple[str, ...]:
    tokens: list[str] = []
    for kind, ref in SWEEP_TOKEN_ID_FIELDS:
        tokens.append(f"{kind}={_require_sweep_value(ids.get(ref, ''), ref)}")
    for kind, prefix in SWEEP_TOKEN_REF_KINDS:
        tokens += [
            f"{kind}={_require_sweep_value(ids.get(entry['ref'], ''), entry['ref'])}"
            for entry in _refs_with_prefix(fixture, prefix)
        ]
    tokens += [f"idem={key}" for key in keys]
    return tuple(dict.fromkeys(tokens))


def _require_sweep_value(value: str, ref: str) -> str:
    if not value or UNBOUND_KEY_MARKER in value:
        raise ValueError(
            f"the sweep token for {ref!r} has no bound value; the lane cannot name a row it never identified"
        )
    return value


def _refs_with_prefix(fixture: Mapping[str, Any], prefix: str) -> list[Mapping[str, Any]]:
    entries: list[Mapping[str, Any]] = []
    for section in ("profiles", "campaigns"):
        entries += [entry for entry in fixture[section].values() if str(entry["ref"]).startswith(prefix)]
    return entries


def assert_stage_three_cleanup_clean(rows: Iterable[Mapping[str, str]], *, strict: bool | None = None) -> None:
    try:
        stage_two.assert_cleanup_clean(rows, strict=strict)
    except StageTwoCleanupError as error:
        raise StageThreeCleanupError(str(error)) from error


def stage_three_ttl_expectation(now_epoch: int) -> dict[str, object]:
    return {"attribute": MARKER_TTL_ATTRIBUTE, "expiresAtEpoch": now_epoch + MARKER_TTL_SECONDS}


def ttl_gate_violations(rows: Iterable[Mapping[str, Any]]) -> list[str]:
    problems: list[str] = []
    for row in rows:
        row_class = str(row.get("class", ""))
        expiry = row.get(MARKER_TTL_ATTRIBUTE)
        if row_class in NEVER_EXPIRING_ROW_CLASSES and expiry is not None:
            problems.append(f"{row_class}: business rows never carry {MARKER_TTL_ATTRIBUTE}")
        if row_class == "marker" and expiry is None:
            problems.append(f"{row_class}: no {MARKER_TTL_ATTRIBUTE}, the row will never sweep")
    return problems


MARKER_SCOPE_ARGUMENT: dict[str, str] = {
    "createShowAndSell": "unitCampaignId",
    "updateShowAndSell": "showAndSellId",
    "cancelShowAndSell": "showAndSellId",
    "assignShowAndSellInventory": "showAndSellId",
    "upsertShowAndSellSlot": "showAndSellId",
    "deleteShowAndSellSlot": "showAndSellId",
    "signupScoutForShowAndSellSlot": "showAndSellId",
    "cancelShowAndSellSignup": "showAndSellId",
    "confirmShowAndSellWork": "showAndSellId",
    "removeUnitCampaignMembership": "unitCampaignId",
}

MARKER_TABLE_KEY: dict[str, str] = {
    **dict.fromkeys(STAGE_THREE_WRITES, "show_and_sells"),
    "removeUnitCampaignMembership": "unit_campaigns",
}

DEV_UNIT_CAMPAIGNS_TABLE = "kernelworx-unit-campaigns-ue1-dev"


def unit_campaigns_table() -> str:
    return os.environ.get("UNIT_CAMPAIGNS_TABLE_NAME") or DEV_UNIT_CAMPAIGNS_TABLE


MARKER_TABLE_NAMES: dict[str, Callable[[], str]] = {
    "show_and_sells": show_and_sells_table,
    "unit_campaigns": unit_campaigns_table,
}

STAGE_THREE_RESIDUE_READS: dict[str, tuple[str, ...]] = {
    "inventory": ("inventoryPositions", "scoutCustodyBalances", "inventoryMovements"),
    "orders": ("unitScoutCampaignOrders",),
    "order-fulfillments": ("orderFulfillments",),
    "show-and-sells": ("showAndSells",),
}

STAGE_THREE_CENSUS_DOCUMENTS: Mapping[str, str] = {**stage_two.STAGE_TWO_DOCUMENTS, **STAGE_THREE_DOCUMENTS}

STAGE_THREE_RESIDUE_SCOPES: dict[str, str] = {
    "inventory": "units",
    "orders": "pairs",
    "order-fulfillments": "orders",
    "show-and-sells": "units",
}

CENSUS_STATEMENT = re.compile(
    r"^(?P<document>[A-Za-z][A-Za-z0-9]*)(?: for (?P<scope>[^;]+))? answered (?P<rows>\d+) row\(s\)"
)

NO_ORDER_NOTE = (
    "unitScoutCampaignOrders answers no Order for this lane, and an Order id is the only key an "
    "orderFulfillments row can have"
)


def is_census_statement(statement: str) -> bool:
    text = str(statement or "").strip()
    if not text:
        return False
    clauses = [clause.strip() for clause in text.split(";")]
    return all(bool(CENSUS_STATEMENT.match(clause)) or clause == NO_ORDER_NOTE for clause in clauses)


def _scoped(statement: str, scope: str) -> str:
    document, _sep, count = statement.partition(" answered ")
    return f"{document} for {scope} answered {count}"


def _swept_table_key(table: str) -> str:
    name = str(table).lower()
    for key in sorted(STAGE_THREE_RESIDUE_READS, key=len, reverse=True):
        if key in name:
            return key
    return ""


def stage_three_residue_probe(
    transport: Callable[[str, Mapping[str, Any]], Mapping[str, Any]],
    unit_campaign_ids: Sequence[str],
    scout_campaign_ids: Sequence[str] = (),
    order_ids: Sequence[str] = (),
    *,
    reads: Mapping[str, tuple[str, ...]] | None = None,
    error_summaries: Callable[[Mapping[str, Any]], Sequence[Any]] | None = None,
) -> Callable[[str], str]:
    units = [str(item) for item in unit_campaign_ids if item]
    scouts = [str(item) for item in scout_campaign_ids if item]
    named_orders = sorted({str(item) for item in order_ids if item})
    reads = dict(STAGE_THREE_RESIDUE_READS if reads is None else reads)
    summarize = error_summaries or show_sell_graphql.error_summaries

    def read_rows(document: str, variables: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        try:
            body = transport(document, variables)
        except (
            show_sell_graphql.GraphQLError,
            http.client.HTTPException,
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
        ):
            return "", []
        if summarize(body):
            return "", []
        data = dict(body.get("data") or {}).get(document)
        items = data.get("items") if isinstance(data, Mapping) else data
        rows = [dict(row) for row in (items or []) if isinstance(row, Mapping)]
        return f"{document} answered {len(rows)} row(s)", rows

    def order_ids_of(pairs: Sequence[tuple[str, str]]) -> tuple[list[str], bool]:
        found = list(named_orders)
        ran = False
        for unit, scout in pairs:
            statement, rows = read_rows("unitScoutCampaignOrders", {"unitCampaignId": unit, "campaignId": scout})
            ran = ran or bool(statement)
            found += [str(row.get("orderId") or "") for row in rows]
        return sorted({item for item in found if item}), ran

    def probe(table: str) -> str:
        key = _swept_table_key(table)
        if not key:
            return ""
        answers: list[str] = []
        pairs = [(unit, scout) for unit in units for scout in scouts]
        for document in reads[key]:
            if STAGE_THREE_RESIDUE_SCOPES[key] == "units":
                for unit in units:
                    statement, _rows = read_rows(document, {"unitCampaignId": unit})
                    if statement:
                        answers.append(_scoped(statement, unit))
            elif STAGE_THREE_RESIDUE_SCOPES[key] == "pairs":
                for unit, scout in pairs:
                    statement, _rows = read_rows(document, {"unitCampaignId": unit, "campaignId": scout})
                    if statement:
                        answers.append(_scoped(statement, f"{unit}/{scout}"))
            else:
                ids, ran = order_ids_of(pairs)
                if not ids:
                    if not ran:
                        continue
                    answers.append(NO_ORDER_NOTE)
                for order_id in ids:
                    statement, _rows = read_rows(document, {"orderId": order_id})
                    if statement:
                        answers.append(_scoped(statement, f"Order {order_id}"))
        return "; ".join(answers)

    return probe


def stage_three_residue_census(
    transport: Callable[[str, Mapping[str, Any]], Mapping[str, Any]],
    unit_campaign_ids: Sequence[str],
    scout_campaign_ids: Sequence[str] = (),
    order_ids: Sequence[str] = (),
    *,
    reads: Mapping[str, tuple[str, ...]] | None = None,
    error_summaries: Callable[[Mapping[str, Any]], Sequence[Any]] | None = None,
) -> dict[str, str]:
    probe = stage_three_residue_probe(
        transport,
        unit_campaign_ids,
        scout_campaign_ids,
        order_ids,
        reads=reads,
        error_summaries=error_summaries,
    )
    return {table: probe(key) for key, tables in STAGE_THREE_RESIDUE_TABLES.items() for table in tables}


STAGE_THREE_RESIDUE_TABLES: dict[str, tuple[str, ...]] = {
    "inventory": ("kernelworx-inventory-ue1-dev",),
    "orders": ("kernelworx-orders-ue1-dev",),
    "order-fulfillments": ("kernelworx-order-fulfillments-ue1-dev",),
    "show-and-sells": ("kernelworx-show-and-sells-ue1-dev",),
}


def plan_row_address(row: Mapping[str, Any]) -> tuple[str, str, str]:
    key = dict(row.get("key") or {})
    return (str(row.get("table") or ""), str(key.get("pk", "")), str(key.get("sk", "")))


def derived_marker_address(row: Mapping[str, Any], *, ids: Mapping[str, str]) -> tuple[str, str, str]:
    operation = str(row.get("operation") or "")
    if operation not in MARKER_TABLE_KEY:
        raise ValueError(f"{operation or '<no operation>'}: not a Stage 3 idempotent write, so no marker address")
    table_key = MARKER_TABLE_KEY[operation]
    actor_ref = str(row.get("actorField") or "")
    scope = str(row.get("scopeField") or "")
    actor = str(ids.get(actor_ref, ""))
    if not actor:
        raise ValueError(f"marker {row.get('idempotencyKey')}: actor ref {actor_ref or '<none>'!r} is unbound")
    if not scope:
        raise ValueError(f"marker {row.get('idempotencyKey')}: no scope to address the marker with")
    if UNBOUND_KEY_MARKER in scope:
        raise ValueError(f"marker {row.get('idempotencyKey')}: scope {scope!r} is a placeholder, not an id")
    key = str(row.get("idempotencyKey") or "")
    if not key:
        raise ValueError(f"{operation}: no idempotencyKey to address the marker with")
    marker = mutations.marker_keys(
        table_key=table_key,
        table_name=MARKER_TABLE_NAMES[table_key](),
        actor_id=actor,
        operation=operation,
        scope=scope,
        idempotency_key=key,
    )
    return (marker.table_name, marker.pk, marker.sk)


class WriteLedger:
    def __init__(self, lane: str) -> None:
        self.lane = lane
        self.records: list[dict[str, str]] = []

    def record(self, *, field: str, actor: str, variables: Mapping[str, Any]) -> None:
        if field not in MARKER_SCOPE_ARGUMENT:
            raise ValueError(f"{field}: not a Stage 3 idempotent write, so it has no marker to clean")
        if not actor:
            raise ValueError(f"{field}: the lane recorded a write with no identity behind it")
        payload = dict(variables.get("input") or {})
        scope_argument = MARKER_SCOPE_ARGUMENT[field]
        scope = str(payload.get(scope_argument) or "")
        if not scope:
            raise ValueError(f"{field}: the payload sent no {scope_argument}, so its marker has no scope")
        key = _idempotency_key_of(payload)
        if not key:
            raise ValueError(f"{field}: the lane sent an idempotent write with no idempotencyKey")
        mutations.marker_sort_key(key)
        self.records.append(
            {
                "operation": field,
                "actor": actor,
                "scope": scope,
                "idempotencyKey": key,
                "tableKey": MARKER_TABLE_KEY[field],
            }
        )

    def keys(self) -> tuple[str, ...]:
        return tuple(record["idempotencyKey"] for record in self.records)

    def marker_rows(self, ids: Mapping[str, str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for record in self.records:
            actor_ref = record["actor"]
            actor = str(ids.get(actor_ref, "")) or f"<{actor_ref}>"
            rows.append(
                _marker_row_from_record(
                    record,
                    lane=self.lane,
                    actor=actor,
                    table=MARKER_TABLE_NAMES[record["tableKey"]](),
                )
            )
        return rows


def _idempotency_key_of(payload: Mapping[str, Any]) -> str:
    nested = payload.get("idempotency")
    if isinstance(nested, Mapping):
        return str(nested.get("idempotencyKey") or "")
    return str(payload.get("idempotencyKey") or "")


def _marker_row_from_record(record: Mapping[str, str], *, lane: str, actor: str, table: str) -> dict[str, Any]:
    operation, key, scope = record["operation"], record["idempotencyKey"], record["scope"]
    if UNBOUND_KEY_MARKER in actor:
        address = {"pk": f"IDEM#{actor}#{operation}#{scope}", "sk": f"IDEM#{key}"}
    else:
        marker = mutations.marker_keys(
            table_key=record["tableKey"],
            table_name=table,
            actor_id=actor,
            operation=operation,
            scope=scope,
            idempotency_key=key,
        )
        address = {"pk": marker.pk, "sk": marker.sk}
    return {
        "acceptance": "API-FIX-03",
        "summary": (
            f"delete the {operation} marker this lane wrote with key {key}; the table's TTL would sweep it "
            f"after {MARKER_TTL_SECONDS // 3600} hours, and a lane that waits for the TTL has not cleaned"
        ),
        "lane": lane,
        "kind": "marker",
        "table": table,
        "key": address,
        "idempotencyKey": key,
        "operation": operation,
        "actorField": record["actor"],
        "scopeField": scope,
        "recorded": True,
    }


def stage_three_selection_violations(sdl: str) -> list[str]:
    types = stage_two._type_member_map(sdl)
    violations: list[str] = []
    for document in STAGE_THREE_DOCUMENTS.values():
        root = "Mutation" if document.startswith("mutation") else "Query"
        stage_two._check_selections(stage_two._selection_tree(document), root, types, "", violations)
    return violations


def stage_three_contract_violations(sdl: str) -> list[str]:
    violations: list[str] = []
    for field, document in STAGE_THREE_DOCUMENTS.items():
        if not (stage_two._field_exists(sdl, "Query", field) or stage_two._field_exists(sdl, "Mutation", field)):
            violations.append(f"{field}: the SDL declares no such field")
            continue
        declared = stage_two._field_arguments(sdl, "Query", field) | stage_two._field_arguments(sdl, "Mutation", field)
        extra = sorted(stage_two._document_arguments(document, field) - declared)
        if extra:
            violations.append(f"{field}: the document sends {extra}, the SDL declares {sorted(declared)}")
    for field, (_builder, type_name) in _BUILDERS.items():
        members = stage_two._input_member_names(sdl, type_name)
        if not members:
            violations.append(f"{field}: the SDL declares no input type {type_name}")
            continue
        sample = _SAMPLES[type_name]
        unknown = sorted(key for key in sample if key not in members)
        if unknown:
            violations.append(f"{field}: the payload sends {unknown}, {type_name} declares {sorted(members)}")
    return violations


def missing_stage_three_endpoints(sdl: str) -> list[str]:
    return [
        field
        for field in (*STAGE_THREE_WRITES, *STAGE_THREE_READS)
        if not (stage_two._field_exists(sdl, "Mutation", field) or stage_two._field_exists(sdl, "Query", field))
    ]


def stage_three_fields_in_schema(schema: Mapping[str, Any]) -> list[str]:
    root = schema.get("__schema") or {}
    declared: set[str] = set()
    for root_type in ("queryType", "mutationType"):
        for field in (root.get(root_type) or {}).get("fields") or []:
            declared.add(str(field.get("name", "")))
    return [field for field in (*STAGE_THREE_WRITES, *STAGE_THREE_READS) if field in declared]
