import { describe, it, expect } from 'vitest';
import { ReportScopeError } from './reportModel';
import {
  assembleInventoryReport,
  councilNeeds,
  CUSTODY_COLUMNS,
  INVENTORY_COLUMNS,
  openAllocationQuantity,
  obligationRemaining,
  type InventoryReportInput,
} from './inventoryReport';

const HEADER = {
  generatedAt: '2026-12-15T20:00:00Z',
  filters: [] as string[],
  sourceVersions: { 'balance:uc-1:p-1': 4 },
};

function baseInput(overrides: Partial<InventoryReportInput> = {}): InventoryReportInput {
  return {
    unitCampaignId: 'uc-1',
    balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 16, councilOnOrderQty: 5 }],
    custody: [
      { unitCampaignId: 'uc-1', productId: 'p-1', profileId: 'sc-1', withScoutQty: 4 },
      { unitCampaignId: 'uc-1', productId: 'p-1', profileId: 'sc-2', withScoutQty: 6 },
    ],
    allocations: [
      {
        unitCampaignId: 'uc-1',
        productId: 'p-1',
        showAndSellId: 'ev-1',
        status: 'OPEN',
        allocatedQty: 6,
        soldQty: 2,
        releasedQty: 0,
        remainingQty: 4,
      },
      {
        unitCampaignId: 'uc-1',
        productId: 'p-1',
        showAndSellId: 'ev-2',
        status: 'RELEASED',
        allocatedQty: 5,
        soldQty: 0,
        releasedQty: 5,
        remainingQty: 0,
      },
    ],
    obligations: [
      {
        unitCampaignId: 'uc-1',
        productId: 'p-1',
        status: 'OPEN',
        originalQty: 12,
        fulfilledQty: 0,
        cancelledQty: 0,
        reservedQty: 10,
        remainingQty: 12,
      },
      {
        unitCampaignId: 'uc-1',
        productId: 'p-1',
        status: 'CLOSED',
        originalQty: 3,
        fulfilledQty: 3,
        cancelledQty: 0,
        reservedQty: 0,
        remainingQty: 0,
      },
    ],
    orderLines: [
      { unitCampaignId: 'uc-1', productId: 'p-1', quantity: 10, fulfilledQuantity: 0 },
      { unitCampaignId: 'uc-1', productId: 'p-1', quantity: 4, fulfilledQuantity: 4 },
    ],
    productNames: { 'p-1': 'Caramel' },
    scoutNames: { 'sc-1': 'Avery', 'sc-2': 'Blake' },
    ...overrides,
  };
}

describe('Stage 6 Council Needs oracle: 4/8 → 4/8 → 3/7 (§7.2.2)', () => {
  it('holds both needs across a Kernel fulfillment, then drops both by one on an external one', () => {
    const initial = assembleInventoryReport(baseInput(), HEADER);
    const row = initial.table.rows[0];
    expect(row.sellableKernelQty).toBe(6);
    expect(row.unassignedKernelQty).toBe(2);
    expect(row.coveredWeOweQty).toBe(10);
    expect(row.uncoveredWeOweQty).toBe(2);
    expect(row.actualDemandQty).toBe(12);
    expect(row.physicalStockNeed).toBe(6);
    expect(row.afterAssignmentsNeed).toBe(10);

    const afterKernel = assembleInventoryReport(
      baseInput({
        balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 15, councilOnOrderQty: 5 }],
        obligations: [
          {
            unitCampaignId: 'uc-1',
            productId: 'p-1',
            status: 'OPEN',
            originalQty: 12,
            fulfilledQty: 1,
            cancelledQty: 0,
            reservedQty: 9,
            remainingQty: 11,
          },
        ],
      }),
      HEADER,
    ).table.rows[0];
    expect(afterKernel.sellableKernelQty).toBe(6);
    expect(afterKernel.uncoveredWeOweQty).toBe(2);
    expect(afterKernel.physicalStockNeed).toBe(6);
    expect(afterKernel.afterAssignmentsNeed).toBe(10);

    const afterExternal = assembleInventoryReport(
      baseInput({
        balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 15, councilOnOrderQty: 5 }],
        obligations: [
          {
            unitCampaignId: 'uc-1',
            productId: 'p-1',
            status: 'OPEN',
            originalQty: 12,
            fulfilledQty: 2,
            cancelledQty: 0,
            reservedQty: 9,
            remainingQty: 10,
          },
        ],
      }),
      HEADER,
    ).table.rows[0];
    expect(afterExternal.sellableKernelQty).toBe(6);
    expect(afterExternal.uncoveredWeOweQty).toBe(1);
    expect(afterExternal.actualDemandQty).toBe(11);
    expect(afterExternal.physicalStockNeed).toBe(5);
    expect(afterExternal.afterAssignmentsNeed).toBe(9);
  });

  it('steps 4/8 → 4/8 → 3/7 over raw Order lines', () => {
    const withoutWeOwe = baseInput({
      balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 6, councilOnOrderQty: 5 }],
      obligations: [],
    });
    const step1 = assembleInventoryReport(withoutWeOwe, HEADER).table.rows[0];
    expect([step1.physicalStockNeed, step1.afterAssignmentsNeed]).toEqual([4, 8]);

    const step2 = assembleInventoryReport(
      {
        ...withoutWeOwe,
        balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 5, councilOnOrderQty: 5 }],
        orderLines: [{ unitCampaignId: 'uc-1', productId: 'p-1', quantity: 10, fulfilledQuantity: 1 }],
      },
      HEADER,
    ).table.rows[0];
    expect([step2.physicalStockNeed, step2.afterAssignmentsNeed]).toEqual([4, 8]);

    const step3 = assembleInventoryReport(
      {
        ...withoutWeOwe,
        balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 5, councilOnOrderQty: 5 }],
        orderLines: [{ unitCampaignId: 'uc-1', productId: 'p-1', quantity: 10, fulfilledQuantity: 2 }],
      },
      HEADER,
    ).table.rows[0];
    expect([step3.physicalStockNeed, step3.afterAssignmentsNeed]).toEqual([3, 7]);
  });
});

describe('empty demand, negative clamp, and custody/on-order separation (§7.2.2)', () => {
  it('answers zero need for a stocked product with no demand rows', () => {
    const report = assembleInventoryReport(baseInput({ orderLines: [], obligations: [], productNames: {} }), HEADER);
    const row = report.table.rows[0];
    expect(row.productName).toBe('p-1');
    expect(row.actualDemandQty).toBe(0);
    expect(row.physicalStockNeed).toBe(0);
    expect(row.afterAssignmentsNeed).toBe(0);
    expect(report.table.rows).toHaveLength(1);
  });

  it('answers an empty table and zero totals when nothing is stocked or demanded', () => {
    const report = assembleInventoryReport(
      {
        unitCampaignId: 'uc-1',
        balances: [],
        custody: [],
        allocations: [],
        obligations: [],
        orderLines: [],
      },
      HEADER,
    );
    expect(report.table.rows).toEqual([]);
    expect(report.table.totals.find((total) => total.key === 'physicalStockNeed')?.value).toBe(0);
    expect(report.custody.rows).toEqual([]);
  });

  it('clamps both needs at zero rather than reporting a negative need', () => {
    expect(councilNeeds({ demandQty: 3, sellableKernelQty: 6, unassignedKernelQty: 9 })).toEqual({
      physicalStockNeed: 0,
      afterAssignmentsNeed: 0,
    });
    const overage = assembleInventoryReport(
      baseInput({
        balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 20, councilOnOrderQty: 99 }],
        allocations: [
          {
            unitCampaignId: 'uc-1',
            productId: 'p-1',
            showAndSellId: 'ev-1',
            status: 'OPEN',
            allocatedQty: 30,
            soldQty: 0,
            releasedQty: 0,
            remainingQty: 30,
          },
        ],
      }),
      HEADER,
    ).table.rows[0];
    expect(overage.sellableKernelQty).toBe(10);
    expect(overage.assignmentOverageQty).toBe(20);
    expect(overage.unassignedKernelQty).toBe(0);
    expect(overage.actualDemandQty).toBe(12);
    expect(overage.physicalStockNeed).toBe(2);
    expect(overage.afterAssignmentsNeed).toBe(12);

    const covered = assembleInventoryReport(
      baseInput({
        balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 40, councilOnOrderQty: 99 }],
        allocations: [
          {
            unitCampaignId: 'uc-1',
            productId: 'p-1',
            showAndSellId: 'ev-1',
            status: 'OPEN',
            allocatedQty: 4,
            soldQty: 0,
            releasedQty: 0,
            remainingQty: 4,
          },
        ],
      }),
      HEADER,
    ).table.rows[0];
    expect(covered.assignmentOverageQty).toBe(0);
    expect(covered.actualDemandQty).toBe(12);
    expect(covered.physicalStockNeed).toBe(0);
    expect(covered.afterAssignmentsNeed).toBe(0);
  });

  it('never subtracts With Scout stock or Council on-order supply from either need', () => {
    const base = baseInput();
    const baseline = assembleInventoryReport(base, HEADER).table.rows[0];
    for (const withScout of [0, 7, 100]) {
      for (const onOrder of [0, 5, 999]) {
        const variant = assembleInventoryReport(
          {
            ...base,
            custody: [{ unitCampaignId: 'uc-1', productId: 'p-1', profileId: 'sc-1', withScoutQty: withScout }],
            balances: [{ unitCampaignId: 'uc-1', productId: 'p-1', kernelPhysicalQty: 16, councilOnOrderQty: onOrder }],
          },
          HEADER,
        ).table.rows[0];
        expect(variant.physicalStockNeed).toBe(baseline.physicalStockNeed);
        expect(variant.afterAssignmentsNeed).toBe(baseline.afterAssignmentsNeed);
        expect(variant.councilOnOrderQty).toBe(onOrder);
        expect(variant.withScoutQty).toBe(withScout);
      }
    }
  });

  it('treats a cancelled allocation as owing nothing', () => {
    const row = {
      unitCampaignId: 'uc-1',
      productId: 'p-1',
      showAndSellId: 'ev-1',
      status: 'CANCELLED',
      allocatedQty: 5,
      soldQty: 0,
      releasedQty: 0,
      remainingQty: 5,
    };
    expect(openAllocationQuantity(row)).toBe(0);
  });
});

describe('source reconciliation (§7.2.2)', () => {
  it('reconciles custody, allocations, obligations, and Order lines to their raw rows', () => {
    const report = assembleInventoryReport(baseInput(), HEADER);
    const row = report.table.rows[0];

    const custodySum = report.custody.rows.reduce((total, entry) => total + Number(entry.withScoutQty), 0);
    expect(report.custody.rows.map((entry) => entry.scoutName)).toEqual(['Avery', 'Blake']);
    expect(row.withScoutQty).toBe(10);
    expect(custodySum).toBe(row.withScoutQty);
    expect(row.totalUnitOwnedUndeliveredQty).toBe(26);

    expect(row.assignedOpenQty).toBe(4);
    expect(row.sellableKernelQty).toBe(6);
    expect(row.unassignedKernelQty).toBe(2);

    expect(row.coveredWeOweQty).toBe(10);
    expect(row.uncoveredWeOweQty).toBe(2);
    expect(row.coveredWeOweQty + row.uncoveredWeOweQty).toBe(12);

    expect(row.orderDemandQty).toBe(10);
    expect(row.actualDemandQty).toBe(10 + row.uncoveredWeOweQty);

    const totalFor = (key: string) => report.table.totals.find((total) => total.key === key)?.value;
    expect(totalFor('physicalStockNeed')).toBe(row.physicalStockNeed);
    expect(totalFor('afterAssignmentsNeed')).toBe(row.afterAssignmentsNeed);
  });
});

describe('stale quantities, row scope, and the tables a screen prints (review round 2)', () => {
  it('caps coverage at what the line still owes, so sellable stock never goes negative', () => {
    const report = assembleInventoryReport(
      baseInput({
        obligations: [
          {
            unitCampaignId: 'uc-1',
            productId: 'p-1',
            status: 'OPEN',
            originalQty: 4,
            fulfilledQty: 3,
            cancelledQty: 0,
            reservedQty: 9,
            remainingQty: 4,
          },
        ],
      }),
      HEADER,
    );
    const row = report.table.rows[0];
    expect(row.coveredWeOweQty).toBe(1);
    expect(row.uncoveredWeOweQty).toBe(0);
    expect(row.sellableKernelQty).toBe(15);
    expect(row.coveredWeOweQty + row.uncoveredWeOweQty).toBe(1);
  });

  it('derives the remainder from ordered, fulfilled and cancelled, as weOweReport does', () => {
    const row = {
      unitCampaignId: 'uc-1',
      productId: 'p-1',
      status: 'OPEN' as const,
      originalQty: 10,
      fulfilledQty: 4,
      cancelledQty: 3,
      reservedQty: 0,
      remainingQty: 10,
    };
    expect(obligationRemaining(row)).toBe(3);
    const report = assembleInventoryReport(baseInput({ obligations: [row] }), HEADER);
    expect(report.table.rows[0].uncoveredWeOweQty).toBe(3);
  });

  it('refuses a row that belongs to another Unit Campaign', () => {
    const foreign = { unitCampaignId: 'uc-2', productId: 'p-1', profileId: 'sc-9', withScoutQty: 7 };
    expect(() => assembleInventoryReport(baseInput({ custody: [foreign] }), HEADER)).toThrow(ReportScopeError);
    expect(() => assembleInventoryReport(baseInput({ custody: [foreign] }), HEADER)).toThrow(
      /Custody balance p-1 belongs to Unit Campaign uc-2, not uc-1/,
    );
    const foreignOrder = { unitCampaignId: 'uc-2', productId: 'p-1', quantity: 5, fulfilledQuantity: 0 };
    expect(() => assembleInventoryReport(baseInput({ orderLines: [foreignOrder] }), HEADER)).toThrow(
      /Order line p-1 belongs to Unit Campaign uc-2/,
    );
  });

  it('prints custody through the same table contract as the product rows', () => {
    const report = assembleInventoryReport(baseInput(), HEADER);
    expect(report.custody.columns).toBe(CUSTODY_COLUMNS);
    expect(report.custody.rows.map((row) => [row.productName, row.scoutName, row.withScoutQty])).toEqual([
      ['Caramel', 'Avery', 4],
      ['Caramel', 'Blake', 6],
    ]);
    expect(report.custody.totals.map((total) => [total.key, total.value])).toEqual([['withScoutQty', 10]]);
  });

  it('shows the product name it sorted by, and names the Council need this Unit leads with', () => {
    const report = assembleInventoryReport(baseInput({ primaryBasis: 'AFTER_ASSIGNMENTS' }), HEADER);
    expect(report.table.columns.filter((column) => column.key === 'productName').map((column) => column.kind)).toEqual([
      'text',
    ]);
    expect(report.table.rows[0]?.productName).toBe('Caramel');
    expect(report.councilNeedBasis).toBe('AFTER_ASSIGNMENTS');
    expect(assembleInventoryReport(baseInput(), HEADER).councilNeedBasis).toBe('PHYSICAL_STOCK');
  });
});

describe('openness read from quantities, not the stored word (third verdict)', () => {
  it('counts a row stored closed that still carries quantity, as We Owe does', () => {
    const lagging = {
      unitCampaignId: 'uc-1',
      productId: 'p-1',
      status: 'CLOSED',
      originalQty: 5,
      fulfilledQty: 0,
      cancelledQty: 0,
      reservedQty: 1,
      remainingQty: 0,
    };
    const report = assembleInventoryReport(baseInput({ obligations: [lagging], orderLines: [] }), HEADER);
    const row = report.table.rows[0];
    expect(row.coveredWeOweQty).toBe(1);
    expect(row.uncoveredWeOweQty).toBe(4);
    expect(row.actualDemandQty).toBe(4);
    expect(row.sellableKernelQty).toBe(15);
  });

  it('still excludes a line whose quantities say it is closed', () => {
    const closed = {
      unitCampaignId: 'uc-1',
      productId: 'p-1',
      status: 'OPEN',
      originalQty: 5,
      fulfilledQty: 5,
      cancelledQty: 0,
      reservedQty: 0,
      remainingQty: 0,
    };
    const row = assembleInventoryReport(baseInput({ obligations: [closed] }), HEADER).table.rows[0];
    expect(row.coveredWeOweQty).toBe(0);
    expect(row.uncoveredWeOweQty).toBe(0);
  });

  it('uses standardized Unit stock and Stock with Scouts column labels', () => {
    const labels = INVENTORY_COLUMNS.map((col) => col.label);
    expect(labels).toContain('Unit stock physical on hand');
    expect(labels).toContain('Sellable Unit stock');
    expect(labels).toContain('Unassigned Unit stock');
    expect(labels).toContain('Stock with Scouts');
    expect(CUSTODY_COLUMNS.map((col) => col.label)).toContain('Stock with Scouts');
  });
});
