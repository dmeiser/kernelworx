/**
 * Tests for the Show and Sell signup .ics builder (RFC 5545).
 */
// cspell:ignore VCALENDAR VEVENT DTSTART DTEND DTSTAMP PRODID CALSCALE TZID

import { describe, it, expect, vi } from 'vitest';
import {
  buildBoothSheetUrl,
  buildSignupIcs,
  buildSignupIcsFilename,
  downloadSignupIcs,
  type SignupIcsInput,
} from '../../src/lib/buildSignupIcs';

const baseInput: SignupIcsInput = {
  showAndSellId: 'ss-123',
  slotId: 'slot-456',
  profileId: 'profile-789',
  locationName: 'Library on Main',
  unitDisplayName: 'Spring Fling Unit',
  campaignName: 'Spring Campaign',
  unitTimezone: 'UTC',
  startAt: '2026-06-12T14:00:00Z',
  endAt: '2026-06-12T15:30:00Z',
  generatedAt: new Date('2026-01-02T03:04:05Z'),
};

const octets = (value: string): number => new TextEncoder().encode(value).length;

const physicalLines = (ics: string): string[] => ics.split('\r\n').slice(0, -1);

const unfold = (ics: string): string => ics.replace(/\r\n /g, '');

describe('buildSignupIcs', () => {
  describe('calendar envelope', () => {
    it('emits the RFC 5545 envelope with CRLF endings and a trailing CRLF', () => {
      const ics = buildSignupIcs(baseInput);
      expect(physicalLines(ics)[0]).toBe('BEGIN:VCALENDAR');
      expect(physicalLines(ics).at(-1)).toBe('END:VCALENDAR');
      expect(ics).toContain('VERSION:2.0\r\n');
      expect(ics).toContain('PRODID:-//KernelWorx//Show and Sell//EN\r\n');
      expect(ics).toContain('CALSCALE:GREGORIAN\r\n');
      expect(ics).toContain('METHOD:PUBLISH\r\n');
      expect(ics).toContain('BEGIN:VEVENT\r\n');
      expect(ics).toContain('END:VEVENT\r\n');
      expect(ics.endsWith('\r\n')).toBe(true);
      expect(ics.replace(/\r\n/g, '')).not.toMatch(/[\n\r]/);
    });

    it('builds a deterministic UID from the three ids', () => {
      const ics = buildSignupIcs(baseInput);
      expect(ics).toContain('UID:show-and-sell-ss-123-slot-456-profile-789@kernelworx.org\r\n');
    });

    it('strips whitespace and newlines out of the UID parts', () => {
      const ics = buildSignupIcs({
        ...baseInput,
        showAndSellId: ' ss\n123 ',
        slotId: ' s\nlot',
        profileId: 'pro file',
      });
      expect(ics).toContain('UID:show-and-sell-ss123-slot-profile@kernelworx.org\r\n');
    });

    it('derives DTSTAMP from generatedAt', () => {
      const ics = buildSignupIcs(baseInput);
      expect(ics).toContain('DTSTAMP:20260102T030405Z\r\n');
    });

    it('falls back to the current time when generatedAt is absent', () => {
      vi.useFakeTimers();
      vi.setSystemTime(new Date('2026-03-04T05:06:07Z'));
      const ics = buildSignupIcs({ ...baseInput, generatedAt: undefined });
      expect(ics).toContain('DTSTAMP:20260304T050607Z\r\n');
    });
  });

  describe('timezones', () => {
    it('emits UTC timestamps with a Z suffix', () => {
      const ics = buildSignupIcs(baseInput);
      expect(ics).toContain('DTSTART:20260612T140000Z\r\n');
      expect(ics).toContain('DTEND:20260612T153000Z\r\n');
      expect(ics).not.toContain('TZID');
    });

    it('emits TZID-qualified local times that survive a DST transition', () => {
      const ics = buildSignupIcs({
        ...baseInput,
        unitTimezone: 'America/Chicago',
        startAt: '2026-06-12T14:00:00Z',
        endAt: '2026-06-12T15:30:00Z',
      });
      expect(ics).toContain('DTSTART;TZID=America/Chicago:20260612T090000\r\n');
      expect(ics).toContain('DTEND;TZID=America/Chicago:20260612T103000\r\n');
    });

    it('emits winter standard-time offsets', () => {
      const ics = buildSignupIcs({
        ...baseInput,
        unitTimezone: 'America/Chicago',
        startAt: '2026-01-12T15:00:00Z',
        endAt: '2026-01-12T16:30:00Z',
      });
      expect(ics).toContain('DTSTART;TZID=America/Chicago:20260112T090000\r\n');
      expect(ics).toContain('DTEND;TZID=America/Chicago:20260112T103000\r\n');
    });

    it('normalizes an engine hour of 24 to 00', () => {
      const RealDateTimeFormat = Intl.DateTimeFormat;
      (Intl as any).DateTimeFormat = function () {
        return {
          formatToParts: () => [
            { type: 'month', value: '06' },
            { type: 'day', value: '12' },
            { type: 'year', value: '2026' },
            { type: 'hour', value: '24' },
            { type: 'minute', value: '00' },
            { type: 'second', value: '00' },
          ],
        };
      };
      try {
        const ics = buildSignupIcs({ ...baseInput, unitTimezone: 'America/Chicago' });
        expect(ics).toContain('DTSTART;TZID=America/Chicago:20260612T000000\r\n');
      } finally {
        (Intl as any).DateTimeFormat = RealDateTimeFormat;
      }
    });
  });

  describe('text properties', () => {
    it('summarizes the location with the slot label in parentheses', () => {
      const ics = buildSignupIcs({ ...baseInput, slotLabel: 'Saturday Morning' });
      expect(ics).toContain('SUMMARY:Show & Sell: Library on Main (Saturday Morning)\r\n');
      expect(unfold(ics)).toContain(
        'DESCRIPTION:Unit: Spring Fling Unit\\nCampaign: Spring Campaign\\nSlot: Saturday Morning\r\n',
      );
    });

    it('omits the parenthetical and the slot line when slotLabel is absent', () => {
      const ics = buildSignupIcs(baseInput);
      expect(ics).toContain('SUMMARY:Show & Sell: Library on Main\r\n');
      expect(unfold(ics)).toContain(
        'DESCRIPTION:Unit: Spring Fling Unit\\nCampaign: Spring Campaign\r\n',
      );
      expect(ics).not.toContain('Slot:');
    });

    it('escapes backslashes, semicolons, and commas in text values', () => {
      const ics = buildSignupIcs({ ...baseInput, locationName: 'A\\B;C,D' });
      expect(ics).toContain('SUMMARY:Show & Sell: A\\\\B\\;C\\,D\r\n');
      expect(ics).toContain('LOCATION:A\\\\B\\;C\\,D\r\n');
    });

    it('converts newlines in text values to literal backslash-n', () => {
      const ics = buildSignupIcs({ ...baseInput, slotLabel: 'line1\nline2' });
      expect(ics).toContain('SUMMARY:Show & Sell: Library on Main (line1\\nline2)\r\n');
    });

    it('uses the bare location name when no address is given', () => {
      const ics = buildSignupIcs(baseInput);
      expect(ics).toContain('LOCATION:Library on Main\r\n');
    });

    it('joins the location name and the trimmed address with an escaped comma', () => {
      const ics = buildSignupIcs({ ...baseInput, address: '  123 Main St  ' });
      expect(ics).toContain('LOCATION:Library on Main\\, 123 Main St\r\n');
    });

    it('treats a null or blank address as missing', () => {
      const nullAddress = buildSignupIcs({ ...baseInput, address: null });
      const blankAddress = buildSignupIcs({ ...baseInput, address: '   ' });
      expect(nullAddress).toContain('LOCATION:Library on Main\r\n');
      expect(blankAddress).toContain('LOCATION:Library on Main\r\n');
    });

    it('escapes both the joining comma and commas inside the location and address once', () => {
      const ics = buildSignupIcs({ ...baseInput, locationName: 'Hall, East', address: '123 Main, St' });
      expect(ics).toContain('LOCATION:Hall\\, East\\, 123 Main\\, St\r\n');
      expect(ics).not.toContain('\\\\,');
    });

    it('escapes slotLabel, unit, and campaign in DESCRIPTION exactly once', () => {
      const ics = buildSignupIcs({
        ...baseInput,
        unitDisplayName: 'Unit, A',
        campaignName: 'Fall; 2026',
        slotLabel: 'AM, shift; 1\\2',
      });
      expect(unfold(ics)).toContain(
        'DESCRIPTION:Unit: Unit\\, A\\nCampaign: Fall\\; 2026\\nSlot: AM\\, shift\\; 1\\\\2\r\n',
      );
      expect(unfold(ics)).not.toContain('Slot: AM\\\\,');
    });
  });

  describe('line folding', () => {
    it('keeps every physical line within 75 octets', () => {
      const ics = buildSignupIcs({ ...baseInput, locationName: 'Library'.repeat(12) });
      for (const line of physicalLines(ics)) {
        expect(octets(line)).toBeLessThanOrEqual(75);
      }
      expect(unfold(ics)).toContain(
        'SUMMARY:Show & Sell: ' +
          'Library'.repeat(12) +
          '\r\n',
      );
    });

    it('folds with CRLF followed by a single space', () => {
      const ics = buildSignupIcs({ ...baseInput, locationName: 'Library'.repeat(12) });
      expect(ics).toContain('\r\n ');
      expect(unfold(ics)).not.toContain('\r\n ');
    });

    it('never splits a multi-byte character across the fold', () => {
      const ics = buildSignupIcs({ ...baseInput, locationName: 'Café 🎪 '.repeat(10) });
      for (const line of physicalLines(ics)) {
        expect(octets(line)).toBeLessThanOrEqual(75);
        expect(line).not.toContain('\uFFFD');
      }
      expect(unfold(ics)).toContain('SUMMARY:Show & Sell: Café 🎪 Café 🎪 Café 🎪');
    });
  });

  describe('booth sheet URL', () => {
    const boothUrl = 'https://kernelworx.app/show-sells/ss-123/booth-sheet';

    it('emits a URL property and a Booth Sales Sheet description line', () => {
      const ics = buildSignupIcs({ ...baseInput, boothSheetUrl: boothUrl });
      expect(unfold(ics)).toContain(`URL:${boothUrl}\r\n`);
      expect(unfold(ics)).toContain(`Booth Sales Sheet (PDF): ${boothUrl}`);
    });

    it('places the URL property after the DESCRIPTION property and immediately before END:VEVENT', () => {
      const ics = buildSignupIcs({ ...baseInput, boothSheetUrl: boothUrl });
      const lines = physicalLines(ics);
      const descriptionIndex = lines.findIndex((line) => line.startsWith('DESCRIPTION:'));
      const urlIndex = lines.findIndex((line) => line.startsWith('URL:'));
      expect(descriptionIndex).toBeGreaterThanOrEqual(0);
      expect(urlIndex).toBeGreaterThan(descriptionIndex);
      // Anything between the DESCRIPTION property and the URL property is a folded continuation.
      for (const line of lines.slice(descriptionIndex + 1, urlIndex)) {
        expect(line.startsWith(' ')).toBe(true);
      }
      expect(lines[urlIndex + 1]).toBe('END:VEVENT');
    });

    it('folds a long booth URL so every physical line stays within 75 octets', () => {
      const longUrl = `https://kernelworx.app/show-sells/${'x'.repeat(200)}/booth-sheet`;
      const ics = buildSignupIcs({ ...baseInput, boothSheetUrl: longUrl });
      for (const line of physicalLines(ics)) {
        expect(octets(line)).toBeLessThanOrEqual(75);
      }
      expect(unfold(ics)).toContain(`URL:${longUrl}\r\n`);
      expect(unfold(ics)).toContain(`Booth Sales Sheet (PDF): ${longUrl}`);
    });

    it('strips CR/LF injection attempts from the URL property', () => {
      const ics = buildSignupIcs({
        ...baseInput,
        boothSheetUrl: 'https://kernelworx.app/x\r\nBEGIN:VEVENT\r\nINJECT:1',
      });
      const lines = physicalLines(ics);
      expect(lines.filter((line) => line === 'BEGIN:VEVENT')).toHaveLength(1);
      expect(lines.some((line) => line.startsWith('INJECT:'))).toBe(false);
      expect(unfold(ics)).toContain('URL:https://kernelworx.app/xBEGIN:VEVENTINJECT:1');
    });

    it('emits no URL line and no booth description line when boothSheetUrl is omitted, null, or blank', () => {
      for (const boothSheetUrl of [undefined, null, '', '   ']) {
        const ics = buildSignupIcs({ ...baseInput, boothSheetUrl });
        expect(physicalLines(ics).some((line) => line.startsWith('URL:'))).toBe(false);
        expect(unfold(ics)).not.toContain('Booth Sales Sheet');
      }
    });
  });
});

describe('buildBoothSheetUrl', () => {
  it('builds the canonical clean-slash booth-sheet URL', () => {
    expect(buildBoothSheetUrl('https://kernelworx.app/', 'ss-123')).toBe(
      'https://kernelworx.app/show-sells/ss-123/booth-sheet',
    );
  });

  it('strips every trailing slash from the origin', () => {
    expect(buildBoothSheetUrl('https://kernelworx.app///', 'ss-123')).toBe(
      'https://kernelworx.app/show-sells/ss-123/booth-sheet',
    );
    expect(buildBoothSheetUrl('https://kernelworx.app', 'ss-123')).toBe(
      'https://kernelworx.app/show-sells/ss-123/booth-sheet',
    );
  });

  it('percent-encodes special characters in the event id and emits no query string', () => {
    const url = buildBoothSheetUrl('https://kernelworx.app/', 'ss 123/a?b#c&d');
    expect(url).toBe('https://kernelworx.app/show-sells/ss%20123%2Fa%3Fb%23c%26d/booth-sheet');
    expect(url).not.toContain('?');
    expect(url).not.toContain('#');
    expect(url).not.toContain('&');
  });
});

describe('buildSignupIcsFilename', () => {
  it('slugifies the location and appends the start date', () => {
    expect(buildSignupIcsFilename('Library on Main', '2026-09-12T09:00:00')).toBe(
      'show-and-sell-library-on-main-2026-09-12.ics',
    );
  });

  it('reads the date from an offset or Z-suffixed ISO string', () => {
    expect(buildSignupIcsFilename('Library on Main', '2026-09-12T14:00:00-05:00')).toBe(
      'show-and-sell-library-on-main-2026-09-12.ics',
    );
    expect(buildSignupIcsFilename('Library on Main', '2026-09-12T14:00:00Z')).toBe(
      'show-and-sell-library-on-main-2026-09-12.ics',
    );
  });

  it('strips punctuation from the slug', () => {
    expect(buildSignupIcsFilename('Main St. #2', '2026-09-12T00:00:00Z')).toBe(
      'show-and-sell-main-st-2-2026-09-12.ics',
    );
  });

  it('falls back to the bare stem when the location slugifies to nothing', () => {
    expect(buildSignupIcsFilename('!!!', '2026-09-12T00:00:00Z')).toBe(
      'show-and-sell-2026-09-12.ics',
    );
  });

  it('omits the date when startAt has no ISO date prefix', () => {
    expect(buildSignupIcsFilename('Library on Main', 'whenever')).toBe(
      'show-and-sell-library-on-main.ics',
    );
  });
});

describe('downloadSignupIcs', () => {
  it('downloads the calendar as a text/calendar blob', () => {
    const createObjectURL = vi.fn((_blob: Blob) => 'blob:mock-url');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const createSpy = vi.spyOn(document, 'createElement');

    downloadSignupIcs({ ...baseInput, locationName: 'Library on Main' });

    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(createObjectURL.mock.calls[0][0].type).toBe('text/calendar;charset=utf-8');
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-url');
    expect(clickSpy).toHaveBeenCalled();
    const anchor = createSpy.mock.results[0].value as HTMLAnchorElement;
    expect(anchor.getAttribute('href')).toBe('blob:mock-url');
    expect(anchor.getAttribute('download')).toBe('show-and-sell-library-on-main-2026-06-12.ics');

    vi.unstubAllGlobals();
  });
});
