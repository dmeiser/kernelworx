import { keyedTotals, type LegacyOrder, type LegacyUnitScope } from './legacyReportLoader';
import type { LegacyScout } from './legacyScoutDiscovery';

export interface LegacySellerSummary {
  profileId: string;
  sellerName: string;
  totalSalesCents: number;
  orderCount: number;
  orders: LegacyOrder[];
}

export interface LegacyUnitSummary {
  unitType: string;
  unitNumber: number;
  campaignName: string;
  campaignYear: number;
  sellers: LegacySellerSummary[];
  totalSalesCents: number;
  totalOrders: number;
  totalItems: number;
  source: { scouts: number; campaigns: number; orders: number };
}

export interface LegacyAssemblyInput {
  scope: LegacyUnitScope;
  scouts: readonly LegacyScout[];
  campaigns: readonly { campaignId: string; profileId: string }[];
  orders: readonly LegacyOrder[];
  source?: LegacyUnitSummary['source'];
}

function groupOrdersByProfile(
  orders: readonly LegacyOrder[],
  profileOfCampaign: ReadonlyMap<string, string>,
): Map<string, LegacyOrder[]> {
  const ordersByProfile = new Map<string, LegacyOrder[]>();
  for (const order of orders) {
    const profileId = profileOfCampaign.get(order.campaignId);
    if (profileId === undefined) continue;
    const bucket = ordersByProfile.get(profileId);
    if (bucket) {
      bucket.push(order);
    } else {
      ordersByProfile.set(profileId, [order]);
    }
  }
  return ordersByProfile;
}

function sellersOf(input: LegacyAssemblyInput): LegacySellerSummary[] {
  const profileOfCampaign = new Map(input.campaigns.map((campaign) => [campaign.campaignId, campaign.profileId]));
  const inScopeProfiles = new Set(profileOfCampaign.values());
  const ordersByProfile = groupOrdersByProfile(input.orders, profileOfCampaign);
  const sellers = input.scouts
    .filter((scout) => scout.canRead && inScopeProfiles.has(scout.profileId))
    .map((scout) => sellerOf(scout, ordersByProfile.get(scout.profileId) ?? []));
  return sellers.filter(hasSales).sort(bySalesThenProfile);
}

function sellerOf(scout: LegacyScout, mine: readonly LegacyOrder[]): LegacySellerSummary {
  const orders = [...mine];
  return {
    profileId: scout.profileId,
    sellerName: scout.sellerName,
    totalSalesCents: orders.reduce((sum, order) => sum + order.totalCents, 0),
    orderCount: orders.length,
    orders,
  };
}

function hasSales(seller: LegacySellerSummary): boolean {
  return seller.orderCount > 0 || seller.totalSalesCents > 0;
}

function bySalesThenProfile(a: LegacySellerSummary, b: LegacySellerSummary): number {
  return b.totalSalesCents - a.totalSalesCents || a.profileId.localeCompare(b.profileId);
}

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

export function sellerItemCount(seller: LegacySellerSummary): number {
  return seller.orders.reduce((sum, order) => sum + order.lineItems.reduce((each, line) => each + line.quantity, 0), 0);
}

export function legacyProductNames(summary: LegacyUnitSummary): string[] {
  const names = new Set<string>();
  for (const seller of summary.sellers) {
    for (const order of seller.orders) {
      for (const line of order.lineItems) names.add(line.productName);
    }
  }
  return [...names].sort();
}

export function legacyTopSellers(summary: LegacyUnitSummary, limit = 5): LegacySellerSummary[] {
  return summary.sellers.slice(0, limit);
}

export function sellerProductTotals(
  seller: LegacySellerSummary,
  productNames: readonly string[],
): { totals: Record<string, number>; totalItems: number } {
  return productTotalsOfOrders(seller.orders, productNames);
}

export function grandProductTotals(
  summary: LegacyUnitSummary,
  productNames: readonly string[],
): { totals: Record<string, number>; totalItems: number } {
  return productTotalsOfOrders(
    summary.sellers.flatMap((seller) => seller.orders),
    productNames,
  );
}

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

export function legacyDollars(cents: number): number {
  return cents / 100;
}

export function sellerShareOfTotal(seller: LegacySellerSummary, summary: LegacyUnitSummary): number {
  if (summary.totalSalesCents <= 0) return 0;
  return (seller.totalSalesCents / summary.totalSalesCents) * 100;
}

export function averageSalesPerSeller(summary: LegacyUnitSummary): number {
  if (summary.sellers.length === 0) return 0;
  return legacyDollars(summary.totalSalesCents) / summary.sellers.length;
}

export function legacyScopeLabel(summary: LegacyUnitSummary): string {
  return `${summary.unitType} ${summary.unitNumber} - ${summary.campaignName} ${summary.campaignYear}`;
}
