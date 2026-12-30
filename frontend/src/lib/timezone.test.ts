import { describe, expect, it } from 'vitest';
import {
  createZoneFormatter,
  formatTimestampInTimezone,
  formatWindowInTimezone,
  formatZonedDateTime,
  getUtcOffsetMinutes,
  localDateTimeToIsoStrict,
  localInputToIso,
  pad2,
  readDateParts,
  splitIsoToLocalDateAndTime,
  toLocalInputValue,
  wallInstantRoundTrips,
} from './timezone';

describe('lib/timezone', () => {
  it('pads numbers and creates formatters only for valid IANA timezones', () => {
    expect(pad2(0)).toBe('00');
    expect(pad2(7)).toBe('07');
    expect(pad2(12)).toBe('12');

    expect(createZoneFormatter('America/Denver')).toBeInstanceOf(Intl.DateTimeFormat);
    expect(createZoneFormatter('Not/A_Zone')).toBeNull();
    expect(createZoneFormatter('America/Denver\r\nX:1')).toBeNull();
  });

  it('reads zoned date parts, formats RFC 5545 timestamps, and computes UTC offsets across DST', () => {
    const formatter = createZoneFormatter('America/Denver')!;
    const summer = new Date('2026-07-15T15:00:00Z');
    const winter = new Date('2026-01-15T16:00:00Z');

    expect(readDateParts(summer, formatter).timeZoneName).toBe('MDT');
    expect(formatZonedDateTime(summer, formatter)).toBe('20260715T090000');
    expect(getUtcOffsetMinutes(summer, formatter)).toBe(-360);
    expect(getUtcOffsetMinutes(winter, formatter)).toBe(-420);
  });

  it('round-trips valid local datetime values and falls back to UTC for invalid zones', () => {
    expect(toLocalInputValue('not-a-date', 'America/Denver')).toBe('');
    expect(toLocalInputValue('2026-07-15T15:00:00.000Z', 'America/Denver')).toBe('2026-07-15T09:00');
    expect(toLocalInputValue('2026-07-15T15:00:00.000Z', 'Invalid/Zone')).toBe('2026-07-15T15:00');

    expect(localInputToIso('2026-07-15T09:00', 'America/Denver')).toBe('2026-07-15T15:00:00.000Z');
    expect(localInputToIso('2026-01-15T09:00', 'America/Denver')).toBe('2026-01-15T16:00:00.000Z');
    expect(localInputToIso('2026-07-15T15:00', 'Invalid/Zone')).toBe('2026-07-15T15:00:00.000Z');
  });

  it('rejects malformed strings, calendar rollovers, and spring-forward DST gap times', () => {
    expect(localInputToIso('', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-07-15 09:00', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-02-31T10:00', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-02-29T10:00', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-04-31T10:00', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-13-01T10:00', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-07-15T24:00', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-07-15T10:60', 'America/Denver')).toBeNull();
    // Spring-forward gap in America/Denver (2026-03-08 02:00-02:59 does not exist).
    expect(localInputToIso('2026-03-08T02:00', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-03-08T02:30', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-03-08T02:59', 'America/Denver')).toBeNull();
    expect(localInputToIso('2026-03-08T03:00', 'America/Denver')).toBe('2026-03-08T09:00:00.000Z');
  });

  it('converts local dates and times strictly without falling back to UTC', () => {
    expect(localDateTimeToIsoStrict('2026-03-01', '09:00', 'America/Denver')).toBe('2026-03-01T16:00:00.000Z');
    expect(localDateTimeToIsoStrict('2026-07-01', '09:00', 'America/Denver')).toBe('2026-07-01T15:00:00.000Z');
    expect(localDateTimeToIsoStrict('2026-03-01', '09:00', 'UTC')).toBe('2026-03-01T09:00:00.000Z');
    for (const badTz of ['', 'Invalid/Zone', 'America/Denver\r\nX:1']) {
      expect(localDateTimeToIsoStrict('2026-03-01', '09:00', badTz)).toBeNull();
    }
    expect(localDateTimeToIsoStrict('', '09:00', 'America/Denver')).toBeNull();
    expect(localDateTimeToIsoStrict('2026-02-31', '09:00', 'America/Denver')).toBeNull();
    expect(localDateTimeToIsoStrict('2026-02-29', '09:00', 'America/Denver')).toBeNull();
    expect(localDateTimeToIsoStrict('2026-3-01', '09:00', 'America/Denver')).toBeNull();
    expect(localDateTimeToIsoStrict('2026-03-01', '24:00', 'America/Denver')).toBeNull();
    expect(localDateTimeToIsoStrict('2026-03-01', '10:60', 'America/Denver')).toBeNull();
    expect(localDateTimeToIsoStrict('2026-03-01', '9:00', 'America/Denver')).toBeNull();
    // Spring-forward gap: 2026-03-08 02:30 does not exist in America/Denver.
    expect(localDateTimeToIsoStrict('2026-03-08', '02:30', 'America/Denver')).toBeNull();
    // Fall-back fold: 2026-11-01 01:30 resolves to first occurrence (fold=0, MDT UTC-6).
    expect(localDateTimeToIsoStrict('2026-11-01', '01:30', 'America/Denver')).toBe('2026-11-01T07:30:00.000Z');
  });

  it('splits ISO instants to local date and time and checks exact round-trips', () => {
    expect(splitIsoToLocalDateAndTime('2026-03-01T16:15:00.000Z', 'America/Denver')).toEqual({
      date: '2026-03-01',
      time: '09:15',
    });
    expect(splitIsoToLocalDateAndTime('2026-01-15T16:05:00.000Z', 'America/Denver')).toEqual({
      date: '2026-01-15',
      time: '09:05',
    });
    expect(splitIsoToLocalDateAndTime('not-a-date', 'America/Denver')).toBeNull();
    expect(splitIsoToLocalDateAndTime('2026-03-01T16:15:00.000Z', 'Bad/Zone')).toBeNull();

    expect(wallInstantRoundTrips('2026-03-01T16:15:00.000Z', 'America/Denver')).toBe(true);
    // Fall-back second occurrence (fold=1, MST UTC-7) does not round-trip via fold=0 wall time.
    expect(wallInstantRoundTrips('2026-11-01T08:30:00.000Z', 'America/Denver')).toBe(false);
    expect(wallInstantRoundTrips('2026-11-01T07:30:00.000Z', 'America/Denver')).toBe(true);
    // Multi-day or non-minute-aligned instants still round-trip; bad inputs return false.
    expect(wallInstantRoundTrips('invalid', 'America/Denver')).toBe(false);
    expect(wallInstantRoundTrips('2026-03-01T16:15:00.000Z', '')).toBe(false);
    expect(wallInstantRoundTrips('2026-03-01T16:15:30.000Z', 'America/Denver')).toBe(false);
  });

  it('formats same-day and multi-day windows and timestamps in the unit timezone', () => {
    expect(formatWindowInTimezone('2026-03-01T16:00:00.000Z', '2026-03-02T00:00:00.000Z', 'America/Denver')).toBe(
      'Mar 1, 2026, 9:00 AM – 5:00 PM (MST)',
    );
    expect(formatWindowInTimezone('2026-03-01T16:00:00.000Z', '2026-03-02T18:30:00.000Z', 'America/Denver')).toBe(
      'Mar 1, 2026, 9:00 AM – Mar 2, 2026, 11:30 AM (MST)',
    );
    expect(formatWindowInTimezone('bad', '2026-03-02T18:30:00.000Z', 'America/Denver')).toBe('');
    expect(formatWindowInTimezone('2026-03-01T16:00:00.000Z', 'bad', 'America/Denver')).toBe('');
    expect(formatWindowInTimezone('2026-03-01T16:00:00.000Z', '2026-03-01T17:00:00.000Z', '')).toBe('');

    expect(formatTimestampInTimezone(new Date('2026-03-01T21:15:00.000Z'), 'America/Denver')).toBe(
      'Mar 1, 2026, 2:15 PM MST',
    );
    expect(formatTimestampInTimezone(new Date('invalid'), 'America/Denver')).toBe('');
    expect(formatTimestampInTimezone(new Date('2026-03-01T21:15:00.000Z'), 'Bad/Zone')).toBe('');
  });
});
