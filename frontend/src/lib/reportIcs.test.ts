import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ICS_MAX_OCTETS,
  IcsBuildError,
  buildCalendar,
  buildInvite,
  calendarFileName,
  downloadInvite,
  icsUtc,
  inviteDescription,
  inviteFileName,
  inviteLocation,
  inviteSummary,
  inviteUid,
} from './reportIcs';
import type { GqlCalendarInviteData } from '../types/graphql-generated';

const ZONE = 'America/Denver';
const AT = new Date('2026-03-21T12:00:00.000Z');

function unfoldedLines(ics: string): string[] {
  return ics.split('\r\n ').join('').split('\r\n');
}

function property(ics: string, name: string): string {
  return (
    unfoldedLines(ics)
      .find((line) => line.startsWith(`${name}:`))
      ?.slice(name.length + 1) ?? ''
  );
}

function descriptionOf(ics: string): string {
  return property(ics, 'DESCRIPTION')
    .replace(/\\\\/g, '\\')
    .replace(/\\n/g, '\n')
    .replace(/\\;/g, ';')
    .replace(/\\,/g, ',');
}

function octets(value: string): number {
  return new TextEncoder().encode(value).length;
}

function minutesApart(from: string, to: string): number {
  const parse = (stamp: string) =>
    Date.parse(
      `${stamp.slice(0, 4)}-${stamp.slice(4, 6)}-${stamp.slice(6, 8)}T${stamp.slice(9, 11)}:${stamp.slice(11, 13)}:${stamp.slice(13, 15)}Z`,
    );
  return (parse(from) - parse(to)) / 60000;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

beforeEach(() => {
  document.body.innerHTML = '';
});

const inviteData: GqlCalendarInviteData = {
  __typename: 'CalendarInviteData',
  unitId: 'UNIT#pack-3149',
  unitDisplayName: 'Pack 3149',
  unitCampaignId: 'UNITCAMP#fall',
  unitCampaignName: 'Fall Popcorn 2026',
  showAndSellId: 'SSE#library',
  slotId: 'SLOT#first',
  profileId: 'PROFILE#avery',
  slotLabel: 'First Sales',
  locationName: 'Library on Main',
  address: null,
  timezone: ZONE,
  slotStartAt: '2026-03-28T15:00:00.000Z',
  slotEndAt: '2026-03-28T16:30:00.000Z',
};

describe('the calendar invite', () => {
  it('names the invite after the place and the slot, and needs no street address', () => {
    expect(inviteSummary(inviteData)).toBe('Show & Sell: First Sales — Library on Main');
    expect(inviteLocation(inviteData)).toBe('Library on Main');
    expect(inviteLocation({ ...inviteData, address: '200 Main St' })).toBe('Library on Main, 200 Main St');
    expect(inviteSummary({ ...inviteData, slotLabel: null })).toBe('Show & Sell: Library on Main');
  });

  it('gives the same signup the same UID every time it is downloaded', () => {
    expect(inviteUid(inviteData)).toBe(inviteUid({ ...inviteData }));
    expect(inviteUid({ ...inviteData, slotId: 'SLOT#midday' })).not.toBe(inviteUid(inviteData));
  });

  it('escapes the UID so a hostile id cannot inject property or line content', () => {
    const hostile = {
      ...inviteData,
      unitCampaignId: 'UNITCAMP#a;b',
      showAndSellId: 'SSE#c,d',
      slotId: 'SLOT#e\n',
      profileId: 'PROFILE#f\\x',
    };
    const ics = buildInvite(hostile, AT);
    const uidLine = property(ics, 'UID');
    expect(uidLine).toBe(
      'kernelworx-show-and-sell-UNITCAMP#a\\;b-SSE#c\\,d-SLOT#e\\n-PROFILE#f\\\\x@kernelworx.app',
    );
    expect(unfoldedLines(ics).filter((line) => line.startsWith('UID:')).length).toBe(1);
    expect(uidLine).not.toContain('\n');
  });

  it('writes instants as UTC with an explicit marker, and never invents a TZID', () => {
    expect(icsUtc('2026-03-28T15:00:00.000Z')).toBe('20260328T150000Z');
    expect(icsUtc('not a time')).toBe('');
    const ics = buildInvite(inviteData, new Date('2026-03-21T12:00:00.000Z'));
    expect(ics).toContain('DTSTART:20260328T150000Z');
    expect(ics).toContain('DTEND:20260328T163000Z');
    expect(ics).toContain('DTSTAMP:20260321T120000Z');
    expect(ics).not.toContain('TZID');
    expect(ics).not.toContain('VTIMEZONE');
  });

  it('parses as a VCALENDAR with one VEVENT carrying the stable UID and the place', () => {
    const ics = buildInvite(inviteData, new Date('2026-03-21T12:00:00.000Z'));
    const lines = ics.split('\r\n ').join('').split('\r\n');
    expect(lines[0]).toBe('BEGIN:VCALENDAR');
    expect(lines).toContain('VERSION:2.0');
    expect(lines.filter((line) => line === 'BEGIN:VEVENT')).toHaveLength(1);
    expect(lines.filter((line) => line === 'END:VEVENT')).toHaveLength(1);
    expect(lines).toContain(`UID:${inviteUid(inviteData)}`);
    expect(ics).toContain('SUMMARY:Show & Sell: First Sales — Library on Main');
    expect(ics).toContain('LOCATION:Library on Main');
    const description = lines.find((line) => line.startsWith('DESCRIPTION:')) ?? '';
    expect(description).toContain(`Times in ${ZONE}`);
    expect(description).toContain('Pack 3149');
    expect(description).toContain('Fall Popcorn 2026');
  });

  it('escapes and folds what the event text carries', () => {
    const ics = buildInvite(
      { ...inviteData, locationName: 'Library, Main; "Main"', slotLabel: 'First\nSales' },
      new Date('2026-03-21T12:00:00.000Z'),
    );
    expect(ics).toContain('LOCATION:Library\\, Main\\; "Main"');
    expect(ics).toContain('SUMMARY:Show & Sell: First\\nSales — Library\\, Main\\; "Main"');
    for (const line of ics.split('\r\n')) expect(line.length).toBeLessThanOrEqual(75);
  });

  it('escapes a lone carriage return, which a calendar app may read as a line break', () => {
    const ics = buildInvite({ ...inviteData, locationName: 'Library\rMain' }, new Date('2026-03-21T12:00:00.000Z'));
    expect(ics).toContain('LOCATION:Library\\nMain');
    expect(ics).not.toContain('Library\rMain');
    expect(ics.split('\r\n').join('')).not.toContain('\r');
  });

  it('folds by octets, which is what a calendar app counts', () => {
    const ics = buildInvite(
      {
        ...inviteData,
        locationName: 'Kroger — 200 Main St, Monroe, MI 48161, United States of America — corner entrance',
      },
      new Date('2026-03-21T12:00:00.000Z'),
    );
    for (const line of ics.split('\r\n')) expect(new TextEncoder().encode(line).length).toBeLessThanOrEqual(75);
    expect(ics).toContain('\r\n ');
  });

  it('names the download after the signup it belongs to', () => {
    expect(inviteFileName(inviteData)).toBe('show-and-sell-SSE#library-SLOT#first.ics');
  });

  it('hands the file to the browser and leaves no reference behind', () => {
    const createObjectURL = vi.fn(() => 'blob:invite');
    const revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    vi.stubGlobal('URL', Object.assign(Object.create(URL), URL, { createObjectURL, revokeObjectURL }));
    try {
      downloadInvite('show-and-sell.ics', 'BEGIN:VCALENDAR');
      expect(createObjectURL).toHaveBeenCalled();
      expect(click).toHaveBeenCalled();
      expect(revokeObjectURL).toHaveBeenCalledWith('blob:invite');
      expect(document.querySelector('a[href="blob:invite"]')).toBeNull();
    } finally {
      vi.unstubAllGlobals();
      click.mockRestore();
    }
  });
});

it('never writes an Invalid Date stamp, and names the Unit when its display name is missing', () => {
  const broken = buildInvite(inviteData, new Date('not a time'));
  expect(broken).toContain('DTSTAMP:19700101T000000Z');
  const anonymous = buildInvite(
    { ...inviteData, unitDisplayName: null, slotLabel: null },
    new Date('2026-03-21T12:00:00.000Z'),
  );
  const description =
    anonymous
      .split('\r\n ')
      .join('')
      .split('\r\n')
      .find((line) => line.startsWith('DESCRIPTION:')) ?? '';
  expect(description).toContain('Unit: UNIT#pack-3149');
  expect(description).not.toContain('Slot:');
});

describe('the slot interval a calendar app receives (CAL-01)', () => {
  it('writes a 90, 120, and 180-minute slot from the stored interval', () => {
    for (const minutes of [90, 120, 180]) {
      const start = '2026-03-28T15:00:00.000Z';
      const end = new Date(Date.parse(start) + minutes * 60000).toISOString();
      const ics = buildInvite({ ...inviteData, slotStartAt: start, slotEndAt: end }, AT);
      expect(minutesApart(property(ics, 'DTEND'), property(ics, 'DTSTART'))).toBe(minutes);
    }
  });

  it('spells the same instant through the Unit zone on both sides of a daylight-saving boundary', () => {
    const before = buildInvite(
      { ...inviteData, slotStartAt: '2026-03-07T15:00:00.000Z', slotEndAt: '2026-03-07T16:30:00.000Z' },
      AT,
    );
    const after = buildInvite(
      { ...inviteData, slotStartAt: '2026-03-09T15:00:00.000Z', slotEndAt: '2026-03-09T16:30:00.000Z' },
      AT,
    );
    expect(property(before, 'DTSTART')).toBe('20260307T150000Z');
    expect(property(after, 'DTSTART')).toBe('20260309T150000Z');
    expect(descriptionOf(before)).toContain('Times in America/Denver: Mar 7, 2026, 8:00 AM – Mar 7, 2026, 9:30 AM');
    expect(descriptionOf(after)).toContain('Times in America/Denver: Mar 9, 2026, 9:00 AM – Mar 9, 2026, 10:30 AM');
    expect(descriptionOf(after)).toBe(
      inviteDescription({
        ...inviteData,
        slotStartAt: '2026-03-09T15:00:00.000Z',
        slotEndAt: '2026-03-09T16:30:00.000Z',
      }),
    );
    for (const ics of [before, after]) {
      expect(ics).not.toContain('TZID');
      expect(ics).not.toContain('VTIMEZONE');
    }
  });

  it('gives a Scout an entry with no more in it than the signup itself', () => {
    const ics = buildInvite(inviteData, AT);
    for (const absent of ['ORGANIZER', 'ATTENDEE', 'SEQUENCE', 'STATUS', 'RRULE', 'TRANSP', 'COST']) {
      expect(ics).not.toContain(absent);
    }
    const scoutLines = unfoldedLines(ics).filter((line) => line.includes(inviteData.profileId));
    expect(scoutLines).toEqual([`UID:${inviteUid(inviteData)}`]);
    expect(descriptionOf(ics)).not.toContain(inviteData.profileId);
  });

  it('drops the control characters RFC 5545 does not allow in text', () => {
    const ics = buildInvite(
      { ...inviteData, locationName: 'Basement\u0000 stall\u000B\u007F row\u001F 4', slotLabel: 'Sat\u0001 09:00' },
      AT,
    );
    const controls = [...ics].filter((character) => {
      const code = character.codePointAt(0) ?? 0;
      return code !== 0x0a && code !== 0x0d && (code < 0x20 || code === 0x7f);
    });
    expect(controls).toEqual([]);
    expect(ics).toContain('Basement stall row 4');
    expect(ics).toContain('Sat 09:00');
  });

  it('escapes the separators a calendar app reads as structure', () => {
    const ics = buildInvite(
      { ...inviteData, locationName: 'Back \\ slash, semi; colon: and\nnewline\r\nplus a no-break space' },
      AT,
    );
    expect(property(ics, 'LOCATION')).toBe('Back \\\\ slash\\, semi\\; colon: and\\nnewline\\nplus a no-break space');
    expect(inviteLocation(inviteData)).not.toContain('\\');
    for (const line of ics.split('\r\n')) expect(octets(line)).toBeLessThanOrEqual(75);
  });
});

describe('a downloaded invite stays the file it was', () => {
  it('is not rewritten when the signup is cancelled or the slot moves afterwards', () => {
    const downloaded = buildInvite(inviteData, AT);
    const moved = {
      ...inviteData,
      slotLabel: 'Moved to the fire station',
      slotStartAt: '2026-04-11T15:00:00.000Z',
      slotEndAt: '2026-04-11T17:00:00.000Z',
    };
    const later = buildInvite(moved, new Date('2026-04-01T12:00:00.000Z'));
    expect(downloaded).toContain('DTSTART:20260328T150000Z');
    expect(downloaded).toContain('SUMMARY:Show & Sell: First Sales — Library on Main');
    expect(downloaded).toContain('DTSTAMP:20260321T120000Z');
    expect(later).not.toContain('20260328T150000Z');
    expect(property(later, 'UID')).toBe(inviteUid(inviteData));
    expect(buildInvite(inviteData, AT)).toBe(downloaded);
  });

  it('refuses a selection that would put one UID in the file twice', () => {
    expect(() => buildCalendar([inviteData, { ...inviteData }], AT)).toThrow(/same slot for the same Scout/);
  });
});

describe('one calendar for several selected signups (BROWSER §6.3)', () => {
  it('writes one VEVENT per signup, each with its own UID', () => {
    const second = {
      ...inviteData,
      slotId: 'SLOT#midday',
      slotLabel: 'Midday',
      slotStartAt: '2026-03-28T17:00:00.000Z',
      slotEndAt: '2026-03-28T19:00:00.000Z',
    };
    const ics = buildCalendar([inviteData, second], AT);
    const lines = unfoldedLines(ics);
    expect(lines.filter((line) => line === 'BEGIN:VEVENT')).toHaveLength(2);
    expect(lines.filter((line) => line === 'END:VEVENT')).toHaveLength(2);
    expect(new Set(lines.filter((line) => line.startsWith('UID:'))).size).toBe(2);
    expect(lines.filter((line) => line.startsWith('DTSTAMP:'))).toHaveLength(2);
    expect(new Set(lines.filter((line) => line.startsWith('DTSTAMP:'))).size).toBe(1);
    expect(ics).toContain('SUMMARY:Show & Sell: Midday — Library on Main');
  });

  it('refuses a selection that would carry the same signup twice', () => {
    expect(() => buildCalendar([inviteData, { ...inviteData, locationName: 'Same slot, renamed event' }], AT)).toThrow(
      IcsBuildError,
    );
    expect(() => buildCalendar([inviteData, { ...inviteData }], AT)).toThrow(/same slot for the same Scout/);
  });

  it('refuses an over-64 KiB calendar instead of truncating it', () => {
    const wide = (count: number) =>
      Array.from({ length: count }, (_unused, index) => ({
        ...inviteData,
        slotId: `SLOT#${String(index).padStart(3, '0')}`,
        locationName: `Library on Main — ${'the corner entrance by the loading dock, '.repeat(30)}`,
      }));
    const fits = buildCalendar(wide(12), AT);
    expect(octets(fits)).toBeGreaterThan(0);
    expect(octets(fits)).toBeLessThanOrEqual(ICS_MAX_OCTETS);
    for (const line of fits.split('\r\n')) expect(octets(line)).toBeLessThanOrEqual(75);
    expect(() => buildCalendar(wide(15), AT)).toThrow(/maximum calendar file size/);
    expect(() => buildCalendar(wide(15), AT)).not.toThrow(/octet/i);
    try {
      buildCalendar(wide(15), AT);
    } catch (error) {
      expect((error as IcsBuildError).kind).toBe('oversize');
    }
  });

  it('refuses a slot whose time it cannot read, instead of writing an empty DTSTART', () => {
    for (const broken of ['not a time', '', '2026-13-45T99:99:99Z']) {
      expect(() => buildInvite({ ...inviteData, slotEndAt: broken }, AT)).toThrow(IcsBuildError);
      expect(() => buildInvite({ ...inviteData, slotStartAt: broken }, AT)).toThrow(
        /carries a time this writer cannot read/,
      );
    }
    expect(() => buildCalendar([inviteData, { ...inviteData, slotId: 'SLOT#midday', slotEndAt: 'nope' }], AT)).toThrow(
      /carries a time this writer cannot read/,
    );
  });

  it('writes a file name with no path in it, however the ids are shaped', () => {
    const hostile = inviteFileName({ showAndSellId: 'SSE#../../etc', slotId: 'SLOT|first' });
    expect(hostile).toBe('show-and-sell-SSE#..-..-etc-SLOT-first.ics');
    for (const forbidden of ['/', '\\', ':', '*', '?', '"', '<', '>', '|']) expect(hostile).not.toContain(forbidden);
    expect(calendarFileName([inviteData, { ...inviteData, slotId: 'SLOT#b' }])).toBe(
      'show-and-sell-SSE#library-2-slots.ics',
    );
    expect(inviteFileName({ showAndSellId: 'SSE#a'.repeat(300), slotId: 'SLOT#b'.repeat(300) })).toHaveLength(184);
    expect(inviteFileName({ showAndSellId: '', slotId: '' })).toBe('show-and-sell.ics');
    expect(inviteFileName({ showAndSellId: '-', slotId: '//' })).toBe('show-and-sell.ics');
  });

  it('refuses an empty selection, and names a file after what is inside it', () => {
    expect(() => buildCalendar([], AT)).toThrow(/no selected signup/);
    expect(calendarFileName([])).toBe('show-and-sell.ics');
    expect(calendarFileName([inviteData])).toBe(inviteFileName(inviteData));
    expect(calendarFileName([inviteData, { ...inviteData, slotId: 'SLOT#midday' }])).toBe(
      'show-and-sell-SSE#library-2-slots.ics',
    );
  });

  it('hands the file to the browser and revokes the address even when the click is refused', () => {
    const createObjectURL = vi.fn(() => 'blob:calendar');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(Object.create(URL), URL, { createObjectURL, revokeObjectURL }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('download blocked');
    });
    try {
      expect(() => downloadInvite('show-and-sell.ics', 'BEGIN:VCALENDAR')).toThrow('download blocked');
      expect(revokeObjectURL).toHaveBeenCalledWith('blob:calendar');
      expect(document.querySelector('a[href="blob:calendar"]')).toBeNull();
    } finally {
      vi.unstubAllGlobals();
      click.mockRestore();
    }
  });

  it("describes the slot in the Unit words, not in the browser's own zone", () => {
    const description = inviteDescription({ ...inviteData, slotLabel: null, unitDisplayName: null });
    expect(description).not.toContain('Slot:');
    expect(description).toContain('Unit: UNIT#pack-3149');
    expect(description).toContain('UTC: Mar 28, 2026, 3:00 PM – Mar 28, 2026, 4:30 PM');
  });

  it('reuses one TextEncoder and folds multi-byte UTF-8 and emoji lines at exact octet boundaries without splitting surrogates', () => {
    const OriginalTextEncoder = globalThis.TextEncoder;
    const encoderSpy = vi.fn(function (this: TextEncoder) {
      return new OriginalTextEncoder();
    });
    vi.stubGlobal('TextEncoder', encoderSpy);

    const cases = [
      'A'.repeat(73 - 'LOCATION:'.length),
      'A'.repeat(74 - 'LOCATION:'.length),
      `${'A'.repeat(72 - 'LOCATION:'.length)}é`,
      `${'A'.repeat(71 - 'LOCATION:'.length)}—`,
      `${'A'.repeat(70 - 'LOCATION:'.length)}—`,
      `${'A'.repeat(70 - 'LOCATION:'.length)}🎉tail`,
      'Café — 🎉 '.repeat(25),
    ];

    for (const locationName of cases) {
      const ics = buildInvite({ ...inviteData, locationName }, AT);
      for (const line of ics.split('\r\n')) {
        expect(new OriginalTextEncoder().encode(line).length).toBeLessThanOrEqual(75);
        expect(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/.test(line)).toBe(false);
      }
      expect(property(ics, 'LOCATION')).toBe(locationName);
    }

    expect(encoderSpy).not.toHaveBeenCalled();
  });
});
