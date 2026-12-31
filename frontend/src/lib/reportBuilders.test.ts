import { describe, expect, it } from 'vitest';
import {
  buildIndividualCampaignOrderReport,
  buildInventoryAndCouncilReport,
  buildScoutCampaignReport,
  buildScoutReportTables,
  buildSellerReport,
  buildShowAndSellReport,
  buildUnitInventoryTabReport,
  buildUnitSellerTabReport,
  buildUnitShowAndSellSummaryReport,
  buildUnitShowSellTabReport,
  buildUnitWeOweTabReport,
  buildWeOweReport,
  councilNeedBasisLabel,
  formatReportDate,
  formatReportTitle,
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
      'Event Status',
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
    expect(summary[0].value).toBe('Approved (Snapshot v2)');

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

    expect(sales.rows[0]).toEqual([
      '2026-07-15T17:00:00Z',
      'Walk-up',
      'Other (Half Venmo)',
      '2x + 1 We Owe Fallback Name, 3x (We Owe) We Owe Only',
      '$20.00',
    ]);
    expect(sales.rows[1]).toEqual(['2026-07-15T16:00:00Z', 'Buyer One', 'Cash', '3x Caramel Corn', '$30.00']);
    expect(sales.footer).toEqual(['Total', '', '', '2 sales', '$50.00']);
    expect(sales.emptyNote).toBe('No active sales recorded yet.');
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
    expect(live.summary[5].value).toBe('Pending');
    expect(live.summary[6].value).toBe('Pending');
    expect(live.tables[0].rows).toHaveLength(2);
    expect(live.tables[0].rows[0]).toEqual(['Scout One', 70, '$0.00']);
    expect(live.tables[1].rows).toHaveLength(2);
    expect(live.tables[1].rows[0]).toEqual(['Caramel', 20, 12, 8, 0]);
    expect(live.tables[1].rows[1]).toEqual(['p-sold-only', 0, 3, 0, 0]);
    expect(live.tables[2].rows).toHaveLength(1);
    expect(live.tables[2].footer).toEqual(['Total', '', '', '1 sale', '$75.00']);
    expect(live.summary[0].value).toBe('Active (Live)');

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
    expect(withFin.summary[0].value).toBe('Finalized (Snapshot v1)');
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
    expect(finNoCash.summary[5].value).toBe('Pending');
    expect(finNoCash.summary[6].value).toBe('Pending');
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
    expect(summary[5].value).toBe('Pending');
    expect(summary[6].value).toBe('Pending');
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
    expect(reopened.summary[0].value).toBe('Reopened (Live)');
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
    expect(table.rows[0]).toEqual(['Avery', 'Active', 8, '$86.00', 10, '$150.00', '$236.00']);
    expect(table.rows[1]).toEqual(['Extra Scout', 'Active', 0, '$0.00', 0, '$0.00', '$0.00']);
    expect(table.rows[2]).toEqual(['Remy Removed', 'Removed', 0, '$0.00', 3, '$5.00', '$5.00']);
    expect(table.emptyNote).toBe('No sellers recorded yet.');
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

describe('Phase 10 report builders', () => {
  it('formatReportTitle and councilNeedBasisLabel cover name/year/basis combinations', () => {
    expect(formatReportTitle('Fall Sale', 2026, 'Fallback')).toBe('Fall Sale 2026');
    expect(formatReportTitle(undefined, undefined, 'Fallback')).toBe('Fallback');
    expect(councilNeedBasisLabel('AFTER_ASSIGNMENTS')).toBe('Council Need (After Assignments)');
    expect(councilNeedBasisLabel('PHYSICAL_STOCK')).toBe('Council Need (Physical Stock)');
  });

  it('buildUnitShowSellTabReport builds 9-col screen, 13-col CSV, chips, and 2-sheet XLSX models', () => {
    const ds = makeUnitDataset({
      events: [
        {
          ...makeEvent('ev1', 'Market', 'ENDED'),
          effectiveStatus: 'FINALIZED',
          splitMethod: 'BY_MINUTES',
        },
        {
          ...makeEvent('ev2', 'Booth', 'REOPENED'),
          splitMethod: undefined,
        },
      ],
      sales: [
        {
          saleId: 's1',
          showAndSellId: 'ev1',
          saleAt: '2026-07-15T16:00:00Z',
          status: 'ACTIVE',
          lineItems: [],
          totalCents: 3000,
          paymentMethodSnapshot: { methodCode: 'builtin:cash', displayName: 'Cash' },
        },
        {
          saleId: 's2',
          showAndSellId: 'ev1',
          saleAt: '2026-07-15T16:05:00Z',
          status: 'ACTIVE',
          lineItems: [],
          totalCents: 2000,
          paymentMethodSnapshot: { displayName: 'Venmo' },
        },
        {
          saleId: 's-void',
          showAndSellId: 'ev1',
          saleAt: '2026-07-15T16:10:00Z',
          status: 'VOIDED',
          lineItems: [],
          totalCents: 9999,
        },
        {
          saleId: 's-other',
          showAndSellId: 'ev-other',
          saleAt: '2026-07-15T16:10:00Z',
          status: 'ACTIVE',
          lineItems: [],
          totalCents: 7777,
        },
        {
          saleId: 's2-event',
          showAndSellId: 'ev2',
          saleAt: '2026-07-15T17:00:00Z',
          status: 'ACTIVE',
          lineItems: [],
          totalCents: 5000,
          paymentMethod: 'Cash',
        },
      ],
      finalizations: [
        {
          versionNumber: 1,
          status: 'SUSPENDED',
          wholePoolCents: 7000,
          showAndSellId: 'ev1',
        } as UnitCampaignDataset['finalizations'][number],
        {
          versionNumber: 2,
          status: 'APPROVED',
          wholePoolCents: 6000,
          showAndSellId: 'ev1',
          cash: {
            calculatedExpectedCashCents: 3000,
            manualAdjustmentCents: 500,
            adjustedExpectedCashCents: 3500,
            actualCashCents: 3300,
            discrepancyCents: -200,
            discrepancyExplanation: 'Short 2',
          },
        } as UnitCampaignDataset['finalizations'][number],
        {
          versionNumber: 1,
          status: 'SUSPENDED',
          wholePoolCents: 8000,
          showAndSellId: 'ev2',
        } as UnitCampaignDataset['finalizations'][number],
      ],
      signups: [
        { showAndSellId: 'ev1', status: 'ACTIVE', actualMinutes: 45, profileId: 'pr-a' },
        { showAndSellId: 'ev1', status: 'CANCELLED', actualMinutes: 99, profileId: 'pr-b' },
        { showAndSellId: 'ev-other', status: 'ACTIVE', actualMinutes: 30, profileId: 'pr-a' },
      ],
    });
    const model = buildUnitShowSellTabReport(ds);
    expect(model.summary.map((m) => [m.label, m.value])).toEqual([
      ['Approved Pool', '$60.00'],
      ['Recorded Sales', '3'],
      ['Confirmed Minutes', '45'],
    ]);
    expect(model.screenTable.headers).toEqual([
      'Location',
      'Status',
      'Sale Count',
      'Pool',
      'Expected Cash',
      'Actual Cash',
      'Discrepancy',
      'Confirmed Min',
      'Payment Methods',
    ]);
    expect(model.screenTable.rows).toHaveLength(2);
    expect(model.screenTable.rows[0]).toEqual([
      'Market',
      'Finalized',
      2,
      '$60.00',
      '$35.00',
      '$33.00',
      '-$2.00',
      45,
      'Cash $30.00, Venmo $20.00',
    ]);
    expect(model.screenTable.rows[1]).toEqual([
      'Booth',
      'Reopened',
      1,
      'Pending',
      'Pending',
      'Pending',
      'Pending',
      0,
      'Cash $50.00',
    ]);
    expect(model.screenTable.emptyNote).toBe('No Show & Sell events recorded yet.');
    expect(model.csvTable.headers).toHaveLength(13);
    expect(model.csvTable.headers.slice(9)).toEqual([
      'Start',
      'End',
      'Split Method',
      'Manual Adjustment',
    ]);
    expect(model.csvTable.rows.every((r) => r.length === 13)).toBe(true);
    expect(model.csvTable.rows[0][12]).toBe('$5.00');
    expect(model.xlsxTables.map((t) => t.sheetName)).toEqual(['Show & Sell Summary', 'Event Totals']);

    const emptyModel = buildUnitShowSellTabReport(
      makeUnitDataset({ events: [], sales: [], finalizations: [], signups: [] }),
    );
    expect(emptyModel.screenTable.rows).toEqual([]);
  });

  it('buildUnitSellerTabReport builds summaries, CSV extras, order details, and 3-sheet XLSX models', () => {
    const ds = makeUnitDataset({
      members: [
        { profileId: 'p1', sellerName: 'Avery', status: 'ACTIVE', campaignName: 'Fall 2026' },
        { profileId: 'p2', sellerName: 'Blake', status: 'ACTIVE' },
        { profileId: 'p3', sellerName: 'Casey', status: 'ACTIVE' },
      ],
      custody: [],
      creditSummaries: [{ profileId: 'p1', approvedAmountCents: 1500 }],
    });
    const orderLines: UnitCampaignOrderLine[] = [
      makeUcOrder({
        orderId: 'o1',
        profileId: 'p1',
        campaignId: 'CAMP#1',
        totalAmountCents: 4000,
        lineItems: [
          { productId: 'p1', productName: 'Caramel Corn', quantity: 3, pricePerUnitCents: 1000, subtotalCents: 3000, fulfilledQuantity: 1 },
          { productId: 'p2', productName: 'Butter Popcorn', quantity: 1, pricePerUnitCents: 1000, subtotalCents: 1000 },
        ],
      }),
      makeUcOrder({
        orderId: 'o2',
        profileId: 'p1',
        campaignId: 'CAMP#2',
        lineItems: [
          { productId: 'p3', productName: 'Extra', quantity: 2, subtotalCents: 3000 },
          { productId: 'p4', productName: 'Zero', quantity: 0, subtotalCents: 0 },
        ],
      }),
      makeUcOrder({
        orderId: 'o3',
        profileId: 'p3',
        campaignId: 'CAMP#9',
        totalAmountCents: 0,
        lineItems: [],
      }),
    ];
    const model = buildUnitSellerTabReport(ds, orderLines);
    expect(model.summary.map((m) => m.label)).toEqual([
      'Individual Sales',
      'Show & Sell Approved',
      'Grand Total',
    ]);
    expect(model.summaryTable.headers).toHaveLength(6);
    expect(model.summaryTable.rows.every((r) => r.length === 6)).toBe(true);
    const averyRow = model.summaryTable.rows.find((r) => r[0] === 'Avery')!;
    expect(averyRow).toEqual(['Avery', 2, 6, '$90.00', '$15.00', '$105.00']);
    expect(model.summaryCsvTable.headers).toHaveLength(8);
    expect(model.summaryCsvTable.headers.slice(6)).toEqual(['Campaign', 'Product Quantities']);
    const averyCsv = model.summaryCsvTable.rows.find((r) => r[0] === 'Avery')!;
    expect(averyCsv[6]).toBe('Fall 2026');
    expect(averyCsv[7]).toBe('Butter Popcorn: 1, Caramel Corn: 3, Extra: 2, Zero: 0');
    const blakeCsv = model.summaryCsvTable.rows.find((r) => r[0] === 'Blake')!;
    expect(blakeCsv[6]).toBe('');
    expect(blakeCsv[7]).toBe('');
    const caseyCsv = model.summaryCsvTable.rows.find((r) => r[0] === 'Casey')!;
    expect(caseyCsv[6]).toBe('CAMP#9');
    expect(caseyCsv[7]).toBe('');
    expect(model.orderDetailsTable.headers).toEqual([
      'Order',
      'Order Date',
      'Seller',
      'Product',
      'Qty',
      'Fulfilled Qty',
      'Unit Price',
      'Subtotal',
    ]);
    expect(model.orderDetailsTable.rows.every((r) => r.length === 8)).toBe(true);
    expect(model.orderDetailsTable.align).toEqual([
      'left',
      'left',
      'left',
      'left',
      'right',
      'right',
      'right',
      'right',
    ]);
    expect(model.orderDetailsTable.rows.map((r) => r[0])).toEqual(['#2', '#2', '#3', '#3']);
    expect(model.orderDetailsTable.rows.every((r) => r[1] === 'Jul 1, 2026')).toBe(true);
    expect(model.orderDetailsTable.emptyNote).toBe('No order details recorded yet.');
    expect(model.xlsxTables.map((t) => t.sheetName)).toEqual([
      'Seller Summary',
      'Order Details',
      'Seller Totals',
    ]);
  });

  it('buildUnitInventoryTabReport builds 13-col screen, 18-col CSV, custody, and 2-sheet XLSX models', () => {
    const ds = makeUnitDataset({
      unit: {
        unitId: 'UNIT#1',
        displayName: 'Pack',
        councilNeedBasis: 'AFTER_ASSIGNMENTS',
        timezone: 'America/Denver',
      },
      members: [
        { profileId: 'pr-a', sellerName: 'Avery', status: 'ACTIVE', campaignName: 'Fall 2026' },
        { profileId: 'pr-b', sellerName: 'Blake', status: 'ACTIVE' },
      ],
      balances: [{ productId: 'p1', kernelPhysicalQty: 10, soldInPossessionQty: 8, councilOnOrderQty: 4 }],
      allocations: [
        { productId: 'p1', showAndSellId: 'EVENT#1', status: 'OPEN', allocatedQty: 5, remainingQty: 5 },
      ],
      weOwe: [
        {
          weOweId: 'wo1',
          showAndSellId: 'EVENT#1',
          productId: 'p1',
          buyerName: 'Buyer',
          originalQty: 5,
          fulfilledQty: 0,
          cancelledQty: 0,
          remainingQty: 5,
          reservedQty: 2,
          status: 'OPEN',
        },
      ],
      custody: [
        { profileId: 'pr-a', productId: 'p1', withScoutQty: 3 },
        { profileId: 'pr-b', productId: 'p1', withScoutQty: 2, unitCampaignId: 'UC#2' },
        { profileId: 'pr-x', productId: 'px', withScoutQty: 1, campaignId: 'CAMP#9', sellerName: 'Extra', productName: 'X' },
      ],
    });
    const orderLines = [makeUcOrder({})];
    const model = buildUnitInventoryTabReport(ds, orderLines);
    expect(model.basisLabel).toBe('Council Need (After Assignments)');
    expect(model.basisShortLabel).toBe('After Assignments');
    expect(model.custodyTable.emptyNote).toBe('No Scouts currently hold stock in custody.');
    expect(model.inventoryTable.emptyNote).toBe('No product inventory recorded yet.');
    expect(model.inventoryTable.headers).toHaveLength(14);
    expect(model.inventoryTable.headers[7]).toBe('Total Unit-Owned');
    expect(model.inventoryTable.headers[9]).toBe('Uncovered We Owe');
    expect(model.inventoryTable.headers[10]).toBe('Actual Demand');
    expect(model.inventoryTable.headers[12]).toBe('Council Need (After Assignments) (Primary)');
    expect(model.inventoryTable.rows.every((r) => r.length === 14)).toBe(true);
    expect(model.inventoryCsvTable.headers).toHaveLength(18);
    expect(model.inventoryCsvTable.rows.every((r) => r.length === 18)).toBe(true);
    expect(model.inventoryCsvTable.rows.some((r) => r[17] === 'Over-assigned')).toBe(true);
    expect(model.inventoryCsvTable.rows.some((r) => r[17] === '')).toBe(true);
    expect(model.custodyTable.headers).toEqual(['Scout', 'Campaign', 'Product', 'In Custody']);
    expect(model.custodyTable.rows).toEqual([
      ['Avery', 'Fall 2026', 'Caramel Corn', 3],
      ['Blake', 'UC#2', 'Caramel Corn', 2],
      ['Extra', 'CAMP#9', 'X', 1],
    ]);
    expect(model.xlsxTables.map((t) => t.sheetName)).toEqual(['Inventory & Council', 'Scout Custody']);

    const phys = buildUnitInventoryTabReport(makeUnitDataset(), []);
    expect(phys.basisLabel).toBe('Council Need (Physical Stock)');
    expect(phys.basisShortLabel).toBe('Physical Stock');
    expect(phys.inventoryTable.headers[11]).toBe('Council Need (Physical Stock) (Primary)');
  });

  it('buildUnitWeOweTabReport filters All/Open/Closed, omits PII on screen, and builds 12-col CSV', () => {
    const ds = makeUnitDataset({
      weOwe: [
        {
          weOweId: 'wo-open',
          showAndSellId: 'EVENT#1',
          productId: 'p1',
          buyerName: 'Pat',
          buyerPhone: '3035550000',
          buyerEmail: 'pat@example.com',
          originalQty: 4,
          fulfilledQty: 1,
          cancelledQty: 0,
          remainingQty: 3,
          reservedQty: 1,
          uncoveredQty: 2,
          status: 'OPEN',
          unitPriceCentsSnapshot: 1000,
          totalValueCents: 4000,
        },
        {
          weOweId: 'wo-closed',
          showAndSellId: 'EVENT#1',
          productId: 'p1',
          buyerName: 'Sam',
          originalQty: 2,
          fulfilledQty: 2,
          cancelledQty: 0,
          remainingQty: 0,
          reservedQty: 0,
          status: 'CLOSED',
          closeReason: 'Delivered',
          unitPriceCentsSnapshot: 1000,
        },
      ],
    });
    const all = buildUnitWeOweTabReport(ds, 'All');
    expect(all.summary.map((m) => [m.label, m.value])).toEqual([
      ['Open', '1'],
      ['Closed', '1'],
      ['Total Remaining', '3'],
      ['Total Uncovered', '2'],
      ['Total Value', '$60.00'],
    ]);
    expect(all.screenTable.headers).toEqual([
      'Event',
      'Buyer',
      'Product',
      'Original',
      'Fulfilled',
      'Remaining',
      'Reserved',
      'Uncovered',
      'Status',
      'Total',
    ]);
    expect(all.screenTable.headers).not.toContain('Phone');
    expect(all.screenTable.headers).not.toContain('Email');
    expect(all.screenTable.rows).toHaveLength(2);
    expect(all.screenTable.rows.every((r) => r.length === 10)).toBe(true);
    expect(all.screenTable.rows.map((r) => r[8])).toEqual(['Open', 'Closed']);
    expect(all.csvTable.rows.map((r) => r[8])).toEqual(['Open', 'Closed']);
    expect(all.screenTable.emptyNote).toBe('No We Owe obligations match this filter.');
    expect(JSON.stringify(all.screenTable.rows)).not.toContain('3035550000');
    expect(all.csvTable.headers).toHaveLength(12);
    expect(all.csvTable.headers.slice(10)).toEqual(['We-Owe ID', 'Close Reason']);
    expect(all.csvTable.rows[0]).toHaveLength(12);
    expect(all.csvTable.rows[1][10]).toBe('wo-closed');
    expect(all.csvTable.rows[1][11]).toBe('Delivered');
    expect(all.xlsxTables.map((t) => t.sheetName)).toEqual(['We-Owe Obligations', 'We-Owe Totals']);

    const open = buildUnitWeOweTabReport(ds, 'Open');
    expect(open.screenTable.rows).toHaveLength(1);
    expect(open.summary[0].value).toBe('1');
    expect(open.summary[1].value).toBe('0');

    const closed = buildUnitWeOweTabReport(ds, 'Closed');
    expect(closed.screenTable.rows).toHaveLength(1);
    expect(closed.screenTable.rows[0][1]).toBe('Sam');
    expect(buildUnitWeOweTabReport(ds).filter).toBe('All');
  });

  function makeScoutDataset(overrides: Partial<ScoutCampaignDataset> = {}): ScoutCampaignDataset {
    return {
      campaign: {
        campaignId: 'camp-1',
        campaignName: 'Fall Sale',
        campaignYear: 2026,
        profileId: 'prof-1',
        unitCampaignId: 'UC#1',
        unitDisplayName: 'Pack 149',
        timezone: 'America/Denver',
      },
      products: [
        { productId: 'p1', productName: 'Caramel Corn' },
        { productId: 'p2', productName: 'Butter Popcorn' },
      ],
      orders: [
        {
          orderId: 'o1',
          customerName: 'PII Name',
          lineItems: [{ productId: 'p1', productName: 'Caramel Corn', quantity: 2, pricePerUnitCents: 1000, subtotalCents: 2000 }],
          totalAmountCents: 2000,
        },
        {
          orderId: 'o2',
          customerName: 'PII Two',
          lineItems: [
            { productId: 'p1', productName: 'Caramel Corn', quantity: 1, pricePerUnitCents: 1000, subtotalCents: 1000 },
            { productId: 'p2', productName: 'Butter Popcorn', quantity: 3, pricePerUnitCents: 1000, subtotalCents: 3000 },
          ],
          totalAmountCents: 4000,
        },
      ],
      custody: [
        { profileId: 'prof-1', productId: 'p1', withScoutQty: 4 },
        { profileId: 'prof-1', productId: 'p-orphan', productName: 'Orphan Box', withScoutQty: 2 },
      ],
      creditSummary: {
        approvedAmountCents: 10000,
        byShowAndSellId: {
          'ev-a': { amountCents: 5000, actualMinutes: 60, locationName: 'Booth A', startAt: '2026-07-15T15:00:00Z', endAt: '2026-07-15T16:00:00Z' },
          'ev-c': { amountCents: 2500, actualMinutes: 30 },
          'ev-no-loc': { amountCents: 600, actualMinutes: 8 },
          'ev-d': { amountCents: 1500, actualMinutes: 20 },
          'ev-d2': { amountCents: 700, actualMinutes: 12 },
          'ev-e': { amountCents: 1000, actualMinutes: 10, startAt: '2026-07-15T15:00:00Z', endAt: 'bad-date' },
        },
      },
      mySignups: [
        {
          showAndSellId: 'ev-a',
          slotId: 'sl-1',
          profileId: 'prof-1',
          status: 'ACTIVE',
          actualMinutes: 0,
          locationName: 'Booth A',
          address: '1 Main St',
          startAt: '2026-07-15T15:00:00Z',
          endAt: '2026-07-15T16:00:00Z',
          unitDisplayName: 'Pack 149',
          campaignName: 'Fall Sale',
          slotLabel: 'Morning',
          timezone: 'America/Denver',
        },
        {
          showAndSellId: 'ev-b',
          status: 'ACTIVE',
          actualMinutes: 45,
          eventStatus: 'ENDED',
          locationName: 'Booth B',
          startAt: '2026-07-16T15:00:00Z',
          endAt: '2026-07-16T16:00:00Z',
        },
        { showAndSellId: 'ev-c', status: 'ACTIVE', actualMinutes: 20, locationName: 'Ev C Loc', startAt: '2026-07-17T15:00:00Z', endAt: '2026-07-17T16:00:00Z' },
        { showAndSellId: 'ev-d', status: 'ACTIVE', actualMinutes: 30, eventStatus: 'FINALIZED' },
        { showAndSellId: 'ev-e', status: 'ACTIVE', actualMinutes: 15, eventStatus: 'CANCELLED' },
        { showAndSellId: 'ev-f', status: 'CANCELLED', actualMinutes: 50 },
        { showAndSellId: 'ev-d2', status: 'ACTIVE', actualMinutes: 22, locationName: 'D Loc', startAt: '2026-07-18T15:00:00Z' },
      ],
      ...overrides,
    };
  }

  it('buildScoutReportTables builds 5 sections, summary chips, pending filter, and ICS attrs', () => {
    const model = buildScoutReportTables(makeScoutDataset());
    expect(model.summary.map((m) => [m.label, m.value])).toEqual([
      ['Individual Sales', '$60.00'],
      ['Approved Show & Sell Credits', '$100.00'],
      ['Combined Total', '$160.00'],
    ]);
    expect(model.individualSalesTable.headers).toEqual(['Product', 'Orders', 'Qty', 'Sales Total']);
    expect(model.individualSalesTable.rows).toEqual([
      ['Butter Popcorn', 1, 3, '$30.00'],
      ['Caramel Corn', 2, 3, '$30.00'],
    ]);
    expect(model.approvedCreditsTable.rows).toHaveLength(6);
    const labels = model.approvedCreditsTable.rows.map((r) => r[0]);
    expect(labels).toContain('Booth A');
    expect(labels).toContain('Ev C Loc');
    expect(labels).toContain('ev-no-loc');
    expect(labels).toContain('D Loc');
    expect(model.approvedCreditsTable.rows.every((r) => r.length === 4)).toBe(true);

    // Pending hours: ev-b (45), ev-c (20); ev-a has 0 min, ev-d FINALIZED, ev-e CANCELLED, ev-f signup CANCELLED.
    expect(model.pendingHoursTable.rows).toHaveLength(3);
    expect(model.pendingHoursTable.rows.map((r) => r[0])).toEqual(['Booth B', 'Ev C Loc', 'D Loc']);

    expect(model.custodyTable.rows).toHaveLength(2);
    expect(model.custodyTable.headers).toEqual(['Product', 'In Custody']);
    expect(model.shiftsTable.headers).toEqual(['Event', 'Shift', 'Status', 'Confirmed Min']);
    expect(model.shiftsTable.emptyNote).toBe('No Show & Sell shifts signed up yet.');
    expect(model.shiftsTable.rows[0][1]).toMatch(/^Morning · /);
    expect(model.shiftsTable.rows[0][2]).toBe('Active');
    expect(model.shiftsTable.rows[1][1]).not.toContain('·');
    expect(model.shiftsTable.rows[5][2]).toBe('Cancelled');
    expect(model.pendingHoursTable.rows.every((r) => r[2] === 'Active')).toBe(true);
    expect(model.pendingHoursTable.emptyNote).toBe('No pending Show & Sell hours.');
    expect(model.approvedCreditsTable.emptyNote).toBe('No approved Show & Sell credits yet.');
    expect(model.individualSalesTable.emptyNote).toBe('No individual orders recorded yet.');
    expect(model.custodyTable.emptyNote).toBe('No products currently held in custody.');
    expect(model.shiftRows[0].icsAttrs!['data-slot-window']).not.toContain('·');
    expect(model.shiftRows).toHaveLength(7);
    expect(model.shiftRows[0].icsAttrs).not.toBeNull();
    expect(model.shiftRows[0].icsAttrs!['data-unit-name']).toBe('Pack 149');
    expect(model.shiftRows[0].icsAttrs!['data-campaign-name']).toBe('Fall Sale');
    expect(model.shiftRows[0].icsAttrs!['data-slot-label']).toBe('Morning');
    expect(model.shiftRows[1].icsAttrs).not.toBeNull();
    expect(model.shiftRows[1].icsAttrs!['data-slot-id']).toBe('shift');
    expect(model.shiftRows[2].icsAttrs).not.toBeNull();
    expect(model.shiftRows[3].icsAttrs).toBeNull();
    expect(model.shiftRows[4].icsAttrs).toBeNull();
    expect(model.shiftRows[5].icsAttrs).toBeNull();
    expect(model.shiftRows[6].icsAttrs).toBeNull();
    expect(model.csvTables).toHaveLength(5);
    expect(model.xlsxTables.map((t) => t.sheetName)).toEqual([
      'Individual Sales',
      'Approved Credits',
      'Pending Hours',
      'Scout Custody',
      'Show & Sell Shifts',
    ]);
  });

  it('buildScoutReportTables covers entries/credits shapes, null summary, and timezone fallbacks', () => {
    const entriesModel = buildScoutReportTables(
      makeScoutDataset({
        campaign: { campaignId: 'c2', timezone: 'UTC' },
        orders: [{ customerName: 'No id order', lineItems: [], totalAmountCents: 500 }],
        creditSummary: {
          approvedAmountCents: 3000,
          entries: [
            { amountCents: 2000, actualMinutes: 40, showAndSellId: 'ev-known', locationName: 'Loc Known' },
            { amountCents: 1000, locationName: '' },
          ],
        },
        mySignups: [],
        custody: [],
      }),
    );
    expect(entriesModel.approvedCreditsTable.rows).toHaveLength(2);
    expect(entriesModel.approvedCreditsTable.rows[1][0]).toBe('Show & Sell');
    expect(entriesModel.shiftsTable.rows).toEqual([]);

    const creditsModel = buildScoutReportTables(
      makeScoutDataset({
        campaign: { campaignId: 'c3' },
        creditSummary: {
          approvedAmountCents: 1500,
          credits: [{ profileId: 'prof-1', actualMinutes: 20, amountCents: 1500 }],
        },
      }),
    );
    expect(creditsModel.approvedCreditsTable.rows).toEqual([['Show & Sell', '', 20, '$15.00']]);

    const fallbackDateModel = buildScoutReportTables(
      makeScoutDataset({
        campaign: { campaignId: 'c4', timezone: 'Not/AZone' },
        creditSummary: {
          approvedAmountCents: 0,
          entries: [{ amountCents: 500, startAt: '2026-07-15T15:00:00Z' }],
        },
        mySignups: [],
      }),
    );
    expect(fallbackDateModel.approvedCreditsTable.rows[0][1]).toBe('2026-07-15T15:00:00Z');

    const nullSummary = buildScoutReportTables(
      makeScoutDataset({ creditSummary: null, orders: [], mySignups: [], custody: [] }),
    );
    expect(nullSummary.summary.map((m) => m.value)).toEqual(['$0.00', '$0.00', '$0.00']);
    expect(nullSummary.approvedCreditsTable.rows).toEqual([]);
  });

  it('excludes zero-qty returned custody rows across unit and scout report builders', () => {
    const unitDs = makeUnitDataset({
      members: [{ profileId: 'pr-a', sellerName: 'Avery', status: 'ACTIVE' }],
      balances: [{ productId: 'p1', kernelPhysicalQty: 10, soldInPossessionQty: 0, councilOnOrderQty: 0 }],
      custody: [
        { profileId: 'pr-a', productId: 'p1', withScoutQty: 3 },
        { profileId: 'pr-a', productId: 'p2', withScoutQty: 0 },
        { profileId: 'pr-a', productId: 'p-zero-only', withScoutQty: 0 },
        { profileId: 'pr-removed-zero', productId: 'p1', withScoutQty: 0, sellerName: 'Zero Scout' },
      ],
    });
    const seller = buildSellerReport(unitDs, []);
    expect(seller.rows.map((r) => r[0])).toEqual(['Avery']);
    expect(seller.rows[0][4]).toBe(3);

    const sellerTab = buildUnitSellerTabReport(unitDs, []);
    expect(sellerTab.summaryTable.rows.map((r) => r[0])).toEqual(['Avery']);

    const inv = buildInventoryAndCouncilReport(unitDs, []);
    expect(inv.rows.map((r) => r[0])).toEqual(['Caramel Corn', 'Butter Popcorn']);
    expect(inv.rows[0][7]).toBe(3);
    expect(inv.rows[1][7]).toBe(0);

    const invTab = buildUnitInventoryTabReport(unitDs, []);
    expect(invTab.custodyTable.rows).toEqual([['Avery', '', 'Caramel Corn', 3]]);

    const scoutDs = makeScoutDataset({
      custody: [
        { profileId: 'prof-1', productId: 'p1', withScoutQty: 2 },
        { profileId: 'prof-1', productId: 'p2', withScoutQty: 0 },
      ],
    });
    expect(buildScoutCampaignReport(scoutDs).custodyTable.rows).toEqual([['Caramel Corn', 2]]);
    expect(buildScoutReportTables(scoutDs).custodyTable.rows).toEqual([['Caramel Corn', 2]]);
  });

  it('uses live sales and cash math for REOPENED events with SUSPENDED v1 and unapproved FINALIZED events', () => {
    const ds = makeUnitDataset({
      events: [
        { ...makeEvent('ev-reopened', 'Reopened Booth', 'REOPENED') },
        { ...makeEvent('ev-fin-no-app', 'Fin Unapproved', 'FINALIZED') },
      ],
      sales: [
        {
          saleId: 's1',
          showAndSellId: 'ev-reopened',
          saleAt: '2026-07-15T16:00:00Z',
          status: 'ACTIVE',
          lineItems: [],
          totalCents: 3000,
          paymentMethod: 'Cash',
        },
        {
          saleId: 's2',
          showAndSellId: 'ev-reopened',
          saleAt: '2026-07-15T16:30:00Z',
          status: 'ACTIVE',
          lineItems: [],
          totalCents: 2000,
          paymentMethod: 'Venmo',
        },
        {
          saleId: 's3',
          showAndSellId: 'ev-fin-no-app',
          saleAt: '2026-07-15T17:00:00Z',
          status: 'ACTIVE',
          lineItems: [],
          totalCents: 1500,
          paymentMethod: 'Cash',
        },
      ],
      finalizations: [
        {
          versionNumber: 1,
          status: 'SUSPENDED',
          wholePoolCents: 9999,
          showAndSellId: 'ev-reopened',
          cash: {
            calculatedExpectedCashCents: 9999,
            manualAdjustmentCents: 500,
            adjustedExpectedCashCents: 10499,
            actualCashCents: 8000,
            discrepancyCents: -2499,
          },
        } as UnitCampaignDataset['finalizations'][number],
        {
          versionNumber: 1,
          status: 'SUSPENDED',
          wholePoolCents: 4444,
          showAndSellId: 'ev-fin-no-app',
        } as UnitCampaignDataset['finalizations'][number],
      ],
      signups: [],
    });
    const model = buildUnitShowSellTabReport(ds);
    expect(model.summary.map((m) => [m.label, m.value])).toEqual([
      ['Approved Pool', '$0.00'],
      ['Recorded Sales', '3'],
      ['Confirmed Minutes', '0'],
    ]);
    expect(model.screenTable.rows[0]).toEqual([
      'Reopened Booth',
      'Reopened',
      2,
      'Pending',
      'Pending',
      'Pending',
      'Pending',
      0,
      'Cash $30.00, Venmo $20.00',
    ]);
    expect(model.csvTable.rows[0][12]).toBe('$0.00');
    expect(model.screenTable.rows[1]).toEqual([
      'Fin Unapproved',
      'Finalized',
      1,
      'Pending',
      'Pending',
      'Pending',
      'Pending',
      0,
      'Cash $15.00',
    ]);
  });

  it('uses finalization totalConfirmedMinutes or credits sum and avoids doubled year in formatReportTitle', () => {
    expect(formatReportTitle('Fall 2026', 2026, 'Fallback')).toBe('Fall 2026');
    expect(formatReportTitle('Fall 2026 Pack 3149', 2026, 'Fallback')).toBe('Fall 2026 Pack 3149');
    expect(formatReportTitle('Fall Sale', 2026, 'Fallback')).toBe('Fall Sale 2026');
    expect(formatReportTitle('', undefined, 'Fallback')).toBe('Fallback');
    const dsExplicit = makeUnitDataset({
      events: [{ ...makeEvent('ev-exp', 'Explicit Min', 'FINALIZED') }],
      sales: [],
      finalizations: [
        {
          versionNumber: 1,
          status: 'APPROVED',
          wholePoolCents: 1000,
          totalConfirmedMinutes: 90,
          showAndSellId: 'ev-exp',
        },
      ],
      signups: [],
    });
    expect(buildUnitShowSellTabReport(dsExplicit).summary[2].value).toBe('90');

    const dsCredits = makeUnitDataset({
      events: [{ ...makeEvent('ev-cred', 'Credits Min', 'FINALIZED') }],
      sales: [],
      finalizations: [
        {
          versionNumber: 1,
          status: 'APPROVED',
          wholePoolCents: 1000,
          credits: [
            { profileId: 'p1', amountCents: 500, actualMinutes: 25 },
            { profileId: 'p2', amountCents: 500, actualMinutes: 35 },
          ],
          showAndSellId: 'ev-cred',
        },
      ],
      signups: [],
    });
    expect(buildUnitShowSellTabReport(dsCredits).summary[2].value).toBe('60');

    const tzEvent = buildShowAndSellReport({
      unit: { unitId: 'U1', displayName: 'Pack', timezone: 'America/Denver', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC1' },
      event: {
        showAndSellId: 'E1',
        locationName: 'Booth',
        startAt: '2026-12-31T16:00:00Z',
        endAt: '2026-12-31T19:00:00Z',
        status: 'ACTIVE',
      },
      products: [],
      members: [],
      mode: 'live',
      sales: [
        { saleId: 's1', saleAt: '2026-12-31T16:08:00Z', status: 'ACTIVE', lineItems: [], totalCents: 1000 },
        { saleId: 's2', saleAt: 'not-a-date', status: 'ACTIVE', lineItems: [], totalCents: 1000 },
      ],
      availableFinalizationVersions: [],
    });
    expect(String(tzEvent.tables[2].rows[0][0])).toContain('MST');
    expect(tzEvent.tables[2].rows[1][0]).toBe('not-a-date');
  });

  it('numbers distinct and missing order ids per order and renders dash placeholders for zero-sale pre-finalization events', () => {
    const ds = makeUnitDataset({
      events: [makeEvent('ev-scheduled', 'Scheduled Booth', 'SCHEDULED')],
      sales: [],
      finalizations: [],
    });
    const showSell = buildUnitShowSellTabReport(ds);
    expect(showSell.screenTable.rows[0]).toEqual([
      'Scheduled Booth',
      'Scheduled',
      0,
      '—',
      '—',
      '—',
      '—',
      0,
      '',
    ]);
    expect(showSell.screenTable.emptyNote).toBe('No Show & Sell events recorded yet.');
    expect(showSell.csvTable.emptyNote).toBe('No Show & Sell events recorded yet.');
    expect(showSell.xlsxTables[1].emptyNote).toBe('No Show & Sell events recorded yet.');

    const seller = buildUnitSellerTabReport(ds, [
      makeUcOrder({ orderId: '', lineItems: [orderLineItem({ productName: 'A' }), orderLineItem({ productName: 'B' })] }),
      makeUcOrder({ orderId: 'repeat', lineItems: [orderLineItem({ productName: 'C' })] }),
      makeUcOrder({ orderId: 'repeat', lineItems: [orderLineItem({ productName: 'D' })] }),
      makeUcOrder({ orderId: undefined as unknown as string, lineItems: [orderLineItem({ productName: 'E' })] }),
    ]);
    expect(seller.orderDetailsTable.rows.map((r) => r[0])).toEqual(['#1', '#1', '#2', '#2', '#3']);
    expect(seller.summaryTable.emptyNote).toBe('No sellers recorded yet.');
    expect(seller.summaryCsvTable.emptyNote).toBe('No sellers recorded yet.');
    expect(seller.xlsxTables[2].emptyNote).toBe('No sellers recorded yet.');

    expect(buildIndividualCampaignOrderReport([], 'c1').emptyNote).toBe('No individual orders recorded yet.');
    expect(buildInventoryAndCouncilReport(ds, []).emptyNote).toBe('No product inventory recorded yet.');
    expect(buildWeOweReport(ds).emptyNote).toBe('No We Owe obligations match this filter.');
    expect(buildUnitShowAndSellSummaryReport(ds).emptyNote).toBe('No Show & Sell events recorded yet.');
    expect(buildUnitWeOweTabReport(ds).xlsxTables[1].emptyNote).toBe('No We Owe obligations match this filter.');
    const ssTables = buildShowAndSellReport({
      mode: 'snapshot',
      unit: { unitId: 'U1', displayName: 'Pack', councilNeedBasis: 'PHYSICAL_STOCK' },
      unitCampaign: { unitCampaignId: 'UC1' },
      event: makeEvent('E1', 'Booth'),
      products: [],
      members: [],
      selectedFinalization: { versionNumber: 1, status: 'APPROVED', wholePoolCents: 0 },
      availableFinalizationVersions: [1],
    }).tables;
    expect(ssTables.map((t) => t.emptyNote)).toEqual([
      'No Scout credits recorded yet.',
      'No return lines recorded yet.',
      'No active sales recorded yet.',
    ]);
  });
});

describe('Phase-Polish-R3 report builders', () => {
  it('formatReportDate formats YYYY-MM-DD and ISO date strings to short US dates with safe fallbacks', () => {
    expect(formatReportDate('2026-12-31')).toBe('Dec 31, 2026');
    expect(formatReportDate('2026-12-31T23:45:00Z')).toBe('Dec 31, 2026');
    expect(formatReportDate(' 2027-01-05 ')).toBe('Jan 5, 2027');
    expect(formatReportDate('December 31, 2026')).toBe('Dec 31, 2026');
    expect(formatReportDate('2026-13-01')).toBe('2026-13-01');
    expect(formatReportDate('not-a-date')).toBe('not-a-date');
    expect(formatReportDate('')).toBe('');
    expect(formatReportDate('   ')).toBe('');
    expect(formatReportDate(null)).toBe('');
    expect(formatReportDate(undefined)).toBe('');
  });

  it('buildUnitShowSellTabReport emphasizes Approved Pool instead of Recorded Sales', () => {
    const model = buildUnitShowSellTabReport(makeUnitDataset());
    expect(model.summary[0]).toEqual({ label: 'Approved Pool', value: '$0.00', emphasis: true });
    expect(model.summary[1].label).toBe('Recorded Sales');
    expect(model.summary[1].emphasis).toBeUndefined();
  });

  it('buildOrderDetailRows sorts newest-first by sortKey/date then orderId desc before numbering', () => {
    const orderLines: UnitCampaignOrderLine[] = [
      makeUcOrder({
        orderId: 'o-old',
        orderDate: '2026-07-01',
        orderSortKey: '2026-07-01T00:00:00.000000Z#o-old',
        lineItems: [orderLineItem({ productName: 'Old Item' })],
      }),
      makeUcOrder({
        orderId: 'o-new-a',
        orderDate: '2026-12-31T15:00:00Z',
        orderSortKey: '2026-12-31T15:00:00.000000Z#shared',
        lineItems: [orderLineItem({ productName: 'A Item' })],
      }),
      makeUcOrder({
        orderId: 'o-new-b',
        orderDate: '2026-12-31T15:00:00Z',
        orderSortKey: '2026-12-31T15:00:00.000000Z#shared',
        lineItems: [
          orderLineItem({ productName: 'B1 Item' }),
          orderLineItem({ productName: 'B2 Item' }),
        ],
      }),
      makeUcOrder({
        orderId: 'o-date-only',
        orderDate: '2026-07-01',
        orderSortKey: '',
        lineItems: [orderLineItem({ productName: 'Date Only Item' })],
      }),
      makeUcOrder({
        orderId: '',
        orderDate: '',
        orderSortKey: '',
        lineItems: [orderLineItem({ productName: 'No Date Item' })],
      }),
      makeUcOrder({
        orderId: undefined as unknown as string,
        orderDate: undefined as unknown as string,
        orderSortKey: undefined as unknown as string,
        lineItems: [orderLineItem({ productName: 'No Key Item' })],
      }),
    ];
    const model = buildUnitSellerTabReport(makeUnitDataset(), orderLines);
    const rows = model.orderDetailsTable.rows;
    expect(rows.map((r) => r[3])).toEqual([
      'B1 Item',
      'B2 Item',
      'A Item',
      'Old Item',
      'Date Only Item',
      'No Date Item',
      'No Key Item',
    ]);
    expect(rows.map((r) => r[0])).toEqual(['#1', '#1', '#2', '#3', '#4', '#5', '#6']);
    expect(rows[0][1]).toBe('Dec 31, 2026');
    expect(rows[4][1]).toBe('Jul 1, 2026');
    expect(rows[5][1]).toBe('');
  });
});
