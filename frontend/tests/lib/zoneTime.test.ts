/**
 * Direct tests for the shared zoneTime helper (single-day Show & Sell model).
 *
 * Pins the three contracts the Show & Sell surfaces depend on: the unit-zone
 * wall-clock read (prefills, event-date inheritance), the wall-clock -> ISO
 * UTC conversion (DST-correct, gap-refusing, ambiguity-resolving), and the
 * readable window text (same-day collapse, legacy multi-day both-dates).
 * Every expectation is computed from explicit IANA zones, so the suite holds
 * in any runner timezone.
 */

import { describe, expect, test } from 'vitest';
import {
  formatDateInTimezone,
  formatWindowInTimezone,
  instantFromWallClock,
  wallClockInTimezone,
  wallInstantRoundTrips,
} from '../../src/lib/zoneTime';

describe('wallClockInTimezone', () => {
  test('reads a winter instant in the unit zone', () => {
    // 15:00Z in America/Chicago is 09:00 CST (UTC-6) on Jan 15.
    expect(wallClockInTimezone('2026-01-15T15:00:00.000Z', 'America/Chicago')).toEqual({
      date: '2026-01-15',
      time: '09:00',
    });
  });

  test('reads a summer instant under DST', () => {
    // 15:00Z in America/Chicago is 10:00 CDT (UTC-5) on Jun 1.
    expect(wallClockInTimezone('2026-06-01T15:00:00.000Z', 'America/Chicago')).toEqual({
      date: '2026-06-01',
      time: '10:00',
    });
  });

  test('renders midnight as 00:00, never the legacy 24:00', () => {
    // 06:00Z in Denver (MDT, UTC-6) is exactly midnight.
    expect(wallClockInTimezone('2026-06-01T06:00:00.000Z', 'America/Denver')).toEqual({
      date: '2026-06-01',
      time: '00:00',
    });
  });

  test('UTC renders the instant unchanged', () => {
    expect(wallClockInTimezone('2026-03-08T13:45:00.000Z', 'UTC')).toEqual({
      date: '2026-03-08',
      time: '13:45',
    });
  });
});

describe('instantFromWallClock', () => {
  test('converts a winter wall time through the zone offset', () => {
    // 09:00 CST in America/Chicago (UTC-6) is 15:00Z.
    expect(instantFromWallClock('2026-01-15', '09:00', 'America/Chicago')).toBe('2026-01-15T15:00:00.000Z');
  });

  test('converts a summer wall time under DST', () => {
    // 09:00 CDT in America/Chicago (UTC-5) is 14:00Z.
    expect(instantFromWallClock('2026-06-01', '09:00', 'America/Chicago')).toBe('2026-06-01T14:00:00.000Z');
  });

  test('refuses a wall time that does not exist (spring-forward gap)', () => {
    // US DST starts 2026-03-08: local clocks jump 02:00 -> 03:00, so 02:30
    // never occurs in America/New_York and must resolve to null.
    expect(instantFromWallClock('2026-03-08', '02:30', 'America/New_York')).toBeNull();
  });

  test('resolves an ambiguous fall-back time to its first (DST) occurrence', () => {
    // US DST ends 2026-11-01: 01:30 occurs twice (EDT then EST); the first
    // occurrence (EDT, UTC-4) is 05:30Z.
    expect(instantFromWallClock('2026-11-01', '01:30', 'America/New_York')).toBe('2026-11-01T05:30:00.000Z');
  });

  test('handles the hour right after a spring-forward jump', () => {
    // 03:30 on DST start day exists (EDT, UTC-4): 07:30Z.
    expect(instantFromWallClock('2026-03-08', '03:30', 'America/New_York')).toBe('2026-03-08T07:30:00.000Z');
  });

  test('round-trips instants through both directions', () => {
    const instants = [
      '2026-01-15T15:00:00.000Z',
      '2026-03-08T07:30:00.000Z',
      '2026-06-01T16:00:00.000Z',
      // The fall-back ambiguity resolves to the FIRST occurrence, so the
      // round-trip only holds for instants on that (DST) side of the fold.
      '2026-11-01T05:30:00.000Z',
    ];
    for (const zone of ['America/New_York', 'America/Denver', 'America/Chicago', 'UTC']) {
      for (const iso of instants) {
        const wall = wallClockInTimezone(iso, zone);
        expect(instantFromWallClock(wall.date, wall.time, zone), `${iso} in ${zone}`).toBe(iso);
      }
    }
  });

  test('handles sub-hour and double-hour zone offsets', () => {
    // Asia/Kathmandu is UTC+05:45: 09:00 local is 03:15Z.
    expect(instantFromWallClock('2026-01-15', '09:00', 'Asia/Kathmandu')).toBe('2026-01-15T03:15:00.000Z');
    // Pacific/Auckland is UTC+13 in January (daylight time): 09:00 local on Jan 15 is 20:00Z on Jan 14.
    expect(instantFromWallClock('2026-01-15', '09:00', 'Pacific/Auckland')).toBe('2026-01-14T20:00:00.000Z');
  });

  test('accepts unpadded hour and surrounding whitespace', () => {
    expect(instantFromWallClock(' 2026-01-15 ', ' 9:00 ', 'America/Chicago')).toBe('2026-01-15T15:00:00.000Z');
  });

  test.each([
    ['not-a-date', '09:00'],
    ['2026-1-15', '09:00'],
    ['2026-02-30', '09:00'],
    ['2026-13-01', '09:00'],
    ['', '09:00'],
  ])('refuses the unparseable date %j', (dateRaw, timeRaw) => {
    expect(instantFromWallClock(dateRaw, timeRaw, 'America/Chicago')).toBeNull();
  });

  test.each(['25:00', '10:60', '9:5', 'ab:cd', ''])('refuses the unparseable time %j', (timeRaw) => {
    expect(instantFromWallClock('2026-01-15', timeRaw, 'America/Chicago')).toBeNull();
  });

  test('rejects a sub-1000 year (an intermediate <input type="date"> value)', () => {
    // "0202-04-01" is what a date input yields mid-typing; it must resolve to
    // null, never feed a NaN year into the numeric offset math and crash.
    expect(instantFromWallClock('0202-04-01', '09:00', 'UTC')).toBeNull();
    expect(instantFromWallClock('0001-01-01', '09:00', 'UTC')).toBeNull();
    expect(instantFromWallClock('0999-12-31', '23:59', 'UTC')).toBeNull();
  });

  test('returns null for an empty or unknown timezone instead of mis-reading the wall time as UTC', () => {
    // A wall-clock conversion never silently re-interprets the input as UTC.
    expect(instantFromWallClock('2026-01-15', '09:00', '')).toBeNull();
    expect(instantFromWallClock('2026-01-15', '09:00', '   ')).toBeNull();
    expect(instantFromWallClock('2026-01-15', '09:00', 'Not/AZone')).toBeNull();
  });

  test('resolves a UTC+ fall-back time to its first (DST) occurrence (Europe/Berlin)', () => {
    // Europe/Berlin DST ends 2026-10-25: 02:30 occurs twice (CEST then CET);
    // the first occurrence (CEST, UTC+2) is 00:30Z, matching the Python mirror.
    expect(instantFromWallClock('2026-10-25', '02:30', 'Europe/Berlin')).toBe('2026-10-25T00:30:00.000Z');
  });

  test('resolves a UTC+ fall-back time to its first occurrence (Australia/Sydney)', () => {
    // Australia/Sydney DST ends 2026-04-05: 02:30 occurs twice (daylight time
    // UTC+11, then standard time UTC+10); the first occurrence is
    // 2026-04-04T15:30Z, matching the Python mirror.
    expect(instantFromWallClock('2026-04-05', '02:30', 'Australia/Sydney')).toBe('2026-04-04T15:30:00.000Z');
  });
});

describe('display helpers degrade to UTC on an empty or unknown timezone', () => {
  test('wallClockInTimezone renders the instant in UTC without throwing', () => {
    expect(wallClockInTimezone('2026-01-15T15:00:00.000Z', '')).toEqual({ date: '2026-01-15', time: '15:00' });
    expect(wallClockInTimezone('2026-01-15T15:00:00.000Z', 'Not/AZone')).toEqual({
      date: '2026-01-15',
      time: '15:00',
    });
  });

  test('formatDateInTimezone and formatWindowInTimezone render in UTC without throwing', () => {
    expect(formatDateInTimezone('2026-01-15T15:00:00.000Z', 'Not/AZone')).toBe('Jan 15, 2026');
    expect(formatWindowInTimezone('2026-01-15T15:00:00.000Z', '2026-01-15T17:30:00.000Z', '')).toBe(
      'Jan 15, 2026, 3:00 PM – 5:30 PM',
    );
  });
});

describe('formatWindowInTimezone', () => {
  test('collapses a same-day window to one date', () => {
    expect(formatWindowInTimezone('2026-01-15T15:00:00.000Z', '2026-01-15T17:30:00.000Z', 'America/Chicago')).toBe(
      'Jan 15, 2026, 9:00 AM – 11:30 AM',
    );
  });

  test('keeps both dates for a window crossing days (legacy multi-day records)', () => {
    expect(formatWindowInTimezone('2026-01-16T05:00:00.000Z', '2026-01-16T07:00:00.000Z', 'America/Chicago')).toBe(
      'Jan 15, 2026, 11:00 PM – Jan 16, 2026, 1:00 AM',
    );
  });

  test('renders midnight and noon in 12-hour form', () => {
    // 06:00Z in Denver (MDT) is midnight; 12:00Z is 06:00.
    expect(formatWindowInTimezone('2026-06-01T06:00:00.000Z', '2026-06-01T12:00:00.000Z', 'America/Denver')).toBe(
      'Jun 1, 2026, 12:00 AM – 6:00 AM',
    );
    // 18:00Z in Chicago (CST) is exactly noon.
    expect(formatWindowInTimezone('2026-01-15T18:00:00.000Z', '2026-01-15T20:00:00.000Z', 'America/Chicago')).toBe(
      'Jan 15, 2026, 12:00 PM – 2:00 PM',
    );
  });

  test('renders a UTC window unchanged by zones', () => {
    expect(formatWindowInTimezone('2026-03-01T09:00:00.000Z', '2026-03-01T17:00:00.000Z', 'UTC')).toBe(
      'Mar 1, 2026, 9:00 AM – 5:00 PM',
    );
  });
});

describe('wallInstantRoundTrips', () => {
  test('returns true for a same-day standard instant', () => {
    // 15:00Z in America/Chicago is 09:00 CST on Jan 15 — a plain winter
    // instant that round-trips through its own wall date unchanged.
    expect(wallInstantRoundTrips('2026-01-15T15:00:00.000Z', '2026-01-15', 'America/Chicago')).toBe(true);
  });

  test('returns false when the wall date differs from the given date', () => {
    // The instant's wall date is 2026-01-15, but we ask about 2026-01-16.
    expect(wallInstantRoundTrips('2026-01-15T15:00:00.000Z', '2026-01-16', 'America/Chicago')).toBe(false);
  });

  test('returns false for the second DST fall-back occurrence (Europe/Berlin)', () => {
    // Europe/Berlin DST ends 2026-10-25: 02:30 occurs twice (CEST then CET).
    // 01:30Z is the SECOND occurrence (02:30 CET, UTC+1); instantFromWallClock
    // resolves 02:30 to the FIRST occurrence (00:30Z, CEST), so the round-trip
    // fails and the dialog must keep full datetime-local inputs.
    expect(wallInstantRoundTrips('2026-10-25T01:30:00.000Z', '2026-10-25', 'Europe/Berlin')).toBe(false);
  });

  test('returns true for the first DST fall-back occurrence (Europe/Berlin)', () => {
    // 00:30Z is the FIRST occurrence (02:30 CEST, UTC+2); instantFromWallClock
    // resolves 02:30 to this same instant, so the round-trip holds.
    expect(wallInstantRoundTrips('2026-10-25T00:30:00.000Z', '2026-10-25', 'Europe/Berlin')).toBe(true);
  });

  test('returns false for an unknown timezone', () => {
    // An empty or unknown timezone resolves to null, so the round-trip fails.
    expect(wallInstantRoundTrips('2026-01-15T15:00:00.000Z', '2026-01-15', '')).toBe(false);
    expect(wallInstantRoundTrips('2026-01-15T15:00:00.000Z', '2026-01-15', 'Not/AZone')).toBe(false);
  });
});
