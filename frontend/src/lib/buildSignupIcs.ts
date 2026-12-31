/* cspell:ignore CALSCALE DTSTAMP PRODID TZID TZNAME TZOFFSETFROM TZOFFSETTO VTIMEZONE */
import {
  createZoneFormatter,
  formatZonedDateTime,
  getUtcOffsetMinutes,
  pad2,
  readDateParts,
  splitIsoToLocalDateAndTime,
} from './timezone';
import { downloadBlob, withExtension } from './reportExport';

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
  unitDisplayName?: string | null;
  campaignName?: string | null;
  slotLabel?: string | null;
  slotWindow?: string | null;
  uid?: string | null;
  dtstamp?: Date | string;
}

const MAX_ICS_LINE_OCTETS = 75;
const MAX_ICS_BYTES = 65536;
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

function formatNaiveUtcDateTime(date: Date): string {
  const y = String(date.getUTCFullYear()).padStart(4, '0');
  const mo = pad2(date.getUTCMonth() + 1);
  const d = pad2(date.getUTCDate());
  const h = pad2(date.getUTCHours());
  const mi = pad2(date.getUTCMinutes());
  const s = pad2(date.getUTCSeconds());
  return `${y}${mo}${d}T${h}${mi}${s}`;
}

function formatUtcDateTime(date: Date): string {
  return `${formatNaiveUtcDateTime(date)}Z`;
}

function formatOffset(offsetMinutes: number): string {
  const sign = offsetMinutes < 0 ? '-' : '+';
  const abs = Math.abs(offsetMinutes);
  return `${sign}${pad2(Math.floor(abs / 60))}${pad2(abs % 60)}`;
}

function findOffsetTransitionMs(
  startMs: number,
  endMs: number,
  endOffset: number,
  formatter: Intl.DateTimeFormat,
): number {
  let lo = Math.floor(startMs / 1000) * 1000;
  let hi = Math.floor(endMs / 1000) * 1000;
  while (hi - lo > 1000) {
    const mid = lo + Math.floor((hi - lo) / 2000) * 1000;
    if (getUtcOffsetMinutes(new Date(mid), formatter) === endOffset) {
      hi = mid;
    } else {
      lo = mid;
    }
  }
  return hi;
}

function isDaylightOffset(date: Date, offsetMinutes: number, formatter: Intl.DateTimeFormat): boolean {
  const year = date.getUTCFullYear();
  const janOffset = getUtcOffsetMinutes(new Date(Date.UTC(year, 0, 1, 12, 0, 0)), formatter);
  const julOffset = getUtcOffsetMinutes(new Date(Date.UTC(year, 6, 1, 12, 0, 0)), formatter);
  return offsetMinutes > Math.min(janOffset, julOffset);
}

function buildTimezoneSubComponent(
  date: Date,
  dtStart: string,
  formatter: Intl.DateTimeFormat,
  fromOffset: number,
  toOffset: number,
): string[] {
  const kind = isDaylightOffset(date, toOffset, formatter) ? 'DAYLIGHT' : 'STANDARD';
  const parts = readDateParts(date, formatter);
  const lines = [
    `BEGIN:${kind}`,
    `DTSTART:${dtStart}`,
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

function buildVTimezoneLines(start: Date, end: Date, timezone: string, formatter: Intl.DateTimeFormat): string[] {
  const startOffset = getUtcOffsetMinutes(start, formatter);
  const endOffset = getUtcOffsetMinutes(end, formatter);
  const lines = [
    'BEGIN:VTIMEZONE',
    `TZID:${timezone}`,
    ...buildTimezoneSubComponent(start, formatZonedDateTime(start, formatter), formatter, startOffset, startOffset),
  ];
  if (endOffset !== startOffset) {
    const transitionMs = findOffsetTransitionMs(start.getTime(), end.getTime(), endOffset, formatter);
    // RFC 5545 §3.6.5 expresses transition DTSTART in the offset active immediately before onset.
    const dtStart = formatNaiveUtcDateTime(new Date(transitionMs + startOffset * 60_000));
    lines.push(...buildTimezoneSubComponent(new Date(transitionMs), dtStart, formatter, startOffset, endOffset));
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

function trimmedOptionalText(value?: string | null): string {
  return value ? value.trim() : '';
}

function buildSlotDescriptionPart(input: SignupIcsInput): string {
  const label = trimmedOptionalText(input.slotLabel);
  const windowText = trimmedOptionalText(input.slotWindow);
  if (label && windowText) return label === windowText ? windowText : `${label} (${windowText})`;
  return windowText || label;
}

function buildAutoDescription(input: SignupIcsInput): string {
  const lines: string[] = [];
  const unit = trimmedOptionalText(input.unitDisplayName);
  const campaign = trimmedOptionalText(input.campaignName);
  const slot = buildSlotDescriptionPart(input);
  if (unit) lines.push(`Unit: ${unit}`);
  if (campaign) lines.push(`Campaign: ${campaign}`);
  if (slot) lines.push(`Slot: ${slot}`);
  return lines.join('\n');
}

function appendOptionalFields(lines: string[], input: SignupIcsInput): void {
  const location = buildLocationText(input.locationName, input.address);
  if (location) lines.push(`LOCATION:${escapeIcsText(location)}`);
  const description = input.description?.trim() || buildAutoDescription(input);
  if (description) lines.push(`DESCRIPTION:${escapeIcsText(description)}`);
}

type ParsedSignupIcsInput = {
  input: SignupIcsInput;
  start: Date;
  end: Date;
  dtstamp: Date;
  timezone: string;
  formatter: Intl.DateTimeFormat | null;
};

function parseSignupIcsInput(input: SignupIcsInput): ParsedSignupIcsInput {
  const start = parseIcsDate(input.startAt, 'startAt');
  const end = parseIcsDate(input.endAt, 'endAt');
  if (end.getTime() < start.getTime()) {
    throw new Error('Calendar invite endAt must not be before startAt.');
  }
  const dtstamp = parseIcsDate(input.dtstamp ?? new Date(), 'dtstamp');
  const timezone = input.timezone.trim();
  return {
    input,
    start,
    end,
    dtstamp,
    timezone,
    formatter: timezone === 'UTC' ? null : createZoneFormatter(timezone),
  };
}

function buildVEventLines(parsed: ParsedSignupIcsInput): string[] {
  const { input, start, end, dtstamp, timezone, formatter } = parsed;
  const lines = [
    'BEGIN:VEVENT',
    `UID:${buildIcsUid(input)}`,
    `DTSTAMP:${formatUtcDateTime(dtstamp)}`,
    formatDateProperty('DTSTART', start, timezone, formatter),
    formatDateProperty('DTEND', end, timezone, formatter),
    `SUMMARY:${escapeIcsText(input.summary)}`,
  ];
  appendOptionalFields(lines, input);
  lines.push('END:VEVENT');
  return lines;
}

function mergeTimezoneRange(
  prev: { start: Date; end: Date } | undefined,
  item: ParsedSignupIcsInput,
): { start: Date; end: Date } {
  if (!prev) return { start: item.start, end: item.end };
  return {
    start: item.start.getTime() < prev.start.getTime() ? item.start : prev.start,
    end: item.end.getTime() > prev.end.getTime() ? item.end : prev.end,
  };
}

function collectTimezoneRanges(
  parsed: ParsedSignupIcsInput[],
): Map<string, { start: Date; end: Date; formatter: Intl.DateTimeFormat }> {
  const ranges = new Map<string, { start: Date; end: Date; formatter: Intl.DateTimeFormat }>();
  for (const item of parsed) {
    const formatter = item.formatter;
    if (!formatter) continue;
    ranges.set(item.timezone, {
      ...mergeTimezoneRange(ranges.get(item.timezone), item),
      formatter,
    });
  }
  return ranges;
}

function buildCalendarTimezoneLines(parsed: ParsedSignupIcsInput[]): string[] {
  const lines: string[] = [];
  for (const [timezone, range] of collectTimezoneRanges(parsed)) {
    lines.push(...buildVTimezoneLines(range.start, range.end, timezone, range.formatter));
  }
  return lines;
}

export function buildSignupsIcs(inputs: SignupIcsInput[]): string {
  const parsed = inputs.map(parseSignupIcsInput);
  const lines = [
    'BEGIN:VCALENDAR',
    'VERSION:2.0',
    'PRODID:-//KernelWorx//Show & Sell//EN',
    'CALSCALE:GREGORIAN',
    'METHOD:PUBLISH',
    ...buildCalendarTimezoneLines(parsed),
    ...parsed.flatMap(buildVEventLines),
    'END:VCALENDAR',
  ];
  const content = `${lines.map(foldIcsLine).join('\r\n')}\r\n`;
  if (encoder.encode(content).byteLength > MAX_ICS_BYTES) {
    throw new Error(`Calendar invite exceeds ${MAX_ICS_BYTES} byte limit.`);
  }
  return content;
}

export function buildSignupIcs(input: SignupIcsInput): string {
  return buildSignupsIcs([input]);
}

function localYmdForFilename(startAt: string, timezone: string): string {
  const trimmedTz = timezone.trim();
  const local = trimmedTz ? splitIsoToLocalDateAndTime(startAt, trimmedTz) : null;
  if (local) return local.date;
  const parsed = new Date(startAt);
  return Number.isNaN(parsed.getTime()) ? '1970-01-01' : parsed.toISOString().slice(0, 10);
}

function slugifyLocationName(locationName: string | null | undefined): string {
  const slug = (locationName ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return slug || 'event';
}

export function buildSignupIcsFilename(
  locationName: string | null | undefined,
  startAt: string,
  timezone: string,
): string {
  const slug = slugifyLocationName(locationName);
  const ymd = localYmdForFilename(startAt, timezone);
  return `show-and-sell-${slug}-${ymd}.ics`;
}

export function downloadSignupsIcs(inputs: SignupIcsInput[], fileName: string): void {
  const ics = buildSignupsIcs(inputs);
  downloadBlob(new Blob([ics], { type: 'text/calendar;charset=utf-8' }), withExtension(fileName, '.ics'));
}
