import { keyedTotals, type SharedCampaignOrder, type SharedCampaignUnitScope } from './sharedCampaignReportLoader';
import type { SharedCampaignScout } from './sharedCampaignScoutDiscovery';

export interface SharedCampaignSellerSummary {
  profileId: string;
  sellerName: string;
  totalSalesCents: number;
  orderCount: number;
  orders: SharedCampaignOrder[];
}

export interface SharedCampaignUnitSummary {
  unitType: string;
  unitNumber: number;
  campaignName: string;
  campaignYear: number;
  sellers: SharedCampaignSellerSummary[];
  totalSalesCents: number;
  totalOrders: number;
  totalItems: number;
  source: { scouts: number; campaigns: number; orders: number };
}

export interface SharedCampaignAssemblyInput {
  scope: SharedCampaignUnitScope;
  scouts: readonly SharedCampaignScout[];
  campaigns: readonly { campaignId: string; profileId: string }[];
  orders: readonly SharedCampaignOrder[];
  source?: SharedCampaignUnitSummary['source'];
}

function groupOrdersByProfile(
  orders: readonly SharedCampaignOrder[],
  profileOfCampaign: ReadonlyMap<string, string>,
): Map<string, SharedCampaignOrder[]> {
  const ordersByProfile = new Map<string, SharedCampaignOrder[]>();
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

function sellersOf(input: SharedCampaignAssemblyInput): SharedCampaignSellerSummary[] {
  const profileOfCampaign = new Map(input.campaigns.map((campaign) => [campaign.campaignId, campaign.profileId]));
  const inScopeProfiles = new Set(profileOfCampaign.values());
  const ordersByProfile = groupOrdersByProfile(input.orders, profileOfCampaign);
  const sellers = input.scouts
    .filter((scout) => scout.canRead && inScopeProfiles.has(scout.profileId))
    .map((scout) => sellerOf(scout, ordersByProfile.get(scout.profileId) ?? []));
  return sellers.filter(hasSales).sort(bySalesThenProfile);
}

function sellerOf(scout: SharedCampaignScout, mine: readonly SharedCampaignOrder[]): SharedCampaignSellerSummary {
  const orders = [...mine];
  return {
    profileId: scout.profileId,
    sellerName: scout.sellerName,
    totalSalesCents: orders.reduce((sum, order) => sum + order.totalCents, 0),
    orderCount: orders.length,
    orders,
  };
}

function hasSales(seller: SharedCampaignSellerSummary): boolean {
  return seller.orderCount > 0 || seller.totalSalesCents > 0;
}

function bySalesThenProfile(a: SharedCampaignSellerSummary, b: SharedCampaignSellerSummary): number {
  return b.totalSalesCents - a.totalSalesCents || a.profileId.localeCompare(b.profileId);
}

export function assembleSharedCampaignUnitSummary(input: SharedCampaignAssemblyInput): SharedCampaignUnitSummary {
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

export function sellerItemCount(seller: SharedCampaignSellerSummary): number {
  return seller.orders.reduce((sum, order) => sum + order.lineItems.reduce((each, line) => each + line.quantity, 0), 0);
}

export function sharedCampaignProductNames(summary: SharedCampaignUnitSummary): string[] {
  const names = new Set<string>();
  for (const seller of summary.sellers) {
    for (const order of seller.orders) {
      for (const line of order.lineItems) names.add(line.productName);
    }
  }
  return [...names].sort();
}

export function sharedCampaignTopSellers(summary: SharedCampaignUnitSummary, limit = 5): SharedCampaignSellerSummary[] {
  return summary.sellers.slice(0, limit);
}

export function sellerProductTotals(
  seller: SharedCampaignSellerSummary,
  productNames: readonly string[],
): { totals: Record<string, number>; totalItems: number } {
  return productTotalsOfOrders(seller.orders, productNames);
}

export function grandProductTotals(
  summary: SharedCampaignUnitSummary,
  productNames: readonly string[],
): { totals: Record<string, number>; totalItems: number } {
  return productTotalsOfOrders(
    summary.sellers.flatMap((seller) => seller.orders),
    productNames,
  );
}

function productTotalsOfOrders(
  orders: readonly SharedCampaignOrder[],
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

export function sharedCampaignDollars(cents: number): number {
  return cents / 100;
}

export function sellerShareOfTotal(seller: SharedCampaignSellerSummary, summary: SharedCampaignUnitSummary): number {
  if (summary.totalSalesCents <= 0) return 0;
  return (seller.totalSalesCents / summary.totalSalesCents) * 100;
}

export function averageSalesPerSeller(summary: SharedCampaignUnitSummary): number {
  if (summary.sellers.length === 0) return 0;
  return sharedCampaignDollars(summary.totalSalesCents) / summary.sellers.length;
}

export function sharedCampaignScopeLabel(summary: SharedCampaignUnitSummary): string {
  return `${summary.unitType} ${summary.unitNumber} - ${summary.campaignName} ${summary.campaignYear}`;
}
