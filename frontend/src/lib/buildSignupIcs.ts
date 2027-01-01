/** RFC 5545 VCALENDAR/VEVENT builder for Show and Sell signup slots. */
// cspell:ignore VCALENDAR VEVENT DTSTART DTEND DTSTAMP PRODID CALSCALE TZID

export interface SignupIcsInput {
  showAndSellId: string;
  slotId: string;
  profileId: string;
  locationName: string;
  address?: string | null;
  unitDisplayName: string;
  campaignName: string;
  unitTimezone: string;
  slotLabel?: string | null;
  startAt: string;
  endAt: string;
  generatedAt?: Date;
  boothSheetUrl?: string | null;
}

/** Canonical in-app path of one event's booth-sheet deep-link view (zero query strings). */
export function buildBoothSheetPath(showAndSellId: string): string {
  return `/show-sells/${encodeURIComponent(showAndSellId)}/booth-sheet`;
}

/** Canonical clean-slash booth-sheet URL for an event (zero query strings). */
export function buildBoothSheetUrl(origin: string, showAndSellId: string): string {
  const base = origin.replace(/\/+$/, '');
  return `${base}${buildBoothSheetPath(showAndSellId)}`;
}

const PROD_ID = '-//KernelWorx//Show and Sell//EN';
const MAX_LINE_OCTETS = 75;
const UTF8_ENCODER = new TextEncoder();

const pad2 = (value: number): string => String(value).padStart(2, '0');

/** Strip whitespace (including newlines) so ids cannot break the UID line. */
const cleanIdPart = (value: string): string => value.replace(/\s+/g, '');

/** Escape RFC 5545 TEXT specials: backslash, semicolon, comma, and newlines. */
const escapeIcsText = (value: string): string =>
  value.replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\r\n|\n|\r/g, '\\n');

/** Fold one property line to <= 75 UTF-8 octets per physical line. */
const foldIcsLine = (line: string): string => {
  if (UTF8_ENCODER.encode(line).length <= MAX_LINE_OCTETS) return line;
  const pieces: string[] = [];
  let chunk = '';
  let chunkOctets = 0;
  let budget = MAX_LINE_OCTETS;
  for (const ch of line) {
    const chOctets = UTF8_ENCODER.encode(ch).length;
    if (chunkOctets + chOctets > budget) {
      pieces.push(chunk);
      budget = MAX_LINE_OCTETS - 1; // continuation lines spend one octet on the leading space
      chunk = ch;
      chunkOctets = chOctets;
    } else {
      chunk += ch;
      chunkOctets += chOctets;
    }
  }
  pieces.push(chunk);
  return pieces.join('\r\n ');
};

const formatUtcDateTime = (date: Date): string =>
  `${date.getUTCFullYear()}${pad2(date.getUTCMonth() + 1)}${pad2(date.getUTCDate())}` +
  `T${pad2(date.getUTCHours())}${pad2(date.getUTCMinutes())}${pad2(date.getUTCSeconds())}Z`;

/** Local wall-clock time in `timeZone` via Intl (DST-clean); normalize hour '24' to '00'. */
const formatTimezoneDateTime = (date: Date, timeZone: string): string => {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date);
  const byType: Record<string, string> = {};
  for (const part of parts) byType[part.type] = part.value;
  const hour = byType.hour === '24' ? '00' : byType.hour;
  return `${byType.year}${byType.month}${byType.day}T${hour}${byType.minute}${byType.second}`;
};

const dateTimeProperty = (name: string, date: Date, timeZone: string): string => {
  const isUtc = timeZone === 'UTC';
  const stamp = isUtc ? formatUtcDateTime(date) : formatTimezoneDateTime(date, timeZone);
  return isUtc ? `${name}:${stamp}` : `${name};TZID=${timeZone}:${stamp}`;
};

const buildSummary = (input: SignupIcsInput): string => {
  const label = input.slotLabel ? ` (${escapeIcsText(input.slotLabel)})` : '';
  return `Show & Sell: ${escapeIcsText(input.locationName)}${label}`;
};

const buildLocation = (input: SignupIcsInput): string => {
  const trimmedAddress = input.address?.trim() ?? '';
  const combined = trimmedAddress ? `${input.locationName}, ${trimmedAddress}` : input.locationName;
  return escapeIcsText(combined);
};

const buildDescription = (input: SignupIcsInput): string => {
  const parts = [`Unit: ${input.unitDisplayName}`, `Campaign: ${input.campaignName}`];
  if (input.slotLabel) parts.push(`Slot: ${input.slotLabel}`);
  const trimmedBoothUrl = (input.boothSheetUrl ?? '').trim();
  if (trimmedBoothUrl) parts.push(`Booth Sales Sheet (PDF): ${trimmedBoothUrl}`);
  return escapeIcsText(parts.join('\n'));
};

export function buildSignupIcs(input: SignupIcsInput): string {
  const uid =
    `show-and-sell-${cleanIdPart(input.showAndSellId)}-${cleanIdPart(input.slotId)}` +
    `-${cleanIdPart(input.profileId)}@kernelworx.org`;
  const trimmedBoothUrl = (input.boothSheetUrl ?? '').trim();
  const lines = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    `PRODID:${PROD_ID}`,
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    'BEGIN:VEVENT',
    `UID:${uid}`,
    `DTSTAMP:${formatUtcDateTime(input.generatedAt ?? new Date())}`,
    dateTimeProperty('DTSTART', new Date(input.startAt), input.unitTimezone),
    dateTimeProperty('DTEND', new Date(input.endAt), input.unitTimezone),
    `SUMMARY:${buildSummary(input)}`,
    `LOCATION:${buildLocation(input)}`,
    `DESCRIPTION:${buildDescription(input)}`,
    ...(trimmedBoothUrl ? [`URL:${trimmedBoothUrl.replace(/[\r\n]+/g, '')}`] : []),
    'END:VEVENT',
    'END:VCALENDAR',
  ];
  return lines.map(foldIcsLine).map((line) => `${line}\r\n`).join('');
}

/** Slugified lowercase safe .ics filename, e.g. show-and-sell-library-on-main-2026-09-12.ics */
export function buildSignupIcsFilename(locationName: string, startAt: string): string {
  const slug = locationName.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  const date = /^(\d{4}-\d{2}-\d{2})/.exec(startAt)?.[1] ?? '';
  const stem = slug ? `show-and-sell-${slug}` : 'show-and-sell';
  return date ? `${stem}-${date}.ics` : `${stem}.ics`;
}

export function downloadSignupIcs(input: SignupIcsInput): void {
  const ics = buildSignupIcs(input);
  const blob = new Blob([ics], { type: 'text/calendar;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.setAttribute('href', url);
  link.setAttribute('download', buildSignupIcsFilename(input.locationName, input.startAt));
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}
