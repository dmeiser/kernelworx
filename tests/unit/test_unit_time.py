"""Unit tests for the e2e suite's wall-clock/UTC helpers (``tests/e2e/utils/unit_time.py``).

The helpers are the Python mirror of ``frontend/src/lib/zoneTime.ts``: the
Show & Sell page objects resolve ISO instants through them in the UNIT's
timezone (never the browser's), and the DST semantics under test are the ones
the frontend helper documents — a spring-forward wall time is refused, an
ambiguous fall-back time resolves to its first (DST) occurrence.  The anchored
window helpers (``single_day_active_window`` / ``longest_single_day_window``)
are exercised at the near-midnight and last-minute edges that make the
single-day model awkward, plus the DST-gap instant that must fail loudly.

Run standalone without the repo's 100%-coverage gate (the addopts cover
``src/`` only): ``uv run pytest tests/unit/test_unit_time.py --no-cov``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from tests.e2e.utils.unit_time import (
    DEFAULT_UNIT_TIMEZONE,
    day_wall_instant,
    format_window,
    iso_from_wall,
    local_date,
    local_time,
    longest_single_day_window,
    require_single_day,
    require_slot_on_event_date,
    single_day_active_window,
    wall_parts,
)

#: A UTC-minus zone (US Eastern) and two UTC-plus zones (Central European,
#: Australian) — the spring-forward and fall-back dates differ per hemisphere,
#: so the gap/ambiguity cases are pinned per zone, not shared.
NY = "America/New_York"
BERLIN = "Europe/Berlin"
SYDNEY = "Australia/Sydney"

#: The en dash (U+2013) the window text joins its endpoints with — the same
#: character the production formatter uses.
_EN_DASH = "\u2013"


def _parse(instant: str) -> datetime:
    """Parse an ISO instant (``Z`` suffix) as UTC-aware for comparisons."""
    return datetime.fromisoformat(instant.replace("Z", "+00:00"))


class TestDefaultTimezone:
    def test_default_is_the_seeded_unit_zone(self) -> None:
        """The page objects' default must stay the zone the e2e units are seeded with."""
        assert DEFAULT_UNIT_TIMEZONE == "America/New_York"
        assert ZoneInfo(DEFAULT_UNIT_TIMEZONE) is not None


class TestWallParts:
    def test_utc_minus_zone_can_roll_the_calendar_date_back(self) -> None:
        """03:30Z is still the previous day in New York (EDT, UTC-4)."""
        assert wall_parts("2026-09-12T03:30:00Z", NY) == ("2026-09-11", "23:30")

    def test_utc_plus_zone_can_roll_the_calendar_date_forward(self) -> None:
        """23:30Z is already the next morning in Sydney (UTC+10)."""
        assert wall_parts("2026-09-12T23:30:00Z", SYDNEY) == ("2026-09-13", "09:30")

    def test_midnight_renders_zero_zero(self) -> None:
        """The dialog's time fields are 24-hour; midnight is ``00:00``, not ``24:00``."""
        assert local_time("2026-09-12T04:00:00Z", NY) == "00:00"
        assert local_date("2026-09-12T04:00:00Z", NY) == "2026-09-12"

    def test_z_and_offset_suffixes_parse_identically(self) -> None:
        """``Z`` and ``+00:00`` are the same instant — both suffixes must work."""
        assert wall_parts("2026-09-12T08:00:00Z", NY) == wall_parts("2026-09-12T08:00:00+00:00", NY)

    def test_local_accessors_agree_with_wall_parts(self) -> None:
        """``local_date``/``local_time`` are the two halves of ``wall_parts``."""
        iso = "2026-09-12T16:45:00Z"
        date, time = wall_parts(iso, NY)
        assert local_date(iso, NY) == date
        assert local_time(iso, NY) == time


class TestIsoFromWall:
    def test_resolves_a_normal_wall_time_in_the_zone(self) -> None:
        """08:00 on a September day is EDT (UTC-4) — the instant reflects the DST offset."""
        assert iso_from_wall("2026-09-12", "08:00", NY) == "2026-09-12T12:00:00Z"

    def test_round_trips_with_wall_parts(self) -> None:
        """A wall-clock pair survives the instant round trip unchanged (outside DST edges)."""
        instant = iso_from_wall("2026-09-12", "14:30", BERLIN)
        assert wall_parts(instant, BERLIN) == ("2026-09-12", "14:30")

    @pytest.mark.parametrize(
        ("date_str", "time_str", "zone"),
        [
            # US: the second Sunday of March springs forward at 02:00 local.
            ("2026-03-08", "02:30", NY),
            # EU: the last Sunday of March springs forward at 02:00 local.
            ("2026-03-29", "02:30", BERLIN),
            # Southern hemisphere: the first Sunday of October springs forward at 02:00 local.
            ("2026-10-04", "02:30", SYDNEY),
        ],
    )
    def test_spring_forward_gap_is_refused(self, date_str: str, time_str: str, zone: str) -> None:
        """A wall time inside the spring-forward hour does not exist and must raise loudly.

        The frontend refuses the same input ("Enter a valid start time."), so a
        test that fed a gap time here would hang on a validation alert instead
        of failing fast — the helper raises so the suite never does.
        """
        with pytest.raises(ValueError, match="spring-forward gap"):
            iso_from_wall(date_str, time_str, zone)

    @pytest.mark.parametrize(
        ("date_str", "time_str", "zone", "expected"),
        [
            # US fall-back: 01:30 is ambiguous; the FIRST occurrence is EDT (UTC-4).
            ("2026-11-01", "01:30", NY, "2026-11-01T05:30:00Z"),
            # EU fall-back: 02:30 is ambiguous; the FIRST occurrence is CEST (UTC+2).
            ("2026-10-25", "02:30", BERLIN, "2026-10-25T00:30:00Z"),
            # Australian fall-back: 02:30 is ambiguous; the FIRST occurrence is
            # the UTC+11 DST offset — and it lands on the PREVIOUS UTC day.
            ("2026-04-05", "02:30", SYDNEY, "2026-04-04T15:30:00Z"),
        ],
    )
    def test_fall_back_ambiguous_time_resolves_to_first_occurrence(
        self, date_str: str, time_str: str, zone: str, expected: str
    ) -> None:
        """An ambiguous fall-back wall time resolves to its first (DST) occurrence.

        The second occurrence would be one hour LATER in UTC (the standard-time
        offset is smaller in the northern hemisphere, larger in the south), so
        pinning the exact instant distinguishes first from second occurrence.
        """
        instant = iso_from_wall(date_str, time_str, zone)
        assert instant == expected
        # The resolved instant still reads back as the requested wall time.
        assert wall_parts(instant, zone) == (date_str, time_str)

    @pytest.mark.parametrize(
        ("date_str", "time_str"),
        [("not-a-date", "08:00"), ("2026-13-45", "08:00"), ("2026-09-12", "25:00"), ("2026-09-12", "9")],
    )
    def test_unparseable_wall_clock_raises(self, date_str: str, time_str: str) -> None:
        """Garbage in raises ValueError — the suites must never seed an unparseable window."""
        with pytest.raises(ValueError):
            iso_from_wall(date_str, time_str, NY)


class TestFormatWindow:
    def test_same_day_window_collapses_the_date(self) -> None:
        """A same-day window shows one date plus both 12-hour endpoints."""
        assert format_window("2026-03-01T14:00:00Z", "2026-03-01T22:00:00Z", NY) == (
            f"Mar 1, 2026, 9:00 AM {_EN_DASH} 5:00 PM"
        )

    def test_cross_day_window_keeps_both_dates(self) -> None:
        """A window crossing days repeats the date on the end so legacy rows stay unambiguous."""
        # 22:00Z is 17:00 on Mar 1 in New York; 06:00Z on Mar 2 is 01:00 on Mar 2 —
        # a genuine calendar-day crossing in the zone.
        assert format_window("2026-03-01T22:00:00Z", "2026-03-02T06:00:00Z", NY) == (
            f"Mar 1, 2026, 5:00 PM {_EN_DASH} Mar 2, 2026, 1:00 AM"
        )

    def test_midnight_and_noon_render_as_12(self) -> None:
        """The 12-hour clock renders midnight 12:00 AM and noon 12:00 PM, never 0/24."""
        assert format_window("2026-03-01T05:00:00Z", "2026-03-01T16:30:00Z", NY) == (
            f"Mar 1, 2026, 12:00 AM {_EN_DASH} 11:30 AM"
        )
        assert format_window("2026-03-01T16:00:00Z", "2026-03-01T22:00:00Z", NY) == (
            f"Mar 1, 2026, 11:00 AM {_EN_DASH} 5:00 PM"
        )
        assert format_window("2026-03-01T17:00:00Z", "2026-03-01T22:30:00Z", NY) == (
            f"Mar 1, 2026, 12:00 PM {_EN_DASH} 5:30 PM"
        )

    def test_same_day_vs_cross_day_decided_in_the_zone_not_utc(self) -> None:
        """The collapse decision uses the zone's calendar dates, not the UTC instants'."""
        # 2026-09-15T04:30Z and 2026-09-16T02:00Z are different UTC days but
        # both fall on 2026-09-15 in New York (EDT) — the window must collapse.
        assert format_window("2026-09-15T04:30:00Z", "2026-09-16T02:00:00Z", NY) == (
            f"Sep 15, 2026, 12:30 AM {_EN_DASH} 10:00 PM"
        )


class TestRequireSingleDay:
    def test_same_local_day_passes_across_a_utc_day_boundary(self) -> None:
        """One Sydney calendar day spans two UTC days; the guard looks at the zone's dates."""
        # 2026-09-15T14:30Z and 2026-09-16T13:00Z are both 2026-09-16 in Sydney.
        require_single_day("2026-09-15T14:30:00Z", "2026-09-16T13:00:00Z", SYDNEY)

    def test_cross_day_window_raises(self) -> None:
        """A window crossing midnight in the zone cannot be expressed by the dialog."""
        # Same UTC date, different New York dates (23:30 -> 00:30 the next day).
        with pytest.raises(ValueError, match="single-day"):
            require_single_day("2026-03-01T04:30:00Z", "2026-03-01T05:30:00Z", NY)

    def test_reversed_cross_day_window_raises(self) -> None:
        """The guard compares dates, not order — the reversed pair is refused too."""
        with pytest.raises(ValueError, match="single-day"):
            require_single_day("2026-03-01T05:30:00Z", "2026-03-01T04:30:00Z", NY)


class TestRequireSlotOnEventDate:
    """A slot's time-only inputs inherit the event's date; off-date instants must fail loudly."""

    EVENT = "2026-09-15T12:00:00Z"  # 2026-09-15 in New York

    def test_slot_fully_on_the_event_date_passes(self) -> None:
        require_slot_on_event_date("2026-09-15T14:00:00Z", "2026-09-15T20:00:00Z", self.EVENT, NY)

    def test_slot_start_off_the_event_date_raises(self) -> None:
        with pytest.raises(ValueError, match="inherit the event's date"):
            require_slot_on_event_date("2026-09-14T03:00:00Z", "2026-09-15T20:00:00Z", self.EVENT, NY)

    def test_slot_end_off_the_event_date_raises(self) -> None:
        with pytest.raises(ValueError, match="inherit the event's date"):
            require_slot_on_event_date("2026-09-15T14:00:00Z", "2026-09-17T05:00:00Z", self.EVENT, NY)

    def test_message_names_the_event_date_and_zone(self) -> None:
        with pytest.raises(ValueError) as exc_info:
            require_slot_on_event_date("2026-09-14T03:00:00Z", "2026-09-14T04:00:00Z", self.EVENT, NY)
        message = str(exc_info.value)
        assert "2026-09-15" in message
        assert NY in message


class TestDayWallInstant:
    @pytest.mark.parametrize("offset", [-1, 0, 1])
    def test_offset_counts_whole_days_in_the_zone(self, offset: int) -> None:
        """``day_offset`` is relative to the ZONE's today, so yesterday/tomorrow never straddle midnight."""
        zone_today = datetime.now(ZoneInfo(NY)).date()
        expected_day = (zone_today + timedelta(days=offset)).strftime("%Y-%m-%d")
        instant = day_wall_instant(NY, offset, "09:00")
        assert local_date(instant, NY) == expected_day
        assert local_time(instant, NY) == "09:00"
        # The instant round-trips through the wall-clock decomposition.
        assert wall_parts(instant, NY) == (expected_day, "09:00")

    def test_yesterday_is_strictly_past_and_tomorrow_strictly_future(self) -> None:
        """The anchors are whole calendar days: no endpoint lands on the zone's today."""
        zone_today = datetime.now(ZoneInfo(NY)).date().strftime("%Y-%m-%d")
        assert local_date(day_wall_instant(NY, -1, "23:59"), NY) < zone_today
        assert local_date(day_wall_instant(NY, 1, "00:01"), NY) > zone_today


class TestSingleDayActiveWindow:
    NOW_UTC = datetime(2026, 9, 15, 18, 0, tzinfo=timezone.utc)  # 14:00 EDT on 2026-09-15

    def test_window_opens_in_the_past_and_closes_three_hours_ahead(self) -> None:
        """now-5min .. now+3h, both on one calendar date, ACTIVE immediately."""
        assert single_day_active_window(NY, self.NOW_UTC) == (
            "2026-09-15T17:55:00Z",
            "2026-09-15T21:00:00Z",
        )

    def test_now_lands_inside_the_window(self) -> None:
        """The clock-skew contract: the server's now is inside [start, end)."""
        start, end = single_day_active_window(NY, self.NOW_UTC)
        assert _parse(start) <= self.NOW_UTC < _parse(end)

    def test_window_is_always_single_day(self) -> None:
        """The returned pair always passes the single-day guard — the dialog can express it."""
        require_single_day(*single_day_active_window(NY, self.NOW_UTC), NY)

    def test_start_clamps_to_now_when_five_minutes_back_crosses_midnight(self) -> None:
        """00:03 local: now-5min would be yesterday, so the window opens AT now instead."""
        now = datetime(2026, 9, 15, 4, 3, tzinfo=timezone.utc)  # 00:03 EDT on 2026-09-15
        start, end = single_day_active_window(NY, now)
        assert (start, end) == ("2026-09-15T04:03:00Z", "2026-09-15T07:03:00Z")
        assert local_time(start, NY) == "00:03"
        assert local_date(start, NY) == local_date(end, NY) == "2026-09-15"

    def test_end_clamps_to_2359_when_three_hours_ahead_crosses_midnight(self) -> None:
        """22:30 local: now+3h would be tomorrow, so the window closes at 23:59 the same day."""
        now = datetime(2026, 9, 15, 2, 30, tzinfo=timezone.utc)  # 22:30 EDT on 2026-09-14
        start, end = single_day_active_window(NY, now)
        assert (start, end) == ("2026-09-15T02:25:00Z", "2026-09-15T03:59:00Z")
        assert local_time(end, NY) == "23:59"
        # Both endpoints stay on the ZONE's day even though the UTC dates rolled over.
        assert local_date(start, NY) == local_date(end, NY) == "2026-09-14"

    def test_last_minute_of_the_day_raises(self) -> None:
        """23:59 local: no single-day window can contain now — fail loudly, never mis-shape."""
        now = datetime(2026, 9, 15, 3, 59, 30, tzinfo=timezone.utc)  # 23:59 EDT on 2026-09-14
        with pytest.raises(RuntimeError, match="last minute"):
            single_day_active_window(NY, now)

    def test_wall_time_in_a_dst_gap_raises(self) -> None:
        """03:00 EDT right after the spring-forward jump: now-5min is 02:55, which does not exist."""
        now = datetime(2026, 3, 8, 7, 0, tzinfo=timezone.utc)  # 03:00 EDT on 2026-03-08
        with pytest.raises(RuntimeError, match="DST gap"):
            single_day_active_window(NY, now)


class TestLongestSingleDayWindow:
    NOW_UTC = datetime(2026, 9, 15, 18, 0, tzinfo=timezone.utc)  # 14:00 EDT on 2026-09-15

    def test_returns_the_full_zone_day(self) -> None:
        """00:00..23:59 on the zone's today — the longest text the card's window line can carry."""
        assert longest_single_day_window(NY, self.NOW_UTC) == (
            "2026-09-15T04:00:00Z",
            "2026-09-16T03:59:00Z",
        )

    def test_both_endpoints_share_the_zone_day_not_the_utc_day(self) -> None:
        """The 23:59 endpoint lands on the NEXT UTC day while staying on today locally."""
        start, end = longest_single_day_window(NY, self.NOW_UTC)
        assert local_date(start, NY) == local_date(end, NY) == "2026-09-15"
        assert (local_time(start, NY), local_time(end, NY)) == ("00:00", "23:59")

    def test_window_contains_now_at_every_hour_but_the_last(self) -> None:
        """The ACTIVE-at-any-hour contract the layout-stress tests rely on."""
        start, end = longest_single_day_window(NY, self.NOW_UTC)
        assert _parse(start) <= self.NOW_UTC < _parse(end)

    def test_last_minute_of_the_day_raises(self) -> None:
        """23:59 local: even the full day cannot stay ACTIVE — fail loudly."""
        now = datetime(2026, 9, 15, 3, 59, 30, tzinfo=timezone.utc)  # 23:59 EDT on 2026-09-14
        with pytest.raises(RuntimeError, match="last minute"):
            longest_single_day_window(NY, now)
