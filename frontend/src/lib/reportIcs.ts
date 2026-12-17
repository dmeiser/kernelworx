/**
 * The shared browser ICS writer (checklist §7.3.4; CAL-01, CAL-02;
 * BROWSER_REPORTING_ARCHITECTURE §6.3).
 *
 * A Scout who signed up for a slot gets a `.ics` file the browser assembles from
 * the authorized `showAndSellSignupCalendarData` read. Nothing on the server
 * makes this file and nothing stores it: it is a snapshot handed over once, and
 * cancelling the signup, reopening the event, or editing the slot afterwards
 * reaches only a file downloaded after that (CAL-02). What the file does have to
 * be is correct on the Scout's calendar, which is what the rest of this file is
 * about:
 *
 * - **A stable UID per signup** (CAL-01). Re-downloading the same signup writes
 *   the same UID, so a calendar app updates the entry it already has instead of
 *   adding a second copy. Because that UID is the whole identity of the entry, a
 *   file that carried one UID twice is a file a calendar app cannot reconcile:
 *   two selected slots that answer the same identity are refused, not emitted.
 * - **The time is one instant, stated twice.** `DTSTART`/`DTEND` carry the slot's
 *   UTC instant with an explicit marker. A `TZID` is only legal in a file that
 *   also carries that zone's `VTIMEZONE` block, and this application owns no
 *   time-zone database — inventing one is how an invite lands an hour out, which
 *   is exactly the harm the invite exists to prevent. The Unit's IANA zone is
 *   named in the description with the slot's wall times spelled in it, and the
 *   UTC pair underneath, so a Scout traveling in another zone can still see
 *   what the Kernel meant. Slot durations are arbitrary: a 90, 120 or 180-minute
 *   slot serializes from the stored interval, never from an assumed hour.
 * - **The text is escaped and folded the way RFC 5545 says.** Commas, semicolons,
 *   backslashes and newlines escaped; a bare carriage return escaped too, because
 *   a reader that honours one would split a property mid-line; lines folded at 75
 *   **octets**, not characters, since an em dash is three of them.
 * - **A file that would be too big is refused, not truncated.** Calendar apps
 *   reject a malformed file with no useful message, so an over-64 KiB calendar is
 *   reported as itself and the screen offers a narrower selection.
 */

import { downloadBlob } from './reportExport';
import { formatInstant } from './showSell';
import type { GqlCalendarInviteData } from '../types/graphql-generated';

/** RFC 5545 line break. */
const ICS_NEWLINE = '\r\n';

/** RFC 5545 folds a property line at 75 octets; the continuation is indented by a space. */
const ICS_FOLD_OCTETS = 73;

/** The ceiling this writer will produce, in octets. Beyond it a file is refused. */
export const ICS_MAX_OCTETS = 65536;

/** Why a calendar could not be produced, in the screen's words. */
export class IcsBuildError extends Error {
  readonly kind: 'empty' | 'duplicate-uid' | 'unusable-time' | 'oversize';
  constructor(kind: IcsBuildError['kind'], message: string) {
    super(message);
    this.name = 'IcsBuildError';
    this.kind = kind;
  }
}

/** Octets, not characters: a folded line is measured in bytes on the wire. */
function icsOctets(value: string): number {
  return new TextEncoder().encode(value).length;
}

/**
 * RFC 5545 text is printable characters only: a NUL, a vertical tab or a DEL inside a
 * `SUMMARY` is not escaped by the rules below and can invalidate the whole file in a
 * strict reader. They are dropped rather than replaced — a control character carries no
 * text a Scout needs, and a substituted space invents a word boundary the event never
 * had. Line breaks are left for `escapeIcsText`, which turns them into the `\\n` the
 * format asks for.
 */
/** Printable text, or a line break, which `escapeIcsText` turns into the `\n` the format asks for. */
function printableIcsCharacter(code: number): boolean {
  return code === 0x0a || code === 0x0d || (code >= 0x20 && code !== 0x7f);
}

function withoutIcsControls(value: string): string {
  return [...value].filter((character) => printableIcsCharacter(character.charCodeAt(0))).join('');
}

/**
 * RFC 5545 escaping: backslashes, semicolons, commas and newlines.
 *
 * A lone carriage return is escaped too. `\r\n` and `\n` both mean a line break, but
 * a bare `\r` inside a text value is not a break this client can see, and an ICS
 * reader that does honour one would split a property mid-line — so every carriage
 * return, paired or not, becomes the `\n` the standard asks for.
 */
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

/**
 * An instant as an RFC 5545 UTC date-time.
 *
 * The invite carries UTC with an explicit `Z` rather than a `TZID`, because a TZID
 * is only valid when the same file also carries that zone's `VTIMEZONE` block, and
 * nothing here owns a VTIMEZONE database — inventing one is how an invite lands an
 * hour out. The Unit's IANA zone is named in the description, and the description
 * spells the times in that zone, which is what the Scout reads.
 */
export function icsUtc(instant: string): string {
  const date = new Date(instant);
  if (Number.isNaN(date.getTime())) return '';
  return date
    .toISOString()
    .replace(/[-:]/g, '')
    .replace(/\.\d{3}Z$/, 'Z');
}

/**
 * The stable UID for one signup's invite.
 *
 * CAL-01 asks for a stable event UID: re-downloading the same signup produces the
 * same UID, so a calendar app updates the existing entry rather than adding a
 * second copy. The identity is the Unit Campaign, event, slot and Scout — the
 * four parts the calendar data is keyed on — and it deliberately contains no
 * timestamp, because the generation timestamp belongs in DTSTAMP.
 */
export function inviteUid(
  data: Pick<GqlCalendarInviteData, 'unitCampaignId' | 'showAndSellId' | 'slotId' | 'profileId'>,
): string {
  return `kernelworx-show-and-sell-${data.unitCampaignId}-${data.showAndSellId}-${data.slotId}-${data.profileId}@kernelworx.app`;
}

export function inviteSummary(data: Pick<GqlCalendarInviteData, 'locationName' | 'slotLabel'>): string {
  return data.slotLabel ? `Show & Sell: ${data.slotLabel} — ${data.locationName}` : `Show & Sell: ${data.locationName}`;
}

/** The location line: the short name, plus the address when the event has one. */
export function inviteLocation(data: Pick<GqlCalendarInviteData, 'locationName' | 'address'>): string {
  return data.address ? `${data.locationName}, ${data.address}` : data.locationName;
}

/**
 * The description: Unit and Unit Campaign context, the slot's times as the Unit's
 * own zone reads them, and the UTC instants underneath, so a Scout in a different
 * zone can still see what the Kernel meant (CAL-01).
 */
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

/** The five property lines every `VCALENDAR` carries before its events. */
const CALENDAR_HEAD: readonly string[] = [
  'BEGIN:VCALENDAR',
  'VERSION:2.0',
  'PRODID:-//KernelWorx//Show and Sell//EN',
  'CALSCALE:GREGORIAN',
  'METHOD:PUBLISH',
];

/**
 * One signup as its `VEVENT` lines.
 *
 * `DTSTAMP` is required by the format, so an unusable clock writes the epoch
 * rather than throwing the download away; `DTSTART`/`DTEND` come straight from the
 * slot's stored interval, which is how a 90, 120 or 180-minute slot all serialize
 * correctly without anything here assuming an hour.
 */
function eventLines(data: GqlCalendarInviteData, stamp: string): string[] {
  const start = icsUtc(data.slotStartAt);
  const end = icsUtc(data.slotEndAt);
  // `DTSTAMP` has an epoch fallback because the clock belongs to the browser; a slot's
  // start and end belong to the event, and an empty `DTSTART:` is a file every calendar
  // app rejects without saying which entry broke. One unreadable slot refuses the whole
  // download, because a calendar that half-imported is worse than a download that failed.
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

/** The generation stamp, or the epoch when the caller's clock is unusable. */
function stampOf(generatedAt: Date): string {
  return (Number.isNaN(generatedAt.getTime()) ? '' : icsUtc(generatedAt.toISOString())) || '19700101T000000Z';
}

/** Refuse a file that would carry one UID twice: the entry identity has no meaning then. */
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

/** Refuse a calendar that would exceed the size this writer will produce. */
function assertFits(text: string, eventCount: number): void {
  const octets = icsOctets(text);
  if (octets > ICS_MAX_OCTETS) {
    throw new IcsBuildError(
      'oversize',
      `These ${String(eventCount)} invites would make a ${String(octets)}-octet file, over the ${String(ICS_MAX_OCTETS)}-octet limit. Fewer slots at a time.`,
    );
  }
}

/**
 * One calendar for one or more selected signups, each as its own `VEVENT`
 * (BROWSER §6.3).
 *
 * The result is a snapshot of what was read at the moment of the call: the caller
 * keeps the string, and nothing later written to the signup, the slot, or the
 * event can reach a file already handed to the Scout (CAL-02).
 */
export function buildCalendar(events: readonly GqlCalendarInviteData[], generatedAt: Date = new Date()): string {
  if (events.length === 0) throw new IcsBuildError('empty', 'There is no selected signup to write an invite for.');
  assertNoRepeatedUid(events);
  const stamp = stampOf(generatedAt);
  const lines = [...CALENDAR_HEAD, ...events.flatMap((event) => eventLines(event, stamp)), 'END:VCALENDAR'];
  const text = `${lines.map(foldIcsLine).join(ICS_NEWLINE)}${ICS_NEWLINE}`;
  assertFits(text, events.length);
  return text;
}

/** One signup's invite, as the screen has always asked for it. */
export function buildInvite(data: GqlCalendarInviteData, generatedAt: Date = new Date()): string {
  return buildCalendar([data], generatedAt);
}

/**
 * What a file name is allowed to be built from: letters, digits, `#`, `.`, `_`, space
 * and the hyphen that joins the parts. Everything else — path separators, wildcards,
 * quotes, control characters — collapses to a separator, because an attachment name
 * that contains a `/` is a path. `#` survives on purpose: the ids this application
 * mints carry it (`SSE#library`), it is legal in a file name on every filesystem a
 * browser writes to, and it is the download name a Scout already knows.
 */
const ICS_NAME_UNSAFE_RE = /[^A-Za-z0-9#._ -]+/g;

/** A download name is bounded end to end, not per piece: an over-long name is truncated by the browser without telling anyone. */
const MAX_ICS_NAME = 180;

/** One id as it may appear in a file name. */
function icsNameSegment(value: string): string {
  return value.replace(ICS_NAME_UNSAFE_RE, '-').replace(/^[.\s]+|[.\s]+$/g, '');
}

/**
 * The bounded, path-safe name a calendar download gets.
 *
 * Every caller leads with `show-and-sell`, so the name is never empty: an id that
 * reduces to nothing leaves the prefix and its trailing separator, not a bare `.ics`.
 */
function icsFileName(parts: readonly string[]): string {
  const name = parts
    .filter((part) => part !== '')
    .join('-')
    .slice(0, MAX_ICS_NAME)
    .replace(/-+$/g, '');
  return `${name}.ics`;
}

/** A file name an invite download gets: stable per signup, readable per event. */
export function inviteFileName(data: Pick<GqlCalendarInviteData, 'showAndSellId' | 'slotId'>): string {
  return icsFileName(['show-and-sell', icsNameSegment(data.showAndSellId), icsNameSegment(data.slotId)]);
}

/**
 * The file name for a calendar of one or more invites: the event it belongs to,
 * and how many slots are inside, so a Scout who downloaded last week can tell
 * this one apart.
 */
export function calendarFileName(events: readonly GqlCalendarInviteData[]): string {
  if (events.length === 0) return 'show-and-sell.ics';
  if (events.length === 1) return inviteFileName(events[0]);
  return icsFileName(['show-and-sell', icsNameSegment(events[0].showAndSellId), `${String(events.length)}-slots`]);
}

/**
 * Hands the serialized calendar to the browser as a download.
 *
 * The object URL is revoked on the same tick it is handed over, and in `finally`:
 * the file exists only in this tab, for this click, and nothing on the server is
 * created or kept (CAL-02). A download that is blocked still cannot leave the
 * whole calendar addressable by a blob URL.
 */
export function downloadInvite(fileName: string, contents: string): void {
  downloadBlob(new Blob([contents], { type: 'text/calendar;charset=utf-8' }), fileName);
}
