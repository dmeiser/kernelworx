import { type SharedCampaignAccessRecheck, type SharedCampaignLoadOptions } from './sharedCampaignReportLoader';
import { describe, expect, it } from 'vitest';
import {
  assembleSharedCampaignUnitSummary,
  averageSalesPerSeller,
  grandProductTotals,
  sharedCampaignDollars,
  sharedCampaignProductNames,
  sharedCampaignScopeLabel,
  sharedCampaignTopSellers,
  sellerItemCount,
  sellerProductTotals,
  sellerShareOfTotal,
  type SharedCampaignAssemblyInput,
  type SharedCampaignUnitSummary,
} from './sharedCampaignUnitSummary';
import { campaignMatchesScope, loadSharedCampaignOrders, normalizeSharedCampaignOrder, type SharedCampaignOrder } from './sharedCampaignReportLoader';
import { foldSharedCampaignScouts, type SharedCampaignScout } from './sharedCampaignScoutDiscovery';
import { scriptedPages } from '../../tests/reportFixtures/legacyPages';
import {
  legacyAnswer,
  legacyCampaignsByProfile,
  legacyEmptyAnswer,
  legacyOrdersByCampaign,
  legacyProfileRows,
  legacyScope,
  legacyShareRows,
  type LegacyAnswer,
} from '../../tests/reportFixtures/legacyDatasets';

const scouts = foldSharedCampaignScouts(legacyProfileRows, legacyShareRows).scouts;
const allCampaigns = Object.values(legacyCampaignsByProfile).flat();
const inScopeCampaigns = allCampaigns.filter((campaign) => campaignMatchesScope(campaign, legacyScope));

const scopedOrders = inScopeCampaigns
  .flatMap((campaign) => (legacyOrdersByCampaign[campaign.campaignId] ?? [[]]).flat())
  .map(normalizeSharedCampaignOrder);

const grantAll: SharedCampaignAccessRecheck = async (profileIds) => new Set(profileIds);
const opts = (over: Partial<SharedCampaignLoadOptions> = {}): SharedCampaignLoadOptions => ({ revalidateAccess: grantAll, ...over });

async function assembleFixture(): Promise<SharedCampaignUnitSummary> {
  const orders = await loadSharedCampaignOrders(
    inScopeCampaigns,
    (campaignId) => scriptedPages(legacyOrdersByCampaign[campaignId] ?? [[]]).fetch,
    opts(),
  );
  return assembleSharedCampaignUnitSummary({
    scope: legacyScope,
    scouts,
    campaigns: inScopeCampaigns,
    orders: orders.orders,
    source: { scouts: scouts.length, campaigns: inScopeCampaigns.length, orders: orders.source.orderRows },
  });
}

function asAnswer(summary: SharedCampaignUnitSummary): LegacyAnswer {
  return {
    unitType: summary.unitType,
    unitNumber: summary.unitNumber,
    campaignName: summary.campaignName,
    campaignYear: summary.campaignYear,
    sellers: summary.sellers.map((seller) => ({
      profileId: seller.profileId,
      sellerName: seller.sellerName,
      totalSales: sharedCampaignDollars(seller.totalSalesCents),
      orderCount: seller.orderCount,
      orders: seller.orders.map((order) => ({
        orderId: order.orderId,
        customerName: order.customerName,
        orderDate: order.orderDate,
        totalAmount: sharedCampaignDollars(order.totalCents),
        lineItems: order.lineItems.map((line) => ({
          productId: line.productId,
          productName: line.productName,
          quantity: line.quantity,
          pricePerUnit: sharedCampaignDollars(line.pricePerUnitCents),
          subtotal: sharedCampaignDollars(line.subtotalCents),
        })),
      })),
    })),
    totalSales: sharedCampaignDollars(summary.totalSalesCents),
    totalOrders: summary.totalOrders,
  };
}

describe('the fixture report, against the endpoint answer', () => {
  it('answers the same sellers, in the same order, with the same totals', async () => {
    const summary = await assembleFixture();
    expect(asAnswer(summary)).toEqual(legacyAnswer);
  });

  it('groups the campaign, seller, order, and product rows the summary reads', async () => {
    const summary = await assembleFixture();
    expect(summary.totalItems).toBe(11);
    expect(sharedCampaignProductNames(summary)).toEqual(['Café Caramel', 'Caramel', 'Kettle Corn', 'Sampler Mix']);
    expect(grandProductTotals(summary, sharedCampaignProductNames(summary))).toEqual({
      totals: { 'Café Caramel': 1, Caramel: 1, 'Kettle Corn': 6, 'Sampler Mix': 3 },
      totalItems: 11,
    });
  });

  it('carries the unit and campaign display metadata the page titles itself with', async () => {
    const summary = await assembleFixture();
    expect(sharedCampaignScopeLabel(summary)).toBe('Pack 42 - Popcorn Sale 2025');
    expect(summary.source).toEqual({ scouts: 5, campaigns: 5, orders: 6 });
  });
});

describe('the empty states', () => {
  it('a unit with no campaign in scope answers the empty report, scope metadata and all', () => {
    const empty = assembleSharedCampaignUnitSummary({ scope: legacyScope, scouts, campaigns: [], orders: [] });
    expect(asAnswer(empty)).toEqual(legacyEmptyAnswer);
    expect(empty.totalItems).toBe(0);
  });

  it('a scout with a scoped campaign and no orders is not a seller row', () => {
    const noOrders: SharedCampaignOrder[] = [];
    const empty = assembleSharedCampaignUnitSummary({
      scope: legacyScope,
      scouts,
      campaigns: inScopeCampaigns,
      orders: noOrders,
    });
    expect(empty.sellers).toEqual([]);
    expect(empty.totalOrders).toBe(0);
  });

  it('a scout the caller cannot read contributes nothing, even if a row named them', () => {
    const unreadable: SharedCampaignScout[] = scouts.map((scout) => ({ ...scout, canRead: false }));
    const empty = assembleSharedCampaignUnitSummary({
      scope: legacyScope,
      scouts: unreadable,
      campaigns: inScopeCampaigns,
      orders: scopedOrders,
    });
    expect(empty.sellers).toEqual([]);
    expect(empty.totalSalesCents).toBe(0);
  });

  it('a campaign of a scout that is not in the report contributes no rows, revoked or cross-tenant', () => {
    const smuggled = normalizeSharedCampaignOrder({
      orderId: 'ORDER#faye-1',
      profileId: 'PROFILE#faye',
      campaignId: 'CAMPAIGN#faye-fall',
      customerName: 'Zed Holt',
      orderDate: '2025-09-04T10:00:00Z',
      paymentMethod: 'CASH',
      totalAmount: 72.0,
      lineItems: [
        { productId: 'PRODUCT#caramel', productName: 'Caramel', quantity: 4, pricePerUnit: 18.0, subtotal: 72.0 },
      ],
    });
    const summary = assembleSharedCampaignUnitSummary({
      scope: legacyScope,
      scouts,
      campaigns: [...inScopeCampaigns, { campaignId: 'CAMPAIGN#faye-fall', profileId: 'PROFILE#faye' }],
      orders: [...scopedOrders, smuggled],
    });
    expect(summary.sellers.map((seller) => seller.profileId)).not.toContain('PROFILE#faye');
    expect(summary.sellers.flatMap((seller) => seller.orders.map((order) => order.orderId))).not.toContain(
      'ORDER#faye-1',
    );
    expect(summary.totalSalesCents).toBe(13700);
  });
});

describe('the summary figures the page prints', () => {
  it('ranks the top sellers and caps the list', async () => {
    const summary = await assembleFixture();
    expect(sharedCampaignTopSellers(summary, 2).map((seller) => seller.sellerName)).toEqual(['Ada Owned', 'Beth Reader']);
    expect(sharedCampaignTopSellers(summary).map((seller) => seller.profileId)).toHaveLength(5);
  });

  it('counts items per seller and products per seller, with a zero for what they did not sell', async () => {
    const summary = await assembleFixture();
    const ada = summary.sellers[0];
    expect(sellerItemCount(ada)).toBe(5);
    expect(sellerProductTotals(ada, sharedCampaignProductNames(summary))).toEqual({
      totals: { 'Café Caramel': 0, Caramel: 1, 'Kettle Corn': 2, 'Sampler Mix': 2 },
      totalItems: 5,
    });
  });

  it('totals a narrower column list, counting what it leaves out into the row', async () => {
    const summary = await assembleFixture();
    const ada = summary.sellers[0];
    expect(sellerProductTotals(ada, ['Kettle Corn'])).toEqual({
      totals: { 'Kettle Corn': 2, Caramel: 1, 'Sampler Mix': 2 },
      totalItems: 5,
    });
  });

  it('shares, averages, and the empty unit that has neither', async () => {
    const summary = await assembleFixture();
    expect(sellerShareOfTotal(summary.sellers[0], summary)).toBeCloseTo(48.2, 1);
    expect(averageSalesPerSeller(summary)).toBeCloseTo(27.4, 1);
    const empty = assembleSharedCampaignUnitSummary({ scope: legacyScope, scouts, campaigns: [], orders: [] });
    expect(sellerShareOfTotal(summary.sellers[0], empty)).toBe(0);
    expect(averageSalesPerSeller(empty)).toBe(0);
  });

  it('settles a sales tie on the profile ID, so the same report twice reads the same', () => {
    const tieInput: SharedCampaignAssemblyInput = {
      scope: legacyScope,
      scouts: [
        {
          profileId: 'PROFILE#zoe',
          ownerAccountId: 'ACCOUNT#caller',
          sellerName: 'Zoe Zed',
          unitType: null,
          unitNumber: null,
          isOwner: true,
          permissions: ['READ', 'WRITE'],
          canRead: true,
        },
        {
          profileId: 'PROFILE#amy',
          ownerAccountId: 'ACCOUNT#caller',
          sellerName: 'Amy Abel',
          unitType: null,
          unitNumber: null,
          isOwner: true,
          permissions: ['READ', 'WRITE'],
          canRead: true,
        },
      ],
      campaigns: [
        { campaignId: 'CAMPAIGN#zoe', profileId: 'PROFILE#zoe' },
        { campaignId: 'CAMPAIGN#amy', profileId: 'PROFILE#amy' },
      ],
      orders: [
        normalizeSharedCampaignOrder({
          orderId: 'ORDER#zoe',
          profileId: 'PROFILE#zoe',
          campaignId: 'CAMPAIGN#zoe',
          customerName: 'Cust One',
          orderDate: '2025-09-04T10:00:00Z',
          paymentMethod: 'CASH',
          totalAmount: 10.0,
          lineItems: [{ productId: 'P', productName: 'Kettle Corn', quantity: 1, pricePerUnit: 10.0, subtotal: 10.0 }],
        }),
        normalizeSharedCampaignOrder({
          orderId: 'ORDER#amy',
          profileId: 'PROFILE#amy',
          campaignId: 'CAMPAIGN#amy',
          customerName: 'Cust Two',
          orderDate: '2025-09-04T10:00:00Z',
          paymentMethod: 'CASH',
          totalAmount: 10.0,
          lineItems: [{ productId: 'P', productName: 'Kettle Corn', quantity: 1, pricePerUnit: 10.0, subtotal: 10.0 }],
        }),
      ],
    };
    expect(assembleSharedCampaignUnitSummary(tieInput).sellers.map((seller) => seller.profileId)).toEqual([
      'PROFILE#amy',
      'PROFILE#zoe',
    ]);
  });

  it('totals a catalog product named like an inherited property as a product', async () => {
    const summary = await assembleFixture();
    const withKeys = sharedCampaignProductNames(summary).concat(['constructor']);
    const ada = summary.sellers[0];
    const totals = sellerProductTotals(ada, withKeys);
    expect(totals.totals.constructor).toBe(0);
    expect(totals.totalItems).toBe(5);
    const grand = grandProductTotals(summary, withKeys);
    expect(grand.totals.constructor).toBe(0);
    expect(grand.totalItems).toBe(11);
  });

  it('keeps a seller whose only sale is zero, because the endpoint keeps a row with orders', () => {
    const zeroInput: SharedCampaignAssemblyInput = {
      scope: legacyScope,
      scouts: [
        {
          profileId: 'PROFILE#ada',
          ownerAccountId: 'ACCOUNT#caller',
          sellerName: '',
          unitType: null,
          unitNumber: null,
          isOwner: true,
          permissions: ['READ', 'WRITE'],
          canRead: true,
        },
      ],
      campaigns: [{ campaignId: 'CAMPAIGN#ada-fall', profileId: 'PROFILE#ada' }],
      orders: [
        normalizeSharedCampaignOrder({
          orderId: 'ORDER#zero',
          profileId: 'PROFILE#ada',
          campaignId: 'CAMPAIGN#ada-fall',
          customerName: 'Gift Order',
          orderDate: '2025-09-04T10:00:00Z',
          paymentMethod: 'OTHER',
          totalAmount: 0,
          lineItems: [{ productId: 'P', productName: 'Kettle Corn', quantity: 0, pricePerUnit: 0, subtotal: 0 }],
        }),
      ],
    };
    const summary = assembleSharedCampaignUnitSummary(zeroInput);
    expect(summary.sellers).toHaveLength(1);
    expect(summary.sellers[0].sellerName).toBe('');
    expect(summary.totalSalesCents).toBe(0);
  });

  it('groups orders by profile in a single pass instead of scanning all orders per scout', () => {
    const scoutCount = 20;
    const ordersPerScout = 5;
    const manyScouts: SharedCampaignScout[] = Array.from({ length: scoutCount }, (_, i) => ({
      profileId: `PROFILE#scout-${i}`,
      ownerAccountId: 'ACCOUNT#caller',
      sellerName: `Scout ${i}`,
      unitType: null,
      unitNumber: null,
      isOwner: true,
      permissions: ['READ', 'WRITE'],
      canRead: true,
    }));
    const manyCampaigns = manyScouts.map((scout) => ({
      campaignId: `CAMPAIGN#${scout.profileId}`,
      profileId: scout.profileId,
    }));

    let campaignIdReads = 0;
    const manyOrders: SharedCampaignOrder[] = manyCampaigns.flatMap((campaign, s) =>
      Array.from({ length: ordersPerScout }, (_, o) => {
        const order = normalizeSharedCampaignOrder({
          orderId: `ORDER#${s}-${o}`,
          profileId: campaign.profileId,
          campaignId: campaign.campaignId,
          customerName: `Customer ${s}-${o}`,
          orderDate: '2025-09-04T10:00:00Z',
          paymentMethod: 'CASH',
          totalAmount: 10.0,
          lineItems: [{ productId: 'P', productName: 'Kettle Corn', quantity: 1, pricePerUnit: 10.0, subtotal: 10.0 }],
        });
        const actualCampaignId = order.campaignId;
        Object.defineProperty(order, 'campaignId', {
          enumerable: true,
          get() {
            campaignIdReads += 1;
            return actualCampaignId;
          },
        });
        return order;
      }),
    );

    const summary = assembleSharedCampaignUnitSummary({
      scope: legacyScope,
      scouts: manyScouts,
      campaigns: manyCampaigns,
      orders: manyOrders,
    });

    expect(summary.sellers).toHaveLength(scoutCount);
    expect(summary.totalOrders).toBe(scoutCount * ordersPerScout);
    expect(summary.totalSalesCents).toBe(scoutCount * ordersPerScout * 1000);
    expect(campaignIdReads).toBe(manyOrders.length);
  });

  it('keeps prototype-like profile IDs isolated when grouping orders', () => {
    const protoIds = ['constructor', '__proto__', 'toString'];
    const protoScouts: SharedCampaignScout[] = protoIds.map((id) => ({
      profileId: id,
      ownerAccountId: 'ACCOUNT#caller',
      sellerName: `Scout ${id}`,
      unitType: null,
      unitNumber: null,
      isOwner: true,
      permissions: ['READ', 'WRITE'],
      canRead: true,
    }));
    const protoCampaigns = protoIds.map((id) => ({ campaignId: `CAMPAIGN#${id}`, profileId: id }));
    const protoOrders = protoIds.map((id, i) =>
      normalizeSharedCampaignOrder({
        orderId: `ORDER#${i}`,
        profileId: id,
        campaignId: `CAMPAIGN#${id}`,
        customerName: `Customer ${i}`,
        orderDate: '2025-09-04T10:00:00Z',
        paymentMethod: 'CASH',
        totalAmount: i + 1,
        lineItems: [{ productId: 'P', productName: 'Kettle Corn', quantity: 1, pricePerUnit: i + 1, subtotal: i + 1 }],
      }),
    );

    const summary = assembleSharedCampaignUnitSummary({
      scope: legacyScope,
      scouts: protoScouts,
      campaigns: protoCampaigns,
      orders: protoOrders,
    });

    expect(summary.sellers.map((s) => s.profileId)).toEqual(['toString', '__proto__', 'constructor']);
    expect(summary.totalOrders).toBe(3);
    expect(summary.totalSalesCents).toBe(600);
  });

  it('gives duplicate scout entries distinct order arrays so mutating one cannot affect the other', () => {
    const scout: SharedCampaignScout = {
      profileId: 'PROFILE#dup',
      ownerAccountId: 'ACCOUNT#caller',
      sellerName: 'Dup Scout',
      unitType: null,
      unitNumber: null,
      isOwner: true,
      permissions: ['READ', 'WRITE'],
      canRead: true,
    };
    const order = normalizeSharedCampaignOrder({
      orderId: 'ORDER#dup-1',
      profileId: 'PROFILE#dup',
      campaignId: 'CAMPAIGN#dup',
      customerName: 'Customer',
      orderDate: '2025-09-04T10:00:00Z',
      paymentMethod: 'CASH',
      totalAmount: 10.0,
      lineItems: [{ productId: 'P', productName: 'Kettle Corn', quantity: 1, pricePerUnit: 10.0, subtotal: 10.0 }],
    });
    const summary = assembleSharedCampaignUnitSummary({
      scope: legacyScope,
      scouts: [scout, { ...scout, sellerName: 'Dup Scout Copy' }],
      campaigns: [{ campaignId: 'CAMPAIGN#dup', profileId: 'PROFILE#dup' }],
      orders: [order],
    });

    expect(summary.sellers).toHaveLength(2);
    expect(summary.sellers[0].orders).not.toBe(summary.sellers[1].orders);
    summary.sellers[0].orders.pop();
    expect(summary.sellers[1].orders).toHaveLength(1);
  });
});
