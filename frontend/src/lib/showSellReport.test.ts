/**
 * Show & Sell assembly tests (checklist §7.2.4).
 *
 * Named cases: the $60 time-worked split, the $400 whole-event equal pool, the
 * $120 cash/We Owe pool, the exact-cent $100-over-three residue, a reopened
 * event's suspended credit, and a re-finalization that changed nothing.
 */

import { describe, it, expect } from 'vitest';
import {
  assembleCurrentShowAndSellReport,
  assembleHistoricalShowAndSellReport,
  confirmedMinutesByScout,
  expectedCashCents,
  splitShares,
  wholeEventPoolCents,
  type EventAllocationSummaryFact,
  type FinalizationCreditFact,
  type FinalizationFact,
  type SaleFact,
  type ShowAndSellEventFact,
  type SignupFact,
} from './showSellReport';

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
  return { showAndSellId: 'ev-1', slotId, profileId, campaignId: 'camp-1', status, actualMinutes: minutes, confirmedByAccountId: confirmed };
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

function sale(saleId: string, totalCents: number, methodCode: string, lines: ReturnType<typeof line>[], status = 'ACTIVE', saleAt = '2026-11-07T15:00:00Z'): SaleFact {
  return { saleId, showAndSellId: 'ev-1', saleAt, buyerName: 'Nora', paymentMethodCode: methodCode, paymentMethodLabel: methodCode, totalCents, status, lineItems: lines };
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
      adjustedExpectedCents: 6000,
      actualCashCents: 6000,
      discrepancyCents: 0,
      discrepancyExplanation: null,
    },
    ...overrides,
  };
}

function credit(profileId: string, minutes: number, base: number, rounding: number, status: string): FinalizationCreditFact {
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
        signups: [...TIME_WORKED_SIGNUPS, signup('sc-ella', 'slot-1', 60, 'CANCELLED'), signup('sc-frank', 'slot-1', 60, 'ACTIVE', null)],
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

  it('lists one Scout\'s slots in slot order in the participation table', () => {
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

  it('adds one Scout\'s minutes across slots, and ignores unconfirmed or cancelled work', () => {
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
    const minutes = new Map([['sc-a', 30], ['sc-b', 30], ['sc-c', 30], ['sc-d', 30]]);
    const split = splitShares(40000, minutes, 'EQUAL');
    expect(split.shares.map((share) => share.amountCents)).toEqual([10000, 10000, 10000, 10000]);
    expect(split.unassignedCents).toBe(0);
    expect(split.shares.reduce((total, share) => total + share.amountCents, 0)).toBe(40000);
  });

  it('keeps a voided sale out of the pool', () => {
    const sales = [sale('sale-1', 30000, 'CASH', [line('p-caramel', 3000, 10)]), sale('sale-2', 5000, 'CASH', [line('p-caramel', 2500, 2)], 'VOID')];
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

describe('exact-cent splitting and the Kernel\'s residue (§7.2.4, SPLIT-10)', () => {
  const minutes = new Map([['sc-a', 60], ['sc-b', 60], ['sc-c', 60]]);

  it('starts $100 three ways at $33.33 each with one cent unassigned', () => {
    const split = splitShares(10000, minutes, 'EQUAL');
    expect(split.shares.map((share) => share.baseAmountCents)).toEqual([3333, 3333, 3333]);
    expect(split.unassignedCents).toBe(1);
    expect(split.shares.reduce((total, share) => total + share.amountCents, 0)).toBe(9999);
  });

  it('places the Kernel-assigned cent on one Scout and reconciles to the pool exactly', () => {
    const split = splitShares(10000, minutes, 'EQUAL', new Map([['sc-b', 1]]));
    expect(split.shares.map((share) => [share.profileId, share.amountCents])).toEqual([['sc-a', 3333], ['sc-b', 3334], ['sc-c', 3333]]);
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

  it('never invents a rounding winner: TIME_WORKED floors each share and reports the residue', () => {
    const split = splitShares(10000, new Map([['sc-a', 1], ['sc-b', 1], ['sc-c', 1]]), 'TIME_WORKED');
    expect(split.shares.map((share) => share.baseAmountCents)).toEqual([3333, 3333, 3333]);
    expect(split.unassignedCents).toBe(1);
  });
});

describe('reopen and re-finalization (§7.2.4, SPLIT-07, REOPEN-03)', () => {
  const snapshots = [sale('sale-1', 6000, 'CASH', [line('p-caramel', 3000, 2)])];
  const work = [{ finalizationId: 'fin-1', slotId: 'slot-1', profileId: 'sc-avery', actualMinutes: 180 }];
  const returns = [{ finalizationId: 'fin-1', productId: 'p-caramel', allocatedQty: 4, expectedQty: 1, actualQty: 1, varianceQty: 0, netStockEffectQty: 0, reason: null }];

  it('reports a suspended version\'s credit as suspended, with no approved credit standing', () => {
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
    expect(report.shares.rows.map((row) => [row.profileId, row.status, row.amountCents])).toEqual([['sc-avery', 'SUSPENDED', 6000]]);
    expect(report.summary.state).toBe('SUSPENDED');
    expect(report.summary.approvedCreditCents).toBe(0);
    expect(report.returns?.rows[0]?.productId).toBe('p-caramel');
  });

  it('shows the live report\'s shares as pending again while the event is reopened', () => {
    const report = assembleCurrentShowAndSellReport(
      { event: event({ status: 'REOPENED', splitMethod: 'TIME_WORKED' }), sales: snapshots, signups: TIME_WORKED_SIGNUPS, allocations: [] },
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
        finalization: finalization({ finalizationId: 'fin-2', versionNumber: 2, status: 'APPROVED', previousFinalizationId: 'fin-1' }),
        saleSnapshots: snapshots,
        workSnapshots: work.map((row) => ({ ...row, finalizationId: 'fin-2' })),
        returnLines: returns.map((row) => ({ ...row, finalizationId: 'fin-2' })),
        creditRows: [credit('sc-avery', 180, 6000, 0, 'APPROVED')],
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

  it('keeps event allocations visible in the current report and absent in a historical one', () => {
    const allocations: EventAllocationSummaryFact[] = [
      { productId: 'p-caramel', showAndSellId: 'ev-1', status: 'OPEN', allocatedQty: 4, soldQty: 2, releasedQty: 0, remainingQty: 2 },
    ];
    const current = assembleCurrentShowAndSellReport({ event: event(), sales: snapshots, signups: [], allocations }, HEADER);
    expect(current.allocations.rows).toEqual([
      { productId: 'p-caramel', allocatedQty: 4, soldQty: 2, releasedQty: 0, remainingQty: 2 },
    ]);
    expect(current.allocations.totals.find((total) => total.key === 'allocatedQty')?.value).toBe(4);
    const historical = assembleHistoricalShowAndSellReport(
      { event: event(), finalization: finalization(), saleSnapshots: snapshots, workSnapshots: work, returnLines: returns, creditRows: [credit('sc-avery', 180, 6000, 0, 'APPROVED')] },
      HEADER,
    );
    expect(historical.allocations.rows).toEqual([]);
  });

  it('orders a version of the return lines by product and totals the reconciliation', () => {
    const twoReturns = [
      { finalizationId: 'fin-1', productId: 'p-caramel', allocatedQty: 4, expectedQty: 1, actualQty: 0, varianceQty: 1, netStockEffectQty: 0, reason: 'short one box' },
      { finalizationId: 'fin-1', productId: 'p-choc', allocatedQty: 2, expectedQty: 2, actualQty: 2, varianceQty: 0, netStockEffectQty: 0, reason: null },
    ];
    const report = assembleHistoricalShowAndSellReport(
      { event: event(), finalization: finalization(), saleSnapshots: snapshots, workSnapshots: work, returnLines: twoReturns, creditRows: [credit('sc-avery', 180, 6000, 0, 'APPROVED')] },
      HEADER,
    );
    expect(report.returns?.rows.map((row) => [row.productId, row.reason])).toEqual([['p-caramel', 'short one box'], ['p-choc', '']]);
    expect(report.returns?.totals.find((total) => total.key === 'varianceQty')?.value).toBe(1);
  });

  it('prints a sale with no buyer and no method label from the code it does carry', () => {
    const bare: SaleFact = {
      saleId: 'sale-bare',
      showAndSellId: 'ev-1',
      saleAt: '2026-11-07T15:00:00Z',
      buyerName: null,
      paymentMethodCode: 'CASH',
      paymentMethodLabel: null,
      totalCents: 3000,
      status: 'ACTIVE',
      lineItems: [line('p-caramel', 3000, 1)],
    };
    const report = assembleCurrentShowAndSellReport({ event: event(), sales: [bare], signups: [], allocations: [] }, HEADER);
    const row = report.sales.rows[0];
    expect([row?.buyerName, row?.paymentMethod, row?.status]).toEqual(['', 'CASH', 'ACTIVE']);
  });

  it('breaks a sale-time tie on the sale identity, and an allocation tie on product order', () => {
    const sameMinute = [
      sale('sale-b', 2000, 'CASH', [line('p-choc', 2000, 1)], 'ACTIVE', '2026-11-07T15:00:00Z'),
      sale('sale-a', 1000, 'CASH', [line('p-choc', 1000, 1)], 'ACTIVE', '2026-11-07T15:00:00Z'),
    ];
    const tied = assembleCurrentShowAndSellReport({ event: event(), sales: sameMinute, signups: [], allocations: [] }, HEADER);
    expect(tied.sales.rows.map((row) => row.saleId)).toEqual(['sale-a', 'sale-b']);
    const allocations: EventAllocationSummaryFact[] = [
      { productId: 'p-choc', showAndSellId: 'ev-2', status: 'OPEN', allocatedQty: 2, soldQty: 0, releasedQty: 0, remainingQty: 2 },
      { productId: 'p-choc', showAndSellId: 'ev-1', status: 'OPEN', allocatedQty: 3, soldQty: 0, releasedQty: 0, remainingQty: 3 },
    ];
    const report = assembleCurrentShowAndSellReport({ event: event(), sales: sameMinute, signups: [], allocations }, HEADER);
    expect(report.allocations.rows.map((row) => row.allocatedQty)).toEqual([2, 3]);
  });
});
