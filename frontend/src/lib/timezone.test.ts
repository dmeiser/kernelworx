import { describe, expect, it } from 'vitest';
import {
  createZoneFormatter,
  formatZonedDateTime,
  getUtcOffsetMinutes,
  localInputToIso,
  pad2,
  readDateParts,
  toLocalInputValue,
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
});
