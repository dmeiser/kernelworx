import { describe, expect, it } from 'vitest';
import {
  buildIndividualCampaignOrderReport,
  buildInventoryAndCouncilReport,
  buildScoutCampaignReport,
  buildSellerReport,
  buildShowAndSellReport,
  buildUnitShowAndSellSummaryReport,
  buildWeOweReport,
} from './reportBuilders';
import { formatCents } from './reportExport';
import type {
  ReportEvent,
  ReportOrder,
  ReportOrderLineItem,
  ReportProduct,
  ScoutCampaignDataset,
  ShowAndSellDataset,
  UnitCampaignDataset,
  UnitCampaignOrderLine,
} from '../types/reports';

function orderLineItem(overrides: Partial<ReportOrderLineItem> = {}): ReportOrderLineItem {
  return {
    lineItemId: 'li-1',
    productId: 'p1',
    productName: 'Caramel Corn',
    quantity: 2,
    pricePerUnitCents: 1000,
    subtotalCents: 2000,
    fulfilledQuantity: 0,
    ...overrides,
  };
}

function makeOrder(overrides: Partial<ReportOrder> = {}): ReportOrder {
  return {
    orderId: 'o1',
    customerName: 'Alice Buyer',
    customerPhone: '3035550101',
    customerAddress: { street: '1 Main St', city: 'Denver', state: 'CO', zipCode: '80200' },
    lineItems: [orderLineItem()],
    totalAmountCents: 2000,
    ...overrides,
  };
}

function makeProduct(productId: string, productName: string, extra: Partial<ReportProduct> = {}): ReportProduct {
  return { productId, productName, priceCents: 1000, ...extra };
}

function makeEvent(id: string, locationName: string, status = 'ENDED'): ReportEvent {
  return {
    showAndSellId: id,
    locationName,
    startAt: '2026-07-15T15:00:00Z',
    endAt: '2026-07-15T19:00:00Z',
    status,
    version: 4,
  };
}

function makeUnitDataset(overrides: Partial<UnitCampaignDataset> = {}): UnitCampaignDataset {
  return {
    unit: {
      unitId: 'UNIT#1',
      displayName: 'Denver Pack 149',
      councilNeedBasis: 'PHYSICAL_STOCK',
      timezone: 'America/Denver',
    },
    unitCampaign: { unitCampaignId: 'UC#1', unitId: 'UNIT#1', campaignName: 'Fall 2026', campaignYear: 2026 },
    products: [makeProduct('p1', 'Caramel Corn'), makeProduct('p2', 'Butter Popcorn')],
    members: [
      { profileId: 'pr-a', sellerName: 'Avery', status: 'ACTIVE' },
      { profileId: 'pr-r', sellerName: 'Remy Removed', status: 'REMOVED' },
    ],
    balances: [],
    custody: [],
    events: [makeEvent('EVENT#1', 'Main Market'), makeEvent('EVENT#2', 'Farmers Booth', 'FINALIZED')],
    allocations: [],
    signups: [],
    sales: [],
    weOwe: [],
    finalizations: [],
    creditSummaries: [],
    movements: [],
    ...overrides,
  };
}

function makeUcOrder(overrides: Partial<UnitCampaignOrderLine> = {}): UnitCampaignOrderLine {
  return {
    orderId: 'uo1',
    campaignId: 'CAMP#1',
    profileId: 'pr-a',
    sellerName: 'Avery',
    orderDate: '2026-07-01T12:00:00Z',
    orderSortKey: '2026-07-01T12:00:00Z#uo1',
    status: 'CONFIRMED',
    paymentMethod: 'Cash',
    totalAmountCents: 5000,
    lineItems: [orderLineItem({ productId: 'p1', quantity: 5, fulfilledQuantity: 2, subtotalCents: 5000 })],
    fulfillments: [],
    ...overrides,
  };
}

describe('buildIndividualCampaignOrderReport', () => {
  it('pivots sorted products and formats integer-cent totals and phone numbers', () => {
    const orders = [
      makeOrder({
        orderId: 'o1',
        lineItems: [
          orderLineItem({ productName: 'Zesty Corn', quantity: 2, subtotalCents: 2000 }),
          orderLineItem({ productId: 'p2', productName: 'Almond Corn', quantity: 1, pricePerUnitCents: 500 }),
        ],
        totalAmountCents: undefined,
        totalAmount: 25,
      }),
      makeOrder({
        orderId: 'o2',
        customerName: 'No Phone',
        customerPhone: undefined,
        customerAddress: undefined,
        lineItems: [orderLineItem({ productName: 'Zesty Corn', quantity: 0 })],
        totalAmountCents: undefined,
        totalAmount: undefined,
      }),
      makeOrder({
        orderId: 'o3',
        customerName: 'No Phone',
        customerPhone: undefined,
        customerAddress: { city: 'Boulder' },
        lineItems: [],
      }),
    ];
    const table = buildIndividualCampaignOrderReport(orders, 'CAMP#9');
    expect(table.headers).toEqual(['Name', 'Phone', 'Address', 'Almond Corn', 'Zesty Corn', 'Total']);
    expect(table.rows[0]).toEqual(['Alice Buyer', '(303) 555-0101', '1 Main St, Denver CO 80200', 1, 2, '$25.00']);
    expect(table.rows[1]).toEqual(['No Phone', '', '', '', '', '$0.00']);
    expect(table.rows[2]).toEqual(['No Phone', '', 'Boulder', '', '', '$20.00']);
    expect(table.fileName).toBe('campaign-CAMP#9');
    expect(buildIndividualCampaignOrderReport([], 'empty').rows).toEqual([]);
  });
});

describe('buildShowAndSellReport', () => {
  it('builds snapshot summary and reconciled tables with integer-cent footers', () => {
    const dataset: ShowAndSellDataset = {
      mode: 'snapshot',
      finalizationVersion: 2,
      unit: { unitId: 'UNIT#1', displayName: 'Pack 149', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC#1', campaignName: 'Fall' },
      event: makeEvent('EVENT#1', 'Main Market', 'FINALIZED'),
      products: [makeProduct('p1', 'Caramel Corn')],
      members: [{ profileId: 'pr-1', sellerName: 'Morgan', status: 'ACTIVE' }],
      finalizations: [],
      selectedFinalization: {
        versionNumber: 2,
        status: 'APPROVED',
        wholePoolCents: 123456,
        cash: {
          calculatedExpectedCashCents: 120000,
          manualAdjustmentCents: 3456,
          adjustedExpectedCashCents: 123456,
          actualCashCents: 123000,
          discrepancyCents: -456,
        },
        credits: [
          { profileId: 'pr-1', amountCents: 60000, actualMinutes: 90 },
          { profileId: 'pr-2', sellerName: 'Explicit Name', amountCents: 63456, actualMinutes: 60 },
          { profileId: 'pr-3', amountCents: 0, actualMinutes: 0 },
        ],
        returnLines: [
          {
            productId: 'p1',
            productName: 'Caramel Corn',
            allocatedQty: 10,
            immediateSoldQty: 7,
            actualReturnQty: 2,
            varianceQty: -1,
          },
          { productId: 'p2', allocatedQty: 5, immediateSoldQty: 5, actualReturnQty: 0 },
          { productId: 'p3', allocatedQty: 2, immediateSoldQty: 5, actualReturnQty: 1 },
        ],
        saleSnapshots: [
          {
            saleId: 's1',
            saleAt: '2026-07-15T16:00:00Z',
            status: 'ACTIVE',
            buyerName: 'Buyer One',
            paymentMethodSnapshot: { displayName: 'Cash' },
            lineItems: [{ productId: 'p1', productNameSnapshot: 'Caramel Corn', immediateQty: 3, weOweQty: 0 }],
            totalCents: 3000,
          },
          {
            saleId: 's2',
            saleAt: '2026-07-15T17:00:00Z',
            status: 'ACTIVE',
            buyerName: '',
            paymentMethodSnapshot: { displayName: 'Other', otherDetails: 'Half Venmo' },
            lineItems: [
              { productId: 'p1', immediateQty: 2, weOweQty: 1, productName: 'Fallback Name' },
              { productId: 'p2', immediateQty: 0, weOweQty: 3, productNameSnapshot: 'We Owe Only' },
            ],
            totalCents: 2000,
          },
        ],
      },
      availableFinalizationVersions: [{ versionNumber: 2, status: 'APPROVED' }],
    };

    const { summary, tables } = buildShowAndSellReport(dataset);
    expect(summary.map((m) => m.label)).toEqual([
      'Event Status / Version',
      'Whole Pool',
      'Calculated Expected Cash',
      'Manual Adjustment',
      'Adjusted Expected Cash',
      'Actual Cash',
      'Discrepancy',
    ]);
    expect(summary[1].value).toBe('$1,234.56');
    expect(summary[5].value).toBe('$1,230.00');
    expect(summary[6].value).toBe('-$4.56');
    expect(summary[0].value).toBe('APPROVED / v2');

    expect(tables).toHaveLength(3);
    const [credits, returns, sales] = tables;
    expect(credits.title).toBe('Scout Credits');
    expect(credits.rows[0]).toEqual(['Morgan', 90, '$600.00']);
    expect(credits.rows[1]).toEqual(['Explicit Name', 60, '$634.56']);
    expect(credits.rows[2]).toEqual(['pr-3', 0, '$0.00']);
    expect(credits.footer).toEqual(['Total', 150, formatCents(123456)]);

    expect(returns.headers).toEqual([
      'Product',
      'Allocated Qty',
      'Immediate Sold Qty',
      'Actual Return Qty',
      'Variance',
    ]);
    expect(returns.rows[0]).toEqual(['Caramel Corn', 10, 7, 2, -1]);
    expect(returns.rows[1]).toEqual(['p2', 5, 5, 0, 0]);
    expect(returns.rows[2]).toEqual(['p3', 2, 5, 1, 1]);
    expect(returns.footer).toEqual(['Total', 17, 17, 3, 0]);

    expect(sales.rows[0]).toEqual(['2026-07-15T16:00:00Z', 'Buyer One', 'Cash', '3x Caramel Corn', '$30.00']);
    expect(sales.rows[1]).toEqual([
      '2026-07-15T17:00:00Z',
      '-',
      'Other (Half Venmo)',
      '2x + 1 We Owe Fallback Name, 3x (We Owe) We Owe Only',
      '$20.00',
    ]);
    expect(sales.footer).toEqual(['Total', '', '', '2', '$50.00']);
  });

  it('handles snapshot cash defaults and missing collections', () => {
    const dataset: ShowAndSellDataset = {
      mode: 'snapshot',
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC#1' },
      event: makeEvent('EVENT#9', 'Bare Booth'),
      products: [],
      members: [],
      selectedFinalization: {
        versionNumber: 1,
        status: 'APPROVED',
        wholePoolCents: 5000,
      },
      availableFinalizationVersions: [1],
    };
    const { summary, tables } = buildShowAndSellReport(dataset);
    expect(summary[2].value).toBe('$50.00');
    expect(summary[4].value).toBe('$50.00');
    expect(summary[5].value).toBe('$0.00');
    expect(summary[6].value).toBe('-$50.00');
    expect(tables.every((t) => t.rows.length === 0)).toBe(true);
  });

  it('builds live report from sales, signups, allocations, and falls back when no finalization exists', () => {
    const base: ShowAndSellDataset = {
      mode: 'live',
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'AFTER_ASSIGNMENTS' },
      unitCampaign: { unitCampaignId: 'UC#1' },
      event: makeEvent('EVENT#1', 'Live Booth', 'ACTIVE'),
      products: [makeProduct('p1', 'Caramel')],
      members: [],
      signups: [
        { showAndSellId: 'EVENT#1', profileId: 'pr-s1', sellerName: 'Scout One', status: 'ACTIVE', actualMinutes: 45 },
        {
          showAndSellId: 'EVENT#1',
          profileId: 'pr-s1',
          sellerName: 'Scout One Slot 2',
          status: 'ACTIVE',
          actualMinutes: 25,
        },
        { showAndSellId: 'EVENT#1', status: 'ACTIVE', actualMinutes: 30 },
        {
          showAndSellId: 'EVENT#1',
          profileId: 'pr-s2',
          sellerName: 'Cancelled',
          status: 'CANCELLED',
          actualMinutes: 10,
        },
      ],
      allocations: [
        {
          showAndSellId: 'EVENT#1',
          productId: 'p1',
          productName: 'Caramel',
          status: 'OPEN',
          allocatedQty: 20,
          remainingQty: 8,
          soldQty: 12,
        },
        { showAndSellId: 'EVENT#OTHER', productId: 'p9', status: 'OPEN', allocatedQty: 5, remainingQty: 5 },
      ],
      sales: [
        {
          saleId: 's1',
          showAndSellId: 'EVENT#1',
          saleAt: '2026-07-15T16:00:00Z',
          status: 'ACTIVE',
          lineItems: [
            { productId: 'p1', immediateQty: 12 },
            { productId: 'p-sold-only', immediateQty: 3 },
          ],
          totalCents: 7500,
          paymentMethodSnapshot: { methodCode: 'builtin:cash' },
        },
        {
          saleId: 's2',
          showAndSellId: 'EVENT#1',
          saleAt: '2026-07-15T16:05:00Z',
          status: 'VOIDED',
          lineItems: [],
          totalCents: 9999,
        },
      ],
      availableFinalizationVersions: [],
    };

    const live = buildShowAndSellReport(base);
    expect(live.summary[1].value).toBe('$75.00');
    expect(live.summary[6].value).toBe('-$75.00');
    expect(live.tables[0].rows).toHaveLength(2);
    expect(live.tables[0].rows[0]).toEqual(['Scout One', 70, '$0.00']);
    expect(live.tables[1].rows).toHaveLength(2);
    expect(live.tables[1].rows[0]).toEqual(['Caramel', 20, 12, 8, 0]);
    expect(live.tables[1].rows[1]).toEqual(['p-sold-only', 0, 3, 0, 0]);
    expect(live.tables[2].rows).toHaveLength(1);
    expect(live.tables[2].footer).toEqual(['Total', '', '', '1', '$75.00']);

    const withFin = buildShowAndSellReport({
      ...base,
      event: { ...base.event, status: 'FINALIZED', version: undefined },
      finalizations: [
        {
          versionNumber: 1,
          status: 'APPROVED',
          wholePoolCents: 40000,
          cash: {
            calculatedExpectedCashCents: 39000,
            manualAdjustmentCents: 1000,
            adjustedExpectedCashCents: 40000,
            actualCashCents: 41000,
            discrepancyCents: 1000,
          },
          credits: [{ profileId: 'pr-f', amountCents: 40000, actualMinutes: 60 }],
          returnLines: [{ productId: 'p1', allocatedQty: 3, immediateSoldQty: 1, actualReturnQty: 2 }],
        },
      ],
    });
    expect(withFin.summary[1].value).toBe('$400.00');
    expect(withFin.summary[0].value).toBe('FINALIZED / v0');
    expect(withFin.tables[0].rows[0][0]).toBe('pr-f');
    expect(withFin.tables[1].rows).toHaveLength(1);

    const finNoCash = buildShowAndSellReport({
      ...base,
      allocations: undefined,
      signups: undefined,
      finalizations: [
        {
          versionNumber: 1,
          status: 'SUSPENDED',
          wholePoolCents: 1000,
          credits: [],
          returnLines: [],
        },
      ],
    });
    expect(finNoCash.summary[1].value).toBe('$75.00');
    expect(finNoCash.summary[6].value).toBe('-$75.00');
    expect(finNoCash.tables[1].rows).toEqual([
      ['Caramel', 0, 12, 0, 0],
      ['p-sold-only', 0, 3, 0, 0],
    ]);
  });

  it('computes pre-finalization expected cash from built-in Cash only and ignores non-approved finalizations', () => {
    const sale = (
      id: string,
      totalCents: number,
      snap?: { methodCode?: string; displayName?: string; otherDetails?: string | null },
      paymentMethod?: string,
      status = 'ACTIVE',
    ) => ({
      saleId: id,
      showAndSellId: 'EVENT#1',
      saleAt: '2026-07-15T16:00:00Z',
      status,
      lineItems: [],
      totalCents,
      paymentMethodSnapshot: snap,
      paymentMethod,
    });
    const base: ShowAndSellDataset = {
      mode: 'live',
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC#1' },
      event: makeEvent('EVENT#1', 'Cash Booth', 'ACTIVE'),
      products: [makeProduct('p1', 'Caramel'), makeProduct('p2', 'Butter')],
      members: [],
      sales: [
        sale('c1', 10000, { methodCode: 'builtin:cash', displayName: 'Renamed Cash' }),
        sale('c2', 2500, undefined, 'Cash'),
        sale('c3', 1500, { displayName: 'Cash' }),
        sale('v1', 9900, { methodCode: 'builtin:cash' }, undefined, 'VOIDED'),
        sale('k1', 4000, { methodCode: 'builtin:check', displayName: 'Cash' }),
        sale('o1', 3000, { displayName: 'Other', otherDetails: 'Venmo' }),
        sale('w1', 2000, undefined, 'Venmo'),
      ],
      allocations: [
        { showAndSellId: 'EVENT#1', productId: 'p1', status: 'OPEN', allocatedQty: 10, remainingQty: 99, soldQty: 99 },
        { showAndSellId: 'EVENT#1', productId: 'p2', status: 'OPEN', allocatedQty: 6, remainingQty: 6 },
      ],
      finalizations: [
        {
          versionNumber: 3,
          status: 'SUSPENDED',
          wholePoolCents: 777777,
          cash: {
            calculatedExpectedCashCents: 777777,
            manualAdjustmentCents: 0,
            adjustedExpectedCashCents: 777777,
            actualCashCents: 777777,
            discrepancyCents: 0,
          },
          credits: [{ profileId: 'fin-credit', amountCents: 777777, actualMinutes: 10 }],
          returnLines: [
            { productId: 'p1', productName: 'Prior Caramel', allocatedQty: 8, immediateSoldQty: 0, actualReturnQty: 5 },
            {
              productId: 'p3',
              productName: undefined,
              allocatedQty: 4,
              immediateSoldQty: 1,
              actualReturnQty: undefined as unknown as number,
            },
          ],
        },
      ],
      availableFinalizationVersions: [],
    };

    const { summary, tables } = buildShowAndSellReport(base);
    expect(summary[1].value).toBe('$230.00');
    expect(summary[2].value).toBe('$140.00');
    expect(summary[3].value).toBe('$0.00');
    expect(summary[4].value).toBe('$140.00');
    expect(summary[5].value).toBe('$0.00');
    expect(summary[6].value).toBe('-$140.00');
    expect(tables[0].rows.every((r) => r[0] !== 'fin-credit')).toBe(true);
    expect(tables[1].rows).toEqual([
      ['Prior Caramel', 10, 0, 5, -5],
      ['Butter', 6, 0, 6, 0],
      ['p3', 4, 0, 4, 0],
    ]);

    const reopened = buildShowAndSellReport({
      ...base,
      event: { ...base.event, status: 'REOPENED' },
      sales: [
        sale('s-a', 5000, { methodCode: 'builtin:cash' }),
        sale('s-b', 3000, { methodCode: 'builtin:cash' }),
        sale('s-void', 1000, { methodCode: 'builtin:cash' }, undefined, 'VOIDED'),
      ],
    });
    expect(reopened.summary[0].value).toBe('REOPENED / v4');
    expect(reopened.summary[1].value).toBe('$80.00');
    expect(reopened.summary[2].value).toBe('$80.00');
    expect(reopened.tables[1].rows[0]).toEqual(['Prior Caramel', 10, 0, 5, -5]);
  });

  it('treats snapshot mode without selectedFinalization as live fallback', () => {
    const { summary } = buildShowAndSellReport({
      mode: 'snapshot',
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC#1' },
      event: makeEvent('E1', 'Booth'),
      products: [],
      members: [],
      availableFinalizationVersions: [],
      sales: [{ saleId: 's1', saleAt: '2026-07-15T16:00:00Z', status: 'ACTIVE', lineItems: [], totalCents: 1200 }],
    });
    expect(summary[1].value).toBe('$12.00');
  });
});

describe('buildSellerReport', () => {
  it('joins active/removed/extra roster with door-to-door, custody, and approved credits', () => {
    const dataset = makeUnitDataset({
      custody: [
        { profileId: 'pr-a', productId: 'p1', withScoutQty: 4 },
        { profileId: 'pr-a', productId: 'p2', withScoutQty: 6 },
        { profileId: 'pr-r', productId: 'p1', withScoutQty: 3 },
      ],
      creditSummaries: [
        { profileId: 'pr-a', approvedAmountCents: 12000 },
        { profileId: 'pr-a', campaignId: 'other-camp', approvedAmountCents: 3000 },
        { profileId: 'pr-r', approvedAmountCents: 500 },
        { approvedAmountCents: 999 },
      ],
    });
    const orderLines = [
      makeUcOrder({ profileId: 'pr-a', lineItems: [orderLineItem({ quantity: 5, subtotalCents: 5000 })] }),
      makeUcOrder({
        orderId: 'uo2',
        profileId: 'pr-a',
        totalAmountCents: 3600,
        lineItems: [orderLineItem({ quantity: 3, pricePerUnitCents: 1200, subtotalCents: undefined })],
      }),
      makeUcOrder({ orderId: 'uo3', profileId: 'pr-x', sellerName: 'Extra Scout', totalAmountCents: 0, lineItems: [] }),
    ];
    const table = buildSellerReport(dataset, orderLines);
    expect(table.headers).toEqual([
      'Seller',
      'Status',
      'Door-to-Door Qty',
      'Door-to-Door Sales',
      'With Scouts',
      'Approved Show & Sell Credits',
      'Grand Total',
    ]);
    expect(table.rows.map((r) => r[0])).toEqual(['Avery', 'Extra Scout', 'Remy Removed']);
    expect(table.rows[0]).toEqual(['Avery', 'ACTIVE', 8, '$86.00', 10, '$150.00', '$236.00']);
    expect(table.rows[1]).toEqual(['Extra Scout', 'ACTIVE', 0, '$0.00', 0, '$0.00', '$0.00']);
    expect(table.rows[2]).toEqual(['Remy Removed', 'REMOVED', 0, '$0.00', 3, '$5.00', '$5.00']);
    expect(table.footer).toEqual([
      'Total (Door-to-Door + Approved Show & Sell Credits)',
      '',
      8,
      '$86.00',
      13,
      '$155.00',
      '$241.00',
    ]);
  });

  it('unions custody-only and credit-only seller ids and falls back to line cents when order total is missing', () => {
    const dataset = makeUnitDataset({
      members: [{ profileId: 'pr-member', sellerName: 'Member', status: 'ACTIVE' }],
      custody: [
        { profileId: 'pr-custody-only', productId: 'p1', withScoutQty: 2 },
        { profileId: 'pr-custody-only', productId: 'p2', withScoutQty: 1 },
      ],
      creditSummaries: [{ profileId: 'pr-cred-only', approvedAmountCents: 700 }],
    });
    const lineOnly = {
      ...makeUcOrder({ profileId: 'pr-member' }),
      totalAmountCents: undefined,
      lineItems: [
        orderLineItem({ quantity: 2, pricePerUnitCents: 250, subtotalCents: 600 }),
        orderLineItem({ quantity: 4, pricePerUnitCents: 250, subtotalCents: undefined }),
      ],
    } as unknown as UnitCampaignOrderLine;

    const table = buildSellerReport(dataset, [lineOnly]);
    expect(table.rows.map((r) => r[0]).sort()).toEqual(['Member', 'pr-cred-only', 'pr-custody-only']);
    const memberRow = table.rows.find((r) => r[0] === 'Member')!;
    expect(memberRow[3]).toBe('$16.00');
    expect(memberRow[6]).toBe('$16.00');
    const custodyRow = table.rows.find((r) => r[0] === 'pr-custody-only')!;
    expect(custodyRow[4]).toBe(3);
  });
});

describe('buildInventoryAndCouncilReport', () => {
  it('computes exact section 5.2 formulas and keeps both Council Need columns side-by-side', () => {
    const dataset = makeUnitDataset({
      unit: { unitId: 'UNIT#1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
      products: [
        makeProduct('p1', 'Caramel Corn'),
        makeProduct('p2', 'Butter Popcorn', { kernelPhysicalQty: 8, soldInPossessionQty: 2, councilOnOrderQty: 5 }),
      ],
      balances: [{ productId: 'p1', kernelPhysicalQty: 20, soldInPossessionQty: 4, councilOnOrderQty: 3 }],
      allocations: [
        { productId: 'p1', showAndSellId: 'E1', status: 'OPEN', allocatedQty: 18, remainingQty: 14 },
        { productId: 'p1', showAndSellId: 'E2', status: 'OPEN', allocatedQty: 6, remainingQty: 6 },
        { productId: 'p1', showAndSellId: 'E3', status: 'CLOSED', allocatedQty: 99, remainingQty: 99 },
      ],
      custody: [
        { profileId: 'pr-a', productId: 'p1', withScoutQty: 5 },
        { profileId: 'pr-r', productId: 'p1', withScoutQty: 2 },
      ],
      weOwe: [
        {
          weOweId: 'w1',
          showAndSellId: 'E1',
          productId: 'p1',
          buyerName: 'B1',
          originalQty: 10,
          fulfilledQty: 3,
          cancelledQty: 0,
          remainingQty: 7,
          reservedQty: 5,
          status: 'OPEN',
        },
        {
          weOweId: 'w2',
          showAndSellId: 'E1',
          productId: 'p1',
          buyerName: 'B2',
          originalQty: 4,
          fulfilledQty: 0,
          cancelledQty: 0,
          remainingQty: 4,
          reservedQty: 1,
          status: 'OPEN',
        },
        {
          weOweId: 'w3',
          showAndSellId: 'E1',
          productId: 'p1',
          buyerName: 'B3',
          originalQty: 50,
          fulfilledQty: 50,
          cancelledQty: 0,
          remainingQty: 0,
          reservedQty: 0,
          status: 'CLOSED',
        },
      ],
    });
    const orderLines = [
      makeUcOrder({ lineItems: [orderLineItem({ productId: 'p1', quantity: 9, fulfilledQuantity: 4 })] }),
      makeUcOrder({
        orderId: 'o2',
        lineItems: [
          orderLineItem({ productId: 'p1', quantity: 3, fulfilledQuantity: 3 }),
          orderLineItem({ productId: 'p2', quantity: 6 }),
          orderLineItem({ productId: undefined, quantity: 7, fulfilledQuantity: 0 }),
        ],
      }),
    ];

    const table = buildInventoryAndCouncilReport(dataset, orderLines);
    expect(table.headers).toContain('Council Need (Physical Stock)');
    expect(table.headers).toContain('Council Need (After Assignments)');
    expect(table.headers.indexOf('Council Need (After Assignments)')).toBe(
      table.headers.indexOf('Council Need (Physical Stock)') + 1,
    );
    expect(table.headers).toContain('With Scouts');
    expect(table.headers).toContain('Council On Order');
    expect(table.title).toContain('Council Need (Physical Stock)');

    // p1: sellable = 16, assignedOpen = 20 -> unassigned = 0, overage = 4; withScout = 7
    // unfulfilled orders = (9-4) + 0 + 6(p2 is separate) => 5 for p1; p1 open we-owe uncovered = (7-5)+(4-1)=5
    // actualDemand = 10, physicalNeed = max(0, 10-16)=0, afterNeed = max(0, 10-0)=10
    const r1 = table.rows[0] as number[];
    expect(r1).toEqual(['Caramel Corn', 20, 4, 16, 20, 0, 4, 7, 27, 5, 10, 0, 10, 3]);

    // p2 (no balance row, uses product fallback): sellable = 8 - 2 = 6, unassigned = 6, unfulfilled = 6
    // actualDemand = 6, physicalNeed = 0, afterNeed = 0
    const r2 = table.rows[1] as number[];
    expect(r2[0]).toBe('Butter Popcorn');
    expect(r2[1]).toBe(8);
    expect(r2[3]).toBe(6);
    expect(r2[5]).toBe(6);
    expect(r2[11]).toBe(0);
    expect(r2[12]).toBe(0);

    // footer sums reconcile column-by-column
    expect(table.footer).toHaveLength(table.headers.length);
    const footerNums = (table.footer as Array<number | string>).slice(1).map(Number);
    for (let col = 1; col < table.headers.length; col++) {
      const expectedSum = (table.rows as number[][]).reduce((acc, row) => acc + row[col], 0);
      expect(footerNums[col - 1]).toBe(expectedSum);
    }
  });

  it('covers product extras, uncoveredWeOwe floor, and AFTER_ASSIGNMENTS emphasis without hiding columns', () => {
    const dataset = makeUnitDataset({
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'AFTER_ASSIGNMENTS' },
      products: [],
      balances: [{ productId: 'p9', kernelPhysicalQty: 2, soldInPossessionQty: 1, councilOnOrderQty: 4 }],
      weOwe: [
        {
          weOweId: 'w-extra',
          showAndSellId: 'E-elsewhere',
          productId: 'p-extra',
          buyerName: 'X',
          originalQty: 30,
          fulfilledQty: 0,
          cancelledQty: 0,
          remainingQty: 30,
          reservedQty: 40,
          status: 'OPEN',
        },
      ],
      custody: [{ profileId: 'pr-1', productId: 'p-custody-only', withScoutQty: 3 }],
    });
    const table = buildInventoryAndCouncilReport(dataset, []);
    expect(table.title).toContain('Council Need (After Assignments)');
    expect(table.headers).toHaveLength(14);
    expect(table.rows.map((r) => r[0])).toEqual(['p-custody-only', 'p-extra', 'p9']);
    const extraRow = table.rows[1] as number[];
    // p-extra: sellable 0, unfulfilled 0, openWeOwe rem 30 res 40 -> uncovered = 0, demand 0, needs 0
    expect(extraRow[10]).toBe(0);
    expect(extraRow[11]).toBe(0);
    expect(extraRow[12]).toBe(0);
  });
});

describe('buildWeOweReport', () => {
  it('renders exact columns and total footer from integer cents with event and product lookups', () => {
    const dataset = makeUnitDataset({
      weOwe: [
        {
          weOweId: 'w1',
          showAndSellId: 'EVENT#1',
          productId: 'p1',
          buyerName: 'Charlie',
          buyerPhone: '3035550199',
          buyerEmail: 'c@example.com',
          productNameSnapshot: 'Caramel Snapshot',
          originalQty: 4,
          fulfilledQty: 1,
          cancelledQty: 0,
          remainingQty: 3,
          reservedQty: 2,
          uncoveredQty: 1,
          totalValueCents: 12345,
          status: 'OPEN',
        },
        {
          weOweId: 'w2',
          showAndSellId: 'EVENT#UNKNOWN',
          productId: 'p-unknown',
          buyerName: 'Dana',
          originalQty: 2,
          fulfilledQty: 0,
          cancelledQty: 0,
          remainingQty: 2,
          reservedQty: 3,
          unitPriceCentsSnapshot: 2500,
          status: 'OPEN',
          locationName: 'Override Location',
        },
      ],
    });
    const table = buildWeOweReport(dataset);
    expect(table.headers).toEqual([
      'Event',
      'Buyer',
      'Phone',
      'Email',
      'Product',
      'Original Qty',
      'Fulfilled Qty',
      'Cancelled Qty',
      'Remaining Qty',
      'Reserved Qty',
      'Uncovered Qty',
      'Status',
      'Total',
    ]);
    expect(table.rows[0]).toEqual([
      'Main Market',
      'Charlie',
      '(303) 555-0199',
      'c@example.com',
      'Caramel Snapshot',
      4,
      1,
      0,
      3,
      2,
      1,
      'OPEN',
      '$123.45',
    ]);
    expect(table.rows[1][0]).toBe('Override Location');
    expect(table.rows[1][4]).toBe('p-unknown');
    expect(table.rows[1][10]).toBe(0);
    expect(table.rows[1][12]).toBe('$50.00');
    expect(table.footer).toEqual(['Total', '', '', '', '', 6, 1, 0, 5, 5, 1, '', '$173.45']);

    const fallbackRows = buildWeOweReport(
      makeUnitDataset({
        weOwe: dataset.weOwe.map((w, i) => ({
          ...w,
          locationName: undefined,
          showAndSellId: i === 0 ? 'MISSING-EV' : w.showAndSellId,
        })),
      }),
    ).rows;
    expect(fallbackRows[0][0]).toBe('MISSING-EV');
  });

  it('subtracts cancelled quantities from uncached We Owe totals and floors at zero', () => {
    const dataset = makeUnitDataset({
      weOwe: [
        {
          weOweId: 'w-cancel',
          showAndSellId: 'EVENT#1',
          productId: 'p1',
          buyerName: 'Buyer',
          originalQty: 10,
          fulfilledQty: 2,
          cancelledQty: 4,
          remainingQty: 4,
          reservedQty: 0,
          unitPriceCentsSnapshot: 500,
          status: 'OPEN',
        },
        {
          weOweId: 'w-excess-cancelled',
          showAndSellId: 'EVENT#1',
          productId: 'p1',
          buyerName: 'Buyer2',
          originalQty: 2,
          fulfilledQty: 0,
          cancelledQty: 5,
          remainingQty: 0,
          reservedQty: 0,
          unitPriceCentsSnapshot: 500,
          status: 'CANCELLED',
        },
      ],
    });
    const table = buildWeOweReport(dataset);
    expect(table.rows[0]?.[12]).toBe('$30.00');
    expect(table.rows[1]?.[12]).toBe('$0.00');
    expect(table.footer?.[12]).toBe('$30.00');
  });
});

describe('buildScoutCampaignReport', () => {
  it('builds own orders, credits, custody, and shifts with zero admin or cash fields', () => {
    const scout: ScoutCampaignDataset = {
      campaign: { campaignId: 'CAMP#1', campaignName: 'Fall', sellerName: 'Scout Kid' },
      products: [makeProduct('p1', 'Caramel')],
      orders: [makeOrder()],
      custody: [
        { profileId: 'me', productId: 'p1', withScoutQty: 4 },
        { profileId: 'me', productId: 'p-unknown', productName: 'Direct Name', withScoutQty: 2 },
      ],
      creditSummary: {
        approvedAmountCents: 7500,
        byShowAndSellId: {
          'EVENT#1': { amountCents: 5000, actualMinutes: 60, locationName: 'Market Explicit' },
          'EVENT#2': { amountCents: 2500 },
        },
      },
      mySignups: [
        {
          showAndSellId: 'EVENT#1',
          status: 'ACTIVE',
          actualMinutes: 60,
          locationName: 'Market Signup',
          startAt: '2026-07-15T15:00:00Z',
          endAt: '2026-07-15T16:00:00Z',
        },
        { showAndSellId: 'EVENT#2', status: 'ACTIVE', actualMinutes: 0, locationName: 'Fallback Booth' },
        { showAndSellId: 'EVENT#2', status: 'ACTIVE', actualMinutes: 0, slotLabel: 'Slot B' },
      ],
    };
    const result = buildScoutCampaignReport(scout);
    expect(result.ordersTable.id).toBe('scout-orders');
    expect(result.creditsTable.rows).toEqual([
      ['Market Explicit', 60, '$50.00'],
      ['Fallback Booth', 0, '$25.00'],
    ]);
    expect(result.creditsTable.footer).toEqual(['Total', 60, '$75.00']);
    expect(result.custodyTable.rows).toEqual([
      ['Caramel', 4],
      ['Direct Name', 2],
    ]);
    expect(result.custodyTable.footer).toEqual(['Total', 6]);
    expect(result.shiftsTable.rows[0]).toEqual([
      'Market Signup',
      '2026-07-15T15:00:00Z',
      '2026-07-15T16:00:00Z',
      'ACTIVE',
      60,
    ]);
    expect(result.shiftsTable.rows[1]).toEqual(['Fallback Booth', '', '', 'ACTIVE', 0]);
    expect(result.shiftsTable.footer).toEqual(['Total', '', '', '', 60]);

    const serialized = JSON.stringify(result);
    for (const forbidden of [
      'wholePoolCents',
      'actualCashCents',
      'discrepancyCents',
      'approvedByAccountId',
      'cashDiscrepancy',
    ]) {
      expect(serialized).not.toContain(forbidden);
    }
  });

  it('supports entries and credits list shapes in creditSummary and empty datasets', () => {
    const base: ScoutCampaignDataset = {
      campaign: { campaignId: 'C1' },
      products: [],
      orders: [],
      custody: [],
      creditSummary: {
        approvedAmountCents: 3000,
        entries: [{ amountCents: 2000, actualMinutes: 30, locationName: 'Booth A' }, { amountCents: 1000 }],
      },
      mySignups: [],
    };
    expect(buildScoutCampaignReport(base).creditsTable.rows).toEqual([
      ['Booth A', 30, '$20.00'],
      ['Show & Sell', 0, '$10.00'],
    ]);

    const fromCredits = buildScoutCampaignReport({
      ...base,
      creditSummary: {
        approvedAmountCents: 400,
        credits: [{ profileId: 'me', amountCents: 400, actualMinutes: 15 }],
      },
    });
    expect(fromCredits.creditsTable.rows).toEqual([['Show & Sell Credit', 15, '$4.00']]);

    const emptyCredits = buildScoutCampaignReport({ ...base, creditSummary: { approvedAmountCents: 0 } });
    expect(emptyCredits.creditsTable.rows).toEqual([]);
    expect(emptyCredits.creditsTable.footer).toEqual(['Total', 0, '$0.00']);

    const emptyMap = buildScoutCampaignReport({
      ...base,
      creditSummary: { approvedAmountCents: 0, byShowAndSellId: {} },
    });
    expect(emptyMap.creditsTable.rows).toEqual([]);
  });

  it('renders custody and shifts with null or undefined creditSummary and falls back to eventId labels', () => {
    const base: ScoutCampaignDataset = {
      campaign: { campaignId: 'C1' },
      products: [makeProduct('p1', 'Caramel')],
      orders: [],
      custody: [{ profileId: 'me', productId: 'p1', withScoutQty: 5 }],
      creditSummary: null,
      mySignups: [
        {
          showAndSellId: 'EVENT#9',
          status: 'ACTIVE',
          actualMinutes: 30,
          locationName: 'Tent',
          startAt: '2026-07-15T15:00:00Z',
          endAt: '2026-07-15T15:30:00Z',
        },
      ],
    };
    const fromNull = buildScoutCampaignReport(base);
    expect(fromNull.creditsTable.rows).toEqual([]);
    expect(fromNull.creditsTable.footer).toEqual(['Total', 0, '$0.00']);
    expect(fromNull.custodyTable.rows).toEqual([['Caramel', 5]]);
    expect(fromNull.shiftsTable.rows).toHaveLength(1);

    const fromUndefined = buildScoutCampaignReport({ ...base, creditSummary: undefined });
    expect(fromUndefined.creditsTable.rows).toEqual([]);

    const noLoc = buildScoutCampaignReport({
      ...base,
      creditSummary: {
        approvedAmountCents: 500,
        byShowAndSellId: {
          'NO-SIGNUP': { amountCents: 500, locationName: '' },
          'EVENT#9': { amountCents: 250, locationName: '' },
        },
      },
    });
    expect(noLoc.creditsTable.rows).toEqual([
      ['NO-SIGNUP', 0, '$5.00'],
      ['Tent', 0, '$2.50'],
    ]);
  });
});

describe('buildUnitShowAndSellSummaryReport', () => {
  it('summarizes active sales per event with voided sales excluded', () => {
    const uc = makeUnitDataset({
      events: [makeEvent('EVENT#1', 'Market'), makeEvent('EVENT#2', 'Booth', 'SCHEDULED')],
      sales: [
        { saleId: 's1', showAndSellId: 'EVENT#1', saleAt: 't', status: 'ACTIVE', lineItems: [], totalCents: 5000 },
        { saleId: 's2', showAndSellId: 'EVENT#1', saleAt: 't', status: 'ACTIVE', lineItems: [], totalCents: 2500 },
        { saleId: 's3', showAndSellId: 'EVENT#1', saleAt: 't', status: 'VOIDED', lineItems: [], totalCents: 9999 },
        { saleId: 's4', saleAt: 't', status: 'ACTIVE', lineItems: [], totalCents: 700 },
      ],
    });
    const table = buildUnitShowAndSellSummaryReport(uc);
    expect(table.rows).toEqual([
      ['Market', '2026-07-15T15:00:00Z', '2026-07-15T19:00:00Z', 'ENDED', 2, '$75.00'],
      ['Booth', '2026-07-15T15:00:00Z', '2026-07-15T19:00:00Z', 'SCHEDULED', 0, '$0.00'],
    ]);
    expect(table.footer).toEqual(['Total', '', '', '', 2, '$75.00']);
  });
});
