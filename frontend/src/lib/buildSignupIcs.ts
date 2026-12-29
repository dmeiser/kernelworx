/* cspell:ignore CALSCALE DTSTAMP PRODID TZID TZNAME TZOFFSETFROM TZOFFSETTO VTIMEZONE */
export interface SignupIcsInput {
  showAndSellId: string;
  slotId: string;
  profileId: string;
  summary: string;
  startAt: string;
  endAt: string;
  timezone: string;
  locationName?: string | null;
  address?: string | null;
  description?: string | null;
  uid?: string | null;
  dtstamp?: Date | string;
}

const MAX_ICS_LINE_OCTETS = 75;
const MAX_ICS_BYTES = 65536;
const IANA_TZ_RE = /^[A-Za-z0-9_+-]+(?:\/[A-Za-z0-9_+-]+)*$/;
const SAFE_TZNAME_RE = /^[A-Za-z0-9+-]+$/;
const UNSAFE_UID_PART_RE = /[^A-Za-z0-9._-]/g;
const UNSAFE_EXPLICIT_UID_RE = /[^A-Za-z0-9._@-]/g;
const encoder = new TextEncoder();

function isAllowedIcsCharCode(code: number): boolean {
  if (code === 0x0a || code === 0x0d) return true;
  return code >= 0x20 && code !== 0x7f;
}

function stripControlChars(value: string): string {
  let out = '';
  for (let i = 0; i < value.length; i += 1) {
    if (isAllowedIcsCharCode(value.charCodeAt(i))) {
      out += value[i];
    }
  }
  return out;
}

function escapeIcsText(value: string): string {
  return stripControlChars(value)
    .replace(/\r\n|\r/g, '\n')
    .replace(/\\/g, '\\\\')
    .replace(/;/g, '\\;')
    .replace(/,/g, '\\,')
    .replace(/\n/g, '\\n');
}

function sanitizeUidPart(raw: string): string {
  return raw.replace(UNSAFE_UID_PART_RE, (ch) => `_${ch.charCodeAt(0).toString(16)}`);
}

function normalizeExplicitUid(raw: string): string | null {
  const cleaned = raw.replace(UNSAFE_EXPLICIT_UID_RE, '');
  if (!cleaned) return null;
  return cleaned.includes('@') ? cleaned : `${cleaned}@kernelworx.app`;
}

function buildIcsUid(input: SignupIcsInput): string {
  if (input.uid) {
    const explicit = normalizeExplicitUid(input.uid);
    if (explicit) return explicit;
  }
  const eventPart = sanitizeUidPart(input.showAndSellId);
  const slotPart = sanitizeUidPart(input.slotId);
  const profilePart = sanitizeUidPart(input.profileId);
  return `${eventPart}.${slotPart}.${profilePart}@kernelworx.app`;
}

function parseIcsDate(raw: Date | string, label: string): Date {
  const date = raw instanceof Date ? raw : new Date(raw);
  if (Number.isNaN(date.getTime())) {
    throw new Error(`Invalid ${label} date for calendar invite.`);
  }
  return date;
}

function pad2(value: number): string {
  return String(value).padStart(2, '0');
}

function formatUtcDateTime(date: Date): string {
  const y = String(date.getUTCFullYear()).padStart(4, '0');
  const mo = pad2(date.getUTCMonth() + 1);
  const d = pad2(date.getUTCDate());
  const h = pad2(date.getUTCHours());
  const mi = pad2(date.getUTCMinutes());
  const s = pad2(date.getUTCSeconds());
  return `${y}${mo}${d}T${h}${mi}${s}Z`;
}

function createZoneFormatter(timezone: string): Intl.DateTimeFormat | null {
  if (!IANA_TZ_RE.test(timezone)) return null;
  try {
    return new Intl.DateTimeFormat('en-US', {
      timeZone: timezone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      timeZoneName: 'short',
      hourCycle: 'h23',
    });
  } catch {
    return null;
  }
}

function readDateParts(date: Date, formatter: Intl.DateTimeFormat): Record<string, string> {
  const parts: Record<string, string> = {};
  for (const part of formatter.formatToParts(date)) {
    parts[part.type] = part.value;
  }
  return parts;
}

function formatZonedDateTime(date: Date, formatter: Intl.DateTimeFormat): string {
  const parts = readDateParts(date, formatter);
  return `${parts.year}${parts.month}${parts.day}T${parts.hour}${parts.minute}${parts.second}`;
}

function getUtcOffsetMinutes(date: Date, formatter: Intl.DateTimeFormat): number {
  const parts = readDateParts(date, formatter);
  const zonedAsUtc = Date.UTC(
    Number(parts.year),
    Number(parts.month) - 1,
    Number(parts.day),
    Number(parts.hour),
    Number(parts.minute),
    Number(parts.second),
  );
  const roundedMs = Math.floor(date.getTime() / 1000) * 1000;
  return Math.round((zonedAsUtc - roundedMs) / 60000);
}

function formatOffset(offsetMinutes: number): string {
  const sign = offsetMinutes < 0 ? '-' : '+';
  const abs = Math.abs(offsetMinutes);
  return `${sign}${pad2(Math.floor(abs / 60))}${pad2(abs % 60)}`;
}

function isDaylightOffset(date: Date, offsetMinutes: number, formatter: Intl.DateTimeFormat): boolean {
  const year = date.getUTCFullYear();
  const janOffset = getUtcOffsetMinutes(new Date(Date.UTC(year, 0, 1, 12, 0, 0)), formatter);
  const julOffset = getUtcOffsetMinutes(new Date(Date.UTC(year, 6, 1, 12, 0, 0)), formatter);
  return offsetMinutes > Math.min(janOffset, julOffset);
}

function buildTimezoneSubComponent(
  date: Date,
  formatter: Intl.DateTimeFormat,
  fromOffset: number,
  toOffset: number,
): string[] {
  const kind = isDaylightOffset(date, toOffset, formatter) ? 'DAYLIGHT' : 'STANDARD';
  const parts = readDateParts(date, formatter);
  const lines = [
    `BEGIN:${kind}`,
    `DTSTART:${parts.year}${parts.month}${parts.day}T${parts.hour}${parts.minute}${parts.second}`,
    `TZOFFSETFROM:${formatOffset(fromOffset)}`,
    `TZOFFSETTO:${formatOffset(toOffset)}`,
  ];
  const tzName = parts.timeZoneName;
  if (tzName && SAFE_TZNAME_RE.test(tzName)) {
    lines.push(`TZNAME:${tzName}`);
  }
  lines.push(`END:${kind}`);
  return lines;
}

function buildVTimezoneLines(
  start: Date,
  end: Date,
  timezone: string,
  formatter: Intl.DateTimeFormat | null,
): string[] {
  if (!formatter || timezone === 'UTC') return [];
  const startOffset = getUtcOffsetMinutes(start, formatter);
  const endOffset = getUtcOffsetMinutes(end, formatter);
  const lines = [
    'BEGIN:VTIMEZONE',
    `TZID:${timezone}`,
    ...buildTimezoneSubComponent(start, formatter, startOffset, startOffset),
  ];
  if (endOffset !== startOffset) {
    lines.push(...buildTimezoneSubComponent(end, formatter, startOffset, endOffset));
  }
  lines.push('END:VTIMEZONE');
  return lines;
}

function formatDateProperty(
  prop: 'DTSTART' | 'DTEND',
  date: Date,
  timezone: string,
  formatter: Intl.DateTimeFormat | null,
): string {
  if (formatter) {
    return `${prop};TZID=${timezone}:${formatZonedDateTime(date, formatter)}`;
  }
  return `${prop}:${formatUtcDateTime(date)}`;
}

function buildLocationText(locationName?: string | null, address?: string | null): string {
  return [locationName?.trim(), address?.trim()].filter(Boolean).join(', ');
}

function foldIcsLine(line: string): string {
  const segments: string[] = [];
  let current = '';
  let currentOctets = 0;
  let limit = MAX_ICS_LINE_OCTETS;
  // Iterate code points so multi-byte UTF-8 sequences are never split across CRLF folds.
  for (const ch of line) {
    const chOctets = encoder.encode(ch).byteLength;
    if (current && currentOctets + chOctets > limit) {
      segments.push(current);
      current = ch;
      currentOctets = chOctets;
      limit = MAX_ICS_LINE_OCTETS - 1;
    } else {
      current += ch;
      currentOctets += chOctets;
    }
  }
  segments.push(current);
  return segments.join('\r\n ');
}

function appendOptionalFields(lines: string[], input: SignupIcsInput): void {
  const location = buildLocationText(input.locationName, input.address);
  if (location) lines.push(`LOCATION:${escapeIcsText(location)}`);
  const description = input.description?.trim();
  if (description) lines.push(`DESCRIPTION:${escapeIcsText(description)}`);
}

export function buildSignupIcs(input: SignupIcsInput): string {
  const start = parseIcsDate(input.startAt, 'startAt');
  const end = parseIcsDate(input.endAt, 'endAt');
  const dtstamp = parseIcsDate(input.dtstamp ?? new Date(), 'dtstamp');
  const timezone = input.timezone.trim();
  const formatter = createZoneFormatter(timezone);
  const lines = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//KernelWorx//Show and Sell//EN',
    'CALSCALE:GREGORIAN',
    ...buildVTimezoneLines(start, end, timezone, formatter),
    'BEGIN:VEVENT',
    `UID:${buildIcsUid(input)}`,
    `DTSTAMP:${formatUtcDateTime(dtstamp)}`,
    formatDateProperty('DTSTART', start, timezone, formatter),
    formatDateProperty('DTEND', end, timezone, formatter),
    `SUMMARY:${escapeIcsText(input.summary)}`,
  ];
  appendOptionalFields(lines, input);
  lines.push('END:VEVENT', 'END:VCALENDAR');
  const content = `${lines.map(foldIcsLine).join('\r\n')}\r\n`;
  if (encoder.encode(content).byteLength > MAX_ICS_BYTES) {
    throw new Error(`Calendar invite exceeds ${MAX_ICS_BYTES} byte limit.`);
  }
  return content;
}
