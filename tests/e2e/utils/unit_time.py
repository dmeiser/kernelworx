"""Wall-clock/UTC conversions in the unit's IANA timezone for the e2e suite.

The Python mirror of ``frontend/src/lib/zoneTime.ts`` (the single-day Show &
Sell model): the Create Show & Sell dialog enters the event date once plus a
start/end time, the Add/Edit Slot dialogs enter time-only start/end that
inherit the event's date, and a slot card's readable identity is its
start–end window text.  The Show & Sell page objects use these helpers to
turn the ISO instants under test into the wall-clock strings the dialogs
consume — resolved in the UNIT's timezone, never the browser's — and to
render the same window text the UI shows.

DST edge semantics mirror the frontend helper:

* an ambiguous fall-back time resolves to its first (DST) occurrence;
* a wall time that does not exist (a spring-forward gap) raises loudly —
  the frontend refuses it with "Enter a valid start time.", so a test that
  fed one here would hang on a validation alert instead of failing fast.

The anchored-window helpers keep the suites deterministic in any runner
timezone: the single-day dialog cannot express a window that crosses
midnight in the unit's zone, so every seeded window is anchored to a whole
calendar day instead of a now-relative offset that could straddle one.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

#: The timezone every e2e Show & Sell unit is seeded with (the unit Settings
#: tab's *Timezone* field).  The page objects default to it; a suite that
#: seeds a different zone passes it explicitly.
DEFAULT_UNIT_TIMEZONE: str = "America/New_York"

#: The en dash the window text joins its two endpoints with (U+2013), the
#: same character ``frontend/src/lib/zoneTime.ts`` uses.
_WINDOW_DASH: str = "–"

#: The English month abbreviations the ``en-US`` date formatter emits.
_MONTHS: tuple[str, ...] = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def _parse_utc(iso: str) -> datetime:
    """Parse an ISO instant (``Z`` or ``+00:00`` suffix) as UTC-aware."""
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def wall_parts(iso: str, time_zone: str) -> tuple[str, str]:
    """The calendar date and time-of-day an instant falls on in *time_zone*.

    Args:
        iso: An ISO UTC instant (e.g. ``2026-09-12T08:00:00Z``).
        time_zone: The IANA timezone the wall clock renders in.

    Returns:
        ``(date, time)`` — ``YYYY-MM-DD`` and ``HH:MM`` (24-hour, midnight
        renders ``00:00``).
    """
    local = _parse_utc(iso).astimezone(ZoneInfo(time_zone))
    return local.strftime("%Y-%m-%d"), local.strftime("%H:%M")


def local_date(iso: str, time_zone: str) -> str:
    """The ``YYYY-MM-DD`` calendar date *iso* falls on in *time_zone*."""
    return wall_parts(iso, time_zone)[0]


def local_time(iso: str, time_zone: str) -> str:
    """The ``HH:MM`` time-of-day *iso* shows in *time_zone*."""
    return wall_parts(iso, time_zone)[1]


def iso_from_wall(date_str: str, time_str: str, time_zone: str) -> str:
    """The ISO UTC instant for a wall-clock ``YYYY-MM-DD`` + ``HH:MM`` pair.

    The two-pass resolution matches ``instantFromWallClock``: the zone
    offset at the naive guess can differ from the offset at the true
    instant across a DST boundary, so the guess is corrected twice and the
    result read back.  An ambiguous fall-back time resolves to its first
    (DST) occurrence.

    Args:
        date_str: ``YYYY-MM-DD``.
        time_str: ``HH:MM`` (24-hour).
        time_zone: The IANA timezone the wall clock belongs to.

    Returns:
        The ``%Y-%m-%dT%H:%M:%SZ`` UTC instant.

    Raises:
        ValueError: When either part is unparseable or the wall time does
            not exist in the zone (a spring-forward gap).
    """
    zone = ZoneInfo(time_zone)
    try:
        naive = datetime.strptime(f"{date_str}T{time_str}", "%Y-%m-%dT%H:%M")
    except ValueError as exc:
        raise ValueError(f"{date_str!r} {time_str!r} is not a wall-clock date/time: {exc}") from exc
    instant = naive.replace(tzinfo=zone).astimezone(timezone.utc)
    read_back = instant.astimezone(zone)
    if (read_back.year, read_back.month, read_back.day, read_back.hour, read_back.minute) != (
        naive.year,
        naive.month,
        naive.day,
        naive.hour,
        naive.minute,
    ):
        raise ValueError(f"{date_str} {time_str} does not exist in {time_zone} (spring-forward gap)")
    return instant.strftime("%Y-%m-%dT%H:%M:%SZ")


def _date_text(local: datetime) -> str:
    """The ``en-US`` short-month date text ("Jan 15, 2026")."""
    return f"{_MONTHS[local.month - 1]} {local.day}, {local.year}"


def _time_text(local: datetime) -> str:
    """The ``en-US`` 12-hour clock text ("9:00 AM"; midnight "12:00 AM")."""
    hour12 = local.hour % 12 or 12
    meridiem = "AM" if local.hour < 12 else "PM"
    return f"{hour12}:{local.minute:02d} {meridiem}"


def format_window(start_iso: str, end_iso: str, time_zone: str) -> str:
    """The readable window text — the exact mirror of ``formatWindowInTimezone``.

    A same-day window collapses its date ("Mar 1, 2026, 9:00 AM – 5:00 PM");
    a window crossing days keeps both endpoints' dates so legacy multi-day
    records still read unambiguously.  This is the slot card's identity and
    the opportunities page's slot-row key.

    Args:
        start_iso: The window's start instant.
        end_iso: The window's end instant.
        time_zone: The IANA timezone the text renders in.

    Returns:
        The formatted window string.
    """
    zone = ZoneInfo(time_zone)
    start_local = _parse_utc(start_iso).astimezone(zone)
    end_local = _parse_utc(end_iso).astimezone(zone)
    start_text = f"{_date_text(start_local)}, {_time_text(start_local)}"
    if start_local.date() == end_local.date():
        return f"{start_text} {_WINDOW_DASH} {_time_text(end_local)}"
    end_text = f"{_date_text(end_local)}, {_time_text(end_local)}"
    return f"{start_text} {_WINDOW_DASH} {end_text}"


def require_single_day(start_iso: str, end_iso: str, time_zone: str) -> None:
    """Refuse a window whose endpoints fall on different calendar dates.

    The create dialog expresses one date plus a start/end time, so a window
    crossing midnight in the unit's zone cannot be created through it.  The
    suites anchor their windows to whole days instead (see
    :func:`day_wall_instant`); this guard makes any accidental multi-day
    instant pair fail loudly at the call site.

    Raises:
        ValueError: When the two instants fall on different dates.
    """
    if local_date(start_iso, time_zone) != local_date(end_iso, time_zone):
        raise ValueError(
            f"Show & Sell events are single-day: {start_iso} and {end_iso} fall on different "
            f"calendar dates in {time_zone}; the create dialog cannot express this window"
        )


def require_slot_on_event_date(start_iso: str, end_iso: str, event_start_iso: str, time_zone: str) -> None:
    """Refuse a slot window that does not fall entirely on the event's date.

    A new slot's time-only inputs inherit the event's date, so the stored
    slot always lands on that date; a caller whose instants fall on a
    different date would silently create a different window.  Fails loudly
    instead.

    Raises:
        ValueError: When either endpoint falls off the event's calendar date.
    """
    event_date = local_date(event_start_iso, time_zone)
    if local_date(start_iso, time_zone) != event_date or local_date(end_iso, time_zone) != event_date:
        raise ValueError(
            f"New slots inherit the event's date ({event_date} in {time_zone}): the slot window "
            f"{start_iso}–{end_iso} falls off it and cannot be created through the time-only dialog"
        )


def day_wall_instant(time_zone: str, day_offset: int, wall_time: str) -> str:
    """The ISO UTC instant of *wall_time* on today±*day_offset* in *time_zone*.

    ``day_offset`` is relative to the zone's own today (``0`` today, ``1``
    tomorrow, ``-1`` yesterday), so "yesterday" always means a whole calendar
    day strictly in the past and "tomorrow" strictly in the future — the
    deterministic anchors the single-day dialog forces the suites onto.

    Args:
        time_zone: The IANA timezone the day is counted in.
        day_offset: Whole days from the zone's today.
        wall_time: ``HH:MM`` on that day.

    Returns:
        The ``%Y-%m-%dT%H:%M:%SZ`` UTC instant.
    """
    zone_today = datetime.now(ZoneInfo(time_zone)).date() + timedelta(days=day_offset)
    return iso_from_wall(zone_today.strftime("%Y-%m-%d"), wall_time, time_zone)


def _anchor_moment(time_zone: str, now: datetime | None) -> datetime:
    """The aware *now* in *time_zone* (wall-clock components, tz attached)."""
    moment = (now if now is not None else datetime.now(timezone.utc)).astimezone(ZoneInfo(time_zone))
    return moment.replace(second=0, microsecond=0)


def single_day_active_window(time_zone: str, now: datetime | None = None) -> tuple[str, str]:
    """An ACTIVE single-day window around *now*: ``now−5min .. min(now+3h, 23:59)``.

    The window opens a few minutes in the PAST (clock-skew-proof: the
    server's ``now`` lands inside ``[start, end)``) and closes either three
    hours ahead or at the zone's 23:59, whichever comes first, so the event
    is ACTIVE immediately and the window stays on one calendar date — the
    shape the single-day create dialog can express.

    Args:
        time_zone: The IANA timezone the day is counted in.
        now: The reference instant (defaults to the current UTC time).

    Returns:
        ``(start_iso, end_iso)`` — both whole-minute ``%Y-%m-%dT%H:%M:%SZ``.

    Raises:
        RuntimeError: When *now* falls in the zone's last minute (no
            single-day window can contain it) or an endpoint's wall time
            falls in a DST spring-forward gap.  Both are hour-scale-per-year
        edges; re-run the suite.
    """
    moment = _anchor_moment(time_zone, now)
    start = moment - timedelta(minutes=5)
    if start.date() != moment.date():
        start = moment
    end = moment + timedelta(hours=3)
    if end.date() != moment.date():
        end = moment.replace(hour=23, minute=59)
    if end <= moment:
        raise RuntimeError(
            f"single_day_active_window: {moment.isoformat()} falls in the last minute of the "
            f"{time_zone} day — no single-day window can be ACTIVE now; re-run the suite"
        )
    try:
        return (
            iso_from_wall(start.strftime("%Y-%m-%d"), start.strftime("%H:%M"), time_zone),
            iso_from_wall(end.strftime("%Y-%m-%d"), end.strftime("%H:%M"), time_zone),
        )
    except ValueError as exc:
        raise RuntimeError(
            f"single_day_active_window: wall time in a DST gap near {moment.isoformat()}: {exc}"
        ) from exc


def longest_single_day_window(time_zone: str, now: datetime | None = None) -> tuple[str, str]:
    """The longest ACTIVE window the single-day model can render: ``00:00–23:59`` today.

    The layout-stress tests want the most text the event card's window line
    can carry; under the single-day model that is a full-day window on the
    zone's today, which contains *now* (ACTIVE) at every hour but the last.

    Args:
        time_zone: The IANA timezone the day is counted in.
        now: The reference instant (defaults to the current UTC time).

    Returns:
        ``(start_iso, end_iso)`` — ``00:00`` and ``23:59`` on today.

    Raises:
        RuntimeError: When *now* falls in the zone's last minute.
    """
    moment = _anchor_moment(time_zone, now)
    day = moment.strftime("%Y-%m-%d")
    if moment.replace(hour=23, minute=59) <= moment:
        raise RuntimeError(
            f"longest_single_day_window: {moment.isoformat()} falls in the last minute of the "
            f"{time_zone} day — re-run the suite"
        )
    return iso_from_wall(day, "00:00", time_zone), iso_from_wall(day, "23:59", time_zone)
