/**
 * The shared browser ICS writer (checklist §7.3.4; CAL-01, CAL-02; BROWSER §6.3).
 *
 * The bytes are what a Scout's calendar app reads, so the assertions unfold the
 * file the way a parser does and measure a fold in octets. Three things a reviewer
 * should look for first:
 *
 * - **One instant, spelled twice.** `DTSTART`/`DTEND` carry UTC with an explicit
 *   marker, and the Unit's IANA zone is named in the description with the wall
 *   times spelled in it — across a daylight-saving boundary, where a writer that
 *   carried wall-clock times or invented a `TZID` without a `VTIMEZONE` block puts
 *   the Scout an hour out.
 * - **The UID is the entry's identity.** A re-download keeps it (CAL-01), and a
 *   selection that would put one UID in a file twice is refused rather than
 *   emitted for a calendar app to collapse silently.
 * - **The file is a snapshot, and it is bounded.** Cancelling the signup afterwards
 *   cannot reach a file already handed over (CAL-02), and an over-64 KiB calendar
 *   is refused instead of truncated — a truncated calendar is a file the app
 *   rejects with a message that names nothing.
 */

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

/** RFC 5545 folds a long property with CRLF + space; a parser unfolds it first. */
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
  // A property value arrives escaped; unescaping it is what the calendar app does
  // before it shows the Scout anything, so this is the text worth asserting on.
  return property(ics, 'DESCRIPTION')
    .replace(/\\\\/g, '\\')
    .replace(/\\n/g, '\n')
    .replace(/\\;/g, ';')
    .replace(/\\,/g, ',');
}

function octets(value: string): number {
  return new TextEncoder().encode(value).length;
}

/** Minutes between two `YYYYMMDDTHHMMSSZ` stamps as the file writes them. */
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

// --- the browser-built invite (CAL-01, CAL-02) -----------------------------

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
    // RFC 5545 folds a long line at 75 octets with CRLF + space, and the UID line
    // is long by construction, so the unfolded copy is what a calendar app parses.
    const lines = ics.split('\r\n ').join('').split('\r\n');
    expect(lines[0]).toBe('BEGIN:VCALENDAR');
    expect(lines).toContain('VERSION:2.0');
    expect(lines.filter((line) => line === 'BEGIN:VEVENT')).toHaveLength(1);
    expect(lines.filter((line) => line === 'END:VEVENT')).toHaveLength(1);
    expect(lines).toContain(`UID:${inviteUid(inviteData)}`);
    expect(ics).toContain('SUMMARY:Show & Sell: First Sales — Library on Main');
    expect(ics).toContain('LOCATION:Library on Main');
    // The Unit's zone is named in prose, with the times spelled in it. The
    // description is folded, so it is read back unfolded.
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
    // `\r\n` and `\n` are both breaks to this writer, and both become the `\n` RFC 5545
    // asks for. A bare carriage return is not one, but a reader that honours it would
    // split the property mid-line and lose the rest of the address, so it is escaped
    // too — and nothing but a line ending may leave a raw CR in the file.
    const ics = buildInvite({ ...inviteData, locationName: 'Library\rMain' }, new Date('2026-03-21T12:00:00.000Z'));
    expect(ics).toContain('LOCATION:Library\\nMain');
    expect(ics).not.toContain('Library\rMain');
    expect(ics.split('\r\n').join('')).not.toContain('\r');
  });

  it('folds by octets, which is what a calendar app counts', () => {
    // An em dash is three octets, so a name measured in characters can still put a
    // line over the limit the format allows.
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

// --- arbitrary durations, the Unit's zone, and a Scout who is not the Admin ----

describe('the slot interval a calendar app receives (CAL-01)', () => {
  it('writes a 90, 120, and 180-minute slot from the stored interval', () => {
    // Slots are 90, 120 and 180 minutes long in this product (SS-SM-06, SSE-03), so
    // nothing in the writer may assume an hour or a half-hour.
    for (const minutes of [90, 120, 180]) {
      const start = '2026-03-28T15:00:00.000Z';
      const end = new Date(Date.parse(start) + minutes * 60000).toISOString();
      const ics = buildInvite({ ...inviteData, slotStartAt: start, slotEndAt: end }, AT);
      expect(minutesApart(property(ics, 'DTEND'), property(ics, 'DTSTART'))).toBe(minutes);
    }
  });

  it('spells the same instant through the Unit zone on both sides of a daylight-saving boundary', () => {
    // Denver springs forward on 2026-03-08. Both slots start at 15:00Z, two days
    // apart, and both carry that one instant as UTC; the wall time the description
    // spells moves from 8:00 AM (MST) to 9:00 AM (MDT). A writer that stored wall
    // times, or that attached a TZID with no VTIMEZONE behind it, is an invite that
    // lands an hour out — which is the whole harm CAL-01 exists to prevent.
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
    // The escaped property round-trips to exactly the description the writer built.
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
    // The Scout who is not the Unit Admin reads their own signup's calendar data and
    // nothing else, so the file carries no organizer, no attendee list, no status,
    // no recurrence and no money. The Scout's own id appears in exactly one place:
    // the UID that makes a re-download update this entry instead of duplicating it.
    const ics = buildInvite(inviteData, AT);
    for (const absent of ['ORGANIZER', 'ATTENDEE', 'SEQUENCE', 'STATUS', 'RRULE', 'TRANSP', 'COST']) {
      expect(ics).not.toContain(absent);
    }
    const scoutLines = unfoldedLines(ics).filter((line) => line.includes(inviteData.profileId));
    expect(scoutLines).toEqual([`UID:${inviteUid(inviteData)}`]);
    expect(descriptionOf(ics)).not.toContain(inviteData.profileId);
  });

  it('drops the control characters RFC 5545 does not allow in text', () => {
    // A NUL, a vertical tab or a DEL inside an Admin's location name is not escaped by
    // the separator rules below: it travels into the file as-is, and a strict calendar
    // reader rejects the whole calendar for one stray byte. Dropping it loses nothing a
    // Scout reads; the printable text and the separators around it survive.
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
    // The escaped value survives unfolding intact, which is the only way a location
    // with a comma in it arrives at the Scout's calendar as one location.
    expect(inviteLocation(inviteData)).not.toContain('\\');
    for (const line of ics.split('\r\n')) expect(octets(line)).toBeLessThanOrEqual(75);
  });
});

// --- the file is a snapshot, and it is bounded (CAL-02, §7.3.4) ---------------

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
    // The entry identity does not move with the edit, so the Scout's app updates the
    // entry it already has; deleting the cancelled place stays the Scout's act.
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
    // One generation stamp for the whole file, not one per event pretending to be
    // an older download.
    expect(new Set(lines.filter((line) => line.startsWith('DTSTAMP:'))).size).toBe(1);
    expect(ics).toContain('SUMMARY:Show & Sell: Midday — Library on Main');
  });

  it('refuses a selection that would carry the same signup twice', () => {
    // The refusal covers the same signup arriving twice (a double-click, a stale
    // selection), even when the copy carries different text: no partial file is
    // produced for the Scout to half-import.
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
    expect(() => buildCalendar(wide(15), AT)).toThrow(/octet limit/);
    try {
      buildCalendar(wide(15), AT);
    } catch (error) {
      expect((error as IcsBuildError).kind).toBe('oversize');
    }
  });

  it('refuses a slot whose time it cannot read, instead of writing an empty DTSTART', () => {
    // An empty `DTSTART:` is a file every calendar app rejects without naming the entry
    // that broke, so a half-imported calendar is not an option here.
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
    // The ids are server-minted and normally ordinary, but the name goes to the browser
    // as an attachment name, and a `../` or a separator there is a path.
    const hostile = inviteFileName({ showAndSellId: 'SSE#../../etc', slotId: 'SLOT|first' });
    // The separators collapse; `#` survives because it is legal in a file name and the
    // ids this application mints carry it.
    expect(hostile).toBe('show-and-sell-SSE#..-..-etc-SLOT-first.ics');
    for (const forbidden of ['/', '\\', ':', '*', '?', '"', '<', '>', '|']) expect(hostile).not.toContain(forbidden);
    expect(calendarFileName([inviteData, { ...inviteData, slotId: 'SLOT#b' }])).toBe(
      'show-and-sell-SSE#library-2-slots.ics',
    );
    expect(inviteFileName({ showAndSellId: 'SSE#a'.repeat(300), slotId: 'SLOT#b'.repeat(300) })).toHaveLength(184);
    expect(inviteFileName({ showAndSellId: '', slotId: '' })).toBe('show-and-sell.ics');
    // An id that survives the reduction as nothing but separators has no name in it.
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
});
