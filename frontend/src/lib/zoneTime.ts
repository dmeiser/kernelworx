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
 *   an ambiguous fall-back time resolves to its first (DST) occurrence, the
 *   same side Python's ``tests/e2e/utils/unit_time.py`` mirror picks. An
 *   empty or unknown ``timeZone`` also resolves to ``null`` — a wall-clock
 *   conversion never silently re-interprets the input as UTC.
 * - ``wallClockInTimezone`` renders an instant's date and time-of-day in the
 *   zone — the slot dialog's prefills and the event-date inheritance read it.
 *   ``formatDateInTimezone`` / ``formatWindowInTimezone`` render the readable
 *   window text. These DISPLAY helpers degrade gracefully: an empty or
 *   unknown ``timeZone`` falls back to ``UTC`` rather than throwing, so a
 *   bad zone can never crash a render into the ErrorBoundary.
 *
 * Every formatter is cached per timezone; ``hourCycle: 'h23'`` keeps the
 * midnight hour at "00" instead of the legacy "24". The wall-clock fields
 * are read NUMERICALLY from ``formatToParts`` (never by fixed-index slicing
 * of a formatted string, which produced ``NaN`` for a sub-1000 year), so
 * ``Date.UTC``/``new Date`` only ever see finite numbers.
 */

/** A wall-clock date and time-of-day in an IANA timezone. */
export interface WallClockParts {
  /** The calendar date as ``YYYY-MM-DD`` (a ``<input type="date">`` value). */
  date: string;
  /** The 24-hour clock time as ``HH:MM`` (a ``<input type="time">`` value). */
  time: string;
}

/**
 * The numeric wall-clock fields, shared by the input parser and the formatter
 * reader so the offset math never slices a formatted string. ``month``/``day``
 * are 1-based; ``hour`` is 0-23; ``minute`` is 0-59.
 */
interface WallFields {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
}

/** The en dash the window text joins its two endpoints with. */
const WINDOW_DASH = '–';

const pad2 = (value: number): string => String(value).padStart(2, '0');
const pad4 = (value: number): string => String(value).padStart(4, '0');

/** Formatter cache keyed by timezone + field set, so renders reuse instances. */
const formatterCache = new Map<string, Intl.DateTimeFormat>();

/**
 * Builds a formatter for *timeZone*, degrading an empty or unknown IANA zone
 * to ``UTC`` so a bad zone softens the display text instead of throwing
 * ``RangeError`` into the ErrorBoundary.
 */
const createFormatter = (timeZone: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat => {
  try {
    return new Intl.DateTimeFormat('en-US', { timeZone, ...options });
  } catch {
    return new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', ...options });
  }
};

const formatterFor = (key: string, timeZone: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat => {
  const cacheKey = `${timeZone}|${key}`;
  const cached = formatterCache.get(cacheKey);
  if (cached !== undefined) {
    return cached;
  }
  const created = createFormatter(timeZone, options);
  formatterCache.set(cacheKey, created);
  return created;
};

/** True when *timeZone* is a non-empty, known IANA zone (else conversions refuse it). */
const isUsableTimeZone = (timeZone: string): boolean => {
  if (timeZone.trim() === '') {
    return false;
  }
  try {
    new Intl.DateTimeFormat('en-US', { timeZone });
    return true;
  } catch {
    return false;
  }
};

/**
 * The numeric wall-clock fields an instant falls on in *timeZone*, read
 * straight from ``formatToParts`` so ``Date.UTC`` only ever sees finite
 * numbers. ``hourCycle: 'h23'`` renders midnight as "00", never "24".
 */
const wallFieldsAt = (instantMs: number, timeZone: string): WallFields => {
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
    year: Number(parts.year),
    month: Number(parts.month),
    day: Number(parts.day),
    hour: Number(parts.hour),
    minute: Number(parts.minute),
  };
};

/** A comparable ``YYYY-MM-DDTHH:MM`` key for two wall-clock field sets. */
const wallKey = (wall: WallFields): string =>
  `${pad4(wall.year)}-${pad2(wall.month)}-${pad2(wall.day)}T${pad2(wall.hour)}:${pad2(wall.minute)}`;

/** True when *instantMs* falls on the same wall-clock fields as *parts*. */
const matchesWallClock = (instantMs: number, parts: WallFields, timeZone: string): boolean =>
  wallKey(wallFieldsAt(instantMs, timeZone)) === wallKey(parts);

/** The zero-padded ``YYYY-MM-DD`` / ``HH:MM`` wall-clock strings an instant shows. */
const wallStringsAt = (instantMs: number, timeZone: string): WallClockParts => {
  const key = wallKey(wallFieldsAt(instantMs, timeZone));
  return { date: key.slice(0, 10), time: key.slice(11) };
};

/**
 * The zone's UTC offset in minutes at one instant (positive = ahead of UTC,
 * e.g. -300 for EST). Derived by reading the zone's own wall clock back as a
 * UTC stamp, so DST is whatever the IANA database says — never a fixed guess.
 */
const offsetMinutesAt = (instantMs: number, timeZone: string): number => {
  const wall = wallFieldsAt(instantMs, timeZone);
  const asUtcMs = Date.UTC(wall.year, wall.month - 1, wall.day, wall.hour, wall.minute);
  return (asUtcMs - instantMs) / 60_000;
};

/** The wall-clock date and time-of-day an ISO instant falls on in *timeZone*. */
export const wallClockInTimezone = (iso: string, timeZone: string): WallClockParts =>
  wallStringsAt(Date.parse(iso), timeZone);

/** The parsed wall-clock fields, or ``null`` when either part is unparseable. */
const parseWallClock = (dateRaw: string, timeRaw: string): WallFields | null => {
  const dateMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateRaw.trim());
  const timeMatch = /^(\d{1,2}):(\d{2})$/.exec(timeRaw.trim());
  if (dateMatch === null || timeMatch === null) {
    return null;
  }
  return toWallFields(dateMatch, timeMatch);
};

/**
 * The numeric fields a matched date/time pair yields, or ``null`` when out of
 * range: a ``HH:MM`` hour above 23, minutes above 59, or a year below 1000
 * (an intermediate ``<input type="date">`` value like ``"0202-04-01"`` is
 * rejected here, never handed to ``Date.UTC``).
 */
const toWallFields = (dateMatch: RegExpExecArray, timeMatch: RegExpExecArray): WallFields | null => {
  const year = Number(dateMatch[1]);
  const hour = Number(timeMatch[1]);
  const minute = Number(timeMatch[2]);
  if (year < 1000 || hour > 23 || minute > 59) {
    return null;
  }
  return { year, month: Number(dateMatch[2]), day: Number(dateMatch[3]), hour, minute };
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
 * The first (DST) occurrence of an ambiguous fall-back wall time, or
 * *candidateMs* when there is no earlier occurrence.
 *
 * In a UTC+ zone the two-pass correction above converges on the SECOND
 * (standard-time) occurrence of a fall-back wall time. Probing three hours
 * before the candidate lands in the DST (larger-offset) region, and
 * re-deriving the instant with that offset yields the earlier occurrence. The
 * read-back match refuses a probe that lands on a different wall time, and a
 * zone with no DST (or a UTC- zone already on its first occurrence) leaves
 * *candidateMs* unchanged.
 */
const firstOccurrenceAt = (candidateMs: number, guessMs: number, parts: WallFields, timeZone: string): number => {
  const earlierOffset = offsetMinutesAt(candidateMs - 3 * 3_600_000, timeZone);
  const earlierMs = guessMs - earlierOffset * 60_000;
  if (earlierMs < candidateMs && matchesWallClock(earlierMs, parts, timeZone)) {
    return earlierMs;
  }
  return candidateMs;
};

/**
 * The resolved UTC instant (ms) for a wall-clock pair, or ``null`` when the
 * wall time does not exist in the zone (a spring-forward gap shifts the
 * read-back clock). The offset correction runs twice: the zone's offset at the
 * naive UTC guess can differ from the offset at the true instant when a DST
 * boundary sits between them, and the second pass re-resolves against the
 * corrected value. An ambiguous fall-back time resolves to its first (DST)
 * occurrence via ``firstOccurrenceAt``.
 */
const resolveWallInstantMs = (parts: WallFields, timeZone: string): number | null => {
  const guessMs = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute);
  let candidateMs = guessMs - offsetMinutesAt(guessMs, timeZone) * 60_000;
  candidateMs = guessMs - offsetMinutesAt(candidateMs, timeZone) * 60_000;
  if (!matchesWallClock(candidateMs, parts, timeZone)) {
    return null;
  }
  return firstOccurrenceAt(candidateMs, guessMs, parts, timeZone);
};

/** The resolved instant for already-parsed fields, or ``null`` on a gap date. */
const toInstantMs = (parts: WallFields, timeZone: string): number | null => {
  if (!isRealCalendarDate(parts.year, parts.month, parts.day)) {
    return null;
  }
  return resolveWallInstantMs(parts, timeZone);
};

/**
 * The ISO UTC instant for a wall-clock ``YYYY-MM-DD`` + ``HH:MM`` pair in
 * *timeZone*, or ``null`` when the pair is unparseable, *timeZone* is empty or
 * unknown, or the wall time does not exist in the zone (a spring-forward
 * gap). An ambiguous fall-back time resolves to its first (DST) occurrence.
 *
 * Unlike the display helpers this never silently re-interprets a wall time as
 * UTC: an empty or unknown *timeZone* is refused with ``null`` so a caller
 * converting user input cannot be quietly shifted by a bad zone.
 */
export const instantFromWallClock = (dateRaw: string, timeRaw: string, timeZone: string): string | null => {
  const parts = parseWallClock(dateRaw, timeRaw);
  if (parts === null || !isUsableTimeZone(timeZone)) {
    return null;
  }
  const instantMs = toInstantMs(parts, timeZone);
  return instantMs === null ? null : new Date(instantMs).toISOString();
};

/**
 * True when *iso* round-trips through a ``dateRaw`` wall-clock read in
 * *timeZone* without changing: the instant's wall date equals *dateRaw*, and
 * re-deriving the instant from that date and the wall time yields the identical
 * instant. An ambiguous DST fall-back instant stored on its second
 * (standard-time) occurrence fails this round-trip — the wall time resolves to
 * the first (DST) occurrence — so the caller must not offer it as a time-only
 * input that would silently move the event.
 */
export const wallInstantRoundTrips = (iso: string, dateRaw: string, timeZone: string): boolean => {
  const wall = wallClockInTimezone(iso, timeZone);
  const resolved = instantFromWallClock(dateRaw, wall.time, timeZone);
  return wall.date === dateRaw && resolved !== null && new Date(resolved).getTime() === new Date(iso).getTime();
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
