/* cspell:ignore CALSCALE DTSTAMP Kolkata PRODID TZID TZNAME TZOFFSETFROM TZOFFSETTO VTIMEZONE */
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  buildSignupsIcs,
  buildSignupIcs,
  buildSignupIcsFilename,
  downloadSignupsIcs,
  type SignupIcsInput,
} from './buildSignupIcs';

const encoder = new TextEncoder();

function baseInput(overrides: Partial<SignupIcsInput> = {}): SignupIcsInput {
  return {
    showAndSellId: 'EVENT#ev-1',
    slotId: 'SLOT#1',
    profileId: 'PROFILE#avery',
    summary: 'Show & Sell Shift',
    startAt: '2026-07-15T15:00:00Z',
    endAt: '2026-07-15T16:30:00Z',
    timezone: 'America/Denver',
    dtstamp: new Date('2026-07-01T12:00:00Z'),
    ...overrides,
  };
}

function unfold(ics: string): string {
  return ics.replace(/\r\n /g, '');
}

describe('lib/buildSignupIcs', () => {
  it('emits RFC 5545 VCALENDAR with deterministic UID, UTC DTSTAMP, and TZID wall-clock times across DST', () => {
    const summer = buildSignupIcs(
      baseInput({
        locationName: 'Market Square',
        address: '100 Main St, Denver, CO',
        description: 'Bring apron',
      }),
    );
    expect(summer.endsWith('\r\n')).toBe(true);
    const flatSummer = unfold(summer);
    expect(flatSummer).toContain('BEGIN:VCALENDAR\r\n');
    expect(flatSummer).toContain('VERSION:2.0\r\n');
    expect(flatSummer).toContain('PRODID:-//KernelWorx//Show & Sell//EN\r\n');
    expect(flatSummer).toContain('CALSCALE:GREGORIAN\r\nMETHOD:PUBLISH\r\n');
    expect(flatSummer).toContain(
      'BEGIN:VTIMEZONE\r\nTZID:America/Denver\r\nBEGIN:DAYLIGHT\r\nDTSTART:20260715T090000\r\nTZOFFSETFROM:-0600\r\nTZOFFSETTO:-0600\r\nTZNAME:MDT\r\nEND:DAYLIGHT\r\nEND:VTIMEZONE\r\n',
    );
    expect(flatSummer).toContain('UID:EVENT_23ev-1.SLOT_231.PROFILE_23avery@kernelworx.app\r\n');
    expect(flatSummer).toContain('DTSTAMP:20260701T120000Z\r\n');
    expect(flatSummer).toContain('DTSTART;TZID=America/Denver:20260715T090000\r\n');
    expect(flatSummer).toContain('DTEND;TZID=America/Denver:20260715T103000\r\n');
    expect(flatSummer).toContain('LOCATION:Market Square\\, 100 Main St\\, Denver\\, CO\r\n');
    expect(flatSummer).toContain('DESCRIPTION:Bring apron\r\n');
    expect(flatSummer).toContain('END:VEVENT\r\nEND:VCALENDAR\r\n');

    const winter = buildSignupIcs(
      baseInput({
        startAt: '2026-01-15T16:00:00Z',
        endAt: '2026-01-15T18:00:00Z',
        dtstamp: '2026-01-01T00:00:00Z',
      }),
    );
    expect(unfold(winter)).toContain(
      'BEGIN:VTIMEZONE\r\nTZID:America/Denver\r\nBEGIN:STANDARD\r\nDTSTART:20260115T090000\r\nTZOFFSETFROM:-0700\r\nTZOFFSETTO:-0700\r\nTZNAME:MST\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n',
    );
    expect(unfold(winter)).toContain('DTSTART;TZID=America/Denver:20260115T090000\r\n');
    expect(unfold(winter)).toContain('DTEND;TZID=America/Denver:20260115T110000\r\n');
    expect(unfold(winter)).toContain('DTSTAMP:20260101T000000Z\r\n');

    const midnight = buildSignupIcs(
      baseInput({
        startAt: '2026-07-15T06:00:00Z',
        endAt: '2026-07-15T07:00:00Z',
      }),
    );
    expect(unfold(midnight)).toContain('DTSTART;TZID=America/Denver:20260715T000000\r\n');
  });

  it('normalizes explicit UIDs, supports default dtstamp, and handles empty or partial LOCATION', () => {
    const withDomain = buildSignupIcs(baseInput({ uid: 'custom-uid@example.org', locationName: 'Grocery Booth' }));
    expect(unfold(withDomain)).toContain('UID:custom-uid@example.org\r\n');
    expect(unfold(withDomain)).toContain('LOCATION:Grocery Booth\r\n');
    expect(unfold(withDomain)).not.toContain('DESCRIPTION:');

    const withoutDomain = buildSignupIcs(
      baseInput({ uid: 'custom-id\r\nBAD', locationName: '   ', address: '', dtstamp: undefined }),
    );
    expect(unfold(withoutDomain)).toContain('UID:custom-idBAD@kernelworx.app\r\n');
    expect(unfold(withoutDomain)).not.toContain('LOCATION:');
    expect(unfold(withoutDomain)).toMatch(/DTSTAMP:\d{8}T\d{6}Z\r\n/);

    const strippedEmptyUid = buildSignupIcs(baseInput({ uid: '!!!' }));
    expect(unfold(strippedEmptyUid)).toContain('UID:EVENT_23ev-1.SLOT_231.PROFILE_23avery@kernelworx.app\r\n');
  });

  it('falls back to UTC Z for invalid or unsafe timezones and throws on invalid dates', () => {
    const badTz = buildSignupIcs(baseInput({ timezone: 'Not/A_Zone' }));
    expect(unfold(badTz)).toContain('DTSTART:20260715T150000Z\r\n');
    expect(unfold(badTz)).not.toContain('TZID=');

    const injectedTz = buildSignupIcs(baseInput({ timezone: 'America/Denver\r\nX-EVIL:1' }));
    expect(unfold(injectedTz)).toContain('DTSTART:20260715T150000Z\r\n');
    expect(unfold(injectedTz)).not.toContain('X-EVIL');

    expect(() => buildSignupIcs(baseInput({ startAt: 'not-a-date' }))).toThrow(/Invalid startAt/);
    expect(() => buildSignupIcs(baseInput({ endAt: 'bad' }))).toThrow(/Invalid endAt/);
    expect(() => buildSignupIcs(baseInput({ startAt: '2026-07-15T18:00:00Z', endAt: '2026-07-15T16:00:00Z' }))).toThrow(
      /endAt must not be before startAt/,
    );
  });

  it('escapes RFC 5545 delimiters, strips control characters, and blocks CRLF property injection', () => {
    const ics = buildSignupIcs(
      baseInput({
        summary: 'Booth; A, B\\C\r\nX-INJECTED:1\u0000\u0007\rline2\nline3',
      }),
    );
    const flat = unfold(ics);
    expect(flat).toContain('SUMMARY:Booth\\; A\\, B\\\\C\\nX-INJECTED:1\\nline2\\nline3\r\n');
    expect(ics).not.toMatch(/\r\nX-INJECTED:/);
  });

  it('folds long multi-byte UTF-8 lines at 75 octets without splitting code points and caps at 65536 bytes', () => {
    const summary = `Café 🌟 Popcorn ${'🍿'.repeat(30)}`;
    const ics = buildSignupIcs(baseInput({ summary }));
    const physicalLines = ics.split('\r\n').filter((line) => line.length > 0);
    for (const line of physicalLines) {
      expect(encoder.encode(line).byteLength).toBeLessThanOrEqual(75);
    }
    expect(unfold(ics)).toContain(`SUMMARY:${summary}\r\n`);

    expect(() => buildSignupIcs(baseInput({ description: 'A'.repeat(66000) }))).toThrow(/65536 byte limit/);
  });

  it('omits VTIMEZONE for UTC, emits dual blocks across DST transitions, and skips non-alphanumeric TZNAME', () => {
    const utcIcs = buildSignupIcs(baseInput({ timezone: 'UTC' }));
    expect(unfold(utcIcs)).not.toContain('BEGIN:VTIMEZONE');

    const dstCross = buildSignupIcs(
      baseInput({
        startAt: '2026-03-08T08:00:00Z',
        endAt: '2026-03-08T10:00:00Z',
        timezone: 'America/Denver',
      }),
    );
    const flatCross = unfold(dstCross);
    expect(flatCross).toContain(
      'BEGIN:STANDARD\r\nDTSTART:20260308T010000\r\nTZOFFSETFROM:-0700\r\nTZOFFSETTO:-0700\r\n',
    );
    // RFC 5545 §3.6.5: spring-forward onset is 2026-03-08T09:00:00Z expressed in MST (-0700) => 02:00:00.
    expect(flatCross).toContain(
      'BEGIN:DAYLIGHT\r\nDTSTART:20260308T020000\r\nTZOFFSETFROM:-0700\r\nTZOFFSETTO:-0600\r\n',
    );

    const fallBack = buildSignupIcs(
      baseInput({
        startAt: '2026-11-01T07:00:00Z',
        endAt: '2026-11-01T09:00:00Z',
        timezone: 'America/Denver',
      }),
    );
    const flatFallBack = unfold(fallBack);
    expect(flatFallBack).toContain(
      'BEGIN:DAYLIGHT\r\nDTSTART:20261101T010000\r\nTZOFFSETFROM:-0600\r\nTZOFFSETTO:-0600\r\n',
    );
    // RFC 5545 §3.6.5: fall-back onset is 2026-11-01T08:00:00Z expressed in MDT (-0600) => 02:00:00.
    expect(flatFallBack).toContain(
      'BEGIN:STANDARD\r\nDTSTART:20261101T020000\r\nTZOFFSETFROM:-0600\r\nTZOFFSETTO:-0700\r\n',
    );

    const kolkata = buildSignupIcs(
      baseInput({
        startAt: '2026-07-15T12:00:00Z',
        endAt: '2026-07-15T14:00:00Z',
        timezone: 'Asia/Kolkata',
      }),
    );
    const flatKolkata = unfold(kolkata);
    expect(flatKolkata).toContain('TZOFFSETFROM:+0530\r\nTZOFFSETTO:+0530\r\n');
    expect(flatKolkata).not.toContain('TZNAME:');
  });

  it('builds one VCALENDAR with a shared VTIMEZONE and multiple VEVENTs across timezones', () => {
    const multi = buildSignupsIcs([
      baseInput({ uid: 'shift-1@kernelworx.app', summary: 'Morning Shift' }),
      baseInput({
        uid: 'shift-2@kernelworx.app',
        summary: 'Afternoon Shift',
        startAt: '2026-07-16T15:00:00Z',
        endAt: '2026-07-16T16:30:00Z',
      }),
      baseInput({
        uid: 'shift-3@kernelworx.app',
        timezone: 'UTC',
        startAt: '2026-07-17T15:00:00Z',
        endAt: '2026-07-17T16:00:00Z',
      }),
      baseInput({
        uid: 'shift-4@kernelworx.app',
        timezone: 'America/New_York',
        startAt: '2026-07-18T13:00:00Z',
        endAt: '2026-07-18T14:00:00Z',
      }),
    ]);
    const flat = unfold(multi);
    expect(flat.match(/BEGIN:VCALENDAR/g)).toHaveLength(1);
    expect(flat.match(/END:VCALENDAR/g)).toHaveLength(1);
    expect(flat.match(/BEGIN:VEVENT/g)).toHaveLength(4);
    expect(flat.match(/END:VEVENT/g)).toHaveLength(4);
    expect(flat.match(/BEGIN:VTIMEZONE/g)).toHaveLength(2);
    expect(flat).toContain('TZID:America/Denver');
    expect(flat).toContain('TZID:America/New_York');
    expect(flat).toContain('SUMMARY:Morning Shift');
    expect(flat).toContain('SUMMARY:Afternoon Shift');
    expect(flat).toContain('DTSTART:20260717T150000Z');
    expect(flat).toContain('DTEND:20260717T160000Z');
    expect(flat).not.toContain('TZID=UTC');
    expect(flat).not.toContain('TZID:UTC');
  });

  it('merges overlapping timezone ranges for multi-day events and validates every input before emitting', () => {
    const merged = buildSignupsIcs([
      baseInput({
        showAndSellId: 'ev-b',
        slotId: 's1',
        startAt: '2026-03-08T08:00:00Z',
        endAt: '2026-03-08T09:00:00Z',
        uid: null,
      }),
      baseInput({
        showAndSellId: 'ev-a',
        slotId: 's2',
        startAt: '2026-03-07T16:00:00Z',
        endAt: '2026-03-08T11:00:00Z',
        uid: '',
      }),
    ]);
    const flat = unfold(merged);
    expect(flat).toContain('TZID:America/Denver');
    expect(flat).toContain('UID:ev-a.s2.PROFILE_23avery@kernelworx.app');
    expect(buildSignupsIcs([])).toContain('BEGIN:VCALENDAR\r\n');

    expect(() =>
      buildSignupsIcs([baseInput(), baseInput({ startAt: '2026-07-15T18:00:00Z', endAt: '2026-07-15T17:00:00Z' })]),
    ).toThrow(/endAt must not be before startAt/);
    expect(() =>
      buildSignupsIcs([
        baseInput({ summary: 'A'.repeat(33000) }),
        baseInput({ uid: 'second-uid', summary: 'B'.repeat(33000) }),
      ]),
    ).toThrow(/65536 byte limit/);
  });

  it('builds auto DESCRIPTION from unit, campaign, and slot fields and honors explicit description', () => {
    const allParts = unfold(
      buildSignupIcs(
        baseInput({
          unitDisplayName: ' Denver Pack 149 ',
          campaignName: ' Fall 2026 ',
          slotLabel: ' Morning ',
          slotWindow: ' 9:00 AM - 10:30 AM ',
        }),
      ),
    );
    expect(allParts).toContain('DESCRIPTION:Unit: Denver Pack 149\\nCampaign: Fall 2026\\nSlot: Morning (9:00 AM - 10:30 AM)\r\n');

    const labelOnly = unfold(
      buildSignupIcs(baseInput({ slotLabel: ' Shift A ', unitDisplayName: '   ' })),
    );
    expect(labelOnly).toContain('DESCRIPTION:Slot: Shift A\r\n');
    expect(labelOnly).not.toContain('Unit:');
    expect(labelOnly).not.toContain('Campaign:');

    const equalLabelWindow = unfold(
      buildSignupIcs(baseInput({ slotLabel: 'Same', slotWindow: ' Same ', campaignName: 'Camp' })),
    );
    expect(equalLabelWindow).toContain('DESCRIPTION:Campaign: Camp\\nSlot: Same\r\n');

    const windowOnly = unfold(buildSignupIcs(baseInput({ slotWindow: '10:00-11:00' })));
    expect(windowOnly).toContain('DESCRIPTION:Slot: 10:00-11:00\r\n');

    const explicit = unfold(
      buildSignupIcs(
        baseInput({
          description: '  Custom desc  ',
          unitDisplayName: 'Unit X',
          campaignName: 'Camp X',
          slotLabel: 'Slot X',
        }),
      ),
    );
    expect(explicit).toContain('DESCRIPTION:Custom desc\r\n');

    const blankExplicit = unfold(
      buildSignupIcs(baseInput({ description: '   ', unitDisplayName: 'Unit Y', slotWindow: '  ' })),
    );
    expect(blankExplicit).toContain('DESCRIPTION:Unit: Unit Y\r\n');

    const empty = unfold(buildSignupIcs(baseInput({ description: '', slotLabel: '', slotWindow: '' })));
    expect(empty).not.toContain('DESCRIPTION:');
  });

  describe('buildSignupIcsFilename', () => {
    it('computes timezone-local YYYY-MM-DD and slugifies location names with safe fallbacks', () => {
      expect(buildSignupIcsFilename('Main Market!', '2026-07-15T02:00:00Z', 'America/Denver')).toBe(
        'show-and-sell-main-market-2026-07-14.ics',
      );
      expect(buildSignupIcsFilename('  Grocery -- Booth #2 ', '2026-07-15T15:00:00Z', 'UTC')).toBe(
        'show-and-sell-grocery-booth-2-2026-07-15.ics',
      );
      expect(buildSignupIcsFilename(null, '2026-07-15T15:00:00Z', 'Not/A_Zone')).toBe(
        'show-and-sell-event-2026-07-15.ics',
      );
      expect(buildSignupIcsFilename(undefined, '2026-07-15T15:00:00Z', '')).toBe(
        'show-and-sell-event-2026-07-15.ics',
      );
      expect(buildSignupIcsFilename('---', 'bad-date', 'America/Denver')).toBe(
        'show-and-sell-event-1970-01-01.ics',
      );
    });
  });

  describe('downloadSignupsIcs', () => {
    afterEach(() => {
      vi.restoreAllMocks();
      vi.unstubAllGlobals();
    });

    it('downloads a single multi-VEVENT blob with .ics extension handling', async () => {
      const createObjectURL = vi.fn(() => 'blob:multi-ics');
      const revokeObjectURL = vi.fn();
      vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
      const names: string[] = [];
      vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
        names.push(this.getAttribute('download') ?? '');
      });
      const blobSpy = vi.spyOn(globalThis, 'Blob');

      downloadSignupsIcs([baseInput({ uid: 'one' }), baseInput({ uid: 'two', showAndSellId: 'ev2' })], 'my-shifts');
      downloadSignupsIcs([baseInput()], 'already.ics');

      expect(names).toEqual(['my-shifts.ics', 'already.ics']);
      expect(createObjectURL).toHaveBeenCalledTimes(2);
      expect(revokeObjectURL).toHaveBeenCalledTimes(2);
      const firstParts = blobSpy.mock.calls[0]?.[0] as BlobPart[];
      const text = firstParts.map((part) => String(part)).join('');
      expect(unfold(text).match(/BEGIN:VEVENT/g)).toHaveLength(2);
    });
  });
});
