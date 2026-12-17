/**
 * Unit seller assembly tests (checklist §7.2.5).
 *
 * Named cases: multiple Scout Campaigns, a removed-and-rejoined roster,
 * pending versus approved credit, and cross-origin deduplication — plus the
 * origin every row must name for itself.
 */

import { describe, it, expect } from 'vitest';
import {
  SellerDatasetError,
  SellerScopeError,
  assembleSellerReport,
  currentMembership,
  orderLineKey,
  rosterStateOf,
  type RosterFact,
  type SellerCreditFact,
  type SellerOrderLineFact,
  type SellerPendingFact,
  type SellerReportInput,
} from './sellerReport';

const HEADER = { generatedAt: '2026-12-15T20:00:00Z', filters: [] as string[], sourceVersions: {} };

function line(
  orderId: string,
  lineItemId: string | null,
  profileId: string,
  campaignId: string,
  subtotalCents: number,
  orderDate: string,
  overrides: Partial<SellerOrderLineFact> = {},
): SellerOrderLineFact {
  return {
    orderId,
    lineItemId,
    campaignId,
    profileId,
    unitCampaignId: 'uc-1',
    productId: 'p-caramel',
    productName: 'Caramel',
    quantity: 2,
    fulfilledQuantity: 1,
    subtotalCents,
    orderDate,
    ...overrides,
  };
}

function credit(
  allocationId: string,
  profileId: string,
  campaignId: string,
  amountCents: number,
  status: string,
  showAndSellId = 'ev-1',
): SellerCreditFact {
  return {
    allocationId,
    finalizationId: `fin-${showAndSellId}`,
    versionNumber: 1,
    showAndSellId,
    unitCampaignId: 'uc-1',
    campaignId,
    profileId,
    actualMinutes: 60,
    baseAmountCents: amountCents,
    roundingCreditCents: 0,
    amountCents,
    status,
  };
}

function pending(
  profileId: string,
  campaignId: string,
  pendingAmountCents: number,
  showAndSellId = 'ev-9',
): SellerPendingFact {
  return { showAndSellId, unitCampaignId: 'uc-1', campaignId, profileId, pendingAmountCents };
}

function roster(
  profileId: string,
  campaignId: string,
  scoutName: string,
  campaignName: string,
  joinedAt: string,
  removedAt: string | null | undefined,
  status = 'ACTIVE',
  unitCampaignId = 'uc-1',
): RosterFact {
  return { unitCampaignId, campaignId, profileId, scoutName, campaignName, status, joinedAt, removedAt };
}

function report(input: Partial<SellerReportInput> = {}) {
  return assembleSellerReport(
    { unitCampaignId: 'uc-1', orderLines: [], creditRows: [], pendingAllocations: [], roster: [], ...input },
    HEADER,
  );
}

describe('multiple Scout Campaigns (§7.2.5)', () => {
  it('keeps one Scout selling through two Scout Campaigns as two rows', () => {
    const result = report({
      orderLines: [
        line('order-1', 'li-1', 'sc-avery', 'camp-a', 5000, '2026-11-01T10:00:00Z'),
        line('order-2', 'li-2', 'sc-avery', 'camp-b', 7000, '2026-11-02T10:00:00Z'),
      ],
      roster: [
        roster('sc-avery', 'camp-a', 'Avery', 'Troop A', '2026-01-01T00:00:00Z', null),
        roster('sc-avery', 'camp-b', 'Avery', 'Troop B', '2026-02-01T00:00:00Z', null),
      ],
    });
    expect(
      result.sellers.rows.map((row) => [row.profileId, row.campaignId, row.campaignName, row.individualSalesCents]),
    ).toEqual([
      ['sc-avery', 'camp-a', 'Troop A', 5000],
      ['sc-avery', 'camp-b', 'Troop B', 7000],
    ]);
    expect(result.sellers.totals.find((total) => total.key === 'individualSalesCents')?.value).toBe(12000);
  });

  it('names each row from the roster of its own Unit Campaign only', () => {
    const result = report({
      orderLines: [line('order-1', 'li-1', 'sc-avery', 'camp-a', 5000, '2026-11-01T10:00:00Z')],
      roster: [
        roster('sc-avery', 'camp-a', 'Elsewhere Avery', 'Other Troop', '2026-01-01T00:00:00Z', null, 'ACTIVE', 'uc-2'),
        roster('sc-avery', 'camp-a', 'Avery', 'Troop A', '2026-01-05T00:00:00Z', null),
      ],
    });
    expect(result.sellers.rows.map((row) => [row.scoutName, row.campaignName])).toEqual([['Avery', 'Troop A']]);
  });

  it('reports an unknown roster state rather than inventing one', () => {
    const result = report({
      orderLines: [line('order-1', 'li-1', 'sc-ghost', 'camp-a', 1000, '2026-11-01T10:00:00Z')],
    });
    expect(result.sellers.rows.map((row) => [row.scoutName, row.membershipState])).toEqual([['sc-ghost', 'UNKNOWN']]);
  });
});

describe('a roster that holds only the current membership (§7.2.5)', () => {
  /**
   * A rejoin reactivates the same (Unit Campaign, Scout) record: the original
   * `joinedAt` is kept and `removedAt` is removed outright. One row is what the
   * roster actually answers with, and it is also what keeps one seller from
   * splitting into two.
   */
  const rejoinedRow = roster('sc-blake', 'camp-a', 'Blake Jr', 'Troop A', '2026-01-01T00:00:00Z', null, 'ACTIVE');

  it('counts every sale of one rejoined Scout in one row, labelled as the roster now reads', () => {
    const result = report({
      orderLines: [
        line('order-1', 'li-1', 'sc-blake', 'camp-a', 3000, '2026-02-01T10:00:00Z'),
        line('order-2', 'li-2', 'sc-blake', 'camp-a', 4000, '2026-04-15T10:00:00Z'),
        line('order-3', 'li-3', 'sc-blake', 'camp-a', 2000, '2026-07-01T10:00:00Z'),
      ],
      roster: [rejoinedRow],
    });
    expect(result.sellers.rows).toHaveLength(1);
    const seller = result.sellers.rows[0];
    expect([seller?.scoutName, seller?.membershipState, seller?.individualSalesCents]).toEqual([
      'Blake Jr',
      'ACTIVE',
      9000,
    ]);
  });

  it('prints no roster state for the moment a sale was taken, because the record retains no interval', () => {
    const result = report({
      orderLines: [line('order-1', 'li-1', 'sc-blake', 'camp-a', 3000, '2026-02-01T10:00:00Z')],
      roster: [rejoinedRow],
    });
    expect(Object.keys(result.orderLines.rows[0] ?? {})).not.toContain('membershipStateAtSale');
    expect(result.orderLines.rows.map((row) => row.scoutName)).toEqual(['Blake Jr']);
  });

  it('calls a removed membership removed, and no membership at all unknown', () => {
    const removed = roster(
      'sc-out',
      'camp-a',
      'Out',
      'Troop A',
      '2026-01-01T00:00:00Z',
      '2026-03-01T00:00:00Z',
      'REMOVED',
    );
    expect(rosterStateOf([removed])).toBe('REMOVED');
    expect(rosterStateOf([])).toBe('UNKNOWN');
  });

  it('speaks for the newest join when a read answered two rows for one identity', () => {
    const twoRows = [
      roster('sc-twins', 'camp-a', 'First name', 'Troop A', '2026-01-01T00:00:00Z', null, 'ACTIVE'),
      roster('sc-twins', 'camp-a', 'Newest name', 'Troop A', '2026-05-01T00:00:00Z', null, 'ACTIVE'),
    ];
    expect(currentMembership(twoRows)?.scoutName).toBe('Newest name');
    expect(currentMembership([...twoRows].reverse())?.scoutName).toBe('Newest name');
    expect(rosterStateOf(twoRows)).toBe('ACTIVE');
    expect(currentMembership([])).toBeUndefined();
  });
});

describe('pending versus approved credit (§7.2.5)', () => {
  it('totals approved credit into the Scout total and keeps pending, suspended, and superseded apart', () => {
    const result = report({
      orderLines: [line('order-1', 'li-1', 'sc-casey', 'camp-a', 6000, '2026-11-01T10:00:00Z')],
      creditRows: [
        credit('alloc-1', 'sc-casey', 'camp-a', 10000, 'APPROVED', 'ev-1'),
        credit('alloc-2', 'sc-casey', 'camp-a', 5000, 'SUSPENDED', 'ev-2'),
        credit('alloc-3', 'sc-casey', 'camp-a', 3000, 'SUPERSEDED', 'ev-1'),
      ],
      pendingAllocations: [pending('sc-casey', 'camp-a', 2500, 'ev-3')],
    });
    const seller = result.sellers.rows[0];
    expect([
      seller.individualSalesCents,
      seller.approvedAllocationCents,
      seller.suspendedAllocationCents,
      seller.supersededAllocationCents,
      seller.pendingAllocationCents,
      seller.totalApprovedSalesCents,
    ]).toEqual([6000, 10000, 5000, 3000, 2500, 16000]);
    expect(seller.approvedEventCount).toBe(1);
    expect(seller.pendingEventCount).toBe(1);
    const totalFor = (key: string) => result.sellers.totals.find((total) => total.key === key)?.value;
    expect(totalFor('totalApprovedSalesCents')).toBe(16000);
    expect(totalFor('approvedAllocationCents')).toBe(10000);
    expect(totalFor('pendingAllocationCents')).toBe(2500);
  });

  it('reports a seller whose only activity is a pending share, with nothing approved', () => {
    const result = report({ pendingAllocations: [pending('sc-dana', 'camp-a', 4000, 'ev-4')] });
    const seller = result.sellers.rows[0];
    expect([
      seller.individualSalesCents,
      seller.approvedAllocationCents,
      seller.pendingAllocationCents,
      seller.totalApprovedSalesCents,
    ]).toEqual([0, 0, 4000, 0]);
  });
});

describe('cross-origin deduplication (§7.2.5)', () => {
  it('counts one Order line once however many reads answer it', () => {
    const twice = line('order-1', 'li-1', 'sc-avery', 'camp-a', 5000, '2026-11-01T10:00:00Z');
    const result = report({
      orderLines: [twice, { ...twice }, line('order-2', 'li-2', 'sc-avery', 'camp-a', 2000, '2026-11-02T10:00:00Z')],
      creditRows: [
        credit('alloc-1', 'sc-avery', 'camp-a', 1000, 'APPROVED'),
        credit('alloc-1', 'sc-avery', 'camp-a', 1000, 'APPROVED'),
      ],
    });
    expect(result.deduplication).toEqual({
      duplicateOrderLines: 1,
      duplicateCreditRows: 1,
      duplicatePendingRows: 0,
      unidentifiedOrderLines: 0,
    });
    expect(result.sellers.rows[0]?.individualSalesCents).toBe(7000);
    expect(result.sellers.rows[0]?.approvedAllocationCents).toBe(1000);
    expect(result.orderLines.rows).toHaveLength(2);
  });

  it('counts every identity-less legacy line, and says how many it could not judge', () => {
    const first = line('order-9', null, 'sc-avery', 'camp-a', 1000, '2026-11-01T10:00:00Z');
    const second = line('order-9', null, 'sc-avery', 'camp-a', 1000, '2026-11-01T10:00:00Z');
    expect(orderLineKey(first, 1)).not.toBe(orderLineKey(second, 2));
    const result = report({ orderLines: [first, second, { ...first }] });
    expect(result.deduplication.unidentifiedOrderLines).toBe(3);
    expect(result.deduplication.duplicateOrderLines).toBe(0);
    expect(result.sellers.rows[0]?.individualSalesCents).toBe(3000);
    expect(result.orderLines.rows).toHaveLength(3);
  });

  it('never merges the same Scout across Scout Campaigns while folding a replayed row', () => {
    const result = report({
      orderLines: [
        line('order-1', 'li-1', 'sc-avery', 'camp-a', 5000, '2026-11-01T10:00:00Z'),
        line('order-2', 'li-2', 'sc-avery', 'camp-b', 5000, '2026-11-01T10:00:00Z'),
      ],
      pendingAllocations: [pending('sc-avery', 'camp-a', 900, 'ev-5'), pending('sc-avery', 'camp-a', 900, 'ev-5')],
    });
    expect(result.sellers.rows).toHaveLength(2);
    expect(result.sellers.rows.map((row) => row.campaignId)).toEqual(['camp-a', 'camp-b']);
    expect(result.deduplication.duplicatePendingRows).toBe(1);
  });
});

describe('each row names its own origin (§7.2.5)', () => {
  it('refuses an Order line that names no originating Unit Campaign', () => {
    const unscoped = line('order-1', 'li-1', 'sc-avery', 'camp-a', 5000, '2026-11-01T10:00:00Z', {
      unitCampaignId: null,
    });
    expect(() => report({ orderLines: [unscoped] })).toThrow(SellerScopeError);
    expect(() => report({ orderLines: [unscoped] })).toThrow(/names no originating Unit Campaign/);
  });

  it('refuses a fact from another Unit Campaign instead of crediting this one with it', () => {
    expect(() =>
      report({
        orderLines: [
          line('order-1', 'li-1', 'sc-avery', 'camp-a', 5000, '2026-11-01T10:00:00Z', { unitCampaignId: 'uc-2' }),
        ],
      }),
    ).toThrow(/belongs to Unit Campaign uc-2/);
    expect(() =>
      report({
        creditRows: [credit('alloc-1', 'sc-avery', 'camp-a', 1000, 'APPROVED')].map((row) => ({
          ...row,
          unitCampaignId: 'uc-2',
        })),
      }),
    ).toThrow(/Credit alloc-1 belongs to Unit Campaign uc-2/);
    expect(() =>
      report({
        pendingAllocations: [pending('sc-avery', 'camp-a', 900)].map((row) => ({ ...row, unitCampaignId: 'uc-2' })),
      }),
    ).toThrow(/Pending share ev-9 belongs to Unit Campaign uc-2/);
  });

  it('answers an empty report with zero totals and no deduplication to report', () => {
    const result = report();
    expect(result.sellers.rows).toEqual([]);
    expect(result.orderLines.rows).toEqual([]);
    expect(result.sellers.totals.every((total) => total.value === 0)).toBe(true);
    expect(result.header.report).toBe('unit-seller');
    expect(result.header.scope).toEqual({ unitCampaignId: 'uc-1' });
  });
});

describe('one allocation, one answer (review round 2)', () => {
  it('folds a credit row a second read answered identically', () => {
    const once = credit('alloc-1', 'sc-avery', 'camp-a', 1000, 'APPROVED');
    const result = report({ creditRows: [once, { ...once }] });
    expect(result.deduplication.duplicateCreditRows).toBe(1);
    expect(result.sellers.rows[0]?.approvedAllocationCents).toBe(1000);
  });

  it('refuses one allocation answered with two states instead of keeping the first read', () => {
    // A crossed read returns APPROVED from before a reopen and SUSPENDED from after
    // it. Folding keeps whichever arrived first and moves the seller's total with
    // the read order, which no report may do quietly.
    const before = credit('alloc-1', 'sc-avery', 'camp-a', 1000, 'APPROVED');
    const after = { ...before, status: 'SUSPENDED' };
    expect(() => report({ creditRows: [before, after] })).toThrow(SellerDatasetError);
    expect(() => report({ creditRows: [before, after] })).toThrow(/one allocation owes one answer/);
    expect(() => report({ creditRows: [before, after] })).toThrow(/status \(APPROVED against SUSPENDED\)/);
  });

  it('names the field that disagreed, not just status and version', () => {
    // Two rows can agree on state and version and disagree on the amount: the
    // refusal has to say which field it caught, or it reads as a contradiction.
    const a = credit('alloc-1', 'sc-avery', 'camp-a', 1000, 'APPROVED');
    const b = { ...a, amountCents: 1200 };
    expect(() => report({ creditRows: [a, b] })).toThrow(/amountCents \(1000 against 1200\)/);
  });
});
