
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { configure, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloClient, ApolloLink, InMemoryCache, Observable, type FetchResult } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { InventoryReportPage } from '../src/pages/InventoryReportPage';
import { WeOweReportPage } from '../src/pages/WeOweReportPage';
import {
  GET_INVENTORY_POSITION_WATERMARKS,
  GET_INVENTORY_POSITIONS,
  GET_SCOUT_CUSTODY_BALANCE_WATERMARKS,
  GET_SCOUT_CUSTODY_BALANCES,
  GET_UNIT,
  GET_UNIT_CAMPAIGN,
  GET_UNIT_CAMPAIGN_CATALOG,
  GET_WE_OWE_OBLIGATION,
  LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS,
  LIST_UNIT_CAMPAIGN_ORDER_LINES,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_WE_OWE_OBLIGATION_WATERMARKS,
  LIST_WE_OWE_OBLIGATIONS,
} from '../src/lib/graphql';
import { assembleInventoryReport, type InventoryReportInput } from '../src/lib/inventoryReport';
import { assembleWeOweReport, type WeOweFulfillmentFact, type WeOweObligationFact } from '../src/lib/weOweReport';
import { formatCell } from '../src/lib/reportModel';
import { REPORT_DEFAULT_PAGE_SIZE, REPORT_MAX_PAGE_SIZE } from '../src/lib/reportLoader';
import { campaignFixture, catalogViewFixture, membershipFixture, unitFixture } from './helpers/unitFixtures';
import { chooseOptionByName } from './helpers/unitUi';

const UNIT_ID = 'UNIT-3149';
const CAMPAIGN_ID = 'UNITCAMP-fall';
const PAGE = { limit: REPORT_DEFAULT_PAGE_SIZE };
const WATERMARK_PAGE = { limit: REPORT_MAX_PAGE_SIZE };

configure({ asyncUtilTimeout: 15000 });

beforeEach(() => {
  vi.stubGlobal('crypto', { randomUUID: () => 'test-idem' });
});

const balance = (productId: string, kernel: number, onOrder: number, version = 1) => ({
  __typename: 'InventoryPosition',
  unitCampaignId: CAMPAIGN_ID,
  productId,
  kernelPhysicalQty: kernel,
  soldInPossessionQty: 0,
  councilOnOrderQty: onOrder,
  version,
  createdAt: '2026-01-05T15:00:00Z',
  updatedAt: '2026-01-05T15:00:00Z',
  sellableKernelQty: kernel,
  assignedOpenQty: 0,
  unassignedKernelQty: kernel,
  assignmentOverageQty: 0,
  withScoutQty: 0,
  totalUnitOwnedUndeliveredQty: kernel,
});

const custody = (productId: string, profileId: string, withScoutQty: number, version = 1) => ({
  __typename: 'ScoutCustodyBalance',
  unitCampaignId: CAMPAIGN_ID,
  productId,
  profileId,
  campaignId: 'CAMPAIGN-devon',
  withScoutQty,
  version,
  createdAt: '2026-01-05T15:00:00Z',
  updatedAt: '2026-01-05T15:00:00Z',
});

const allocation = (productId: string, showAndSellId: string, allocatedQty: number, soldQty: number, version = 1) => ({
  __typename: 'ShowAndSellAllocation',
  unitCampaignId: CAMPAIGN_ID,
  productId,
  showAndSellId,
  startAt: '2026-03-01T18:00:00Z',
  endAt: '2026-03-01T20:00:00Z',
  status: 'OPEN',
  allocatedQty,
  soldQty,
  releasedQty: 0,
  remainingQty: allocatedQty - soldQty,
  version,
  createdAt: '2026-01-05T15:00:00Z',
  updatedAt: '2026-01-05T15:00:00Z',
});

const obligation = (weOweId: string, productId: string, quantities: { originalQty: number; fulfilledQty: number; cancelledQty: number; reservedQty: number }, version = 1) => ({
  __typename: 'WeOweObligation',
  weOweId,
  unitCampaignId: CAMPAIGN_ID,
  showAndSellId: 'SS-1',
  saleId: `SALE-${weOweId}`,
  lineItemId: `LINE-${weOweId}`,
  buyerName: 'Rosa Buyer',
  productId,
  productNameSnapshot: productId === 'PROD#cheese' ? 'Cheese' : 'Caramel',
  ...quantities,
  remainingQty: quantities.originalQty - quantities.fulfilledQty - quantities.cancelledQty,
  uncoveredQty: 0,
  valueCentsSnapshot: quantities.originalQty * 1000,
  status: 'OPEN',
  closeReason: null,
  version,
  createdAt: '2026-01-05T15:00:00Z',
  closedAt: null,
});

const orderLine = (orderId: string, productId: string, quantity: number, fulfilledQuantity: number) => ({
  __typename: 'AdminOrderLineFact',
  orderId,
  campaignId: 'CAMPAIGN-devon',
  profileId: 'PROFILE-devon',
  unitId: UNIT_ID,
  unitCampaignId: CAMPAIGN_ID,
  customerName: 'Rosa Buyer',
  customerPhone: null,
  customerAddress: null,
  productId,
  productName: productId === 'PROD#cheese' ? 'Cheese' : 'Caramel',
  lineItemId: `${orderId}-1`,
  quantity,
  fulfilledQuantity,
  pricePerUnitCents: 1000,
  subtotalCents: quantity * 1000,
  orderTotalCents: quantity * 1000,
  paymentMethod: 'CASH',
  orderDate: '2026-03-01T18:30:00Z',
  fulfillmentVersion: 1,
});

function connection(field: string, items: readonly unknown[], nextCursor: string | null = null) {
  return {
    [field]: {
      items,
      pageInfo: { endCursor: nextCursor, hasNextPage: nextCursor !== null },
    },
  };
}

function read(query: unknown, variables: Record<string, unknown>, data: unknown) {
  return { request: { query, variables }, result: { data } };
}

function readError(query: unknown, variables: Record<string, unknown>) {
  return { request: { query, variables }, error: new Error('the network went away') };
}

const zeroPosition = (productId: string) => ({
  __typename: 'InventoryPosition',
  unitCampaignId: CAMPAIGN_ID,
  productId,
  kernelPhysicalQty: 0,
  soldInPossessionQty: 0,
  councilOnOrderQty: 0,
  version: 0,
  createdAt: null,
  updatedAt: null,
  sellableKernelQty: 0,
  assignedOpenQty: 0,
  unassignedKernelQty: 0,
  assignmentOverageQty: 0,
  withScoutQty: 0,
  totalUnitOwnedUndeliveredQty: 0,
});

function inventoryReadMocks(
  overrides: { balances?: unknown[]; balancesCursor?: string | null; orderLine?: unknown[]; productIds?: readonly string[] } = {},
) {
  const balances = overrides.balances ?? [balance('PROD#cheese', 30, 4, 3)];
  const balancesNext = overrides.balancesCursor === undefined ? null : overrides.balancesCursor;
  const orderLines = overrides.orderLine ?? [orderLine('ORD-1', 'PROD#cheese', 6, 2)];
  const pass = () => [
    read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: overrides.productIds, page: PAGE }, connection('inventoryPositions', balances, balancesNext)),
    read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('scoutCustodyBalances', [custody('PROD#cheese', 'PROFILE-devon', 10, 2)])),
    read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('eventInventoryAllocations', [allocation('PROD#cheese', 'SS-1', 8, 2)])),
    read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('weOweObligations', [obligation('OWE-1', 'PROD#cheese', { originalQty: 5, fulfilledQty: 1, cancelledQty: 0, reservedQty: 1 })])),
    read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('unitCampaignOrderLines', orderLines)),
  ];
  const verifyPass = () => [
    read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds: overrides.productIds, page: WATERMARK_PAGE }, connection('inventoryPositions', balances, balancesNext)),
    read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('scoutCustodyBalances', [custody('PROD#cheese', 'PROFILE-devon', 10, 2)])),
    read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [allocation('PROD#cheese', 'SS-1', 8, 2)])),
    read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('weOweObligations', [obligation('OWE-1', 'PROD#cheese', { originalQty: 5, fulfilledQty: 1, cancelledQty: 0, reservedQty: 1 })])),
    read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', orderLines)),
  ];
  return [...pass(), ...verifyPass()];
}

function contextMocks() {
  return [
    read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
    read(GET_UNIT, { unitId: UNIT_ID }, { unit: unitFixture({ unitId: UNIT_ID, councilNeedBasis: 'AFTER_ASSIGNMENTS' }) }),
    read(GET_UNIT_CAMPAIGN_CATALOG, { unitCampaignId: CAMPAIGN_ID }, { unitCampaignCatalog: catalogViewFixture() }),
    read(
      LIST_UNIT_CAMPAIGN_ROSTER,
      { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100 } },
      connection('unitCampaignRoster', [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: 'PROFILE-devon', scoutName: 'Devon Scout' })]),
    ),
  ];
}

function renderInventory(mocks: unknown[], path = `/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/inventory`) {
  render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/inventory" element={<InventoryReportPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

function assemblerInput(rows: { balances?: unknown[]; orderLines?: unknown[] } = {}): InventoryReportInput {
  return {
    unitCampaignId: CAMPAIGN_ID,
    balances: (rows.balances ?? [balance('PROD#cheese', 30, 4, 3)]) as never,
    custody: [custody('PROD#cheese', 'PROFILE-devon', 10, 2)] as never,
    allocations: [allocation('PROD#cheese', 'SS-1', 8, 2)] as never,
    obligations: [obligation('OWE-1', 'PROD#cheese', { originalQty: 5, fulfilledQty: 1, cancelledQty: 0, reservedQty: 1 })] as never,
    orderLines: (rows.orderLines ?? [orderLine('ORD-1', 'PROD#cheese', 6, 2)]) as never,
    primaryBasis: 'AFTER_ASSIGNMENTS',
    productNames: { 'PROD#cheese': 'Cheese', 'PROD#caramel': 'Caramel' },
    scoutNames: { 'PROFILE-devon': 'Devon Scout' },
  };
}

describe('InventoryReportPage', () => {
  it('prints the assembler’s totals, rows, and self-description once every page arrived', async () => {
    const balances = [balance('PROD#cheese', 30, 4, 3), balance('PROD#caramel', 12, 0, 1)];
    renderInventory([
      ...contextMocks(),
      ...inventoryReadMocks({ balances: [balances[0]], balancesCursor: 'bal-2' }),
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: { ...PAGE, cursor: 'bal-2' } }, connection('inventoryPositions', [balances[1]])),
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: { ...WATERMARK_PAGE, cursor: 'bal-2' } }, connection('inventoryPositions', [balances[1]])),
    ]);

    const table = await screen.findByTestId('inventory-table');
    const expected = assembleInventoryReport(assemblerInput({ balances }), { filters: [], generatedAt: 'unused', sourceVersions: {} });

    for (const total of expected.table.totals) {
      expect(within(table).getByTestId(`inventory-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
    }
    for (const total of expected.custody.totals) {
      expect(within(screen.getByTestId('custody-table')).getByTestId(`custody-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
    }

    expect(within(table).getByTestId(`inventory-cell-productName-${String(expected.table.rows.length - 1)}`)).toHaveTextContent(expected.table.rows[expected.table.rows.length - 1].productName);
    expect(screen.getByTestId('custody-table')).toHaveTextContent('Devon Scout');

    expect(screen.getByTestId('report-scope')).toHaveTextContent(CAMPAIGN_ID);
    expect(screen.getByTestId('report-filters')).toHaveTextContent('No filters');
    expect(screen.getByTestId('report-generated-at')).toHaveTextContent(/^Last updated \d{4}-\d{2}-\d{2}T/);
    expect(screen.getByTestId('report-meta')).not.toHaveTextContent('balance:UNITCAMP-fall:PROD#cheese');
    expect(screen.getByTestId('report-council-need-basis')).toHaveTextContent('after-assignments need');
    expect(screen.getByTestId('report-csv')).toBeEnabled();
    expect(screen.getByRole('link', { name: 'Campaign' })).toHaveAttribute(
      'href',
      `/show-sell/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}?tab=reports`,
    );
  }, 60000);

  it('loads two legacy lines for the same product on one Order and sums both in demand', async () => {
    const legacy = [
      { ...orderLine('ORD-legacy', 'PROD#cheese', 6, 2), lineItemId: null },
      { ...orderLine('ORD-legacy', 'PROD#cheese', 3, 1), lineItemId: null },
    ];
    renderInventory([...contextMocks(), ...inventoryReadMocks({ orderLine: legacy })]);

    const table = await screen.findByTestId('inventory-table');
    expect(within(table).getByTestId('inventory-total-orderDemandQty')).toHaveTextContent('6');
    expect(within(table).getByTestId('inventory-cell-orderDemandQty-0')).toHaveTextContent('6');
  }, 60000);

  it('refuses an Order line that names no Unit Campaign, rather than inventing one', async () => {
    const unattributed = { ...orderLine('ORD-legacy', 'PROD#caramel', 3, 0), unitCampaignId: null };
    renderInventory([...contextMocks(), ...inventoryReadMocks({ orderLine: [orderLine('ORD-1', 'PROD#cheese', 6, 2), unattributed] })]);

    const waiting = await screen.findByText(/names no unitCampaignId|unitCampaignId=missing/i);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    expect(screen.queryByTestId('inventory-table')).toBeNull();
    expect(screen.getByTestId('report-csv')).toBeDisabled();
  }, 60000);

  it('refuses to walk a report whose Scout roster could not be read to its end', async () => {
    renderInventory([
      ...contextMocks().slice(0, 3),
      read(
        LIST_UNIT_CAMPAIGN_ROSTER,
        { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100 } },
        connection(
          'unitCampaignRoster',
          [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: 'PROFILE-devon', scoutName: 'Devon Scout' })],
          'roster-2',
        ),
      ),
      readError(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { ...PAGE, cursor: 'roster-2' } }),
      ...inventoryReadMocks(),
    ]);

    const alert = await screen.findByTestId('report-names-failure');
    expect(alert.textContent).toContain('roster could not be read to its end');
    expect(screen.queryByTestId('inventory-table')).toBeNull();
    expect(screen.getByTestId('report-names-retry')).toBeEnabled();
  }, 60000);

  it('reads the Scout roster to its end when the names are tried again', async () => {
    const rosterPage1 = (cursor: string) =>
      read(
        LIST_UNIT_CAMPAIGN_ROSTER,
        { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100 } },
        connection(
          'unitCampaignRoster',
          [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: 'PROFILE-devon', scoutName: 'Devon Scout' })],
          cursor,
        ),
      );
    const rosterPage2 = read(
      LIST_UNIT_CAMPAIGN_ROSTER,
      { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100, cursor: 'roster-2' } },
      connection(
        'unitCampaignRoster',
        [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: 'PROFILE-ivo', scoutName: 'Ivo Scout' })],
      ),
    );
    renderInventory([
      ...contextMocks().slice(0, 3),
      rosterPage1('roster-2'),
      readError(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100, cursor: 'roster-2' } }),
      read(GET_UNIT_CAMPAIGN_CATALOG, { unitCampaignId: CAMPAIGN_ID }, { unitCampaignCatalog: catalogViewFixture() }),
      rosterPage1('roster-2'),
      rosterPage2,
      ...inventoryReadMocks(),
      ...inventoryReadMocks(),
    ]);

    await screen.findByTestId('report-names-failure');
    const user = userEvent.setup();
    await user.click(screen.getByTestId('report-names-retry'));

    expect(await screen.findByTestId('inventory-table')).toBeInTheDocument();
    expect(screen.queryByTestId('report-names-failure')).toBeNull();
  }, 60000);

  it('says the same thing when the names are tried again and still cannot finish', async () => {
    const shortContinuation = { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100, cursor: 'roster-2' } };
    renderInventory([
      ...contextMocks().slice(0, 3),
      read(
        LIST_UNIT_CAMPAIGN_ROSTER,
        { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100 } },
        connection(
          'unitCampaignRoster',
          [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: 'PROFILE-devon', scoutName: 'Devon Scout' })],
          'roster-2',
        ),
      ),
      readError(LIST_UNIT_CAMPAIGN_ROSTER, shortContinuation),
      read(GET_UNIT_CAMPAIGN_CATALOG, { unitCampaignId: CAMPAIGN_ID }, { unitCampaignCatalog: catalogViewFixture() }),
      read(
        LIST_UNIT_CAMPAIGN_ROSTER,
        { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100 } },
        connection(
          'unitCampaignRoster',
          [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: 'PROFILE-devon', scoutName: 'Devon Scout' })],
          'roster-2',
        ),
      ),
      readError(LIST_UNIT_CAMPAIGN_ROSTER, shortContinuation),
    ]);

    const before = await screen.findByTestId('report-names-failure');
    const reason = before.textContent;
    await userEvent.click(screen.getByTestId('report-names-retry'));

    expect(await screen.findByTestId('report-names-failure')).toHaveTextContent(reason as string);
    expect(screen.queryByTestId('inventory-table')).toBeNull();
    expect(screen.getByTestId('report-names-retry')).toBeEnabled();
  }, 60000);

  it('refuses a row that belongs to another campaign, and keeps the downloads shut', async () => {
    renderInventory([...contextMocks(), ...inventoryReadMocks({ balances: [balance('PROD#cheese', 30, 4, 3), { ...balance('PROD#caramel', 5, 0, 1), unitCampaignId: 'UNITCAMP-someone-else' }] })]);

    const waiting = await screen.findByText(/belongs to unitCampaignId UNITCAMP-someone-else/);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    expect(screen.queryByTestId('inventory-table')).toBeNull();
    expect(screen.getByTestId('report-csv')).toBeDisabled();
    expect(screen.getByTestId('report-retry')).toBeEnabled();
  }, 60000);

  it('offers the same walk again when a page failed, and reports on the retry', async () => {
    const attempts = [
      readError(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }),
      readError(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }),
      readError(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }),
    ];
    const firstWalk = inventoryReadMocks().slice(0, 4);
    const secondWalk = inventoryReadMocks();
    renderInventory([...contextMocks(), ...firstWalk, ...attempts, ...secondWalk]);

    const waiting = await screen.findByText(/Could not load the report\. Please reload and try again\./);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    expect(waiting.textContent).not.toContain('the network went away');
    expect(screen.getByTestId('report-csv')).toBeDisabled();

    const user = userEvent.setup();
    await user.click(screen.getByTestId('report-retry'));
    expect(await screen.findByTestId('inventory-table')).toBeInTheDocument();
    expect(screen.getByTestId('report-csv')).toBeEnabled();
  }, 60000);

  it('refresh reads the records again and updates the figures without dumping version keys', async () => {
    renderInventory([...contextMocks(), ...inventoryReadMocks(), ...inventoryReadMocks({ balances: [balance('PROD#cheese', 45, 4, 9)] })]);

    await screen.findByTestId('inventory-table');
    expect(screen.getByTestId('inventory-cell-kernelPhysicalQty-0')).toHaveTextContent('30');
    expect(screen.getByTestId('report-meta')).not.toHaveTextContent('balance:UNITCAMP-fall:PROD#cheese');

    const user = userEvent.setup();
    await user.click(screen.getByTestId('report-refresh'));
    await waitFor(() => expect(screen.getByTestId('inventory-cell-kernelPhysicalQty-0')).toHaveTextContent('45'));
    expect(screen.getByTestId('report-generated-at')).toHaveTextContent(/^Last updated /);
    expect(screen.getByTestId('report-meta')).not.toHaveTextContent('balance:UNITCAMP-fall:PROD#cheese');
  }, 60000);

  it('reports nothing when the Unit’s settings cannot be read, because which figure leads is part of the report', async () => {
    renderInventory([
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      { request: { query: GET_UNIT, variables: { unitId: UNIT_ID } }, error: new Error('the Unit read was refused') },
      ...contextMocks().slice(1),
      ...inventoryReadMocks(),
    ]);

    expect(await screen.findByText('the Unit read was refused')).toBeInTheDocument();
    expect(screen.queryByTestId('inventory-table')).toBeNull();
  }, 60000);

  it('prints the product filter it was shown, and re-walks the scope under it', async () => {
    const filtered = [
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: ['PROD#caramel'], page: PAGE }, connection('inventoryPositions', [balance('PROD#caramel', 12, 0, 1)])),
      read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('unitCampaignOrderLines', [])),
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds: ['PROD#caramel'], page: WATERMARK_PAGE }, connection('inventoryPositions', [balance('PROD#caramel', 12, 0, 1)])),
      read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    renderInventory([...contextMocks(), ...inventoryReadMocks(), ...filtered]);

    await screen.findByTestId('inventory-table');
    await chooseOptionByName('Product', 'Caramel', userEvent.setup());

    const table = await screen.findByTestId('inventory-table');
    expect(within(table).getAllByTestId(/^inventory-row-\d+/)).toHaveLength(1);
    expect(screen.getByTestId('report-filters')).toHaveTextContent('product PROD#caramel');
  }, 60000);

  it('starts unit, names, and inventory reads concurrently while the campaign access check is pending', async () => {
    const started: string[] = [];
    let releaseCampaign!: (result: FetchResult) => void;
    const gateLink = new ApolloLink((operation, forward) => {
      started.push(operation.operationName ?? '');
      if (operation.operationName === 'GetUnitCampaign') {
        return new Observable<FetchResult>((observer) => {
          releaseCampaign = (result) => {
            observer.next(result);
            observer.complete();
          };
        });
      }
      return forward(operation);
    });
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: gateLink.concat(new MockLink([...contextMocks().slice(1), ...inventoryReadMocks()] as never)),
    });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/inventory`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/inventory" element={<InventoryReportPage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    const expectedConcurrent = [
      'GetUnitCampaign',
      'GetUnit',
      'GetUnitCampaignCatalog',
      'ListUnitCampaignRoster',
      'GetInventoryPositions',
      'GetScoutCustodyBalances',
      'ListEventInventoryAllocations',
      'ListWeOweObligations',
      'ListUnitCampaignOrderLines',
    ];
    await waitFor(() => {
      for (const operationName of expectedConcurrent) {
        expect(started, `${operationName} waited on the campaign gate`).toContain(operationName);
      }
    });
    expect(screen.queryByTestId('inventory-table')).toBeNull();

    releaseCampaign({
      data: { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: 'UNIT-OTHER' }) },
    });

    expect(await screen.findByText(/not part of that Unit/)).toBeInTheDocument();
    expect(screen.queryByTestId('inventory-table')).toBeNull();
  }, 60000);

  it('uses the unit basis once GetUnit arrives without re-walking inventory reads', async () => {
    const started: string[] = [];
    let releaseUnit!: (result: FetchResult) => void;
    const gateLink = new ApolloLink((operation, forward) => {
      started.push(operation.operationName ?? '');
      if (operation.operationName === 'GetUnit') {
        return new Observable<FetchResult>((observer) => {
          releaseUnit = (result) => {
            observer.next(result);
            observer.complete();
          };
        });
      }
      return forward(operation);
    });
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: gateLink.concat(
        new MockLink([contextMocks()[0], ...contextMocks().slice(2), ...inventoryReadMocks()] as never),
      ),
    });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/inventory`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/inventory" element={<InventoryReportPage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await waitFor(() => {
      expect(started.filter((name) => name === 'GetInventoryPositions')).toHaveLength(1);
      expect(started.filter((name) => name === 'GetInventoryPositionWatermarks')).toHaveLength(1);
    });
    expect(screen.queryByTestId('inventory-table')).toBeNull();

    releaseUnit({ data: { unit: unitFixture({ unitId: UNIT_ID, councilNeedBasis: 'AFTER_ASSIGNMENTS' }) } });

    expect(await screen.findByTestId('inventory-table')).toBeInTheDocument();
    expect(screen.getByTestId('report-council-need-basis')).toHaveTextContent('after-assignments need');
    expect(started.filter((name) => name === 'GetInventoryPositions')).toHaveLength(1);
    expect(started.filter((name) => name === 'GetInventoryPositionWatermarks')).toHaveLength(1);
  }, 60000);

  it('recovers when GetUnitCampaign and GetUnit fail together and gate retry is clicked', async () => {
    renderInventory([
      { request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } }, error: new TypeError('Failed to fetch') },
      { request: { query: GET_UNIT, variables: { unitId: UNIT_ID } }, error: new TypeError('Failed to fetch') },
      ...contextMocks().slice(2),
      ...inventoryReadMocks(),
      ...contextMocks().slice(0, 2),
    ]);

    await screen.findByTestId('report-gate-failure');
    await userEvent.click(screen.getByTestId('report-gate-retry'));

    expect(await screen.findByTestId('inventory-table')).toBeInTheDocument();
  }, 60000);

  it('offers a retry button when only GetUnit fails', async () => {
    renderInventory([
      contextMocks()[0],
      { request: { query: GET_UNIT, variables: { unitId: UNIT_ID } }, error: new Error('the Unit read was refused') },
      ...contextMocks().slice(2),
      ...inventoryReadMocks(),
      contextMocks()[1],
    ]);

    expect(await screen.findByText('the Unit read was refused')).toBeInTheDocument();
    await userEvent.click(screen.getByTestId('report-unit-retry'));

    expect(await screen.findByTestId('inventory-table')).toBeInTheDocument();
  }, 60000);

  it('reloads a simultaneously failed walk when names retry is clicked', async () => {
    renderInventory([
      ...contextMocks().slice(0, 2),
      { request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: CAMPAIGN_ID } }, error: new Error('catalog unavailable') },
      contextMocks()[3],
      readError(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: PAGE }),
      readError(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }),
      readError(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }),
      readError(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }),
      readError(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }),
      ...contextMocks().slice(2),
      ...inventoryReadMocks(),
    ]);

    await screen.findByTestId('report-names-failure');
    await userEvent.click(screen.getByTestId('report-names-retry'));

    expect(await screen.findByTestId('inventory-table')).toBeInTheDocument();
  }, 60000);

  it('resets productId filter when navigating directly to another campaign inventory report', async () => {
    const otherCampaign = 'UNITCAMP-spring';
    const seenPositions: Array<Record<string, unknown>> = [];
    const spyLink = new ApolloLink((operation, forward) => {
      if (operation.operationName === 'GetInventoryPositions') {
        seenPositions.push(operation.variables as Record<string, unknown>);
      }
      return forward(operation);
    });
    const otherPass = () => [
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: otherCampaign, productIds: undefined, page: PAGE }, connection('inventoryPositions', [{ ...balance('PROD#cheese', 10, 0, 1), unitCampaignId: otherCampaign }])),
      read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: otherCampaign, productId: undefined, page: PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: otherCampaign, productId: undefined, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: otherCampaign, productId: undefined, page: PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: otherCampaign, productId: undefined, page: PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const otherVerifyPass = () => [
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: otherCampaign, productIds: undefined, page: WATERMARK_PAGE }, connection('inventoryPositions', [{ ...balance('PROD#cheese', 10, 0, 1), unitCampaignId: otherCampaign }])),
      read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: otherCampaign, productId: undefined, page: WATERMARK_PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: otherCampaign, productId: undefined, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: otherCampaign, productId: undefined, page: WATERMARK_PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: otherCampaign, productId: undefined, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const filtered = [
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: ['PROD#caramel'], page: PAGE }, connection('inventoryPositions', [balance('PROD#caramel', 12, 0, 1)])),
      read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const filteredVerify = [
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds: ['PROD#caramel'], page: WATERMARK_PAGE }, connection('inventoryPositions', [balance('PROD#caramel', 12, 0, 1)])),
      read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: spyLink.concat(
        new MockLink([
          ...contextMocks(),
          ...inventoryReadMocks(),
          ...filtered,
          ...filteredVerify,
          read(GET_UNIT_CAMPAIGN, { unitCampaignId: otherCampaign }, { unitCampaign: campaignFixture({ unitCampaignId: otherCampaign, unitId: UNIT_ID, campaignName: 'Spring 2026' }) }),
          read(GET_UNIT, { unitId: UNIT_ID }, { unit: unitFixture({ unitId: UNIT_ID, councilNeedBasis: 'AFTER_ASSIGNMENTS' }) }),
          read(GET_UNIT_CAMPAIGN_CATALOG, { unitCampaignId: otherCampaign }, { unitCampaignCatalog: catalogViewFixture() }),
          read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: otherCampaign, status: undefined, page: { limit: 100 } }, connection('unitCampaignRoster', [])),
          ...otherPass(),
          ...otherVerifyPass(),
        ] as never),
      ),
    });
    function CampaignSwitcher() {
      const navigate = useNavigate();
      return (
        <>
          <button
            type="button"
            data-testid="switch-campaign"
            onClick={() => void navigate(`/units/${UNIT_ID}/campaigns/${otherCampaign}/reports/inventory`)}
          >
            Switch
          </button>
          <InventoryReportPage />
        </>
      );
    }

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/inventory`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/inventory" element={<CampaignSwitcher />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    const user = userEvent.setup();
    await screen.findByTestId('inventory-table');
    await chooseOptionByName('Product', 'Caramel', user);
    await waitFor(() => expect(screen.getByTestId('report-filters')).toHaveTextContent('product PROD#caramel'));

    await user.click(screen.getByTestId('switch-campaign'));
    await waitFor(() => expect(screen.getByTestId('report-scope')).toHaveTextContent(otherCampaign));
    expect(screen.getByTestId('report-filters')).toHaveTextContent('No filters');
    const springVars = seenPositions.filter((vars) => vars.unitCampaignId === otherCampaign);
    expect(springVars.length).toBeGreaterThan(0);
    expect(springVars.every((vars) => vars.productIds === undefined)).toBe(true);
  }, 60000);

  it('never renders or exports stale product rows while a newly selected product filter walk is pending', async () => {
    const releases: Array<(result: FetchResult) => void> = [];
    const holdLink = new ApolloLink((operation, forward) => {
      const vars = operation.variables as { productIds?: string[] };
      const isHeldPositions =
        operation.operationName === 'GetInventoryPositions' ||
        operation.operationName === 'GetInventoryPositionWatermarks';
      if (isHeldPositions && vars.productIds?.[0] === 'PROD#caramel') {
        return new Observable<FetchResult>((observer) => {
          releases.push((result) => {
            observer.next(result);
            observer.complete();
          });
        });
      }
      return forward(operation);
    });
    const filtered = [
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: ['PROD#caramel'], page: PAGE }, connection('inventoryPositions', [balance('PROD#caramel', 12, 0, 1)])),
      read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const filteredVerify = [
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds: ['PROD#caramel'], page: WATERMARK_PAGE }, connection('inventoryPositions', [balance('PROD#caramel', 12, 0, 1)])),
      read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: 'PROD#caramel', page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: holdLink.concat(new MockLink([...contextMocks(), ...inventoryReadMocks(), ...filtered, ...filteredVerify] as never)),
    });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/inventory`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/inventory" element={<InventoryReportPage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    const user = userEvent.setup();
    await screen.findByTestId('inventory-table');
    await chooseOptionByName('Product', 'Caramel', user);

    await waitFor(() => expect(screen.getByTestId('report-csv')).toBeDisabled());
    expect(screen.queryByTestId('inventory-table')).toBeNull();

    // Release pass 1, then pass 2 once verifyConsistency starts it.
    await waitFor(() => expect(releases.length).toBeGreaterThanOrEqual(1));
    releases[0]({ data: connection('inventoryPositions', [balance('PROD#caramel', 12, 0, 1)]) });
    await waitFor(() => expect(releases.length).toBeGreaterThanOrEqual(2));
    releases[1]({ data: connection('inventoryPositions', [balance('PROD#caramel', 12, 0, 1)]) });

    expect(await screen.findByTestId('inventory-table')).toBeInTheDocument();
  }, 60000);

  it('preserves non-catalog stock balances in all-products mode, including balance-only products', async () => {
    const balanceRows = [
      balance('PROD#cheese', 10, 0, 1),
      balance('PROD#retired', 7, 3, 2),
      balance('PROD#retired-only', 5, 2, 4),
    ];
    const custodyRows = [custody('PROD#retired', 'PROFILE-devon', 4, 1)];
    const pass = () => [
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: PAGE }, connection('inventoryPositions', balanceRows)),
      read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('scoutCustodyBalances', custodyRows)),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const verifyPass = () => [
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: WATERMARK_PAGE }, connection('inventoryPositions', balanceRows)),
      read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('scoutCustodyBalances', custodyRows)),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    renderInventory([...contextMocks(), ...pass(), ...verifyPass()]);

    const table = await screen.findByTestId('inventory-table');
    expect(within(table).getAllByTestId(/^inventory-row-\d+/)).toHaveLength(3);
    expect(within(table).getByTestId('inventory-total-kernelPhysicalQty')).toHaveTextContent('22');
    expect(within(table).getByTestId('inventory-total-councilOnOrderQty')).toHaveTextContent('5');
    expect(within(table).getByTestId('inventory-total-withScoutQty')).toHaveTextContent('4');
    expect(table).toHaveTextContent('PROD#retired');
    expect(table).toHaveTextContent('PROD#retired-only');
    expect(screen.getByTestId('custody-table')).toHaveTextContent('Devon Scout');
  }, 60000);

  it('excludes synthetic version-0 placeholder balances from rows and source versions', async () => {
    const pass = (productIds: readonly string[] | undefined, productId: string | undefined, balances: unknown[]) => [
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds, page: PAGE }, connection('inventoryPositions', balances)),
      read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId, page: PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId, page: PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId, page: PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const verifyPass = (productIds: readonly string[] | undefined, productId: string | undefined, balances: unknown[]) => [
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds, page: WATERMARK_PAGE }, connection('inventoryPositions', balances)),
      read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId, page: WATERMARK_PAGE }, connection('scoutCustodyBalances', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId, page: WATERMARK_PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    renderInventory([
      ...contextMocks(),
      ...pass(undefined, undefined, [zeroPosition('PROD#cheese'), zeroPosition('PROD#caramel')]),
      ...verifyPass(undefined, undefined, [zeroPosition('PROD#cheese'), zeroPosition('PROD#caramel')]),
      ...pass(['PROD#caramel'], 'PROD#caramel', [zeroPosition('PROD#caramel')]),
      ...verifyPass(['PROD#caramel'], 'PROD#caramel', [zeroPosition('PROD#caramel')]),
    ]);

    const table = await screen.findByTestId('inventory-table');
    expect(within(table).queryAllByTestId(/^inventory-row-\d+/)).toHaveLength(0);
    expect(screen.queryByTestId('report-source-versions')).toBeNull();
    expect(screen.getByTestId('report-meta')).toHaveTextContent('Last updated');
    expect(screen.getByTestId('report-csv')).toBeEnabled();

    const user = userEvent.setup();
    const captured: Blob[] = [];
    const createSpy = vi.spyOn(URL, 'createObjectURL').mockImplementation((object) => {
      if (object instanceof Blob) captured.push(object);
      return 'blob:test-inventory';
    });
    const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    try {
      await user.click(screen.getByTestId('report-csv'));
      await waitFor(() => expect(captured).toHaveLength(1));
      const initialCsv = new TextDecoder().decode(await captured[0].arrayBuffer());
      expect(initialCsv).not.toContain('"Source version"');

      await chooseOptionByName('Product', 'Caramel', user);
      const filteredTable = await screen.findByTestId('inventory-table');
      expect(within(filteredTable).queryAllByTestId(/^inventory-row-\d+/)).toHaveLength(0);
      expect(screen.queryByTestId('report-source-versions')).toBeNull();
      await user.click(screen.getByTestId('report-csv'));
      await waitFor(() => expect(captured).toHaveLength(2));
      const filteredCsv = new TextDecoder().decode(await captured[1].arrayBuffer());
      expect(filteredCsv).not.toContain('"Source version"');
    } finally {
      createSpy.mockRestore();
      revokeSpy.mockRestore();
    }
  }, 60000);

  it('omits spurious v0 balance records when a product has custody without a stored balance', async () => {
    const balanceRows = [{ ...zeroPosition('PROD#cheese'), withScoutQty: 3 }];
    const custodyRows = [custody('PROD#cheese', 'PROFILE-devon', 3, 2)];
    const pass = () => [
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: PAGE }, connection('inventoryPositions', balanceRows)),
      read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('scoutCustodyBalances', custodyRows)),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    const verifyPass = () => [
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: WATERMARK_PAGE }, connection('inventoryPositions', balanceRows)),
      read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('scoutCustodyBalances', custodyRows)),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
    ];
    renderInventory([...contextMocks(), ...pass(), ...verifyPass()]);

    const table = await screen.findByTestId('inventory-table');
    expect(within(table).getAllByTestId(/^inventory-row-\d+/)).toHaveLength(1);
    expect(within(table).getByTestId('inventory-total-kernelPhysicalQty')).toHaveTextContent('0');
    expect(within(table).getByTestId('inventory-total-withScoutQty')).toHaveTextContent('3');
    expect(screen.queryByTestId('report-source-versions')).toBeNull();
    expect(screen.getByTestId('report-meta')).toHaveTextContent('Last updated');

    const captured: Blob[] = [];
    const createSpy = vi.spyOn(URL, 'createObjectURL').mockImplementation((object) => {
      if (object instanceof Blob) captured.push(object);
      return 'blob:test-inventory-custody';
    });
    const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    try {
      await userEvent.setup().click(screen.getByTestId('report-csv'));
      await waitFor(() => expect(captured).toHaveLength(1));
      const csv = new TextDecoder().decode(await captured[0].arrayBuffer());
      expect(csv).toContain(`"Source version","custody:${CAMPAIGN_ID}:PROD#cheese:PROFILE-devon=2"`);
      expect(csv).not.toContain('balance:');
    } finally {
      createSpy.mockRestore();
      revokeSpy.mockRestore();
    }
  }, 60000);
});

const WE_OWE_VARS = { unitCampaignId: CAMPAIGN_ID };
const OBLIGATION_PAGE_1 = [obligation('OWE-1', 'PROD#cheese', { originalQty: 5, fulfilledQty: 3, cancelledQty: 0, reservedQty: 0 })];
const OBLIGATION_PAGE_2 = [obligation('OWE-2', 'PROD#caramel', { originalQty: 3, fulfilledQty: 3, cancelledQty: 0, reservedQty: 0 })];

function fulfillment(weOweId: string, fulfillmentId: string, quantity: number, source: string) {
  return {
    __typename: 'WeOweFulfillment',
    fulfillmentId,
    weOweId,
    quantity,
    source,
    inventoryMovementId: source === 'KERNEL_STOCK' ? `MOVE-${fulfillmentId}` : null,
    actorAccountId: 'account-avery',
    createdAt: '2026-03-02T15:00:00Z',
  };
}

function weOweReadMocks() {
  const listPass = () => [
    read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: PAGE }, connection('weOweObligations', OBLIGATION_PAGE_1, 'owe-2')),
    read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: { ...PAGE, cursor: 'owe-2' } }, connection('weOweObligations', OBLIGATION_PAGE_2)),
  ];
  const verifyPass = () => [
    read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { ...WE_OWE_VARS, page: WATERMARK_PAGE }, connection('weOweObligations', OBLIGATION_PAGE_1, 'owe-2')),
    read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { ...WE_OWE_VARS, page: { ...WATERMARK_PAGE, cursor: 'owe-2' } }, connection('weOweObligations', OBLIGATION_PAGE_2)),
  ];
  return [
    ...listPass(),
    read(
      GET_WE_OWE_OBLIGATION,
      { weOweId: 'OWE-1' },
      { weOweObligation: { obligation: OBLIGATION_PAGE_1[0], fulfillments: [fulfillment('OWE-1', 'F-1', 2, 'KERNEL_STOCK'), fulfillment('OWE-1', 'F-2', 1, 'EXTERNAL_COUNCIL')] } },
    ),
    read(
      GET_WE_OWE_OBLIGATION,
      { weOweId: 'OWE-2' },
      { weOweObligation: { obligation: OBLIGATION_PAGE_2[0], fulfillments: [fulfillment('OWE-2', 'F-3', 3, 'EXTERNAL_COUNCIL')] } },
    ),
    ...verifyPass(),
  ];
}

function renderWeOwe(mocks: unknown[]) {
  render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/we-owe`]}>
        <Routes>
          <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/we-owe" element={<WeOweReportPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

function renderWeOweRecorded(mocks: unknown[]) {
  const operations: { operationName: string | undefined; variables: Record<string, unknown> }[] = [];
  const recordingLink = new ApolloLink((operation, forward) => {
    operations.push({
      operationName: operation.operationName,
      variables: operation.variables as Record<string, unknown>,
    });
    return forward(operation);
  });
  const client = new ApolloClient({
    cache: new InMemoryCache(),
    link: recordingLink.concat(new MockLink(mocks as never)),
  });
  render(
    <ApolloProvider client={client}>
      <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/we-owe`]}>
        <Routes>
          <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/we-owe" element={<WeOweReportPage />} />
        </Routes>
      </MemoryRouter>
    </ApolloProvider>,
  );
  return { operations };
}

describe('WeOweReportPage', () => {
  const facts = (): { obligations: WeOweObligationFact[]; fulfillments: WeOweFulfillmentFact[] } => ({
    obligations: [...OBLIGATION_PAGE_1, ...OBLIGATION_PAGE_2].map((row) => ({
      weOweId: row.weOweId,
      unitCampaignId: row.unitCampaignId,
      showAndSellId: row.showAndSellId,
      saleId: row.saleId,
      lineItemId: row.lineItemId,
      buyerName: row.buyerName,
      productId: row.productId,
      productNameSnapshot: row.productNameSnapshot,
      originalQty: row.originalQty,
      fulfilledQty: row.fulfilledQty,
      cancelledQty: row.cancelledQty,
      reservedQty: row.reservedQty,
      valueCentsSnapshot: row.valueCentsSnapshot,
      closeReason: row.closeReason,
    })),
    fulfillments: [
      { fulfillmentId: 'F-1', weOweId: 'OWE-1', quantity: 2, source: 'KERNEL_STOCK' },
      { fulfillmentId: 'F-2', weOweId: 'OWE-1', quantity: 1, source: 'EXTERNAL_COUNCIL' },
      { fulfillmentId: 'F-3', weOweId: 'OWE-2', quantity: 3, source: 'EXTERNAL_COUNCIL' },
    ],
  });

  it('shows what Unit stock covered and what the Council supplied, from the history it read per obligation', async () => {
    renderWeOwe([...contextMocks(), ...weOweReadMocks()]);

    const table = await screen.findByTestId('weowe-table');
    const { obligations, fulfillments } = facts();
    const expected = assembleWeOweReport({ unitCampaignId: CAMPAIGN_ID, obligations, fulfillments }, { filters: [], generatedAt: 'unused', sourceVersions: {} });
    const cheeseRow = expected.table.rows.findIndex((row) => row.productId === 'PROD#cheese');

    expect(within(table).getByTestId(`weowe-cell-kernelFulfilledQty-${String(cheeseRow)}`)).toHaveTextContent('2');
    expect(within(table).getByTestId(`weowe-cell-externalFulfilledQty-${String(cheeseRow)}`)).toHaveTextContent('1');
    for (const total of expected.table.totals) {
      expect(within(table).getByTestId(`weowe-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
    }
    for (const total of expected.productTotals.totals) {
      expect(within(screen.getByTestId('weowe-products-table')).getByTestId(`weowe-products-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
    }
    expect(screen.getByTestId('report-generated-at')).toHaveTextContent('Last updated');
    expect(screen.getByTestId('report-meta')).not.toHaveTextContent('obligation:OWE-1');
    expect(screen.queryByTestId('report-ics')).toBeNull();
  }, 60000);

  it('filters by state and product client-side without re-walking the report', async () => {
    const { operations } = renderWeOweRecorded([...contextMocks(), ...weOweReadMocks()]);

    const initialTable = await screen.findByTestId('weowe-table');
    expect(within(initialTable).getAllByTestId(/^weowe-row-\d+/)).toHaveLength(2);
    expect(screen.getByTestId('report-filters')).toHaveTextContent('No filters');

    const walkOpsAfterLoad = operations.filter(
      (op) => op.operationName === 'ListWeOweObligations' || op.operationName === 'GetWeOweObligation',
    ).length;

    const user = userEvent.setup();
    await chooseOptionByName('Product', 'Caramel', user);

    await waitFor(() => expect(screen.getByTestId('report-filters')).toHaveTextContent('product PROD#caramel'));
    const caramelTable = screen.getByTestId('weowe-table');
    expect(within(caramelTable).getAllByTestId(/^weowe-row-\d+/)).toHaveLength(1);
    expect(within(caramelTable).getByTestId('weowe-cell-productId-0')).toHaveTextContent('PROD#caramel');
    expect(within(caramelTable).getByTestId('weowe-cell-externalFulfilledQty-0')).toHaveTextContent('3');

    await chooseOptionByName('State', 'Still owed', user);

    await waitFor(() => expect(screen.getByTestId('report-filters')).toHaveTextContent('state still owed'));
    expect(within(screen.getByTestId('weowe-table')).queryAllByTestId(/^weowe-row-\d+/)).toHaveLength(0);

    await chooseOptionByName('State', 'Closed', user);

    await waitFor(() => expect(screen.getByTestId('report-filters')).toHaveTextContent('state closed'));
    expect(within(screen.getByTestId('weowe-table')).getAllByTestId(/^weowe-row-\d+/)).toHaveLength(1);

    await chooseOptionByName('Product', 'All products', user);
    await chooseOptionByName('State', 'Still owed', user);

    await waitFor(() => expect(screen.getByTestId('report-filters')).not.toHaveTextContent('product PROD#caramel'));
    expect(within(screen.getByTestId('weowe-table')).getAllByTestId(/^weowe-row-\d+/)).toHaveLength(1);
    expect(within(screen.getByTestId('weowe-table')).getByTestId('weowe-cell-productId-0')).toHaveTextContent('PROD#cheese');

    const walkOpsAfterFilters = operations.filter(
      (op) => op.operationName === 'ListWeOweObligations' || op.operationName === 'GetWeOweObligation',
    ).length;
    expect(walkOpsAfterFilters).toBe(walkOpsAfterLoad);
  }, 60000);

  it('skips fulfillment detail queries for obligations with zero fulfilledQty', async () => {
    const fulfilled = obligation('OWE-1', 'PROD#cheese', { originalQty: 5, fulfilledQty: 3, cancelledQty: 0, reservedQty: 0 });
    const unfulfilled = obligation('OWE-2', 'PROD#caramel', { originalQty: 3, fulfilledQty: 0, cancelledQty: 0, reservedQty: 0 });
    const listPass = () => [
      read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: PAGE }, connection('weOweObligations', [fulfilled, unfulfilled])),
    ];
    const verifyPass = () => [
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { ...WE_OWE_VARS, page: WATERMARK_PAGE }, connection('weOweObligations', [fulfilled, unfulfilled])),
    ];
    const { operations } = renderWeOweRecorded([
      ...contextMocks(),
      ...listPass(),
      read(
        GET_WE_OWE_OBLIGATION,
        { weOweId: 'OWE-1' },
        {
          weOweObligation: {
            obligation: fulfilled,
            fulfillments: [fulfillment('OWE-1', 'F-1', 2, 'KERNEL_STOCK'), fulfillment('OWE-1', 'F-2', 1, 'EXTERNAL_COUNCIL')],
          },
        },
      ),
      ...verifyPass(),
    ]);

    const table = await screen.findByTestId('weowe-table');
    expect(within(table).getAllByTestId(/^weowe-row-\d+/)).toHaveLength(2);
    const detailIds = operations
      .filter((op) => op.operationName === 'GetWeOweObligation')
      .map((op) => op.variables.weOweId);
    expect(detailIds).toEqual(['OWE-1']);
  }, 60000);

  it('refuses the report when an obligation’s history cannot be read, rather than answering without it', async () => {
    renderWeOwe([
      ...contextMocks(),
      read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: PAGE }, connection('weOweObligations', OBLIGATION_PAGE_1, 'owe-2')),
      read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: { ...PAGE, cursor: 'owe-2' } }, connection('weOweObligations', OBLIGATION_PAGE_2)),
      read(
        GET_WE_OWE_OBLIGATION,
        { weOweId: 'OWE-2' },
        { weOweObligation: { obligation: OBLIGATION_PAGE_2[0], fulfillments: [fulfillment('OWE-2', 'F-3', 3, 'EXTERNAL_COUNCIL')] } },
      ),
      { request: { query: GET_WE_OWE_OBLIGATION, variables: { weOweId: 'OWE-1' } }, error: new Error('the history read was refused') },
    ]);

    const waiting = await screen.findByText(/the history read was refused/);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    expect(screen.queryByTestId('weowe-table')).toBeNull();
    expect(screen.getByTestId('report-csv')).toBeDisabled();
  }, 60000);

  it('names the campaign it was asked under, and refuses to report on a campaign that is not the caller’s', async () => {
    renderWeOwe([
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: null }),
      ...contextMocks().slice(1),
      ...weOweReadMocks(),
    ]);

    expect(await screen.findByText('This campaign is not yours, or it no longer exists.')).toBeInTheDocument();
    expect(screen.queryByTestId('weowe-table')).toBeNull();
  }, 60000);
});
