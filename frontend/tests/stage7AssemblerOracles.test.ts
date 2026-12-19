/**
 * Stage 7 §7.5.1 — every assembler formula and numerical oracle.
 *
 * The other Stage 7 suites ask what the reports *do*: whether an invalid dataset
 * reaches a writer, whether a written artifact reconciles to its rows, whether any
 * server path exists. This one asks the narrower question the checklist names —
 * whether each figure a report prints is the figure the arithmetic says, with the
 * expected number written out here rather than recomputed by the code under test.
 * Every case below states its own sum, its own residue, its own row count.
 *
 * The sub-section names seven things, and each has its own section here: both
 * Council Needs values, exact credit totals, filtering, sorting, empty sets,
 * historical versions, pending/approved separation, and scope deduplication.
 */

import { describe, expect, it } from 'vitest';
import {
  assembleInventoryReport,
  councilNeeds,
  obligationRemaining,
  openAllocationQuantity,
  orderLineDemand,
  weOweCoverageOf,
  type CustodyFact,
  type EventAllocationFact,
  type InventoryBalanceFact,
  type InventoryReportInput,
  type OrderLineDemandFact,
  type WeOweQuantityFact,
} from '../src/lib/inventoryReport';
import {
  assembleWeOweReport,
  weOweRemaining,
  weOweState,
  type WeOweFulfillmentFact,
  type WeOweObligationFact,
} from '../src/lib/weOweReport';
import {
  assembleScoutReport,
  scoutCreditKey,
  scoutLineKey,
  scoutPendingKey,
  type ScoutCreditFact,
  type ScoutCustodyFact,
  type ScoutOrderLineFact,
  type ScoutPendingFact,
  type ScoutReportInput,
  type ScoutReportResult,
  type ScoutScopeGrant,
} from '../src/lib/scoutReport';
import {
  assembleSellerReport,
  currentMembership,
  rosterStateOf,
  type RosterFact,
  type SellerCreditFact,
  type SellerOrderLineFact,
  type SellerPendingFact,
  type SellerReportInput,
  type SellerReportResult,
} from '../src/lib/sellerReport';
import {
  assembleCurrentShowAndSellReport,
  assembleHistoricalShowAndSellReport,
  confirmedMinutesByScout,
  expectedCashCents,
  splitShares,
  wholeEventPoolCents,
  type CurrentSaleFact,
  type FinalizationCreditFact,
  type FinalizationFact,
  type FinalizationReturnFact,
  type FinalizationWorkFact,
  type FrozenSaleSnapshotFact,
  type SaleLineFact,
  type ShowAndSellEventFact,
  type SignupFact,
} from '../src/lib/showSellReport';
import {
  centsTotal,
  compareText,
  coverageOf,
  dedupeByKey,
  isQuantityRowOpen,
  qtyTotal,
  remainingQuantity,
  stableSortRows,
  sumCents,
  sumQty,
  type ReportRowData,
  type ReportTotal,
} from '../src/lib/reportModel';

const HEADER = { generatedAt: '2026-12-15T20:00:00Z', filters: [] as string[], sourceVersions: {} };

/** The value of one total in a totals list, by the key the column names. */
function totalValue(totals: readonly ReportTotal[], key: string): number {
  const total = totals.find((entry) => entry.key === key);
  return total === undefined ? 0 : Number(total.value);
}

// ---------------------------------------------------------------------------
// The shared arithmetic every assembler calls, each with its own oracle.
// ---------------------------------------------------------------------------

describe('the shared money and quantity arithmetic (§7.5.1)', () => {
  it('subtracts what was fulfilled and what a correction took back, floored at zero', () => {
    expect(remainingQuantity({ originalQty: 5, fulfilledQty: 2, cancelledQty: 1 })).toBe(2);
    expect(remainingQuantity({ originalQty: 2, fulfilledQty: 5, cancelledQty: 0 })).toBe(0);
    expect(remainingQuantity({ originalQty: 0, fulfilledQty: 0, cancelledQty: 0 })).toBe(0);
  });

  it('caps coverage at the remainder, so covered plus uncovered is the remainder', () => {
    expect(coverageOf(5, 3)).toEqual({ coveredQty: 3, uncoveredQty: 2 });
    expect(coverageOf(5, 9)).toEqual({ coveredQty: 5, uncoveredQty: 0 });
    expect(coverageOf(0, 4)).toEqual({ coveredQty: 0, uncoveredQty: 0 });
  });

  it('keeps a row open while stock stands held against it, even with nothing left owed', () => {
    expect(isQuantityRowOpen(0, 0)).toBe(false);
    expect(isQuantityRowOpen(0, 4)).toBe(true);
    expect(isQuantityRowOpen(3, 0)).toBe(true);
  });

  it('refuses a fraction in a money sum instead of rounding it', () => {
    expect(sumCents([100, 250, 0], 'A sale total')).toBe(350);
    expect(sumCents([], 'A sale total')).toBe(0);
    expect(() => sumCents([100, 0.5], 'A sale total')).toThrow(/must be whole cents/);
  });

  it('sums quantities without the cent rule, since quantities are counted not money', () => {
    expect(sumQty([7, 0, -2])).toBe(5);
    expect(sumQty([])).toBe(0);
  });

  it('computes a total from the rows it prints, and an empty set totals zero', () => {
    const rows: ReportRowData[] = [{ amountCents: 1200 }, { amountCents: 300 }];
    expect(centsTotal(rows, 'amountCents', 'Credit')).toEqual({
      key: 'amountCents',
      label: 'Credit',
      kind: 'cents',
      value: 1500,
    });
    expect(qtyTotal(rows, 'orderLineCount', 'Lines')).toEqual({ key: 'orderLineCount', label: 'Lines', kind: 'qty', value: 0 });
    expect(centsTotal([], 'amountCents', 'Credit').value).toBe(0);
    expect(qtyTotal([], 'orderLineCount', 'Lines').value).toBe(0);
  });

  it('sorts stably, so equal keys keep the order they were read in', () => {
    const rows = [{ productId: 'b' }, { productId: 'a' }, { productId: 'a' }];
    const sorted = stableSortRows(rows, (a, b) => compareText(a.productId, b.productId));
    expect(sorted.map((row) => row.productId)).toEqual(['a', 'a', 'b']);
    expect(sorted[0]).toBe(rows[1]);
    expect(sorted[1]).toBe(rows[2]);
  });

  it('sorts an absent value last in both directions of the comparison', () => {
    expect(compareText('a', null)).toBe(-1);
    expect(compareText(null, 'a')).toBe(1);
    expect(compareText(null, null)).toBe(0);
  });

  it('folds only rows that carry an identity of their own, and counts the rest', () => {
    const rows: { row: { lineItemId: string | null }; key: string }[] = [
      { row: { lineItemId: 'li-1' }, key: 'k1' },
      { row: { lineItemId: 'li-1' }, key: 'k1' },
      { row: { lineItemId: null }, key: 'k2' },
      { row: { lineItemId: null }, key: 'k2' },
    ];
    const folded = dedupeByKey(rows, (row) => row.lineItemId !== null);
    expect(folded.unique.map((entry) => entry.key)).toEqual(['k1', 'k2', 'k2']);
    expect({ duplicates: folded.duplicates, unidentified: folded.unidentified }).toEqual({
      duplicates: 1,
      unidentified: 2,
    });
  });
});

// ---------------------------------------------------------------------------
// Inventory and Council Needs.
// ---------------------------------------------------------------------------

function balance(productId: string, kernelPhysicalQty: number, councilOnOrderQty: number): InventoryBalanceFact {
  return { unitCampaignId: 'uc-1', productId, kernelPhysicalQty, councilOnOrderQty };
}

function custody(productId: string, profileId: string, withScoutQty: number): CustodyFact {
  return { unitCampaignId: 'uc-1', productId, profileId, withScoutQty };
}

function allocation(productId: string, showAndSellId: string, status: string, remainingQty: number): EventAllocationFact {
  return { unitCampaignId: 'uc-1', productId, showAndSellId, status, allocatedQty: 0, soldQty: 0, releasedQty: 0, remainingQty };
}

function obligation(
  productId: string,
  originalQty: number,
  fulfilledQty: number,
  cancelledQty: number,
  reservedQty: number,
): WeOweQuantityFact {
  return { unitCampaignId: 'uc-1', productId, status: 'OPEN', originalQty, fulfilledQty, cancelledQty, reservedQty, remainingQty: 0 };
}

function demand(productId: string, quantity: number, fulfilledQuantity: number): OrderLineDemandFact {
  return { unitCampaignId: 'uc-1', productId, quantity, fulfilledQuantity };
}

describe('both Council Needs values (§7.5.1, RPT-06/RPT-07)', () => {
  it('answers demand-less-stock and demand-less-unassigned-stock as two different numbers', () => {
    expect(councilNeeds({ demandQty: 40, sellableKernelQty: 25, unassignedKernelQty: 10 })).toEqual({
      physicalStockNeed: 15,
      afterAssignmentsNeed: 30,
    });
  });

  it('answers zero only for the figure the stock really covers, never a negative need', () => {
    // 25 sellable covers 20 demanded, so the physical-stock need is zero; 4 units
    // of that stock is unassigned, so the after-assignments need is 16. Printing
    // one number for both is how a Unit buys nothing it still has to order.
    expect(councilNeeds({ demandQty: 20, sellableKernelQty: 25, unassignedKernelQty: 4 })).toEqual({
      physicalStockNeed: 0,
      afterAssignmentsNeed: 16,
    });
  });

  it('ignores custody and Council on-order supply in both figures', () => {
    // 12 held by Scouts and 40 on order change neither figure: RPT-06 counts only
    // sellable stock and unassigned stock, so a Unit that has bought nothing yet
    // still sees the same need.
    const input = {
      unitCampaignId: 'uc-1',
      balances: [balance('p-cream', 5, 40)],
      custody: [custody('p-cream', 'sc-a', 12)],
      allocations: [allocation('p-cream', 'ev-1', 'OPEN', 3)],
      obligations: [obligation('p-cream', 20, 5, 0, 0)],
      orderLines: [demand('p-cream', 12, 0)],
    };
    const row = assembleInventoryReport(input, HEADER).table.rows[0];
    expect({ physicalStockNeed: row.physicalStockNeed, afterAssignmentsNeed: row.afterAssignmentsNeed }).toEqual({
      physicalStockNeed: 22,
      afterAssignmentsNeed: 25,
    });
  });

  it('names which figure leads, and defaults to physical stock', () => {
    const empty = { unitCampaignId: 'uc-1', balances: [], custody: [], allocations: [], obligations: [], orderLines: [] };
    expect(assembleInventoryReport(empty, HEADER).councilNeedBasis).toBe('PHYSICAL_STOCK');
    expect(
      assembleInventoryReport({ ...empty, primaryBasis: 'AFTER_ASSIGNMENTS' }, HEADER).councilNeedBasis,
    ).toBe('AFTER_ASSIGNMENTS');
  });
});

describe('the inventory row formulas (§7.5.1, §5.2)', () => {
  it('counts only an open allocation, and floors a stale negative at zero', () => {
    expect(openAllocationQuantity(allocation('p-1', 'ev-1', 'OPEN', 7))).toBe(7);
    expect(openAllocationQuantity(allocation('p-1', 'ev-1', 'RELEASED', 7))).toBe(0);
    expect(openAllocationQuantity(allocation('p-1', 'ev-1', 'CANCELLED', 7))).toBe(0);
    expect(openAllocationQuantity(allocation('p-1', 'ev-1', 'OPEN', -3))).toBe(0);
  });

  it('takes individual demand as ordered less fulfilled, floored at zero', () => {
    expect(orderLineDemand(demand('p-1', 10, 4))).toBe(6);
    expect(orderLineDemand(demand('p-1', 4, 10))).toBe(0);
    expect(orderLineDemand(demand('p-1', 0, 0))).toBe(0);
  });

  it('answers the same remainder as the We Owe lines for one obligation', () => {
    const fact = obligation('p-1', 9, 4, 2, 3);
    expect(obligationRemaining(fact)).toBe(3);
    expect(weOweRemaining({ originalQty: 9, fulfilledQty: 4, cancelledQty: 2 })).toBe(3);
  });

  it('caps We Owe coverage over several obligations at what they still owe', () => {
    const coverage = weOweCoverageOf([obligation('p-1', 10, 4, 1, 5), obligation('p-1', 6, 0, 0, 2)]);
    expect(coverage).toEqual({ coveredWeOweQty: 7, uncoveredWeOweQty: 4 });
    expect(coverage.coveredWeOweQty + coverage.uncoveredWeOweQty).toBe(11);
  });

  it('derives every §5.2 figure of a product row from its raw rows', () => {
    const input = {
      unitCampaignId: 'uc-1',
      balances: [balance('p-caramel', 100, 40)],
      custody: [custody('p-caramel', 'sc-a', 12), custody('p-caramel', 'sc-b', 8)],
      allocations: [
        allocation('p-caramel', 'ev-1', 'OPEN', 30),
        allocation('p-caramel', 'ev-2', 'RELEASED', 5),
        allocation('p-caramel', 'ev-3', 'OPEN', -4),
      ],
      obligations: [obligation('p-caramel', 10, 4, 1, 5), obligation('p-caramel', 6, 0, 0, 2)],
      orderLines: [demand('p-caramel', 25, 10), demand('p-caramel', 6, 6), demand('p-caramel', 3, 9)],
    };
    const row = assembleInventoryReport(input, HEADER).table.rows[0];
    expect({
      kernelPhysicalQty: row.kernelPhysicalQty,
      soldInPossessionQty: row.soldInPossessionQty,
      sellableKernelQty: row.sellableKernelQty,
      assignedOpenQty: row.assignedOpenQty,
      unassignedKernelQty: row.unassignedKernelQty,
      assignmentOverageQty: row.assignmentOverageQty,
      withScoutQty: row.withScoutQty,
      totalUnitOwnedUndeliveredQty: row.totalUnitOwnedUndeliveredQty,
      coveredWeOweQty: row.coveredWeOweQty,
      uncoveredWeOweQty: row.uncoveredWeOweQty,
      councilOnOrderQty: row.councilOnOrderQty,
      orderDemandQty: row.orderDemandQty,
      actualDemandQty: row.actualDemandQty,
    }).toEqual({
      kernelPhysicalQty: 100,
      soldInPossessionQty: 7,
      sellableKernelQty: 93,
      assignedOpenQty: 30,
      unassignedKernelQty: 63,
      assignmentOverageQty: 0,
      withScoutQty: 20,
      totalUnitOwnedUndeliveredQty: 120,
      coveredWeOweQty: 7,
      uncoveredWeOweQty: 4,
      councilOnOrderQty: 40,
      orderDemandQty: 15,
      actualDemandQty: 19,
    });
  });

  it('reports an over-assigned product as overage, never as negative unassigned stock', () => {
    const input = {
      unitCampaignId: 'uc-1',
      balances: [balance('p-over', 4, 0)],
      custody: [],
      allocations: [allocation('p-over', 'ev-1', 'OPEN', 9)],
      obligations: [obligation('p-over', 4, 4, 0, 9)],
      orderLines: [demand('p-over', 10, 0)],
    };
    const row = assembleInventoryReport(input, HEADER).table.rows[0];
    expect({
      sellableKernelQty: row.sellableKernelQty,
      soldInPossessionQty: row.soldInPossessionQty,
      assignedOpenQty: row.assignedOpenQty,
      unassignedKernelQty: row.unassignedKernelQty,
      assignmentOverageQty: row.assignmentOverageQty,
      actualDemandQty: row.actualDemandQty,
      physicalStockNeed: row.physicalStockNeed,
      afterAssignmentsNeed: row.afterAssignmentsNeed,
    }).toEqual({
      sellableKernelQty: 4,
      soldInPossessionQty: 0,
      assignedOpenQty: 9,
      unassignedKernelQty: 0,
      assignmentOverageQty: 5,
      actualDemandQty: 10,
      physicalStockNeed: 6,
      afterAssignmentsNeed: 10,
    });
  });

  it('answers for a product that appears in only one read, treating a missing row as zero', () => {
    const report = assembleInventoryReport(
      {
        unitCampaignId: 'uc-1',
        balances: [],
        custody: [custody('p-demand-only', 'sc-a', 6)],
        allocations: [],
        obligations: [],
        orderLines: [demand('p-demand-only', 8, 0)],
      },
      HEADER,
    );
    expect(report.table.rows).toHaveLength(1);
    expect({
      kernelPhysicalQty: report.table.rows[0].kernelPhysicalQty,
      withScoutQty: report.table.rows[0].withScoutQty,
      totalUnitOwnedUndeliveredQty: report.table.rows[0].totalUnitOwnedUndeliveredQty,
      physicalStockNeed: report.table.rows[0].physicalStockNeed,
    }).toEqual({ kernelPhysicalQty: 0, withScoutQty: 6, totalUnitOwnedUndeliveredQty: 6, physicalStockNeed: 8 });
  });

  it('totals each column over the printed rows, and prints an empty report as zeros', () => {
    const report = assembleInventoryReport(
      {
        unitCampaignId: 'uc-1',
        balances: [balance('p-caramel', 100, 40), balance('p-over', 4, 0)],
        custody: [custody('p-caramel', 'sc-a', 12)],
        allocations: [allocation('p-caramel', 'ev-1', 'OPEN', 30), allocation('p-over', 'ev-1', 'OPEN', 9)],
        obligations: [obligation('p-caramel', 10, 4, 1, 5)],
        orderLines: [demand('p-caramel', 25, 10), demand('p-over', 10, 0)],
      },
      HEADER,
    );
    expect(totalValue(report.table.totals, 'kernelPhysicalQty')).toBe(104);
    expect(totalValue(report.table.totals, 'sellableKernelQty')).toBe(99);
    expect(totalValue(report.table.totals, 'assignedOpenQty')).toBe(39);
    expect(totalValue(report.table.totals, 'uncoveredWeOweQty')).toBe(0);
    expect(totalValue(report.table.totals, 'actualDemandQty')).toBe(25);

    const empty = assembleInventoryReport(
      { unitCampaignId: 'uc-1', balances: [], custody: [], allocations: [], obligations: [], orderLines: [] },
      HEADER,
    );
    expect(empty.table.rows).toEqual([]);
    expect(empty.table.totals.every((total) => total.value === 0)).toBe(true);
    expect(empty.custody.rows).toEqual([]);
    expect(totalValue(empty.custody.totals, 'withScoutQty')).toBe(0);
  });

  it('sorts products by display name then id, and custody by product then Scout then id', () => {
    const report = assembleInventoryReport(
      {
        unitCampaignId: 'uc-1',
        balances: [balance('p-cream', 5, 0), balance('p-zested', 5, 0), balance('p-caramel-2', 5, 0), balance('p-caramel', 5, 0)],
        custody: [
          custody('p-zested', 'sc-y', 1),
          custody('p-caramel', 'sc-z', 1),
          custody('p-caramel', 'sc-mid', 1),
          custody('p-caramel', 'sc-a', 1),
        ],
        allocations: [],
        obligations: [],
        orderLines: [],
        productNames: { 'p-cream': 'Cream Kettle', 'p-zested': 'Zested', 'p-caramel': 'Caramel', 'p-caramel-2': 'Caramel' },
        scoutNames: { 'sc-y': 'Yvonne', 'sc-z': 'Zelig', 'sc-a': 'Avery', 'sc-mid': 'Avery' },
      },
      HEADER,
    );
    expect(report.table.rows.map((row) => row.productId)).toEqual(['p-caramel', 'p-caramel-2', 'p-cream', 'p-zested']);
    expect(totalValue(report.custody.totals, 'withScoutQty')).toBe(4);
    expect(report.custody.rows.map((row) => `${row.productId}/${row.profileId}`)).toEqual([
      'p-caramel/sc-a',
      'p-caramel/sc-mid',
      'p-caramel/sc-z',
      'p-zested/sc-y',
    ]);
  });

  it('refuses a row that names another Unit Campaign on every read it consumes', () => {
    const empty: InventoryReportInput = { unitCampaignId: 'uc-1', balances: [], custody: [], allocations: [], obligations: [], orderLines: [] };
    const crossed = (over: Partial<InventoryReportInput>): InventoryReportInput => ({ ...empty, ...over });
    const asks: { label: string; input: InventoryReportInput }[] = [
      { label: 'an inventory balance', input: crossed({ balances: [{ unitCampaignId: 'uc-2', productId: 'p-1', kernelPhysicalQty: 1, councilOnOrderQty: 0 }] }) },
      { label: 'a custody balance', input: crossed({ custody: [{ unitCampaignId: 'uc-2', productId: 'p-1', profileId: 'sc-a', withScoutQty: 1 }] }) },
      { label: 'an event allocation', input: crossed({ allocations: [{ unitCampaignId: 'uc-2', productId: 'p-1', showAndSellId: 'ev-1', status: 'OPEN', allocatedQty: 0, soldQty: 0, releasedQty: 0, remainingQty: 1 }] }) },
      { label: 'a We Owe obligation', input: crossed({ obligations: [{ unitCampaignId: 'uc-2', productId: 'p-1', status: 'OPEN', originalQty: 1, fulfilledQty: 0, cancelledQty: 0, reservedQty: 0, remainingQty: 0 }] }) },
      { label: 'an Order line', input: crossed({ orderLines: [{ unitCampaignId: 'uc-2', productId: 'p-1', quantity: 1, fulfilledQuantity: 0 }] }) },
    ];
    for (const ask of asks) {
      expect(() => assembleInventoryReport(ask.input, HEADER), ask.label).toThrow(/uc-2/);
    }
  });
});

// ---------------------------------------------------------------------------
// We Owe lines and their per-product roll-up.
// ---------------------------------------------------------------------------

const PRODUCT_NAMES: Readonly<Record<string, string>> = { 'p-caramel': 'Caramel', 'p-cream': 'Cream Kettle' };

function owe(
  weOweId: string,
  showAndSellId: string,
  productId: string,
  buyerName: string,
  quantities: { originalQty: number; fulfilledQty: number; cancelledQty: number; reservedQty: number },
  valueCents: number,
  closeReason: string | null = null,
): WeOweObligationFact {
  return {
    weOweId,
    unitCampaignId: 'uc-1',
    showAndSellId,
    saleId: `sale-${weOweId}`,
    lineItemId: `line-${weOweId}`,
    buyerName,
    productId,
    productNameSnapshot: PRODUCT_NAMES[productId] ?? productId,
    ...quantities,
    valueCentsSnapshot: valueCents,
    closeReason,
  };
}

function fulfilled(weOweId: string, source: string, quantity: number): WeOweFulfillmentFact {
  return { fulfillmentId: `ful-${weOweId}-${source}`, weOweId, quantity, source };
}

describe('the We Owe line arithmetic (§7.5.1, OWE-04/05/07/09)', () => {
  it('states the state from the quantities, and keeps a held reservation open', () => {
    expect(weOweState(0, 0)).toBe('CLOSED');
    expect(weOweState(0, 3)).toBe('OPEN');
    expect(weOweState(2, 0)).toBe('OPEN');
  });

  it('prints one line with its remainder, its coverage, and its two fulfillment sources', () => {
    const report = assembleWeOweReport(
      {
        unitCampaignId: 'uc-1',
        obligations: [owe('owe-1', 'ev-1', 'p-caramel', 'Nora', { originalQty: 6, fulfilledQty: 2, cancelledQty: 1, reservedQty: 5 }, 1500)],
        fulfillments: [fulfilled('owe-1', 'KERNEL_STOCK', 2), fulfilled('owe-1', 'EXTERNAL_COUNCIL', 1)],
      },
      HEADER,
    );
    const row = report.table.rows[0];
    expect({
      remainingQty: row.remainingQty,
      reservedQty: row.reservedQty,
      coveredQty: row.coveredQty,
      uncoveredQty: row.uncoveredQty,
      kernelFulfilledQty: row.kernelFulfilledQty,
      externalFulfilledQty: row.externalFulfilledQty,
      status: row.status,
      closeReason: row.closeReason,
      valueCents: row.valueCents,
    }).toEqual({
      remainingQty: 3,
      reservedQty: 5,
      coveredQty: 3,
      uncoveredQty: 0,
      kernelFulfilledQty: 2,
      externalFulfilledQty: 1,
      status: 'OPEN',
      closeReason: '',
      // The stored snapshot prices the whole original line (6 at $2.50); the row
      // reports that unit price at the 3 it still owes.
      valueCents: 750,
    });
  });

  it('closes a line only when nothing remains and nothing is held, and prints who closed it', () => {
    const report = assembleWeOweReport(
      {
        unitCampaignId: 'uc-1',
        obligations: [
          owe('owe-closed', 'ev-1', 'p-caramel', 'Nora', { originalQty: 4, fulfilledQty: 4, cancelledQty: 0, reservedQty: 0 }, 800, 'FULFILLED'),
          owe('owe-held', 'ev-1', 'p-caramel', 'Nora', { originalQty: 4, fulfilledQty: 4, cancelledQty: 0, reservedQty: 2 }, 800),
        ],
        fulfillments: [],
      },
      HEADER,
    );
    const closed = report.table.rows.filter((row) => row.weOweId === 'owe-closed');
    const held = report.table.rows.filter((row) => row.weOweId === 'owe-held');
    expect({ status: closed[0].status, closeReason: closed[0].closeReason, covered: closed[0].coveredQty }).toEqual({
      status: 'CLOSED',
      closeReason: 'FULFILLED',
      covered: 0,
    });
    expect({ status: held[0].status, closeReason: held[0].closeReason, remaining: held[0].remainingQty, covered: held[0].coveredQty }).toEqual({
      status: 'OPEN',
      closeReason: '',
      remaining: 0,
      covered: 0,
    });
  });

  it('rolls up only the open lines per product, so a delivered line is not counted as owed', () => {
    const report = assembleWeOweReport(
      {
        unitCampaignId: 'uc-1',
        obligations: [
          owe('owe-a', 'ev-1', 'p-caramel', 'Nora', { originalQty: 10, fulfilledQty: 4, cancelledQty: 1, reservedQty: 5 }, 1500),
          owe('owe-b', 'ev-1', 'p-caramel', 'Ivo', { originalQty: 6, fulfilledQty: 0, cancelledQty: 0, reservedQty: 2 }, 900),
          owe('owe-c', 'ev-2', 'p-caramel', 'Nora', { originalQty: 4, fulfilledQty: 4, cancelledQty: 0, reservedQty: 0 }, 800, 'FULFILLED'),
          owe('owe-d', 'ev-1', 'p-cream', 'Ivo', { originalQty: 3, fulfilledQty: 0, cancelledQty: 0, reservedQty: 0 }, 450),
        ],
        fulfillments: [],
      },
      HEADER,
    );
    const caramel = report.productTotals.rows.filter((row) => row.productId === 'p-caramel');
    const cream = report.productTotals.rows.filter((row) => row.productId === 'p-cream');
    expect({ openLineCount: caramel[0].openLineCount, remainingQty: caramel[0].remainingQty, coveredQty: caramel[0].coveredQty, uncoveredQty: caramel[0].uncoveredQty, valueCents: caramel[0].valueCents }).toEqual({
      openLineCount: 2,
      remainingQty: 11,
      coveredQty: 7,
      uncoveredQty: 4,
      // owe-a owes 5 at $1.50, owe-b owes 6 at $1.50; the closed line owes nothing.
      valueCents: 1650,
    });
    expect({ openLineCount: cream[0].openLineCount, remainingQty: cream[0].remainingQty, valueCents: cream[0].valueCents }).toEqual({
      openLineCount: 1,
      remainingQty: 3,
      valueCents: 450,
    });
    expect(totalValue(report.productTotals.totals, 'remainingQty')).toBe(14);
    expect(totalValue(report.productTotals.totals, 'valueCents')).toBe(2100);
    expect(totalValue(report.table.totals, 'remainingQty')).toBe(14);
    expect(totalValue(report.table.totals, 'valueCents')).toBe(2100);
  });

  it('filters each field exactly, and moves the totals with the filtered rows', () => {
    const base = [
      owe('owe-a', 'ev-1', 'p-caramel', 'Nora', { originalQty: 10, fulfilledQty: 4, cancelledQty: 1, reservedQty: 5 }, 1500),
      owe('owe-b', 'ev-2', 'p-cream', 'Ivo', { originalQty: 6, fulfilledQty: 0, cancelledQty: 0, reservedQty: 2 }, 900),
      owe('owe-c', 'ev-2', 'p-cream', 'Ivo', { originalQty: 4, fulfilledQty: 4, cancelledQty: 0, reservedQty: 0 }, 800, 'FULFILLED'),
    ];
    const asks: { label: string; filter: { showAndSellId?: string; productId?: string; buyerName?: string; status?: 'OPEN' | 'CLOSED' }; rows: number; cents: number }[] = [
      { label: 'one event', filter: { showAndSellId: 'ev-2' }, rows: 2, cents: 900 },
      { label: 'one product', filter: { productId: 'p-cream' }, rows: 2, cents: 900 },
      { label: 'one buyer', filter: { buyerName: 'Nora' }, rows: 1, cents: 750 },
      { label: 'open lines only', filter: { status: 'OPEN' }, rows: 2, cents: 1650 },
      { label: 'closed lines only', filter: { status: 'CLOSED' }, rows: 1, cents: 0 },
      { label: 'no match', filter: { buyerName: 'Nobody' }, rows: 0, cents: 0 },
    ];
    for (const ask of asks) {
      const report = assembleWeOweReport({ unitCampaignId: 'uc-1', obligations: base, fulfillments: [], filter: ask.filter }, HEADER);
      expect(report.table.rows, ask.label).toHaveLength(ask.rows);
      expect(totalValue(report.table.totals, 'valueCents'), `${ask.label} money`).toBe(ask.cents);
    }
  });

  it('sorts by event, product name, buyer, then the line id', () => {
    const report = assembleWeOweReport(
      {
        unitCampaignId: 'uc-1',
        obligations: [
          owe('owe-z', 'ev-2', 'p-cream', 'Zoe', { originalQty: 1, fulfilledQty: 0, cancelledQty: 0, reservedQty: 0 }, 100),
          owe('owe-d', 'ev-1', 'p-caramel', 'Nora', { originalQty: 1, fulfilledQty: 0, cancelledQty: 0, reservedQty: 0 }, 100),
          owe('owe-a', 'ev-1', 'p-caramel', 'Nora', { originalQty: 1, fulfilledQty: 0, cancelledQty: 0, reservedQty: 0 }, 100),
          owe('owe-b', 'ev-1', 'p-caramel', 'Ivo', { originalQty: 1, fulfilledQty: 0, cancelledQty: 0, reservedQty: 0 }, 100),
        ],
        fulfillments: [],
      },
      HEADER,
    );
    expect(report.table.rows.map((row) => row.weOweId)).toEqual(['owe-b', 'owe-a', 'owe-d', 'owe-z']);
  });

  it('prints an empty We Owe report as empty tables with zero totals', () => {
    const report = assembleWeOweReport({ unitCampaignId: 'uc-1', obligations: [], fulfillments: [] }, HEADER);
    expect(report.table.rows).toEqual([]);
    expect(report.productTotals.rows).toEqual([]);
    expect(report.table.totals.every((total) => total.value === 0)).toBe(true);
    expect(report.productTotals.totals.every((total) => total.value === 0)).toBe(true);
  });

  it('refuses a We Owe line that belongs to another Unit Campaign', () => {
    const crossed = { ...owe('owe-x', 'ev-1', 'p-caramel', 'Nora', { originalQty: 1, fulfilledQty: 0, cancelledQty: 0, reservedQty: 0 }, 100), unitCampaignId: 'uc-2' };
    expect(() => assembleWeOweReport({ unitCampaignId: 'uc-1', obligations: [crossed], fulfillments: [] }, HEADER)).toThrow(/uc-2/);
  });
});

// ---------------------------------------------------------------------------
// Show & Sell: the pool, the minutes it is divided by, the split, and the cents.
// ---------------------------------------------------------------------------

function event(overrides: Partial<ShowAndSellEventFact> = {}): ShowAndSellEventFact {
  return {
    showAndSellId: 'ev-1',
    unitCampaignId: 'uc-1',
    locationName: 'Church on Elm',
    address: '1 Elm St',
    startAt: '2026-11-07T14:00:00Z',
    endAt: '2026-11-07T17:00:00Z',
    status: 'ENDED',
    splitMethod: 'EQUAL',
    weOweEnabled: false,
    version: 7,
    ...overrides,
  };
}

function saleLine(productId: string, unitPriceCents: number, immediateQty: number, weOweQty = 0): SaleLineFact {
  return {
    lineItemId: `line-${productId}`,
    productId,
    productNameSnapshot: productId,
    unitPriceCentsSnapshot: unitPriceCents,
    immediateQty,
    weOweQty,
    subtotalCents: unitPriceCents * (immediateQty + weOweQty),
  };
}

function sale(saleId: string, totalCents: number, methodCode: string, status = 'ACTIVE'): CurrentSaleFact {
  return {
    saleId,
    showAndSellId: 'ev-1',
    saleAt: '2026-11-07T15:00:00Z',
    buyerName: 'Nora',
    paymentMethodSnapshot: { methodCode, displayName: methodCode, otherDetails: null },
    totalCents,
    status,
    lineItems: [saleLine('p-caramel', totalCents, 1)],
  };
}

function signup(profileId: string, slotId: string, minutes: number, status = 'ACTIVE', confirmed: string | null = 'kernel-1'): SignupFact {
  return { showAndSellId: 'ev-1', slotId, profileId, campaignId: 'camp-1', status, actualMinutes: minutes, confirmedByAccountId: confirmed };
}

describe('the pool, the work, and the split (§7.5.1, SPLIT-02/04/10)', () => {
  it('pools every counted sale of the event and excludes only a void', () => {
    const sales = [sale('s-1', 1000, 'CASH'), sale('s-2', 2500, 'CHECK'), sale('s-3', 400, 'CASH', 'VOIDED')];
    expect(wholeEventPoolCents(sales)).toBe(3500);
    expect(sales.filter((row) => row.status !== 'VOIDED')).toHaveLength(2);
  });

  it('adds one Scout\u2019s minutes across slots and ignores unconfirmed or cancelled work', () => {
    const minutes = confirmedMinutesByScout([
      signup('sc-a', 'slot-1', 60),
      signup('sc-a', 'slot-2', 30),
      signup('sc-b', 'slot-1', 45),
      signup('sc-c', 'slot-1', 90, 'ACTIVE', null),
      signup('sc-d', 'slot-1', 90, 'CANCELLED'),
      signup('sc-e', 'slot-1', -20),
    ]);
    expect([...minutes.entries()]).toEqual([
      ['sc-a', 90],
      ['sc-b', 45],
      ['sc-e', 0],
    ]);
    expect(minutes.has('sc-c')).toBe(false);
    expect(minutes.has('sc-d')).toBe(false);
  });

  it('divides a $60 pool by time worked with no residue: 3000, 1000, 1000, 1000', () => {
    const minutes = new Map([['sc-avery', 180], ['sc-blake', 60], ['sc-charlie', 60], ['sc-devon', 60]]);
    const split = splitShares(6000, minutes, 'TIME_WORKED');
    expect(split.unassignedCents).toBe(0);
    expect(split.error).toBeNull();
    expect(split.shares.map((share) => [share.profileId, share.amountCents])).toEqual([
      ['sc-avery', 3000],
      ['sc-blake', 1000],
      ['sc-charlie', 1000],
      ['sc-devon', 1000],
    ]);
  });

  it('floors each share and leaves the residue unassigned rather than gifting it', () => {
    const minutes = new Map([['sc-a', 10], ['sc-b', 20], ['sc-c', 30]]);
    const split = splitShares(40000, minutes, 'EQUAL');
    expect(split.shares.map((share) => share.baseAmountCents)).toEqual([13333, 13333, 13333]);
    expect(split.unassignedCents).toBe(1);

    // 666.67 is the case that says floor from round: a rounded share would hand the
    // Scout a cent the pool never had, and the residue would come out negative.
    const uneven = splitShares(1000, new Map([['sc-a', 60], ['sc-b', 120]]), 'TIME_WORKED');
    expect(uneven.shares.map((share) => share.baseAmountCents)).toEqual([333, 666]);
    expect(uneven.unassignedCents).toBe(1);
  });

  it('applies the Kernel rounding cents so the shares sum to the pool exactly', () => {
    const minutes = new Map([['sc-a', 60], ['sc-b', 60], ['sc-c', 60]]);
    const split = splitShares(10000, minutes, 'TIME_WORKED', new Map([['sc-a', 1]]));
    expect(split.shares.map((share) => share.amountCents)).toEqual([3334, 3333, 3333]);
    expect(split.shares.reduce((total, share) => total + share.amountCents, 0)).toBe(10000);
    expect(split.unassignedCents).toBe(0);
  });

  it('refuses a cent to a Scout with no confirmed work, more cents than the residue, and a negative draft', () => {
    const minutes = new Map([['sc-a', 60], ['sc-b', 60]]);
    expect(splitShares(10001, minutes, 'EQUAL', new Map([['sc-x', 1]])).error).toMatch(/no confirmed work/);
    expect(splitShares(10001, minutes, 'EQUAL', new Map([['sc-a', 3]])).error).toMatch(/left 1 to assign/);
    expect(splitShares(10000, minutes, 'EQUAL', new Map([['sc-a', -1]])).error).toMatch(/no cent may be taken away/);
  });

  it('counts expected cash from the snapshotted method alone, and never parses Other', () => {
    const sales = [
      sale('s-1', 1200, 'CASH'),
      sale('s-2', 300, 'CASH'),
      sale('s-3', 500, 'CHECK'),
      sale('s-4', 700, 'OTHER'),
      sale('s-5', 900, 'CASH', 'VOIDED'),
    ];
    expect(expectedCashCents(sales)).toBe(1500);
  });

  it('prints the current event summary with the pool, the expected cash, and the allocated cents', () => {
    const report = assembleCurrentShowAndSellReport(
      {
        event: event({ splitMethod: 'TIME_WORKED' }),
        sales: [sale('s-1', 6000, 'CASH'), sale('s-2', 500, 'CASH', 'VOIDED')],
        signups: [signup('sc-avery', 'slot-1', 180), signup('sc-blake', 'slot-2', 60), signup('sc-charlie', 'slot-2', 60), signup('sc-devon', 'slot-2', 60), signup('sc-nil', 'slot-3', 0)],
        allocations: [],
      },
      HEADER,
    );
    expect(report.summary).toMatchObject({
      wholePoolCents: 6000,
      expectedCashCents: 6000,
      allocatedCents: 6000,
      unassignedCents: 0,
      state: 'PENDING',
      splitMethod: 'TIME_WORKED',
      voidedSaleCount: 1,
    });
    const shares = report.shares.rows.map((row) => [row.profileId, row.amountCents]);
    expect(shares).toEqual([
      ['sc-avery', 3000],
      ['sc-blake', 1000],
      ['sc-charlie', 1000],
      ['sc-devon', 1000],
    ]);
    const eligible = report.participation.rows.map((row) => [row.profileId, row.eligible]);
    expect(eligible.find(([profileId]) => profileId === 'sc-nil')).toEqual(['sc-nil', false]);
    expect(eligible.filter(([, flag]) => flag)).toHaveLength(4);
  });

  it('prints an event with no sales and no work as an empty zero-dollar split', () => {
    const report = assembleCurrentShowAndSellReport({ event: event(), sales: [], signups: [], allocations: [] }, HEADER);
    expect(report.summary).toMatchObject({ wholePoolCents: 0, expectedCashCents: 0, allocatedCents: 0, unassignedCents: 0, voidedSaleCount: 0 });
    expect(report.shares.rows).toEqual([]);
    expect(report.payments.rows).toEqual([]);
    expect(report.sales.rows).toEqual([]);
  });

  it('refuses a sale, signup, or allocation that names another event', () => {
    const crossedSale = { ...sale('s-9', 100, 'CASH'), showAndSellId: 'ev-9' };
    const crossedSignup = { ...signup('sc-a', 'slot-1', 30), showAndSellId: 'ev-9' };
    const crossedAllocation = { productId: 'p-1', showAndSellId: 'ev-9', status: 'OPEN', allocatedQty: 1, soldQty: 0, releasedQty: 0, remainingQty: 1 };
    for (const rows of [
      { sales: [crossedSale], signups: [], allocations: [] },
      { sales: [], signups: [crossedSignup], allocations: [] },
      { sales: [], signups: [], allocations: [crossedAllocation] },
    ]) {
      expect(() => assembleCurrentShowAndSellReport({ event: event(), ...rows }, HEADER)).toThrow(/ev-9/);
    }
  });
});

// ---------------------------------------------------------------------------
// A finalization version: the numbers it froze, not the ones the event has now.
// ---------------------------------------------------------------------------

const VERSION = 'fin-2';

function finalization(overrides: Partial<FinalizationFact> = {}): FinalizationFact {
  return {
    finalizationId: VERSION,
    showAndSellId: 'ev-1',
    versionNumber: 2,
    status: 'APPROVED',
    wholePoolCents: 6000,
    splitMethod: 'TIME_WORKED',
    sourceEventVersion: 9,
    approvedAt: '2026-11-08T10:00:00Z',
    previousFinalizationId: 'fin-1',
    cash: {
      calculatedExpectedCents: 6000,
      manualAdjustmentCents: -200,
      manualAdjustmentReason: 'A $2 bill was miscounted at the table',
      adjustedExpectedCents: 5800,
      actualCashCents: 5750,
      discrepancyCents: -50,
      discrepancyExplanation: 'Fifty cents short of the adjusted count',
    },
    ...overrides,
  };
}

function creditRow(allocationId: string, profileId: string, minutes: number, base: number, rounding: number, status: string): FinalizationCreditFact {
  return {
    allocationId,
    finalizationId: VERSION,
    profileId,
    actualMinutes: minutes,
    baseAmountCents: base,
    roundingCreditCents: rounding,
    amountCents: base + rounding,
    status,
  };
}

function saleSnapshot(saleId: string, totalCents: number, methodCode: string, finalizationId = VERSION): FrozenSaleSnapshotFact {
  return {
    finalizationId,
    saleId,
    saleAt: '2026-11-07T15:00:00Z',
    buyerName: 'Nora',
    paymentMethodSnapshot: { methodCode, displayName: methodCode, otherDetails: null },
    totalCents,
    lineItems: [saleLine('p-caramel', totalCents, 1)],
  };
}

function workSnapshot(profileId: string, slotId: string, minutes: number): FinalizationWorkFact {
  return { finalizationId: VERSION, profileId, slotId, actualMinutes: minutes };
}

function returnLine(productId: string, allocatedQty: number, expectedQty: number, actualQty: number): FinalizationReturnFact {
  return {
    finalizationId: VERSION,
    productId,
    allocatedQty,
    expectedQty,
    actualQty,
    varianceQty: actualQty - expectedQty,
    netStockEffectQty: actualQty - allocatedQty,
    reason: 'Unsold stock returned to the shelf',
  };
}

describe('a historical finalization version prints its own numbers (§7.5.1)', () => {
  const input = {
    // The live event has been edited since this version was approved: a different
    // split method is drafted, and the pool below was not recomputed from it.
    event: event({ splitMethod: 'EQUAL', status: 'REOPENED', version: 12 }),
    finalization: finalization(),
    saleSnapshots: [saleSnapshot('s-1', 1000, 'CASH'), saleSnapshot('s-2', 500, 'CASH'), saleSnapshot('s-3', 4500, 'CHECK')],
    workSnapshots: [workSnapshot('sc-avery', 'slot-1', 180), workSnapshot('sc-blake', 'slot-2', 60)],
    returnLines: [returnLine('p-caramel', 40, 10, 14)],
    creditRows: [
      creditRow('al-1', 'sc-avery', 180, 3000, 0, 'APPROVED'),
      creditRow('al-2', 'sc-blake', 60, 1000, 1, 'APPROVED'),
      creditRow('al-3', 'sc-charlie', 60, 1000, 0, 'SUSPENDED'),
    ],
  };

  it('prints the method and the pool the version froze, not the live event\u2019s draft', () => {
    const report = assembleHistoricalShowAndSellReport(input, HEADER);
    expect(report.summary).toMatchObject({
      splitMethod: 'TIME_WORKED',
      wholePoolCents: 6000,
      versionNumber: 2,
      sourceEventVersion: 9,
      status: 'REOPENED',
    });
    expect(report.header.finalizationId).toBe(VERSION);
  });

  it('separates the credit that stands from the credit a reopen suspended', () => {
    const report = assembleHistoricalShowAndSellReport(input, HEADER);
    expect(report.summary.allocatedCents).toBe(5001);
    expect(report.summary.approvedCreditCents).toBe(4001);
    expect(report.shares.rows.map((row) => [row.profileId, row.status, row.amountCents])).toEqual([
      ['sc-avery', 'APPROVED', 3000],
      ['sc-blake', 'APPROVED', 1001],
      ['sc-charlie', 'SUSPENDED', 1000],
    ]);
    expect(totalValue(report.shares.totals, 'amountCents')).toBe(5001);
  });

  it('carries the version\u2019s cash reconciliation through to the discrepancy', () => {
    const report = assembleHistoricalShowAndSellReport(input, HEADER);
    expect(report.summary).toMatchObject({
      expectedCashCents: 6000,
      manualAdjustmentCents: -200,
      manualAdjustmentReason: 'A $2 bill was miscounted at the table',
      adjustedExpectedCents: 5800,
      actualCashCents: 5750,
      cashDiscrepancyCents: -50,
      discrepancyExplanation: 'Fifty cents short of the adjusted count',
    });
  });

  it('totals the frozen sales by snapshotted method, and a return line by its stock effect', () => {
    const report = assembleHistoricalShowAndSellReport(input, HEADER);
    const cash = report.payments.rows.filter((row) => row.methodCode === 'CASH');
    expect({ totalCents: cash[0].totalCents, saleCount: cash[0].saleCount }).toEqual({ totalCents: 1500, saleCount: 2 });
    expect(report.returns?.rows[0]).toMatchObject({
      productId: 'p-caramel',
      allocatedQty: 40,
      expectedQty: 10,
      actualQty: 14,
      varianceQty: 4,
      netStockEffectQty: -26,
    });
  });

  it('refuses a frozen row from another version instead of mixing two answers', () => {
    const mixed = { ...input, saleSnapshots: [...input.saleSnapshots, saleSnapshot('s-4', 100, 'CASH', 'fin-1')] };
    expect(() => assembleHistoricalShowAndSellReport(mixed, HEADER)).toThrow(/fin-1/);
  });

  it('prints a version with no sales, no work, and no returns as zeros', () => {
    const empty = assembleHistoricalShowAndSellReport(
      {
        event: event(),
        finalization: finalization({ wholePoolCents: 0, cash: { ...finalization().cash, calculatedExpectedCents: 0, manualAdjustmentCents: 0, manualAdjustmentReason: null, adjustedExpectedCents: 0, actualCashCents: 0, discrepancyCents: 0, discrepancyExplanation: null } }),
        saleSnapshots: [],
        workSnapshots: [],
        returnLines: [],
        creditRows: [],
      },
      HEADER,
    );
    expect(empty.summary).toMatchObject({ wholePoolCents: 0, allocatedCents: 0, approvedCreditCents: 0, unassignedCents: 0 });
    expect(empty.sales.rows).toEqual([]);
    expect(empty.shares.rows).toEqual([]);
    expect(empty.returns?.rows).toEqual([]);
  });
});

// ---------------------------------------------------------------------------
// Scout and Unit-seller money: folding by scope identity, and the state a credit
// stands in.
// ---------------------------------------------------------------------------

const SCOUT = 'sc-avery';

function scoutGrant(unitCampaignId: string | null = null): ScoutScopeGrant {
  return { campaignId: 'camp-a', profileId: SCOUT, unitCampaignId, access: 'OWNER', revokedAt: null };
}

function scoutLine(orderId: string, lineItemId: string | null, subtotalCents: number, unitCampaignId: string | null = 'uc-1'): ScoutOrderLineFact {
  return {
    orderId,
    lineItemId,
    campaignId: 'camp-a',
    profileId: SCOUT,
    unitCampaignId,
    productId: 'p-caramel',
    productName: 'Caramel popcorn',
    quantity: subtotalCents / 500,
    fulfilledQuantity: subtotalCents / 500,
    pricePerUnitCents: 500,
    subtotalCents,
    orderDate: '2026-10-01T00:00:00Z',
  };
}

function scoutCredit(showAndSellId: string, amountCents: number, creditState: string, eventVersion: number, unitCampaignId: string = 'uc-1'): ScoutCreditFact {
  return {
    showAndSellId,
    campaignId: 'camp-a',
    profileId: SCOUT,
    unitCampaignId,
    amountCents,
    actualMinutes: 90,
    creditState,
    eventVersion,
    updatedAt: '2026-11-20T00:00:00Z',
  };
}

function scoutPending(showAndSellId: string, pendingAmountCents: number, eventVersion: number, unitCampaignId: string = 'uc-1'): ScoutPendingFact {
  return { showAndSellId, campaignId: 'camp-a', profileId: SCOUT, unitCampaignId, pendingAmountCents, eventVersion, computedAt: '2026-11-25T00:00:00Z' };
}

function scoutCustody(withScoutQty: number, unitCampaignId: string = 'uc-1'): ScoutCustodyFact {
  return { productId: 'p-caramel', productName: 'Caramel popcorn', campaignId: 'camp-a', profileId: SCOUT, unitCampaignId, withScoutQty, version: 3 };
}

function scoutReport(overrides: Partial<ScoutReportInput>): ScoutReportResult {
  return assembleScoutReport(
    {
      profileId: SCOUT,
      grants: [scoutGrant()],
      allScopes: true,
      orderLines: [],
      creditRows: [],
      pendingAllocations: [],
      custody: [],
      roster: [],
      ...overrides,
    },
    HEADER,
  );
}

describe('Scout money, folding, and pending pictures (§7.5.1)', () => {
  it('folds a re-read of one line but never a line taken under another Unit Campaign', () => {
    const first = scoutLine('o-1', 'li-1', 500, 'uc-1');
    const again = scoutLine('o-1', 'li-1', 500, 'uc-1');
    const elsewhere = scoutLine('o-1', 'li-1', 500, 'uc-2');
    expect(scoutLineKey(first, 1)).toBe(scoutLineKey(again, 1));
    expect(scoutLineKey(first, 1)).not.toBe(scoutLineKey(elsewhere, 1));
  });

  it('keys a credit by the event version and a pending picture by the event alone', () => {
    const approved = scoutCredit('ev-1', 1000, 'APPROVED', 5);
    const suspended = scoutCredit('ev-1', 1000, 'SUSPENDED', 6);
    expect(scoutCreditKey(approved)).not.toBe(scoutCreditKey(suspended));
    expect(scoutPendingKey(scoutPending('ev-1', 300, 5))).toBe(scoutPendingKey(scoutPending('ev-1', 300, 7)));
    // Two Orders may carry the same line-item id; they are two sales, so the Order
    // identity has to stand in the key.
    expect(scoutLineKey(scoutLine('o-1', 'li-9', 500), 1)).not.toBe(scoutLineKey(scoutLine('o-2', 'li-9', 500), 1));
  });

  it('sums one Scout\u2019s money by state, and states the SPLIT-08 total', () => {
    const report = scoutReport({
      orderLines: [scoutLine('o-1', 'li-1', 500), scoutLine('o-2', 'li-2', 700), scoutLine('o-1', 'li-1', 500)],
      creditRows: [scoutCredit('ev-1', 1000, 'APPROVED', 5), scoutCredit('ev-2', 400, 'SUSPENDED', 2), scoutCredit('ev-1', 1000, 'APPROVED', 5)],
      pendingAllocations: [scoutPending('ev-3', 300, 6), scoutPending('ev-1', 250, 5)],
      custody: [scoutCustody(12)],
    });
    const row = report.scouts.rows[0];
    expect({
      individualSalesCents: row.individualSalesCents,
      orderLineCount: row.orderLineCount,
      approvedAllocationCents: row.approvedAllocationCents,
      approvedEventCount: row.approvedEventCount,
      suspendedAllocationCents: row.suspendedAllocationCents,
      pendingAllocationCents: row.pendingAllocationCents,
      pendingEventCount: row.pendingEventCount,
      totalApprovedSalesCents: row.totalApprovedSalesCents,
    }).toEqual({
      individualSalesCents: 1200,
      orderLineCount: 2,
      approvedAllocationCents: 1000,
      approvedEventCount: 1,
      suspendedAllocationCents: 400,
      pendingAllocationCents: 300,
      pendingEventCount: 1,
      totalApprovedSalesCents: 2200,
    });
    expect(report.notes).toMatchObject({ duplicateOrderLines: 1, duplicateCreditRows: 1, duplicatePendingRows: 0, retiredPendingRows: 1 });
    expect(totalValue(report.scouts.totals, 'totalApprovedSalesCents')).toBe(2200);
  });

  it('retires a pending picture the approval already answered, and keeps a later one', () => {
    const retired = scoutReport({ creditRows: [scoutCredit('ev-1', 1000, 'APPROVED', 5)], pendingAllocations: [scoutPending('ev-1', 250, 5)] });
    expect(retired.scouts.rows[0].pendingAllocationCents).toBe(0);
    expect(retired.notes.retiredPendingRows).toBe(1);

    const standing = scoutReport({ creditRows: [scoutCredit('ev-1', 1000, 'APPROVED', 5)], pendingAllocations: [scoutPending('ev-1', 250, 6)] });
    expect(standing.scouts.rows[0].pendingAllocationCents).toBe(250);
    expect(standing.notes.retiredPendingRows).toBe(0);
  });

  it('refuses one event answering its pending share at two versions', () => {
    expect(() =>
      scoutReport({ pendingAllocations: [scoutPending('ev-1', 250, 5), scoutPending('ev-1', 260, 6)] }),
    ).toThrow(/one event owes one picture, not their sum/);
  });

  it('counts a legacy line with no stable identity instead of folding it', () => {
    const report = scoutReport({ orderLines: [scoutLine('o-9', null, 500), scoutLine('o-9', null, 500)] });
    expect(report.scouts.rows[0].orderLineCount).toBe(2);
    expect(report.scouts.rows[0].individualSalesCents).toBe(1000);
    expect(report.notes.unidentifiedOrderLines).toBe(2);
    expect(report.orderLines.rows).toHaveLength(2);
  });

  it('never merges an unattributed line into another scope\u2019s row', () => {
    const report = scoutReport({
      orderLines: [scoutLine('o-1', 'li-1', 500, null), scoutLine('o-1', 'li-1', 500, null), scoutLine('o-2', 'li-2', 700, 'uc-1')],
    });
    expect(report.scouts.rows.map((row) => row.unitCampaignId)).toEqual(['uc-1', null]);
    expect(report.scouts.rows.map((row) => row.individualSalesCents)).toEqual([700, 500]);
    expect(report.notes.unattributedOrderLines).toBe(1);
  });

  it('prints a Scout with nothing read as one zero row, never as an absent total', () => {
    const report = scoutReport({ custody: [scoutCustody(0)] });
    expect(report.scouts.rows).toHaveLength(1);
    expect(report.scouts.rows.every((row) => row.totalApprovedSalesCents === 0)).toBe(true);
    expect(report.orderLines.rows).toEqual([]);
    expect(report.pending.rows).toEqual([]);
  });
});

describe('Unit seller money by state (§7.5.1)', () => {
  function sellerLine(orderId: string, lineItemId: string | null, subtotalCents: number): SellerOrderLineFact {
    return {
      orderId,
      lineItemId,
      campaignId: 'camp-1',
      profileId: SCOUT,
      unitCampaignId: 'uc-1',
      productId: 'p-caramel',
      productName: 'Caramel popcorn',
      quantity: 2,
      fulfilledQuantity: 2,
      subtotalCents,
      orderDate: '2026-10-01T00:00:00Z',
    };
  }

  function sellerCredit(allocationId: string, amountCents: number, status: string, finalizationId = 'fin-2', versionNumber = 2): SellerCreditFact {
    return {
      allocationId,
      finalizationId,
      versionNumber,
      showAndSellId: 'ev-1',
      unitCampaignId: 'uc-1',
      campaignId: 'camp-1',
      profileId: SCOUT,
      actualMinutes: 90,
      baseAmountCents: amountCents,
      roundingCreditCents: 0,
      amountCents,
      status,
    };
  }

  function sellerPending(showAndSellId: string, pendingAmountCents: number): SellerPendingFact {
    return { showAndSellId, unitCampaignId: 'uc-1', campaignId: 'camp-1', profileId: SCOUT, pendingAmountCents };
  }

  function seller(input: Partial<SellerReportInput> = {}): SellerReportResult {
    return assembleSellerReport({ unitCampaignId: 'uc-1', orderLines: [], creditRows: [], pendingAllocations: [], roster: [], ...input }, HEADER);
  }

  it('splits one allocation\u2019s cents into approved, suspended, and superseded, and totals only what stands', () => {
    const report = seller({
      orderLines: [sellerLine('o-1', 'li-1', 900), sellerLine('o-1', 'li-1', 900), sellerLine('o-2', null, 300), sellerLine('o-2', null, 300)],
      creditRows: [sellerCredit('al-1', 1000, 'APPROVED'), sellerCredit('al-2', 300, 'SUSPENDED'), sellerCredit('al-3', 200, 'SUPERSEDED')],
      pendingAllocations: [sellerPending('ev-1', 400), sellerPending('ev-2', 150)],
    });
    const row = report.sellers.rows[0];
    expect({
      individualSalesCents: row.individualSalesCents,
      orderLineCount: row.orderLineCount,
      approvedAllocationCents: row.approvedAllocationCents,
      approvedEventCount: row.approvedEventCount,
      suspendedAllocationCents: row.suspendedAllocationCents,
      supersededAllocationCents: row.supersededAllocationCents,
      pendingAllocationCents: row.pendingAllocationCents,
      pendingEventCount: row.pendingEventCount,
      totalApprovedSalesCents: row.totalApprovedSalesCents,
    }).toEqual({
      individualSalesCents: 1500,
      orderLineCount: 3,
      approvedAllocationCents: 1000,
      approvedEventCount: 1,
      suspendedAllocationCents: 300,
      supersededAllocationCents: 200,
      pendingAllocationCents: 550,
      pendingEventCount: 2,
      totalApprovedSalesCents: 2500,
    });
    expect(report.deduplication).toMatchObject({ duplicateOrderLines: 1, duplicateCreditRows: 0, unidentifiedOrderLines: 2 });
    expect(totalValue(report.sellers.totals, 'totalApprovedSalesCents')).toBe(2500);
  });

  it('folds a re-read of one allocation and refuses one allocation with two answers', () => {
    const folded = seller({ creditRows: [sellerCredit('al-1', 1000, 'APPROVED'), sellerCredit('al-1', 1000, 'APPROVED')] });
    expect(folded.sellers.rows[0].approvedAllocationCents).toBe(1000);
    expect(folded.deduplication.duplicateCreditRows).toBe(1);

    expect(() => seller({ creditRows: [sellerCredit('al-1', 1000, 'APPROVED'), sellerCredit('al-1', 400, 'SUSPENDED')] })).toThrow(/answered twice/);
  });

  it('prints each folded Order line once, and keeps two legacy lines apart', () => {
    const report = seller({ orderLines: [sellerLine('o-1', 'li-1', 900), sellerLine('o-1', 'li-1', 900), sellerLine('o-2', null, 300), sellerLine('o-2', null, 300)] });
    expect(report.orderLines.rows.map((row) => row.lineKey)).toEqual(['line:o-1:li-1', 'legacy:o-2:p-caramel:1', 'legacy:o-2:p-caramel:2']);
    expect(totalValue(report.orderLines.totals, 'subtotalCents')).toBe(1500);
  });

  it('reads the roster state the row holds now, and says UNKNOWN when no row speaks', () => {
    const roster: RosterFact[] = [
      { unitCampaignId: 'uc-1', campaignId: 'camp-1', profileId: SCOUT, scoutName: 'Avery', campaignName: 'Troop 1', status: 'ACTIVE', joinedAt: '2026-01-01T00:00:00Z', removedAt: null },
    ];
    expect(rosterStateOf(roster)).toBe('ACTIVE');
    expect(rosterStateOf([])).toBe('UNKNOWN');
    expect(currentMembership([])).toBeUndefined();
    const report = seller({ orderLines: [sellerLine('o-1', 'li-1', 900)], roster });
    expect(report.sellers.rows[0]).toMatchObject({ scoutName: 'Avery', campaignName: 'Troop 1', membershipState: 'ACTIVE' });
  });

  it('prints a Unit with no sales as empty rows and zero totals', () => {
    const report = seller();
    expect(report.sellers.rows).toEqual([]);
    expect(report.orderLines.rows).toEqual([]);
    expect(report.sellers.totals.every((total) => total.value === 0)).toBe(true);
  });

  it('refuses a line, credit, or pending share from another Unit Campaign', () => {
    const crossedLine = { ...sellerLine('o-1', 'li-1', 900), unitCampaignId: 'uc-2' };
    const crossedCredit = { ...sellerCredit('al-1', 1000, 'APPROVED'), unitCampaignId: 'uc-2' };
    const crossedPending = { ...sellerPending('ev-1', 400), unitCampaignId: 'uc-2' };
    expect(() => seller({ orderLines: [crossedLine] })).toThrow(/uc-2/);
    expect(() => seller({ creditRows: [crossedCredit] })).toThrow(/uc-2/);
    expect(() => seller({ pendingAllocations: [crossedPending] })).toThrow(/uc-2/);
  });
});
