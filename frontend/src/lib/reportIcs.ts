import { downloadBlob } from './reportExport';
import { formatInstant } from './showSell';
import type { GqlCalendarInviteData } from '../types/graphql-generated';

const ICS_NEWLINE = '\r\n';

const ICS_FOLD_OCTETS = 73;

export const ICS_MAX_OCTETS = 65536;

export class IcsBuildError extends Error {
  readonly kind: 'empty' | 'duplicate-uid' | 'unusable-time' | 'oversize';
  constructor(kind: IcsBuildError['kind'], message: string) {
    super(message);
    this.name = 'IcsBuildError';
    this.kind = kind;
  }
}

function icsOctets(value: string): number {
  return new TextEncoder().encode(value).length;
}

function printableIcsCharacter(code: number): boolean {
  return code === 0x0a || code === 0x0d || (code >= 0x20 && code !== 0x7f);
}

function withoutIcsControls(value: string): string {
  return [...value].filter((character) => printableIcsCharacter(character.charCodeAt(0))).join('');
}

function escapeIcsText(value: string): string {
  return withoutIcsControls(value)
    .replace(/\\/g, '\\\\')
    .replace(/;/g, '\\;')
    .replace(/,/g, '\\,')
    .replace(/\r\n|\r|\n/g, '\\n');
}

function foldIcsLine(line: string): string {
  if (icsOctets(line) <= ICS_FOLD_OCTETS) return line;
  let head = '';
  for (const character of line) {
    if (icsOctets(`${head}${character}`) > ICS_FOLD_OCTETS) break;
    head += character;
  }
  return `${head}\r\n ${foldIcsLine(line.slice(head.length))}`;
}

export function icsUtc(instant: string): string {
  const date = new Date(instant);
  if (Number.isNaN(date.getTime())) return '';
  return date
    .toISOString()
    .replace(/[-:]/g, '')
    .replace(/\.\d{3}Z$/, 'Z');
}

export function inviteUid(
  data: Pick<GqlCalendarInviteData, 'unitCampaignId' | 'showAndSellId' | 'slotId' | 'profileId'>,
): string {
  return `kernelworx-show-and-sell-${data.unitCampaignId}-${data.showAndSellId}-${data.slotId}-${data.profileId}@kernelworx.app`;
}

export function inviteSummary(data: Pick<GqlCalendarInviteData, 'locationName' | 'slotLabel'>): string {
  return data.slotLabel ? `Show & Sell: ${data.slotLabel} — ${data.locationName}` : `Show & Sell: ${data.locationName}`;
}

export function inviteLocation(data: Pick<GqlCalendarInviteData, 'locationName' | 'address'>): string {
  return data.address ? `${data.locationName}, ${data.address}` : data.locationName;
}

export function inviteDescription(data: GqlCalendarInviteData): string {
  const unit = data.unitDisplayName ?? data.unitId;
  const slot = data.slotLabel ? `Slot: ${data.slotLabel}\n` : '';
  return (
    `${slot}` +
    `Unit: ${unit}\n` +
    `Campaign: ${data.unitCampaignName}\n` +
    `Event: ${data.locationName}\n` +
    `Times in ${data.timezone}: ${formatInstant(data.slotStartAt, data.timezone)} – ${formatInstant(data.slotEndAt, data.timezone)}\n` +
    `UTC: ${formatInstant(data.slotStartAt, 'UTC')} – ${formatInstant(data.slotEndAt, 'UTC')}`
  );
}

const CALENDAR_HEAD: readonly string[] = [
  'BEGIN:VCALENDAR',
  'VERSION:2.0',
  'PRODID:-//KernelWorx//Show and Sell//EN',
  'CALSCALE:GREGORIAN',
  'METHOD:PUBLISH',
];

function eventLines(data: GqlCalendarInviteData, stamp: string): string[] {
  const start = icsUtc(data.slotStartAt);
  const end = icsUtc(data.slotEndAt);
  if (start === '' || end === '')
    throw new IcsBuildError(
      'unusable-time',
      `The slot for ${inviteUid(data)} carries a time this writer cannot read; no calendar was written.`,
    );
  return [
    'BEGIN:VEVENT',
    `UID:${inviteUid(data)}`,
    `DTSTAMP:${stamp}`,
    `DTSTART:${start}`,
    `DTEND:${end}`,
    `SUMMARY:${escapeIcsText(inviteSummary(data))}`,
    `LOCATION:${escapeIcsText(inviteLocation(data))}`,
    `DESCRIPTION:${escapeIcsText(inviteDescription(data))}`,
    'END:VEVENT',
  ];
}

function stampOf(generatedAt: Date): string {
  return (Number.isNaN(generatedAt.getTime()) ? '' : icsUtc(generatedAt.toISOString())) || '19700101T000000Z';
}

function assertNoRepeatedUid(events: readonly GqlCalendarInviteData[]): void {
  const seen = new Set<string>();
  for (const event of events) {
    const uid = inviteUid(event);
    if (seen.has(uid))
      throw new IcsBuildError(
        'duplicate-uid',
        `Two selected signups are the same slot for the same Scout (${uid}); one invite is written per signup.`,
      );
    seen.add(uid);
  }
}

function assertFits(text: string, eventCount: number): void {
  const octets = icsOctets(text);
  if (octets > ICS_MAX_OCTETS) {
    throw new IcsBuildError(
      'oversize',
      `These ${String(eventCount)} invites would make a ${String(octets)}-octet file, over the ${String(ICS_MAX_OCTETS)}-octet limit. Fewer slots at a time.`,
    );
  }
}

export function buildCalendar(events: readonly GqlCalendarInviteData[], generatedAt: Date = new Date()): string {
  if (events.length === 0) throw new IcsBuildError('empty', 'There is no selected signup to write an invite for.');
  assertNoRepeatedUid(events);
  const stamp = stampOf(generatedAt);
  const lines = [...CALENDAR_HEAD, ...events.flatMap((event) => eventLines(event, stamp)), 'END:VCALENDAR'];
  const text = `${lines.map(foldIcsLine).join(ICS_NEWLINE)}${ICS_NEWLINE}`;
  assertFits(text, events.length);
  return text;
}

export function buildInvite(data: GqlCalendarInviteData, generatedAt: Date = new Date()): string {
  return buildCalendar([data], generatedAt);
}

const ICS_NAME_UNSAFE_RE = /[^A-Za-z0-9#._ -]+/g;

const MAX_ICS_NAME = 180;

function icsNameSegment(value: string): string {
  return value.replace(ICS_NAME_UNSAFE_RE, '-').replace(/^[.\s]+|[.\s]+$/g, '');
}

function icsFileName(parts: readonly string[]): string {
  const name = parts
    .filter((part) => part !== '')
    .join('-')
    .slice(0, MAX_ICS_NAME)
    .replace(/-+$/g, '');
  return `${name}.ics`;
}

export function inviteFileName(data: Pick<GqlCalendarInviteData, 'showAndSellId' | 'slotId'>): string {
  return icsFileName(['show-and-sell', icsNameSegment(data.showAndSellId), icsNameSegment(data.slotId)]);
}

export function calendarFileName(events: readonly GqlCalendarInviteData[]): string {
  if (events.length === 0) return 'show-and-sell.ics';
  if (events.length === 1) return inviteFileName(events[0]);
  return icsFileName(['show-and-sell', icsNameSegment(events[0].showAndSellId), `${String(events.length)}-slots`]);
}

export function downloadInvite(fileName: string, contents: string): void {
  downloadBlob(new Blob([contents], { type: 'text/calendar;charset=utf-8' }), fileName);
}
