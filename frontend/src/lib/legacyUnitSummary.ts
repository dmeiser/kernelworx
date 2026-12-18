/**
 * Legacy Unit Summary assembly (delivery checklist §8.2.1).
 *
 * This is the browser half of `getUnitReport`. The endpoint is the oracle: it
 * answers one summary per seller in the unit, each seller's orders, the unit's
 * total sales and order count, and it orders the sellers by sales. Everything the
 * Unit Summary screen shows today is derived from that answer, so reproducing the
 * answer — counts, totals, ordering, and the empty states — is what lets the
 * screen keep its current figures after the endpoint goes away.
 *
 * The rules it has to match, read off the resolver:
 *
 * - A seller is a profile the caller can read that has a campaign in the report's
 *   unit/season/catalog scope, and the seller contributes only when it has an
 *   order or a non-zero sale. A scout with a campaign and no orders is not a row.
 * - A seller's orders are the orders of *that seller's* campaigns in scope. Orders
 *   are attributed through the campaign, which is how the resolver groups them;
 *   an order that names a different profile than the campaign that owns it is
 *   reported under the campaign, exactly as the resolver reports it.
 * - Totals are exact. Money arrives as dollars, is carried as integer cents, and
 *   is converted back to dollars once, at the end.
 * - Sellers are ordered by sales, highest first. The resolver's tie order is the
 *   order its parallel profile reads happened to finish in, which no browser run
 *   can reproduce, so ties here break on the profile ID: a report has to be the
 *   same report twice in a row for a parity check to mean anything.
 * - An empty report is a report. No scouts, no campaign in scope, or a unit whose
 *   sellers the caller cannot read all answer the way the endpoint answers: the
 *   scope's display metadata with zero sellers, zero sales, zero orders.
 */

import { keyedTotals, type LegacyOrder, type LegacyUnitScope } from './legacyReportLoader';
import type { LegacyScout } from './legacyScoutDiscovery';

/** One seller's summary, in the shape the report has always had. */
export interface LegacySellerSummary {
  profileId: string;
  sellerName: string;
  totalSalesCents: number;
  orderCount: number;
  orders: LegacyOrder[];
}

/** The assembled unit report, in the shape `getUnitReport` answers. */
export interface LegacyUnitSummary {
  unitType: string;
  unitNumber: number;
  campaignName: string;
  campaignYear: number;
  sellers: LegacySellerSummary[];
  totalSalesCents: number;
  totalOrders: number;
  totalItems: number;
  /** What the load read, carried through so the screen can name its sources. */
  source: { scouts: number; campaigns: number; orders: number };
}

/** What went into one summary: the scoped campaigns and the orders under them. */
export interface LegacyAssemblyInput {
  scope: LegacyUnitScope;
  scouts: readonly LegacyScout[];
  campaigns: readonly { campaignId: string; profileId: string }[];
  orders: readonly LegacyOrder[];
  source?: LegacyUnitSummary['source'];
}

/** The seller rows for one summary, in report order. */
function sellersOf(input: LegacyAssemblyInput): LegacySellerSummary[] {
  const profileOfCampaign = new Map(input.campaigns.map((campaign) => [campaign.campaignId, campaign.profileId]));
  const inScopeProfiles = new Set(profileOfCampaign.values());
  const sellers = input.scouts
    .filter((scout) => scout.canRead && inScopeProfiles.has(scout.profileId))
    .map((scout) => sellerOf(scout, input.orders, profileOfCampaign));
  return sellers.filter(hasSales).sort(bySalesThenProfile);
}

/** One seller's row: their orders are the orders of the campaigns that belong to them. */
function sellerOf(
  scout: LegacyScout,
  orders: readonly LegacyOrder[],
  profileOfCampaign: ReadonlyMap<string, string>,
): LegacySellerSummary {
  const mine = orders.filter((order) => profileOfCampaign.get(order.campaignId) === scout.profileId);
  return {
    profileId: scout.profileId,
    // Both discovery reads type the name non-null (`String!`), and the share loader
    // skips a profile without one, so the browser is never handed an absent name —
    // only a name, which may be empty. The endpoint keeps an empty name as empty
    // (`profile.get("sellerName", "Unknown")` defaults an absent attribute), so the
    // report row carries it unchanged.
    sellerName: scout.sellerName,
    totalSalesCents: mine.reduce((sum, order) => sum + order.totalCents, 0),
    orderCount: mine.length,
    orders: mine,
  };
}

/** A seller with no orders and no sales is not a row, as in the endpoint. */
function hasSales(seller: LegacySellerSummary): boolean {
  return seller.orderCount > 0 || seller.totalSalesCents > 0;
}

/** Sales descending; the profile ID settles a tie so the report repeats. */
function bySalesThenProfile(a: LegacySellerSummary, b: LegacySellerSummary): number {
  return b.totalSalesCents - a.totalSalesCents || a.profileId.localeCompare(b.profileId);
}

/**
 * Assemble the unit summary from what the load read.
 *
 * Nothing here filters by access: the scouts arriving already carry what the
 * server's READ check granted, and a profile the caller cannot read has no
 * campaign in `campaigns` either, because its Campaign and Order reads were never
 * authorized. Both halves of that are asserted in the loader and discovery tests.
 */
export function assembleLegacyUnitSummary(input: LegacyAssemblyInput): LegacyUnitSummary {
  const sellers = sellersOf(input);
  const orders = sellers.reduce((sum, seller) => sum + seller.orderCount, 0);
  return {
    unitType: input.scope.unitType,
    unitNumber: input.scope.unitNumber,
    campaignName: input.scope.campaignName,
    campaignYear: input.scope.campaignYear,
    sellers,
    totalSalesCents: sellers.reduce((sum, seller) => sum + seller.totalSalesCents, 0),
    totalOrders: orders,
    totalItems: sellers.reduce((sum, seller) => sum + sellerItemCount(seller), 0),
    source: input.source ?? { scouts: 0, campaigns: 0, orders: 0 },
  };
}

/** How many items one seller sold, which the Unit Summary prints per row. */
export function sellerItemCount(seller: LegacySellerSummary): number {
  return seller.orders.reduce((sum, order) => sum + order.lineItems.reduce((each, line) => each + line.quantity, 0), 0);
}

/** The product names across the whole report, sorted, which is the column order of both sheets. */
export function legacyProductNames(summary: LegacyUnitSummary): string[] {
  const names = new Set<string>();
  for (const seller of summary.sellers) {
    for (const order of seller.orders) {
      for (const line of order.lineItems) names.add(line.productName);
    }
  }
  return [...names].sort();
}

/** The sellers ranked by sales, capped at the count the summary shows. */
export function legacyTopSellers(summary: LegacyUnitSummary, limit = 5): LegacySellerSummary[] {
  return summary.sellers.slice(0, limit);
}

/** Per-product quantities for one seller, with a zero for every product they did not sell. */
export function sellerProductTotals(
  seller: LegacySellerSummary,
  productNames: readonly string[],
): { totals: Record<string, number>; totalItems: number } {
  return productTotalsOfOrders(seller.orders, productNames);
}

/** The report-wide per-product quantities, the totals row of the Seller Report. */
export function grandProductTotals(
  summary: LegacyUnitSummary,
  productNames: readonly string[],
): { totals: Record<string, number>; totalItems: number } {
  return productTotalsOfOrders(summary.sellers.flatMap((seller) => seller.orders), productNames);
}

/** Per-product quantities over a set of orders, with a zero for every listed product. */
function productTotalsOfOrders(
  orders: readonly LegacyOrder[],
  productNames: readonly string[],
): { totals: Record<string, number>; totalItems: number } {
  const totals = keyedTotals(productNames);
  let totalItems = 0;
  for (const order of orders) {
    for (const line of order.lineItems) {
      totals[line.productName] = (totals[line.productName] ?? 0) + line.quantity;
      totalItems += line.quantity;
    }
  }
  return { totals, totalItems };
}

/** Integer cents back to the dollars the legacy schema and the legacy sheets carry. */
export function legacyDollars(cents: number): number {
  return cents / 100;
}

/** One seller's share of the unit's sales, for the summary's percent column. */
export function sellerShareOfTotal(seller: LegacySellerSummary, summary: LegacyUnitSummary): number {
  if (summary.totalSalesCents <= 0) return 0;
  return (seller.totalSalesCents / summary.totalSalesCents) * 100;
}

/** The average sale per seller, in dollars, as the summary's stat tile shows it. */
export function averageSalesPerSeller(summary: LegacyUnitSummary): number {
  if (summary.sellers.length === 0) return 0;
  return legacyDollars(summary.totalSalesCents) / summary.sellers.length;
}

/** The report's own title line, built from its scope the way the endpoint's fields read. */
export function legacyScopeLabel(summary: LegacyUnitSummary): string {
  return `${summary.unitType} ${summary.unitNumber} - ${summary.campaignName} ${summary.campaignYear}`;
}
