/**
 * zoneTime - the one wall-clock/UTC conversion helper for the Show & Sell
 * surfaces (single-day event model).
 *
 * The product model is a single-day event: the Create Show & Sell dialog
 * enters the event date once plus a start/end time, and the Add/Edit Slot
 * dialog enters time-only start/end that inherit the event's date. This
 * module is the single place those wall-clock inputs become the ISO UTC
 * instants the API stores, and the single place stored instants become the
 * readable window text the UI shows.
 *
 * Conversion rules (all in the UNIT's IANA timezone, never the browser's):
 *
 * - ``instantFromWallClock`` resolves a ``YYYY-MM-DD`` + ``HH:MM`` pair to an
 *   ISO UTC instant with a two-pass offset correction, so a DST boundary
 *   between the guess and the true instant still resolves correctly. A wall
 *   time that does not exist in the zone (a spring-forward gap, e.g. 02:30
 *   on US DST start day) resolves to ``null`` so the caller can refuse it;
 *   an ambiguous fall-back time resolves to its first (DST) occurrence.
 * - ``wallClockInTimezone`` renders an instant's date and time-of-day in the
 *   zone — the slot dialog's prefills and the event-date inheritance read it.
 * - ``formatWindowInTimezone`` renders the readable window: a same-day window
 *   collapses its date ("Mar 1, 2026, 9:00 AM – 5:00 PM"), a window crossing
 *   days keeps both endpoints' dates (legacy multi-day records still read).
 *
 * Every formatter is cached per timezone; ``hourCycle: 'h23'`` keeps the
 * midnight hour at "00" instead of the legacy "24".
 */

/** A wall-clock date and time-of-day in an IANA timezone. */
export interface WallClockParts {
  /** The calendar date as ``YYYY-MM-DD`` (a ``<input type="date">`` value). */
  date: string;
  /** The 24-hour clock time as ``HH:MM`` (a ``<input type="time">`` value). */
  time: string;
}

/** One formatted wall-clock field set, as ``formatToParts`` yields it. */
interface WallParts {
  date: string;
  time: string;
}

/** The en dash the window text joins its two endpoints with. */
const WINDOW_DASH = '–';

const pad2 = (value: number): string => String(value).padStart(2, '0');

/** Formatter cache keyed by timezone + field set, so renders reuse instances. */
const formatterCache = new Map<string, Intl.DateTimeFormat>();

const formatterFor = (key: string, timeZone: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat => {
  const cacheKey = `${timeZone}|${key}`;
  const cached = formatterCache.get(cacheKey);
  if (cached !== undefined) {
    return cached;
  }
  const created = new Intl.DateTimeFormat('en-US', { timeZone, ...options });
  formatterCache.set(cacheKey, created);
  return created;
};

/**
 * The raw wall-clock parts (zero-padded ``YYYY-MM-DD`` / ``HH:MM``) an
 * instant falls on in *timeZone*. ``hourCycle: 'h23'`` renders midnight as
 * "00", never the legacy "24".
 */
const wallPartsAt = (instantMs: number, timeZone: string): WallParts => {
  const format = formatterFor(
    'wall',
    timeZone,
    { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' },
  );
  const parts: Record<string, string> = {};
  for (const part of format.formatToParts(new Date(instantMs))) {
    if (part.type !== 'literal') {
      parts[part.type] = part.value;
    }
  }
  return {
    date: `${parts.year}-${parts.month}-${parts.day}`,
    time: `${parts.hour}:${parts.minute}`,
  };
};

/**
 * The zone's UTC offset in minutes at one instant (positive = ahead of UTC,
 * e.g. -300 for EST). Derived by reading the zone's own wall clock back as a
 * UTC stamp, so DST is whatever the IANA database says — never a fixed guess.
 */
const offsetMinutesAt = (instantMs: number, timeZone: string): number => {
  const wall = wallPartsAt(instantMs, timeZone);
  const asUtcMs = Date.UTC(
    Number(wall.date.slice(0, 4)),
    Number(wall.date.slice(5, 7)) - 1,
    Number(wall.date.slice(8, 10)),
    Number(wall.time.slice(0, 2)),
    Number(wall.time.slice(3, 5)),
  );
  return (asUtcMs - instantMs) / 60_000;
};

/** The wall-clock date and time-of-day an ISO instant falls on in *timeZone*. */
export const wallClockInTimezone = (iso: string, timeZone: string): WallClockParts =>
  wallPartsAt(Date.parse(iso), timeZone);

/**
 * The parsed wall-clock fields, or ``null`` when either part is unparseable
 * or out of range (a ``HH:MM`` hour above 23 or minutes above 59).
 */
const parseWallClock = (
  dateRaw: string,
  timeRaw: string,
): { year: number; month: number; day: number; hour: number; minute: number } | null => {
  const dateMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateRaw.trim());
  const timeMatch = /^(\d{1,2}):(\d{2})$/.exec(timeRaw.trim());
  if (dateMatch === null || timeMatch === null) {
    return null;
  }
  const hour = Number(timeMatch[1]);
  const minute = Number(timeMatch[2]);
  if (hour > 23 || minute > 59) {
    return null;
  }
  return { year: Number(dateMatch[1]), month: Number(dateMatch[2]), day: Number(dateMatch[3]), hour, minute };
};

/**
 * True when the calendar date exists: ``Date.UTC`` normalizes an impossible
 * date (2026-02-30 rolls to March, year 99 becomes 1999), so the normalized
 * fields must read back unchanged.
 */
const isRealCalendarDate = (year: number, month: number, day: number): boolean => {
  const guess = new Date(Date.UTC(year, month - 1, day));
  return guess.getUTCFullYear() === year && guess.getUTCMonth() === month - 1 && guess.getUTCDate() === day;
};

/**
 * The ISO UTC instant for a wall-clock ``YYYY-MM-DD`` + ``HH:MM`` pair in
 * *timeZone*, or ``null`` when the pair is unparseable or the wall time does
 * not exist in the zone (a spring-forward gap). An ambiguous fall-back time
 * resolves to its first (DST) occurrence.
 *
 * The offset correction runs twice: the zone's offset at the naive UTC guess
 * can differ from the offset at the true instant when a DST boundary sits
 * between them, and the second pass re-resolves against the corrected value.
 * The final wall-clock read-back is the existence check — a gap time resolves
 * to a shifted clock (mismatch, ``null``), a real time always reads back.
 */
export const instantFromWallClock = (dateRaw: string, timeRaw: string, timeZone: string): string | null => {
  const parts = parseWallClock(dateRaw, timeRaw);
  if (parts === null) {
    return null;
  }
  if (!isRealCalendarDate(parts.year, parts.month, parts.day)) {
    return null;
  }
  const guessMs = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute);
  let instantMs = guessMs - offsetMinutesAt(guessMs, timeZone) * 60_000;
  instantMs = guessMs - offsetMinutesAt(instantMs, timeZone) * 60_000;
  const wall = wallPartsAt(instantMs, timeZone);
  // The read-back is the existence check: the regex already guaranteed the
  // zero-padded ``YYYY-MM-DD`` spelling, so any mismatch means the wall time
  // does not exist in the zone (a spring-forward gap shifts the clock).
  const timeText = `${pad2(parts.hour)}:${pad2(parts.minute)}`;
  if (wall.date !== dateRaw.trim() || wall.time !== timeText) {
    return null;
  }
  return new Date(instantMs).toISOString();
};

/** The calendar-date text ("Mar 1, 2026") one instant falls on in *timeZone*. */
export const formatDateInTimezone = (iso: string, timeZone: string): string =>
  formatterFor('date', timeZone, { year: 'numeric', month: 'short', day: 'numeric' }).format(new Date(iso));

/** The 12-hour clock time ("9:00 AM") one instant shows in *timeZone*. */
const formatTimeOfDayInTimezone = (iso: string, timeZone: string): string =>
  formatterFor('timeOfDay', timeZone, { hour: 'numeric', minute: '2-digit', hourCycle: 'h12' }).format(new Date(iso));

/**
 * The readable window text in *timeZone*: a same-day window collapses its
 * date ("Mar 1, 2026, 9:00 AM – 5:00 PM"); a window crossing days keeps both
 * endpoints' dates ("... – Mar 2, 2026, 1:00 AM") so legacy multi-day
 * records still read unambiguously.
 */
export const formatWindowInTimezone = (startIso: string, endIso: string, timeZone: string): string => {
  const startText = `${formatDateInTimezone(startIso, timeZone)}, ${formatTimeOfDayInTimezone(startIso, timeZone)}`;
  const sameDay = wallClockInTimezone(startIso, timeZone).date === wallClockInTimezone(endIso, timeZone).date;
  if (sameDay) {
    return `${startText} ${WINDOW_DASH} ${formatTimeOfDayInTimezone(endIso, timeZone)}`;
  }
  const endText = `${formatDateInTimezone(endIso, timeZone)}, ${formatTimeOfDayInTimezone(endIso, timeZone)}`;
  return `${startText} ${WINDOW_DASH} ${endText}`;
};