/**
 * The §7.4.1 report screens, end to end (checklist §7.4.1, RPT-01–RPT-08, OWE-06–OWE-08).
 *
 * What these tests hold the screens to:
 *
 * - A report appears only after every page of every read arrived, and the totals on
 *   the screen are the assembler's totals — read here by assembling the same fixtures
 *   through the assembler directly and comparing the figures the screen prints.
 * - A row outside the scope, or a page that failed, is a refusal: no table, and the
 *   download controls stay shut.
 * - The report says what it is: scope, filters, generation instant, and the records
 *   it was assembled from.
 * - Refresh reads the records again instead of re-drawing the ones already held.
 * - The We Owe report reads each obligation's fulfillment history, because the split
 *   between Unit stock and Council-supplied stock is the part an admin settles up.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { configure, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { InventoryReportPage } from '../src/pages/InventoryReportPage';
import { WeOweReportPage } from '../src/pages/WeOweReportPage';
import {
  GET_INVENTORY_POSITIONS,
  GET_SCOUT_CUSTODY_BALANCES,
  GET_UNIT,
  GET_UNIT_CAMPAIGN,
  GET_UNIT_CAMPAIGN_CATALOG,
  GET_WE_OWE_OBLIGATION,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ORDER_LINES,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_WE_OWE_OBLIGATIONS,
} from '../src/lib/graphql';
import { assembleInventoryReport, type InventoryReportInput } from '../src/lib/inventoryReport';
import { assembleWeOweReport, type WeOweFulfillmentFact, type WeOweObligationFact } from '../src/lib/weOweReport';
import { formatCell } from '../src/lib/reportModel';
import { REPORT_DEFAULT_PAGE_SIZE } from '../src/lib/reportLoader';
import { campaignFixture, catalogViewFixture, membershipFixture, unitFixture } from './helpers/unitFixtures';
import { chooseOptionByName } from './helpers/unitUi';

const UNIT_ID = 'UNIT-3149';
const CAMPAIGN_ID = 'UNITCAMP-fall';
const PAGE = { limit: REPORT_DEFAULT_PAGE_SIZE };

// A report screen walks several connections in sequence, and every mocked response
// is answered on a timer, so the screens need more of a wait than a single-query
// component does.
configure({ asyncUtilTimeout: 15000 });

beforeEach(() => {
  vi.stubGlobal('crypto', { randomUUID: () => 'test-idem' });
});

// ---------------------------------------------------------------------------
// Fixtures: the rows the server answers with, and the same rows as the
// assembler's inputs. They are written twice on purpose — the parity check is
// only worth anything if the screen's path and the assembler's path are wired
// independently.
// ---------------------------------------------------------------------------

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

/** One connection page, in the shape every read answers with. */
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

/** The reads the report screen walks before it draws, in walk order. */
function inventoryReadMocks(overrides: { balances?: unknown[]; balancesCursor?: string | null; orderLine?: unknown[] } = {}) {
  const balances = overrides.balances ?? [balance('PROD#cheese', 30, 4, 3)];
  const balancesNext = overrides.balancesCursor === undefined ? null : overrides.balancesCursor;
  return [
    read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: PAGE }, connection('inventoryPositions', balances, balancesNext)),
    read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('scoutCustodyBalances', [custody('PROD#cheese', 'PROFILE-devon', 10, 2)])),
    read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('eventInventoryAllocations', [allocation('PROD#cheese', 'SS-1', 8, 2)])),
    read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('weOweObligations', [obligation('OWE-1', 'PROD#cheese', { originalQty: 5, fulfilledQty: 1, cancelledQty: 0, reservedQty: 1 })])),
    read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('unitCampaignOrderLines', overrides.orderLine ?? [orderLine('ORD-1', 'PROD#cheese', 6, 2)])),
  ];
}

/** The campaign/catalog/roster reads every report screen makes for names and settings. */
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

/** The same fixtures the screen was given, handed to the assembler directly. */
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
    ]);

    const table = await screen.findByTestId('inventory-table');
    const expected = assembleInventoryReport(assemblerInput({ balances }), { filters: [], generatedAt: 'unused', sourceVersions: {} });

    for (const total of expected.table.totals) {
      expect(within(table).getByTestId(`inventory-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
    }
    for (const total of expected.custody.totals) {
      expect(within(screen.getByTestId('custody-table')).getByTestId(`custody-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
    }

    // The second page's product is on the screen, which is the screen-level proof
    // that the walk took the cursor rather than stopping at page one.
    expect(within(table).getByTestId(`inventory-cell-productName-${String(expected.table.rows.length - 1)}`)).toHaveTextContent(expected.table.rows[expected.table.rows.length - 1].productName);
    expect(screen.getByTestId('custody-table')).toHaveTextContent('Devon Scout');

    expect(screen.getByTestId('report-scope')).toHaveTextContent(CAMPAIGN_ID);
    expect(screen.getByTestId('report-filters')).toHaveTextContent('No filters');
    expect(screen.getByTestId('report-generated-at')).toHaveTextContent(/^Generated \d{4}-\d{2}-\d{2}T/);
    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('balance:UNITCAMP-fall:PROD#cheese v3');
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
    // Unfulfilled individual demand is (6 - 2) + (3 - 1) = 6 units.
    expect(within(table).getByTestId('inventory-total-orderDemandQty')).toHaveTextContent('6');
    expect(within(table).getByTestId('inventory-cell-orderDemandQty-0')).toHaveTextContent('6');
  }, 60000);

  it('refuses an Order line that names no Unit Campaign, rather than inventing one', async () => {
    // `unitCampaignOrderLines` filters the Orders it flattens by their captured origin, so
    // a line written before that capture (API-FIX-05) is never in this read's answer — the
    // schema keeps the field nullable, the resolver never returns it empty. A row arriving
    // without one is therefore a resolver or schema regression, and the report's only
    // honest move is to refuse: attributing the line to whichever campaign happens to be
    // asked about would count a sale whose tenant cannot be named.
    const unattributed = { ...orderLine('ORD-legacy', 'PROD#caramel', 3, 0), unitCampaignId: null };
    renderInventory([...contextMocks(), ...inventoryReadMocks({ orderLine: [orderLine('ORD-1', 'PROD#cheese', 6, 2), unattributed] })]);

    const waiting = await screen.findByText(/names no unitCampaignId|unitCampaignId=missing/i);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    expect(screen.queryByTestId('inventory-table')).toBeNull();
    expect(screen.getByTestId('report-csv')).toBeDisabled();
  }, 60000);

  it('refuses to walk a report whose Scout roster could not be read to its end', async () => {
    // The roster supplies the Scout names in the custody rows and the product filter
    // options. A roster the loader could not finish means a report with fewer names than
    // the campaign has, printed as if it were the whole campaign — so the walk does not
    // start, and the screen says which read is missing.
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
    // Apollo answers a refetch with the same `data` object, so the drain that follows the
    // first page would never re-run on a data identity alone: the hook owns the attempt.
    // Without it this button re-asks the page it already has and the walk never starts.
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
      // The retry asks for the catalog and the roster's first page again, then follows the cursor.
      read(GET_UNIT_CAMPAIGN_CATALOG, { unitCampaignId: CAMPAIGN_ID }, { unitCampaignCatalog: catalogViewFixture() }),
      rosterPage1('roster-2'),
      // The refetch and the retry land as two answers to the drain, so the page two the
      // second one asks for has to be waiting as well.
      rosterPage2,
      // The names land after the first page of the walk was already open, so the screen
      // walks twice over the same reads; both answers have to be waiting.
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
    // A retry that fails is not a new failure and not a half-start: the screen keeps one
    // reason, keeps the report shut, and keeps the way to try again.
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
      // The retry's answers: the same short first page, and the same failed continuation.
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

    const waiting = await screen.findByText(/the network went away/);
    expect(within(screen.getByTestId('report-waiting')).getByText(waiting.textContent as string)).toBeInTheDocument();
    expect(screen.getByTestId('report-csv')).toBeDisabled();

    const user = userEvent.setup();
    await user.click(screen.getByTestId('report-retry'));
    expect(await screen.findByTestId('inventory-table')).toBeInTheDocument();
    expect(screen.getByTestId('report-csv')).toBeEnabled();
  }, 60000);

  it('refresh reads the records again, and the version line follows what it read', async () => {
    renderInventory([...contextMocks(), ...inventoryReadMocks(), ...inventoryReadMocks({ balances: [balance('PROD#cheese', 30, 4, 9)] })]);

    await screen.findByTestId('inventory-table');
    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('balance:UNITCAMP-fall:PROD#cheese v3');

    const user = userEvent.setup();
    await user.click(screen.getByTestId('report-refresh'));
    await waitFor(() => expect(screen.getByTestId('report-source-versions')).toHaveTextContent('balance:UNITCAMP-fall:PROD#cheese v9'));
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
    ];
    renderInventory([...contextMocks(), ...inventoryReadMocks(), ...filtered]);

    await screen.findByTestId('inventory-table');
    await chooseOptionByName('Product', 'Caramel', userEvent.setup());

    const table = await screen.findByTestId('inventory-table');
    expect(within(table).getAllByTestId(/^inventory-row-\d+/)).toHaveLength(1); // the one caramel line
    expect(screen.getByTestId('report-filters')).toHaveTextContent('product PROD#caramel');
  }, 60000);
});

// ---------------------------------------------------------------------------
// We Owe
// ---------------------------------------------------------------------------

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
  return [
    read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: PAGE }, connection('weOweObligations', OBLIGATION_PAGE_1, 'owe-2')),
    read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: { ...PAGE, cursor: 'owe-2' } }, connection('weOweObligations', OBLIGATION_PAGE_2)),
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

describe('WeOweReportPage', () => {
  /** The same fixtures through the assembler, which is the other half of the parity check. */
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
    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('obligation:OWE-1 v1');
    // A We Owe report has no calendar meaning, so the control is not offered at all.
    expect(screen.queryByTestId('report-ics')).toBeNull();
  }, 60000);

  it('filters by state without loosening the walk, and prints the filter it applied', async () => {
    renderWeOwe([...contextMocks(), ...weOweReadMocks(), ...weOweReadMocks()]);

    await screen.findByTestId('weowe-table');
    expect(screen.getByTestId('report-filters')).toHaveTextContent('No filters');

    await chooseOptionByName('State', 'Still owed', userEvent.setup());

    await waitFor(() => expect(screen.getByTestId('report-filters')).toHaveTextContent('state still owed'));
    expect(await screen.findByTestId('weowe-table')).toBeInTheDocument();
  }, 60000);

  it('refuses the report when an obligation’s history cannot be read, rather than answering without it', async () => {
    renderWeOwe([
      ...contextMocks(),
      read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: PAGE }, connection('weOweObligations', OBLIGATION_PAGE_1, 'owe-2')),
      read(LIST_WE_OWE_OBLIGATIONS, { ...WE_OWE_VARS, page: { ...PAGE, cursor: 'owe-2' } }, connection('weOweObligations', OBLIGATION_PAGE_2)),
      // The histories are read a few at a time rather than one after another, so the
      // other obligation's history is answered as well. The refusal is OWE-1's, and a
      // refusal anywhere still refuses the report.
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
