
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloLink } from '@apollo/client';
import { MockLink } from '@apollo/client/testing';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { print } from 'graphql';
import { groupRows, readsFor, ScoutReportPage } from '../src/pages/ScoutReportPage';
import { dedupeScopes } from '../src/lib/scoutScopes';
import {
  GET_UNIT_CAMPAIGN_SCOPE_NAME,
  LIST_CAMPAIGNS_BY_PROFILE,
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINES,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
  MY_SCOUT_CUSTODY,
  MY_SCOUT_CUSTODY_SCOPES,
  PARTICIPANT_ORDER_LINE_FACT_FRAGMENT,
  PARTICIPANT_PENDING_ALLOCATION_FRAGMENT,
  PARTICIPANT_SALES_CREDIT_FRAGMENT,
} from '../src/lib/graphql';
import {
  assembleScoutReport,
  filterLabels,
  scopeLabelOf,
  scoutScopeLabelOf,
  type ScoutReportInput,
  type ScoutReportResult,
} from '../src/lib/scoutReport';
import { formatCell, formatColumnCell, type ReportColumn, type ReportRowData } from '../src/lib/reportModel';
import { REPORT_DEFAULT_PAGE_SIZE, REPORT_MAX_PAGE_SIZE } from '../src/lib/reportLoader';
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
const WATERMARK_PAGE = { limit: REPORT_MAX_PAGE_SIZE };
const ALL_SCOPES_URL = '/show-sell/scout/report';

beforeEach(() => {
  vi.stubGlobal('crypto', { randomUUID: () => 'test-idem' });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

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

function myProfilesPage(profiles: readonly { profileId: string; name: string }[], nextToken: string | null, cursor?: string) {
  return read(
    LIST_MY_PROFILES,
    { limit: 100, ...(cursor === undefined ? {} : { nextToken: cursor }) },
    { listMyProfiles: { __typename: 'SellerProfileConnection', profiles: profileRows(profiles), nextToken } },
  );
}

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

function scopeReads(
  campaignId: string,
  unitCampaignId: string | null,
  rows: { lines?: GqlParticipantOrderLineFact[]; credits?: GqlParticipantSalesCredit[]; pending?: GqlParticipantPendingAllocation[] },
) {
  const scope = { campaignId, unitCampaignId };
  const pass = () => [
    read(LIST_SCOUT_CAMPAIGN_ORDER_LINES, { ...scope, productId: undefined, fulfilled: undefined, page: PAGE }, connection('scoutCampaignOrderLines', rows.lines ?? [])),
    read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS, { ...scope, creditState: undefined, page: PAGE }, connection('scoutCampaignCreditAllocations', rows.credits ?? [])),
    read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS, { ...scope, page: PAGE }, connection('scoutCampaignPendingAllocations', rows.pending ?? [])),
  ];
  const verifyPass = () => [
    read(LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS, { ...scope, productId: undefined, fulfilled: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignOrderLines', rows.lines ?? [])),
    read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { ...scope, creditState: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignCreditAllocations', rows.credits ?? [])),
    read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { ...scope, page: WATERMARK_PAGE }, connection('scoutCampaignPendingAllocations', rows.pending ?? [])),
  ];
  return [...pass(), ...verifyPass()];
}

function custodyRead(profileId: string, unitCampaignId: string, balances: readonly GqlScoutCustodyBalance[]) {
  return {
    ...read(MY_SCOUT_CUSTODY, { profileId, unitCampaignId }, {
      myScoutCustody: balances.map((balance) => ({ __typename: 'ScoutCustodyBalance', ...balance })),
    }),
    maxUsageCount: Number.POSITIVE_INFINITY,
  };
}

function custodyScopesRead(profileId: string, scopes: readonly GqlScoutCustodyScope[], maxUsageCount?: number) {
  return {
    ...read(MY_SCOUT_CUSTODY_SCOPES, { profileId }, {
      myScoutCustodyScopes: scopes.map((scope) => ({ __typename: 'ScoutCustodyScope', ...scope })),
    }),
    ...(maxUsageCount === undefined ? {} : { maxUsageCount }),
  };
}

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

function linesFailures(campaignId: string, unitCampaignId: string | null) {
  const request = {
    query: LIST_SCOUT_CAMPAIGN_ORDER_LINES,
    variables: { campaignId, unitCampaignId, productId: undefined, fulfilled: undefined, page: PAGE },
  };
  return [1, 2, 3].map(() => ({ request, error: new Error('the network went away') }));
}

type RecordedOperation = { query: unknown; variables?: Record<string, unknown> };

function asked(operations: readonly RecordedOperation[], fieldName: string): number {
  return operations.filter((operation) => print(operation.query as never).includes(fieldName)).length;
}

function renderAt(
  entry: string,
  mocks: readonly unknown[],
  operations?: RecordedOperation[],
  unitCampaignName = 'Pack 3149 Fall Popcorn',
) {
  const match = /\/campaigns\/([^/]+)\/scout-report/.exec(entry);
  const scopeNameMocks = match
    ? [PROFILE, SHARED].map((subject) => ({
        request: {
          query: GET_UNIT_CAMPAIGN_SCOPE_NAME,
          variables: { unitCampaignId: decodeURIComponent(match[1]), profileId: subject },
        },
        result: { data: { unitCampaignScopeName: unitCampaignName } },
        maxUsageCount: Number.POSITIVE_INFINITY,
      }))
    : [];
  const allMocks = [
    ...mocks,
    ...scopeNameMocks,
    custodyScopesRead(PROFILE, [], Number.POSITIVE_INFINITY),
    custodyScopesRead(SHARED, [], Number.POSITIVE_INFINITY),
  ];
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

function expectRowCells(testId: string, columns: readonly ReportColumn[], expected: ReportRowData, rowIndex: number): void {
  for (const column of columns) {
    const value = expected[column.key];
    if (value === undefined) continue;
    expect(screen.getByTestId(`${testId}-cell-${column.key}-${String(rowIndex)}`).textContent).toBe(formatColumnCell(column, value));
  }
}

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

    expect(screen.getByTestId('scouts-cell-orderLineCount-0').textContent).toBe('2');
    expect(screen.getByTestId('scouts-cell-approvedAllocationCents-0').textContent).toBe(formatCell('cents', 400));
    expect(screen.getByTestId('scouts-cell-pendingAllocationCents-0').textContent).toBe(formatCell('cents', 250));
    expect(screen.getByTestId('scouts-totals')).toBeInTheDocument();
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

    const sales = screen.getAllByTestId(/^scouts-cell-individualSalesCents-\d+$/).map((cell) => cell.textContent);
    expect(sales).toEqual([formatCell('cents', 1000), formatCell('cents', 1000)]);
    expect(sales).not.toContain(formatCell('cents', 2000));
  });

  it('counts a Scout who left and rejoined once, across both membership intervals', async () => {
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
    expect(screen.getByTestId('scouts-cell-membershipState-0').textContent).toBe('Unknown');
  });

  it('counts a line with no stable id, and says how many lines name no originating campaign', async () => {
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
    expect(notesText()).toMatch(/1 Order line\(s\) name no originating Unit Campaign/);

    const units = screen.getAllByTestId(/^scouts-cell-unitCampaignId-\d+$/).map((cell) => cell.textContent);
    expect(units).toEqual([UC_ONE, '']);
    expect(screen.getAllByTestId(/^scouts-cell-individualSalesCents-\d+$/).map((cell) => cell.textContent)).toEqual([
      formatCell('cents', 1000),
      formatCell('cents', 300),
    ]);
  });

  it('hides the scout notes notice when every note count is zero and shows no zero-count dedup copy', async () => {
    renderAt(ALL_SCOPES_URL, [...oneScout({ lines: [line()], credits: [], pending: [] }), custodyRead(PROFILE, UC_ONE, [custody()])]);

    await screen.findByTestId('scouts-table');
    expect(screen.queryByTestId('report-scout-notes')).toBeNull();
    expect(screen.queryByText(/Folded|repeated Order line/)).toBeNull();
    expect(screen.getByTestId('report-meta')).not.toHaveTextContent('Assembled from');
    expect(screen.getByTestId('report-meta')).toHaveTextContent('Last updated');
    expect(screen.getByTestId('report-filters')).toHaveTextContent('all Scout campaigns for this Scout');
    expect(screen.getByTestId('report-filters')).not.toHaveTextContent('all Scout campaigns this account holds');
    expect(document.body.textContent).not.toContain('Scout scopes');
  });

  it('omits the duplicate-count clause when only non-deduplication notes are non-zero', async () => {
    renderAt(ALL_SCOPES_URL, [
      ...oneScout({ lines: [line({ lineItemId: null })], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, [custody()]),
    ]);

    await screen.findByTestId('report-scout-notes');
    expect(notesText()).toContain('1 Order line(s) carry no stable line id.');
    expect(notesText()).not.toMatch(/Folded|Set aside|duplicate row/);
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

    expect(screen.getAllByTestId(/^pending-row-\d+$/)).toHaveLength(1);
    expect(within(screen.getByTestId('pending-table')).getByText('EVENT-2')).toBeInTheDocument();
    expect(within(screen.getByTestId('pending-table')).queryByText('EVENT-1')).not.toBeInTheDocument();
    await screen.findByTestId('report-scout-notes');
    expect(notesText()).toMatch(/1 pending share\(s\) were retired/);

    const creditTable = screen.getByTestId('credit-table');
    expect(within(creditTable).getByText('Suspended')).toBeInTheDocument();
    expect(within(creditTable).getByText('Approved')).toBeInTheDocument();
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
    const operations: RecordedOperation[] = [];
    renderAt(
      ALL_SCOPES_URL,
      [
        myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
        myShares([]),
        profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop', unitCampaignId: UC_ONE }]),
        ...scopeReads(CAMPAIGN, null, { lines: [], credits: [], pending: [] }),
        custodyScopesRead(PROFILE, [{ unitCampaignId: UC_ONE, profileId: PROFILE, campaignId: CAMPAIGN }], Number.POSITIVE_INFINITY),
        custodyRead(PROFILE, UC_ONE, [custody({ withScoutQty: 6 })]),
      ],
      operations,
    );

    await screen.findByTestId('custody-table');
    expect(asked(operations, 'query MyScoutCustodyScopes')).toBe(2);
    expect(asked(operations, 'query MyScoutCustody(')).toBe(2);
    expect(document.querySelectorAll('[data-testid^="custody-row-"]')).toHaveLength(1);
    expect(screen.getByTestId('custody-cell-unitCampaignId-0').textContent).toBe(UC_ONE);
    expect(screen.getByTestId('custody-cell-withScoutQty-0').textContent).toBe('6');
    expect(screen.getByTestId('scouts-cell-unitCampaignId-0').textContent).toBe(UC_ONE);
    expect(screen.getByTestId('scouts-cell-orderLineCount-0').textContent).toBe('0');
  });

  it('keeps custody in a prior campaign after the Scout leaves it and joins another with no sales or credit (FUNC-7)', async () => {
    const operations: RecordedOperation[] = [];
    renderAt(
      ALL_SCOPES_URL,
      [
        myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
        myShares([]),
        profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop', unitCampaignId: UC_TWO }]),
        ...scopeReads(CAMPAIGN, null, { lines: [], credits: [], pending: [] }),
        custodyScopesRead(
          PROFILE,
          [
            { unitCampaignId: UC_ONE, profileId: PROFILE, campaignId: CAMPAIGN },
            { unitCampaignId: UC_TWO, profileId: PROFILE, campaignId: CAMPAIGN },
          ],
          Number.POSITIVE_INFINITY,
        ),
        custodyRead(PROFILE, UC_ONE, [custody({ unitCampaignId: UC_ONE, withScoutQty: 4 })]),
        custodyRead(PROFILE, UC_TWO, [custody({ unitCampaignId: UC_TWO, withScoutQty: 2 })]),
      ],
      operations,
    );

    await screen.findByTestId('custody-table');
    expect(asked(operations, 'query MyScoutCustody(')).toBe(4);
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
    expect(screen.getByTestId('scouts-cell-scoutName-0').textContent).toBe(SHARED);
    expect(screen.getByTestId('scouts-cell-campaignName-0').textContent).toBe(CAMPAIGN);
    expect(screen.getByTestId('scouts-cell-membershipState-0').textContent).toBe('Unknown');
  });

  it('excludes a Scout whose share was revoked: the live share list is the authority', async () => {
    renderAt(ALL_SCOPES_URL, [myProfiles([]), myShares([])]);
    const alert = await screen.findByText(/no Scout profile/);
    expect(alert.textContent).toContain('no Scout profile');
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
  });

  it('refuses a campaign-scoped report that answers with another campaign’s rows, naming the row', async () => {
    renderAt(`/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`, [
      ...oneScout({ lines: [line({ unitCampaignId: UC_TWO })], credits: [], pending: [] }, UC_ONE),
      custodyRead(PROFILE, UC_ONE, []),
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
    expect(within(picker).getByText(/their sales, credit, and stock/)).toBeInTheDocument();
    expect(within(picker).queryByText(/its sales/i)).not.toBeInTheDocument();
    expect(within(picker).getByText(/Ana Scout/)).toBeInTheDocument();
    expect(within(picker).getByText(/Bo Scout/)).toBeInTheDocument();
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
    expect(within(picker).getByTestId(`scout-report-choice-${PROFILE}`).closest('a')?.getAttribute('href')).toBe(
      `/show-sell/scout/report/${encodeURIComponent(PROFILE)}`,
    );
    first.unmount();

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
    expect(alert.textContent).toContain('This account can report on these Scouts and Scout campaigns:');
    expect(alert.textContent).not.toContain('Scout scopes');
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
    expect(alert.textContent).toContain('The Scout campaigns this account can report on could not be read.');
    expect(alert.textContent).toContain(expected);
    expect(screen.getByTestId('scout-scopes-retry')).toBeEnabled();
    expectNoReportOrDownloads();
    expect(asked(operations, 'query ListCampaignsByProfile')).toBe(0);
    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(0);
  });

  it('says a profile may be missing, rather than that the account holds none', async () => {
    renderAt(ALL_SCOPES_URL, [
      myProfiles([]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('The Scout campaigns this account can report on could not be read.');
    expect(alert.textContent).toContain('Shared Scout profiles could not be read');
    expect(alert.textContent).not.toContain('holds no Scout profile and no shared Scout profile');
  });

  it('reports the identity failure rather than judging a named Scout against a partial scope list', async () => {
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
    const operations: RecordedOperation[] = [];
    const rows = { lines: [line()], credits: [credit()], pending: [pending()] };
    renderAt(
      `/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`,
      [...oneScout(rows, UC_ONE), custodyRead(PROFILE, UC_ONE, [custody(), custody({ productId: 'PRODUCT-9' })])],
      operations,
    );
    await screen.findByTestId('scouts-table');

    expect(asked(operations, 'query MyScoutCustodyScopes')).toBe(0);
    expect(asked(operations, 'query MyScoutCustody(')).toBe(2);
    expect(document.querySelectorAll('[data-testid^="scouts-row-"]')).toHaveLength(1);
    expect(screen.getByTestId('scouts-cell-unitCampaignId-0').textContent).toBe(UC_ONE);
    const custodyTable = screen.getByTestId('custody-table');
    expect(within(custodyTable).getAllByText('Camp badges')).toHaveLength(1);
    expect(within(custodyTable).getByText('PRODUCT-9')).toBeInTheDocument();
    expect(screen.getAllByText(new RegExp(UC_ONE)).length).toBeGreaterThan(0);
    await waitFor(() =>
      expect(screen.getByText(/One Scout: Ana Scout —/).textContent).toBe(
        'One Scout: Ana Scout — Unit Campaign Pack 3149 Fall Popcorn',
      ),
    );
    expect(screen.getByText(/One Scout: Ana Scout —/).textContent).not.toContain('Camp Shop');
    expect(screen.getByText(/One Scout: Ana Scout —/).textContent).not.toContain('this Unit Campaign');
    expect(screen.getByText(/One Scout: Ana Scout —/).textContent).not.toContain(PROFILE);
    expect(screen.getByText(/One Scout: Ana Scout —/).textContent).not.toContain(UC_ONE);
    await waitFor(() =>
      expect(screen.getByTestId('report-filters').textContent).toContain('Unit Campaign Pack 3149 Fall Popcorn'),
    );
    expect(screen.getByTestId('report-filters').textContent).not.toContain('this Unit Campaign');
    expect(screen.getByTestId('report-filters').textContent).not.toContain('Camp Shop');
    expect(screen.getByRole('link', { name: 'My signups' })).toBeInTheDocument();
  });

  it('URI-encodes the Unit Campaign id in picker and back links through the shared path helpers (DRY-5)', async () => {
    const trickyUc = 'UNIT CAMP/one?x=1';
    const encodedUc = encodeURIComponent(trickyUc);
    const pickerView = renderAt(`/show-sell/campaigns/${encodedUc}/scout-report`, [
      myProfiles([
        { profileId: PROFILE, name: 'Ana Scout' },
        { profileId: SHARED, name: 'Bo Scout' },
      ]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop', unitCampaignId: trickyUc }]),
      profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop', unitCampaignId: trickyUc }]),
    ]);
    const picker = await pickerView.findByTestId('scout-report-picker');
    expect(within(picker).getByTestId(`scout-report-choice-${PROFILE}`).closest('a')?.getAttribute('href')).toBe(
      `/show-sell/campaigns/${encodedUc}/scout-report/${encodeURIComponent(PROFILE)}`,
    );
    pickerView.unmount();

    renderAt(`/show-sell/campaigns/${encodedUc}/scout-report/${encodeURIComponent(PROFILE)}`, [
      ...oneScout({ lines: [line({ unitCampaignId: trickyUc })], credits: [], pending: [] }, trickyUc),
      custodyRead(PROFILE, trickyUc, []),
    ]);
    await screen.findByTestId('scouts-table');
    expect(screen.getByRole('link', { name: 'My signups' })).toHaveAttribute(
      'href',
      `/show-sell/campaigns/${encodedUc}/opportunities`,
    );
  });

  it('queries custody directly for a campaign-scoped report even when there are no sales, credits, or joined unitCampaignId (PERF-5)', async () => {
    const operations: RecordedOperation[] = [];
    renderAt(
      `/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`,
      [
        ...oneScout({ lines: [], credits: [], pending: [] }, UC_ONE),
        custodyRead(PROFILE, UC_ONE, [custody({ withScoutQty: 5 })]),
      ],
      operations,
    );
    await screen.findByTestId('custody-table');

    expect(asked(operations, 'query MyScoutCustodyScopes')).toBe(0);
    expect(asked(operations, 'query MyScoutCustody(')).toBe(2);
    expect(screen.getByTestId('custody-cell-unitCampaignId-0').textContent).toBe(UC_ONE);
    expect(screen.getByTestId('custody-cell-withScoutQty-0').textContent).toBe('5');
  });

  it('surfaces a custody read error for a campaign-scoped report instead of falling back to empty custody', async () => {
    renderAt(`/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`, [
      ...oneScout({ lines: [], credits: [], pending: [] }, UC_ONE),
      {
        request: { query: MY_SCOUT_CUSTODY, variables: { profileId: PROFILE, unitCampaignId: UC_ONE } },
        error: new Error('Unit campaign not found'),
      },
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Unit campaign not found');
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
  });

  it('falls back to a profile’s newest campaign, and names the choice by the campaign id when no name came back', async () => {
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
    expect(within(picker).getByText(`Ana Scout — ${CAMPAIGN} (Owner)`)).toBeInTheDocument();
    expect(within(picker).getByTestId(`scout-report-choice-${PROFILE}`).closest('a')?.getAttribute('href')).toBe(
      `/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report/${encodeURIComponent(PROFILE)}`,
    );
    expect(within(picker).getByText(`Bo Scout — ${CAMPAIGN} (Owner)`)).toBeInTheDocument();
  });

  it('treats a share it cannot name as read-only, and never widens an unknown permission', async () => {
    renderAt(ALL_SCOPES_URL, [
      {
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
    expect(alert.textContent).toContain('Please reload and try again.');
    expect(alert.textContent).not.toContain('The campaign list is not answering.');
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
  });

  it('refuses rather than invents a scope when a profile names no campaign at all', async () => {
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
        { ...myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]), delay: 0 },
        { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.'), delay: 20 },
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
      { request: { query: MY_SCOUT_CUSTODY, variables: { profileId: SHARED, unitCampaignId: UC_ONE } }, result: { data: {} }, maxUsageCount: Number.POSITIVE_INFINITY },
    ]);
    await screen.findByTestId('scouts-table');
    expect(screen.getByTestId('custody-table')).toBeInTheDocument();
    expect(document.querySelectorAll('[data-testid^="custody-row-"]')).toHaveLength(0);
  });

  it('follows the cursor past the first page of the account’s own Scout profiles', async () => {
    renderAt(ALL_SCOPES_URL, [
      myProfilesPage([{ profileId: PROFILE, name: 'Ana Scout' }], 'page-2'),
      myProfilesPage([{ profileId: SHARED, name: 'Bo Scout' }], null, 'page-2'),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      profileCampaigns(SHARED, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
    ]);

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
    await waitFor(() => {
      expect(alert.textContent).toContain('Shared Scout profiles could not be read');
      expect(alert.textContent).toContain('Own Scout profiles could not be read');
    });
    expect(alert.textContent).not.toContain('holds no Scout profile');
  });

  it('does not answer “no Scout profile” when only the failing read came back empty', async () => {
    renderAt(ALL_SCOPES_URL, [
      { request: { query: LIST_MY_PROFILES, variables: { limit: 100 } }, error: new Error('the profile service is down') },
      myShares([]),
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Own Scout profiles could not be read');
    expect(alert.textContent).not.toContain('holds no Scout profile');
  });

  it('withdraws a rendered report and its downloads when a refresh fails an identity read', async () => {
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

    expectNoReportOrDownloads();
    await new Promise((resolve) => setTimeout(resolve, 300));
    const alert = screen.getByRole('alert');
    expect(alert.textContent).toContain(expected);
    expectNoReportOrDownloads();
  }, 60000);

  it('waits for the Unit Campaign name lookup before walking so header filters get the resolved name', async () => {
    const operations: RecordedOperation[] = [];
    const rows = { lines: [line()], credits: [credit()], pending: [pending()] };
    const delayedScopeName = {
      request: {
        query: GET_UNIT_CAMPAIGN_SCOPE_NAME,
        variables: { unitCampaignId: UC_ONE, profileId: PROFILE },
      },
      delay: 120,
      result: { data: { unitCampaignScopeName: 'Pack 3149 Fall Popcorn' } },
    };
    renderAt(
      `/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`,
      [delayedScopeName, ...oneScout(rows, UC_ONE), custodyRead(PROFILE, UC_ONE, [custody()])],
      operations,
    );

    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(0);
    await screen.findByTestId('scouts-table');

    expect(screen.getByText('One Scout: Ana Scout — Unit Campaign Pack 3149 Fall Popcorn')).toBeInTheDocument();
    expect(screen.getByTestId('report-filters').textContent).toContain('Unit Campaign Pack 3149 Fall Popcorn');
    expect(screen.getByTestId('report-filters').textContent).not.toContain('this Unit Campaign');
  });

  it('proceeds with a non-key fallback when the scope name lookup is refused', async () => {
    const rows = { lines: [line()], credits: [credit()], pending: [pending()] };
    const refusedScopeName = {
      request: {
        query: GET_UNIT_CAMPAIGN_SCOPE_NAME,
        variables: { unitCampaignId: UC_ONE, profileId: PROFILE },
      },
      error: new Error('denied'),
    };
    renderAt(
      `/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`,
      [refusedScopeName, ...oneScout(rows, UC_ONE), custodyRead(PROFILE, UC_ONE, [custody()])],
    );

    await screen.findByTestId('scouts-table');
    expect(screen.getByText(/One Scout: Ana Scout —/).textContent).toBe('One Scout: Ana Scout — this Unit Campaign');
    expect(screen.getByTestId('report-filters').textContent).toContain('this Unit Campaign');
    expect(screen.getByText(/One Scout: Ana Scout —/).textContent).not.toContain(UC_ONE);
  });

  it('labels Unit Campaign scope and export filters with the Unit Campaign name, never a Scout Campaign name or doubled fallback', () => {
    const scopes = [
      {
        campaignId: CAMPAIGN,
        campaignName: 'Camp Shop',
        profileId: PROFILE,
        scoutName: 'Ana Scout',
        access: 'OWNER' as const,
        unitCampaignId: null,
      },
    ];
    expect(filterLabels(scopes, UC_ONE, PROFILE, 'Pack 3149 Fall Popcorn')).toEqual([
      'Scout Ana Scout',
      'Unit Campaign Pack 3149 Fall Popcorn',
    ]);
    expect(filterLabels(scopes, UC_ONE, PROFILE, null)).toEqual(['Scout Ana Scout', 'this Unit Campaign']);
    expect(filterLabels(scopes, null, PROFILE, null)).toEqual(['Scout Ana Scout', 'all Scout campaigns for this Scout']);
    expect(scopeLabelOf('  Pack 3149  ', UC_ONE)).toBe('Unit Campaign Pack 3149');
    expect(scopeLabelOf('   ', UC_ONE)).toBe('this Unit Campaign');
    expect(scopeLabelOf('Pack 3149', null)).toBe('every Scout Campaign this account can report on');
    expect(scoutScopeLabelOf(scopes, PROFILE)).toBe('Ana Scout');
    expect(scoutScopeLabelOf(scopes, 'PROFILE#missing')).toBe('Unknown Scout');
    expect(scoutScopeLabelOf([{ ...scopes[0], scoutName: '   ' }], PROFILE)).toBe('Unknown Scout');
  });

  it('keeps the stronger access when both identity reads answer the same scope', () => {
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
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.') },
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
      { ...myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]), delay: 0 },
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.'), delay: 20 },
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
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      ...oneScout({ lines: [line()], credits: [], pending: [] }).slice(0, 3),
      ...linesFailures(CAMPAIGN, null),
      // Sibling reads run in parallel with order lines under mapBounded.
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS, { campaignId: CAMPAIGN, unitCampaignId: null, creditState: undefined, page: PAGE }, connection('scoutCampaignCreditAllocations', [])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS, { campaignId: CAMPAIGN, unitCampaignId: null, page: PAGE }, connection('scoutCampaignPendingAllocations', [])),
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ], operations);

    const waiting = await screen.findByText(/Could not load the report\. Please reload and try again\./);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    expect(waiting.textContent).not.toContain('the network went away');
    const retry = screen.getByTestId('report-retry');
    expectNoReportOrDownloads();
    await userEvent.click(retry);

    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
    expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(4);
    expect(asked(operations, 'query ListScoutCampaignOrderLineWatermarks')).toBe(1);
    expect(asked(operations, 'query ListMyShares')).toBe(2);
    for (const kind of ['csv', 'xlsx', 'print']) expect(screen.getByTestId(`report-${kind}`)).toBeEnabled();
  }, 60000);

  it('asks one pair of identity reads however often the scopes are tried again', async () => {
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      { ...myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]), delay: 0 },
      { request: { query: LIST_MY_SHARES }, error: new Error('The share list is not answering.'), delay: 20 },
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

    fireEvent.click(retry);
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(asked(operations, 'query ListMyShares')).toBe(2);
    expect(asked(operations, 'query ListMyProfiles')).toBe(2);
  }, 60000);

  it('re-reads the report rows when a complete report is refreshed and the scopes answer the same', async () => {
    const operations: RecordedOperation[] = [];
    renderAt(ALL_SCOPES_URL, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ], operations);

    await screen.findByTestId('scouts-table');
    await userEvent.click(screen.getByTestId('report-refresh'));

    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
    await waitFor(() => expect(asked(operations, 'query ListScoutCampaignOrderLines')).toBe(2));
    expect(asked(operations, 'query ListScoutCampaignOrderLineWatermarks')).toBe(2);
    expect(asked(operations, 'query ListMyShares')).toBe(2);
  }, 60000);

  it('walks a refused report again when the rows it answers with are tried a second time', async () => {
    const operations: RecordedOperation[] = [];
    renderAt(`/show-sell/campaigns/${encodeURIComponent(UC_ONE)}/scout-report`, [
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      read(LIST_SCOUT_CAMPAIGN_ORDER_LINES, { campaignId: CAMPAIGN, unitCampaignId: UC_ONE, productId: undefined, fulfilled: undefined, page: PAGE }, connection('scoutCampaignOrderLines', [line({ unitCampaignId: UC_TWO })])),
      // Sibling reads run in parallel with order lines under mapBounded.
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS, { campaignId: CAMPAIGN, unitCampaignId: UC_ONE, creditState: undefined, page: PAGE }, connection('scoutCampaignCreditAllocations', [])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS, { campaignId: CAMPAIGN, unitCampaignId: UC_ONE, page: PAGE }, connection('scoutCampaignPendingAllocations', [])),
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
    expect(asked(operations, 'query ListScoutCampaignOrderLineWatermarks')).toBe(1);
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
    renderAt(ALL_SCOPES_URL, [
      { request: { query: LIST_MY_PROFILES, variables: { limit: 100 } }, error: new Error('the profile service is down') },
      { request: { query: LIST_MY_SHARES }, error: new Error('the share service is down') },
      myProfiles([{ profileId: PROFILE, name: 'Ana Scout' }]),
      myShares([]),
      profileCampaigns(PROFILE, [{ campaignId: CAMPAIGN, name: 'Camp Shop' }]),
      ...scopeReads(CAMPAIGN, null, { lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, []),
    ]);

    const alert = await screen.findByRole('alert');
    await waitFor(() => {
      expect(alert.textContent).toContain('Own Scout profiles could not be read');
      expect(alert.textContent).toContain('Shared Scout profiles could not be read');
    });
    await userEvent.click(screen.getByTestId('scout-scopes-retry'));

    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
  }, 60000);

  it('stops the scope reads when the screen goes away mid-list', async () => {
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

    await new Promise((resolve) => setTimeout(resolve, 1200));
    expect(operations.length).toBe(askedBefore);
  }, 60000);

  it('shows nothing but the reason while the walk is still asking', async () => {
    renderAt(ALL_SCOPES_URL, [...oneScout({ lines: [line()], credits: [], pending: [] }), custodyRead(PROFILE, UC_ONE, [custody()])]);
    expect(document.querySelector('[data-testid="scouts-table"]')).toBeNull();
    await screen.findByTestId('scouts-table');
  });

  it('tags Scout report reads with explicit kind discriminants', () => {
    const reads = readsFor(
      [{ campaignId: CAMPAIGN, campaignName: 'Camp Shop', profileId: PROFILE, scoutName: 'Ana Scout', access: 'OWNER', unitCampaignId: null }],
      UC_ONE,
    );
    expect(reads.map((item) => item.kind)).toEqual(['orderLines', 'credits', 'pending']);
  });

  it('demultiplexes reordered and non-multiple-of-3 reads by kind instead of index % 3', () => {
    const sampleLine = line({ lineItemId: null, unitCampaignId: null });
    const sampleCredit = credit();
    const samplePending = pending();

    const grouped = groupRows([
      { kind: 'pending', label: 'Pending — A', rows: [samplePending], pages: 1 },
      { kind: 'orderLines', label: 'Order lines — A', rows: [sampleLine], pages: 1 },
      { kind: 'credits', label: 'Credit — A', rows: [sampleCredit], pages: 1 },
      { kind: 'pending', label: 'Pending — B', rows: [pending({ showAndSellId: 'EVENT-3' })], pages: 1 },
    ]);

    expect(grouped.lines).toHaveLength(1);
    expect(grouped.lines[0].orderId).toBe('ORDER-1');
    expect(grouped.lines[0].lineItemId).toBeNull();
    expect(grouped.lines[0].unitCampaignId).toBeNull();
    expect(grouped.credits).toHaveLength(1);
    expect(grouped.credits[0].showAndSellId).toBe('EVENT-1');
    expect(grouped.pending.map((row) => row.showAndSellId)).toEqual(['EVENT-2', 'EVENT-3']);
  });

  it('rejects reads with missing or unknown kinds and rows with invalid shapes', () => {
    expect(() => groupRows([{ label: 'Untagged', rows: [], pages: 1 }])).toThrow(
      /Unexpected Scout report read kind "undefined"/,
    );
    expect(() => groupRows([{ kind: 'unknown', label: 'Odd', rows: [], pages: 1 }])).toThrow(
      /Unexpected Scout report read kind "unknown"/,
    );
    expect(() => groupRows([{ kind: 'orderLines', label: 'Order lines', rows: [null], pages: 1 }])).toThrow(
      /expected an object/,
    );
    expect(() => groupRows([{ kind: 'orderLines', label: 'Order lines', rows: [{ ...line(), orderId: 42 }], pages: 1 }])).toThrow(
      /expected string "orderId"/,
    );
    expect(() => groupRows([{ kind: 'orderLines', label: 'Order lines', rows: [{ ...line(), lineItemId: 42 }], pages: 1 }])).toThrow(
      /expected string or null "lineItemId"/,
    );
    expect(() => groupRows([{ kind: 'credits', label: 'Credit', rows: [{ ...credit(), amountCents: '400' }], pages: 1 }])).toThrow(
      /expected number "amountCents"/,
    );
    expect(() => groupRows([{ kind: 'pending', label: 'Pending', rows: [{ ...pending(), showAndSellId: null }], pages: 1 }])).toThrow(
      /expected string "showAndSellId"/,
    );
  });

  it('normalizes a bare :profileId route param to the prefixed Scout scope', async () => {
    renderAt('/show-sell/scout/report/ana', [
      ...oneScout({ lines: [line()], credits: [], pending: [] }),
      custodyRead(PROFILE, UC_ONE, [custody()]),
    ]);
    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
    expect(screen.queryByTestId('scout-report-unknown-subject')).toBeNull();
  });
});
