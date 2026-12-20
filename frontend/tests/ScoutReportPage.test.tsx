/**
 * The Scout report screen, checked the way a Scout would check it.
 *
 * A Scout has no separate ledger to audit this report against, which makes the quiet
 * failures the dangerous ones: a screen that folds a second Unit Campaign into one row,
 * shows the same sale twice, or reads the administrative projection instead of the
 * participant one has no visible symptom. So the reconciliation tests hand the screen rows,
 * then assemble the same rows straight through the report library and require the page and
 * the library to agree cell by cell — and the rest pin the behaviours the checklist names
 * for this report: one row per originating Unit Campaign with nothing merged, a revoked
 * share excluding its Scout, the participant projection rather than the administrative one,
 * and a Scout who left and rejoined still appearing once.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloLink } from '@apollo/client';
import { MockLink } from '@apollo/client/testing';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { print } from 'graphql';
import { ScoutReportPage } from '../src/pages/ScoutReportPage';
import { dedupeScopes } from '../src/lib/scoutScopes';
import {
  LIST_CAMPAIGNS_BY_PROFILE,
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINES,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
  MY_SCOUT_CUSTODY,
  MY_SCOUT_CUSTODY_SCOPES,
  PARTICIPANT_ORDER_LINE_FACT_FRAGMENT,
  PARTICIPANT_PENDING_ALLOCATION_FRAGMENT,
  PARTICIPANT_SALES_CREDIT_FRAGMENT,
} from '../src/lib/graphql';
import { assembleScoutReport, type ScoutReportInput, type ScoutReportResult } from '../src/lib/scoutReport';
import { formatCell, type ReportColumn, type ReportRowData } from '../src/lib/reportModel';
import { REPORT_DEFAULT_PAGE_SIZE } from '../src/lib/reportLoader';
import type {
  GqlParticipantOrderLineFact,
  GqlParticipantPendingAllocation,
  GqlParticipantSalesCredit,
  GqlScoutCustodyBalance,
  GqlScoutCustodyScope,
} from '../src/types/graphql-generated';

configure({ asyncUtilTimeout: 15000 });

const PROFILE = 'PROFILE#ana';
const SHARED = 'PROFILE#bo';
const CAMPAIGN = 'CAMPAIGN#pack';
const UC_ONE = 'UNITCAMP-one';
const UC_TWO = 'UNITCAMP-two';
const PAGE = { limit: REPORT_DEFAULT_PAGE_SIZE };
const ALL_SCOPES_URL = '/show-sell/scout/report';

beforeEach(() => {
  vi.stubGlobal('crypto', { randomUUID: () => 'test-idem' });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

// ---------------------------------------------------------------------------
// Fixtures. Written once as the rows the server answers with, and again by
// `reference` as the assembler's input — the two paths are wired independently,
// which is the only reason comparing them means anything.
// ---------------------------------------------------------------------------

function line(over: Partial<GqlParticipantOrderLineFact> = {}): GqlParticipantOrderLineFact {
  return {
    orderId: 'ORDER-1',
    lineItemId: 'LINE-1',
    campaignId: CAMPAIGN,
    profileId: PROFILE,
    unitCampaignId: UC_ONE,
    productId: 'PRODUCT-1',
    productName: 'Camp badges',
    quantity: 2,
    fulfilledQuantity: 2,
    pricePerUnitCents: 500,
    subtotalCents: 1000,
    orderDate: '2026-03-01T10:00:00Z',
    fulfillmentVersion: 3,
    ...over,
  } as GqlParticipantOrderLineFact;
}

function credit(over: Partial<GqlParticipantSalesCredit> = {}): GqlParticipantSalesCredit {
  return {
    showAndSellId: 'EVENT-1',
    unitCampaignId: UC_ONE,
    campaignId: CAMPAIGN,
    profileId: PROFILE,
    actualMinutes: 30,
    amountCents: 400,
    creditState: 'APPROVED',
    eventVersion: 2,
    updatedAt: '2026-03-01T12:00:00Z',
    ...over,
  } as GqlParticipantSalesCredit;
}

function pending(over: Partial<GqlParticipantPendingAllocation> = {}): GqlParticipantPendingAllocation {
  return {
    showAndSellId: 'EVENT-2',
    unitCampaignId: UC_ONE,
    campaignId: CAMPAIGN,
    profileId: PROFILE,
    pendingAmountCents: 250,
    eventVersion: 1,
    computedAt: '2026-03-02T09:00:00Z',
    ...over,
  } as GqlParticipantPendingAllocation;
}

function custody(over: Partial<GqlScoutCustodyBalance> = {}): GqlScoutCustodyBalance {
  return {
    productId: 'PRODUCT-1',
    campaignId: CAMPAIGN,
    profileId: PROFILE,
    unitCampaignId: UC_ONE,
    withScoutQty: 4,
    version: 7,
    ...over,
  } as GqlScoutCustodyBalance;
}

function read(query: unknown, variables: Record<string, unknown> | undefined, data: unknown) {
  return { request: { query, variables }, result: { data } };
}

/** The connections the participant reads answer with, typed the way the schema names them. */
function connection(field: string, items: readonly unknown[], endCursor: string | null = null) {
  const [itemType, connectionType] = CONNECTION_TYPES[field];
  return {
    [field]: {
      __typename: connectionType,
      items: items.map((item) => ({ __typename: itemType, ...(item as object) })),
      pageInfo: { __typename: 'PageInfo', endCursor, hasNextPage: endCursor !== null },
    },
  };
}

const CONNECTION_TYPES: Readonly<Record<string, readonly [string, string]>> = {
  scoutCampaignOrderLines: ['ParticipantOrderLineFact', 'ParticipantOrderLineFactConnection'],
  scoutCampaignCreditAllocations: ['ParticipantSalesCredit', 'ParticipantSalesCreditConnection'],
  scoutCampaignPendingAllocations: ['ParticipantPendingAllocation', 'ParticipantPendingAllocationConnection'],
};

/** `listMyProfiles`: the Scout profiles this account owns. */
function profileRows(profiles: readonly { profileId: string; name: string }[]) {
  return profiles.map((profile) => ({
    profileId: profile.profileId,
    ownerAccountId: 'ACCOUNT-me',
    sellerName: profile.name,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    isOwner: true,
    permissions: [],
    latestCampaign: { campaignId: CAMPAIGN, campaignName: 'Camp Shop', campaignYear: 2026, isActive: true, __typename: 'Campaign' },
    __typename: 'SellerProfile',
  }));
}

function myProfiles(profiles: readonly { profileId: string; name: string }[]) {
  return read(LIST_MY_PROFILES, { limit: 100 }, { listMyProfiles: { __typename: 'SellerProfileConnection', profiles: profileRows(profiles), nextToken: null } });
}

/**
 * One page of the account's own Scout profiles.
 *
 * `nextToken` says the list continues; `cursor` says which page this one is, which is
 * the variables discovery sends when it follows that cursor.
 */
function myProfilesPage(profiles: readonly { profileId: string; name: string }[], nextToken: string | null, cursor?: string) {
  return read(
    LIST_MY_PROFILES,
    { limit: 100, ...(cursor === undefined ? {} : { nextToken: cursor }) },
    { listMyProfiles: { __typename: 'SellerProfileConnection', profiles: profileRows(profiles), nextToken } },
  );
}

/** `listMyShares`: the Scout profiles another account shared to this one. */
function myShares(shares: readonly { profileId: string; name: string; permissions?: readonly string[] }[]) {
  return {
    request: { query: LIST_MY_SHARES },
    result: {
      data: {
        __typename: 'Query',
        listMyShares: shares.map((share) => ({
          profileId: share.profileId,
          ownerAccountId: 'ACCOUNT-owner',
          sellerName: share.name,
          unitType: 'Unit',
          unitNumber: '12',
          createdAt: '2026-01-01T00:00:00Z',
          updatedAt: '2026-01-01T00:00:00Z',
          isOwner: false,
          permissions: share.permissions ?? ['READ'],
          latestCampaign: { campaignId: CAMPAIGN, campaignName: 'Camp Shop', campaignYear: 2026, isActive: true, __typename: 'Campaign' },
          __typename: 'SharedProfile',
        })),
      },
    },
  };
}

/** `listCampaignsByProfile`: the Scout Campaigns one profile sells in. */
function profileCampaigns(
  profileId: string,
  campaigns: readonly { campaignId: string; name: string; unitCampaignId?: string | null }[],
) {
  return read(
    LIST_CAMPAIGNS_BY_PROFILE,
    { profileId, limit: 100, nextToken: null },
    {
      listCampaignsByProfile: {
        __typename: 'CampaignConnection',
        campaigns: campaigns.map((campaign) => ({
          campaignId: campaign.campaignId,
          profileId,
          campaignName: campaign.name,
          campaignYear: 2026,
          startDate: '2026-03-01',
          endDate: '2026-03-31',
          catalogId: 'CATALOG-1',
          unitType: 'Unit',
          unitNumber: '12',
          city: 'Springfield',
          state: 'OR',
          sharedCampaignCode: 'CODE-1',
          isActive: true,
          unitCampaignId: campaign.unitCampaignId ?? null,
          __typename: 'Campaign',
        })),
        nextToken: null,
      },
    },
  );
}

/** The three participant reads for one scope, answered with the given rows. */
function scopeReads(
  campaignId: string,
  unitCampaignId: string | null,
  rows: { lines?: GqlParticipantOrderLineFact[]; credits?: GqlParticipantSalesCredit[]; pending?: GqlParticipantPendingAllocation[] },
) {
  const scope = { campaignId, unitCampaignId };
  return [
    read(LIST_SCOUT_CAMPAIGN_ORDER_LINES, { ...scope, productId: undefined, fulfilled: undefined, page: PAGE }, connection('scoutCampaignOrderLines', rows.lines ?? [])),
    read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS, { ...scope, creditState: undefined, page: PAGE }, connection('scoutCampaignCreditAllocations', rows.credits ?? [])),
    read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS, { ...scope, page: PAGE }, connection('scoutCampaignPendingAllocations', rows.pending ?? [])),
  ];
}

function custodyRead(profileId: string, unitCampaignId: string, balances: readonly GqlScoutCustodyBalance[]) {
  return read(MY_SCOUT_CUSTODY, { profileId, unitCampaignId }, {
    myScoutCustody: balances.map((balance) => ({ __typename: 'ScoutCustodyBalance', ...balance })),
  });
}

function custodyScopesRead(profileId: string, scopes: readonly GqlScoutCustodyScope[], maxUsageCount?: number) {
  return {
    ...read(MY_SCOUT_CUSTODY_SCOPES, { profileId }, {
      myScoutCustodyScopes: scopes.map((scope) => ({ __typename: 'ScoutCustodyScope', ...scope })),
    }),
    ...(maxUsageCount === undefined ? {} : { maxUsageCount }),
  };
}

/** A one-Scout account whose profile sells in CAMPAIGN. */
function oneScout(
  rows: { lines?: GqlParticipantOrderLineFact[]; credits?: GqlParticipantSalesCredit[]; pending?: GqlParticipantPendingAllocation[] },
  unitCampaignId: string | null = null,
) {
  return [
    myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
    myShares([]),
    profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
    ...scopeReads(CAMPAIGN, unitCampaignId, rows),
  ];
}

/**
 * Every attempt a walk makes at the order-line read, failing.
 *
 * A page is tried more than once before the walk gives up, so a report that is to be seen
 * failing needs the whole ladder to fail — one blip is weather the walk waits out.
 */
function linesFailures(campaignId: string, unitCampaignId: string | null) {
  const request = {
    query: LIST_SCOUT_CAMPAIGN_ORDER_LINES,
    variables: { campaignId, unitCampaignId, productId: undefined, fulfilled: undefined, page: PAGE },
  };
  return [1, 2, 3].map(() => ({ request, error: new Error('the network went away') }));
}

/**
 * Render the screen, optionally recording every operation the link sees.
 *
 * The recorder is how a test says a read never happened: an unmounted screen has no
 * reader for page two, and a re-walk has to ask for the rows again rather than reprint
 * the ones the earlier walk answered.
 */
/** An operation the mocked link was asked to run. */
type RecordedOperation = { query: unknown; variables?: Record<string, unknown> };

/**
 * How often an operation named by its root field went through the recorder.
 *
 * By name rather than document identity: Apollo may hand the link a different document
 * object than the one the caller passed.
 */
function asked(operations: readonly RecordedOperation[], fieldName: string): number {
  return operations.filter((operation) => print(operation.query as never).includes(fieldName)).length;
}

function renderAt(entry: string, mocks: readonly unknown[], operations?: RecordedOperation[]) {
  // Tests that do not stage custody-index scopes get an empty answer unless their own
  // mock (listed earlier, so MockLink matches it first) names some.
  const allMocks = [
    ...mocks,
    custodyScopesRead(PROFILE, [], Number.POSITIVE_INFINITY),
    custodyScopesRead(SHARED, [], Number.POSITIVE_INFINITY),
  ];
  // MockedProvider's `link` prop replaces the mock link rather than joining it, so the
  // recorder is composed in front of a MockLink built by hand.
  const link =
    operations === undefined
      ? undefined
      : ApolloLink.from([
          new ApolloLink((operation, forward) => {
            operations.push(operation as unknown as RecordedOperation);
            return forward(operation);
          }),
          new MockLink(allMocks as never[]),
        ]);
  return render(
    <MockedProvider mocks={allMocks as never[]} link={link}>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/show-sell/scout/report" element={<ScoutReportPage />} />
          <Route path="/show-sell/scout/report/:profileId" element={<ScoutReportPage />} />
          <Route path="/show-sell/campaigns/:unitCampaignId/scout-report" element={<ScoutReportPage />} />
          <Route path="/show-sell/campaigns/:unitCampaignId/scout-report/:profileId" element={<ScoutReportPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

/** Every cell of one rendered row, as the report library would have printed it. */
function expectRowCells(testId: string, columns: readonly ReportColumn[], expected: ReportRowData, rowIndex: number): void {
  for (const column of columns) {
    const value = expected[column.key];
    if (value === undefined) continue;
    expect(screen.getByTestId(`${testId}-cell-${column.key}-${String(rowIndex)}`).textContent).toBe(formatCell(column.kind, value));
  }
}

/** The same rows the screen walked, assembled straight through the library. */
function reference(rows: {
  lines: readonly GqlParticipantOrderLineFact[];
  credits: readonly GqlParticipantSalesCredit[];
  pending: readonly GqlParticipantPendingAllocation[];
  custody?: readonly GqlScoutCustodyBalance[];
}): ScoutReportResult {
  const input: ScoutReportInput = {
    profileId: PROFILE,
    grants: [{ campaignId: CAMPAIGN, profileId: PROFILE, unitCampaignId: null, access: 'OWNER' }],
    scopes: [{ campaignId: CAMPAIGN }],
    orderLines: rows.lines.map((row) => ({
      orderId: row.orderId,
      lineItemId: row.lineItemId,
      campaignId: row.campaignId,
      profileId: row.profileId,
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      productName: row.productName,
      quantity: row.quantity,
      fulfilledQuantity: row.fulfilledQuantity,
      pricePerUnitCents: row.pricePerUnitCents,
      subtotalCents: row.subtotalCents,
      orderDate: row.orderDate,
    })),
    creditRows: rows.credits.map((row) => ({
      showAndSellId: row.showAndSellId,
      campaignId: row.campaignId,
      profileId: row.profileId,
      unitCampaignId: row.unitCampaignId,
      amountCents: row.amountCents,
      actualMinutes: row.actualMinutes,
      creditState: row.creditState,
      eventVersion: row.eventVersion,
      updatedAt: row.updatedAt,
    })),
    pendingAllocations: rows.pending.map((row) => ({
      showAndSellId: row.showAndSellId,
      campaignId: row.campaignId,
      profileId: row.profileId,
      unitCampaignId: row.unitCampaignId,
      pendingAmountCents: row.pendingAmountCents,
      eventVersion: row.eventVersion,
      computedAt: row.computedAt,
    })),
    custody: (rows.custody ?? []).map((row) => ({
      productId: row.productId,
      campaignId: row.campaignId,
      profileId: row.profileId,
      unitCampaignId: row.unitCampaignId,
      withScoutQty: row.withScoutQty,
      version: row.version,
    })),
    roster: [],
  };
  return assembleScoutReport(input, { filters: ['reference'], generatedAt: '2026-04-01T00:00:00Z', sourceVersions: {} });
}

function notesText(): string {
  return screen.getByTestId('report-scout-notes').textContent ?? '';
}

/** No report table is on screen, and no CSV, XLSX, or print control is offered enabled. */
function expectNoReportOrDownloads(): void {
  expect(screen.queryByTestId('scouts-table')).toBeNull();
  for (const kind of ['csv', 'xlsx', 'print']) {
    const control = screen.queryByTestId(`report-${kind}`);
    if (control !== null) expect(control).toBeDisabled();
  }
}

describe('ScoutReportPage', () => {
  it('prints exactly what the report library assembles from the same rows', async () => {
    const rows = {
      lines: [line(), line({ orderId: 'ORDER-2', lineItemId: 'LINE-2', productId: 'PRODUCT-2', productName: 'Patch set', quantity: 1, fulfilledQuantity: 0, subtotalCents: 700 })],
      credits: [credit()],
      pending: [pending()],
    };
    renderAt(ALL_SCOPES_URL, [...oneScout(rows), custodyRead(PROFILE, UC_ONE, [custody()])]);
    await screen.findByTestId('scouts-table');

    const expected = reference({ ...rows, custody: [custody()] });
    expect(expected.scouts.rows).toHaveLength(1);
    expectRowCells('scouts', expected.scouts.columns, expected.scouts.rows[0], 0);

    // The reconciliation a reader would do by hand: the two line totals, the approved
    // credit, and the pending share each land in their own column of one row.
    expect(screen.getByTestId('scouts-cell-orderLineCount-0').textContent).toBe('2');
    expect(screen.getByTestId('scouts-cell-approvedAllocationCents-0').textContent).toBe(formatCell('cents', 400));
    expect(screen.getByTestId('scouts-cell-pendingAllocationCents-0').textContent).toBe(formatCell('cents', 250));
    expect(screen.getByTestId('scouts-totals')).toBeInTheDocument();
    // Every table the report has is on the screen, so every table the files carry is visible.
    for (const testId of ['orderLines-table', 'credit-table', 'pending-table', 'custody-table', 'scopes-table']) {
      expect(screen.getByTestId(testId)).toBeInTheDocument();
    }
  });

  it('keeps two originating Unit Campaigns two rows, and totals neither together', async () => {
    const rows = {
      lines: [
        line(),
        line({ orderId: 'ORDER-2', lineItemId: 'LINE-2', unitCampaignId: UC_TWO, subtotalCents: 900 }),
        line({ orderId: 'ORDER-3', lineItemId: 'LINE-3', unitCampaignId: UC_TWO, subtotalCents: 100 }),
      ],
      credits: [credit(), credit({ showAndSellId: 'EVENT-9', unitCampaignId: UC_TWO, amountCents: 90 })],
      pending: [pending()],
    };
    renderAt(ALL_SCOPES_URL, [
      ...oneScout(rows),
      custodyRead(PROFILE, UC_ONE, [custody()]),
      custodyRead(PROFILE, UC_TWO, [custody({ unitCampaignId: UC_TWO, withScoutQty: 1 })]),
    ]);
    await screen.findByTestId('scouts-table');

    const expected = reference({ ...rows, custody: [custody(), custody({ unitCampaignId: UC_TWO, withScoutQty: 1 })] });
    expect(expected.scouts.rows).toHaveLength(2);
    expect(screen.getAllByTestId(/^scouts-cell-unitCampaignId-\d+$/).map((cell) => cell.textContent)).toEqual([UC_ONE, UC_TWO]);
    for (const [index, row] of expected.scouts.rows.entries()) expectRowCells('scouts', expected.scouts.columns, row, index);

    // The whole point of the split: neither row carries the other campaign's sales.
    const sales = screen.getAllByTestId(/^scouts-cell-individualSalesCents-\d+$/).map((cell) => cell.textContent);
    expect(sales).toEqual([formatCell('cents', 1000), formatCell('cents', 1000)]);
    expect(sales).not.toContain(formatCell('cents', 2000));
  });

  it('counts a Scout who left and rejoined once, across both membership intervals', async () => {
    // One scope, a gap in the middle, and no roster this account can read. One row: the
    // report counts a Scout's sales, not their spells on a roster.
    const rows = {
      lines: [
        line({ orderId: 'ORDER-before', lineItemId: 'LINE-before', subtotalCents: 600, orderDate: '2026-03-02T10:00:00Z' }),
        line({ orderId: 'ORDER-after', lineItemId: 'LINE-after', subtotalCents: 400, orderDate: '2026-03-20T10:00:00Z' }),
      ],
      credits: [credit()],
      pending: [],
    };
    renderAt(ALL_SCOPES_URL, [...oneScout(rows), custodyRead(PROFILE, UC_ONE, [custody()])]);
    await screen.findByTestId('scouts-table');

    expect(screen.getAllByTestId(/^scouts-row-\d+$/)).toHaveLength(1);
    expect(screen.getByTestId('scouts-cell-individualSalesCents-0').textContent).toBe(formatCell('cents', 1000));
    expect(screen.getByTestId('scouts-cell-orderLineCount-0').textContent).toBe('2');
    // The roster is not readable by a participant, so the state is called unknown rather
    // than guessed: the report does not claim someone is on a roster it cannot see.
    expect(screen.getByTestId('scouts-cell-membershipState-0').textContent).toBe('UNKNOWN');
  });

  it('counts a line with no stable id, and says how many lines name no originating campaign', async () => {
    // Two things the identity and origin checks can report but not repair: a line the
    // seller never gave a stable id (counted, never folded, because there is nothing to
    // fold it against) and a line whose originating Unit Campaign was never captured
    // (its own row, never merged into the Scout's nearest total).
    const rows = {
      lines: [line({ lineItemId: null }), line({ orderId: 'ORDER-2', lineItemId: null, productId: 'PRODUCT-2', unitCampaignId: null, subtotalCents: 300 })],
      credits: [],
      pending: [],
    };
    renderAt(ALL_SCOPES_URL, [...oneScout(rows), custodyRead(PROFILE, UC_ONE, [custody()])]);
    await screen.findByTestId('scouts-table');

    expect(screen.getAllByTestId(/^orderLines-row-\d+$/)).toHaveLength(2);
    await screen.findByTestId('report-scout-notes');
    expect(notesText()).toMatch(/2 Order line\(s\) carry no stable line id/);
    expect(notesText()).toMatch(/1 name no originating Unit Campaign/);

    const units = screen.getAllByTestId(/^scouts-cell-unitCampaignId-\d+$/).map((cell) => cell.textContent);
    expect(units).toEqual([UC_ONE, '']);
    expect(screen.getAllByTestId(/^scouts-cell-individualSalesCents-\d+$/).map((cell) => cell.textContent)).toEqual([
      formatCell('cents', 1000),
      formatCell('cents', 300),
    ]);
  });

  it('loads two legacy lines for the same product on one Order and counts both', async () => {
    const rows = {
      lines: [
        line({ lineItemId: null, quantity: 2, subtotalCents: 1000 }),
        line({ lineItemId: null, quantity: 3, subtotalCents: 1500 }),
      ],
      credits: [],
      pending: [],
    };
    renderAt(ALL_SCOPES_URL, [...oneScout(rows), custodyRead(PROFILE, UC_ONE, [custody()])]);

    const table = await screen.findByTestId('scouts-table');
    expect(within(table).getByTestId('scouts-cell-orderLineCount-0')).toHaveTextContent('2');
    expect(within(table).getByTestId('scouts-cell-individualSalesCents-0')).toHaveTextContent(formatCell('cents', 2500));
    expect(screen.getAllByTestId(/^orderLines-row-\d+$/)).toHaveLength(2);
    expect(notesText()).toMatch(/2 Order line\(s\) carry no stable line id/);
  });

  it('retires a pending picture an approved version already covers, and keeps one above a suspension', async () => {
    const rows = {
      lines: [line()],
      credits: [credit({ showAndSellId: 'EVENT-1', eventVersion: 2 }), credit({ showAndSellId: 'EVENT-2', eventVersion: 1, creditState: 'SUSPENDED' })],
      pending: [pending({ showAndSellId: 'EVENT-1', eventVersion: 1 }), pending({ showAndSellId: 'EVENT-2', eventVersion: 2 })],
    };
    renderAt(ALL_SCOPES_URL, [...oneScout(rows), custodyRead(PROFILE, UC_ONE, [custody()])]);
    await screen.findByTestId('pending-table');

    // EVENT-1 was approved at version 2, so its version-1 picture is retired; EVENT-2's
    // picture sits above a suspension, so it still stands and says so.
    expect(screen.getAllByTestId(/^pending-row-\d+$/)).toHaveLength(1);
    expect(within(screen.getByTestId('pending-table')).getByText('EVENT-2')).toBeInTheDocument();
    expect(within(screen.getByTestId('pending-table')).queryByText('EVENT-1')).not.toBeInTheDocument();
    await screen.findByTestId('report-scout-notes');
    expect(notesText()).toMatch(/1 pending share\(s\) were retired/);

    const creditTable = screen.getByTestId('credit-table');
    expect(within(creditTable).getByText('SUSPENDED')).toBeInTheDocument();
    expect(within(creditTable).getByText('APPROVED')).toBeInTheDocument();
    expect(screen.getByTestId('scouts-cell-suspendedAllocationCents-0').textContent).toBe(formatCell('cents', 400));
    expect(screen.getByTestId('scouts-cell-approvedAllocationCents-0').textContent).toBe(formatCell('cents', 400));
  });

  it('asks custody once per Unit Campaign the rows name, and prints the product name the sales row carried', async () => {
    const rows = {
      lines: [line(), line({ orderId: 'ORDER-2', lineItemId: 'LINE-2', unitCampaignId: UC_TWO, productId: 'PRODUCT-2', productName: 'Patch set' })],
      credits: [],
      pending: [],
    };
    renderAt(ALL_SCOPES_URL, [
      ...oneScout(rows),
      custodyRead(PROFILE, UC_ONE, [custody()]),
      custodyRead(PROFILE, UC_TWO, [custody({ productId: 'PRODUCT-2', unitCampaignId: UC_TWO, withScoutQty: 3 })]),
    ]);
    await screen.findByTestId('custody-table');

    const table = screen.getByTestId('custody-table');
    expect(within(table).getAllByText('Camp badges')).toHaveLength(1);
    expect(within(table).getAllByText('Patch set')).toHaveLength(1);
    expect(within(table).getByText('4')).toBeInTheDocument();
    expect(within(table).getByText('3')).toBeInTheDocument();
    expect(within(table).getAllByText(UC_ONE)).toHaveLength(1);
    expect(within(table).getAllByText(UC_TWO)).toHaveLength(1);
  });

  it('queries custody from the joined campaign when stock was issued before any sale or credit (FUNC-7)', async () => {
    // The Kernel issued stock right after the Scout Campaign joined, and no Order line
    // or credit row exists yet: the custody index (and joined campaign link) names the
    // scope independently of financial activity.
    const operations: RecordedOperation[] = [];
    renderAt(
      ALL_SCOPES_URL,
      [
        myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
        myShares([]),
        profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop', unitCampaignId: UC_ONE }]),
        ...scopeReads(CAMPAIGN, null, { lines: [], credits: [], pending: [] }),
        custodyScopesRead(PROFILE, [{ unitCampaignId: UC_ONE, profileId: PROFILE, campaignId: CAMPAIGN }]),
        custodyRead(PROFILE, UC_ONE, [custody({ withScoutQty: 6 })]),
      ],
      operations,
    );

    await screen.findByTestId('custody-table');
    expect(asked(operations, 'query MyScoutCustodyScopes')).toBe(1);
    expect(asked(operations, 'query MyScoutCustody(')).toBe(1);
    expect(document.querySelectorAll('[data-testid^="custody-row-"]')).toHaveLength(1);
    expect(screen.getByTestId('custody-cell-unitCampaignId-0').textContent).toBe(UC_ONE);
    expect(screen.getByTestId('custody-cell-withScoutQty-0').textContent).toBe('6');
    expect(screen.getByTestId('scouts-cell-unitCampaignId-0').textContent).toBe(UC_ONE);
    expect(screen.getByTestId('scouts-cell-orderLineCount-0').textContent).toBe('0');
  });

  it('keeps custody in a prior campaign after the Scout leaves it and joins another with no sales or credit (FUNC-7)', async () => {
    // Stock was issued in UC_ONE before any sale; the Scout then left UC_ONE and joined
    // UC_TWO, so the campaign link names UC_TWO alone while custody still sits in UC_ONE.
    const operations: RecordedOperation[] = [];
    renderAt(
      ALL_SCOPES_URL,
      [
        myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
        myShares([]),
        profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop', unitCampaignId: UC_TWO }]),
        ...scopeReads(CAMPAIGN, null, { lines: [], credits: [], pending: [] }),
        custodyScopesRead(PROFILE, [
          { unitCampaignId: UC_ONE, profileId: PROFILE, campaignId: CAMPAIGN },
          { unitCampaignId: UC_TWO, profileId: PROFILE, campaignId: CAMPAIGN },
        ]),
        custodyRead(PROFILE, UC_ONE, [custody({ unitCampaignId: UC_ONE, withScoutQty: 4 })]),
        custodyRead(PROFILE, UC_TWO, [custody({ unitCampaignId: UC_TWO, withScoutQty: 2 })]),
      ],
      operations,
    );

    await screen.findByTestId('custody-table');
    expect(asked(operations, 'query MyScoutCustody(')).toBe(2);
    expect(within(screen.getByTestId('custody-table')).getByText(UC_ONE)).toBeInTheDocument();
    expect(within(screen.getByTestId('custody-table')).getByText(UC_TWO)).toBeInTheDocument();
    expect(screen.getByTestId('custody-cell-withScoutQty-0').textContent).toBe('4');
    expect(screen.getByTestId('custody-cell-withScoutQty-1').textContent).toBe('2');
  });

  it('asks for only the participant projections: no buyer, contact, payment, or actor field anywhere in the reads', async () => {
    const asked = [PARTICIPANT_ORDER_LINE_FACT_FRAGMENT, PARTICIPANT_SALES_CREDIT_FRAGMENT, PARTICIPANT_PENDING_ALLOCATION_FRAGMENT]
      .map((fragment) => print(fragment))
      .join('\n');
    expect(asked).toMatch(/unitCampaignId/);
    expect(asked).not.toMatch(/buyer|email|phone|address|payment|finalization|finalized|actor|accountSid|cash|pool/i);
  });

  it('renders a profile shared read-only, and never a Scout outside its grants', async () => {
    const rows = { lines: [line({ profileId: SHARED })], credits: [], pending: [] };
    renderAt(ALL_SCOPES_URL, [
      myProfiles([]),
      myShares([{ profileId: SHARED, name: 'Bo Scout' }]),
      profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, rows),
      custodyRead(SHARED, UC_ONE, [custody({ profileId: SHARED })]),
    ]);
    await screen.findByTestId('scouts-table');

    expect(screen.getByTestId('scouts-cell-profileId-0').textContent).toBe(SHARED);
    // The names a participant cannot read are printed as the ids their rows carry: the
    // share says who the Scout is, but only a roster says who is on a campaign, and this
    // account cannot read one. The report says "PROFILE#bo" rather than inventing a name.
    expect(screen.getByTestId('scouts-cell-scoutName-0').textContent).toBe(SHARED);
    expect(screen.getByTestId('scouts-cell-campaignName-0').textContent).toBe(CAMPAIGN);
    expect(screen.getByTestId('scouts-cell-membershipState-0').textContent).toBe('UNKNOWN');
  });

  it('excludes a Scout whose share was revoked: the live share list is the authority', async () => {
    // The share is gone, so `listMyShares` answers nothing: no scope is built, the
    // participant reads are never opened, and no figure is printed. A screen that kept the
    // grant from an earlier read would hand Bo's sales to an account that cannot see them.
    renderAt(ALL_SCOPES_URL, [myProfiles([]), myShares([])]);
    const alert = await screen.findByText(/no Scout profile/);
    expect(alert.textContent).toContain('no Scout profile');
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
  });

  it('refuses a campaign-scoped report that answers with another campaign’s rows, naming the row', async () => {
    renderAt(`/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`, [
      ...oneScout({ lines: [line({ unitCampaignId: UC_TWO })], credits: [], pending: [] }, UC_ONE),
    ]);
    const alert = await screen.findByText(/belongs to unitCampaignId/);
    expect(alert.textContent).toContain(UC_TWO);
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
  });

  it('asks which Scout when the account holds several, and reads no report rows until one is chosen', async () => {
    const identities = [
      myProfiles([
        { profileId: PROFILE, name: 'Ana Scout' },
        { profileId: SHARED, name: 'Bo Scout' },
      ]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
    ];
    const first = renderAt(ALL_SCOPES_URL, identities);
    const picker = await first.findByTestId('scout-report-picker');
    expect(within(picker).getByText(/Ana Scout/)).toBeInTheDocument();
    expect(within(picker).getByText(/Bo Scout/)).toBeInTheDocument();
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
    // The choice names the Scout in the URL, so the link can be handed to that Scout.
    expect(within(picker).getByTestId(`scout-report-choice-${PROFILE}`).closest('a')?.getAttribute('href')).toBe(
      `/show-sell/scout/report/${encodeURIComponent(PROFILE)}`,
    );
    first.unmount();

    // Chosen: the report counts that Scout alone, and the other profile's rows are not there.
    renderAt(`/show-sell/scout/report/${encodeURIComponent(PROFILE)}`, [
      ...identities,
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, [custody()]),
    ]);
    await screen.findByTestId('scouts-table');
    expect(document.querySelector('[data-testid="scout-report-picker"]')).toBeNull();
    expect(document.querySelector(`[data-testid="scouts-cell-profileId-1"]`)).toBeNull();
    expect(screen.getByTestId('scouts-cell-profileId-0').textContent).toBe(PROFILE);
  });

  it('refuses a report about a Scout this account cannot report on, and says what it does hold', async () => {
    renderAt(`/show-sell/scout/report/${encodeURIComponent('PROFILE#stranger')}`, oneScout({ lines: [line()], credits: [], pending: [] }));
    const alert = await screen.findByText(/cannot report on Scout/);
    expect(alert.textContent).toContain('PROFILE#stranger');
    expect(alert.textContent).toContain(PROFILE);
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
  });

  it.each([
    {
      side: 'shared',
      identityMocks: [
        myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
        { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
      ],
      expected: 'Shared Scout profiles could not be read',
    },
    {
      side: 'owned',
      identityMocks: [
        { request: { query: LIST_MY_PROFILES, variables: { limit: 100 } }, error: new Error('The profile list is not answering.') },
        myShares([{ profileId: SHARED, name: 'Bo Scout' }]),
      ],
      expected: 'Own Scout profiles could not be read',
    },
  ])('fails the whole report and offers no downloads when $side identity discovery fails', async ({ identityMocks, expected }) => {
    // The surviving read names a valid scope with sales waiting behind it. Walking it
    // anyway is the defect: the reader would get a downloadable report over half the
    // account's scopes.
    const operations: RecordedOperation[] = [];
    renderAt(
      ALL_SCOPES_URL,
      [
        ...identityMocks,
        profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
        profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
        ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
        custodyRead(PROFILE, UC_ONE, []),
      ],
      operations,
    );

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('The scopes this account can report on could not be read.');
    expect(alert.textContent).toContain(expected);
    expect(screen.getByTestId('scout-scopes-retry')).toBeEnabled();
    expectNoReportOrDownloads();
    // Not even the campaign list or the surviving scope's rows are walked.
    expect(asked(operations, 'query ListCampaignsByProfile')).toBe(0);
    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(0);
  });

  it('says a profile may be missing, rather than that the account holds none', async () => {
    // One identity read failed, so the empty list is what answered, not what exists.
    // "This account holds no Scout profile" would state as fact the exact possibility the
    // failure raised.
    renderAt(ALL_SCOPES_URL, [
      myProfiles([]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('The scopes this account can report on could not be read.');
    expect(alert.textContent).toContain('Shared Scout profiles could not be read');
    expect(alert.textContent).not.toContain('holds no Scout profile and no shared Scout profile');
  });

  it('reports the identity failure rather than judging a named Scout against a partial scope list', async () => {
    // Whether the account can report on PROFILE#stranger is unknown until the shared
    // read answers, so the discovery failure outranks the unknown-Scout refusal.
    renderAt(`/show-sell/scout/report/${encodeURIComponent('PROFILE#stranger')}`, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Shared Scout profiles could not be read');
    expect(screen.queryByTestId('scout-report-unknown-subject')).toBeNull();
    expectNoReportOrDownloads();
  });

  it('reports one Unit Campaign when the URL names one, and asks custody only for it', async () => {
    const rows = { lines: [line()], credits: [credit()], pending: [pending()] };
    // The reads are addressed by the Unit Campaign the URL names, so the walk opens no
    // connection for any other campaign this Scout sells in.
    renderAt(`/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`, [
      ...oneScout(rows, UC_ONE),
      custodyRead(PROFILE, UC_ONE, [custody(), custody({ productId: 'PRODUCT-9' })]),
    ]);
    await screen.findByTestId('scouts-table');

    expect(document.querySelectorAll('[data-testid^="scouts-row-"]')).toHaveLength(1);
    expect(screen.getByTestId('scouts-cell-unitCampaignId-0').textContent).toBe(UC_ONE);
    // A custody balance for a product no sales row names prints without an invented name.
    const custodyTable = screen.getByTestId('custody-table');
    expect(within(custodyTable).getAllByText('Camp badges')).toHaveLength(1);
    expect(within(custodyTable).getByText('PRODUCT-9')).toBeInTheDocument();
    // The header says what was asked for, and the way back is the signup page it came from.
    expect(screen.getAllByText(new RegExp(UC_ONE)).length).toBeGreaterThan(0);
    expect(screen.getByRole('link', { name: 'My signups' })).toBeInTheDocument();
  });

  it('falls back to a profile’s newest campaign, and names the choice by the campaign id when no name came back', async () => {
    // `listCampaignsByProfile` answers nothing for both profiles — a Scout in one campaign
    // whose campaign list has not been read yet. The newest campaign each identity names is
    // still walked, and the picker says the id rather than leaving the choice blank.
    renderAt(`/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`, [
      myProfiles([
        { profileId: PROFILE, name: 'Ana Scout' },
        { profileId: SHARED, name: 'Bo Scout' },
      ]),
      myShares([]),
      profileCampaigns(PROFILE, []),
      profileCampaigns(SHARED, []),
    ]);
    const picker = await screen.findByTestId('scout-report-picker');
    expect(within(picker).getByText(`Ana Scout — ${CAMPAIGN} (OWNER)`)).toBeInTheDocument();
    // A scoped picker stays scoped: the choice carries the Unit Campaign the reader asked about.
    expect(within(picker).getByTestId(`scout-report-choice-${PROFILE}`).closest('a')?.getAttribute('href')).toBe(
      `/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report/${encodeURIComponent(PROFILE)}`,
    );
    expect(within(picker).getByText(`Bo Scout — ${CAMPAIGN} (OWNER)`)).toBeInTheDocument();
  });

  it('treats a share it cannot name as read-only, and never widens an unknown permission', async () => {
    renderAt(ALL_SCOPES_URL, [
      {
        // A profile the account holds but does not own, carrying a permission this screen
        // has never heard of: the narrower reading wins, so the grant is READ.
        request: { query: LIST_MY_PROFILES, variables: { limit: 100 } },
        result: {
          data: {
            listMyProfiles: {
              __typename: 'SellerProfileConnection',
              profiles: [
                {
                  profileId: SHARED,
                  ownerAccountId: 'ACCOUNT-owner',
                  sellerName: 'Bo Scout',
                  createdAt: '2026-01-01T00:00:00Z',
                  updatedAt: '2026-01-01T00:00:00Z',
                  isOwner: false,
                  permissions: ['MANAGE'],
                  latestCampaign: { campaignId: CAMPAIGN, campaignName: 'Camp Shop', campaignYear: 2026, isActive: true, __typename: 'Campaign' },
                  __typename: 'SellerProfile',
                },
              ],
              nextToken: null,
            },
          },
        },
      },
      myShares([]),
      profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line({ profileId: SHARED })], credits: [], pending: [] }),
      custodyRead(SHARED, UC_ONE, []),
    ]);
    await screen.findByTestId('scouts-table');
    expect(screen.getByTestId('scouts-cell-profileId-0').textContent).toBe(SHARED);
  });

  it('stops reading custody when the reader stops the report', async () => {
    // The stop button belongs to the walk itself: a Scout who stops a report should not get
    // a half-walked page of sales, and the cancel has to reach the reads, not just the UI.
    renderAt(ALL_SCOPES_URL, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      {
        request: { query: LIST_SCOUT_CAMPAIGN_ORDER_LINES, variables: { campaignId: CAMPAIGN, unitCampaignId: null, productId: undefined, fulfilled: undefined, page: PAGE } },
        delay: 600,
        result: { data: connection('scoutCampaignOrderLines', [line()]) },
      },
      {
        request: { query: LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS, variables: { campaignId: CAMPAIGN, unitCampaignId: null, creditState: undefined, page: PAGE } },
        delay: 600,
        result: { data: connection('scoutCampaignCreditAllocations', []) },
      },
      {
        request: { query: LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS, variables: { campaignId: CAMPAIGN, unitCampaignId: null, page: PAGE } },
        delay: 600,
        result: { data: connection('scoutCampaignPendingAllocations', []) },
      },
    ]);
    const stop = await screen.findByTestId('report-cancel-load');
    await userEvent.click(stop);
    await screen.findByText(/The report was cancelled/);
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
  });

  it('says which half failed when the scope list cannot be built', async () => {
    renderAt(ALL_SCOPES_URL, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      {
        request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: PROFILE, limit: 100, nextToken: null } },
        error: new Error('The campaign list is not answering.'),
      },
    ]);
    const alert = await screen.findByText(/could not be read/);
    expect(alert.textContent).toContain('The campaign list is not answering.');
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
  });

  it('refuses rather than invents a scope when a profile names no campaign at all', async () => {
    // Neither the campaign list nor the profile's newest campaign answers: there is no
    // scope to walk, and a report over an invented one would print nothing and look like
    // a Scout who sold nothing.
    renderAt(ALL_SCOPES_URL, [
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100 } },
        result: {
          data: {
            listMyProfiles: {
              __typename: 'SellerProfileConnection',
              profiles: [
                {
                  profileId: PROFILE,
                  ownerAccountId: 'ACCOUNT-me',
                  sellerName: 'Ana Scout',
                  createdAt: '2026-01-01T00:00:00Z',
                  updatedAt: '2026-01-01T00:00:00Z',
                  isOwner: true,
                  permissions: [],
                  latestCampaign: null,
                  __typename: 'SellerProfile',
                },
              ],
              nextToken: null,
            },
          },
        },
      },
      myShares([]),
      // Answered empty, rather than malformed: a page that never named its rows is a
      // refusal now, and this test is about the case where the list really is empty.
      {
        request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: PROFILE, limit: 100, nextToken: null } },
        result: { data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [], nextToken: null } } },
      },
    ]);
    const alert = await screen.findByText(/no Scout profile/);
    expect(alert.textContent).toContain('no Scout profile');
  });

  it('re-asks both identity reads from the failure screen and offers downloads once both answer', async () => {
    const operations: RecordedOperation[] = [];
    renderAt(
      ALL_SCOPES_URL,
      [
        myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
        { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
        // The retry's pair: the share read is back, so the walk runs over the full list.
        myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
        myShares([]),
        profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
        ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
        custodyRead(PROFILE, UC_ONE, []),
      ],
      operations,
    );

    await screen.findByRole('alert');
    expectNoReportOrDownloads();
    await userEvent.click(screen.getByTestId('scout-scopes-retry'));

    await screen.findByTestId('scouts-table');
    expect(screen.getByTestId('scouts-cell-profileId-0').textContent).toBe(PROFILE);
    for (const kind of ['csv', 'xlsx', 'print']) expect(screen.getByTestId(`report-${kind}`)).toBeEnabled();
    expect(asked(operations, 'query ListMyProfiles')).toBe(2);
    expect(asked(operations, 'query ListMyShares')).toBe(2);
  }, 60000);

  it('reports a write share, and prints no custody rows when the custody read answers nothing', async () => {
    renderAt(ALL_SCOPES_URL, [
      myProfiles([]),
      myShares([{ profileId: SHARED, name: 'Bo Scout', permissions: ['WRITE'] }]),
      profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line({ profileId: SHARED })], credits: [], pending: [] }),
      { request: { query: MY_SCOUT_CUSTODY, variables: { profileId: SHARED, unitCampaignId: UC_ONE } }, result: { data: {} } },
    ]);
    await screen.findByTestId('scouts-table');
    expect(screen.getByTestId('custody-table')).toBeInTheDocument();
    expect(document.querySelectorAll('[data-testid^="custody-row-"]')).toHaveLength(0);
  });

  it('follows the cursor past the first page of the account’s own Scout profiles', async () => {
    // `listMyProfiles` answers 100 at a time. A screen that reads one page reports on the
    // first 100 Scouts the account holds and calls that everything, and the 101st is a
    // person whose sales simply do not appear in the report.
    renderAt(ALL_SCOPES_URL, [
      myProfilesPage([{ profileId: PROFILE, name: 'Ana Scout' }], 'page-2'),
      myProfilesPage([{ profileId: SHARED, name: 'Bo Scout' }], null, 'page-2'),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
    ]);

    // Two Scouts, none named in the URL: the screen asks which, and both are offered.
    await screen.findByTestId('scout-report-picker');
    expect(screen.getByTestId(`scout-report-choice-${PROFILE}`)).toBeInTheDocument();
    expect(screen.getByTestId(`scout-report-choice-${SHARED}`)).toBeInTheDocument();
  });

  it('does not answer “no Scout profile” when neither identity read answered', async () => {
    renderAt(ALL_SCOPES_URL, [
      { request: { query: LIST_MY_PROFILES, variables: { limit: 100 } }, error: new Error('the profile service is down') },
      { request: { query: LIST_MY_SHARES }, error: new Error('the share service is down') },
    ]);

    const alert = await screen.findByRole('alert');
    await waitFor(() => expect(alert.textContent).toContain('Shared Scout profiles could not be read'));
    expect(alert.textContent).toContain('Own Scout profiles could not be read');
    expect(alert.textContent).not.toContain('holds no Scout profile');
  });

  it('does not answer “no Scout profile” when only the failing read came back empty', async () => {
    // The shares read answered an empty list; the own-profile read never answered at all.
    // The two together say nothing about whether this account is a Scout.
    renderAt(ALL_SCOPES_URL, [
      { request: { query: LIST_MY_PROFILES, variables: { limit: 100 } }, error: new Error('the profile service is down') },
      myShares([]),
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Own Scout profiles could not be read');
    expect(alert.textContent).not.toContain('holds no Scout profile');
  });

  it('withdraws a rendered report and its downloads when a refresh fails an identity read', async () => {
    // A report that was complete a moment ago is not still downloadable once its scope
    // list can no longer be read in full: the failure replaces the report.
    renderAt(ALL_SCOPES_URL, [
      ...oneScout({ lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, [custody()]),
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
    ]);

    await screen.findByTestId('scouts-table');
    expect(screen.getByTestId('report-csv')).toBeEnabled();
    await userEvent.click(screen.getByTestId('report-refresh'));

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Shared Scout profiles could not be read');
    expectNoReportOrDownloads();
  }, 60000);

  it.each([
    {
      fastSide: 'shared',
      retryMocks: [
        { ...myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]), delay: 900 },
        { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
      ],
      expected: 'Shared Scout profiles could not be read',
    },
    {
      fastSide: 'owned',
      retryMocks: [
        { request: { query: LIST_MY_PROFILES, variables: { limit: 100 } }, error: new Error('The profile list is not answering.') },
        { ...myShares([]), delay: 900 },
      ],
      expected: 'Own Scout profiles could not be read',
    },
  ])('withholds exports from the start of refresh and reports a fast $fastSide failure before the slow read settles', async ({ retryMocks, expected }) => {
    // While one identity read hangs and the other fails fast, the previous scopes must
    // never keep backing enabled CSV/XLSX/print controls.
    const operations: RecordedOperation[] = [];
    renderAt(
      ALL_SCOPES_URL,
      [
        ...oneScout({ lines: [line()], credits: [], pending: [] }),
        custodyRead(PROFILE, UC_ONE, [custody()]),
        ...retryMocks,
        profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
        ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
        custodyRead(PROFILE, UC_ONE, []),
      ],
      operations,
    );

    await screen.findByTestId('scouts-table');
    expect(screen.getByTestId('report-csv')).toBeEnabled();
    await userEvent.click(screen.getByTestId('report-refresh'));

    // Exports are withdrawn immediately at the start of the refresh, and the fast
    // failure surfaces while the 900ms read is still open — mid-window, before the
    // slow half settles, not only after it unmounts the report.
    expectNoReportOrDownloads();
    await new Promise((resolve) => setTimeout(resolve, 300));
    const alert = screen.getByRole('alert');
    expect(alert.textContent).toContain(expected);
    expectNoReportOrDownloads();
  }, 60000);

  it('keeps the stronger access when both identity reads answer the same scope', () => {
    // Own profiles are read first and shares second. Last-write-wins would report the
    // share's READ over the account's own OWNER, and the grant the assembler checks is
    // the one that decides whether a row the caller may have is refused.
    const shared = {
      campaignId: CAMPAIGN,
      campaignName: 'Camp Shop',
      profileId: PROFILE,
      scoutName: 'Ana Scout',
      access: 'READ' as const,
      unitCampaignId: null,
    };
    const owned = { ...shared, access: 'OWNER' as const };

    expect(dedupeScopes([owned, shared])).toEqual([owned]);
    expect(dedupeScopes([shared, owned])).toEqual([owned]);
  });

  it('walks the report over the scopes a successful retry read back', async () => {
    // The first pair failed, so no walk ran. When the retry's pair comes back complete,
    // the walk opens over the scopes that pair named.
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
      // The retry's pair: the share list is back, held open briefly so the pair settles
      // together before the walk opens.
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { ...myShares([]), delay: 300 },
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ], operations);

    await screen.findByRole('alert');
    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(0);
    await userEvent.click(screen.getByTestId('scout-scopes-retry'));

    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(0);
    await waitFor(() => expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(1));
    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  }, 60000);

  it('stays on the failure screen when a retry answers with the same failed identity read', async () => {
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
      // The retry's pair: the same failed half again.
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ], operations);

    await screen.findByRole('alert');
    await userEvent.click(screen.getByTestId('scout-scopes-retry'));

    await waitFor(() => expect(asked(operations, 'query ListMyShares')).toBe(2));
    expect(asked(operations, 'query ListMyProfiles')).toBe(2);
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Shared Scout profiles could not be read');
    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(0);
    expectNoReportOrDownloads();
  }, 60000);

  it('starts the walk again when a failed report is asked for, even when the scopes answer the same', async () => {
    // "Load the report again" has to be an action, not a sentence. The scope list answers
    // identically on the retry, so the walk's question is unchanged — and the walk still
    // has to read the rows again rather than sit behind a button that does nothing.
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      ...oneScout({ lines: [line()], credits: [], pending: [] }).slice(0, 3),
      ...linesFailures(CAMPAIGN, null),
      // The retry's identity pair: the same scopes.
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      // The report, walked again over the scopes it was already given.
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ], operations);

    const waiting = await screen.findByText(/the network went away/);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    const retry = screen.getByTestId('report-retry');
    expectNoReportOrDownloads();
    await userEvent.click(retry);

    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
    // Three attempts the failed walk made and one the restarted walk needed: the report the
    // reader was offered again was read, not remembered.
    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(4);
    expect(asked(operations, 'query ListMyShares')).toBe(2);
    for (const kind of ['csv', 'xlsx', 'print']) expect(screen.getByTestId(`report-${kind}`)).toBeEnabled();
  }, 60000);

  it('asks one pair of identity reads however often the scopes are tried again', async () => {
    // Discovery reads both halves together, so two pairs open at once is how a half-updated
    // list gets answered: the first pair finishing declares the pair settled while the second
    // is still applying. One pair at a time, and the action says so while it is open.
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
      // The pair, held open by the share list's delay.
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { ...myShares([]), delay: 700 },
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ], operations);

    await screen.findByRole('alert');
    await userEvent.click(screen.getByTestId('scout-scopes-retry'));
    await waitFor(() => expect(asked(operations, 'query ListMyShares')).toBe(2));
    const retry = screen.getByTestId('scout-scopes-retry');
    expect(retry).toBeDisabled();

    // Asking again while a pair is open asks for nothing (even bypassing the disabled
    // button's pointer-events guard, the in-flight pair guard holds).
    fireEvent.click(retry);
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(asked(operations, 'query ListMyShares')).toBe(2);
    expect(asked(operations, 'query ListMyProfiles')).toBe(2);
  }, 60000);

  it('re-reads the report rows when a complete report is refreshed and the scopes answer the same', async () => {
    // The header Refresh is how a Scout checks that the figures still stand. Asking only the
    // identity reads and getting the same scope list back leaves the walk's question
    // unchanged, so nothing is re-read and the numbers on screen stay exactly as stale as
    // they were. The rows are what this Refresh owes the reader.
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
      // The retry's identity pair: the same scopes, answered the same.
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      // And the report, read again.
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ], operations);

    await screen.findByTestId('scouts-table');
    await userEvent.click(screen.getByTestId('report-refresh'));

    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
    await waitFor(() => expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(2));
    expect(asked(operations, 'query ListMyShares')).toBe(2);
  }, 60000);

  it('walks a refused report again when the rows it answers with are tried a second time', async () => {
    // The validation refusal says "reload the report to read it against the current
    // records", and its Retry is the only way to do that. A walk that failed validation has
    // nothing on screen to preserve, so the retry re-walks — and this time the rows belong
    // to the campaign the report was asked for.
    const operations: RecordedOperation[] = [];
    renderAt(`/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`, [
      ...oneScout({ lines: [line({ unitCampaignId: UC_TWO })], credits: [], pending: [] }, UC_ONE),
      // The retry: the same scopes, and rows that answer the question.
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, UC_ONE, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ], operations);

    const retry = await screen.findByTestId('report-retry');
    expect(screen.getByText(/belongs to unitCampaignId/)).toBeInTheDocument();
    await userEvent.click(retry);

    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(2);
  }, 60000);

  it('offers every Scout when both identity reads answer the picker', async () => {
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      myProfiles([
        { profileId: PROFILE, name: 'Ana Scout' },
        { profileId: SHARED, name: 'Bo Scout' },
      ]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
    ], operations);

    const picker = await screen.findByTestId('scout-report-picker');
    expect(within(picker).getByTestId(`scout-report-choice-${PROFILE}`)).toBeInTheDocument();
    expect(within(picker).getByTestId(`scout-report-choice-${SHARED}`)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('offers the way to re-ask the scopes when a named-Scout URL meets an identity failure', async () => {
    renderAt(`${ALL_SCOPES_URL}/${encodeURIComponent('PROFILE#nobody')}`, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Shared Scout profiles could not be read');
    expect(screen.getByTestId('scout-scopes-retry')).toBeEnabled();
    expectNoReportOrDownloads();
  }, 60000);

  it('reads the Scout scopes again from the screen that says they could not be read', async () => {
    // Nothing about the account is known here, so the screen says so — and the way out is
    // the same read, not a page reload.
    renderAt(ALL_SCOPES_URL, [
      { request: { query: LIST_MY_PROFILES, variables: { limit: 100 } }, error: new Error('the profile service is down') },
      { request: { query: LIST_MY_SHARES }, error: new Error('the share service is down') },
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ]);

    await screen.findByText(/could not be read/);
    await userEvent.click(screen.getByTestId('scout-scopes-retry'));

    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
  }, 60000);

  it('stops the scope reads when the screen goes away mid-list', async () => {
    // The identity list is paged, and following its cursor is a chain of reads nobody
    // asked for once the screen is gone. The walk's abort signal is handed to that chain,
    // so the pages stop rather than running to the end of a list with no reader.
    const operations: RecordedOperation[] = [];
    const firstPage = { ...myProfilesPage([{ profileId: PROFILE, name: 'Ana Scout' }], 'page-2'), delay: 400 };
    const secondPage = { ...myProfilesPage([{ profileId: 'PROFILE#bo', name: 'Bo Scout' }], null, 'page-2'), delay: 400 };
    const { unmount } = renderAt(
      ALL_SCOPES_URL,
      [
        firstPage,
        secondPage,
        myShares([]),
        profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
        profileCampaigns('PROFILE#bo', [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
        ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
        custodyRead(PROFILE, UC_ONE, []),
      ],
      operations,
    );

    await waitFor(() => expect(operations.length).toBeGreaterThan(0));
    const askedBefore = operations.length;
    unmount();

    // Long past when page two would have been requested and answered.
    await new Promise((resolve) => setTimeout(resolve, 1200));
    expect(operations.length).toBe(askedBefore);
  }, 60000);

  it('shows nothing but the reason while the walk is still asking', async () => {
    renderAt(ALL_SCOPES_URL, [...oneScout({ lines: [line()], credits: [], pending: [] }), custodyRead(PROFILE, UC_ONE, [custody()])]);
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
    await screen.findByTestId('scouts-table');
  });
});
