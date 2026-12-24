import type { ApolloClient } from '@apollo/client';
import { GET_SIGNUP_CALENDAR_DATA } from './graphql';
import { describeWriteFailure, graphQLErrorCode, isStaleVersionError, refreshQuery, type WriteIntent } from './units';
import type {
  GqlAllocationWarning,
  GqlGetSignupCalendarDataQuery,
  GqlParticipantSignupFieldsFragment,
  GqlShowAndSellAllocationFieldsFragment,
  GqlShowAndSellOpportunityFieldsFragment,
  GqlShowAndSellSlotFieldsFragment,
  GqlShowAndSellStatus,
  GqlSplitMethod,
} from '../types/graphql-generated';

export const SHOW_AND_SELL_PAGE_SIZE = 100;

export const MAX_SLOTS_PER_EVENT = 20;

export const MIN_SLOT_CAPACITY = 1;
export const MAX_SLOT_CAPACITY = 100;

export const MAX_WORK_LINES_PER_BATCH = 100;

export const MAX_ALLOCATION_QUANTITY = 1_000_000;

export const MAX_LOCATION_NAME_LENGTH = 100;
export const MAX_ADDRESS_LENGTH = 500;
export const MAX_CANCELLATION_REASON_LENGTH = 500;
export const MAX_SLOT_LABEL_LENGTH = 100;

export const SHOW_AND_SELL_STATUS_LABELS: Record<GqlShowAndSellStatus, string> = {
  SCHEDULED: 'Scheduled',
  ACTIVE: 'Running',
  ENDED: 'Ended, awaiting finalization',
  CANCELLED: 'Cancelled',
  FINALIZED: 'Finalized',
  REOPENED: 'Reopened for correction',
};

export function showAndSellStatusLabel(status: string): string {
  const labels: Record<string, string> = SHOW_AND_SELL_STATUS_LABELS;
  return labels[status] ?? status;
}

export function statusChipColor(status: GqlShowAndSellStatus): 'default' | 'success' | 'info' {
  if (status === 'CANCELLED') return 'default';
  if (status === 'ACTIVE') return 'success';
  return 'info';
}

export async function readSignupCalendarData(
  client: ApolloClient,
  variables: { showAndSellId: string; slotId: string; profileId: string },
  emptyMessage = 'The server answered no calendar data for this signup.',
): Promise<NonNullable<GqlGetSignupCalendarDataQuery['showAndSellSignupCalendarData']>> {
  const { data, error } = await client.query<GqlGetSignupCalendarDataQuery>({
    query: GET_SIGNUP_CALENDAR_DATA,
    variables,
    fetchPolicy: 'network-only',
  });
  if (error) throw error;
  const invite = data?.showAndSellSignupCalendarData;
  if (!invite) throw new Error(emptyMessage);
  return invite;
}

export const SPLIT_METHOD_LABELS: Record<GqlSplitMethod, string> = {
  EQUAL: 'Split equally',
  TIME_WORKED: 'Split by worked time',
};

export function splitMethodLabel(splitMethod: string): string {
  const labels: Record<string, string> = SPLIT_METHOD_LABELS;
  return labels[splitMethod] ?? splitMethod;
}

export function acceptsSignups(status: GqlShowAndSellStatus): boolean {
  return status === 'SCHEDULED';
}

export function acceptsSlotEdits(status: GqlShowAndSellStatus): boolean {
  return status === 'SCHEDULED';
}

export function isCancellable(status: GqlShowAndSellStatus): boolean {
  return status === 'SCHEDULED';
}

export function acceptsWorkConfirmation(status: GqlShowAndSellStatus): boolean {
  return status === 'ACTIVE' || status === 'ENDED' || status === 'REOPENED';
}

export function acceptsAllocationEdits(status: GqlShowAndSellStatus): boolean {
  return status !== 'FINALIZED' && status !== 'CANCELLED';
}

export function acceptsEventEdits(status: GqlShowAndSellStatus): boolean {
  return status !== 'FINALIZED' && status !== 'CANCELLED';
}

const LOCAL_DATE_TIME_FIELDS = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/;
const UTC_ISO_PATTERN = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/;

export interface IntervalParse {
  startAt: string | null;
  endAt: string | null;
  error: string | null;
}

const ZONE_PARTS: Intl.DateTimeFormatOptions = {
  timeZone: 'UTC',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
};

type DateTimeFormatterStyle = 'zone-parts' | 'display';

const DATE_TIME_FORMATTER_CACHE = new Map<string, Intl.DateTimeFormat>();

function getDateTimeFormatter(timeZone: string, style: DateTimeFormatterStyle): Intl.DateTimeFormat {
  const key = `${style}\0${timeZone}`;
  const cached = DATE_TIME_FORMATTER_CACHE.get(key);
  if (cached !== undefined) return cached;
  const formatter =
    style === 'zone-parts'
      ? new Intl.DateTimeFormat('en-CA', { ...ZONE_PARTS, timeZone })
      : new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short', timeZone });
  DATE_TIME_FORMATTER_CACHE.set(key, formatter);
  return formatter;
}

function zonePartsOf(instant: Date, timeZone: string): { wallClockUtc: number; hour: number } {
  const formatter = getDateTimeFormatter(timeZone, 'zone-parts');
  const parts = formatter.formatToParts(instant);
  const value = (type: Intl.DateTimeFormatPartTypes): number =>
    Number(parts.find((part) => part.type === type)?.value ?? '0');
  const hour = value('hour') === 24 ? 0 : value('hour');
  return {
    wallClockUtc: Date.UTC(value('year'), value('month') - 1, value('day'), hour, value('minute'), value('second')),
    hour,
  };
}

export function zoneOffsetMinutes(instant: Date, timeZone: string): number {
  return Math.round((zonePartsOf(instant, timeZone).wallClockUtc - instant.getTime()) / 60_000);
}

export function zonedWallClockToUtc(wallClock: string, timeZone: string): Date | null {
  const text = wallClock.trim();
  const fields = LOCAL_DATE_TIME_FIELDS.exec(text);
  if (fields === null) return null;
  const naive = naiveCalendarOf(fields);
  if (naive === null) return null;
  const guess = guessZonedInstant(naive, timeZone);
  if (Number.isNaN(guess.getTime())) return null;
  if (utcToZonedWallClock(guess.toISOString(), timeZone) !== text.slice(0, 16)) return null;
  return guess;
}

function naiveCalendarOf(fields: RegExpExecArray): Date | null {
  const [, yearText, monthText, dayText, hourText, minuteText, secondText = '00'] = fields;
  const typed = [yearText, monthText, dayText, hourText, minuteText, secondText].map(Number);
  const naive = new Date(Date.UTC(typed[0], typed[1] - 1, typed[2], typed[3], typed[4], typed[5]));
  return readsBackTheSame(naive, typed) ? naive : null;
}

function readsBackTheSame(naive: Date, typed: number[]): boolean {
  const givenBack = [
    naive.getUTCFullYear(),
    naive.getUTCMonth() + 1,
    naive.getUTCDate(),
    naive.getUTCHours(),
    naive.getUTCMinutes(),
    naive.getUTCSeconds(),
  ];
  return givenBack.every((part, index) => part === typed[index]);
}

function guessZonedInstant(naive: Date, timeZone: string): Date {
  try {
    const offset = zoneOffsetMinutes(naive, timeZone);
    const first = new Date(naive.getTime() - offset * 60_000);
    const corrected = zoneOffsetMinutes(first, timeZone);
    return corrected === offset ? first : new Date(naive.getTime() - corrected * 60_000);
  } catch {
    return naive;
  }
}

export function utcToZonedWallClock(instant: string, timeZone: string): string {
  const date = new Date(instant);
  if (Number.isNaN(date.getTime())) return '';
  try {
    const parts = getDateTimeFormatter(timeZone, 'zone-parts').formatToParts(date);
    const value = (type: Intl.DateTimeFormatPartTypes): string =>
      parts.find((part) => part.type === type)?.value ?? '00';
    const hour = value('hour') === '24' ? '00' : value('hour');
    return `${value('year')}-${value('month')}-${value('day')}T${hour}:${value('minute')}`;
  } catch {
    return instant.slice(0, 16);
  }
}

function instantOf(raw: string): Date | null {
  const text = raw.trim();
  if (text === '') return null;
  if (UTC_ISO_PATTERN.test(text)) {
    const parsed = new Date(text);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }
  return null;
}

export function parseInterval(startRaw: string, endRaw: string, timeZone: string): IntervalParse {
  const start = readIntervalInstant(startRaw, timeZone);
  const end = readIntervalInstant(endRaw, timeZone);
  if (start === null || end === null) {
    return intervalRefused(intervalRefusalSentence(startRaw, endRaw, start === null, timeZone));
  }
  if (end.getTime() <= start.getTime()) {
    return intervalRefused('The end must be after the start.');
  }
  return { startAt: start.toISOString(), endAt: end.toISOString(), error: null };
}

function readIntervalInstant(raw: string, timeZone: string): Date | null {
  return zonedWallClockToUtc(raw, timeZone) ?? instantOf(raw);
}

function intervalRefusalSentence(startRaw: string, endRaw: string, startRefused: boolean, timeZone: string): string {
  const raw = (startRefused ? startRaw : endRaw).trim();
  if (isExistingCalendarMoment(raw)) {
    return `“${raw}” is not a time in ${timeZone}: that moment does not exist in that zone. Choose a time before or after it.`;
  }
  return 'Enter a start and an end as a date and a time.';
}

function isExistingCalendarMoment(text: string): boolean {
  const fields = LOCAL_DATE_TIME_FIELDS.exec(text);
  return fields !== null && naiveCalendarOf(fields) !== null;
}

function intervalRefused(error: string): IntervalParse {
  return { startAt: null, endAt: null, error };
}

export function minutesBetween(startAt: string, endAt: string): number {
  return Math.round((new Date(endAt).getTime() - new Date(startAt).getTime()) / 60_000);
}

export function durationLabel(minutes: number): string {
  if (minutes <= 0) return '0 minutes';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  const parts: string[] = [];
  if (hours > 0) parts.push(`${hours} ${hours === 1 ? 'hour' : 'hours'}`);
  if (rest > 0) parts.push(`${rest} minutes`);
  return parts.join(' ');
}

export function formatInstant(instant: string, timeZone: string): string {
  try {
    const formatter = getDateTimeFormatter(timeZone, 'display');
    return formatter.format(new Date(instant));
  } catch {
    // Intl can throw in jsdom without full ICU data or invalid timezones.
    return instant.replace('T', ' ').replace(/\.\d+Z$/, ' UTC');
  }
}

export function intervalLabel(startAt: string, endAt: string, timeZone: string): string {
  const minutes = minutesBetween(startAt, endAt);
  return `${formatInstant(startAt, timeZone)} – ${formatInstant(endAt, timeZone)} · ${durationLabel(minutes)}`;
}

export function minutesUntil(startAt: string, now: Date = new Date()): number | null {
  const start = new Date(startAt).getTime();
  if (Number.isNaN(start)) return null;
  const delta = Math.round((start - now.getTime()) / 60_000);
  return delta > 0 ? delta : null;
}

export function parseLocationName(raw: string): string | null {
  const text = raw.trim();
  if (text === '') return 'Name where the event is, such as “Kroger on Monroe”.';
  if (text.length > MAX_LOCATION_NAME_LENGTH)
    return `Keep the location name under ${MAX_LOCATION_NAME_LENGTH} characters.`;
  return null;
}

export function parseAddress(raw: string): string | null {
  const text = raw.trim();
  if (text.length > MAX_ADDRESS_LENGTH) return `Keep the address under ${MAX_ADDRESS_LENGTH} characters.`;
  return null;
}

export function parseCancellationReason(raw: string): string | null {
  const text = raw.trim();
  if (text === '') return 'Say why this event is being cancelled — the reason is kept in the audit record.';
  if (text.length > MAX_CANCELLATION_REASON_LENGTH) {
    return `Keep the reason under ${MAX_CANCELLATION_REASON_LENGTH} characters.`;
  }
  return null;
}

export interface SlotDraft {
  slotId?: string;
  version?: number;
  label: string;
  startAt: string;
  endAt: string;
  capacity: string;
}

export interface SlotParse {
  label: string | null;
  capacity: number | null;
  startAt: string | null;
  endAt: string | null;
  error: string | null;
}

export function parseCapacity(raw: string): { value: number | null; error: string | null } {
  const text = raw.trim();
  if (text === '') return { value: null, error: 'Enter how many Scouts the slot can hold.' };
  if (!/^\d+$/.test(text)) return { value: null, error: 'Enter a whole number of Scouts.' };
  const value = Number(text);
  if (value < MIN_SLOT_CAPACITY || value > MAX_SLOT_CAPACITY) {
    return { value: null, error: `A slot holds between ${MIN_SLOT_CAPACITY} and ${MAX_SLOT_CAPACITY} Scouts.` };
  }
  return { value, error: null };
}

export function withIdempotency<T extends object>(
  body: T,
  intent: WriteIntent,
): T & { idempotency: { idempotencyKey: string } } {
  return { ...body, idempotency: { idempotencyKey: intent.keyFor(body) } };
}

export async function reportWriteFailure(
  error: unknown,
  fallback: string,
  reload: () => Promise<unknown> | void,
): Promise<string> {
  if (isStaleVersionError(error)) await refreshQuery(reload);
  return describeShowAndSellFailure(error, fallback);
}

export function sortSlots(slots: readonly GqlShowAndSellSlotFieldsFragment[]): GqlShowAndSellSlotFieldsFragment[] {
  return [...slots].sort((left, right) => left.startAt.localeCompare(right.startAt));
}

export function slotNameOf(slots: readonly { slotId: string; label?: string | null }[], slotId: string): string {
  const slot = slots.find((candidate) => candidate.slotId === slotId);
  return (slot?.label ?? '') || slotId;
}

export function sortBy<T>(items: readonly T[], key: (item: T) => string): T[] {
  return [...items].sort((left, right) => key(left).localeCompare(key(right)));
}

export function durationBySlot(event: {
  slots: readonly { slotId: string; startAt: string; endAt: string }[];
}): (slotId: string) => number {
  const minutes = new Map<string, number>();
  for (const slot of event.slots) minutes.set(slot.slotId, minutesBetween(slot.startAt, slot.endAt));
  return (slotId) => minutes.get(slotId) ?? 0;
}

const WHOLE_NUMBER_PATTERN = /^\d+$/;

export function trimmedOrNull(raw: string): string | null {
  return raw.trim().length > 0 ? raw.trim() : null;
}

export function parseSlotLabel(raw: string): string | null {
  const text = raw.trim();
  if (text.length > MAX_SLOT_LABEL_LENGTH) return `Keep the slot name under ${MAX_SLOT_LABEL_LENGTH} characters.`;
  return null;
}

export function parseSlotInterval(
  draft: SlotDraft,
  event: { startAt: string; endAt: string },
  timeZone: string,
): SlotParse {
  const failed = { label: null, capacity: null, startAt: null, endAt: null, error: '' };
  const labelError = parseSlotLabel(draft.label);
  if (labelError) return { ...failed, error: labelError };
  const interval = parseInterval(draft.startAt, draft.endAt, timeZone);
  if (interval.error) return { ...failed, error: interval.error };
  const fitError = slotFitError(interval, event);
  if (fitError) return { ...failed, error: fitError };
  const capacity = parseCapacity(draft.capacity);
  if (capacity.error) return { ...failed, error: capacity.error };
  return {
    label: trimmedOrNull(draft.label),
    capacity: capacity.value,
    startAt: interval.startAt,
    endAt: interval.endAt,
    error: null,
  };
}

function slotFitError(interval: IntervalParse, event: { startAt: string; endAt: string }): string | null {
  if (new Date(interval.startAt as string) < new Date(event.startAt)) {
    return 'The slot has to fit inside the event — it cannot start before it or end after it.';
  }
  if (new Date(interval.endAt as string) > new Date(event.endAt)) {
    return 'The slot has to fit inside the event — it cannot start before it or end after it.';
  }
  return null;
}

export function slotIntervalOf(
  event: { startAt: string; endAt: string },
  timeZone: string,
): { startAt: string; endAt: string } {
  return { startAt: utcToZonedWallClock(event.startAt, timeZone), endAt: utcToZonedWallClock(event.endAt, timeZone) };
}

export function parseWorkMinutes(raw: string, slotMinutes: number): { value: number | null; error: string | null } {
  const text = raw.trim();
  if (text === '') return { value: null, error: 'Enter the minutes worked, or 0 to leave the work unconfirmed.' };
  if (!/^\d+$/.test(text)) return { value: null, error: 'Enter a whole number of minutes.' };
  const value = Number(text);
  if (value > slotMinutes) {
    return {
      value: null,
      error: `This slot is ${durationLabel(slotMinutes)} long, so a Scout cannot have worked more than that.`,
    };
  }
  return { value, error: null };
}

export interface AllocationTarget {
  productId: string;
  quantity: number;
}

export function openAllocationsByProduct(
  allocations: readonly GqlShowAndSellAllocationFieldsFragment[],
): Map<string, GqlShowAndSellAllocationFieldsFragment> {
  const byProduct = new Map<string, GqlShowAndSellAllocationFieldsFragment>();
  for (const allocation of allocations) {
    if (allocation.status === 'OPEN') byProduct.set(allocation.productId, allocation);
  }
  return byProduct;
}

export interface AllocationPlan {
  targets: AllocationTarget[];
  error: string | null;
}

export function allocationPlan(
  held: ReadonlyMap<string, GqlShowAndSellAllocationFieldsFragment>,
  drafts: ReadonlyMap<string, string>,
): AllocationPlan {
  const targets: AllocationTarget[] = [];
  for (const [productId, raw] of drafts) {
    const target = allocationTargetOf(productId, raw, held.get(productId));
    if (typeof target === 'string') return { targets: [], error: target };
    if (target !== null) targets.push(target);
  }
  return { targets, error: null };
}

function allocationTargetOf(
  productId: string,
  raw: string,
  current?: GqlShowAndSellAllocationFieldsFragment,
): AllocationTarget | string | null {
  const text = raw.trim();
  if (text === '') return null;
  if (!WHOLE_NUMBER_PATTERN.test(text)) return notAQuantity(productId);
  const quantity = Number(text);
  if (quantity > MAX_ALLOCATION_QUANTITY) return tooMany(productId, quantity);
  return keepsTheSameHold(quantity, current) ? null : { productId, quantity };
}

function keepsTheSameHold(quantity: number, current?: GqlShowAndSellAllocationFieldsFragment): boolean {
  const holds = allocatedQtyOf(current);
  return quantity === holds && holds > 0;
}

function notAQuantity(productId: string): string {
  return `Enter a whole number of units for every product, or leave a product's box empty. ${productName(
    productId,
  )} is not a quantity.`;
}

function tooMany(productId: string, quantity: number): string {
  return `A product can be assigned at most ${MAX_ALLOCATION_QUANTITY} at one event. ${productName(productId)} asks for ${quantity}.`;
}

function productName(productId: string): string {
  return productId.includes('#') ? `Product ${productId}` : productId;
}

function allocatedQtyOf(current?: GqlShowAndSellAllocationFieldsFragment): number {
  return current?.allocatedQty ?? 0;
}

export function hasAllocationChanges(
  held: ReadonlyMap<string, GqlShowAndSellAllocationFieldsFragment>,
  drafts: ReadonlyMap<string, string>,
): boolean {
  const plan = allocationPlan(held, drafts);
  return plan.error !== null || plan.targets.length > 0;
}

export function productQuantityOf(allocations: readonly GqlShowAndSellAllocationFieldsFragment[]): Map<string, number> {
  const totals = new Map<string, number>();
  for (const allocation of allocations) {
    if (allocation.status !== 'OPEN') continue;
    totals.set(allocation.productId, (totals.get(allocation.productId) ?? 0) + allocation.remainingQty);
  }
  return totals;
}

export function overageWarnings(warnings: readonly GqlAllocationWarning[] | null | undefined): GqlAllocationWarning[] {
  return [...(warnings ?? [])].sort((left, right) => right.overageQty - left.overageQty);
}

export function warningSentence(warning: GqlAllocationWarning): string {
  const sentence = typeof warning.message === 'string' ? warning.message.trim() : '';
  if (sentence !== '') return sentence;
  return `${warning.assignedQty} assigned against ${warning.currentStockQty} in stock — ${warning.overageQty} more than the campaign holds.`;
}

export function openPlaces(slot: { openCapacity: number }): number {
  if (!Number.isFinite(slot.openCapacity)) return 0;
  return Math.max(0, slot.openCapacity);
}

export function isSlotAvailable(
  slot: GqlShowAndSellOpportunityFieldsFragment['slots'][number],
  status: GqlShowAndSellStatus,
): boolean {
  return acceptsSignups(status) && openPlaces(slot) > 0;
}

export function signupForSlot(
  signups: readonly GqlParticipantSignupFieldsFragment[],
  slotId: string,
): GqlParticipantSignupFieldsFragment | undefined {
  return signups.find((signup) => signup.slotId === slotId);
}

export function slotAvailabilityLabel(
  slot: GqlShowAndSellOpportunityFieldsFragment['slots'][number],
  status: GqlShowAndSellStatus,
  signup?: GqlParticipantSignupFieldsFragment,
): string {
  const place = participantPlaceLabel(signup);
  if (place !== null) return place;
  if (!acceptsSignups(status)) return 'This event is no longer accepting signups';
  return placesLabel(openPlaces(slot));
}

function participantPlaceLabel(signup?: GqlParticipantSignupFieldsFragment): string | null {
  if (signup?.status === 'ACTIVE') return 'You are signed up for this slot';
  if (signup?.status === 'CANCELLED') return 'Signup cancelled';
  return null;
}

function placesLabel(open: number): string {
  if (open === 0) return 'This slot is full';
  return `${open} ${open === 1 ? 'spot' : 'spots'} left`;
}

export function intervalsOverlap(
  left: { startAt: string; endAt: string },
  right: { startAt: string; endAt: string },
): boolean {
  return (
    new Date(left.startAt).getTime() < new Date(right.endAt).getTime() &&
    new Date(right.startAt).getTime() < new Date(left.endAt).getTime()
  );
}

export function collidingCommitments<T extends { startAt: string; endAt: string }>(
  slot: { startAt: string; endAt: string },
  commitments: readonly T[],
): T[] {
  return commitments.filter((commitment) => intervalsOverlap(slot, commitment));
}

export interface WorkLine {
  slotId: string;
  profileId: string;
  actualMinutes: number;
}

export interface WorkDraft {
  slotId: string;
  profileId: string;
  raw: string;
}

export function changedWorkLines(
  drafts: Iterable<WorkDraft>,
  existing: readonly { slotId: string; profileId: string; actualMinutes: number }[],
  durationOf: (slotId: string) => number,
): { lines: WorkLine[]; error: string | null } {
  const collected = collectWorkLines(drafts, existing, durationOf);
  if (collected.error !== null) return collected;
  return withinWorkBatchLimit(collected.lines);
}

function collectWorkLines(
  drafts: Iterable<WorkDraft>,
  existing: readonly { slotId: string; profileId: string; actualMinutes: number }[],
  durationOf: (slotId: string) => number,
): { lines: WorkLine[]; error: string | null } {
  const lines: WorkLine[] = [];
  for (const draft of drafts) {
    const text = draft.raw.trim();
    if (text === '') continue;
    const parsed = parseWorkMinutes(text, durationOf(draft.slotId));
    if (parsed.error) return { lines: [], error: parsed.error };
    if (workAlreadyConfirmed(existing, draft.slotId, draft.profileId, parsed.value)) continue;
    lines.push({ slotId: draft.slotId, profileId: draft.profileId, actualMinutes: parsed.value as number });
  }
  return { lines, error: null };
}

function withinWorkBatchLimit(lines: WorkLine[]): { lines: WorkLine[]; error: string | null } {
  if (lines.length > MAX_WORK_LINES_PER_BATCH) {
    return { lines: [], error: `Save at most ${MAX_WORK_LINES_PER_BATCH} work rows at a time.` };
  }
  return { lines, error: null };
}

function workAlreadyConfirmed(
  existing: readonly { slotId: string; profileId: string; actualMinutes: number }[],
  slotId: string,
  profileId: string,
  minutes: number | null,
): boolean {
  const row = existing.find((item) => item.slotId === slotId && item.profileId === profileId);
  return row !== undefined && row.actualMinutes === minutes;
}

export function workRowKey(slotId: string, profileId: string): string {
  return `${slotId}#${profileId}`;
}

export function workDraftsOf(
  rows: readonly { slotId: string; profileId: string }[],
  typed: ReadonlyMap<string, string>,
): WorkDraft[] {
  return rows.map((row) => ({
    slotId: row.slotId,
    profileId: row.profileId,
    raw: typed.get(workRowKey(row.slotId, row.profileId)) ?? '',
  }));
}

const SHOW_AND_SELL_FAILURE_COPY: Record<string, string> = {
  CONFLICT:
    'That was refused because the event, a slot, or a signup has already moved. Reload this screen and try again with what it now shows.',
  RESOURCE_BUSY: 'The server was busy and nothing was changed. Try again.',
  FORBIDDEN: 'Only a Unit Admin of this Unit can make this change.',
  NOT_FOUND: 'This event, slot, product, or Scout is not one you can reach.',
  INVALID_INPUT: 'The server refused what was entered. Check the values and try again.',
};

const SHOW_AND_SELL_MESSAGE_CODES: ReadonlyArray<string> = ['CONFLICT', 'INVALID_INPUT'];

export function describeShowAndSellFailure(error: unknown, fallback: string): string {
  return describeWriteFailure(error, fallback, SHOW_AND_SELL_FAILURE_COPY, SHOW_AND_SELL_MESSAGE_CODES);
}

export function isSignupConflictError(error: unknown): boolean {
  return (
    graphQLErrorCode(error) === 'CONFLICT' &&
    /overlap|already holds|full|duplicate/i.test(String((error as { message?: string } | undefined)?.message ?? ''))
  );
}
