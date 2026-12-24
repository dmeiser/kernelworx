import { describe, it, expect } from 'vitest';
import {
  CURRENT_SUMMARY_COLUMNS,
  HISTORICAL_SUMMARY_COLUMNS,
  SALE_COLUMNS,
  SHARE_COLUMNS,
  assembleCurrentShowAndSellReport,
  assembleHistoricalShowAndSellReport,
  confirmedMinutesByScout,
  expectedCashCents,
  ShowAndSellAssemblyError,
  splitShares,
  summaryTableOf,
  wholeEventPoolCents,
  type CurrentSaleFact,
  type EventAllocationSummaryFact,
  type FinalizationCreditFact,
  type FinalizationFact,
  type FrozenSaleSnapshotFact,
  type ShowAndSellEventFact,
  type SignupFact,
} from './showSellReport';
import { formatCell } from './reportModel';
import { buildCsv } from './reportCsv';
import { reportPrintHtml } from './reportPrint';
import { buildWorkbookBytes } from './reportXlsx';
import { parseCsvText, splitBlocks } from '../../tests/csvReader';
import * as XLSX from 'xlsx';

const HEADER = { generatedAt: '2026-12-15T20:00:00Z', filters: [] as string[], sourceVersions: {} };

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

function signup(
  profileId: string,
  slotId: string,
  minutes: number,
  status = 'ACTIVE',
  confirmed: string | null = 'kernel-1',
): SignupFact {
  return {
    showAndSellId: 'ev-1',
    slotId,
    profileId,
    campaignId: 'camp-1',
    status,
    actualMinutes: minutes,
    confirmedByAccountId: confirmed,
  };
}

function line(productId: string, priceCents: number, immediateQty: number, weOweQty = 0) {
  return {
    lineItemId: `line-${productId}`,
    productId,
    productNameSnapshot: productId === 'p-caramel' ? 'Caramel' : 'Chocolate',
    unitPriceCentsSnapshot: priceCents,
    immediateQty,
    weOweQty,
    subtotalCents: priceCents * (immediateQty + weOweQty),
  };
}

function payment(methodCode: string, otherDetails: string | null = null) {
  return { methodCode, displayName: methodCode === 'OTHER' ? 'Split at the table' : methodCode, otherDetails };
}

function sale(
  saleId: string,
  totalCents: number,
  methodCode: string,
  lines: ReturnType<typeof line>[],
  status = 'ACTIVE',
  saleAt = '2026-11-07T15:00:00Z',
): CurrentSaleFact {
  return {
    saleId,
    showAndSellId: 'ev-1',
    saleAt,
    buyerName: 'Nora',
    paymentMethodSnapshot: payment(methodCode),
    totalCents,
    status,
    lineItems: lines,
  };
}

function snapshot(
  saleId: string,
  totalCents: number,
  methodCode: string,
  lines: ReturnType<typeof line>[],
  saleAt = '2026-11-07T15:00:00Z',
): FrozenSaleSnapshotFact {
  return {
    finalizationId: 'fin-1',
    saleId,
    saleAt,
    buyerName: 'Nora',
    paymentMethodSnapshot: payment(methodCode),
    totalCents,
    lineItems: lines,
  };
}

function finalization(overrides: Partial<FinalizationFact> = {}): FinalizationFact {
  return {
    finalizationId: 'fin-1',
    showAndSellId: 'ev-1',
    versionNumber: 1,
    status: 'APPROVED',
    wholePoolCents: 6000,
    splitMethod: 'TIME_WORKED',
    sourceEventVersion: 7,
    approvedAt: '2026-11-08T10:00:00Z',
    previousFinalizationId: null,
    cash: {
      calculatedExpectedCents: 6000,
      manualAdjustmentCents: 0,
      manualAdjustmentReason: null,
      adjustedExpectedCents: 6000,
      actualCashCents: 6000,
      discrepancyCents: 0,
      discrepancyExplanation: null,
    },
    ...overrides,
  };
}

function credit(
  profileId: string,
  minutes: number,
  base: number,
  rounding: number,
  status: string,
): FinalizationCreditFact {
  return {
    allocationId: `alloc-${profileId}`,
    finalizationId: 'fin-1',
    profileId,
    actualMinutes: minutes,
    baseAmountCents: base,
    roundingCreditCents: rounding,
    amountCents: base + rounding,
    status,
  };
}

const TIME_WORKED_SIGNUPS = [
  signup('sc-avery', 'slot-1', 180),
  signup('sc-blake', 'slot-2', 60),
  signup('sc-charlie', 'slot-2', 60),
  signup('sc-devon', 'slot-2', 60),
];

describe('the $60 time-worked split (§7.2.4)', () => {
  it('divides one $60 pool by confirmed minutes: $30, $10, $10, $10 (AC-24)', () => {
    const report = assembleCurrentShowAndSellReport(
      {
        event: event({ splitMethod: 'TIME_WORKED', weOweEnabled: true }),
        sales: [sale('sale-1', 6000, 'CASH', [line('p-caramel', 3000, 2)])],
        signups: [
          ...TIME_WORKED_SIGNUPS,
          signup('sc-ella', 'slot-1', 60, 'CANCELLED'),
          signup('sc-frank', 'slot-1', 60, 'ACTIVE', null),
        ],
        allocations: [],
      },
      HEADER,
    );
    expect(report.summary.wholePoolCents).toBe(6000);
    expect(report.shares.rows.map((row) => [row.profileId, row.baseAmountCents, row.amountCents])).toEqual([
      ['sc-avery', 3000, 3000],
      ['sc-blake', 1000, 1000],
      ['sc-charlie', 1000, 1000],
      ['sc-devon', 1000, 1000],
    ]);
    expect(report.summary.unassignedCents).toBe(0);
    expect(report.summary.allocatedCents).toBe(6000);
    expect(report.shares.rows.every((row) => row.status === 'PENDING')).toBe(true);
    expect(report.participation.rows.filter((row) => row.eligible)).toHaveLength(4);
  });

  it("lists one Scout's slots in slot order in the participation table", () => {
    const report = assembleCurrentShowAndSellReport(
      {
        event: event({ splitMethod: 'TIME_WORKED' }),
        sales: [sale('sale-1', 6000, 'CASH', [line('p-caramel', 3000, 2)])],
        signups: [signup('sc-avery', 'slot-2', 90), signup('sc-avery', 'slot-1', 90)],
        allocations: [],
      },
      HEADER,
    );
    expect(report.participation.rows.map((row) => [row.profileId, row.slotId])).toEqual([
      ['sc-avery', 'slot-1'],
      ['sc-avery', 'slot-2'],
    ]);
  });

  it("adds one Scout's minutes across slots, and ignores unconfirmed or cancelled work", () => {
    const minutes = confirmedMinutesByScout([
      signup('sc-avery', 'slot-1', 90),
      signup('sc-avery', 'slot-2', 90),
      signup('sc-ella', 'slot-1', 60, 'CANCELLED'),
      signup('sc-frank', 'slot-1', 60, 'ACTIVE', null),
    ]);
    expect([...minutes.entries()]).toEqual([['sc-avery', 180]]);
  });
});

describe('the $400 whole-event equal pool (§7.2.4)', () => {
  it('pools morning and afternoon sales into one $400 split, not two slot pools (SPLIT-02, AC-22)', () => {
    const sales = [
      sale('sale-am', 30000, 'CASH', [line('p-caramel', 3000, 10)], 'ACTIVE', '2026-11-07T14:20:00Z'),
      sale('sale-pm', 10000, 'OTHER', [line('p-choc', 2500, 4)], 'ACTIVE', '2026-11-07T16:40:00Z'),
    ];
    expect(wholeEventPoolCents(sales)).toBe(40000);
    const minutes = new Map([
      ['sc-a', 30],
      ['sc-b', 30],
      ['sc-c', 30],
      ['sc-d', 30],
    ]);
    const split = splitShares(40000, minutes, 'EQUAL');
    expect(split.shares.map((share) => share.amountCents)).toEqual([10000, 10000, 10000, 10000]);
    expect(split.unassignedCents).toBe(0);
    expect(split.shares.reduce((total, share) => total + share.amountCents, 0)).toBe(40000);
  });

  it('keeps a voided sale out of the pool', () => {
    const sales = [
      sale('sale-1', 30000, 'CASH', [line('p-caramel', 3000, 10)]),
      sale('sale-2', 5000, 'CASH', [line('p-caramel', 2500, 2)], 'VOID'),
    ];
    expect(wholeEventPoolCents(sales)).toBe(30000);
  });
});

describe('the $120 pool of cash, mixed, and We Owe sales (§7.2.4)', () => {
  const sales = [
    sale('sale-nora', 2500, 'CASH', [line('p-choc', 2500, 1)], 'ACTIVE', '2026-11-07T14:10:00Z'),
    sale('sale-quinn', 7500, 'OTHER', [line('p-choc', 2500, 1, 2)], 'ACTIVE', '2026-11-07T15:30:00Z'),
    sale('sale-sam', 2000, 'OTHER', [line('p-caramel', 2000, 1)], 'ACTIVE', '2026-11-07T16:10:00Z'),
  ];

  it('counts an open We Owe sale in the pool, and totals by snapshotted method (OWE-03, PAY-07)', () => {
    const report = assembleCurrentShowAndSellReport(
      { event: event({ weOweEnabled: true }), sales, signups: TIME_WORKED_SIGNUPS, allocations: [] },
      HEADER,
    );
    expect(report.summary.wholePoolCents).toBe(12000);
    expect(report.payments.rows).toEqual([
      { methodCode: 'CASH', saleCount: 1, totalCents: 2500 },
      { methodCode: 'OTHER', saleCount: 2, totalCents: 9500 },
    ]);
    expect(report.sales.rows.reduce((total, row) => total + Number(row.weOweQty), 0)).toBe(2);
  });

  it('takes expected cash from the Cash method alone, never parsing Other (CASH-01)', () => {
    expect(expectedCashCents(sales)).toBe(2500);
    const report = assembleCurrentShowAndSellReport({ event: event(), sales, signups: [], allocations: [] }, HEADER);
    expect(report.summary.expectedCashCents).toBe(2500);
  });
});

describe("exact-cent splitting and the Kernel's residue (§7.2.4, SPLIT-10)", () => {
  const minutes = new Map([
    ['sc-a', 60],
    ['sc-b', 60],
    ['sc-c', 60],
  ]);

  it('starts $100 three ways at $33.33 each with one cent unassigned', () => {
    const split = splitShares(10000, minutes, 'EQUAL');
    expect(split.shares.map((share) => share.baseAmountCents)).toEqual([3333, 3333, 3333]);
    expect(split.unassignedCents).toBe(1);
    expect(split.shares.reduce((total, share) => total + share.amountCents, 0)).toBe(9999);
  });

  it('places the Kernel-assigned cent on one Scout and reconciles to the pool exactly', () => {
    const split = splitShares(10000, minutes, 'EQUAL', new Map([['sc-b', 1]]));
    expect(split.shares.map((share) => [share.profileId, share.amountCents])).toEqual([
      ['sc-a', 3333],
      ['sc-b', 3334],
      ['sc-c', 3333],
    ]);
    expect(split.unassignedCents).toBe(0);
    expect(split.shares.reduce((total, share) => total + share.amountCents, 0)).toBe(10000);
  });

  it('refuses more cents than the residue, and a cent to a Scout with no confirmed work', () => {
    const over = splitShares(10000, minutes, 'EQUAL', new Map([['sc-b', 2]]));
    expect(over.error).toMatch(/assigns 2 cents, but the split left 1/);
    expect(over.shares).toEqual([]);
    const ineligible = splitShares(10000, minutes, 'EQUAL', new Map([['sc-zed', 1]]));
    expect(ineligible.error).toMatch(/sc-zed has no confirmed work/);
  });

  it('assembles the $100-over-three report with the draft cents already on the shares (SPLIT-10)', () => {
    const report = assembleCurrentShowAndSellReport(
      {
        event: event({ splitMethod: 'EQUAL' }),
        sales: [sale('sale-1', 10000, 'CASH', [line('p-caramel', 10000, 1)])],
        signups: [signup('sc-a', 'slot-1', 60), signup('sc-b', 'slot-2', 60), signup('sc-c', 'slot-3', 60)],
        allocations: [],
        roundingCredits: [{ profileId: 'sc-a', roundingCreditCents: 1 }],
      },
      HEADER,
    );
    expect(
      report.shares.rows.map((row) => [row.profileId, row.baseAmountCents, row.roundingCreditCents, row.amountCents]),
    ).toEqual([
      ['sc-a', 3333, 1, 3334],
      ['sc-b', 3333, 0, 3333],
      ['sc-c', 3333, 0, 3333],
    ]);
    expect(report.summary.unassignedCents).toBe(0);
    expect(report.summary.allocatedCents).toBe(10000);
  });

  it('gives no share at all when the draft cannot be a rounding answer, including a negative entry', () => {
    expect(() =>
      assembleCurrentShowAndSellReport(
        {
          event: event({ splitMethod: 'EQUAL' }),
          sales: [sale('sale-1', 10000, 'CASH', [line('p-caramel', 10000, 1)])],
          signups: [signup('sc-a', 'slot-1', 60), signup('sc-b', 'slot-2', 60), signup('sc-c', 'slot-3', 60)],
          allocations: [],
          roundingCredits: [{ profileId: 'sc-a', roundingCreditCents: -1 }],
        },
        HEADER,
      ),
    ).toThrow(ShowAndSellAssemblyError);
    expect(splitShares(10000, minutes, 'EQUAL', new Map([['sc-a', -1]])).error).toMatch(
      /no cent may be taken away by a draft/,
    );
  });

  it('refuses an impossible draft instead of printing zero shares as a result', () => {
    expect(() =>
      assembleCurrentShowAndSellReport(
        {
          event: event({ splitMethod: 'EQUAL' }),
          sales: [sale('sale-1', 10000, 'CASH', [line('p-caramel', 10000, 1)])],
          signups: [signup('sc-a', 'slot-1', 60)],
          allocations: [],
          roundingCredits: [{ profileId: 'sc-absent', roundingCreditCents: 1 }],
        },
        HEADER,
      ),
    ).toThrow(/has no confirmed work at this event/);
  });

  it('lets a preview list a participant it assigned nothing', () => {
    const report = assembleCurrentShowAndSellReport(
      {
        event: event({ splitMethod: 'EQUAL' }),
        sales: [sale('sale-1', 10000, 'CASH', [line('p-caramel', 10000, 1)])],
        signups: [signup('sc-a', 'slot-1', 60), signup('sc-b', 'slot-2', 60)],
        allocations: [],
        roundingCredits: [
          { profileId: 'sc-a', roundingCreditCents: 0 },
          { profileId: 'sc-absent', roundingCreditCents: 0 },
        ],
      },
      HEADER,
    );
    expect(report.shares.rows.map((row) => row.amountCents)).toEqual([5000, 5000]);
    expect(report.summary.unassignedCents).toBe(0);
  });

  it('never invents a rounding winner: TIME_WORKED floors each share and reports the residue', () => {
    const split = splitShares(
      10000,
      new Map([
        ['sc-a', 1],
        ['sc-b', 1],
        ['sc-c', 1],
      ]),
      'TIME_WORKED',
    );
    expect(split.shares.map((share) => share.baseAmountCents)).toEqual([3333, 3333, 3333]);
    expect(split.unassignedCents).toBe(1);
  });
});

describe('reopen and re-finalization (§7.2.4, SPLIT-07, REOPEN-03)', () => {
  const snapshots = [snapshot('sale-1', 6000, 'CASH', [line('p-caramel', 3000, 2)])];
  const live = [sale('sale-1', 6000, 'CASH', [line('p-caramel', 3000, 2)])];
  const work = [{ finalizationId: 'fin-1', slotId: 'slot-1', profileId: 'sc-avery', actualMinutes: 180 }];
  const returns = [
    {
      finalizationId: 'fin-1',
      productId: 'p-caramel',
      allocatedQty: 4,
      expectedQty: 1,
      actualQty: 1,
      varianceQty: 0,
      netStockEffectQty: 0,
      reason: null,
    },
  ];

  it("reports a suspended version's credit as suspended, with no approved credit standing", () => {
    const report = assembleHistoricalShowAndSellReport(
      {
        event: event({ status: 'REOPENED' }),
        finalization: finalization({ status: 'SUSPENDED' }),
        saleSnapshots: snapshots,
        workSnapshots: work,
        returnLines: returns,
        creditRows: [credit('sc-avery', 180, 6000, 0, 'SUSPENDED')],
      },
      HEADER,
    );
    expect(report.header.finalizationId).toBe('fin-1');
    expect(report.shares.rows.map((row) => [row.profileId, row.status, row.amountCents])).toEqual([
      ['sc-avery', 'SUSPENDED', 6000],
    ]);
    expect(report.summary.state).toBe('SUSPENDED');
    expect(report.summary.approvedCreditCents).toBe(0);
    expect(report.returns?.rows[0]?.productId).toBe('p-caramel');
  });

  it("shows the live report's shares as pending again while the event is reopened", () => {
    const report = assembleCurrentShowAndSellReport(
      {
        event: event({ status: 'REOPENED', splitMethod: 'TIME_WORKED' }),
        sales: live,
        signups: TIME_WORKED_SIGNUPS,
        allocations: [],
      },
      HEADER,
    );
    expect(report.summary.state).toBe('PENDING');
    expect(report.shares.rows.map((row) => row.status)).toEqual(['PENDING', 'PENDING', 'PENDING', 'PENDING']);
    expect(report.summary.allocatedCents).toBe(6000);
  });

  it('assembles the same report from a re-finalization that changed nothing', () => {
    const first = assembleHistoricalShowAndSellReport(
      {
        event: event({ status: 'REOPENED' }),
        finalization: finalization({ status: 'SUPERSEDED' }),
        saleSnapshots: snapshots,
        workSnapshots: work,
        returnLines: returns,
        creditRows: [credit('sc-avery', 180, 6000, 0, 'SUPERSEDED')],
      },
      HEADER,
    );
    const second = assembleHistoricalShowAndSellReport(
      {
        event: event({ status: 'FINALIZED' }),
        finalization: finalization({
          finalizationId: 'fin-2',
          versionNumber: 2,
          status: 'APPROVED',
          previousFinalizationId: 'fin-1',
        }),
        saleSnapshots: snapshots.map((row) => ({ ...row, finalizationId: 'fin-2' })),
        workSnapshots: work.map((row) => ({ ...row, finalizationId: 'fin-2' })),
        returnLines: returns.map((row) => ({ ...row, finalizationId: 'fin-2' })),
        creditRows: [{ ...credit('sc-avery', 180, 6000, 0, 'APPROVED'), finalizationId: 'fin-2' }],
      },
      HEADER,
    );
    expect(second.sales.rows).toEqual(first.sales.rows);
    expect(second.participation.rows).toEqual(first.participation.rows);
    expect(second.returns?.rows).toEqual(first.returns?.rows);
    expect(second.shares.rows.map((row) => [row.profileId, row.baseAmountCents, row.amountCents])).toEqual(
      first.shares.rows.map((row) => [row.profileId, row.baseAmountCents, row.amountCents]),
    );
    expect(second.summary.wholePoolCents).toBe(first.summary.wholePoolCents);
    expect(second.summary.approvedCreditCents).toBe(6000);
    expect(second.header.finalizationId).toBe('fin-2');
  });

  it("shows live allocations in the current report and the version's frozen allocation rows in a historical one", () => {
    const allocations: EventAllocationSummaryFact[] = [
      {
        productId: 'p-caramel',
        showAndSellId: 'ev-1',
        status: 'OPEN',
        allocatedQty: 4,
        soldQty: 2,
        releasedQty: 0,
        remainingQty: 2,
      },
    ];
    const current = assembleCurrentShowAndSellReport({ event: event(), sales: live, signups: [], allocations }, HEADER);
    expect(current.allocations.rows).toEqual([
      { productId: 'p-caramel', allocatedQty: 4, soldQty: 2, releasedQty: 0, remainingQty: 2 },
    ]);
    expect(current.allocations.totals.find((total) => total.key === 'allocatedQty')?.value).toBe(4);
    const historical = assembleHistoricalShowAndSellReport(
      {
        event: event(),
        finalization: finalization(),
        saleSnapshots: snapshots,
        workSnapshots: work,
        returnLines: [
          { ...returns[0], productId: 'p-caramel', allocatedQty: 4, expectedQty: 1, actualQty: 1 },
          { ...returns[0], productId: 'p-choc', allocatedQty: 2, expectedQty: 2, actualQty: 2 },
        ],
        creditRows: [credit('sc-avery', 180, 6000, 0, 'APPROVED')],
      },
      HEADER,
    );
    expect(historical.allocations.rows).toEqual([
      { productId: 'p-caramel', allocatedQty: 4, soldQty: 3, releasedQty: 1, remainingQty: 0 },
      { productId: 'p-choc', allocatedQty: 2, soldQty: 0, releasedQty: 2, remainingQty: 0 },
    ]);
    expect(historical.allocations.totals.map((total) => [total.key, total.value])).toEqual([
      ['allocatedQty', 6],
      ['soldQty', 3],
      ['releasedQty', 3],
      ['remainingQty', 0],
    ]);
  });

  function adjustedHistoricalReport() {
    return assembleHistoricalShowAndSellReport(
      {
        event: event(),
        finalization: finalization({
          cash: {
            calculatedExpectedCents: 6000,
            manualAdjustmentCents: -1500,
            manualAdjustmentReason: 'one $15.00 sale was check, not cash',
            adjustedExpectedCents: 4500,
            actualCashCents: 4500,
            discrepancyCents: 0,
            discrepancyExplanation: null,
          },
        }),
        saleSnapshots: snapshots,
        workSnapshots: work,
        returnLines: returns,
        creditRows: [credit('sc-avery', 180, 6000, 0, 'APPROVED')],
      },
      HEADER,
    );
  }

  function reportDataset(report: ReturnType<typeof adjustedHistoricalReport>) {
    return {
      header: report.header,
      tables: [
        { caption: 'Event summary', table: summaryTableOf(report.header, report.summary, true) },
        { caption: 'Inventory allocations', table: report.allocations },
      ],
    };
  }

  function blockWith<T>(blocks: readonly T[][][], column: number, label: T): readonly T[][] {
    const found = blocks.find((block) => block.some((row) => row[column] === label));
    if (!found) throw new Error(`No block has ${String(label)} in column ${String(column)}`);
    return found;
  }

  it('shows historical expected cash on the summary table, CSV, XLSX, and print', async () => {
    const report = adjustedHistoricalReport();
    const dataset = reportDataset(report);
    const summaryIndex = dataset.tables[0].table.columns.findIndex((column) => column.key === 'expectedCashCents');
    expect(formatCell('cents', dataset.tables[0].table.rows[0]?.expectedCashCents ?? null)).toBe('$60.00');

    const csvSummary = blockWith(splitBlocks(parseCsvText(buildCsv(dataset))), summaryIndex, 'Expected cash');
    expect(csvSummary[2][summaryIndex]).toBe('$60.00');

    const book = XLSX.read(new Uint8Array(await buildWorkbookBytes(dataset)), { type: 'array' });
    const sheetRows = XLSX.utils.sheet_to_json(book.Sheets[book.SheetNames[0]], {
      header: 1,
      raw: true,
    }) as unknown[][];
    const xlsxSummary = blockWith(splitBlocks(sheetRows), summaryIndex, 'Expected cash');
    expect(xlsxSummary[1][summaryIndex]).toBe(6000);

    const printHtml = reportPrintHtml(
      'Show & Sell',
      { header: report.header, table: dataset.tables[0].table },
      dataset.tables,
    );
    expect(printHtml).toContain('$60.00');
  });

  it('shows the frozen allocation table on CSV, XLSX, and print', async () => {
    const report = adjustedHistoricalReport();
    const dataset = reportDataset(report);
    const expectedHeader = ['Product', 'Assigned', 'Sold at the event', 'Released', 'Still owed to the event'];

    const csvAllocations = blockWith(splitBlocks(parseCsvText(buildCsv(dataset))), 0, 'Product');
    expect(csvAllocations[1]).toEqual(expectedHeader);
    expect(csvAllocations[2]).toEqual(['p-caramel', '4', '3', '1', '0']);

    const book = XLSX.read(new Uint8Array(await buildWorkbookBytes(dataset)), { type: 'array' });
    const sheetRows = XLSX.utils.sheet_to_json(book.Sheets[book.SheetNames[1]], {
      header: 1,
      raw: true,
    }) as unknown[][];
    const xlsxAllocations = blockWith(splitBlocks(sheetRows), 0, 'Product');
    expect(xlsxAllocations[1]).toEqual(['p-caramel', 4, 3, 1, 0]);

    const printHtml = reportPrintHtml(
      'Show & Sell',
      { header: report.header, table: report.allocations },
      dataset.tables,
    );
    expect(printHtml).toContain('p-caramel');
  });

  it('embeds a standalone CSP in report print HTML allowing only inline styles and data: images', () => {
    const report = adjustedHistoricalReport();
    const dataset = reportDataset(report);
    const printHtml = reportPrintHtml(
      'Show & Sell',
      { header: report.header, table: report.allocations },
      dataset.tables,
    );
    const doc = new DOMParser().parseFromString(printHtml, 'text/html');
    expect(doc.querySelector('head meta[http-equiv="Content-Security-Policy"]')?.getAttribute('content')).toBe(
      "default-src 'none'; img-src data:; style-src 'unsafe-inline'",
    );
  });

  it('orders a version of the return lines by product and totals the reconciliation', () => {
    const twoReturns = [
      {
        finalizationId: 'fin-1',
        productId: 'p-caramel',
        allocatedQty: 4,
        expectedQty: 1,
        actualQty: 0,
        varianceQty: 1,
        netStockEffectQty: 0,
        reason: 'short one box',
      },
      {
        finalizationId: 'fin-1',
        productId: 'p-choc',
        allocatedQty: 2,
        expectedQty: 2,
        actualQty: 2,
        varianceQty: 0,
        netStockEffectQty: 0,
        reason: null,
      },
    ];
    const report = assembleHistoricalShowAndSellReport(
      {
        event: event(),
        finalization: finalization(),
        saleSnapshots: snapshots,
        workSnapshots: work,
        returnLines: twoReturns,
        creditRows: [credit('sc-avery', 180, 6000, 0, 'APPROVED')],
      },
      HEADER,
    );
    expect(report.returns?.rows.map((row) => [row.productId, row.reason])).toEqual([
      ['p-caramel', 'short one box'],
      ['p-choc', ''],
    ]);
    expect(report.returns?.totals.find((total) => total.key === 'varianceQty')?.value).toBe(1);
  });

  it("prints each line at its own subtotal, and keeps an Other payment's detail (PAY-07)", () => {
    const multi: CurrentSaleFact = {
      saleId: 'sale-multi',
      showAndSellId: 'ev-1',
      saleAt: '2026-11-07T15:00:00Z',
      buyerName: null,
      paymentMethodSnapshot: {
        methodCode: 'OTHER',
        displayName: 'Split at the table',
        otherDetails: '$20 cash, $10 check',
      },
      totalCents: 5000,
      status: 'ACTIVE',
      lineItems: [line('p-caramel', 1000, 2), line('p-choc', 3000, 1)],
    };
    const report = assembleCurrentShowAndSellReport(
      { event: event(), sales: [multi], signups: [], allocations: [] },
      HEADER,
    );
    expect(
      report.sales.rows.map((row) => [
        row.productId,
        row.productName,
        row.lineSubtotalCents,
        row.totalCents,
        row.paymentOtherDetails,
      ]),
    ).toEqual([
      ['p-caramel', 'Caramel', 2000, 5000, '$20 cash, $10 check'],
      ['p-choc', 'Chocolate', 3000, 5000, '$20 cash, $10 check'],
    ]);
    expect(report.sales.totals.map((total) => [total.key, total.value])).toEqual([
      ['immediateQty', 3],
      ['weOweQty', 0],
      ['lineSubtotalCents', 5000],
    ]);
    expect(report.sales.rows[0]?.buyerName).toBe('');
    expect(report.payments.rows).toEqual([{ methodCode: 'OTHER', totalCents: 5000, saleCount: 1 }]);
  });

  it('prints a frozen snapshot as the version saw it, asking no live state of it', () => {
    const frozen = snapshot('sale-1', 6000, 'CASH', [line('p-caramel', 3000, 2)]);
    const report = assembleHistoricalShowAndSellReport(
      {
        event: event(),
        finalization: finalization(),
        saleSnapshots: [frozen],
        workSnapshots: work,
        returnLines: returns,
        creditRows: [credit('sc-avery', 180, 6000, 0, 'APPROVED')],
      },
      HEADER,
    );
    expect(report.sales.rows.map((row) => [row.saleId, row.status, row.lineSubtotalCents])).toEqual([
      ['sale-1', null, 6000],
    ]);
    expect(report.payments.rows).toEqual([{ methodCode: 'CASH', totalCents: 6000, saleCount: 1 }]);
  });

  it('prints the split method the version froze, never the one a reopened draft holds now (§5.3.2, CASH-02)', () => {
    const adjusted = {
      calculatedExpectedCents: 6000,
      manualAdjustmentCents: -150,
      manualAdjustmentReason: 'one $1.50 sale was check, not cash',
      adjustedExpectedCents: 5850,
      actualCashCents: 5850,
      discrepancyCents: 0,
      discrepancyExplanation: null,
    };
    const report = assembleHistoricalShowAndSellReport(
      {
        event: event({ status: 'REOPENED', splitMethod: 'EQUAL' }),
        finalization: finalization({ splitMethod: 'TIME_WORKED', status: 'SUSPENDED', cash: adjusted }),
        saleSnapshots: snapshots,
        workSnapshots: work,
        returnLines: returns,
        creditRows: [credit('sc-avery', 180, 6000, 0, 'SUSPENDED')],
      },
      HEADER,
    );
    expect(report.summary.splitMethod).toBe('TIME_WORKED');
    expect(report.summary.manualAdjustmentCents).toBe(-150);
    expect(report.summary.manualAdjustmentReason).toBe('one $1.50 sale was check, not cash');
    expect(report.summary.adjustedExpectedCents).toBe(5850);
    expect(report.summary.expectedCashCents).toBe(6000);
  });

  it("shows the live report's split method as the event holds it", () => {
    expect(
      assembleCurrentShowAndSellReport(
        { event: event({ splitMethod: 'TIME_WORKED' }), sales: live, signups: [], allocations: [] },
        HEADER,
      ).summary.splitMethod,
    ).toBe('TIME_WORKED');
  });

  it('breaks a sale-time tie on the sale identity, and an allocation tie on product order', () => {
    const sameMinute = [
      sale('sale-b', 2000, 'CASH', [line('p-choc', 2000, 1)], 'ACTIVE', '2026-11-07T15:00:00Z'),
      sale('sale-a', 1000, 'CASH', [line('p-choc', 1000, 1)], 'ACTIVE', '2026-11-07T15:00:00Z'),
    ];
    const tied = assembleCurrentShowAndSellReport(
      { event: event(), sales: sameMinute, signups: [], allocations: [] },
      HEADER,
    );
    expect(tied.sales.rows.map((row) => row.saleId)).toEqual(['sale-a', 'sale-b']);
    const allocations: EventAllocationSummaryFact[] = [
      {
        productId: 'p-choc',
        showAndSellId: 'ev-1',
        status: 'OPEN',
        allocatedQty: 2,
        soldQty: 0,
        releasedQty: 0,
        remainingQty: 2,
      },
      {
        productId: 'p-choc',
        showAndSellId: 'ev-1',
        status: 'OPEN',
        allocatedQty: 3,
        soldQty: 0,
        releasedQty: 0,
        remainingQty: 3,
      },
    ];
    const report = assembleCurrentShowAndSellReport(
      { event: event(), sales: sameMinute, signups: [], allocations },
      HEADER,
    );
    expect(report.allocations.rows.map((row) => row.allocatedQty)).toEqual([2, 3]);
  });
});

describe('row scope, voids, and what the participation table totals (review round 2)', () => {
  it('refuses a fact that belongs to another Show & Sell event', () => {
    const foreignSale = { ...sale('sale-9', 5000, 'CASH', [line('p-caramel', 5000, 1)]), showAndSellId: 'ev-2' };
    expect(() =>
      assembleCurrentShowAndSellReport({ event: event(), sales: [foreignSale], signups: [], allocations: [] }, HEADER),
    ).toThrow(/Sale sale-9 belongs to Show & Sell event ev-2, not ev-1/);
    const foreignSignup = { ...signup('sc-a', 'slot-1', 60), showAndSellId: 'ev-2' };
    expect(() =>
      assembleCurrentShowAndSellReport(
        { event: event(), sales: [], signups: [foreignSignup], allocations: [] },
        HEADER,
      ),
    ).toThrow(/Signup of Scout sc-a belongs to Show & Sell event ev-2/);
    const foreignAllocation: EventAllocationSummaryFact = {
      productId: 'p-caramel',
      showAndSellId: 'ev-2',
      status: 'OPEN',
      allocatedQty: 1,
      soldQty: 0,
      releasedQty: 0,
      remainingQty: 1,
    };
    expect(() =>
      assembleCurrentShowAndSellReport(
        { event: event(), sales: [], signups: [], allocations: [foreignAllocation] },
        HEADER,
      ),
    ).toThrow(/Allocation of product p-caramel belongs to Show & Sell event ev-2/);
  });

  it('excludes a voided sale from the sale rows and their totals, and says it was voided', () => {
    const voided = sale('sale-void', 7000, 'CASH', [line('p-caramel', 7000, 1)], 'VOIDED');
    const kept = sale('sale-keep', 6000, 'CASH', [line('p-choc', 6000, 1)]);
    const report = assembleCurrentShowAndSellReport(
      { event: event(), sales: [voided, kept], signups: [], allocations: [] },
      HEADER,
    );
    expect(report.sales.rows.map((row) => row.saleId)).toEqual(['sale-keep']);
    expect(report.sales.totals.map((total) => [total.key, total.value])).toEqual([
      ['immediateQty', 1],
      ['weOweQty', 0],
      ['lineSubtotalCents', 6000],
    ]);
    expect(report.summary.wholePoolCents).toBe(6000);
    expect(report.summary.voidedSaleCount).toBe(1);
  });

  it('totals only the minutes that count toward the split, and marks the rest as not counting', () => {
    const report = assembleCurrentShowAndSellReport(
      {
        event: event({ splitMethod: 'TIME_WORKED' }),
        sales: [sale('sale-1', 10000, 'CASH', [line('p-caramel', 10000, 1)])],
        signups: [
          signup('sc-a', 'slot-1', 120),
          signup('sc-zero', 'slot-2', 0),
          signup('sc-gone', 'slot-3', 60, 'CANCELLED'),
          signup('sc-maybe', 'slot-4', 60, 'ACTIVE', null),
        ],
        allocations: [],
      },
      HEADER,
    );
    expect(report.participation.totals.map((total) => [total.key, total.value])).toEqual([['actualMinutes', 120]]);
    expect(report.participation.rows.map((row) => [row.profileId, row.eligible])).toEqual([
      ['sc-a', true],
      ['sc-gone', false],
      ['sc-maybe', false],
      ['sc-zero', false],
    ]);
    expect(report.shares.rows.map((row) => [row.profileId, row.amountCents])).toEqual([['sc-a', 10000]]);
  });

  it('refuses a frozen collection that belongs to another version, or another event', () => {
    const work = [{ finalizationId: 'fin-1', slotId: 'slot-1', profileId: 'sc-avery', actualMinutes: 180 }];
    const base = {
      event: event(),
      finalization: finalization(),
      saleSnapshots: [snapshot('sale-1', 6000, 'CASH', [line('p-caramel', 3000, 2)])],
      workSnapshots: work,
      returnLines: [
        {
          finalizationId: 'fin-1',
          productId: 'p-caramel',
          allocatedQty: 4,
          expectedQty: 1,
          actualQty: 1,
          varianceQty: 0,
          netStockEffectQty: 0,
          reason: null,
        },
      ],
      creditRows: [credit('sc-avery', 180, 6000, 0, 'APPROVED')],
    };
    const mixed = {
      ...base,
      finalization: finalization({ finalizationId: 'fin-2' }),
      saleSnapshots: base.saleSnapshots.map((row) => ({ ...row, finalizationId: 'fin-2' })),
      workSnapshots: work.map((row) => ({ ...row, finalizationId: 'fin-2' })),
      returnLines: base.returnLines.map((row) => ({ ...row, finalizationId: 'fin-2' })),
    };
    expect(() => assembleHistoricalShowAndSellReport(mixed, HEADER)).toThrow(
      /Credit row frozen at fin-1 belongs to finalization version fin-1, not fin-2/,
    );
    expect(() =>
      assembleHistoricalShowAndSellReport({ ...base, finalization: finalization({ showAndSellId: 'ev-9' }) }, HEADER),
    ).toThrow(/Finalization fin-1 belongs to Show & Sell event ev-9, not ev-1/);
  });
});

function columnFormat(columns: readonly { key: string; format?: (value: string | number | boolean | null) => string }[], key: string) {
  const format = columns.find((column) => column.key === key)?.format;
  if (!format) throw new Error(`missing formatter for ${key}`);
  return format;
}

describe('display labels on Show & Sell report columns', () => {
  it('formats event, split, sale, and credit states while leaving null/empty blank', () => {
    const saleFmt = columnFormat(SALE_COLUMNS, 'status');
    const shareFmt = columnFormat(SHARE_COLUMNS, 'status');
    const eventFmt = columnFormat(CURRENT_SUMMARY_COLUMNS, 'status');
    const splitFmt = columnFormat(CURRENT_SUMMARY_COLUMNS, 'splitMethod');
    const currentStateFmt = columnFormat(CURRENT_SUMMARY_COLUMNS, 'state');
    const historicalStateFmt = columnFormat(HISTORICAL_SUMMARY_COLUMNS, 'state');

    expect([saleFmt('ACTIVE'), saleFmt('VOIDED'), saleFmt(null), saleFmt('')]).toEqual(['Active', 'Voided', '', '']);
    expect([shareFmt('PENDING'), shareFmt('APPROVED'), shareFmt('SUSPENDED'), shareFmt(null)]).toEqual([
      'Pending',
      'Approved',
      'Suspended',
      '',
    ]);
    expect([eventFmt('ACTIVE'), eventFmt('FINALIZED'), eventFmt(null)]).toEqual(['Running', 'Finalized', '']);
    expect([splitFmt('EQUAL'), splitFmt('TIME_WORKED'), splitFmt('')]).toEqual([
      'Split equally',
      'Split by worked time',
      '',
    ]);
    expect([currentStateFmt('PENDING'), historicalStateFmt('APPROVED'), historicalStateFmt(null)]).toEqual([
      'Pending',
      'Approved',
      '',
    ]);
  });
});
