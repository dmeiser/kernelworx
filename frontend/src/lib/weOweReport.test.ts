import { describe, it, expect } from 'vitest';
import { ReportScopeError } from './reportModel';
import {
  WE_OWE_COLUMNS,
  WE_OWE_PRODUCT_COLUMNS,
  assembleWeOweReport,
  weOweCoverage,
  weOweRemaining,
  weOweState,
  type WeOweFulfillmentFact,
  type WeOweObligationFact,
  type WeOweReportInput,
} from './weOweReport';

const HEADER = {
  generatedAt: '2026-12-15T20:00:00Z',
  filters: [] as string[],
  sourceVersions: { 'obligation:owe-1': 3 },
};

function obligation(overrides: Partial<WeOweObligationFact> = {}): WeOweObligationFact {
  return {
    weOweId: 'owe-1',
    unitCampaignId: 'uc-1',
    showAndSellId: 'ev-1',
    saleId: 'sale-1',
    lineItemId: 'line-1',
    buyerName: 'Quinn',
    productId: 'p-choc',
    productNameSnapshot: 'Chocolate',
    originalQty: 5,
    fulfilledQty: 0,
    cancelledQty: 0,
    reservedQty: 0,
    valueCentsSnapshot: 15000,
    closeReason: null,
    ...overrides,
  };
}

function input(overrides: Partial<WeOweReportInput> = {}): WeOweReportInput {
  return { unitCampaignId: 'uc-1', obligations: [obligation()], fulfillments: [], ...overrides };
}

describe('coverage of an open obligation (§7.2.3)', () => {
  it('keeps a partial reservation split into covered and uncovered quantity', () => {
    const row = assembleWeOweReport(input({ obligations: [obligation({ reservedQty: 2 })] }), HEADER).table.rows[0];
    expect(row.reservedQty).toBe(2);
    expect(row.coveredQty).toBe(2);
    expect(row.uncoveredQty).toBe(3);
    expect(row.coveredQty + row.uncoveredQty).toBe(row.remainingQty);
    expect(row.status).toBe('OPEN');
  });

  it('never turns a stale reservation into coverage beyond the remaining quantity', () => {
    expect(weOweCoverage(2, 5)).toEqual({ coveredQty: 2, uncoveredQty: 0 });
    expect(weOweCoverage(4, -1)).toEqual({ coveredQty: 0, uncoveredQty: 4 });
  });

  it('counts a correction that took quantity back as no longer owed', () => {
    expect(weOweRemaining({ originalQty: 6, fulfilledQty: 1, cancelledQty: 3 })).toBe(2);
    const row = assembleWeOweReport(
      input({ obligations: [obligation({ originalQty: 6, fulfilledQty: 1, cancelledQty: 3 })] }),
      HEADER,
    ).table.rows[0];
    expect(row.remainingQty).toBe(2);
    expect(row.uncoveredQty).toBe(2);
  });
});

describe('both fulfillment sources stay separate (§7.2.3)', () => {
  it('reports Kernel and external fulfillment apart, because only one moved Unit stock', () => {
    const fulfillments: WeOweFulfillmentFact[] = [
      { fulfillmentId: 'f-1', weOweId: 'owe-1', quantity: 3, source: 'KERNEL_STOCK' },
      { fulfillmentId: 'f-2', weOweId: 'owe-1', quantity: 2, source: 'EXTERNAL_COUNCIL' },
      { fulfillmentId: 'f-3', weOweId: 'owe-2', quantity: 4, source: 'EXTERNAL_COUNCIL' },
    ];
    const rows = assembleWeOweReport(
      input({
        obligations: [
          obligation({ fulfilledQty: 5, reservedQty: 0 }),
          obligation({
            weOweId: 'owe-2',
            originalQty: 4,
            fulfilledQty: 4,
            productNameSnapshot: 'Butter',
            productId: 'p-but',
            buyerName: 'Nora',
          }),
        ],
        fulfillments,
      }),
      HEADER,
    ).table.rows;
    expect(
      rows.map((row) => [row.weOweId, row.kernelFulfilledQty, row.externalFulfilledQty, row.remainingQty, row.status]),
    ).toEqual([
      ['owe-2', 0, 4, 0, 'CLOSED'],
      ['owe-1', 3, 2, 0, 'CLOSED'],
    ]);
  });

  it('totals each source across the filtered report', () => {
    const report = assembleWeOweReport(
      input({
        obligations: [obligation({ fulfilledQty: 3 }), obligation({ weOweId: 'owe-2', fulfilledQty: 1 })],
        fulfillments: [
          { fulfillmentId: 'f-1', weOweId: 'owe-1', quantity: 2, source: 'KERNEL_STOCK' },
          { fulfillmentId: 'f-2', weOweId: 'owe-1', quantity: 1, source: 'EXTERNAL_COUNCIL' },
          { fulfillmentId: 'f-3', weOweId: 'owe-2', quantity: 1, source: 'EXTERNAL_COUNCIL' },
        ],
      }),
      HEADER,
    );
    const totalFor = (key: string) => report.table.totals.find((total) => total.key === key)?.value;
    expect(totalFor('kernelFulfilledQty')).toBe(2);
    expect(totalFor('externalFulfilledQty')).toBe(2);
    expect(totalFor('fulfilledQty')).toBe(4);
    expect(totalFor('valueCents')).toBe(18000);
  });
});

describe('OPEN/CLOSED derived from the quantities (§7.2.3)', () => {
  it('closes only when nothing remains and no reservation stands', () => {
    expect(weOweState(0, 0)).toBe('CLOSED');
    expect(weOweState(0, 3)).toBe('OPEN');
    expect(weOweState(1, 0)).toBe('OPEN');
    expect(weOweState(1, 1)).toBe('OPEN');
  });

  it('reports a fulfilled line closed and its close reason, and a reserved line still open', () => {
    const rows = assembleWeOweReport(
      input({
        obligations: [
          obligation({ weOweId: 'owe-done', fulfilledQty: 5, closeReason: 'FULFILLED' }),
          obligation({ weOweId: 'owe-held', fulfilledQty: 5, reservedQty: 2, closeReason: null }),
          obligation({ weOweId: 'owe-cancel', originalQty: 4, cancelledQty: 4, closeReason: 'CANCELLED' }),
        ],
      }),
      HEADER,
    ).table.rows;
    expect(rows.map((row) => [row.weOweId, row.status, row.closeReason])).toEqual([
      ['owe-cancel', 'CLOSED', 'CANCELLED'],
      ['owe-done', 'CLOSED', 'FULFILLED'],
      ['owe-held', 'OPEN', ''],
    ]);
  });

  it('filters by the derived state, so an open reservation is not hidden by a zero remaining quantity', () => {
    const report = assembleWeOweReport(
      input({
        obligations: [
          obligation({ weOweId: 'owe-done', fulfilledQty: 5, closeReason: 'FULFILLED' }),
          obligation({ weOweId: 'owe-held', fulfilledQty: 5, reservedQty: 2 }),
        ],
        filter: { status: 'OPEN' },
      }),
      HEADER,
    );
    expect(report.table.rows.map((row) => row.weOweId)).toEqual(['owe-held']);
    expect(report.table.totals.find((total) => total.key === 'reservedQty')?.value).toBe(2);
  });
});

describe('historical invariance and grouping (§7.2.3)', () => {
  it('keeps a closed obligation on an older sale at its snapshot name, and owes nothing', () => {
    const historical = obligation({
      weOweId: 'owe-old',
      showAndSellId: 'ev-old',
      fulfilledQty: 8,
      closeReason: 'FULFILLED',
      productNameSnapshot: 'Chocolate (2025 price)',
      valueCentsSnapshot: 18400,
    });
    const first = assembleWeOweReport(input({ obligations: [historical] }), HEADER).table.rows[0];
    const second = assembleWeOweReport(
      input({
        obligations: [
          historical,
          obligation({
            weOweId: 'owe-new',
            valueCentsSnapshot: 99900,
            productNameSnapshot: 'Butter',
            productId: 'p-but',
          }),
        ],
        fulfillments: [{ fulfillmentId: 'f-9', weOweId: 'owe-new', quantity: 1, source: 'KERNEL_STOCK' }],
      }),
      HEADER,
    ).table.rows.find((row) => row.weOweId === 'owe-old');
    expect(first).toEqual(second);
    expect(first?.productName).toBe('Chocolate (2025 price)');
    expect(first?.valueCents).toBe(0);
  });

  it('groups one line per event, product, and buyer and rolls up per product', () => {
    const report = assembleWeOweReport(
      input({
        obligations: [
          obligation({ weOweId: 'owe-1', buyerName: 'Quinn', reservedQty: 1 }),
          obligation({ weOweId: 'owe-2', buyerName: 'Sam', reservedQty: 4 }),
          obligation({
            weOweId: 'owe-3',
            buyerName: 'Quinn',
            productId: 'p-but',
            productNameSnapshot: 'Butter',
            reservedQty: 2,
          }),
        ],
      }),
      HEADER,
    );
    expect(report.table.rows.map((row) => `${row.showAndSellId}/${row.productId}/${row.buyerName}`)).toEqual([
      'ev-1/p-but/Quinn',
      'ev-1/p-choc/Quinn',
      'ev-1/p-choc/Sam',
    ]);
    expect(report.productTotals.rows).toEqual([
      {
        productId: 'p-but',
        productName: 'Butter',
        openLineCount: 1,
        remainingQty: 5,
        coveredQty: 2,
        uncoveredQty: 3,
        valueCents: 15000,
      },
      {
        productId: 'p-choc',
        productName: 'Chocolate',
        openLineCount: 2,
        remainingQty: 10,
        coveredQty: 5,
        uncoveredQty: 5,
        valueCents: 30000,
      },
    ]);
  });

  it('answers an empty report with its columns and zero totals', () => {
    const report = assembleWeOweReport(input({ obligations: [], fulfillments: [] }), HEADER);
    expect(report.table.columns).toBe(WE_OWE_COLUMNS);
    expect(report.table.rows).toEqual([]);
    expect(report.productTotals.rows).toEqual([]);
    expect(report.table.totals.every((total) => total.value === 0)).toBe(true);
  });
});

describe('row scope and the per-product roll-up (review round 2)', () => {
  it('refuses an obligation that belongs to another Unit Campaign', () => {
    expect(() => assembleWeOweReport(input({ obligations: [obligation({ unitCampaignId: 'uc-2' })] }), HEADER)).toThrow(
      ReportScopeError,
    );
    expect(() => assembleWeOweReport(input({ obligations: [obligation({ unitCampaignId: 'uc-2' })] }), HEADER)).toThrow(
      /We Owe line owe-1 belongs to Unit Campaign uc-2, not uc-1/,
    );
  });

  it('rolls up what open lines still owe, and counts a closed line at nothing', () => {
    const report = assembleWeOweReport(
      input({
        obligations: [
          obligation({ weOweId: 'owe-open', reservedQty: 2 }),
          obligation({
            weOweId: 'owe-closed',
            originalQty: 8,
            fulfilledQty: 8,
            cancelledQty: 0,
            reservedQty: 0,
            valueCentsSnapshot: 24000,
            closeReason: 'FULFILLED',
          }),
        ],
      }),
      HEADER,
    );
    expect(report.productTotals.rows).toEqual([
      {
        productId: 'p-choc',
        productName: 'Chocolate',
        openLineCount: 1,
        remainingQty: 5,
        coveredQty: 2,
        uncoveredQty: 3,
        valueCents: 15000,
      },
    ]);
  });

  it('gives the roll-up its own columns and totals, so a writer formats it like any table', () => {
    const report = assembleWeOweReport(input({ obligations: [obligation({ reservedQty: 2 })] }), HEADER);
    expect(report.productTotals.columns).toBe(WE_OWE_PRODUCT_COLUMNS);
    expect(report.productTotals.totals.map((total) => [total.key, total.value])).toEqual([
      ['openLineCount', 1],
      ['remainingQty', 5],
      ['coveredQty', 2],
      ['uncoveredQty', 3],
      ['valueCents', 15000],
    ]);
  });
});

describe('the money rule over the roll-up (third verdict)', () => {
  it('refuses a fractional value instead of summing it into a printed total', () => {
    expect(() =>
      assembleWeOweReport(input({ obligations: [obligation({ valueCentsSnapshot: 1000.5 })] }), HEADER),
    ).toThrow(/must be whole cents/);
  });
});

describe('outstanding value scales the snapshot to what is still owed (FUNC-8)', () => {
  it('reports three $5 items with two still owed at $10.00, not $15.00', () => {
    const report = assembleWeOweReport(
      input({ obligations: [obligation({ originalQty: 3, fulfilledQty: 1, valueCentsSnapshot: 1500 })] }),
      HEADER,
    );
    const row = report.table.rows[0];
    expect(row.remainingQty).toBe(2);
    expect(row.valueCents).toBe(1000);
    expect(report.table.totals.find((total) => total.key === 'valueCents')?.value).toBe(1000);
    expect(report.productTotals.rows[0].valueCents).toBe(1000);
    expect(report.productTotals.totals.find((total) => total.key === 'valueCents')?.value).toBe(1000);
  });

  it('prices a correction that cancelled quantity out of what is owed, not just fulfilled', () => {
    const row = assembleWeOweReport(
      input({ obligations: [obligation({ originalQty: 4, cancelledQty: 2, valueCentsSnapshot: 2000 })] }),
      HEADER,
    ).table.rows[0];
    expect(row.remainingQty).toBe(2);
    expect(row.valueCents).toBe(1000);
  });

  it('refuses a stored snapshot that cannot price its original quantity at whole cents', () => {
    expect(() =>
      assembleWeOweReport(input({ obligations: [obligation({ originalQty: 3, valueCentsSnapshot: 1000 })] }), HEADER),
    ).toThrow(/must be whole cents/);
  });

  it('formats status and closeReason for display while preserving machine row values', () => {
    const report = assembleWeOweReport(
      input({
        obligations: [
          obligation({ weOweId: 'owe-done', fulfilledQty: 5, closeReason: 'FULFILLED' }),
          obligation({ weOweId: 'owe-open', fulfilledQty: 1, reservedQty: 1, closeReason: null }),
        ],
      }),
      HEADER,
    );
    const statusFmt = WE_OWE_COLUMNS.find((column) => column.key === 'status')!.format!;
    const closeFmt = WE_OWE_COLUMNS.find((column) => column.key === 'closeReason')!.format!;
    expect([statusFmt('OPEN'), statusFmt('CLOSED'), statusFmt('OTHER'), statusFmt(null)]).toEqual([
      'Open',
      'Closed',
      'OTHER',
      '',
    ]);
    expect([closeFmt('FULFILLED'), closeFmt('CANCELLED'), closeFmt(''), closeFmt('OTHER'), closeFmt(null)]).toEqual([
      'Fulfilled',
      'Cancelled',
      '',
      'OTHER',
      '',
    ]);
    expect(report.table.rows.map((row) => [row.status, row.closeReason])).toEqual([
      ['CLOSED', 'FULFILLED'],
      ['OPEN', ''],
    ]);
  });

  it('labels Unit stock fulfillment consistently', () => {
    expect(WE_OWE_COLUMNS.find((col) => col.key === 'kernelFulfilledQty')?.label).toBe('Fulfilled from Unit stock');
  });
});
