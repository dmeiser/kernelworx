
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { configure, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { SellerReportPage } from '../src/pages/SellerReportPage';
import {
  GET_UNIT_CAMPAIGN,
  LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS,
  LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS,
  LIST_UNIT_CAMPAIGN_ORDER_LINES,
  LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
  LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS,
} from '../src/lib/graphql';
import { assembleSellerReport, type SellerReportInput } from '../src/lib/sellerReport';
import type { ReportRowData } from '../src/lib/reportModel';
import { formatCell } from '../src/lib/reportModel';
import { REPORT_DEFAULT_PAGE_SIZE, REPORT_MAX_PAGE_SIZE } from '../src/lib/reportLoader';
import { campaignFixture, membershipFixture } from './helpers/unitFixtures';

const UNIT_ID = 'UNIT-3149';
const CAMPAIGN_ID = 'UNITCAMP-fall';
const PAGE = { limit: REPORT_DEFAULT_PAGE_SIZE };
const WATERMARK_PAGE = { limit: REPORT_MAX_PAGE_SIZE };

configure({ asyncUtilTimeout: 15000 });

beforeEach(() => {
  vi.stubGlobal('crypto', { randomUUID: () => 'test-idem' });
});

function connection(field: string, items: readonly unknown[], nextCursor: string | null = null) {
  return { [field]: { items, pageInfo: { endCursor: nextCursor, hasNextPage: nextCursor !== null } } };
}

function read(query: unknown, variables: Record<string, unknown>, data: unknown) {
  return { request: { query, variables }, result: { data } };
}

const DEVON = 'PROFILE#devon';
const IVO = 'PROFILE#ivo';
const CAMPAIGN_DEVON = 'CAMPAIGN#devon';
const CAMPAIGN_IVO = 'CAMPAIGN#ivo';

const rosterRows = [
  membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: DEVON, campaignId: CAMPAIGN_DEVON, scoutName: 'Devon Scout', campaignName: 'Devon Fall', status: 'ACTIVE', joinedAt: '2026-01-06T15:00:00Z', removedAt: null, version: 2 }),
  membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: IVO, campaignId: CAMPAIGN_IVO, scoutName: 'Ivo Scout', campaignName: 'Ivo Fall', status: 'ACTIVE', joinedAt: '2026-01-06T15:00:00Z', removedAt: null, version: 4 }),
];

const orderLine = (orderId: string, profileId: string, campaignId: string, subtotalCents: number, unitCampaignId = CAMPAIGN_ID) => ({
  __typename: 'AdminOrderLineFact',
  orderId,
  campaignId,
  profileId,
  unitId: UNIT_ID,
  unitCampaignId,
  customerName: 'Rosa Buyer',
  customerPhone: null,
  customerAddress: null,
  productId: 'PROD#cheese',
  productName: 'Cheese',
  lineItemId: `${orderId}-1`,
  quantity: subtotalCents / 1000,
  fulfilledQuantity: 0,
  pricePerUnitCents: 1000,
  subtotalCents,
  orderTotalCents: subtotalCents,
  paymentMethod: 'CASH',
  orderDate: '2026-03-01T18:30:00Z',
  fulfillmentVersion: 0,
});

const orderLineRows = [
  orderLine('ORD-1', DEVON, CAMPAIGN_DEVON, 6000),
  orderLine('ORD-2', IVO, CAMPAIGN_IVO, 3000),
  orderLine('ORD-3', IVO, CAMPAIGN_IVO, 2000),
];

const creditRow = (allocationId: string, profileId: string, campaignId: string, status: string, amountCents: number) => ({
  __typename: 'ScoutSalesAllocation',
  allocationId,
  finalizationId: `FINAL#${allocationId}`,
  versionNumber: 1,
  showAndSellId: 'SS-1',
  unitCampaignId: CAMPAIGN_ID,
  campaignId,
  profileId,
  actualMinutes: 90,
  baseAmountCents: amountCents,
  roundingCreditCents: 0,
  amountCents,
  status,
});

const creditRows = [
  creditRow('ALLOC-1', DEVON, CAMPAIGN_DEVON, 'APPROVED', 1200),
  creditRow('ALLOC-2', DEVON, CAMPAIGN_DEVON, 'SUSPENDED', 500),
  creditRow('ALLOC-3', DEVON, CAMPAIGN_DEVON, 'SUPERSEDED', 300),
];

const pendingRow = (campaignId: string, profileId: string, pendingAmountCents: number) => ({
  __typename: 'ParticipantPendingAllocation',
  showAndSellId: 'SS-2',
  unitCampaignId: CAMPAIGN_ID,
  campaignId,
  profileId,
  pendingAmountCents,
  eventVersion: 3,
  computedAt: '2026-03-05T15:00:00Z',
});

function sellerReadMocks(overrides: { orderLines?: unknown[]; secondPage?: unknown[]; cursor?: string | null } = {}) {
  const first = overrides.orderLines ?? [orderLineRows[0]];
  const second = overrides.secondPage ?? orderLineRows.slice(1);
  const cursor = overrides.cursor === undefined ? 'lines-2' : overrides.cursor;
  const walkReads = () => [
    read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: PAGE }, connection('unitCampaignRoster', rosterRows)),
    read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignOrderLines', first, cursor)),
    read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: { ...PAGE, cursor: 'lines-2' } }, connection('unitCampaignOrderLines', second)),
    read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignCreditAllocations', creditRows)),
    read(
      LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS,
      { unitCampaignId: CAMPAIGN_ID, page: PAGE },
      connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_DEVON, DEVON, 250), pendingRow(CAMPAIGN_IVO, IVO, 150)]),
    ),
  ];
  const verifyReads = () => [
    read(LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: WATERMARK_PAGE }, connection('unitCampaignRoster', rosterRows)),
    read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', first, cursor)),
    read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: { ...WATERMARK_PAGE, cursor: 'lines-2' } }, connection('unitCampaignOrderLines', second)),
    read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignCreditAllocations', creditRows)),
    read(
      LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
      { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE },
      connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_DEVON, DEVON, 250), pendingRow(CAMPAIGN_IVO, IVO, 150)]),
    ),
  ];
  return [...walkReads(), ...verifyReads()];
}

function renderSellers(mocks: unknown[]) {
  render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/sellers`]}>
        <Routes>
          <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/sellers" element={<SellerReportPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

function gateMock() {
  return read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) });
}

function assemblerInput(): SellerReportInput {
  return {
    unitCampaignId: CAMPAIGN_ID,
    orderLines: orderLineRows.map((row) => ({
      orderId: row.orderId,
      lineItemId: row.lineItemId,
      campaignId: row.campaignId,
      profileId: row.profileId,
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      productName: row.productName,
      quantity: row.quantity,
      fulfilledQuantity: row.fulfilledQuantity,
      subtotalCents: row.subtotalCents,
      orderDate: row.orderDate,
    })),
    creditRows: creditRows.map((row) => ({
      allocationId: row.allocationId,
      finalizationId: row.finalizationId,
      versionNumber: row.versionNumber,
      showAndSellId: row.showAndSellId,
      unitCampaignId: row.unitCampaignId,
      campaignId: row.campaignId,
      profileId: row.profileId,
      actualMinutes: row.actualMinutes,
      baseAmountCents: row.baseAmountCents,
      roundingCreditCents: row.roundingCreditCents,
      amountCents: row.amountCents,
      status: row.status,
    })),
    pendingAllocations: [
      { showAndSellId: 'SS-2', unitCampaignId: CAMPAIGN_ID, campaignId: CAMPAIGN_DEVON, profileId: DEVON, pendingAmountCents: 250 },
      { showAndSellId: 'SS-2', unitCampaignId: CAMPAIGN_ID, campaignId: CAMPAIGN_IVO, profileId: IVO, pendingAmountCents: 150 },
    ],
    roster: rosterRows.map((row) => ({
      unitCampaignId: row.unitCampaignId,
      campaignId: row.campaignId,
      profileId: row.profileId,
      scoutName: row.scoutName,
      campaignName: row.campaignName,
      status: row.status,
      joinedAt: row.joinedAt,
      removedAt: row.removedAt,
    })),
  };
}

function sellerOf(rows: readonly ReportRowData[], profileId: string, campaignId: string): ReportRowData {
  const row = rows.find((candidate) => candidate.profileId === profileId && candidate.campaignId === campaignId);
  if (row === undefined) throw new Error(`no seller row for ${profileId} under ${campaignId}`);
  return row;
}

describe('SellerReportPage', () => {
  it('renders the report subtitle without internal requirement codes', async () => {
    renderSellers([gateMock(), ...sellerReadMocks()]);

    await screen.findByTestId('sellers-table');
    expect(
      screen.getByText('Fall Popcorn — each Scout Campaign and Scout, with sales, credit by state, and the approved-only total'),
    ).toBeInTheDocument();
  });

  it('prints the assembler’s figures, including SPLIT-08’s approved-only total', async () => {
    renderSellers([gateMock(), ...sellerReadMocks()]);

    const table = await screen.findByTestId('sellers-table');
    const expected = assembleSellerReport(assemblerInput(), { filters: [], generatedAt: 'unused', sourceVersions: {} });
    const devon = sellerOf(expected.sellers.rows, DEVON, CAMPAIGN_DEVON);
    const ivo = sellerOf(expected.sellers.rows, IVO, CAMPAIGN_IVO);

    expect(within(table).getByText('Devon Scout')).toBeInTheDocument();
    expect(devon.individualSalesCents).toBe(6000);
    expect(devon.approvedAllocationCents).toBe(1200);
    expect(devon.suspendedAllocationCents).toBe(500);
    expect(devon.supersededAllocationCents).toBe(300);
    expect(devon.pendingAllocationCents).toBe(250);
    expect(devon.totalApprovedSalesCents).toBe(7200);
    expect(ivo.totalApprovedSalesCents).toBe(5000);

    for (const total of expected.sellers.totals) {
      expect(within(table).getByTestId(`sellers-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
    }
    const lines = screen.getByTestId('lines-table');
    for (const total of expected.orderLines.totals) {
      expect(within(lines).getByTestId(`lines-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
    }
    expect(screen.getByTestId('report-scope')).toHaveTextContent(CAMPAIGN_ID);
    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('credit:ALLOC-1:APPROVED v1');
    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('orderLine:ORD-1:ORD-1-1 v0');
    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('Assembled from 10 source records');
    expect(screen.getByTestId('report-csv')).toBeEnabled();
  });

  it('keeps one rejoined Scout as one seller, holding the sales of both intervals', async () => {
    renderSellers([gateMock(), ...sellerReadMocks()]);

    const table = await screen.findByTestId('sellers-table');
    const expected = assembleSellerReport(assemblerInput(), { filters: [], generatedAt: 'unused', sourceVersions: {} });
    const ivoRows = expected.sellers.rows.filter((row) => row.profileId === IVO);

    expect(ivoRows).toHaveLength(1);
    expect(ivoRows[0].orderLineCount).toBe(2);
    expect(ivoRows[0].individualSalesCents).toBe(5000);
    expect(ivoRows[0].membershipState).toBe('ACTIVE');
    expect(within(table).getAllByText('Ivo Scout')).toHaveLength(1);
  });

  it('groups by originating scope: one Scout under two Scout Campaigns is two rows', async () => {
    renderSellers([
      gateMock(),
      ...sellerReadMocks({
        orderLines: [orderLine('ORD-1', DEVON, CAMPAIGN_DEVON, 6000), orderLine('ORD-9', DEVON, 'CAMPAIGN#other', 4000)],
        secondPage: [],
        cursor: null,
      }),
    ]);

    const table = await screen.findByTestId('sellers-table');
    const expected = assembleSellerReport(
      {
        ...assemblerInput(),
        orderLines: [
          ...assemblerInput().orderLines.slice(0, 1),
          {
            orderId: 'ORD-9',
            lineItemId: 'ORD-9-1',
            campaignId: 'CAMPAIGN#other',
            profileId: DEVON,
            unitCampaignId: CAMPAIGN_ID,
            productId: 'PROD#cheese',
            productName: 'Cheese',
            quantity: 4,
            fulfilledQuantity: 0,
            subtotalCents: 4000,
            orderDate: '2026-03-01T18:30:00Z',
          },
        ],
      },
      { filters: [], generatedAt: 'unused', sourceVersions: {} },
    );

    const devonRows = expected.sellers.rows.filter((row) => row.profileId === DEVON);
    expect(devonRows.map((row) => row.campaignId).sort()).toEqual([CAMPAIGN_DEVON, 'CAMPAIGN#other'].sort());
    expect(within(table).getAllByTestId(/^sellers-row-\d+/)).toHaveLength(expected.sellers.rows.length);
    expect(within(table).getAllByText('UNKNOWN')).toHaveLength(1);
    expect(within(table).getAllByText(DEVON).length).toBeGreaterThanOrEqual(2);
  }, 60000);
  it('refuses, rather than attributes, an Order line whose origin is another campaign', async () => {
    renderSellers([
      gateMock(),
      ...sellerReadMocks({ orderLines: [orderLine('ORD-1', DEVON, CAMPAIGN_DEVON, 6000, 'UNITCAMP-someone-else')], secondPage: [], cursor: null }),
    ]);

    const waiting = await screen.findByText(/belongs to unitCampaignId UNITCAMP-someone-else/);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    expect(screen.queryByTestId('sellers-table')).toBeNull();
    expect(screen.getByTestId('report-csv')).toBeDisabled();
  }, 60000);

  it('reads pending shares via one paginated unitCampaignPendingAllocations query per walk pass', async () => {
    const walkReads = () => [
      read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: PAGE }, connection('unitCampaignRoster', rosterRows)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignOrderLines', orderLineRows)),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignCreditAllocations', creditRows)),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_DEVON, DEVON, 250)], 'pending-2')),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: { ...PAGE, cursor: 'pending-2' } }, connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_IVO, IVO, 150)])),
    ];
    const verifyReads = () => [
      read(LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: WATERMARK_PAGE }, connection('unitCampaignRoster', rosterRows)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', orderLineRows)),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignCreditAllocations', creditRows)),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_DEVON, DEVON, 250)], 'pending-2')),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: { ...WATERMARK_PAGE, cursor: 'pending-2' } }, connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_IVO, IVO, 150)])),
    ];
    renderSellers([gateMock(), ...walkReads(), ...verifyReads()]);

    const table = await screen.findByTestId('sellers-table');
    expect(within(table).getByText('Devon Scout')).toBeInTheDocument();
    expect(within(table).getByText('Ivo Scout')).toBeInTheDocument();
    const expected = assembleSellerReport(assemblerInput(), { filters: [], generatedAt: 'unused', sourceVersions: {} });
    expect(sellerOf(expected.sellers.rows, DEVON, CAMPAIGN_DEVON).pendingAllocationCents).toBe(250);
    expect(sellerOf(expected.sellers.rows, IVO, CAMPAIGN_IVO).pendingAllocationCents).toBe(150);
    expect(sellerOf(expected.sellers.rows, IVO, CAMPAIGN_IVO).totalApprovedSalesCents).toBe(5000);
  });

  it('says what the identity check folded, so the report reconciles against a raw export', async () => {
    renderSellers([gateMock(), ...sellerReadMocks()]);

    await screen.findByTestId('sellers-table');
    expect(screen.getByTestId('report-deduplication')).toHaveTextContent('Folded 0 repeated Order line(s)');
    expect(screen.getByTestId('report-deduplication')).toHaveTextContent('0 Order line(s) carry no stable line id');
  }, 60000);

  it('refuses a connection that answered the same Order line twice, instead of counting it once and moving on', async () => {
    renderSellers([
      gateMock(),
      ...sellerReadMocks({ orderLines: [orderLineRows[0], orderLineRows[1]], secondPage: [orderLineRows[1]], cursor: 'lines-2' }),
    ]);

    const waiting = await screen.findByTestId('report-waiting');
    await waitFor(() => expect(within(waiting).getByText(/twice/i)).toBeInTheDocument());
    expect(screen.queryByTestId('sellers-table')).toBeNull();
    expect(screen.getByTestId('report-csv')).toBeDisabled();
  }, 60000);

  it('refuses a connection that answered the same pending share twice, instead of folding it', async () => {
    const walkReads = () => [
      read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: PAGE }, connection('unitCampaignRoster', rosterRows)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignOrderLines', orderLineRows)),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignCreditAllocations', creditRows)),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_DEVON, DEVON, 250)], 'pending-2')),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: { ...PAGE, cursor: 'pending-2' } }, connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_DEVON, DEVON, 250)])),
    ];
    renderSellers([gateMock(), ...walkReads()]);

    const waiting = await screen.findByTestId('report-waiting');
    await waitFor(() => expect(within(waiting).getByText(/A row appeared twice/i)).toBeInTheDocument());
    expect(screen.queryByTestId('sellers-table')).toBeNull();
    expect(screen.getByTestId('report-csv')).toBeDisabled();
  }, 60000);

  it('does not treat same-event pending shares on different Scout Campaigns as the same row', async () => {
    const shared = pendingRow(CAMPAIGN_DEVON, DEVON, 200);
    const otherCampaign = { ...shared, campaignId: CAMPAIGN_IVO, pendingAmountCents: 300 };
    const walkReads = () => [
      read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: PAGE }, connection('unitCampaignRoster', rosterRows)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignOrderLines', orderLineRows)),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignCreditAllocations', creditRows)),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignPendingAllocations', [shared], 'pending-2')),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: { ...PAGE, cursor: 'pending-2' } }, connection('unitCampaignPendingAllocations', [otherCampaign])),
    ];
    const verifyReads = () => [
      read(LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: WATERMARK_PAGE }, connection('unitCampaignRoster', rosterRows)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', orderLineRows)),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignCreditAllocations', creditRows)),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignPendingAllocations', [shared], 'pending-2')),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: { ...WATERMARK_PAGE, cursor: 'pending-2' } }, connection('unitCampaignPendingAllocations', [otherCampaign])),
    ];
    renderSellers([gateMock(), ...walkReads(), ...verifyReads()]);

    await screen.findByTestId('sellers-table');
    expect(screen.getByTestId('report-deduplication')).toHaveTextContent('0 repeated pending share(s)');
  }, 60000);
  it('counts a line written before stable line ids without folding it', async () => {
    const legacy = { ...orderLineRows[0], lineItemId: null };
    renderSellers([gateMock(), ...sellerReadMocks({ orderLines: [legacy], secondPage: [], cursor: null })]);

    await screen.findByTestId('sellers-table');
    expect(screen.getByTestId('report-deduplication')).toHaveTextContent('1 Order line(s) carry no stable line id');
    expect(screen.getByTestId('sellers-cell-orderLineCount-0')).toHaveTextContent('1');
  }, 60000);

  it('loads two legacy lines for the same product on one Order and reports both', async () => {
    const first = { ...orderLine('ORD-legacy', DEVON, CAMPAIGN_DEVON, 3000), lineItemId: null };
    const second = { ...orderLine('ORD-legacy', DEVON, CAMPAIGN_DEVON, 2000), lineItemId: null };
    renderSellers([gateMock(), ...sellerReadMocks({ orderLines: [first, second], secondPage: [], cursor: null })]);

    const table = await screen.findByTestId('sellers-table');
    expect(within(table).getByTestId('sellers-cell-orderLineCount-0')).toHaveTextContent('2');
    expect(within(table).getByTestId('sellers-cell-individualSalesCents-0')).toHaveTextContent('$50.00');
    expect(within(table).getByTestId('sellers-cell-totalApprovedSalesCents-0')).toHaveTextContent('$62.00');
    expect(screen.getAllByTestId(/^lines-row-\d+$/)).toHaveLength(2);
    expect(screen.getByTestId('report-deduplication')).toHaveTextContent('2 Order line(s) carry no stable line id');
  }, 60000);

  it('refuses the walk when a date-only edit moves an already-read legacy Order behind the cursor', async () => {
    const pageOneA = { ...orderLine('ORD-A', DEVON, CAMPAIGN_DEVON, 3000), lineItemId: null, orderDate: '2026-03-05T18:30:00Z' };
    const pageOneB = { ...orderLine('ORD-B', IVO, CAMPAIGN_IVO, 2000), orderDate: '2026-03-01T18:30:00Z' };
    const movedA = { ...pageOneA, orderDate: '2026-02-01T18:30:00Z' };
    renderSellers([
      gateMock(),
      read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: PAGE }, connection('unitCampaignRoster', rosterRows)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignOrderLines', [pageOneA, pageOneB], 'lines-2')),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: { ...PAGE, cursor: 'lines-2' } }, connection('unitCampaignOrderLines', [movedA])),
      // Sibling credit and pending reads run in parallel under mapBounded.
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignCreditAllocations', creditRows)),
      read(
        LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS,
        { unitCampaignId: CAMPAIGN_ID, page: PAGE },
        connection('unitCampaignPendingAllocations', [pendingRow(CAMPAIGN_DEVON, DEVON, 250), pendingRow(CAMPAIGN_IVO, IVO, 150)]),
      ),
      ...sellerReadMocks({ orderLines: [pageOneB, movedA], secondPage: [], cursor: null }),
    ]);

    const waiting = await screen.findByTestId('report-waiting');
    await waitFor(() => expect(within(waiting).getByText(/ORD-A changed its date while the report was loading/)).toBeInTheDocument());
    expect(screen.queryByTestId('sellers-table')).toBeNull();
    expect(screen.getByTestId('report-csv')).toBeDisabled();

    await userEvent.click(screen.getByTestId('report-retry'));
    expect(await screen.findByTestId('sellers-table')).toBeInTheDocument();
    expect(screen.getByTestId('sellers-total-individualSalesCents')).toHaveTextContent('$50.00');
    expect(screen.getAllByTestId(/^lines-row-\d+$/)).toHaveLength(2);
    expect(screen.getByTestId('report-csv')).toBeEnabled();
  }, 60000);

  it('refuses to report on a campaign that is not the caller’s, without redirecting', async () => {
    renderSellers([read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: null }), ...sellerReadMocks()]);

    expect(await screen.findByText('This campaign is not yours, or it no longer exists.')).toBeInTheDocument();
    expect(screen.queryByTestId('sellers-table')).toBeNull();
  });
});
