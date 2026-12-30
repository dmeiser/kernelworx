/**
 * Slice 6A reporting suite tests.
 *
 * Covers every file under `src/lib/reports/` (the type re-export surface, the
 * order-line pagination loader, the GraphQL dataset adapter, and all five
 * report builders) plus the `money.ts` helpers the builders pull in through
 * their imports — the partial coverage run that pairs this file with
 * `src/lib/reportExport.test.ts` must stay above the global coverage
 * thresholds, and money.ts rides along with every report import, so its
 * branches are exercised here too.
 *
 * The SS-SM-10 inventory oracle mirrors `src/domain/inventory.py`'s
 * `compute_inventory_position`: demand 10 / withScout 2 / physical 6 /
 * assigned 4 / unassigned 2 / onOrder 3 -> physical need 4 and
 * after-assignments need 8; one kernel fulfillment keeps 4 & 8; one council
 * direct fulfillment drops them to 3 & 7. All money assertions are integer
 * cents rendered through `formatCents` — exact parity between the screen
 * data, the CSV tables, and the XLSX sheets.
 *
 * The Scout Campaign tests also pin the participant-safe contract
 * (SEC-PARTICIPANT-PROJECTION): no finalization ID appears anywhere in the
 * scout dataset, summary, headers, or sheet cells.
 */

import { describe, it, expect, vi } from 'vitest';
import { formatCents, centsToDollarInput, parseDollarsToCents } from '../../../src/lib/money';
import {
  buildShowAndSellReport,
  buildSellerReport,
  buildInventoryAndCouncilReport,
  buildWeOweReport,
  buildScoutCampaignReport,
  adaptUnitCampaignDataset,
  loadAllUnitOrderLines,
} from '../../../src/lib/reports';
import type {
  FinalizationInput,
  InventoryPositionInput,
  SaleInput,
  SaleLineInput,
  ScoutCampaignDatasetInput,
  ScoutCreditSummaryInput,
  ScoutCustodyInput,
  ScoutOrderInput,
  ShowAndSellEventInput,
  UnitCampaignDatasetInput,
  UnitCampaignOrderLineInput,
  UnitOrderPageInput,
  WeOweObligationInput,
} from '../../../src/lib/reports';
import type { GqlScoutCampaignDatasetQuery, GqlUnitCampaignDatasetQuery } from '../../../src/types';

// ---------------------------------------------------------------------------
// Data factories (structural Slice 6A shapes, integer cents everywhere)
// ---------------------------------------------------------------------------

function saleLine(overrides: Partial<SaleLineInput> = {}): SaleLineInput {
  return {
    lineItemId: 'line-1',
    productId: 'prod-1',
    productNameSnapshot: 'Cookies',
    unitPriceCentsSnapshot: 500,
    immediateQty: 2,
    weOweQty: 0,
    subtotalCents: 1000,
    ...overrides,
  };
}

function sale(overrides: Partial<SaleInput> = {}): SaleInput {
  return {
    saleId: 'sale-1',
    showAndSellId: 'event-1',
    saleAt: '2026-01-01T10:00:00.000Z',
    status: 'ACTIVE',
    paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash' },
    lineItems: [saleLine()],
    totalCents: 1000,
    ...overrides,
  };
}

function finalization(overrides: Partial<FinalizationInput> = {}): FinalizationInput {
  return {
    finalizationId: 'fin-1',
    versionNumber: 1,
    status: 'APPROVED',
    wholePoolCents: 5000,
    cash: {
      calculatedExpectedCashCents: 5000,
      manualAdjustmentCents: 0,
      adjustedExpectedCashCents: 5000,
      actualCashCents: 5000,
      discrepancyCents: 0,
    },
    saleCount: 1,
    totalConfirmedMinutes: 60,
    credits: [],
    ...overrides,
  };
}

function event(overrides: Partial<ShowAndSellEventInput> = {}): ShowAndSellEventInput {
  return {
    showAndSellId: 'event-1',
    locationName: 'Community center',
    startAt: '2026-01-01T09:00:00.000Z',
    endAt: '2026-01-01T17:00:00.000Z',
    status: 'FINALIZED',
    effectiveStatus: 'FINALIZED',
    approvedFinalizationId: 'fin-1',
    sales: [sale()],
    signups: [],
    finalizations: [finalization()],
    ...overrides,
  };
}

/** The stored quantities `compute_inventory_position` derives a position from. */
interface StoredQuantities {
  kernelPhysicalQty: number;
  soldInPossessionQty: number;
  assignedOpenQty: number;
  withScoutQty: number;
  councilOnOrderQty: number;
  unfulfilledIndividualQty: number;
  uncoveredWeOweQty: number;
}

/**
 * Mirrors `src/domain/inventory.py::compute_inventory_position` exactly:
 * the stored balances answer for what IS; the derived fields answer for
 * what the council NEEDS. Integer arithmetic only — no floats anywhere.
 */
function derivedPosition(stored: StoredQuantities): InventoryPositionInput {
  const sellable = stored.kernelPhysicalQty - stored.soldInPossessionQty;
  const unassigned = Math.max(0, sellable - stored.assignedOpenQty);
  const overage = Math.max(0, stored.assignedOpenQty - sellable);
  const demand = stored.unfulfilledIndividualQty + stored.uncoveredWeOweQty;
  return {
    productId: 'prod-1',
    productName: 'Cookies',
    kernelPhysicalQty: stored.kernelPhysicalQty,
    soldInPossessionQty: stored.soldInPossessionQty,
    sellableKernelQty: sellable,
    assignedOpenQty: stored.assignedOpenQty,
    unassignedKernelQty: unassigned,
    assignmentOverageQty: overage,
    withScoutQty: stored.withScoutQty,
    totalUnitOwnedUndeliveredQty: stored.kernelPhysicalQty + stored.withScoutQty,
    councilOnOrderQty: stored.councilOnOrderQty,
    unfulfilledIndividualQty: stored.unfulfilledIndividualQty,
    uncoveredWeOweQty: stored.uncoveredWeOweQty,
    actualCouncilDemandQty: demand,
    physicalStockCouncilNeed: Math.max(0, demand - sellable),
    afterAssignmentsCouncilNeed: Math.max(0, demand - unassigned),
    version: 1,
  };
}

function custodyBalance(overrides: Partial<ScoutCustodyInput> = {}): ScoutCustodyInput {
  return {
    unitCampaignId: 'uc-1',
    profileId: 'profile-1',
    sellerName: 'Alice',
    campaignId: 'campaign-1',
    productId: 'prod-1',
    productName: 'Cookies',
    withScoutQty: 3,
    version: 1,
    ...overrides,
  };
}

function obligation(overrides: Partial<WeOweObligationInput> = {}): WeOweObligationInput {
  return {
    weOweId: 'we-owe-1',
    unitCampaignId: 'uc-1',
    showAndSellId: 'event-1',
    locationName: 'Community center',
    saleId: 'sale-1',
    lineItemId: 'line-1',
    productId: 'prod-1',
    productNameSnapshot: 'Cookies',
    unitPriceCentsSnapshot: 500,
    buyerName: 'Buyer One',
    originalQty: 2,
    fulfilledQty: 0,
    cancelledQty: 0,
    remainingQty: 2,
    reservedQty: 1,
    uncoveredQty: 1,
    totalValueCents: 1000,
    status: 'OPEN',
    closeReason: null,
    ...overrides,
  };
}

function creditSummary(overrides: Partial<ScoutCreditSummaryInput> = {}): ScoutCreditSummaryInput {
  return {
    unitCampaignId: 'uc-1',
    campaignId: 'campaign-1',
    profileId: 'profile-1',
    sellerName: 'Alice',
    approvedAmountCents: 1200,
    entries: [{ showAndSellId: 'event-1', finalizationId: 'fin-1', amountCents: 1200, actualMinutes: 60 }],
    ...overrides,
  };
}

function orderLine(overrides: Partial<UnitCampaignOrderLineInput> = {}): UnitCampaignOrderLineInput {
  return {
    orderId: 'order-1',
    profileId: 'profile-1',
    campaignId: 'campaign-1',
    sellerName: 'Alice',
    orderDate: '2026-02-01T12:00:00.000Z',
    productId: 'prod-1',
    productName: 'Cookies',
    quantity: 2,
    fulfilledQuantity: 1,
    pricePerUnitCents: 500,
    subtotalCents: 1000,
    ...overrides,
  };
}

function scoutOrder(overrides: Partial<ScoutOrderInput> = {}): ScoutOrderInput {
  return {
    orderId: 'order-1',
    orderDate: '2026-02-01T12:00:00.000Z',
    status: 'CONFIRMED',
    lineItems: [{ productId: 'prod-1', productName: 'Cookies', quantity: 3, pricePerUnitCents: 500, subtotalCents: 1500 }],
    totalAmountCents: 1500,
    ...overrides,
  };
}

function unitDataset(overrides: Partial<UnitCampaignDatasetInput> = {}): UnitCampaignDatasetInput {
  return {
    unitCampaignId: 'uc-1',
    campaignName: 'Fall 2026',
    campaignYear: 2026,
    councilNeedBasis: 'PHYSICAL_STOCK',
    events: [],
    inventoryPositions: [],
    scoutCustody: [],
    creditSummaries: [],
    weOweObligations: [],
    ...overrides,
  };
}

/**
 * The participant-side scout dataset in the exact shape
 * `GqlScoutCampaignDatasetQuery['scoutCampaignDataset']` returns: joined to
 * a unit campaign by default, with empty participant-safe detail lists.
 */
function scoutDataset(overrides: Partial<ScoutCampaignDatasetInput> = {}): ScoutCampaignDatasetInput {
  return {
    profileId: 'profile-1',
    sellerName: 'Alice',
    campaignId: 'campaign-1',
    campaignName: 'Fall 2026',
    campaignYear: 2026,
    isJoinedToUnitCampaign: true,
    unitId: 'unit-1',
    unitDisplayName: 'Kernel Unit 1',
    unitTimezone: 'America/Chicago',
    unitCampaignId: 'uc-1',
    unitCampaignName: 'Unit Fall 2026',
    custodyScopes: [],
    commitments: [],
    approvedCredits: [],
    approvedCreditTotalCents: 0,
    pendingAllocations: [],
    ...overrides,
  };
}

/** Awaiting a promise that must reject, and returning the caught error. */
async function captureError(promise: Promise<unknown>): Promise<Error> {
  try {
    await promise;
    throw new Error('expected the call to reject');
  } catch (error) {
    return error as Error;
  }
}

// ---------------------------------------------------------------------------
// money.ts — the builders import `formatCents` from here, so the partial
// coverage run (this file + src/lib/reportExport.test.ts) instruments
// money.ts too; these cases keep every one of its branches green.
// ---------------------------------------------------------------------------

describe('money.ts (pulled in by the reports imports)', () => {
  it('formats positive, zero, null, undefined, negative, and large cents', () => {
    expect(formatCents(1250)).toBe('$12.50');
    expect(formatCents(0)).toBe('$0.00');
    expect(formatCents(null)).toBe('$0.00');
    expect(formatCents(undefined)).toBe('$0.00');
    expect(formatCents(-500)).toBe('-$5.00');
    expect(formatCents(123456)).toBe('$1,234.56');
  });

  it('converts cents to plain dollar input values', () => {
    expect(centsToDollarInput(1250)).toBe('12.50');
    expect(centsToDollarInput(0)).toBe('0.00');
    expect(centsToDollarInput(null)).toBe('0.00');
    expect(centsToDollarInput(undefined)).toBe('0.00');
    expect(centsToDollarInput(-500)).toBe('-5.00');
  });

  it('renders non-finite money inputs as zero', () => {
    expect(formatCents(NaN)).toBe('$0.00');
    expect(formatCents(Infinity)).toBe('$0.00');
    expect(formatCents(-Infinity)).toBe('$0.00');
    expect(centsToDollarInput(NaN)).toBe('0.00');
    expect(centsToDollarInput(Infinity)).toBe('0.00');
    expect(centsToDollarInput(-Infinity)).toBe('0.00');
  });

  it('parses dollar strings and numbers into exact integer cents', () => {
    expect(parseDollarsToCents('$12.50')).toBe(1250);
    expect(parseDollarsToCents('12.50')).toBe(1250);
    expect(parseDollarsToCents('12')).toBe(1200);
    expect(parseDollarsToCents('12.5')).toBe(1250);
    expect(parseDollarsToCents(12)).toBe(1200);
    expect(parseDollarsToCents('  8.25  ')).toBe(825);
  });

  it('rejects malformed amounts with null', () => {
    expect(parseDollarsToCents('1e5')).toBe(null);
    expect(parseDollarsToCents('12.')).toBe(null);
    expect(parseDollarsToCents('.5')).toBe(null);
    expect(parseDollarsToCents('12.345')).toBe(null);
    expect(parseDollarsToCents('')).toBe(null);
  });
});

// ---------------------------------------------------------------------------
// loadAllUnitOrderLines — pagination, abort, cycles, budgets, no truncation
// ---------------------------------------------------------------------------

describe('loadAllUnitOrderLines', () => {
  const line = (orderId: string) => orderLine({ orderId });

  /** A fetcher that serves canned pages in call order, recording every call. */
  function pageFetcher(pages: Array<UnitOrderPageInput>): {
    fetchPage: (unitCampaignId: string, nextToken: string | null) => Promise<UnitOrderPageInput>;
    calls: Array<[string, string | null]>;
  } {
    const calls: Array<[string, string | null]> = [];
    let callIndex = 0;
    const fetchPage = vi.fn(async (unitCampaignId: string, nextToken: string | null) => {
      calls.push([unitCampaignId, nextToken]);
      const page = pages[callIndex] ?? { items: [], nextToken: null };
      callIndex += 1;
      return page;
    });
    return { fetchPage, calls };
  }

  it('walks every page until the token is null and never truncates', async () => {
    const pages: UnitOrderPageInput[] = [
      { items: [line('o1')], nextToken: 't1' },
      { items: [line('o2')], nextToken: 't2' },
      { items: [line('o3')], nextToken: null },
    ];
    const { fetchPage, calls } = pageFetcher(pages);

    const lines = await loadAllUnitOrderLines(fetchPage, 'uc-1');

    expect(lines.map((entry) => entry.orderId)).toEqual(['o1', 'o2', 'o3']);
    expect(calls).toEqual([
      ['uc-1', null],
      ['uc-1', 't1'],
      ['uc-1', 't2'],
    ]);
  });

  it('stops on an empty-string token and on a missing token', async () => {
    const emptyToken = pageFetcher([{ items: [line('o1')], nextToken: '' }]);
    const missingToken = pageFetcher([{ items: [line('o1')] }]);

    expect(await loadAllUnitOrderLines(emptyToken.fetchPage, 'uc-1')).toHaveLength(1);
    expect(await loadAllUnitOrderLines(missingToken.fetchPage, 'uc-1')).toHaveLength(1);
    expect(emptyToken.calls).toEqual([['uc-1', null]]);
    expect(missingToken.calls).toEqual([['uc-1', null]]);
  });

  it('returns an empty list for an empty first page', async () => {
    const { fetchPage } = pageFetcher([{ items: [], nextToken: null }]);
    expect(await loadAllUnitOrderLines(fetchPage, 'uc-1')).toEqual([]);
  });

  it('works with no options at all', async () => {
    const { fetchPage } = pageFetcher([{ items: [line('o1')], nextToken: null }]);
    expect(await loadAllUnitOrderLines(fetchPage, 'uc-1')).toHaveLength(1);
  });

  it('reports cumulative progress after every page', async () => {
    const pages: UnitOrderPageInput[] = [
      { items: [line('o1')], nextToken: 't1' },
      { items: [line('o2'), line('o3')], nextToken: null },
    ];
    const { fetchPage } = pageFetcher(pages);
    const progress: Array<{ pagesLoaded: number; linesLoaded: number }> = [];

    await loadAllUnitOrderLines(fetchPage, 'uc-1', { onProgress: (entry) => progress.push(entry) });

    expect(progress).toEqual([
      { pagesLoaded: 1, linesLoaded: 1 },
      { pagesLoaded: 2, linesLoaded: 3 },
    ]);
  });

  it('throws an AbortError when the signal is already aborted, without fetching', async () => {
    const controller = new AbortController();
    controller.abort();
    const { fetchPage, calls } = pageFetcher([{ items: [line('o1')], nextToken: null }]);

    const error = await captureError(loadAllUnitOrderLines(fetchPage, 'uc-1', { signal: controller.signal }));

    expect(error.name).toBe('AbortError');
    expect(error.message).toMatch(/aborted/i);
    expect(calls).toHaveLength(0);
  });

  it('throws an AbortError when the signal aborts mid-walk', async () => {
    const controller = new AbortController();
    let callCount = 0;
    const fetchPage = async () => {
      callCount += 1;
      if (callCount === 1) {
        controller.abort();
      }
      return { items: [line('o1')], nextToken: 't1' };
    };

    const error = await captureError(loadAllUnitOrderLines(fetchPage, 'uc-1', { signal: controller.signal }));

    expect(error.name).toBe('AbortError');
    expect(callCount).toBe(1);
  });

  it('throws an AbortError after fetchPage resolves when it aborted on the final page, discarding its rows', async () => {
    const controller = new AbortController();
    const fetchPage = vi.fn(async () => {
      controller.abort();
      return { items: [line('o1')], nextToken: null };
    });

    const error = await captureError(
      loadAllUnitOrderLines(fetchPage, 'uc-1', { signal: controller.signal }),
    );

    expect(error.name).toBe('AbortError');
    expect(fetchPage).toHaveBeenCalledTimes(1);
  });

  it('propagates a failed page fetch loudly', async () => {
    const fetchPage = async () => {
      throw new Error('boom');
    };
    await expect(loadAllUnitOrderLines(fetchPage, 'uc-1')).rejects.toThrow('boom');
  });

  it('throws on a cyclic nextToken instead of looping forever', async () => {
    const fetchPage = async () => ({ items: [line('o1')], nextToken: 'loop' });
    const error = await captureError(loadAllUnitOrderLines(fetchPage, 'uc-1'));
    expect(error.message).toMatch(/Cyclic/);
    expect(error.message).toContain('"loop"');
  });

  it('throws when maxPages is exceeded instead of truncating', async () => {
    const pages: UnitOrderPageInput[] = [
      { items: [line('o1')], nextToken: 't1' },
      { items: [line('o2')], nextToken: null },
    ];
    const capped = pageFetcher(pages);

    const error = await captureError(loadAllUnitOrderLines(capped.fetchPage, 'uc-1', { maxPages: 1 }));
    expect(error.message).toMatch(/exceeded maxPages \(1\)/);

    // A budget that covers every page completes normally (fresh fetcher state).
    const complete = pageFetcher(pages);
    const lines = await loadAllUnitOrderLines(complete.fetchPage, 'uc-1', { maxPages: 2 });
    expect(lines).toHaveLength(2);
  });

  it('throws before the first fetch when maxPages is zero', async () => {
    const { fetchPage, calls } = pageFetcher([{ items: [line('o1')], nextToken: null }]);
    const error = await captureError(loadAllUnitOrderLines(fetchPage, 'uc-1', { maxPages: 0 }));
    expect(error.message).toMatch(/exceeded maxPages \(0\)/);
    expect(calls).toHaveLength(0);
  });

  it('accepts a live, non-aborted signal on the happy path', async () => {
    const controller = new AbortController();
    const { fetchPage } = pageFetcher([{ items: [line('o1')], nextToken: null }]);
    expect(await loadAllUnitOrderLines(fetchPage, 'uc-1', { signal: controller.signal })).toHaveLength(1);
  });

  it('rejects malformed pages loudly, one defect at a time', async () => {
    const cases: Array<[unknown, string]> = [
      [null, 'must be an object'],
      [42, 'must be an object'],
      [[], 'must be an object'],
      [{}, 'items must be an array'],
      [{ items: 'nope' }, 'items must be an array'],
      [{ items: [null] }, 'order line must be an object'],
      [{ items: ['str'] }, 'order line must be an object'],
      [{ items: [], nextToken: 42 }, 'nextToken must be a string'],
    ];

    for (const [page, message] of cases) {
      const fetchPage = async () => page as UnitOrderPageInput;
      await expect(loadAllUnitOrderLines(fetchPage, 'uc-1')).rejects.toThrow(message);
    }
  });
});

// ---------------------------------------------------------------------------
// buildShowAndSellReport — per-event rows, VOIDED exclusion, totals, exports
// ---------------------------------------------------------------------------

describe('buildShowAndSellReport', () => {
  /** Event with two Cash sales, one VOIDED Check sale, and an approved finalization. */
  function approvedEvent(): ShowAndSellEventInput {
    return event({
      sales: [
        sale({ saleId: 's1', paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash' }, totalCents: 1000 }),
        sale({ saleId: 's2', paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash' }, totalCents: 2000 }),
        sale({ saleId: 's3', paymentMethodSnapshot: { methodCode: 'CHECK', displayName: 'Check' }, totalCents: 500, status: 'VOIDED' }),
      ],
      finalizations: [
        finalization({
          finalizationId: 'fin-1',
          versionNumber: 2,
          wholePoolCents: 5000,
          cash: {
            calculatedExpectedCashCents: 5000,
            manualAdjustmentCents: 0,
            adjustedExpectedCashCents: 5000,
            actualCashCents: 4800,
            discrepancyCents: -200,
          },
          saleCount: 2,
          totalConfirmedMinutes: 90,
        }),
      ],
    });
  }

  it('summarizes an approved event, excluding VOIDED sales everywhere', () => {
    const report = buildShowAndSellReport(unitDataset({ events: [approvedEvent()] }));

    const row = report.events[0];
    expect(row.saleCount).toBe(2);
    expect(row.wholePoolCents).toBe(5000);
    expect(row.cashExpectedCents).toBe(5000);
    expect(row.actualCashCents).toBe(4800);
    expect(row.discrepancyCents).toBe(-200);
    expect(row.totalConfirmedMinutes).toBe(90);
    expect(row.approvedVersionNumber).toBe(2);
    // The VOIDED Check sale contributes nothing to the breakdown.
    expect(row.paymentMethodBreakdown).toEqual({ Cash: 3000 });
  });

  it('keeps screen data, CSV table, and XLSX sheets in exact cent parity', () => {
    const report = buildShowAndSellReport(unitDataset({ events: [approvedEvent()] }));
    const tableRow = report.table.rows[0];

    expect(report.totals).toEqual({ totalPoolCents: 5000, totalSalesCount: 2, totalConfirmedMinutes: 90 });
    // Money cells render the same integers through formatCents (screen -> CSV parity).
    expect(tableRow[6]).toBe(formatCents(report.events[0].wholePoolCents));
    expect(tableRow[6]).toBe('$50.00');
    expect(tableRow[7]).toBe('$50.00');
    expect(tableRow[8]).toBe('$48.00');
    expect(tableRow[9]).toBe('-$2.00');
    expect(tableRow[12]).toBe('Cash: $30.00');
    // The workbook's summary sheet carries the very same table.
    expect(report.sheets[0].name).toBe('Show & Sell Summary');
    expect(report.sheets[0].rows).toBe(report.table.rows);
    expect(report.sheets[1].rows).toEqual([['Total Pool', '$50.00'], ['Total Sales', 2], ['Confirmed Minutes', 90]]);
  });

  it('sorts multi-method breakdowns by display name', () => {
    const mixed = event({
      showAndSellId: 'event-3',
      sales: [
        sale({ saleId: 'm1', paymentMethodSnapshot: { methodCode: 'CHECK', displayName: 'Check' }, totalCents: 40 }),
        sale({ saleId: 'm2', paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash' }, totalCents: 60 }),
      ],
      approvedFinalizationId: null,
      finalizations: [],
    });
    const report = buildShowAndSellReport(unitDataset({ events: [mixed] }));
    expect(report.events[0].paymentMethodBreakdown).toEqual({ Check: 40, Cash: 60 });
    expect(report.table.rows[0][12]).toBe('Cash: $0.60; Check: $0.40');
  });

  it('reports zeros for events without an approved finalization', () => {
    const notFinalized = event({ approvedFinalizationId: null, finalizations: [], sales: [sale({ totalCents: 700 })] });
    // An approvedFinalizationId that matches no finalization in the history also reads as none.
    const dangling = event({ approvedFinalizationId: 'fin-x', finalizations: [finalization({ finalizationId: 'fin-1' })] });

    const report = buildShowAndSellReport(unitDataset({ events: [notFinalized, dangling] }));

    for (const row of report.events) {
      expect(row.wholePoolCents).toBe(0);
      expect(row.cashExpectedCents).toBe(0);
      expect(row.actualCashCents).toBe(0);
      expect(row.discrepancyCents).toBe(0);
      expect(row.totalConfirmedMinutes).toBe(0);
      expect(row.approvedVersionNumber).toBe(0);
    }
    expect(report.events[0].saleCount).toBe(1);
    expect(report.events[1].saleCount).toBe(1);
    expect(report.totals).toEqual({ totalPoolCents: 0, totalSalesCount: 2, totalConfirmedMinutes: 0 });
  });

  it('sums totals across events', () => {
    const second = event({
      showAndSellId: 'event-2',
      approvedFinalizationId: 'fin-2',
      sales: [sale({ saleId: 'x1', totalCents: 300 })],
      finalizations: [
        finalization({ finalizationId: 'fin-2', versionNumber: 1, wholePoolCents: 3000, saleCount: 1, totalConfirmedMinutes: 30 }),
      ],
    });
    const report = buildShowAndSellReport(unitDataset({ events: [approvedEvent(), second] }));

    expect(report.totals).toEqual({ totalPoolCents: 8000, totalSalesCount: 3, totalConfirmedMinutes: 120 });
    expect(report.events.map((row) => row.showAndSellId)).toEqual(['event-1', 'event-2']);
  });

  it('reconciles Expected Cash to adjustedExpectedCashCents when a manual cash adjustment exists', () => {
    const adjustedEvent = event({
      finalizations: [
        finalization({
          wholePoolCents: 5000,
          cash: {
            calculatedExpectedCashCents: 5000,
            manualAdjustmentCents: -300,
            adjustedExpectedCashCents: 4700,
            actualCashCents: 4500,
            discrepancyCents: -200,
          },
        }),
      ],
    });

    const report = buildShowAndSellReport(unitDataset({ events: [adjustedEvent] }));

    expect(report.events[0].cashExpectedCents).toBe(4700);
    expect(report.events[0].actualCashCents - report.events[0].cashExpectedCents).toBe(report.events[0].discrepancyCents);
    expect(report.table.rows[0][7]).toBe('$47.00');
    expect(report.table.rows[0][9]).toBe('-$2.00');
  });

  it('accumulates prototype-named payment methods safely via Map without prototype pollution', () => {
    const hostile = event({
      approvedFinalizationId: null,
      finalizations: [],
      sales: [
        sale({ saleId: 'p1', paymentMethodSnapshot: { methodCode: 'X', displayName: '__proto__' }, totalCents: 100 }),
        sale({ saleId: 'p2', paymentMethodSnapshot: { methodCode: 'X', displayName: '__proto__' }, totalCents: 50 }),
        sale({ saleId: 'p3', paymentMethodSnapshot: { methodCode: 'Y', displayName: 'constructor' }, totalCents: 200 }),
        sale({ saleId: 'p4', paymentMethodSnapshot: { methodCode: 'Z', displayName: 'toString' }, totalCents: 300 }),
      ],
    });

    const report = buildShowAndSellReport(unitDataset({ events: [hostile] }));
    const breakdown = report.events[0].paymentMethodBreakdown;

    expect(breakdown['__proto__']).toBe(150);
    expect(breakdown['constructor']).toBe(200);
    expect(breakdown['toString']).toBe(300);
    expect(Object.keys(breakdown).sort()).toEqual(['__proto__', 'constructor', 'toString']);
    expect(({} as Record<string, unknown>)['polluted']).toBeUndefined();
  });

  it('handles an empty event list', () => {
    const report = buildShowAndSellReport(unitDataset());
    expect(report.events).toEqual([]);
    expect(report.totals).toEqual({ totalPoolCents: 0, totalSalesCount: 0, totalConfirmedMinutes: 0 });
    expect(report.table.rows).toEqual([]);
    expect(report.sheets[0].rows).toEqual([]);
    expect(report.sheets[1].rows).toEqual([['Total Pool', '$0.00'], ['Total Sales', 0], ['Confirmed Minutes', 0]]);
  });
});

// ---------------------------------------------------------------------------
// buildSellerReport — per-scout union rows, order details, totals, exports
// ---------------------------------------------------------------------------

describe('buildSellerReport', () => {
  const aliceLines = [
    orderLine({ orderId: 'order-1', productName: 'Cookies', quantity: 2, fulfilledQuantity: 1, pricePerUnitCents: 500, subtotalCents: 1000 }),
    orderLine({ orderId: 'order-1', productId: 'prod-2', productName: 'Chips', quantity: 1, fulfilledQuantity: 0, pricePerUnitCents: 300, subtotalCents: 300 }),
    orderLine({ orderId: 'order-2', productName: 'Cookies', quantity: 1, fulfilledQuantity: 1, pricePerUnitCents: 500, subtotalCents: 500 }),
  ];
  const anonymousLine = orderLine({
    profileId: 'profile-3',
    sellerName: null,
    campaignId: 'campaign-3',
    orderId: 'order-3',
    quantity: 1,
    fulfilledQuantity: 1,
    pricePerUnitCents: 200,
    subtotalCents: 200,
  });
  const bobSummary = creditSummary({
    profileId: 'profile-2',
    sellerName: 'Bob',
    campaignId: 'campaign-2',
    approvedAmountCents: 500,
    entries: [],
  });

  function sellerDataset() {
    return unitDataset({
      creditSummaries: [creditSummary(), bobSummary],
    });
  }

  it('builds one row per scout from the union of order lines and credit summaries', () => {
    const report = buildSellerReport(sellerDataset(), [...aliceLines, anonymousLine]);

    const alice = report.scouts[0];
    expect(alice).toMatchObject({
      profileId: 'profile-1',
      sellerName: 'Alice',
      campaignId: 'campaign-1',
      individualOrderCount: 2,
      individualQuantity: 4,
      individualSalesCents: 1800,
      showAndSellApprovedCents: 1200,
      combinedTotalCents: 3000,
    });
    expect(alice.productQuantities).toEqual({ Cookies: 3, Chips: 1 });

    // A null seller name renders as the empty string (scouts come in
    // first-seen order: order lines first, then credit-only scouts).
    const anonymous = report.scouts[1];
    expect(anonymous.sellerName).toBe('');
    expect(anonymous.individualOrderCount).toBe(1);

    // Bob has credit but no order lines; he still gets a row.
    const bob = report.scouts[2];
    expect(bob).toMatchObject({
      profileId: 'profile-2',
      sellerName: 'Bob',
      individualOrderCount: 0,
      individualSalesCents: 0,
      showAndSellApprovedCents: 500,
      combinedTotalCents: 500,
    });
    expect(bob.productQuantities).toEqual({});
  });

  it('renders order detail rows with sale-time prices in cents', () => {
    const report = buildSellerReport(sellerDataset(), [...aliceLines, anonymousLine]);

    expect(report.orderDetails).toHaveLength(4);
    expect(report.orderDetails[0]).toEqual({
      orderId: 'order-1',
      sellerName: 'Alice',
      orderDate: '2026-02-01T12:00:00.000Z',
      productName: 'Cookies',
      quantity: 2,
      fulfilledQuantity: 1,
      pricePerUnitCents: 500,
      subtotalCents: 1000,
    });
    expect(report.orderDetails[3].sellerName).toBe('');
  });

  it('computes cross-scout totals and exact-cent table parity', () => {
    const report = buildSellerReport(sellerDataset(), [...aliceLines, anonymousLine]);

    expect(report.totals).toEqual({
      totalIndividualSalesCents: 2000,
      totalShowAndSellCents: 1700,
      grandTotalCents: 3700,
      totalOrders: 3,
      totalLines: 4,
    });
    expect(report.summaryTable.rows[0]).toEqual([
      'Alice',
      'campaign-1',
      2,
      4,
      formatCents(1800),
      formatCents(1200),
      formatCents(3000),
      'Chips: 1, Cookies: 3',
    ]);
    expect(report.summaryTable.rows[2][7]).toBe('');
    expect(report.summaryTable.rows[1][7]).toBe('Cookies: 1');
    expect(report.orderDetailsTable.rows[0][6]).toBe(formatCents(500));
    expect(report.orderDetailsTable.rows[0][7]).toBe(formatCents(1000));
    expect(report.sheets.map((sheet) => sheet.name)).toEqual(['Seller Summary', 'Order Details', 'Seller Totals']);
    expect(report.sheets[2].rows).toEqual([
      ['Individual Sales', '$20.00'],
      ['Show & Sell Approved', '$17.00'],
      ['Grand Total', '$37.00'],
      ['Orders', 3],
      ['Order Lines', 4],
    ]);
  });

  it('upgrades a null sellerName when a later line for the same scout carries a non-null name', () => {
    const lines = [
      orderLine({ orderId: 'o1', profileId: 'profile-9', sellerName: null, productName: '__proto__' }),
      orderLine({ orderId: 'o2', profileId: 'profile-9', sellerName: 'Late Name', productName: '__proto__' }),
      orderLine({ orderId: 'o3', profileId: 'profile-9', sellerName: null, productName: 'constructor' }),
      orderLine({ orderId: 'o4', profileId: 'profile-9', sellerName: 'Other Name', productName: 'constructor' }),
    ];

    const report = buildSellerReport(unitDataset(), lines);

    expect(report.scouts).toHaveLength(1);
    expect(report.scouts[0].sellerName).toBe('Late Name');
    expect(report.scouts[0].productQuantities['__proto__']).toBe(4);
    expect(report.scouts[0].productQuantities['constructor']).toBe(4);
    expect(Object.keys(report.scouts[0].productQuantities).sort()).toEqual(['__proto__', 'constructor']);
  });

  it('keeps a null sellerName empty when every line for the scout has a null name', () => {
    const lines = [
      orderLine({ orderId: 'o1', profileId: 'profile-9', sellerName: null }),
      orderLine({ orderId: 'o2', profileId: 'profile-9', sellerName: null }),
    ];

    const report = buildSellerReport(unitDataset(), lines);

    expect(report.scouts[0].sellerName).toBe('');
  });

  it('handles empty order lines and credit summaries', () => {
    const report = buildSellerReport(unitDataset(), []);
    expect(report.scouts).toEqual([]);
    expect(report.orderDetails).toEqual([]);
    expect(report.totals).toEqual({
      totalIndividualSalesCents: 0,
      totalShowAndSellCents: 0,
      grandTotalCents: 0,
      totalOrders: 0,
      totalLines: 0,
    });
    expect(report.summaryTable.rows).toEqual([]);
    expect(report.orderDetailsTable.rows).toEqual([]);
    expect(report.sheets[2].rows[0]).toEqual(['Individual Sales', '$0.00']);
  });

  it('includes joined roster members with zero orders and credits and upgrades null seller names', () => {
    const dataset = unitDataset({
      creditSummaries: [
        creditSummary({ profileId: 'profile-1', sellerName: 'Name From Credit', approvedAmountCents: 400 }),
      ],
      roster: [
        { profileId: 'profile-1', campaignId: 'campaign-1', sellerName: 'Name From Roster', status: 'ACTIVE' },
        { profileId: 'profile-2', campaignId: 'campaign-2', sellerName: 'Roster Name', status: 'ACTIVE' },
        { profileId: 'profile-3', campaignId: 'campaign-3', sellerName: 'Quiet Scout', status: 'ACTIVE' },
      ],
    });
    const lines = [
      orderLine({ profileId: 'profile-1', sellerName: null, campaignId: 'campaign-1', orderId: 'o1' }),
      orderLine({ profileId: 'profile-2', sellerName: null, campaignId: 'campaign-2', orderId: 'o2' }),
    ];

    const report = buildSellerReport(dataset, lines);

    expect(report.scouts).toHaveLength(3);
    expect(report.scouts[0]).toMatchObject({ profileId: 'profile-1', sellerName: 'Name From Credit', showAndSellApprovedCents: 400 });
    expect(report.scouts[1]).toMatchObject({ profileId: 'profile-2', sellerName: 'Roster Name', showAndSellApprovedCents: 0 });
    expect(report.scouts[2]).toMatchObject({
      profileId: 'profile-3',
      sellerName: 'Quiet Scout',
      campaignId: 'campaign-3',
      individualOrderCount: 0,
      individualQuantity: 0,
      individualSalesCents: 0,
      showAndSellApprovedCents: 0,
      combinedTotalCents: 0,
      productQuantities: {},
    });
  });
});

// ---------------------------------------------------------------------------
// buildInventoryAndCouncilReport — SS-SM-10 numerical oracle + custody groups
// ---------------------------------------------------------------------------

describe('buildInventoryAndCouncilReport', () => {
  /**
   * The SS-SM-10 base state: demand 10, withScout 2, physical 6, assigned 4,
   * unassigned 2, onOrder 3 -> physical need 4, after-assignments need 8.
   * (sellable = 6 - 0 = 6; unassigned = max(0, 6 - 4) = 2; demand = 8 + 2 = 10;
   * physical need = max(0, 10 - 6) = 4; after-assignments need = max(0, 10 - 2) = 8.)
   */
  const baseStored: StoredQuantities = {
    kernelPhysicalQty: 6,
    soldInPossessionQty: 0,
    assignedOpenQty: 4,
    withScoutQty: 2,
    councilOnOrderQty: 3,
    unfulfilledIndividualQty: 8,
    uncoveredWeOweQty: 2,
  };

  /** One kernel fulfillment: kernel stock -1 and one unit of individual demand fulfilled. */
  function afterKernelFulfill(stored: StoredQuantities): StoredQuantities {
    return { ...stored, kernelPhysicalQty: stored.kernelPhysicalQty - 1, unfulfilledIndividualQty: stored.unfulfilledIndividualQty - 1 };
  }

  /** One council-direct fulfillment: council on-order -1 and one uncovered we-owe unit covered. */
  function afterCouncilDirectFulfill(stored: StoredQuantities): StoredQuantities {
    return { ...stored, councilOnOrderQty: stored.councilOnOrderQty - 1, uncoveredWeOweQty: stored.uncoveredWeOweQty - 1 };
  }

  function primaryNeed(position: InventoryPositionInput, basis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS'): number {
    const report = buildInventoryAndCouncilReport(unitDataset({ inventoryPositions: [position], councilNeedBasis: basis }));
    return report.products[0].primaryCouncilNeed;
  }

  it('reports the SS-SM-10 base state: physical need 4, after-assignments need 8', () => {
    const position = derivedPosition(baseStored);

    // The derived fields match the oracle's inputs exactly.
    expect(position.actualCouncilDemandQty).toBe(10);
    expect(position.withScoutQty).toBe(2);
    expect(position.kernelPhysicalQty).toBe(6);
    expect(position.assignedOpenQty).toBe(4);
    expect(position.unassignedKernelQty).toBe(2);
    expect(position.councilOnOrderQty).toBe(3);
    expect(position.sellableKernelQty).toBe(6);
    expect(position.physicalStockCouncilNeed).toBe(4);
    expect(position.afterAssignmentsCouncilNeed).toBe(8);

    // The report's basis selection picks the right reading.
    expect(primaryNeed(position, 'PHYSICAL_STOCK')).toBe(4);
    expect(primaryNeed(position, 'AFTER_ASSIGNMENTS')).toBe(8);
  });

  it('stays at 4 & 8 after one kernel fulfillment', () => {
    const position = derivedPosition(afterKernelFulfill(baseStored));

    expect(position.kernelPhysicalQty).toBe(5);
    expect(position.sellableKernelQty).toBe(5);
    expect(position.unassignedKernelQty).toBe(1);
    expect(position.actualCouncilDemandQty).toBe(9);
    expect(position.physicalStockCouncilNeed).toBe(4);
    expect(position.afterAssignmentsCouncilNeed).toBe(8);

    expect(primaryNeed(position, 'PHYSICAL_STOCK')).toBe(4);
    expect(primaryNeed(position, 'AFTER_ASSIGNMENTS')).toBe(8);
  });

  it('drops to 3 & 7 after one council-direct fulfillment', () => {
    // Sequential after the kernel fulfillment: on-order 3 -> 2, uncovered we-owe 2 -> 1.
    const position = derivedPosition(afterCouncilDirectFulfill(afterKernelFulfill(baseStored)));

    expect(position.councilOnOrderQty).toBe(2);
    expect(position.actualCouncilDemandQty).toBe(8);
    expect(position.physicalStockCouncilNeed).toBe(3);
    expect(position.afterAssignmentsCouncilNeed).toBe(7);

    expect(primaryNeed(position, 'PHYSICAL_STOCK')).toBe(3);
    expect(primaryNeed(position, 'AFTER_ASSIGNMENTS')).toBe(7);
  });

  it('preserves every integer position field and adds the primary need', () => {
    const position = derivedPosition(baseStored);
    const report = buildInventoryAndCouncilReport(unitDataset({ inventoryPositions: [position] }));
    const row = report.products[0];

    expect(row).toMatchObject({
      productId: 'prod-1',
      productName: 'Cookies',
      kernelPhysicalQty: 6,
      soldInPossessionQty: 0,
      sellableKernelQty: 6,
      assignedOpenQty: 4,
      unassignedKernelQty: 2,
      assignmentOverageQty: 0,
      withScoutQty: 2,
      totalUnitOwnedUndeliveredQty: 8,
      councilOnOrderQty: 3,
      unfulfilledIndividualQty: 8,
      uncoveredWeOweQty: 2,
      actualCouncilDemandQty: 10,
      physicalStockCouncilNeed: 4,
      afterAssignmentsCouncilNeed: 8,
      version: 1,
      primaryCouncilNeed: 4,
    });
    expect(report.primaryBasis).toBe('PHYSICAL_STOCK');
    // The inventory table carries every integer field plus the primary need.
    expect(report.inventoryTable.rows[0]).toEqual([
      'prod-1',
      'Cookies',
      6,
      0,
      6,
      4,
      2,
      0,
      2,
      8,
      3,
      8,
      2,
      10,
      4,
      8,
      1,
      4,
    ]);
    expect(report.sheets.map((sheet) => sheet.name)).toEqual(['Inventory & Council', 'Scout Custody']);
  });

  it('groups custody balances per scout and flattens them for the table', () => {
    const balances = [
      custodyBalance(),
      custodyBalance({ productId: 'prod-2', productName: 'Chips', withScoutQty: 2 }),
      custodyBalance({ profileId: 'profile-2', sellerName: null, campaignId: 'campaign-2', productId: 'prod-1', withScoutQty: 1 }),
    ];
    const report = buildInventoryAndCouncilReport(unitDataset({ scoutCustody: balances }));

    expect(report.custody).toEqual([
      { profileId: 'profile-1', sellerName: 'Alice', campaignId: 'campaign-1', totalQty: 5, items: [
        { productId: 'prod-1', productName: 'Cookies', withScoutQty: 3 },
        { productId: 'prod-2', productName: 'Chips', withScoutQty: 2 },
      ] },
      { profileId: 'profile-2', sellerName: '', campaignId: 'campaign-2', totalQty: 1, items: [
        { productId: 'prod-1', productName: 'Cookies', withScoutQty: 1 },
      ] },
    ]);
    expect(report.custodyTable.rows).toEqual([
      ['Alice', 'campaign-1', 'Cookies', 3],
      ['Alice', 'campaign-1', 'Chips', 2],
      ['', 'campaign-2', 'Cookies', 1],
    ]);
  });

  it('handles an empty inventory snapshot', () => {
    const report = buildInventoryAndCouncilReport(unitDataset());
    expect(report.products).toEqual([]);
    expect(report.custody).toEqual([]);
    expect(report.inventoryTable.rows).toEqual([]);
    expect(report.custodyTable.rows).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// buildWeOweReport — status filter, quantities, totals, exports
// ---------------------------------------------------------------------------

describe('buildWeOweReport', () => {
  const openObligation = obligation();
  const closedObligation = obligation({
    weOweId: 'we-owe-2',
    buyerName: 'Buyer Two',
    productId: 'prod-2',
    productNameSnapshot: 'Chips',
    originalQty: 1,
    fulfilledQty: 1,
    remainingQty: 0,
    reservedQty: 0,
    uncoveredQty: 0,
    totalValueCents: 500,
    status: 'CLOSED',
    closeReason: 'FULFILLED',
  });

  function obligationDataset() {
    return unitDataset({ weOweObligations: [openObligation, closedObligation] });
  }

  it('reports every obligation by default with summary totals', () => {
    const report = buildWeOweReport(obligationDataset());

    expect(report.rows).toHaveLength(2);
    expect(report.totals).toEqual({
      openCount: 1,
      closedCount: 1,
      totalRemainingQty: 2,
      totalUncoveredQty: 1,
      totalValueCents: 1500,
    });
    // The open obligation's null close reason renders empty; the closed one keeps its reason.
    expect(report.table.rows[0][11]).toBe(formatCents(1000));
    expect(report.table.rows[0][12]).toBe('OPEN');
    expect(report.table.rows[0][13]).toBe('');
    expect(report.table.rows[1][11]).toBe(formatCents(500));
    expect(report.table.rows[1][12]).toBe('CLOSED');
    expect(report.table.rows[1][13]).toBe('FULFILLED');
    expect(report.sheets[1].rows).toEqual([
      ['Open Obligations', 1],
      ['Closed Obligations', 1],
      ['Remaining Qty', 2],
      ['Uncovered Qty', 1],
      ['Total Value', '$15.00'],
    ]);
  });

  it('filters to OPEN obligations only', () => {
    const report = buildWeOweReport(obligationDataset(), 'OPEN');

    expect(report.rows.map((row) => row.weOweId)).toEqual(['we-owe-1']);
    expect(report.totals).toEqual({
      openCount: 1,
      closedCount: 0,
      totalRemainingQty: 2,
      totalUncoveredQty: 1,
      totalValueCents: 1000,
    });
  });

  it('filters to CLOSED obligations only', () => {
    const report = buildWeOweReport(obligationDataset(), 'CLOSED');

    expect(report.rows.map((row) => row.weOweId)).toEqual(['we-owe-2']);
    expect(report.totals).toEqual({
      openCount: 0,
      closedCount: 1,
      totalRemainingQty: 0,
      totalUncoveredQty: 0,
      totalValueCents: 500,
    });
    expect(report.table.rows[0][11]).toBe(formatCents(report.totals.totalValueCents));
  });

  it('keeps every screen field on each row', () => {
    const report = buildWeOweReport(obligationDataset());
    expect(report.rows[0]).toEqual({
      weOweId: 'we-owe-1',
      buyerName: 'Buyer One',
      showAndSellId: 'event-1',
      locationName: 'Community center',
      productId: 'prod-1',
      productName: 'Cookies',
      originalQty: 2,
      fulfilledQty: 0,
      cancelledQty: 0,
      remainingQty: 2,
      reservedQty: 1,
      uncoveredQty: 1,
      totalValueCents: 1000,
      status: 'OPEN',
      closeReason: null,
    });
  });

  it('handles an empty obligation list', () => {
    const report = buildWeOweReport(unitDataset());
    expect(report.rows).toEqual([]);
    expect(report.totals).toEqual({
      openCount: 0,
      closedCount: 0,
      totalRemainingQty: 0,
      totalUncoveredQty: 0,
      totalValueCents: 0,
    });
    expect(report.table.rows).toEqual([]);
    expect(report.sheets[1].rows[4]).toEqual(['Total Value', '$0.00']);
  });
});

// ---------------------------------------------------------------------------
// buildScoutCampaignReport — participant-safe summary and sheets
// ---------------------------------------------------------------------------

describe('buildScoutCampaignReport', () => {
  const orders = [
    scoutOrder({ orderId: 'order-1', totalAmountCents: 1800 }),
    scoutOrder({ orderId: 'order-2', totalAmountCents: 800 }),
  ];

  /**
   * A joined campaign with participant-safe credits, one pending allocation,
   * two custody scopes, and two commitments — one with a slot label, one
   * without — and NO finalization IDs anywhere (SEC-PARTICIPANT-PROJECTION).
   */
  function scoutCampaignDataset(): ScoutCampaignDatasetInput {
    return scoutDataset({
      sellerName: 'Alice',
      approvedCreditTotalCents: 1200,
      approvedCredits: [
        { showAndSellId: 'event-1', locationName: 'Community center', startAt: '2026-01-01T09:00:00.000Z', endAt: '2026-01-01T17:00:00.000Z', amountCents: 700, actualMinutes: 40 },
        { showAndSellId: 'event-2', locationName: 'School gym', startAt: '2026-02-01T09:00:00.000Z', endAt: '2026-02-01T17:00:00.000Z', amountCents: 500, actualMinutes: 20 },
      ],
      pendingAllocations: [
        { showAndSellId: 'event-1', locationName: 'Community center', startAt: '2026-01-01T09:00:00.000Z', endAt: '2026-01-01T17:00:00.000Z', effectiveStatus: 'FINALIZED', actualMinutes: 40 },
      ],
      custodyScopes: [
        { productId: 'prod-1', productName: 'Cookies', withScoutQty: 3 },
        { productId: 'prod-2', productName: 'Chips', withScoutQty: 2 },
      ],
      commitments: [
        { showAndSellId: 'event-1', slotId: 'slot-1', slotLabel: 'Morning shift', locationName: 'Community center', unitDisplayName: 'Kernel Unit 1', unitTimezone: 'America/Chicago', startAt: '2026-01-01T09:00:00.000Z', endAt: '2026-01-01T13:00:00.000Z', actualMinutes: 30, status: 'ACTIVE' },
        { showAndSellId: 'event-2', slotId: 'slot-2', locationName: 'School gym', unitDisplayName: 'Kernel Unit 1', unitTimezone: 'America/Chicago', startAt: '2026-02-01T09:00:00.000Z', endAt: '2026-02-01T17:00:00.000Z', actualMinutes: 10, status: 'CANCELLED' },
      ],
    });
  }

  it('takes the generated scout dataset shape with zero casts (SEC-PARTICIPANT-PROJECTION 1:1 alignment)', () => {
    // Typed as the GENERATED query shape — extra fields (__typename, version,
    // updatedAt, snapshotAt, opportunities) and all — and passed straight
    // into the builder: tsc proves the assignment needs no casts.
    const generated: GqlScoutCampaignDatasetQuery['scoutCampaignDataset'] = {
      profileId: 'profile-1',
      sellerName: 'Alice',
      campaignId: 'campaign-1',
      campaignName: 'Fall 2026',
      campaignYear: 2026,
      isJoinedToUnitCampaign: true,
      unitId: 'unit-1',
      unitDisplayName: 'Kernel Unit 1',
      unitTimezone: 'America/Chicago',
      unitCampaignId: 'uc-1',
      unitCampaignName: 'Unit Fall 2026',
      approvedCreditTotalCents: 700,
      snapshotAt: '2026-01-03T00:00:00.000Z',
      custodyScopes: [
        { __typename: 'ParticipantCustodyBalance', productId: 'prod-1', productName: 'Cookies', withScoutQty: 3, version: 1, updatedAt: '2026-01-01T00:00:00.000Z' },
      ],
      opportunities: [],
      commitments: [
        { __typename: 'ParticipantCommitment', showAndSellId: 'event-1', slotId: 'slot-1', slotLabel: 'Morning shift', locationName: 'Community center', address: null, unitDisplayName: 'Kernel Unit 1', unitTimezone: 'America/Chicago', startAt: '2026-01-01T09:00:00.000Z', endAt: '2026-01-01T13:00:00.000Z', actualMinutes: 30, status: 'ACTIVE' },
      ],
      approvedCredits: [
        { __typename: 'ParticipantApprovedCredit', showAndSellId: 'event-1', locationName: 'Community center', startAt: '2026-01-01T09:00:00.000Z', endAt: '2026-01-01T17:00:00.000Z', amountCents: 700, actualMinutes: 40 },
      ],
      pendingAllocations: [
        { __typename: 'ParticipantPendingAllocation', showAndSellId: 'event-1', locationName: 'Community center', startAt: '2026-01-01T09:00:00.000Z', endAt: '2026-01-01T17:00:00.000Z', effectiveStatus: 'FINALIZED', actualMinutes: 40 },
      ],
    };

    const report = buildScoutCampaignReport(generated, []);
    expect(report.summary.sellerName).toBe('Alice');
    expect(report.summary.approvedCreditTotalCents).toBe(700);
    expect(report.summary.combinedTotalCents).toBe(700);
    expect(report.sheets[1].rows).toEqual([['Community center', '2026-01-01T09:00:00.000Z', '$7.00', 40]]);
    expect(report.sheets[4].rows).toEqual([['Community center', 'Morning shift', '2026-01-01T09:00:00.000Z', '2026-01-01T13:00:00.000Z', 30]]);
  });

  it('builds the participant-safe summary from orders and the dataset', () => {
    const report = buildScoutCampaignReport(scoutCampaignDataset(), orders);
    const summary = report.summary;

    expect(summary.profileId).toBe('profile-1');
    expect(summary.sellerName).toBe('Alice');
    expect(summary.campaignId).toBe('campaign-1');
    expect(summary.campaignName).toBe('Fall 2026');
    expect(summary.campaignYear).toBe(2026);
    expect(summary.isJoinedToUnitCampaign).toBe(true);
    expect(summary.unitCampaignId).toBe('uc-1');
    expect(summary.unitCampaignName).toBe('Unit Fall 2026');
    expect(summary.individualOrderCount).toBe(2);
    expect(summary.individualSalesCents).toBe(2600);
    expect(summary.approvedCreditTotalCents).toBe(1200);
    expect(summary.combinedTotalCents).toBe(3800);

    // The four participant-safe detail lists ride through unchanged.
    const dataset = scoutCampaignDataset();
    expect(summary.approvedCredits).toEqual(dataset.approvedCredits);
    expect(summary.pendingAllocations).toEqual(dataset.pendingAllocations);
    expect(summary.custodyScopes).toEqual(dataset.custodyScopes);
    expect(summary.commitments).toEqual(dataset.commitments);
  });

  it('renders a null seller name empty and null unit-campaign pointers as null', () => {
    const unjoined = scoutDataset({
      sellerName: null,
      isJoinedToUnitCampaign: false,
      unitId: null,
      unitDisplayName: null,
      unitTimezone: null,
      unitCampaignId: null,
      unitCampaignName: null,
    });
    const report = buildScoutCampaignReport(unjoined, []);
    const summary = report.summary;

    expect(summary.sellerName).toBe('');
    expect(summary.unitCampaignId).toBe(null);
    expect(summary.unitCampaignName).toBe(null);
    expect(summary.isJoinedToUnitCampaign).toBe(false);
    expect(summary.combinedTotalCents).toBe(0);
  });

  it('writes the five participant-safe sheets with formatCents money cells', () => {
    const report = buildScoutCampaignReport(scoutCampaignDataset(), orders);

    expect(report.sheets.map((sheet) => sheet.name)).toEqual([
      'Scout Campaign Summary',
      'Approved Credits',
      'Pending Show & Sell',
      'Custody Scopes',
      'Commitments',
    ]);
    expect(report.sheets[0].headers).toEqual(['Metric', 'Value']);
    expect(report.sheets[0].rows).toEqual([
      ['Seller', 'Alice'],
      ['Campaign', 'Fall 2026'],
      ['Individual Orders', 2],
      ['Individual Sales', formatCents(2600)],
      ['Approved Credits', formatCents(1200)],
      ['Combined Total', formatCents(3800)],
    ]);
    expect(report.sheets[0].rows[3]).toEqual(['Individual Sales', '$26.00']);
    // The credit sheet has NO Finalization column: event, date, credit, minutes.
    expect(report.sheets[1].headers).toEqual(['Show & Sell Event', 'Date', 'Credit', 'Minutes']);
    expect(report.sheets[1].rows).toEqual([
      ['Community center', '2026-01-01T09:00:00.000Z', '$7.00', 40],
      ['School gym', '2026-02-01T09:00:00.000Z', '$5.00', 20],
    ]);
    expect(report.sheets[2].headers).toEqual(['Show & Sell Event', 'Date', 'Status', 'Confirmed Minutes']);
    expect(report.sheets[2].rows).toEqual([['Community center', '2026-01-01T09:00:00.000Z', 'FINALIZED', 40]]);
    expect(report.sheets[3].headers).toEqual(['Product', 'In Custody']);
    expect(report.sheets[3].rows).toEqual([['Cookies', 3], ['Chips', 2]]);
    // The slot column shows the slot's label when it has one, else its formatted
    // time window in the unit's timezone — never the raw slot id.
    expect(report.sheets[4].headers).toEqual(['Location', 'Slot', 'Start', 'End', 'Minutes Logged']);
    expect(report.sheets[4].rows).toEqual([
      ['Community center', 'Morning shift', '2026-01-01T09:00:00.000Z', '2026-01-01T13:00:00.000Z', 30],
      ['School gym', 'Feb 1, 2026, 3:00 AM – 11:00 AM', '2026-02-01T09:00:00.000Z', '2026-02-01T17:00:00.000Z', 10],
    ]);
  });

  it('renders a null or blank commitment slot label as the formatted window, never the raw slot id', () => {
    const report = buildScoutCampaignReport(
      scoutDataset({
        commitments: [
          { showAndSellId: 'event-1', slotId: 'slot-null', slotLabel: null, locationName: 'North hall', unitDisplayName: 'Kernel Unit 1', unitTimezone: 'America/Chicago', startAt: '2026-02-01T09:00:00.000Z', endAt: '2026-02-01T17:00:00.000Z', actualMinutes: 30, status: 'ACTIVE' },
          { showAndSellId: 'event-2', slotId: 'slot-blank', slotLabel: '   ', locationName: 'South hall', unitDisplayName: 'Kernel Unit 1', unitTimezone: 'America/Chicago', startAt: '2026-02-01T09:00:00.000Z', endAt: '2026-02-01T17:00:00.000Z', actualMinutes: 10, status: 'ACTIVE' },
          { showAndSellId: 'event-3', slotId: 'slot-no-window', slotLabel: null, locationName: 'West hall', unitDisplayName: 'Kernel Unit 1', unitTimezone: 'America/Chicago', startAt: '', endAt: '', actualMinutes: 0, status: 'ACTIVE' },
        ],
      }),
      [],
    );
    // 09:00Z–17:00Z = 3:00–11:00 AM CST (Feb 1 = CST, before the March DST change).
    // Both label-less slots render their window in the slot column, never the raw UUID;
    // slotId is only used when both label and window instants are absent.
    expect(report.sheets[4].rows).toEqual([
      ['North hall', 'Feb 1, 2026, 3:00 AM – 11:00 AM', '2026-02-01T09:00:00.000Z', '2026-02-01T17:00:00.000Z', 30],
      ['South hall', 'Feb 1, 2026, 3:00 AM – 11:00 AM', '2026-02-01T09:00:00.000Z', '2026-02-01T17:00:00.000Z', 10],
      ['West hall', 'slot-no-window', '', '', 0],
    ]);
  });

  it('carries no finalization ID anywhere in the summary, headers, or cells (SEC-PARTICIPANT-PROJECTION)', () => {
    const report = buildScoutCampaignReport(scoutCampaignDataset(), orders);
    const serialized = JSON.stringify(report);

    expect(serialized).not.toMatch(/finalization/i);
    for (const sheet of report.sheets) {
      expect(sheet.headers).not.toContain('Finalization');
      for (const row of sheet.rows) {
        expect(row).not.toContain('fin-');
      }
    }
  });

  it('handles an empty dataset and empty orders', () => {
    const report = buildScoutCampaignReport(scoutDataset(), []);
    const summary = report.summary;

    expect(summary.individualOrderCount).toBe(0);
    expect(summary.individualSalesCents).toBe(0);
    expect(summary.approvedCreditTotalCents).toBe(0);
    expect(summary.combinedTotalCents).toBe(0);
    expect(summary.approvedCredits).toEqual([]);
    expect(summary.pendingAllocations).toEqual([]);
    expect(summary.custodyScopes).toEqual([]);
    expect(summary.commitments).toEqual([]);
    expect(report.sheets[0].rows[3]).toEqual(['Individual Sales', '$0.00']);
    expect(report.sheets[1].rows).toEqual([]);
    expect(report.sheets[2].rows).toEqual([]);
    expect(report.sheets[3].rows).toEqual([]);
    expect(report.sheets[4].rows).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// adaptUnitCampaignDataset — the flat GraphQL dataset, regrouped and normalized
// ---------------------------------------------------------------------------

/** The flat unit campaign dataset exactly as the generated query returns it. */
type RawUnitDataset = GqlUnitCampaignDatasetQuery['unitCampaignDataset'];
type RawEvent = RawUnitDataset['events'][number];
type RawSale = RawUnitDataset['sales'][number];
type RawSignup = RawUnitDataset['signups'][number];
type RawFinalization = RawUnitDataset['finalizations'][number];
type RawCustodyBalance = RawUnitDataset['custodyBalances'][number];
type RawInventoryPosition = RawUnitDataset['inventoryPositions'][number];
type RawCreditSummary = RawUnitDataset['creditSummaries'][number];
type RawWeOweObligation = RawUnitDataset['weOweObligations'][number];

function rawEvent(overrides: Partial<RawEvent> = {}): RawEvent {
  return {
    showAndSellId: 'event-1',
    unitId: 'unit-1',
    unitCampaignId: 'uc-1',
    locationName: 'Community center',
    startAt: '2026-01-01T09:00:00.000Z',
    endAt: '2026-01-01T17:00:00.000Z',
    status: 'FINALIZED',
    effectiveStatus: 'FINALIZED',
    splitMethod: 'TIME_WORKED',
    weOweEnabled: false,
    productIds: ['prod-1'],
    approvedFinalizationId: 'fin-1',
    version: 1,
    createdAt: '2025-12-01T00:00:00.000Z',
    updatedAt: '2026-01-02T00:00:00.000Z',
    roundingDraft: [],
    slots: [],
    ...overrides,
  };
}

function rawSale(overrides: Partial<RawSale> = {}): RawSale {
  return {
    saleId: 'sale-1',
    showAndSellId: 'event-1',
    unitCampaignId: 'uc-1',
    saleAt: '2026-01-01T10:00:00.000Z',
    status: 'ACTIVE',
    revision: 1,
    totalCents: 1000,
    enteredByAccountId: 'account-1',
    version: 1,
    createdAt: '2026-01-01T10:00:00.000Z',
    updatedAt: '2026-01-01T10:00:00.000Z',
    paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash' },
    lineItems: [
      { lineItemId: 'line-1', productId: 'prod-1', productNameSnapshot: 'Cookies', unitPriceCentsSnapshot: 500, immediateQty: 2, weOweQty: 0, subtotalCents: 1000 },
    ],
    priorRevisions: [],
    ...overrides,
  };
}

function rawSignup(overrides: Partial<RawSignup> = {}): RawSignup {
  return {
    showAndSellId: 'event-1',
    slotId: 'slot-1',
    unitCampaignId: 'uc-1',
    profileId: 'profile-1',
    sellerName: 'Alice',
    campaignId: 'campaign-1',
    status: 'ACTIVE',
    actualMinutes: 30,
    version: 1,
    createdAt: '2025-12-15T00:00:00.000Z',
    updatedAt: '2025-12-15T00:00:00.000Z',
    ...overrides,
  };
}

function rawFinalization(overrides: Partial<RawFinalization> = {}): RawFinalization {
  return {
    finalizationId: 'fin-1',
    showAndSellId: 'event-1',
    unitCampaignId: 'uc-1',
    versionNumber: 1,
    status: 'APPROVED',
    sourceEventVersion: 2,
    wholePoolCents: 5000,
    splitMethod: 'TIME_WORKED',
    saleCount: 2,
    totalConfirmedMinutes: 60,
    approvedByAccountId: 'account-1',
    approvedAt: '2026-01-02T12:00:00.000Z',
    cash: {
      calculatedExpectedCashCents: 5000,
      manualAdjustmentCents: 0,
      adjustedExpectedCashCents: 5000,
      actualCashCents: 5000,
      discrepancyCents: 0,
    },
    returnLines: [],
    credits: [],
    warnings: [],
    ...overrides,
  };
}

function rawCustodyBalance(overrides: Partial<RawCustodyBalance> = {}): RawCustodyBalance {
  return {
    unitCampaignId: 'uc-1',
    profileId: 'profile-1',
    sellerName: 'Alice',
    campaignId: 'campaign-1',
    productId: 'prod-1',
    productName: 'Cookies',
    withScoutQty: 3,
    version: 1,
    updatedAt: '2026-01-01T00:00:00.000Z',
    ...overrides,
  };
}

function rawPosition(overrides: Partial<RawInventoryPosition> = {}): RawInventoryPosition {
  return {
    productId: 'prod-1',
    productName: 'Cookies',
    kernelPhysicalQty: 6,
    soldInPossessionQty: 0,
    sellableKernelQty: 6,
    assignedOpenQty: 4,
    unassignedKernelQty: 2,
    assignmentOverageQty: 0,
    withScoutQty: 2,
    totalUnitOwnedUndeliveredQty: 8,
    councilOnOrderQty: 3,
    unfulfilledIndividualQty: 8,
    uncoveredWeOweQty: 2,
    actualCouncilDemandQty: 10,
    physicalStockCouncilNeed: 4,
    afterAssignmentsCouncilNeed: 8,
    version: 1,
    ...overrides,
  };
}

function rawCreditSummary(overrides: Partial<RawCreditSummary> = {}): RawCreditSummary {
  return {
    unitCampaignId: 'uc-1',
    campaignId: 'campaign-1',
    profileId: 'profile-1',
    sellerName: 'Alice',
    approvedAmountCents: 1200,
    version: 1,
    entries: [{ showAndSellId: 'event-1', finalizationId: 'fin-1', amountCents: 1200, actualMinutes: 60 }],
    ...overrides,
  };
}

function rawObligation(overrides: Partial<RawWeOweObligation> = {}): RawWeOweObligation {
  return {
    weOweId: 'we-owe-1',
    unitId: 'unit-1',
    unitCampaignId: 'uc-1',
    showAndSellId: 'event-1',
    locationName: 'Community center',
    saleId: 'sale-1',
    lineItemId: 'line-1',
    productId: 'prod-1',
    productNameSnapshot: 'Cookies',
    unitPriceCentsSnapshot: 500,
    buyerName: 'Buyer One',
    originalQty: 2,
    fulfilledQty: 0,
    cancelledQty: 0,
    remainingQty: 2,
    reservedQty: 1,
    uncoveredQty: 1,
    totalValueCents: 1000,
    status: 'OPEN',
    version: 1,
    createdAt: '2026-01-01T10:00:00.000Z',
    updatedAt: '2026-01-01T10:00:00.000Z',
    fulfillments: [],
    ...overrides,
  };
}

function rawDataset(overrides: Partial<RawUnitDataset> = {}): RawUnitDataset {
  return {
    unitId: 'unit-1',
    unitDisplayName: 'Kernel Unit 1',
    unitType: 'SMALL',
    unitNumber: 1,
    city: 'Springfield',
    state: 'IL',
    unitTimezone: 'America/Chicago',
    splitDefault: 'TIME_WORKED',
    councilNeedBasis: 'PHYSICAL_STOCK',
    unitCampaignId: 'uc-1',
    campaignName: 'Fall 2026',
    campaignYear: 2026,
    isActive: true,
    catalogId: 'catalog-1',
    snapshotAt: '2026-01-03T00:00:00.000Z',
    catalogProducts: [],
    roster: [],
    inventoryPositions: [],
    custodyBalances: [],
    events: [],
    allocations: [],
    signups: [],
    sales: [],
    finalizations: [],
    weOweObligations: [],
    creditSummaries: [],
    ...overrides,
  };
}

describe('adaptUnitCampaignDataset', () => {
  /**
   * A flat dataset: three events — event-1 with two sales, two signups, and
   * two finalizations; event-2 with one sale, one signup, and one
   * finalization carrying two credits; event-3 with nothing at all — plus
   * custody balances, positions, credit summaries, and obligations that
   * exercise both sides of every nullable-field normalization.
   */
  function flatDataset(): RawUnitDataset {
    return rawDataset({
      events: [
        rawEvent(),
        rawEvent({ showAndSellId: 'event-2', locationName: 'School gym', status: 'SCHEDULED', effectiveStatus: 'SCHEDULED', approvedFinalizationId: null }),
        rawEvent({ showAndSellId: 'event-3', locationName: 'Library', status: 'CANCELLED', effectiveStatus: 'CANCELLED', approvedFinalizationId: null }),
      ],
      sales: [
        rawSale(),
        rawSale({ saleId: 'sale-2', paymentMethodSnapshot: { methodCode: 'CHECK', displayName: 'Check', otherDetails: 'Blue check' }, totalCents: 2000 }),
        rawSale({ saleId: 'sale-3', showAndSellId: 'event-2', totalCents: 700 }),
      ],
      signups: [
        rawSignup(),
        rawSignup({ profileId: 'profile-2', sellerName: null, slotId: 'slot-2', actualMinutes: 20 }),
        rawSignup({ showAndSellId: 'event-2', profileId: 'profile-3', sellerName: 'Carol', slotId: 'slot-3', actualMinutes: 15 }),
      ],
      finalizations: [
        rawFinalization(),
        rawFinalization({
          finalizationId: 'fin-2',
          showAndSellId: 'event-2',
          versionNumber: 2,
          status: 'SUSPENDED',
          wholePoolCents: 700,
          saleCount: 1,
          totalConfirmedMinutes: 15,
          cash: { calculatedExpectedCashCents: 700, manualAdjustmentCents: 0, adjustedExpectedCashCents: 700, actualCashCents: 690, discrepancyCents: -10 },
          credits: [
            { profileId: 'profile-2', campaignId: 'campaign-2', actualMinutes: 20, baseShareCents: 400, roundingCents: 0, totalCreditCents: 400 },
            { profileId: 'profile-3', sellerName: 'Carol', campaignId: 'campaign-3', actualMinutes: 15, baseShareCents: 300, roundingCents: 0, totalCreditCents: 300 },
          ],
        }),
        rawFinalization({ finalizationId: 'fin-3', showAndSellId: 'event-1', versionNumber: 2, status: 'SUPERSEDED', saleCount: 0, totalConfirmedMinutes: 0 }),
      ],
      custodyBalances: [
        rawCustodyBalance(),
        rawCustodyBalance({ profileId: 'profile-2', sellerName: null, productId: 'prod-2', productName: 'Chips', withScoutQty: 1 }),
      ],
      inventoryPositions: [
        rawPosition({ updatedAt: '2026-01-02T00:00:00.000Z' }),
        rawPosition({ productId: 'prod-2', productName: 'Chips' }),
      ],
      creditSummaries: [
        rawCreditSummary(),
        rawCreditSummary({ profileId: 'profile-2', sellerName: null, campaignId: 'campaign-2', approvedAmountCents: 400, entries: [{ showAndSellId: 'event-2', finalizationId: 'fin-2', amountCents: 400, actualMinutes: 20 }] }),
      ],
      weOweObligations: [
        rawObligation(),
        rawObligation({ weOweId: 'we-owe-2', status: 'CLOSED', closeReason: 'FULFILLED', fulfilledQty: 2, remainingQty: 0, reservedQty: 0, uncoveredQty: 0, totalValueCents: 1000 }),
      ],
    });
  }

  it('groups the flat sales, signups, and finalizations onto each event by showAndSellId', () => {
    const adapted = adaptUnitCampaignDataset(flatDataset());

    expect(adapted.events.map((event) => event.showAndSellId)).toEqual(['event-1', 'event-2', 'event-3']);
    const [first, second, third] = adapted.events;
    expect(first.sales.map((sale) => sale.saleId)).toEqual(['sale-1', 'sale-2']);
    expect(first.signups.map((signup) => signup.profileId)).toEqual(['profile-1', 'profile-2']);
    expect(first.finalizations.map((finalization) => finalization.finalizationId)).toEqual(['fin-1', 'fin-3']);
    expect(second.sales.map((sale) => sale.saleId)).toEqual(['sale-3']);
    expect(second.signups.map((signup) => signup.profileId)).toEqual(['profile-3']);
    expect(second.finalizations.map((finalization) => finalization.finalizationId)).toEqual(['fin-2']);
    // The empty event gets empty lists everywhere.
    expect(third.sales).toEqual([]);
    expect(third.signups).toEqual([]);
    expect(third.finalizations).toEqual([]);
  });

  it('maps sale, signup, and finalization fields and normalizes the nullables to string | null', () => {
    const adapted = adaptUnitCampaignDataset(flatDataset());
    const first = adapted.events[0];

    expect(first.sales[0]).toEqual({
      saleId: 'sale-1',
      showAndSellId: 'event-1',
      saleAt: '2026-01-01T10:00:00.000Z',
      status: 'ACTIVE',
      paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash', otherDetails: null },
      lineItems: [{ lineItemId: 'line-1', productId: 'prod-1', productNameSnapshot: 'Cookies', unitPriceCentsSnapshot: 500, immediateQty: 2, weOweQty: 0, subtotalCents: 1000 }],
      totalCents: 1000,
    });
    // A present otherDetails stays; an absent one normalizes to null.
    expect(first.sales[1].paymentMethodSnapshot).toEqual({ methodCode: 'CHECK', displayName: 'Check', otherDetails: 'Blue check' });

    expect(first.signups[0]).toEqual({ profileId: 'profile-1', sellerName: 'Alice', slotId: 'slot-1', status: 'ACTIVE', actualMinutes: 30 });
    expect(first.signups[1].sellerName).toBe(null);

    expect(first.finalizations[0]).toEqual({
      finalizationId: 'fin-1',
      versionNumber: 1,
      status: 'APPROVED',
      wholePoolCents: 5000,
      cash: { calculatedExpectedCashCents: 5000, manualAdjustmentCents: 0, adjustedExpectedCashCents: 5000, actualCashCents: 5000, discrepancyCents: 0 },
      saleCount: 2,
      totalConfirmedMinutes: 60,
      credits: [],
    });
    expect(first.finalizations[1].status).toBe('SUPERSEDED');

    // event-2's credits: a missing sellerName normalizes to null, a present one stays.
    expect(adapted.events[1].finalizations[0].credits).toEqual([
      { profileId: 'profile-2', sellerName: null, campaignId: 'campaign-2', actualMinutes: 20, baseShareCents: 400, roundingCents: 0, totalCreditCents: 400 },
      { profileId: 'profile-3', sellerName: 'Carol', campaignId: 'campaign-3', actualMinutes: 15, baseShareCents: 300, roundingCents: 0, totalCreditCents: 300 },
    ]);

    // approvedFinalizationId: the value stays, the null stays null (never undefined).
    expect(first.approvedFinalizationId).toBe('fin-1');
    expect(adapted.events[1].approvedFinalizationId).toBe(null);
  });

  it('forwards weOweEnabled onto each adapted event, preserving both true and false', () => {
    const adapted = adaptUnitCampaignDataset(
      rawDataset({
        events: [rawEvent({ weOweEnabled: true }), rawEvent({ showAndSellId: 'event-2', weOweEnabled: false })],
      }),
    );

    expect(adapted.events.map((event) => event.weOweEnabled)).toEqual([true, false]);
  });

  it('preserves the campaign identity and maps the flat lists onto their inputs', () => {
    const adapted = adaptUnitCampaignDataset(flatDataset());

    expect(adapted.unitCampaignId).toBe('uc-1');
    expect(adapted.campaignName).toBe('Fall 2026');
    expect(adapted.campaignYear).toBe(2026);
    expect(adapted.councilNeedBasis).toBe('PHYSICAL_STOCK');

    expect(adapted.scoutCustody).toEqual([
      { unitCampaignId: 'uc-1', profileId: 'profile-1', sellerName: 'Alice', campaignId: 'campaign-1', productId: 'prod-1', productName: 'Cookies', withScoutQty: 3, version: 1, updatedAt: '2026-01-01T00:00:00.000Z' },
      { unitCampaignId: 'uc-1', profileId: 'profile-2', sellerName: null, campaignId: 'campaign-1', productId: 'prod-2', productName: 'Chips', withScoutQty: 1, version: 1, updatedAt: '2026-01-01T00:00:00.000Z' },
    ]);

    expect(adapted.inventoryPositions).toHaveLength(2);
    expect(adapted.inventoryPositions[0].updatedAt).toBe('2026-01-02T00:00:00.000Z');
    expect(adapted.inventoryPositions[1].updatedAt).toBe(null);
    expect(adapted.inventoryPositions[1].productId).toBe('prod-2');
    expect(adapted.inventoryPositions[0].physicalStockCouncilNeed).toBe(4);

    expect(adapted.creditSummaries).toEqual([
      { unitCampaignId: 'uc-1', campaignId: 'campaign-1', profileId: 'profile-1', sellerName: 'Alice', approvedAmountCents: 1200, entries: [{ showAndSellId: 'event-1', finalizationId: 'fin-1', amountCents: 1200, actualMinutes: 60 }] },
      { unitCampaignId: 'uc-1', campaignId: 'campaign-2', profileId: 'profile-2', sellerName: null, approvedAmountCents: 400, entries: [{ showAndSellId: 'event-2', finalizationId: 'fin-2', amountCents: 400, actualMinutes: 20 }] },
    ]);

    expect(adapted.weOweObligations.map((obligation) => obligation.closeReason)).toEqual([null, 'FULFILLED']);
    expect(adapted.weOweObligations[1].status).toBe('CLOSED');
  });

  it('preserves raw.roster and normalizes nullable sellerName to null', () => {
    const adapted = adaptUnitCampaignDataset(
      rawDataset({
        roster: [
          {
            profileId: 'profile-1',
            campaignId: 'campaign-1',
            sellerName: 'Alice',
            status: 'ACTIVE',
            joinedAt: '2026-01-01T00:00:00.000Z',
            version: 1,
          },
          {
            profileId: 'profile-2',
            campaignId: 'campaign-2',
            sellerName: null,
            status: 'REMOVED',
            joinedAt: '2026-01-01T00:00:00.000Z',
            removedAt: '2026-01-02T00:00:00.000Z',
            version: 2,
          },
        ],
      }),
    );

    expect(adapted.roster).toEqual([
      { profileId: 'profile-1', campaignId: 'campaign-1', sellerName: 'Alice', status: 'ACTIVE' },
      { profileId: 'profile-2', campaignId: 'campaign-2', sellerName: null, status: 'REMOVED' },
    ]);
  });

  it('adapts an empty flat dataset to the empty structural input', () => {
    const adapted = adaptUnitCampaignDataset(rawDataset());

    expect(adapted.unitCampaignId).toBe('uc-1');
    expect(adapted.campaignName).toBe('Fall 2026');
    expect(adapted.campaignYear).toBe(2026);
    expect(adapted.councilNeedBasis).toBe('PHYSICAL_STOCK');
    expect(adapted.events).toEqual([]);
    expect(adapted.inventoryPositions).toEqual([]);
    expect(adapted.scoutCustody).toEqual([]);
    expect(adapted.creditSummaries).toEqual([]);
    expect(adapted.weOweObligations).toEqual([]);
    expect(adapted.roster).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// The reports index re-exports the whole suite surface
// ---------------------------------------------------------------------------

describe('reports index', () => {
  it('re-exports every builder, the loader, and the dataset adapter as functions', async () => {
    const api = await import('../../../src/lib/reports');
    expect(api.buildShowAndSellReport).toBeTypeOf('function');
    expect(api.buildSellerReport).toBeTypeOf('function');
    expect(api.buildInventoryAndCouncilReport).toBeTypeOf('function');
    expect(api.buildWeOweReport).toBeTypeOf('function');
    expect(api.buildScoutCampaignReport).toBeTypeOf('function');
    expect(api.loadAllUnitOrderLines).toBeTypeOf('function');
    expect(api.adaptUnitCampaignDataset).toBeTypeOf('function');
  });
});
