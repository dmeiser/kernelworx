import { describe, expect, it, vi } from 'vitest';

import type { ReportColumn, ReportHeader, ReportRowData } from './reportModel';
import type { RosterFact } from './sellerReport';
import {
  SCOUT_CUSTODY_COLUMNS,
  ScoutAccessError,
  ScoutDatasetError,
  SCOUT_COLUMNS,
  SCOUT_CREDIT_COLUMNS,
  assembleScoutReport,
  assertParticipantPrivacy,
  scoutAccessLabel,
  scoutCreditKey,
  scoutPendingKey,
  scoutLineKey,
  type ScoutCreditFact,
  type ScoutCustodyFact,
  type ScoutOrderLineFact,
  type ScoutPendingFact,
  type ScoutReportInput,
  type ScoutReportResult,
  type ScoutScopeGrant,
} from './scoutReport';

const SUBJECT = 'sc-avery';
const AS_OF = '2026-12-01T00:00:00Z';

function headerBase(): Omit<ReportHeader, 'report' | 'scope'> {
  return { generatedAt: AS_OF, filters: [], sourceVersions: {} };
}

function line(
  orderId: string,
  lineItemId: string | null,
  campaignId: string,
  unitCampaignId: string | null,
  subtotalCents: number,
  orderDate: string,
): ScoutOrderLineFact {
  return {
    orderId,
    lineItemId,
    campaignId,
    profileId: SUBJECT,
    unitCampaignId,
    productId: 'p-caramel',
    productName: 'Caramel popcorn',
    quantity: subtotalCents / 500,
    fulfilledQuantity: subtotalCents / 500,
    pricePerUnitCents: 500,
    subtotalCents,
    orderDate,
  };
}

function credit(
  showAndSellId: string,
  campaignId: string,
  unitCampaignId: string,
  amountCents: number,
  creditState: string,
  eventVersion: number,
  profileId = SUBJECT,
): ScoutCreditFact {
  return {
    showAndSellId,
    campaignId,
    profileId,
    unitCampaignId,
    amountCents,
    actualMinutes: 90,
    creditState,
    eventVersion,
    updatedAt: '2026-11-20T00:00:00Z',
  };
}

function pending(
  showAndSellId: string,
  campaignId: string,
  unitCampaignId: string,
  pendingAmountCents: number,
  eventVersion: number,
  computedAt: string,
  profileId = SUBJECT,
): ScoutPendingFact {
  return { showAndSellId, campaignId, profileId, unitCampaignId, pendingAmountCents, eventVersion, computedAt };
}

function custody(
  productId: string,
  campaignId: string,
  unitCampaignId: string,
  withScoutQty: number,
  profileId = SUBJECT,
): ScoutCustodyFact {
  return { productId, productName: 'Caramel popcorn', campaignId, profileId, unitCampaignId, withScoutQty, version: 3 };
}

function rosterFact(
  unitCampaignId: string,
  campaignId: string,
  scoutName: string,
  joinedAt: string,
  removedAt: string | null = null,
): RosterFact {
  return {
    unitCampaignId,
    campaignId,
    profileId: SUBJECT,
    scoutName,
    campaignName: `Troop ${campaignId.slice(-1)}`,
    status: removedAt === null ? 'ACTIVE' : 'REMOVED',
    joinedAt,
    removedAt,
  };
}

function grant(
  campaignId: string,
  access: ScoutScopeGrant['access'],
  unitCampaignId: string | null = null,
  revokedAt: string | null = null,
): ScoutScopeGrant {
  return { campaignId, profileId: SUBJECT, unitCampaignId, access, revokedAt };
}

const ROSTER: readonly RosterFact[] = [
  rosterFact('uc-1', 'camp-a', 'Avery', '2026-01-01T00:00:00Z'),
  rosterFact('uc-2', 'camp-a', 'Avery', '2026-01-01T00:00:00Z'),
  rosterFact('uc-1', 'camp-b', 'Avery', '2026-02-01T00:00:00Z'),
];

function assemble(overrides: Partial<ScoutReportInput>): ScoutReportResult {
  const base: ScoutReportInput = {
    profileId: SUBJECT,
    grants: [grant('camp-a', 'OWNER'), grant('camp-b', 'OWNER')],
    allScopes: overrides.scopes === undefined,
    orderLines: [],
    creditRows: [],
    pendingAllocations: [],
    custody: [],
    roster: ROSTER,
  };
  return assembleScoutReport({ ...base, ...overrides }, headerBase());
}

const money = (row: ReportRowData): (string | number | boolean | null)[] => [
  row.campaignId,
  row.unitCampaignId,
  row.individualSalesCents,
  row.approvedAllocationCents,
  row.pendingAllocationCents,
  row.totalApprovedSalesCents,
];

describe('scoped and all-scope Scout assembly (§7.2.6)', () => {
  it('keeps two Unit Campaigns and two Scout Campaigns as separate answers under one Scout', () => {
    const result = assemble({
      orderLines: [
        line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z'),
        line('order-2', 'li-2', 'camp-a', 'uc-2', 3000, '2026-11-02T10:00:00Z'),
        line('order-3', 'li-3', 'camp-b', 'uc-1', 2000, '2026-11-03T10:00:00Z'),
      ],
      creditRows: [credit('ev-1', 'camp-a', 'uc-1', 1800, 'APPROVED', 2)],
    });
    expect(result.scouts.rows.map(money)).toEqual([
      ['camp-a', 'uc-1', 5000, 1800, 0, 6800],
      ['camp-a', 'uc-2', 3000, 0, 0, 3000],
      ['camp-b', 'uc-1', 2000, 0, 0, 2000],
    ]);
    expect(result.header.scope).toEqual({ profileId: SUBJECT });
    expect(result.scopes.rows.map(money)).toEqual(result.scouts.rows.map(money));
  });

  it('names the one scope a single-scope report answers for', () => {
    const result = assemble({
      grants: [grant('camp-a', 'OWNER', 'uc-1')],
      scopes: [{ campaignId: 'camp-a', unitCampaignId: 'uc-1' }],
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')],
    });
    expect(result.header.scope).toEqual({ profileId: SUBJECT, campaignId: 'camp-a', unitCampaignId: 'uc-1' });
    expect(result.scouts.rows).toHaveLength(1);
  });

  it('treats READ and WRITE as enough for the same participant projection as OWNER', () => {
    const orderLines = [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')];
    const custodyRows = [custody('p-caramel', 'camp-a', 'uc-1', 6)];
    const byAccess = (['OWNER', 'READ', 'WRITE'] as const).map((access) => {
      const result = assemble({ grants: [grant('camp-a', access)], orderLines, custody: custodyRows });
      return [result.scouts.rows.map(money), result.custody.rows.map((row) => [row.productId, row.withScoutQty])];
    });
    expect(byAccess[1]).toEqual(byAccess[0]);
    expect(byAccess[2]).toEqual(byAccess[0]);
    expect(byAccess[0]?.[0]).toEqual([['camp-a', 'uc-1', 5000, 0, 0, 5000]]);
  });

  it('answers a Unit Admin grant only for the scope it names, and refuses one that names none', () => {
    const narrowed = () =>
      assemble({
        grants: [grant('camp-a', 'UNIT_ADMIN', 'uc-1')],
        orderLines: [line('order-9', 'li-9', 'camp-a', 'uc-2', 4000, '2026-11-01T10:00:00Z')],
      });
    expect(narrowed).toThrow(ScoutAccessError);
    expect(narrowed).toThrow(/not covered by a live grant/);
    expect(() => assemble({ grants: [grant('camp-a', 'UNIT_ADMIN')], orderLines: [] })).toThrow(
      /names no Unit Campaign/,
    );
    expect(() =>
      assemble({ grants: [grant('camp-a', 'UNIT_ADMIN', 'uc-1')], scopes: [{ campaignId: 'camp-a' }], orderLines: [] }),
    ).toThrow(/holds no live grant covering camp-a:unattributed/);
  });

  it('refuses a scope the caller holds no grant for, and a row outside the scopes asked under', () => {
    expect(() =>
      assemble({ grants: [grant('camp-a', 'OWNER')], scopes: [{ campaignId: 'camp-b' }], orderLines: [] }),
    ).toThrow(/camp-b:unattributed/);
    expect(() => assemble({ scopes: [], orderLines: [] })).toThrow(/asked under named scopes or under all scopes/);
    expect(() =>
      assemble({
        grants: [grant('camp-a', 'OWNER')],
        scopes: [{ campaignId: 'camp-a' }],
        orderLines: [line('order-1', 'li-1', 'camp-b', 'uc-1', 1000, '2026-11-01T10:00:00Z')],
      }),
    ).toThrow(/outside every scope this report was asked under/);
  });

  it('revoked access authorizes nothing, and a revocation after the report instant does not end it', () => {
    const revoked = [grant('camp-a', 'READ', null, '2026-11-01T00:00:00Z')];
    const orderLines = [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-05T10:00:00Z')];
    expect(() => assemble({ grants: revoked, orderLines })).toThrow(
      /not covered by a live grant for Scout sc-avery at camp-a:uc-1/,
    );
    const later = [grant('camp-a', 'READ', null, '2027-01-01T00:00:00Z')];
    expect(assemble({ grants: later, orderLines }).scouts.rows.map(money)).toEqual([
      ['camp-a', 'uc-1', 5000, 0, 0, 5000],
    ]);
  });

  it('refuses another Scout rows rather than reporting them beside the subject', () => {
    const foreign = line('order-4', 'li-4', 'camp-a', 'uc-1', 7000, '2026-11-01T10:00:00Z');
    expect(() => assemble({ orderLines: [{ ...foreign, profileId: 'sc-blake' }] })).toThrow(
      /never carries another Scout's rows/,
    );
    expect(() => assemble({ creditRows: [credit('ev-1', 'camp-a', 'uc-1', 900, 'APPROVED', 1, 'sc-blake')] })).toThrow(
      /Credit row ev-1 belongs to Scout sc-blake/,
    );
  });
});

describe('deduplication by stable identity (§7.2.6)', () => {
  it('folds one line answered twice, and never folds the same identity across Unit Campaigns', () => {
    const once = line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z');
    const otherUnit = line('order-1', 'li-1', 'camp-a', 'uc-2', 4000, '2026-11-01T10:00:00Z');
    expect(scoutLineKey(once, 1)).not.toBe(scoutLineKey(otherUnit, 1));
    const result = assemble({ orderLines: [once, { ...once }, otherUnit] });
    expect(result.notes.duplicateOrderLines).toBe(1);
    expect(result.orderLines.rows).toHaveLength(2);
    expect(result.scouts.rows.map(money)).toEqual([
      ['camp-a', 'uc-1', 5000, 0, 0, 5000],
      ['camp-a', 'uc-2', 4000, 0, 0, 4000],
    ]);
  });

  it('counts a line with no captured origin as its own answer, never a Unit Campaign total', () => {
    const result = assemble({
      orderLines: [
        line('order-7', null, 'camp-a', null, 1500, '2026-11-01T10:00:00Z'),
        line('order-8', 'li-8', 'camp-a', 'uc-1', 2000, '2026-11-02T10:00:00Z'),
      ],
    });
    expect(result.notes.unattributedOrderLines).toBe(1);
    expect(result.notes.unidentifiedOrderLines).toBe(1);
    expect(result.scouts.rows.map(money)).toEqual([
      ['camp-a', 'uc-1', 2000, 0, 0, 2000],
      ['camp-a', null, 1500, 0, 0, 1500],
    ]);
  });

  it('folds a re-read of one pending picture while keeping two versions of one event apart', () => {
    const first = pending('ev-1', 'camp-a', 'uc-1', 1200, 1, '2026-11-10T00:00:00Z');
    const credits = [
      credit('ev-1', 'camp-a', 'uc-1', 1200, 'SUSPENDED', 1),
      credit('ev-1', 'camp-a', 'uc-1', 1500, 'APPROVED', 2),
    ];
    expect(scoutCreditKey(credits[0]!)).not.toBe(scoutCreditKey(credits[1]!));
    const result = assemble({
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')],
      creditRows: [credits[0]!, { ...credits[0]! }, credits[1]!],
      pendingAllocations: [first, { ...first, computedAt: '2026-11-11T00:00:00Z' }],
    });
    expect(result.notes.duplicateCreditRows).toBe(1);
    expect(result.notes.duplicatePendingRows).toBe(1);
    expect(result.credit.rows.map((row) => [row.eventVersion, row.creditState, row.amountCents])).toEqual([
      [1, 'SUSPENDED', 1200],
      [2, 'APPROVED', 1500],
    ]);
    expect(result.scouts.rows[0]).toMatchObject({
      approvedAllocationCents: 1500,
      suspendedAllocationCents: 1200,
      totalApprovedSalesCents: 6500,
    });
  });
});

describe('a report asked with nothing in it (§7.2.6)', () => {
  it('refuses to guess a scope when neither named scopes nor all scopes were given', () => {
    expect(() =>
      assembleScoutReport(
        {
          profileId: SUBJECT,
          grants: [grant('camp-a', 'OWNER')],
          orderLines: [],
          creditRows: [],
          pendingAllocations: [],
          custody: [],
          roster: [],
        },
        headerBase(),
      ),
    ).toThrow(/asked under named scopes or under all scopes/);
  });

  it('reports an empty set as empty, with zero totals rather than absent ones, and keeps the asked scope', () => {
    const result = assemble({ grants: [grant('camp-a', 'OWNER')], scopes: [{ campaignId: 'camp-a' }] });
    expect(result.scouts.rows).toEqual([]);
    expect(result.orderLines.rows).toEqual([]);
    expect(result.header.scope).toEqual({ profileId: SUBJECT, campaignId: 'camp-a' });
    expect(result.scopes.totals.map((total) => total.value)).toEqual([0, 0, 0, 0, 0]);
  });

  it('keeps an all-scope report all-scope when only one scope happens to hold rows', () => {
    const result = assemble({ orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 1000, '2026-11-01T10:00:00Z')] });
    expect(result.scouts.rows).toHaveLength(1);
    expect(result.header.scope).toEqual({ profileId: SUBJECT });
  });

  it('refuses a header that carries an administrative finalization identity', () => {
    const tainted = { ...headerBase(), finalizationId: 'fin-9' } as unknown as Omit<
      ReportHeader,
      'report' | 'scope' | 'finalizationId'
    >;
    expect(() =>
      assembleScoutReport(
        {
          profileId: SUBJECT,
          grants: [grant('camp-a', 'OWNER')],
          allScopes: true,
          orderLines: [],
          creditRows: [],
          pendingAllocations: [],
          custody: [],
          roster: ROSTER,
        },
        tainted,
      ),
    ).toThrow(/no participant projection answers and no Scout report may print/);
  });

  it('names the profile alone when the asked scopes span more than one Scout Campaign', () => {
    const result = assemble({
      scopes: [{ campaignId: 'camp-a' }, { campaignId: 'camp-b' }],
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 1000, '2026-11-01T10:00:00Z')],
    });
    expect(result.header.scope).toEqual({ profileId: SUBJECT });
    const oneCampaign = assemble({
      scopes: [
        { campaignId: 'camp-a', unitCampaignId: 'uc-1' },
        { campaignId: 'camp-a', unitCampaignId: 'uc-2' },
      ],
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 1000, '2026-11-01T10:00:00Z')],
    });
    expect(oneCampaign.header.scope).toEqual({ profileId: SUBJECT, campaignId: 'camp-a' });
  });

  it('names a group with no roster row by its ids and calls its state unknown', () => {
    const result = assemble({
      grants: [grant('camp-ghost', 'OWNER')],
      scopes: [{ campaignId: 'camp-ghost' }],
      roster: [],
      orderLines: [line('order-1', 'li-1', 'camp-ghost', 'uc-9', 1000, '2026-11-01T10:00:00Z')],
    });
    expect(result.scouts.rows[0]).toMatchObject({
      scoutName: SUBJECT,
      campaignName: 'camp-ghost',
      membershipState: 'UNKNOWN',
    });
    expect(result.header.scope).toEqual({ profileId: SUBJECT, campaignId: 'camp-ghost' });
  });

  it('prints a custody row whose product name was never joined', () => {
    const bare = { ...custody('p-mystery', 'camp-a', 'uc-1', 3), productName: undefined };
    const result = assemble({
      grants: [grant('camp-a', 'OWNER', 'uc-1')],
      scopes: [{ campaignId: 'camp-a', unitCampaignId: 'uc-1' }],
      custody: [bare],
    });
    expect(result.custody.rows[0]).toMatchObject({ productId: 'p-mystery', productName: null, withScoutQty: 3 });
  });

  it('reads an unattributed group last, after every named Unit Campaign', () => {
    const result = assemble({
      orderLines: [
        line('order-1', 'li-1', 'camp-a', 'uc-2', 1000, '2026-11-01T10:00:00Z'),
        line('order-2', 'li-2', 'camp-a', 'uc-1', 2000, '2026-11-02T10:00:00Z'),
        line('order-3', 'li-3', 'camp-a', null, 3000, '2026-11-03T10:00:00Z'),
      ],
    });
    expect(result.scouts.rows.map((row) => row.unitCampaignId)).toEqual(['uc-1', 'uc-2', null]);
    expect(result.scopes.rows.map((row) => row.unitCampaignId)).toEqual(['uc-1', 'uc-2', null]);
  });

  it('names the one unattributed scope a single-scope report answers for', () => {
    const result = assemble({
      grants: [grant('camp-a', 'OWNER')],
      scopes: [{ campaignId: 'camp-a' }],
      orderLines: [line('order-3', 'li-3', 'camp-a', null, 3000, '2026-11-03T10:00:00Z')],
    });
    expect(result.header.scope).toEqual({ profileId: SUBJECT, campaignId: 'camp-a' });
    expect(result.notes.unattributedOrderLines).toBe(1);
  });
});

describe('re-finalization and projection privacy (§7.2.6)', () => {
  it('retires the pending picture an approval already paid, and leaves the approved credit standing', () => {
    const stale = pending('ev-1', 'camp-a', 'uc-1', 1200, 1, '2026-11-10T00:00:00Z');
    const result = assemble({
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')],
      creditRows: [credit('ev-1', 'camp-a', 'uc-1', 1500, 'APPROVED', 2)],
      pendingAllocations: [stale],
    });
    expect(result.notes.retiredPendingRows).toBe(1);
    expect(result.pending.rows).toEqual([]);
    expect(result.pending.totals[0]?.value).toBe(0);
    expect(result.scouts.rows[0]).toMatchObject({
      approvedAllocationCents: 1500,
      pendingAllocationCents: 0,
      totalApprovedSalesCents: 6500,
    });
  });

  it('keeps the pending share a reopening brought back, beside the suspended credit it belongs to', () => {
    const result = assemble({
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')],
      creditRows: [credit('ev-1', 'camp-a', 'uc-1', 1200, 'SUSPENDED', 1)],
      pendingAllocations: [pending('ev-1', 'camp-a', 'uc-1', 1300, 3, '2026-11-30T00:00:00Z')],
    });
    expect(result.notes.retiredPendingRows).toBe(0);
    expect(result.pending.rows.map((row) => [row.eventVersion, row.pendingAmountCents])).toEqual([[3, 1300]]);
    expect(result.scouts.rows[0]).toMatchObject({
      approvedAllocationCents: 0,
      suspendedAllocationCents: 1200,
      pendingAllocationCents: 1300,
      totalApprovedSalesCents: 5000,
    });
  });

  it('prints no field the participant projections never answer', () => {
    const result = assemble({
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')],
      creditRows: [credit('ev-1', 'camp-a', 'uc-1', 1500, 'APPROVED', 2)],
      pendingAllocations: [pending('ev-2', 'camp-a', 'uc-1', 700, 1, '2026-11-30T00:00:00Z')],
      custody: [custody('p-caramel', 'camp-a', 'uc-1', 6)],
    });
    const keys = new Set<string>();
    for (const table of [
      result.scouts,
      result.orderLines,
      result.credit,
      result.pending,
      result.custody,
      result.scopes,
    ]) {
      table.columns.forEach((column) => keys.add(column.key));
      table.rows.forEach((row) => Object.keys(row).forEach((key) => keys.add(key)));
    }
    for (const forbidden of [
      'finalizationId',
      'allocationId',
      'buyerName',
      'paymentMethod',
      'cashCents',
      'actorId',
      'reason',
    ]) {
      expect(keys.has(forbidden)).toBe(false);
    }
    expect(result.credit.rows[0]).toMatchObject({ showAndSellId: 'ev-1', eventVersion: 2 });
  });

  it('refuses a table that names a field the participant projections never answer', () => {
    const columns: readonly ReportColumn[] = [{ key: 'finalizationId', label: 'Finalization', kind: 'id' }];
    expect(() => assertParticipantPrivacy([['credit', { columns, rows: [], totals: [] }]])).toThrow(
      /no participant projection answers and no Scout report may print/,
    );
    const rows: ReportRowData[] = [{ showAndSellId: 'ev-1', buyerPhone: '555-0100' }];
    expect(() => assertParticipantPrivacy([['orderLines', { columns: [], rows, totals: [] }]])).toThrow(
      /orderLines table names buyerPhone/,
    );
  });

  it('keeps custody in its own scope, and opens a scope row for custody alone', () => {
    const result = assemble({
      custody: [custody('p-caramel', 'camp-a', 'uc-1', 6), custody('p-choc', 'camp-b', 'uc-1', 2)],
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')],
    });
    expect(result.custody.rows.map((row) => [row.campaignId, row.productId, row.withScoutQty])).toEqual([
      ['camp-a', 'p-caramel', 6],
      ['camp-b', 'p-choc', 2],
    ]);
    expect(result.custody.totals[0]?.value).toBe(8);
    expect(result.scouts.rows.map((row) => [row.campaignId, row.orderLineCount])).toEqual([
      ['camp-a', 1],
      ['camp-b', 0],
    ]);
    expect(() =>
      assemble({
        grants: [grant('camp-a', 'OWNER', 'uc-1'), grant('camp-b', 'OWNER', 'uc-2')],
        custody: [custody('p-caramel', 'camp-b', 'uc-1', 4)],
      }),
    ).toThrow(/Custody balance p-caramel is not covered/);
  });

  it('refuses a dataset that holds two versions of one pending share instead of adding them', () => {
    const stale = pending('ev-1', 'camp-a', 'uc-1', 1100, 3, '2026-11-29T00:00:00Z');
    const newer = pending('ev-1', 'camp-a', 'uc-1', 1300, 5, '2026-11-30T00:00:00Z');
    const ask = {
      grants: [grant('camp-a', 'OWNER', 'uc-1')],
      scopes: [{ campaignId: 'camp-a', unitCampaignId: 'uc-1' }],
    };
    expect(scoutPendingKey(stale)).toBe(scoutPendingKey(newer));
    expect(() => assemble({ ...ask, pendingAllocations: [stale, newer] })).toThrow(ScoutDatasetError);
    expect(() => assemble({ ...ask, pendingAllocations: [stale, newer] })).toThrow(
      /one event owes one picture, not their sum/,
    );
  });

  it('keeps one pending share per event across scopes, and orders the rows by scope', () => {
    const result = assemble({
      pendingAllocations: [
        pending('ev-1', 'camp-b', 'uc-1', 400, 1, '2026-11-30T00:00:00Z'),
        pending('ev-1', 'camp-a', 'uc-1', 700, 2, '2026-11-30T00:00:00Z'),
        pending('ev-1', 'camp-a', 'uc-2', 900, 4, '2026-11-30T00:00:00Z'),
      ],
    });
    expect(
      result.pending.rows.map((row) => [row.showAndSellId, row.campaignId, row.unitCampaignId, row.pendingAmountCents]),
    ).toEqual([
      ['ev-1', 'camp-a', 'uc-1', 700],
      ['ev-1', 'camp-a', 'uc-2', 900],
      ['ev-1', 'camp-b', 'uc-1', 400],
    ]);
    expect(result.pending.totals[0]?.value).toBe(2000);
  });

  it('orders custody by Unit Campaign inside one Scout Campaign, then by product', () => {
    const result = assemble({
      custody: [
        custody('p-caramel', 'camp-a', 'uc-2', 1),
        custody('p-choc', 'camp-a', 'uc-1', 2),
        custody('p-caramel', 'camp-a', 'uc-1', 6),
      ],
    });
    expect(result.custody.rows.map((row) => [row.campaignId, row.unitCampaignId, row.productId])).toEqual([
      ['camp-a', 'uc-1', 'p-caramel'],
      ['camp-a', 'uc-1', 'p-choc'],
      ['camp-a', 'uc-2', 'p-caramel'],
    ]);
  });
});

describe('the raw-data edges the second review named', () => {
  it('judges a revocation written with a UTC offset as the instant it is, not as a string', () => {
    const revoked = () =>
      assemble({
        grants: [grant('camp-a', 'READ', null, '2026-12-01T01:00:00+02:00')],
        scopes: [{ campaignId: 'camp-a' }],
        orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')],
      });
    expect(revoked).toThrow(ScoutAccessError);
    expect(revoked).toThrow(/no live grant covering camp-a:unattributed/);
  });

  it('keeps a grant that was revoked after the report instant, offset written or not', () => {
    const result = assemble({
      grants: [grant('camp-a', 'READ', null, '2026-11-30T23:00:00-05:00')],
      scopes: [{ campaignId: 'camp-a' }],
      orderLines: [line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z')],
    });
    expect(result.scouts.rows.map(money)).toEqual([['camp-a', 'uc-1', 5000, 0, 0, 5000]]);
  });

  it('refuses to judge access from an instant it cannot read', () => {
    expect(() =>
      assemble({
        grants: [grant('camp-a', 'READ', null, 'whenever')],
        scopes: [{ campaignId: 'camp-a' }],
      }),
    ).toThrow(ScoutDatasetError);
  });

  it('keeps a reopened event pending when a stale approved row sits beside the suspension', () => {
    const result = assemble({
      creditRows: [
        credit('ev-1', 'camp-a', 'uc-1', 1800, 'APPROVED', 1),
        credit('ev-1', 'camp-a', 'uc-1', 1800, 'SUSPENDED', 2),
      ],
      pendingAllocations: [pending('ev-1', 'camp-a', 'uc-1', 700, 2, '2026-11-25T00:00:00Z')],
    });
    expect(result.pending.rows.length).toBe(1);
    expect(result.notes.retiredPendingRows).toBe(0);
    expect(result.scouts.rows[0]?.pendingAllocationCents).toBe(700);
    expect(result.scouts.rows[0]?.suspendedAllocationCents).toBe(1800);
  });

  it('retires the pending picture only while the approval is the newest word on the event', () => {
    const result = assemble({
      creditRows: [
        credit('ev-1', 'camp-a', 'uc-1', 1800, 'SUSPENDED', 1),
        credit('ev-1', 'camp-a', 'uc-1', 1800, 'APPROVED', 2),
      ],
      pendingAllocations: [pending('ev-1', 'camp-a', 'uc-1', 700, 2, '2026-11-25T00:00:00Z')],
    });
    expect(result.pending.rows).toEqual([]);
    expect(result.notes.retiredPendingRows).toBe(1);
  });

  it('borrows no roster row for a line whose Unit Campaign was never captured', () => {
    const result = assemble({ orderLines: [line('order-1', 'li-1', 'camp-a', null, 5000, '2026-11-01T10:00:00Z')] });
    const unattributed = result.scouts.rows.filter((row) => row.unitCampaignId === null);
    expect(unattributed.length).toBe(1);
    expect(unattributed[0]?.scoutName).toBe(SUBJECT);
    expect(unattributed[0]?.campaignName).toBe('camp-a');
    expect(unattributed[0]?.membershipState).toBe('UNKNOWN');
  });

  it('counts an unattributed line once, because it prints once', () => {
    const once = line('order-1', 'li-1', 'camp-a', null, 5000, '2026-11-01T10:00:00Z');
    const result = assemble({ orderLines: [once, { ...once }] });
    expect(result.notes.duplicateOrderLines).toBe(1);
    expect(result.notes.unattributedOrderLines).toBe(1);
    expect(result.orderLines.rows.length).toBe(1);
  });
});

describe('which pending picture an approval retires (third verdict)', () => {
  it('keeps a newer pending share when the credit read only reached the older approval', () => {
    const result = assemble({
      creditRows: [credit('ev-1', 'camp-a', 'uc-1', 1800, 'APPROVED', 1)],
      pendingAllocations: [pending('ev-1', 'camp-a', 'uc-1', 900, 3, '2026-11-28T00:00:00Z')],
    });
    expect(result.pending.rows.map((row) => [row.eventVersion, row.pendingAmountCents])).toEqual([[3, 900]]);
    expect(result.notes.retiredPendingRows).toBe(0);
  });

  it('retires a pending picture the approval at its own version already retired', () => {
    const result = assemble({
      creditRows: [
        credit('ev-1', 'camp-a', 'uc-1', 1800, 'APPROVED', 1),
        credit('ev-1', 'camp-a', 'uc-1', 1800, 'SUSPENDED', 2),
      ],
      pendingAllocations: [pending('ev-1', 'camp-a', 'uc-1', 900, 1, '2026-11-20T00:00:00Z')],
    });
    expect(result.pending.rows).toEqual([]);
    expect(result.notes.retiredPendingRows).toBe(1);
  });
});

describe('indexed lookups during assembly (PERF-7)', () => {
  it('avoids linear scans over grants, scopes, roster, and PRIVATE_KEYS per row/group', () => {
    const grants: ScoutScopeGrant[] = [
      grant('camp-a', 'READ', 'uc-1'),
      grant('camp-a', 'OWNER', null),
      grant('camp-b', 'OWNER', 'uc-1'),
    ];
    const scopes = [
      { campaignId: 'camp-a', unitCampaignId: 'uc-1' },
      { campaignId: 'camp-a', unitCampaignId: 'uc-2' },
      { campaignId: 'camp-b', unitCampaignId: 'uc-1' },
    ];
    const roster: RosterFact[] = [
      ...ROSTER,
      rosterFact('uc-1', 'camp-a', 'Avery Renamed', '2026-03-01T00:00:00Z'),
    ];
    const grantSomeSpy = vi.spyOn(grants, 'some');
    const scopeSomeSpy = vi.spyOn(scopes, 'some');
    const rosterFilterSpy = vi.spyOn(roster, 'filter');
    const includesSpy = vi.spyOn(Array.prototype, 'includes');
    try {
      const result = assemble({
        grants,
        scopes,
        roster,
        orderLines: [
          line('order-1', 'li-1', 'camp-a', 'uc-1', 5000, '2026-11-01T10:00:00Z'),
          line('order-2', 'li-2', 'camp-a', 'uc-2', 3000, '2026-11-02T10:00:00Z'),
          line('order-3', 'li-3', 'camp-b', 'uc-1', 2000, '2026-11-03T10:00:00Z'),
        ],
        creditRows: [credit('ev-1', 'camp-a', 'uc-1', 1800, 'APPROVED', 2)],
        pendingAllocations: [pending('ev-2', 'camp-a', 'uc-2', 700, 1, '2026-11-30T00:00:00Z')],
        custody: [custody('p-caramel', 'camp-a', 'uc-1', 6)],
      });
      expect(grantSomeSpy).not.toHaveBeenCalled();
      // Only the single header check in oneUnitScope calls scopes.some; per-row checks use ScopeIndex.
      expect(scopeSomeSpy).toHaveBeenCalledTimes(1);
      expect(rosterFilterSpy).not.toHaveBeenCalled();
      expect(includesSpy).not.toHaveBeenCalled();
      expect(result.scouts.rows).toHaveLength(3);
      expect(result.scouts.rows[0]?.scoutName).toBe('Avery Renamed');
    } finally {
      grantSomeSpy.mockRestore();
      scopeSomeSpy.mockRestore();
      rosterFilterSpy.mockRestore();
      includesSpy.mockRestore();
    }
  });

  it('labels Stock with Scouts consistently', () => {
    expect(SCOUT_CUSTODY_COLUMNS.find((col) => col.key === 'withScoutQty')?.label).toBe('Stock with Scouts');
  });
});

function columnFormatter(columns: readonly ReportColumn[], key: string) {
  const format = columns.find((column) => column.key === key)?.format;
  if (!format) throw new Error(`missing formatter for ${key}`);
  return format;
}

describe('display labels for scout access and report states', () => {
  it('formats access, roster state, and credit state for display', () => {
    expect(scoutAccessLabel('OWNER')).toBe('Owner');
    expect(scoutAccessLabel('READ')).toBe('Read-only');
    expect(scoutAccessLabel('WRITE')).toBe('Can edit');
    expect(scoutAccessLabel('UNIT_ADMIN')).toBe('Unit Admin');
    expect(scoutAccessLabel('OTHER' as never)).toBe('OTHER');
    const rosterFmt = columnFormatter(SCOUT_COLUMNS, 'membershipState');
    expect([rosterFmt('ACTIVE'), rosterFmt('UNKNOWN'), rosterFmt(null)]).toEqual(['Active', 'Unknown', '']);
    const creditFmt = columnFormatter(SCOUT_CREDIT_COLUMNS, 'creditState');
    expect([creditFmt('APPROVED'), creditFmt('SUSPENDED'), creditFmt(''), creditFmt(null)]).toEqual([
      'Approved',
      'Suspended',
      '',
      '',
    ]);
  });
});
