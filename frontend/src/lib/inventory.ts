import type { ApolloClient } from '@apollo/client';
import { GET_INVENTORY_POSITIONS, LIST_UNIT_SCOUT_CAMPAIGN_ORDERS } from './graphql';
import { claimNextCursor } from './paginationCursor';
import { graphQLErrorCode, nonStaleConflictCopy } from './units';
import type {
  GqlDateRangeFilter,
  GqlGetInventoryPositionsQuery,
  GqlListUnitScoutCampaignOrdersQuery,
  GqlInventoryMovement,
  GqlInventoryMovementType,
  GqlOrderFulfillment,
  GqlOrderFulfillmentFieldsFragment,
  GqlPageInput,
} from '../types/graphql-generated';

export const MAX_QUANTITY = 1_000_000;

export const MAX_MOVEMENT_RANGE_DAYS = 366;

export const INVENTORY_PAGE_SIZE = 100;

interface QuantityRules {
  signed?: boolean;
  zeroAllowed?: boolean;
}

export interface QuantityParse {
  value: number | null;
  error: string | null;
}

const UNSIGNED_PATTERN = /^\d+$/;
const SIGNED_PATTERN = /^-?\d+$/;

function quantityShapeError(text: string, rules: QuantityRules): string | null {
  if (text === '') return 'Enter a quantity.';
  const pattern = rules.signed ? SIGNED_PATTERN : UNSIGNED_PATTERN;
  if (!pattern.test(text)) {
    return rules.signed ? 'Enter a whole number, positive or negative.' : 'Enter a whole number.';
  }
  return null;
}

function zeroError(rules: QuantityRules): string | null {
  return rules.signed ? 'Enter a change other than zero.' : 'Enter a quantity above zero.';
}

function maxError(rules: QuantityRules): string {
  return rules.signed
    ? `Enter a change between -${MAX_QUANTITY} and ${MAX_QUANTITY}.`
    : `Enter a quantity of ${MAX_QUANTITY} or less.`;
}

function quantityBoundsError(value: number, rules: QuantityRules): string | null {
  if (Math.abs(value) > MAX_QUANTITY) return maxError(rules);
  if (value === 0) return rules.zeroAllowed ? null : zeroError(rules);
  return null;
}

export function parseQuantity(raw: string, rules: QuantityRules = {}): QuantityParse {
  const text = raw.trim();
  const shape = quantityShapeError(text, rules);
  if (shape) return { value: null, error: shape };
  const value = Number(text);
  const bounds = quantityBoundsError(value, rules);
  if (bounds) return { value: null, error: bounds };
  return { value, error: null };
}

export function parseReason(raw: string, required = true): string | null {
  const text = raw.trim();
  if (text === '') return required ? 'Say why the stock changed.' : null;
  if (text.length > 500) return 'Keep the reason under 500 characters.';
  return null;
}

export interface DateRangeParse {
  dateRange: GqlDateRangeFilter | undefined;
  error: string | null;
}

const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

function endpointOf(text: string, endOfDay: boolean): Date | null {
  if (text === '') return null;
  return new Date(`${text}${endOfDay ? 'T23:59:59Z' : 'T00:00:00Z'}`);
}

function usableEndpoint(text: string): boolean {
  if (text === '') return true;
  if (!DATE_PATTERN.test(text)) return false;
  return !Number.isNaN(Date.parse(`${text}T00:00:00Z`));
}

function endpointsUsable(startAt: string, endAt: string): boolean {
  return usableEndpoint(startAt) && usableEndpoint(endAt);
}

function windowError(start: Date | null, end: Date | null): string | null {
  if (!start || !end) return null;
  if (end.getTime() <= start.getTime()) return 'The end date must be after the start date.';
  if ((end.getTime() - start.getTime()) / 86_400_000 > MAX_MOVEMENT_RANGE_DAYS) {
    return `The history window can be at most ${MAX_MOVEMENT_RANGE_DAYS} days wide.`;
  }
  return null;
}

function filterOf(start: Date | null, end: Date | null): GqlDateRangeFilter {
  const range: GqlDateRangeFilter = {};
  if (start) range.startAt = start.toISOString();
  if (end) range.endAt = end.toISOString();
  return range;
}

export function parseDateRange(startRaw: string, endRaw: string): DateRangeParse {
  const startAt = startRaw.trim();
  const endAt = endRaw.trim();
  if (startAt === '' && endAt === '') return { dateRange: undefined, error: null };
  if (!endpointsUsable(startAt, endAt)) return { dateRange: undefined, error: 'Enter both dates as YYYY-MM-DD.' };
  const start = endpointOf(startAt, false);
  const end = endpointOf(endAt, true);
  const ordered = windowError(start, end);
  if (ordered) return { dateRange: undefined, error: ordered };
  return { dateRange: filterOf(start, end), error: null };
}

const INVENTORY_FAILURE_COPY: Record<string, string> = {
  CONFLICT:
    'That change was refused because the stock or a version has already moved. Reload this screen and check the quantities before trying again.',
  RESOURCE_BUSY: 'The server was busy and nothing was changed. Try again.',
  FORBIDDEN: 'Only a Unit Admin of this Unit can make this change.',
  NOT_FOUND: 'This campaign, product, or record is not one you can reach.',
};

export function describeInventoryFailure(error: unknown, fallback: string): string {
  const conflictCopy = nonStaleConflictCopy(error);
  if (conflictCopy) return conflictCopy;
  const coded = INVENTORY_FAILURE_COPY[graphQLErrorCode(error) ?? ''];
  if (coded) return coded;
  return serverMessageOf(error) || fallback;
}

function serverMessageOf(error: unknown): string {
  return String((error as { message?: string } | undefined)?.message ?? '');
}

export const STOCK_ONLY_NOTE =
  'This changes stock only. It creates no order, sale, payment, trade record, fulfillment, or Scout credit.';

export const MOVEMENT_TYPE_LABELS: Record<GqlInventoryMovementType, string> = {
  RECEIPT: 'Received',
  STOCK_ADJUSTMENT: 'Stock adjustment',
  COUNCIL_ON_ORDER_ADJUST: 'Council on order',
  EVENT_ASSIGN: 'Assigned to an event',
  EVENT_MANUAL_REDUCE: 'Event assignment reduced',
  EVENT_AUTO_REDUCE: 'Event assignment auto-reduced',
  EVENT_IMMEDIATE_SALE: 'Sold at the event',
  EVENT_RELEASE: 'Event assignment released',
  EVENT_RETURN_RECONCILE: 'Event stock returned',
  EVENT_RE_FINALIZE_ADJUST: 'Re-finalization adjustment',
  SCOUT_ISSUE: 'Issued to Scout',
  SCOUT_SALE_CONSUME: 'Scout sale consumed custody',
  SCOUT_RETURN: 'Returned by Scout',
  INDIVIDUAL_FULFILL: 'Individual order fulfilled',
  WE_OWE_RESERVE: 'Reserved for We Owe',
  WE_OWE_RELEASE: 'We Owe reservation released',
  WE_OWE_FULFILL: 'We Owe fulfilled',
  REVERSAL: 'Reversal',
};

export function movementTypeLabel(movementType: GqlInventoryMovementType): string {
  return MOVEMENT_TYPE_LABELS[movementType] ?? movementType;
}

export function movementDeltas(
  movement: Pick<
    GqlInventoryMovement,
    'kernelPhysicalDelta' | 'soldPossessionDelta' | 'withScoutDelta' | 'assignedDelta' | 'councilOnOrderDelta'
  >,
): string {
  const parts: string[] = [];
  pushDelta(parts, 'Kernel', movement.kernelPhysicalDelta);
  pushDelta(parts, 'We Owe held', movement.soldPossessionDelta);
  pushDelta(parts, 'With Scout', movement.withScoutDelta);
  pushDelta(parts, 'Assigned', movement.assignedDelta);
  pushDelta(parts, 'Council on order', movement.councilOnOrderDelta);
  return parts.length === 0 ? '—' : parts.join(' · ');
}

function pushDelta(parts: string[], label: string, delta: number): void {
  if (!delta) return;
  parts.push(`${delta > 0 ? '+' : ''}${delta} ${label}`);
}

export function productLabel(nameById: ReadonlyMap<string, string>, productId: string): string {
  return nameById.get(productId) ?? productId;
}

export function scoutLabel(scout: { profileId: string; scoutName?: string | null }): string {
  return scout.scoutName || scout.profileId;
}

export function campaignLabel(campaign: { campaignId: string; campaignName?: string | null }): string {
  return campaign.campaignName || campaign.campaignId;
}

export function page(limit: number = INVENTORY_PAGE_SIZE): GqlPageInput {
  return { limit };
}

export function unfulfilledQuantity(quantity: number, fulfilledQuantity?: number | null): number {
  const fulfilled = fulfilledQuantity ?? 0;
  return Math.max(0, quantity - fulfilled);
}

export function fulfillmentVersionOf(order: { fulfillmentVersion?: number | null }): number | null {
  return typeof order.fulfillmentVersion === 'number' ? order.fulfillmentVersion : null;
}

export function isCustodySale(records: readonly Pick<GqlOrderFulfillment, 'source'>[]): boolean {
  return records.some((record) => record.source === 'SCOUT_CUSTODY');
}

export function reversedFulfillmentIds(
  records: readonly Pick<GqlOrderFulfillment, 'reversalOfFulfillmentId'>[],
): Set<string> {
  const reversed = new Set<string>();
  for (const record of records) {
    if (record.reversalOfFulfillmentId) reversed.add(record.reversalOfFulfillmentId);
  }
  return reversed;
}

export function canReverse(
  record: Pick<GqlOrderFulfillment, 'recordType' | 'fulfillmentId'>,
  reversed: ReadonlySet<string>,
): boolean {
  return record.recordType === 'FULFILL' && !reversed.has(record.fulfillmentId);
}

export const FULFILLMENT_SOURCE_LABELS: Record<string, string> = {
  KERNEL_STOCK: 'Kernel stock',
  SCOUT_CUSTODY: "Scout's custody",
  EXTERNAL_COUNCIL: 'Direct from Council',
};

export function fulfillmentSourceLabel(source: string): string {
  return FULFILLMENT_SOURCE_LABELS[source] ?? source;
}

export function fulfillmentStockNote(record: Pick<GqlOrderFulfillment, 'source'>): string {
  return record.source === 'EXTERNAL_COUNCIL' ? 'No Kernel stock changed' : 'Kernel stock moved';
}

const MAX_PAGES_PER_WALK = 50;

function nextConnectionCursor(
  connection: { pageInfo?: { endCursor?: string | null; hasNextPage?: boolean } | null },
  readCursor: string | null,
  seenCursors: Set<string>,
  label: string,
): string | null {
  const info = connection.pageInfo;
  if (!info || !info.hasNextPage) return null;
  const result = claimNextCursor(info.endCursor, readCursor, seenCursors);
  if (!result.ok) {
    throw new Error(
      result.reason === 'no-cursor'
        ? `${label} reports a next page with no cursor`
        : `${label} cursor did not advance`,
    );
  }
  return result.cursor;
}

interface PageLike<T> {
  items?: readonly T[] | null;
  pageInfo?: { endCursor?: string | null; hasNextPage?: boolean } | null;
}

async function drainEveryPage<T>(
  readPage: (cursor: string | null) => Promise<PageLike<T>>,
  label: string,
): Promise<T[]> {
  const items: T[] = [];
  const seenCursors = new Set<string>();
  let cursor: string | null = null;
  for (let pages = 0; pages < MAX_PAGES_PER_WALK; pages += 1) {
    const page = await readPage(cursor);
    items.push(...(page.items ?? []));
    cursor = nextConnectionCursor(page, cursor, seenCursors, label);
    if (!cursor) return items;
  }
  throw new Error(`${label} did not finish within the page limit`);
}

export const MAX_POSITION_PRODUCT_IDS = 15;

export function positionProductChunks(productIds: readonly string[]): string[][] {
  const chunks: string[][] = [];
  for (let start = 0; start < productIds.length; start += MAX_POSITION_PRODUCT_IDS) {
    chunks.push(productIds.slice(start, start + MAX_POSITION_PRODUCT_IDS));
  }
  return chunks;
}

type PositionConnection = NonNullable<GqlGetInventoryPositionsQuery['inventoryPositions']>;

export type InventoryPositionRow = PositionConnection['items'][number];

async function readPositionPage(
  client: ApolloClient,
  unitCampaignId: string,
  productIds: readonly string[],
  limit: number,
  cursor: string | null,
): Promise<PositionConnection> {
  const { data, error } = await client.query<GqlGetInventoryPositionsQuery>({
    query: GET_INVENTORY_POSITIONS,
    variables: { unitCampaignId, productIds, page: cursor ? { limit, cursor } : { limit } },
    fetchPolicy: 'network-only',
  });
  if (error) throw error;
  const connection = data?.inventoryPositions;
  if (!connection) throw new Error('the position board answered no payload');
  return connection;
}

export async function fetchInventoryPositions(
  client: ApolloClient,
  unitCampaignId: string,
  productIds: readonly string[],
  limit: number = INVENTORY_PAGE_SIZE,
): Promise<InventoryPositionRow[]> {
  const positions: InventoryPositionRow[] = [];
  for (const chunk of positionProductChunks(productIds)) {
    const readChunk = (cursor: string | null) => readPositionPage(client, unitCampaignId, chunk, limit, cursor);
    positions.push(...(await drainEveryPage(readChunk, 'the position board')));
  }
  return positions;
}

type OrderConnection = NonNullable<GqlListUnitScoutCampaignOrdersQuery['unitScoutCampaignOrders']>;

export type UnitOrderRow = OrderConnection['items'][number];

async function readOrderPage(
  client: ApolloClient,
  unitCampaignId: string,
  campaignId: string,
  limit: number,
  cursor: string | null,
): Promise<OrderConnection> {
  const { data, error } = await client.query<GqlListUnitScoutCampaignOrdersQuery>({
    query: LIST_UNIT_SCOUT_CAMPAIGN_ORDERS,
    variables: { unitCampaignId, campaignId, page: cursor ? { limit, cursor } : { limit } },
    fetchPolicy: 'network-only',
  });
  if (error) throw error;
  const connection = data?.unitScoutCampaignOrders;
  if (!connection) throw new Error('the Order list answered no payload');
  return connection;
}

export async function fetchUnitScoutCampaignOrders(
  client: ApolloClient,
  unitCampaignId: string,
  campaignId: string,
  limit: number = INVENTORY_PAGE_SIZE,
): Promise<UnitOrderRow[]> {
  const readPage = (cursor: string | null) => readOrderPage(client, unitCampaignId, campaignId, limit, cursor);
  return drainEveryPage(readPage, 'the Order list');
}

const ADMIN_ONLY_FULFILLMENT_FIELDS = [
  'actorAccountId',
  'inventoryMovementId',
] as const satisfies readonly (keyof GqlOrderFulfillmentFieldsFragment)[];

export type ParticipantFulfillmentRow = Omit<
  GqlOrderFulfillmentFieldsFragment,
  (typeof ADMIN_ONLY_FULFILLMENT_FIELDS)[number]
>;

export function participantProjection(
  records: readonly GqlOrderFulfillmentFieldsFragment[],
): ParticipantFulfillmentRow[] {
  return records.map((record) => {
    const row: Record<string, unknown> = { ...record };
    for (const field of ADMIN_ONLY_FULFILLMENT_FIELDS) delete row[field];
    return row as ParticipantFulfillmentRow;
  });
}
