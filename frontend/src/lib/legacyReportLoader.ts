/**
 * Complete legacy Campaign and Order loading (delivery checklist §8.1.2,
 * BROWSER_REPORTING_ARCHITECTURE §5 and §8 Phase 2).
 *
 * The legacy report is assembled from three reads, in this order: which scouts
 * the caller can read (`legacyScoutDiscovery`), every Campaign of each of those
 * scouts (`listCampaignsByProfile`), and every Order of each of those campaigns
 * (`listOrdersByCampaign`). Nothing else is available, and that is the point —
 * there is no read that answers a unit's orders at once, which is why the server
 * resolver this replaces walks the same path with the same fan-out.
 *
 * So completeness is the load's whole duty. A Campaign page or Order page that
 * stops early, points back at a cursor already read, or answers a row that cannot
 * be a row (no id, no line items, a total that is not a number) ends the load with
 * a named failure. A report published from a prefix of the rows would print totals
 * that look plausible, and nothing downstream could tell: the rows that are missing
 * are exactly the ones that would have changed the figures. That is why an
 * incomplete page fails visibly rather than shortening the report.
 *
 * Scope is matched the way the server matches it: on the campaign's own unit
 * identity and catalog key (`unitType#unitNumber#city#state#campaignName#campaignYear`
 * plus `catalogId`), because that is the key the campaign item carries in the
 * `unitCampaignKey-index` the resolver queries. A campaign with no unit fields has
 * no such key at all and can never be in a unit report.
 *
 * Money is carried as integer cents from the moment an Order is read. The legacy
 * schema answers dollars as a Float, and summing those as floats is how a report
 * ends up $0.01 off the audit trail it is meant to reconcile against.
 */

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

/** The unit and season one legacy report covers — the arguments `getUnitReport` takes. */
export interface LegacyUnitScope {
  unitType: string;
  unitNumber: number;
  city: string;
  state: string;
  campaignName: string;
  campaignYear: number;
  catalogId: string;
}

/** A Campaign as `listCampaignsByProfile` answers it, with the fields the report uses. */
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

/** A customer address, kept whole because the legacy Order Details prints it. */
export interface LegacyAddress {
  street?: string | null;
  city?: string | null;
  state?: string | null;
  zipCode?: string | null;
}

/** A line item as the Order answers it, with the product snapshot the report prints. */
export interface LegacyLineItemRow {
  productId?: string | null;
  productName?: string | null;
  quantity?: number | null;
  pricePerUnit?: number | null;
  subtotal?: number | null;
}

/** An Order as `listOrdersByCampaign` answers it. */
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

/** An Order the load accepted: every field the reports need, money in integer cents. */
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

/** One accepted line item: the product snapshot as the Order carried it. */
export interface LegacyLine {
  productId: string;
  productName: string;
  quantity: number;
  pricePerUnitCents: number;
  subtotalCents: number;
}

/** An Order page that cannot be a row of a report, in the words that name the hole. */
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

/**
 * The unit/campaign key a campaign would carry in the `unitCampaignKey-index`,
 * built exactly as `create_campaign_fn.js` builds it and `getUnitReport` queries
 * it: `unitType#unitNumber#city#state#campaignName#campaignYear`.
 *
 * A campaign missing any unit field has no key — the write path only sets the
 * attribute when the unit fields are present — so it returns null and the campaign
 * is not in any unit report.
 */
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

/**
 * Whether one campaign belongs to the report's scope.
 *
 * Key equality plus `catalogId` equality, which is the resolver's
 * `unitCampaignKey` query with its `catalogId` filter — and deliberately no
 * `isActive` term. The index holds every campaign of the unit and the resolver
 * does not filter on `isActive`, so dropping an inactive campaign in the browser
 * would quietly report a different unit than the endpoint does today. The
 * active-campaign rule belongs to which scopes the operator is offered, which
 * `selectableLegacyScopes` handles.
 */
export function campaignMatchesScope(campaign: LegacyCampaignRow, scope: LegacyUnitScope): boolean {
  const key = unitCampaignKeyOf(campaign);
  return key !== null && key === unitCampaignKeyOf(scope) && campaign.catalogId === scope.catalogId;
}

/** Whether a campaign is active, the filter the report's scope picker applies today. */
function isActive(campaign: LegacyCampaignRow): boolean {
  return campaign.isActive === true;
}

/** One scope a caller may pick, with the campaign display metadata that labels it. */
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

/**
 * The scopes the loaded campaigns offer, restricted to active campaigns.
 *
 * The current page lists only active shared campaigns, and a scope is offered by
 * an active campaign of the unit. Grouping is by the unit/campaign key plus
 * catalog, so N scouts in one unit and season offer one scope, not N.
 */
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

/** The first option for a scope, from the campaign that offered it. */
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

/**
 * A keyed number accumulator over product names.
 *
 * The keys come from order data, and a product named `constructor` or `toString`
 * is a perfectly ordinary name in a catalog. A plain `{}` would read the inherited
 * property instead of `undefined` for those, and a quantity would turn into a
 * function or `NaN`; a null-prototype object keys them like any other name.
 */
export function keyedTotals(productNames: readonly string[]): Record<string, number> {
  const totals = Object.create(null) as Record<string, number>;
  for (const name of productNames) totals[name] = 0;
  return totals;
}

/** Whether a value is there at all: an empty string is as absent as a null. */
export function hasValue(value: unknown): boolean {
  return value !== null && value !== undefined && value !== '';
}

/** Dollars as the legacy schema answers them, in whole cents. */
export function toCents(value: number): number {
  return Math.round(value * 100);
}

/** The cents of an optional money field, or the failure that says the row has none. */
function centsOf(value: number | null | undefined, where: string, field: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new LegacyIncompleteRowError(where, field);
  }
  return toCents(value);
}

/** The string fields an Order must carry to be a row of a report at all. */
const ORDER_TEXT_FIELDS = ['orderId', 'profileId', 'campaignId', 'customerName', 'orderDate', 'paymentMethod'] as const;

/** The first required Order field that is missing, or null when the row is whole. */
function missingOrderField(order: LegacyOrderRow): string | null {
  for (const field of ORDER_TEXT_FIELDS) {
    if (typeof order[field] !== 'string' || order[field] === '') return field;
  }
  return null;
}

/** One line item, its product snapshot kept exactly as the Order recorded it. */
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

/** A text field a line item must carry, or the failure that names the hole. */
function requiredText(value: string | null | undefined, where: string, field: string): string {
  if (typeof value !== 'string' || value === '') throw new LegacyIncompleteRowError(where, field);
  return value;
}

/** A number a line item must carry, or the failure that names the hole. */
function requiredNumber(value: number | null | undefined, where: string, field: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) throw new LegacyIncompleteRowError(where, field);
  return value;
}

/**
 * One Order, checked and normalized.
 *
 * The check is not pedantry: every field refused here is one of the fields the
 * Unit Summary, Seller Report, or Order Details prints, so a row missing it would
 * appear in the report as a blank cell and an unexplained difference from the
 * legacy output rather than as a load that failed.
 */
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

/** The who-and-when fields of an Order, kept whole for the reports that print them. */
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

/**
 * What the parallel walks have finished so far, reported as one load.
 *
 * Each walk counts its own pages from one, so forwarding a walk's progress
 * directly would restart the counter for every scout and every campaign. The
 * load reports after a walk finishes, with the totals across the walks: coarse
 * (one report per scout, one per campaign) but always cumulative, which is what a
 * progress line needs to be worth reading.
 *
 * It closes when the load settles. A lane that rejects settles the load while its
 * siblings keep walking, and a sibling finishing afterwards would hand a progress
 * callback to a caller that already saw the failure — which puts a screen back
 * into `loading` under its own error, or stamps a cancelled load's totals over a
 * newer load's. The late walk's rows still land in the result; only the callback
 * is refused.
 */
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

  /** Stop reporting: the load has settled, and a later walk has nothing to say to it. */
  close(): void {
    this.closed = true;
  }
}

/**
 * Re-reading who the caller may still see, at the point a load would publish rows.
 *
 * A page boundary cannot answer this question. The Campaign and Order resolvers
 * answer `{ items: [], nextToken: null }` when their access check fails
 * (`query_campaigns_fn.js:47-50`, `query_orders_by_campaign_fn.js:6-18`), and a
 * DynamoDB `Query` that stopped exactly at the page limit answers the same shape
 * when it comes back for the rest of a partition that has none — so an empty
 * continuation page is equally a revoked read and the ordinary end of a dataset
 * whose row count is a multiple of the page size. What the load can do is ask the
 * only question that distinguishes them: after the rows are walked and before they
 * are handed to an assembly, is this profile still one the caller can read?
 *
 * The page passes one built from its own discovery reads, so the recheck travels the
 * same authorized path the load started on:
 * `revalidateAccess: async (profileIds, signal) => new Set((await discoverLegacyScouts(legacyDiscoveryReads(client), { signal })).scouts.map((scout) => scout.profileId))`.
 */
export type LegacyAccessRecheck = (profileIds: readonly string[], signal?: AbortSignal) => Promise<ReadonlySet<string>>;

/**
 * A load that reached its publish point without saying how to re-read access.
 *
 * The type makes omitting `revalidateAccess` a compile error, so this is the shape a
 * caller outside the type system meets instead of a `TypeError` on an undefined
 * option: a named failure that says what is missing and refuses the rows.
 */
export class LegacyAccessRecheckMissingError extends Error {
  constructor(where: string) {
    super(`${where} cannot publish rows without re-reading access: pass 'revalidateAccess'.`);
    this.name = 'LegacyAccessRecheckMissingError';
  }
}

/**
 * A profile stopped being readable while the report was loading.
 *
 * The rows it contributed are already in hand, and publishing them would report a
 * unit's sales from a prefix and print a revoked seller's customer names. The load
 * fails instead, naming the profiles that went away.
 */
export class LegacyAccessRevokedError extends Error {
  readonly revokedProfileIds: readonly string[];
  /** The same code the AppSync resolvers answer a failed access check with. */
  readonly extensions = { code: 'FORBIDDEN' };

  constructor(revokedProfileIds: readonly string[]) {
    super(`Access to ${revokedProfileIds.join(', ')} changed while this report was loading; nothing was published.`);
    this.name = 'LegacyAccessRevokedError';
    this.revokedProfileIds = revokedProfileIds;
  }
}

/** Options every legacy load shares. */
export interface LegacyLoadOptions {
  limit?: number;
  signal?: AbortSignal;
  onProgress?: (progress: ReportProgress) => void;
  /**
   * The re-read of readable profiles that this load is required to perform.
   *
   * Required rather than optional on purpose: it is the only revocation guard a
   * legacy load has, since an empty connection is equally a refusal and the end of a
   * page-size multiple. A load that could forget it would silently report a unit
   * minus the scouts that went unreadable mid-walk, which is the failure mode the
   * card's post-revocation criterion exists to prevent.
   */
  revalidateAccess: LegacyAccessRecheck;
}

/**
 * Fail the load if any read this load attempted belongs to a profile that is no
 * longer readable.
 *
 * The set is every read attempted, never the owners of the rows that came back: a
 * revoked Scout answers an empty connection, so it contributes no rows, and a set
 * built from rows would be silent about exactly the revocation it is meant to catch.
 * A cancelled load does not start a read it will not use.
 */
/** A load that was cancelled does not start a read it has no use for. */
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

/** What the Campaign load walked, and what it kept. */
export interface LegacyCampaignDataset {
  campaigns: LegacyCampaignRow[];
  /** In scope for the report, which is what the assemblers read. */
  inScope: LegacyCampaignRow[];
  source: { scouts: number; campaignRows: number; pages: number };
}

/**
 * Every Campaign page of every scout the caller can read.
 *
 * The reads are per scout because that is the only path to the rows, and a scout
 * whose read fails ends the load: a report missing that scout's campaign is a
 * smaller unit than the one the caller asked about, reported as if it were the
 * whole thing.
 */
export async function loadLegacyCampaigns(
  scouts: readonly LegacyScout[],
  campaignFetcher: (profileId: string) => ReportPageFetcher<LegacyCampaignRow>,
  scope: LegacyUnitScope,
  options: LegacyLoadOptions,
): Promise<LegacyCampaignDataset> {
  // The options object is required by the type; unwrapping it here is what lets a
  // caller outside the type system meet the named failure below rather than a
  // TypeError on an undefined option.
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
  // Every Scout whose Campaign read was attempted, including the ones that answered
  // nothing and the ones whose campaigns are out of scope for this report.
  await requireStillReadable(uniqueProfileIds(scouts), revalidateAccess, 'The Campaign load', signal);
  return {
    campaigns,
    inScope,
    source: { scouts: scouts.length, campaignRows: campaigns.length, pages: walks.pages },
  };
}

/** The distinct owners of these reads, in first-seen order. */
function uniqueProfileIds(rows: readonly { profileId: string }[]): string[] {
  return [...new Set(rows.map((row) => row.profileId))];
}

/**
 * Every item's walk, in bounded lanes, with the counters closed once the load
 * settles — see `WalkCounters.close`.
 */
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

/** One scout's Campaign walk, counted into the load's cumulative progress. */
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

/** What the Order load walked. */
export interface LegacyOrderDataset {
  orders: LegacyOrder[];
  source: { campaigns: number; orderRows: number; pages: number };
}

/**
 * Every Order page of every campaign in scope, normalized to cents.
 *
 * Campaign ids are taken in the order they were read, so the assembled report is
 * stable across runs; an identical campaign id read twice (which the Campaign
 * loader's identity check already refuses) would count its orders twice here.
 */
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
  // Every owner whose Orders were asked for, not the owners of the Orders that
  // arrived: a revoked owner answers an empty connection.
  await requireStillReadable(uniqueProfileIds(campaigns), revalidateAccess, 'The Order load', signal);
  return { orders, source: { campaigns: campaignIds.length, orderRows: orders.length, pages: walks.pages } };
}

/** One campaign's Order walk, counted into the load's cumulative progress. */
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

/** The shipped documents behind one scout's Campaign read. */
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

/** The shipped documents behind one campaign's Order read. */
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
