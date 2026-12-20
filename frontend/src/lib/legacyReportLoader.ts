import type { ApolloClient } from '@apollo/client';
import { LIST_CAMPAIGNS_BY_PROFILE, LIST_ORDERS_BY_CAMPAIGN } from './graphql';
import { legacyConnectionFetcher, type LegacyConnectionRead } from './legacyConnection';
import {
  loadReportDataset,
  mapBounded,
  REPORT_FOLLOWUP_CONCURRENCY,
  type ReportDataset,
  type ReportPageFetcher,
  type ReportProgress,
} from './reportLoader';
import type { LegacyScout } from './legacyScoutDiscovery';

export interface LegacyUnitScope {
  unitType: string;
  unitNumber: number;
  city: string;
  state: string;
  campaignName: string;
  campaignYear: number;
  catalogId: string;
}

export interface LegacyCampaignRow {
  campaignId: string;
  profileId: string;
  campaignName: string;
  campaignYear: number;
  catalogId: string;
  unitType?: string | null;
  unitNumber?: number | null;
  city?: string | null;
  state?: string | null;
  isActive: boolean;
  sharedCampaignCode?: string | null;
  startDate?: string | null;
  endDate?: string | null;
}

export interface LegacyAddress {
  street?: string | null;
  city?: string | null;
  state?: string | null;
  zipCode?: string | null;
}

export interface LegacyLineItemRow {
  productId?: string | null;
  productName?: string | null;
  quantity?: number | null;
  pricePerUnit?: number | null;
  subtotal?: number | null;
}

export interface LegacyOrderRow {
  orderId?: string | null;
  profileId?: string | null;
  campaignId?: string | null;
  customerName?: string | null;
  customerPhone?: string | null;
  customerAddress?: LegacyAddress | null;
  orderDate?: string | null;
  paymentMethod?: string | null;
  notes?: string | null;
  status?: string | null;
  totalAmount?: number | null;
  lineItems?: readonly (LegacyLineItemRow | null)[] | null;
}

export interface LegacyOrder {
  orderId: string;
  profileId: string;
  campaignId: string;
  customerName: string;
  customerPhone: string | null;
  customerAddress: LegacyAddress | null;
  orderDate: string;
  paymentMethod: string;
  notes: string | null;
  status: string | null;
  totalCents: number;
  lineItems: LegacyLine[];
}

export interface LegacyLine {
  productId: string;
  productName: string;
  quantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
}

export class LegacyIncompleteRowError extends Error {
  readonly where: string;
  readonly missing: string;

  constructor(where: string, missing: string) {
    super(`An incomplete row stopped this report: ${where} has no ${missing}.`);
    this.name = 'LegacyIncompleteRowError';
    this.where = where;
    this.missing = missing;
  }
}

export function unitCampaignKeyOf(parts: {
  unitType?: string | null;
  unitNumber?: number | null;
  city?: string | null;
  state?: string | null;
  campaignName?: string | null;
  campaignYear?: number | null;
}): string | null {
  const { unitType, unitNumber, city, state, campaignName, campaignYear } = parts;
  const keyParts = [unitType, unitNumber, city, state, campaignName];
  if (!keyParts.every(hasValue)) return null;
  return `${unitType}#${unitNumber}#${city}#${state}#${campaignName}#${campaignYear ?? ''}`;
}

export function campaignMatchesScope(campaign: LegacyCampaignRow, scope: LegacyUnitScope): boolean {
  const key = unitCampaignKeyOf(campaign);
  return key !== null && key === unitCampaignKeyOf(scope) && campaign.catalogId === scope.catalogId;
}

function isActive(campaign: LegacyCampaignRow): boolean {
  return campaign.isActive === true;
}

export interface LegacyScopeOption {
  scope: LegacyUnitScope;
  campaignName: string;
  campaignYear: number;
  unitType: string;
  unitNumber: number;
  city: string;
  state: string;
  campaignCount: number;
}

export function selectableLegacyScopes(campaigns: readonly LegacyCampaignRow[]): LegacyScopeOption[] {
  const byScope = new Map<string, LegacyScopeOption>();
  for (const campaign of campaigns) {
    if (!isActive(campaign)) continue;
    const key = unitCampaignKeyOf(campaign);
    if (key === null) continue;
    const id = `${key}#${campaign.catalogId}`;
    const existing = byScope.get(id);
    if (existing) existing.campaignCount += 1;
    else byScope.set(id, scopeOptionOf(campaign));
  }
  return [...byScope.values()];
}

function scopeOptionOf(campaign: LegacyCampaignRow): LegacyScopeOption {
  return {
    scope: {
      unitType: String(campaign.unitType),
      unitNumber: Number(campaign.unitNumber),
      city: String(campaign.city),
      state: String(campaign.state),
      campaignName: campaign.campaignName,
      campaignYear: campaign.campaignYear,
      catalogId: campaign.catalogId,
    },
    campaignName: campaign.campaignName,
    campaignYear: campaign.campaignYear,
    unitType: String(campaign.unitType),
    unitNumber: Number(campaign.unitNumber),
    city: String(campaign.city),
    state: String(campaign.state),
    campaignCount: 1,
  };
}

export function keyedTotals(productNames: readonly string[]): Record<string, number> {
  const totals = Object.create(null) as Record<string, number>;
  for (const name of productNames) totals[name] = 0;
  return totals;
}

export function hasValue(value: unknown): boolean {
  return value !== null && value !== undefined && value !== '';
}

export function toCents(value: number): number {
  return Math.round(value * 100);
}

function centsOf(value: number | null | undefined, where: string, field: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new LegacyIncompleteRowError(where, field);
  }
  return toCents(value);
}

const ORDER_TEXT_FIELDS = ['orderId', 'profileId', 'campaignId', 'customerName', 'orderDate', 'paymentMethod'] as const;

function missingOrderField(order: LegacyOrderRow): string | null {
  for (const field of ORDER_TEXT_FIELDS) {
    if (typeof order[field] !== 'string' || order[field] === '') return field;
  }
  return null;
}

function lineItemOf(item: LegacyLineItemRow | null, orderId: string, index: number): LegacyLine {
  const where = `Order ${orderId} line ${index + 1}`;
  if (item === null) throw new LegacyIncompleteRowError(where, 'line item');
  const productName = requiredText(item.productName, where, 'productName');
  const quantity = requiredNumber(item.quantity, where, 'quantity');
  return {
    productId: hasValue(item.productId) ? String(item.productId) : productName,
    productName,
    quantity,
    pricePerUnitCents: centsOf(item.pricePerUnit, where, 'pricePerUnit'),
    subtotalCents: centsOf(item.subtotal, where, 'subtotal'),
  };
}

function requiredText(value: string | null | undefined, where: string, field: string): string {
  if (typeof value !== 'string' || value === '') throw new LegacyIncompleteRowError(where, field);
  return value;
}

function requiredNumber(value: number | null | undefined, where: string, field: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) throw new LegacyIncompleteRowError(where, field);
  return value;
}

export function normalizeLegacyOrder(order: LegacyOrderRow): LegacyOrder {
  const missing = missingOrderField(order);
  if (missing !== null) throw new LegacyIncompleteRowError('An Order', missing);
  if (!Array.isArray(order.lineItems)) {
    throw new LegacyIncompleteRowError(`Order ${String(order.orderId)}`, 'line items');
  }
  const orderId = String(order.orderId);
  const where = `Order ${orderId}`;
  return {
    ...identityFieldsOf(order),
    orderId,
    totalCents: centsOf(order.totalAmount, where, 'totalAmount'),
    lineItems: order.lineItems.map((item, index) => lineItemOf(item, orderId, index)),
  };
}

function identityFieldsOf(order: LegacyOrderRow): Omit<LegacyOrder, 'orderId' | 'totalCents' | 'lineItems'> {
  return {
    profileId: String(order.profileId),
    campaignId: String(order.campaignId),
    customerName: String(order.customerName),
    customerPhone: order.customerPhone ?? null,
    customerAddress: order.customerAddress ?? null,
    orderDate: String(order.orderDate),
    paymentMethod: String(order.paymentMethod),
    notes: order.notes ?? null,
    status: order.status ?? null,
  };
}

class WalkCounters {
  pages = 0;
  rows = 0;
  private closed = false;
  private readonly onProgress?: (progress: ReportProgress) => void;

  constructor(onProgress?: (progress: ReportProgress) => void) {
    this.onProgress = onProgress;
  }

  count(dataset: ReportDataset<unknown>): void {
    this.pages += dataset.pages;
    this.rows += dataset.rows.length;
    if (!this.closed) this.onProgress?.({ pages: this.pages, rows: this.rows, nextCursor: null });
  }

  close(): void {
    this.closed = true;
  }
}

export type LegacyAccessRecheck = (profileIds: readonly string[], signal?: AbortSignal) => Promise<ReadonlySet<string>>;

export class LegacyAccessRecheckMissingError extends Error {
  constructor(where: string) {
    super(`${where} cannot publish rows without re-reading access: pass 'revalidateAccess'.`);
    this.name = 'LegacyAccessRecheckMissingError';
  }
}

export class LegacyAccessRevokedError extends Error {
  readonly revokedProfileIds: readonly string[];
  readonly extensions = { code: 'FORBIDDEN' };

  constructor(revokedProfileIds: readonly string[]) {
    super(`Access to ${revokedProfileIds.join(', ')} changed while this report was loading; nothing was published.`);
    this.name = 'LegacyAccessRevokedError';
    this.revokedProfileIds = revokedProfileIds;
  }
}

export interface LegacyLoadOptions {
  limit?: number;
  signal?: AbortSignal;
  onProgress?: (progress: ReportProgress) => void;
  revalidateAccess: LegacyAccessRecheck;
}

function refuseCancelled(signal?: AbortSignal): void {
  if (signal?.aborted === true) throw new Error('The report was cancelled.');
}

async function requireStillReadable(
  profileIds: readonly string[],
  recheck: LegacyAccessRecheck | undefined,
  where: string,
  signal?: AbortSignal,
): Promise<void> {
  refuseCancelled(signal);
  if (profileIds.length === 0) return;
  if (recheck === undefined) throw new LegacyAccessRecheckMissingError(where);
  const stillReadable = await recheck(profileIds, signal);
  const revoked = profileIds.filter((profileId) => !stillReadable.has(profileId));
  if (revoked.length > 0) throw new LegacyAccessRevokedError(revoked);
}

export interface LegacyCampaignDataset {
  campaigns: LegacyCampaignRow[];
  inScope: LegacyCampaignRow[];
  source: { scouts: number; campaignRows: number; pages: number };
}

export async function loadLegacyCampaigns(
  scouts: readonly LegacyScout[],
  campaignFetcher: (profileId: string) => ReportPageFetcher<LegacyCampaignRow>,
  scope: LegacyUnitScope,
  options: LegacyLoadOptions,
): Promise<LegacyCampaignDataset> {
  const { limit, signal, onProgress, revalidateAccess } = options ?? ({} as Partial<LegacyLoadOptions>);
  const walks = new WalkCounters(onProgress);
  const datasets = await walkEvery(
    scouts,
    (scout) => walkCampaignsOf(scout, campaignFetcher, { limit, signal }, walks),
    walks,
    signal,
  );
  const campaigns = datasets.flatMap((dataset) => dataset.rows);
  const inScope = campaigns.filter((campaign) => campaignMatchesScope(campaign, scope));
  await requireStillReadable(uniqueProfileIds(scouts), revalidateAccess, 'The Campaign load', signal);
  return {
    campaigns,
    inScope,
    source: { scouts: scouts.length, campaignRows: campaigns.length, pages: walks.pages },
  };
}

function uniqueProfileIds(rows: readonly { profileId: string }[]): string[] {
  return [...new Set(rows.map((row) => row.profileId))];
}

async function walkEvery<T, K>(
  items: readonly K[],
  walk: (item: K) => Promise<ReportDataset<T>>,
  walks: WalkCounters,
  signal?: AbortSignal,
): Promise<ReportDataset<T>[]> {
  try {
    return await mapBounded(items, async (item) => [await walk(item)], {
      concurrency: REPORT_FOLLOWUP_CONCURRENCY,
      signal,
    });
  } finally {
    walks.close();
  }
}

async function walkCampaignsOf(
  scout: LegacyScout,
  campaignFetcher: (profileId: string) => ReportPageFetcher<LegacyCampaignRow>,
  options: Pick<LegacyLoadOptions, 'limit' | 'signal'>,
  walks: WalkCounters,
): Promise<ReportDataset<LegacyCampaignRow>> {
  const dataset = await loadReportDataset(campaignFetcher(scout.profileId), {
    limit: options.limit,
    signal: options.signal,
    identity: (row) => row.campaignId,
  });
  walks.count(dataset);
  return dataset;
}

export interface LegacyOrderDataset {
  orders: LegacyOrder[];
  source: { campaigns: number; orderRows: number; pages: number };
}

export async function loadLegacyOrders(
  campaigns: readonly { campaignId: string; profileId: string }[],
  orderFetcher: (campaignId: string) => ReportPageFetcher<LegacyOrderRow>,
  options: LegacyLoadOptions,
): Promise<LegacyOrderDataset> {
  const { limit, signal, onProgress, revalidateAccess } = options ?? ({} as Partial<LegacyLoadOptions>);
  const campaignIds = [...new Set(campaigns.map((campaign) => campaign.campaignId))];
  const walks = new WalkCounters(onProgress);
  const datasets = await walkEvery(
    campaignIds,
    (campaignId) => walkOrdersOf(campaignId, orderFetcher, { limit, signal }, walks),
    walks,
    signal,
  );
  const orders = datasets.flatMap((dataset) => dataset.rows.map(normalizeLegacyOrder));
  await requireStillReadable(uniqueProfileIds(campaigns), revalidateAccess, 'The Order load', signal);
  return { orders, source: { campaigns: campaignIds.length, orderRows: orders.length, pages: walks.pages } };
}

async function walkOrdersOf(
  campaignId: string,
  orderFetcher: (campaignId: string) => ReportPageFetcher<LegacyOrderRow>,
  options: Pick<LegacyLoadOptions, 'limit' | 'signal'>,
  walks: WalkCounters,
): Promise<ReportDataset<LegacyOrderRow>> {
  const dataset = await loadReportDataset(orderFetcher(campaignId), {
    limit: options.limit,
    signal: options.signal,
    identity: (row) => String(row.orderId),
  });
  walks.count(dataset);
  return dataset;
}

export function legacyCampaignFetcher(
  client: ApolloClient,
  profileId: string,
  signal?: AbortSignal,
): ReportPageFetcher<LegacyCampaignRow> {
  const read: LegacyConnectionRead = {
    client,
    query: LIST_CAMPAIGNS_BY_PROFILE,
    rootField: 'listCampaignsByProfile',
    rowsField: 'campaigns',
    variables: { profileId },
    signal,
  };
  return legacyConnectionFetcher<LegacyCampaignRow>(read);
}

export function legacyOrderFetcher(
  client: ApolloClient,
  campaignId: string,
  signal?: AbortSignal,
): ReportPageFetcher<LegacyOrderRow> {
  const read: LegacyConnectionRead = {
    client,
    query: LIST_ORDERS_BY_CAMPAIGN,
    rootField: 'listOrdersByCampaign',
    rowsField: 'orders',
    variables: { campaignId },
    signal,
  };
  return legacyConnectionFetcher<LegacyOrderRow>(read);
}
