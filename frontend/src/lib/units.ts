import { getErrorCode, getErrorMessage, getErrorSubcode, isBuyerFacingMessage } from './api-utils';
import { claimNextCursor } from './paginationCursor';
import type { GqlUnit } from '../types/graphql-generated';

export const UNIT_PAGE_SIZE = 100;

type UnitLabelFields = Pick<GqlUnit, 'unitType' | 'unitNumber' | 'city' | 'state'> & { displayName?: string | null };

export function unitDisplayName(unit: UnitLabelFields): string {
  const stored = unit.displayName?.trim();
  if (stored) return stored;
  return `${unit.unitType} ${unit.unitNumber} (${unit.city}, ${unit.state})`;
}

export function newIdempotencyKey(): string {
  const cryptoWithRandom = globalThis.crypto as Crypto | undefined;
  if (cryptoWithRandom?.randomUUID) return cryptoWithRandom.randomUUID();
  // Fallback for jsdom/older contexts lacking crypto.randomUUID.
  return `idem-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

export function graphQLErrorCode(error: unknown): string | undefined {
  return getErrorCode(error);
}

function errorSentence(error: unknown): string {
  return getErrorMessage(error, '') || String((error as { message?: string } | undefined)?.message ?? '');
}

export function isDuplicateUnitError(error: unknown): boolean {
  // getErrorSubcode only returns pair-authorized (code, subcode) matches, so a
  // DUPLICATE_UNIT_METADATA here already implies an INVALID_INPUT candidate.
  if (getErrorSubcode(error) === 'DUPLICATE_UNIT_METADATA') {
    return true;
  }
  return graphQLErrorCode(error) === 'INVALID_INPUT' && /already exists/i.test(errorSentence(error));
}

const STALE_VERSION_SUBCODES: ReadonlyArray<string> = [
  'VERSION_MISMATCH',
  'STALE_SALE_REVISION',
  'WE_OWE_VERSION_STALE',
];

export function isStaleVersionError(error: unknown): boolean {
  const subcode = getErrorSubcode(error);
  return subcode !== undefined && STALE_VERSION_SUBCODES.includes(subcode);
}

export function isOversizedWriteError(error: unknown): boolean {
  // The subcode stands alone: getErrorSubcode already pair-authorizes it per candidate.
  return (
    getErrorSubcode(error) === 'OPERATION_TOO_LARGE' ||
    (graphQLErrorCode(error) === 'CONFLICT' && TOO_LARGE_SENTENCE.test(errorSentence(error)))
  );
}

const TOO_LARGE_SENTENCE = /too large for one atomic write/i;

export function isPaymentMethodTakenError(error: unknown): boolean {
  return (
    TAKEN_SUBCODES.includes(getErrorSubcode(error) ?? '') ||
    (graphQLErrorCode(error) === 'CONFLICT' && TAKEN_SENTENCE.test(errorSentence(error)))
  );
}

const TAKEN_SUBCODES: ReadonlyArray<string> = [
  'DUPLICATE_PAYMENT_METHOD_NAME',
  'PAYMENT_METHOD_LIMIT_REACHED',
];

const TAKEN_SENTENCE = /already has (a payment method|\d+ active payment methods)/i;

export function nonStaleConflictCopy(error: unknown): string | undefined {
  if (isOversizedWriteError(error)) {
    return 'That was refused because it is too large for a single write. Split it into smaller independent requests and try again.';
  }
  if (isPaymentMethodTakenError(error)) {
    return 'That payment method name is already taken, or the payment-method limit has been reached.';
  }
  return undefined;
}

function codedConflictCopy(error: unknown, copy: Record<string, string>): string | undefined {
  return nonStaleConflictCopy(error) ?? (isStaleVersionError(error) ? copy.CONFLICT : undefined);
}

function preservedFailureMessage(error: unknown, messageCodes: ReadonlyArray<string>): string | undefined {
  const code = graphQLErrorCode(error);
  const message = errorSentence(error);
  return messageCodes.includes(code ?? '') && isBuyerFacingMessage(message) ? message.trim() : undefined;
}

function codedFailureCopy(error: unknown, copy: Record<string, string>): string | undefined {
  const code = graphQLErrorCode(error);
  return code ? copy[code] : undefined;
}

export function describeWriteFailure(
  error: unknown,
  fallback: string,
  copy: Record<string, string>,
  messageCodes: ReadonlyArray<string>,
): string {
  return (
    codedConflictCopy(error, copy) ??
    preservedFailureMessage(error, messageCodes) ??
    codedFailureCopy(error, copy) ??
    failureMessageOf(error, fallback)
  );
}

function failureMessageOf(error: unknown, fallback: string): string {
  return String((error as { message?: string } | undefined)?.message ?? '') || fallback;
}

export const SHOW_SELL_BASE = '/show-sell';

export interface ScoutNavTarget {
  unitCampaignId?: string | null;
  profileId?: string | null;
}

export function scoutSignupsPath({ unitCampaignId, profileId }: ScoutNavTarget): string | null {
  if (!unitCampaignId) return null;
  const base = `${SHOW_SELL_BASE}/campaigns/${encodeURIComponent(unitCampaignId)}/opportunities`;
  return profileId ? `${base}?profile=${encodeURIComponent(profileId)}` : base;
}

export function scoutReportPath({ unitCampaignId, profileId }: ScoutNavTarget = {}): string {
  const encodedProfile = profileId ? `/${encodeURIComponent(profileId)}` : '';
  if (!unitCampaignId) return `${SHOW_SELL_BASE}/scout/report${encodedProfile}`;
  return `${SHOW_SELL_BASE}/campaigns/${encodeURIComponent(unitCampaignId)}/scout-report${encodedProfile}`;
}

export interface IdentityQueryResult {
  loading: boolean;
  error?: unknown;
  data?: unknown;
}

export function isIdentitySettled(profiles: IdentityQueryResult, shares: IdentityQueryResult): boolean {
  return !(profiles.loading && !profiles.data) && !(shares.loading && !shares.data);
}

export function isIdentityComplete(profiles: IdentityQueryResult, shares: IdentityQueryResult): boolean {
  return !(profiles.error && !profiles.data) && !(shares.error && !shares.data);
}

export function unitCampaignStatusLabel(isActive: boolean): string {
  return isActive ? 'Active' : 'Closed';
}

export const UNIT_TIMEZONES: readonly string[] = [
  'America/New_York',
  'America/Detroit',
  'America/Toronto',
  'America/Chicago',
  'America/Winnipeg',
  'America/Denver',
  'America/Edmonton',
  'America/Boise',
  'America/Phoenix',
  'America/Los_Angeles',
  'America/Vancouver',
  'America/Anchorage',
  'Pacific/Honolulu',
  'UTC',
];

export async function refreshQuery(refresh: () => unknown): Promise<void> {
  try {
    await refresh();
  } catch {
    // intentionally ignored
  }
}

export interface WriteIntent {
  keyFor: (body: unknown) => string;
  reset: () => void;
}

export const createWriteIntent = (): WriteIntent => {
  let last: { fingerprint: string; key: string } | null = null;
  return {
    keyFor: (body) => {
      const fingerprint = JSON.stringify(body);
      if (last === null || last.fingerprint !== fingerprint) {
        last = { fingerprint, key: newIdempotencyKey() };
      }
      return last.key;
    },
    reset: () => {
      last = null;
    },
  };
};

const isJoinableShare = (permissions?: readonly string[] | null): boolean => (permissions ?? []).includes('WRITE');
const isReadableShare = (permissions?: readonly string[] | null): boolean => {
  const list = permissions ?? [];
  return list.includes('READ') || list.includes('WRITE');
};

function collectProfiles<T extends { profileId: string }>(
  owned: readonly T[] | undefined,
  shared: readonly (ShareWithPermissions & { profileId: string })[] | undefined,
  accept: (permissions?: readonly string[] | null) => boolean,
): T[] {
  const byId = new Map<string, T>((owned ?? []).map((profile) => [profile.profileId, profile]));
  const claimed = (shared ?? []).filter((share) => accept(share.permissions));
  for (const share of claimed) {
    if (!byId.has(share.profileId)) byId.set(share.profileId, share as unknown as T);
  }
  return Array.from(byId.values());
}

export function joinableProfiles<T extends { profileId: string }>(
  owned: readonly T[] | undefined,
  shared: readonly (ShareWithPermissions & { profileId: string })[] | undefined,
): T[] {
  return collectProfiles(owned, shared, isJoinableShare);
}

export function readableProfiles<T extends { profileId: string }>(
  owned: readonly T[] | undefined,
  shared: readonly (ShareWithPermissions & { profileId: string })[] | undefined,
): T[] {
  return collectProfiles(owned, shared, isReadableShare);
}

interface ShareWithPermissions {
  permissions?: readonly string[] | null;
}
import type { ApolloClient, DocumentNode } from '@apollo/client';

export interface ConnectionPage<T> {
  items: T[];
  pageInfo: { endCursor: string | null; hasNextPage: boolean };
}

export type ConnectionFetchPolicy = 'network-only' | 'no-cache';

export interface ConnectionRead {
  query: DocumentNode;
  field: string;
  limit: number;
  variables?: Record<string, unknown>;
  fetchPolicy?: ConnectionFetchPolicy;
  strictPageInfo?: boolean;
  maxPages?: number;
  onPage?: (items: unknown[]) => void;
}

function checkAborted(signal: AbortSignal | undefined): void {
  signal?.throwIfAborted();
}

function queryAbortContext(
  signal: AbortSignal | undefined,
): { context: { fetchOptions: { signal: AbortSignal } } } | Record<string, never> {
  return signal ? { context: { fetchOptions: { signal } } } : {};
}

function pageInput(limit: number, cursor: string | null): { limit: number; cursor?: string } {
  return cursor ? { limit, cursor } : { limit };
}

async function readConnectionPage<T>(
  client: ApolloClient,
  read: ConnectionRead,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<Partial<ConnectionPage<T>> | undefined> {
  checkAborted(signal);
  const { data, error } = await client.query<Record<string, Partial<ConnectionPage<T>> | undefined>>({
    query: read.query,
    variables: { ...(read.variables ?? {}), page: pageInput(read.limit, cursor) },
    fetchPolicy: read.fetchPolicy ?? 'no-cache',
    ...queryAbortContext(signal),
  });
  if (error) throw error;
  return data ? data[read.field] : undefined;
}

function nextCursorOf(
  page: Partial<ConnectionPage<unknown>>,
  read: ConnectionRead,
  readCursor: string | null,
  seenCursors: Set<string>,
): string | null {
  const info = page.pageInfo;
  if (!info) {
    if (read.strictPageInfo) throw new Error(`connection ${read.field} returned no pageInfo`);
    return null;
  }
  return info.hasNextPage ? advanceCursor(info.endCursor, read, readCursor, seenCursors) : null;
}

function advanceCursor(
  endCursor: string | null | undefined,
  read: ConnectionRead,
  readCursor: string | null,
  seenCursors: Set<string>,
): string {
  const result = claimNextCursor(endCursor, readCursor, seenCursors);
  if (!result.ok) {
    throw new Error(
      result.reason === 'no-cursor'
        ? `connection ${read.field} reports a next page with no cursor`
        : `connection ${read.field} cursor did not advance`,
    );
  }
  return result.cursor;
}

function initialCursorOf(
  cursor: string | null | undefined,
  read: ConnectionRead,
  seenCursors: Set<string>,
): string | null {
  if (cursor === null || cursor === undefined) return null;
  const initial = claimNextCursor(cursor, null, seenCursors);
  if (!initial.ok) {
    throw new Error(`connection ${read.field} reports a next page with no cursor`);
  }
  return initial.cursor;
}

async function readCheckedPage<T>(
  client: ApolloClient,
  read: ConnectionRead,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<Partial<ConnectionPage<T>>> {
  checkAborted(signal);
  const page = await readConnectionPage<T>(client, read, cursor, signal);
  checkAborted(signal);
  if (!page) {
    throw new Error(`connection query returned no ${read.field} payload`);
  }
  return page;
}

function checkPageLimit(read: ConnectionRead, pages: number): void {
  if (read.maxPages !== undefined && pages >= read.maxPages) {
    throw new Error(`connection ${read.field} did not finish within the page limit`);
  }
}

export async function drainConnection<T>(
  client: ApolloClient,
  read: ConnectionRead,
  cursor: string | null | undefined,
  signal?: AbortSignal,
): Promise<T[]> {
  checkAborted(signal);
  const items: T[] = [];
  const seenCursors = new Set<string>();
  let current = initialCursorOf(cursor, read, seenCursors);
  let pages = 0;
  let more = true;
  while (more) {
    checkPageLimit(read, pages);
    const page = await readCheckedPage<T>(client, read, current, signal);
    pages += 1;
    const pageItems = page.items ?? [];
    items.push(...pageItems);
    read.onPage?.(pageItems);
    current = nextCursorOf(page, read, current, seenCursors);
    more = current !== null;
  }
  return items;
}

export const SCOUT_CAMPAIGN_JOINS_CHANGED_EVENT = 'scout-campaign-joins-changed';

export function notifyScoutCampaignJoinsChanged(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event(SCOUT_CAMPAIGN_JOINS_CHANGED_EVENT));
  }
}
