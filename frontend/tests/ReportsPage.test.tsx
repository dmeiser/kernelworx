/**
 * ReportsPage tests — the parent-friendly campaign report.
 *
 * Covers nextToken pagination across all pages, error surfacing
 * (GraphQL/network/cyclic-token/missing-data), the empty orders state, the
 * standalone vs joined (unit-campaign) layouts, the reconciled KPI strip and
 * chips, the participant-safe Unit Show & Sell Breakdown (ZERO finalization
 * IDs on screen), the .ics + Booth PDF actions, the Orders Subtotal footer,
 * and both export paths: the orders-only CSV/XLSX fallback and the
 * six-sheet scout workbook whose formula payloads `downloadWorkbookXlsx`
 * neutralizes exactly once (the real xlsx `writeFile` is stubbed so the
 * genuine workbook — sanitized sheet names and all — is captured).
 */

import '@testing-library/jest-dom';
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import * as XLSX from 'xlsx';
import { ReportsPage } from '../src/pages/ReportsPage';
import { LIST_ORDERS_BY_CAMPAIGN } from '../src/lib/graphql';
import { SCOUT_CAMPAIGN_DATASET } from '../src/lib/reportingGraphql';
import { downloadAsCSV, downloadAsXLSX } from '../src/lib/reportExport';
import { downloadSignupIcs } from '../src/lib/buildSignupIcs';

// The real xlsx engine runs (so downloadWorkbookXlsx genuinely sanitizes and
// builds the workbook); only the file write is stubbed.
vi.mock('xlsx', async (importOriginal) => {
  const mod = await importOriginal<typeof import('xlsx')>();
  return { ...mod, writeFile: vi.fn() };
});

// Only the two browser-download entry points are stubbed; the pure sheet
// builder, the workbook downloader, and the sanitizer stay real.
vi.mock('../src/lib/reportExport', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/reportExport')>();
  return { ...actual, downloadAsCSV: vi.fn(), downloadAsXLSX: vi.fn() };
});

vi.mock('../src/lib/buildSignupIcs', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../src/lib/buildSignupIcs')>();
  return { ...mod, downloadSignupIcs: vi.fn() };
});

const CAMPAIGN_ID = 'CAMPAIGN#camp-1';

const makeOrder = (overrides: Record<string, unknown> = {}) => ({
  __typename: 'Order',
  orderId: 'order-1',
  profileId: 'PROFILE#p1',
  campaignId: CAMPAIGN_ID,
  customerName: 'Alice Buyer',
  customerPhone: '5550101234',
  customerAddress: { __typename: 'Address', street: '1 Main St', city: 'Springfield', state: 'IL', zipCode: '62701' },
  orderDate: '2026-02-01T00:00:00Z',
  paymentMethod: 'Cash',
  status: 'NEW',
  totalAmountCents: 1000,
  notes: null,
  createdAt: '2026-02-01T00:00:00Z',
  updatedAt: '2026-02-01T00:00:00Z',
  lineItems: [
    {
      __typename: 'LineItem',
      productId: 'prod-1',
      productName: 'Caramel Corn',
      quantity: 2,
      pricePerUnitCents: 500,
      subtotalCents: 1000,
      fulfilledQuantity: 0,
    },
  ],
  fulfillments: [],
  ...overrides,
});

const ordersPageMock = (
  orders: Record<string, unknown>[],
  nextToken: string | undefined = undefined,
  responseNextToken: string | null = null,
): MockedResponse => ({
  request: {
    query: LIST_ORDERS_BY_CAMPAIGN,
    variables: nextToken === undefined ? { campaignId: CAMPAIGN_ID } : { campaignId: CAMPAIGN_ID, nextToken },
  },
  result: {
    data: {
      __typename: 'Query',
      listOrdersByCampaign: { __typename: 'OrderConnection', orders, nextToken: responseNextToken },
    },
  },
});

// ---------------------------------------------------------------------------
// Participant-safe scout dataset fixtures (ZERO finalization IDs)
// ---------------------------------------------------------------------------

const joinedScoutDataset = {
  profileId: 'PROFILE#prof-1',
  sellerName: 'Alice Scout',
  campaignId: CAMPAIGN_ID,
  campaignName: 'Fall',
  campaignYear: 2026,
  isJoinedToUnitCampaign: true,
  unitId: 'UNIT#unit-1',
  unitDisplayName: 'Kernel Unit 1',
  unitTimezone: 'America/Chicago',
  unitCampaignId: 'UC#unit-1#camp-1',
  unitCampaignName: 'Unit Fall 2026',
  approvedCreditTotalCents: 1200,
  snapshotAt: '2026-03-01T12:00:00.000Z',
  custodyScopes: [
    { productId: 'prod-1', productName: 'Caramel Corn', withScoutQty: 2, version: 1, updatedAt: '2026-02-01T00:00:00Z' },
  ],
  opportunities: [],
  commitments: [
    {
      showAndSellId: 'ss-1',
      slotId: 'slot-1',
      slotLabel: 'Morning shift',
      locationName: 'Community center',
      address: '123 Main St',
      unitDisplayName: 'Kernel Unit 1',
      unitTimezone: 'America/Chicago',
      startAt: '2026-01-01T09:00:00.000Z',
      endAt: '2026-01-01T17:00:00.000Z',
      actualMinutes: 60,
      status: 'ACTIVE',
    },
  ],
  approvedCredits: [
    {
      showAndSellId: 'ss-1',
      locationName: 'Community center',
      startAt: '2026-01-01T09:00:00.000Z',
      endAt: '2026-01-01T17:00:00.000Z',
      amountCents: 1200,
      actualMinutes: 60,
    },
  ],
  pendingAllocations: [
    {
      showAndSellId: 'ss-2',
      locationName: 'School gym',
      startAt: '2026-02-01T09:00:00.000Z',
      endAt: '2026-02-01T17:00:00.000Z',
      effectiveStatus: 'PLANNED',
      actualMinutes: 0,
    },
  ],
};

const unjoinedScoutDataset = {
  ...joinedScoutDataset,
  isJoinedToUnitCampaign: false,
  unitId: null,
  unitDisplayName: null,
  unitTimezone: null,
  unitCampaignId: null,
  unitCampaignName: null,
};

const scoutDatasetMock = (dataset: Record<string, unknown>): MockedResponse => ({
  request: { query: SCOUT_CAMPAIGN_DATASET, variables: { campaignId: CAMPAIGN_ID } },
  result: {
    data: {
      __typename: 'Query',
      scoutCampaignDataset: { __typename: 'ScoutCampaignDataset', ...dataset },
    },
  },
});

const renderAt = (mocks: MockedResponse[], route: string, routePath: string) =>
  render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route path={routePath} element={<ReportsPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );

const renderReportsPage = (mocks: MockedResponse[]) => renderAt(mocks, '/reports/camp-1', '/reports/:campaignId');

const renderJoinedReportsPage = (mocks: MockedResponse[]) =>
  renderAt(mocks, '/reports/prof-1/camp-1', '/reports/:profileId/:campaignId');

/** The captured workbook + filename from the last real downloadWorkbookXlsx write. */
const lastWorkbook = (): { workbook: XLSX.WorkBook; filename: string } => {
  const call = vi.mocked(XLSX.writeFile).mock.calls.at(-1);
  return { workbook: call?.[0] as XLSX.WorkBook, filename: call?.[1] as string };
};

describe('ReportsPage', () => {
  beforeEach(() => {
    vi.mocked(downloadAsCSV).mockReset();
    vi.mocked(downloadAsXLSX).mockReset();
    vi.mocked(XLSX.writeFile).mockReset();
    vi.mocked(downloadSignupIcs).mockReset();
  });

  test('paginates LIST_ORDERS_BY_CAMPAIGN across nextToken pages and renders all orders', async () => {
    renderReportsPage([
      ordersPageMock([makeOrder({ orderId: 'o1', customerName: 'Page One Buyer' })], undefined, 'page-2'),
      ordersPageMock([makeOrder({ orderId: 'o2', customerName: 'Page Two Buyer' })], 'page-2', null),
    ]);

    expect(await screen.findByText('Page One Buyer')).toBeInTheDocument();
    expect(screen.getByText('Page Two Buyer')).toBeInTheDocument();
  });

  test('shows an error alert when a later orders page fails instead of silently truncating', async () => {
    renderReportsPage([
      ordersPageMock([makeOrder({ orderId: 'o1', customerName: 'Page One Buyer' })], undefined, 'page-2'),
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID, nextToken: 'page-2' } },
        error: new Error('Page two failed'),
      },
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Page two failed');
    expect(screen.queryByText('No orders found for this campaign.')).not.toBeInTheDocument();
  });

  test('surfaces GraphQL errors from LIST_ORDERS_BY_CAMPAIGN', async () => {
    renderReportsPage([
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID } },
        result: {
          data: { __typename: 'Query', listOrdersByCampaign: { __typename: 'OrderConnection', orders: [], nextToken: null } },
          errors: [new GraphQLError('Orders GraphQL failure')],
        },
      },
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Orders GraphQL failure');
  });

  test('fails loudly on cyclic nextToken pagination', async () => {
    renderReportsPage([
      ordersPageMock([makeOrder()], undefined, 'repeat-tok'),
      ordersPageMock([], 'repeat-tok', 'repeat-tok'),
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/Cyclic orders pagination: "repeat-tok"/);
  });

  test('shows an error when the response carries no listOrdersByCampaign connection', async () => {
    renderReportsPage([
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID } },
        result: { data: {} },
      },
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/returned no data/i);
  });

  test('renders empty state when there are no orders', async () => {
    renderReportsPage([ordersPageMock([])]);

    expect(await screen.findByText('No orders found for this campaign.')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Reports & Exports' })).toBeInTheDocument();
  });

  test('handles missing/empty address, missing phone, and multi-product dashes', async () => {
    const orderOne = makeOrder({
      orderId: 'o1',
      customerName: 'No Address Buyer',
      customerPhone: null,
      customerAddress: null,
    });
    const orderTwo = makeOrder({
      orderId: 'o2',
      customerName: 'Empty Address Buyer',
      customerAddress: { __typename: 'Address', street: '', city: '', state: '', zipCode: '' },
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'prod-2',
          productName: 'Cheese Corn',
          quantity: 1,
          pricePerUnitCents: 600,
          subtotalCents: 600,
          fulfilledQuantity: 0,
        },
      ],
    });
    renderReportsPage([ordersPageMock([orderOne, orderTwo])]);

    expect(await screen.findByText('No Address Buyer')).toBeInTheDocument();
    expect(screen.getByText('Empty Address Buyer')).toBeInTheDocument();
    expect(screen.getAllByText('-').length).toBeGreaterThanOrEqual(4);
  });

  test('invokes CSV and XLSX exports and shows snackbar when XLSX download fails', async () => {
    const order = makeOrder({ orderId: 'o1', customerName: 'Export Buyer' });
    vi.mocked(downloadAsXLSX)
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error('xlsx boom'));
    renderReportsPage([ordersPageMock([order])]);

    expect(await screen.findByText('Export Buyer')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    expect(downloadAsCSV).toHaveBeenCalledTimes(1);
    expect(downloadAsCSV).toHaveBeenCalledWith(expect.arrayContaining([expect.objectContaining({ orderId: 'o1' })]), 'camp-1');

    fireEvent.click(screen.getByRole('button', { name: 'Download XLSX' }));
    expect(downloadAsXLSX).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Download XLSX' }));
    expect(await screen.findByText('Failed to download Excel file. Please try again.')).toBeInTheDocument();
  });

  test('handles missing campaignId route param without querying', async () => {
    render(
      <MockedProvider mocks={[]}>
        <MemoryRouter initialEntries={['/reports']}>
          <Routes>
            <Route path="/reports" element={<ReportsPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    expect(await screen.findByText('No orders found for this campaign.')).toBeInTheDocument();
  });

  test('shows the mobile warning and the order table immediately on narrow viewports', async () => {
    const originalMatchMedia = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: true,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }));
    try {
      renderReportsPage([ordersPageMock([makeOrder()])]);
      expect(await screen.findByText(/The order table below is designed for desktop viewing/i)).toBeInTheDocument();
      // The order table is always visible — there is no collapse toggle anymore.
      expect(await screen.findByText('Alice Buyer')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /Hide Order Table/i })).not.toBeInTheDocument();
    } finally {
      window.matchMedia = originalMatchMedia;
    }
  });

  test('ignores delayed pagination responses and errors after unmount', async () => {
    const { unmount } = renderReportsPage([
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID } },
        delay: 50,
        result: {
          data: { __typename: 'Query', listOrdersByCampaign: { __typename: 'OrderConnection', orders: [makeOrder()], nextToken: null } },
        },
      },
    ]);
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 80));

    const { unmount: unmountErr } = renderReportsPage([
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID } },
        delay: 50,
        error: new Error('late failure'),
      },
    ]);
    unmountErr();
    await new Promise((resolve) => setTimeout(resolve, 80));
  });

  test('a Refresh mid-walk aborts the stale walk; the fresh walk completes the walk', async () => {
    // The first walk is mid-flight (100ms-delayed first page) when Refresh
    // bumps the reload token: the effect cleanup aborts the STALE walk, and
    // the fresh walk's identical in-flight first-page query is deduped onto
    // the stale walk's pending request (Apollo shares identical in-flight
    // queries), so both pages resolve from it. The stale walk then dies at
    // its post-fetch abort check — never absorbing the orders — while the
    // fresh walk continues to page two and commits the full walk.
    renderReportsPage([
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID } },
        delay: 100,
        result: {
          data: {
            __typename: 'Query',
            listOrdersByCampaign: {
              __typename: 'OrderConnection',
              orders: [makeOrder({ orderId: 'o1', customerName: 'Mid-Walk Buyer' })],
              nextToken: 'p2',
            },
          },
        },
      },
      ordersPageMock([makeOrder({ orderId: 'o2', customerName: 'Second Page Buyer' })], 'p2', null),
    ]);

    fireEvent.click(screen.getByTestId('refresh-reports'));
    expect(await screen.findByText('Second Page Buyer')).toBeInTheDocument();
    expect(screen.getByText('Mid-Walk Buyer')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('sums every product column and the sales total in the Orders Subtotal footer', async () => {
    const orderA = makeOrder({
      orderId: 'oa',
      customerName: 'Buyer A',
      totalAmountCents: 3000,
      lineItems: [
        { __typename: 'LineItem', productId: 'prod-1', productName: 'Caramel Corn', quantity: 2, pricePerUnitCents: 500, subtotalCents: 1000, fulfilledQuantity: 0 },
        { __typename: 'LineItem', productId: 'prod-2', productName: 'Cheese Corn', quantity: 1, pricePerUnitCents: 600, subtotalCents: 600, fulfilledQuantity: 0 },
      ],
    });
    const orderB = makeOrder({
      orderId: 'ob',
      customerName: 'Buyer B',
      totalAmountCents: 1500,
      lineItems: [
        { __typename: 'LineItem', productId: 'prod-1', productName: 'Caramel Corn', quantity: 3, pricePerUnitCents: 500, subtotalCents: 1500, fulfilledQuantity: 0 },
      ],
    });
    renderReportsPage([ordersPageMock([orderA, orderB])]);

    expect(await screen.findByText('Buyer A')).toBeInTheDocument();
    const table = screen.getByRole('table', { name: 'Customer orders' });
    expect(within(table).getByText('Orders Subtotal')).toBeInTheDocument();
    // Caramel Corn 2 + 3 = 5; the sales total is $30.00 + $15.00 = $45.00.
    expect(within(table).getByText('5')).toBeInTheDocument();
    expect(within(table).getByText('$45.00')).toBeInTheDocument();
  });

  test('standalone campaign shows the compact summary, no Show & Sell section, and no chips', async () => {
    renderJoinedReportsPage([ordersPageMock([makeOrder()]), scoutDatasetMock(unjoinedScoutDataset)]);

    expect(await screen.findByText('Alice Buyer')).toBeInTheDocument();
    // The summary strip waits for the orders walk AND the dataset (a joined
    // campaign's strip needs the dataset's credit numbers), so await it.
    expect(await screen.findByText('Individual Orders')).toBeInTheDocument();
    // The card value, the order Total cell, and the subtotal cell all read $10.00.
    expect(screen.getAllByText('$10.00').length).toBeGreaterThanOrEqual(3);
    expect(screen.getByText('1 order · 2 items')).toBeInTheDocument();
    expect(screen.queryByText('Show & Sell Credits')).not.toBeInTheDocument();
    expect(screen.queryByText('Scout Campaign Total')).not.toBeInTheDocument();
    expect(screen.queryByText('Unit Show & Sell Breakdown')).not.toBeInTheDocument();
    expect(screen.queryByText('Individual Sales: $10.00')).not.toBeInTheDocument();
  });

  test('joined campaign renders the KPI strip, chips, orders table, and the participant-safe breakdown', async () => {
    renderJoinedReportsPage([ordersPageMock([makeOrder()]), scoutDatasetMock(joinedScoutDataset)]);

    expect(await screen.findByText('Alice Buyer')).toBeInTheDocument();
    // The breakdown card is the dataset-driven signal that the joined layout has landed.
    expect(await screen.findByText('Unit Show & Sell Breakdown')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Reports & Exports' })).toBeInTheDocument();

    // The three reconciled KPI cards.
    expect(screen.getByText('Individual Orders')).toBeInTheDocument();
    expect(screen.getByText('Show & Sell Credits')).toBeInTheDocument();
    expect(screen.getByText('Scout Campaign Total')).toBeInTheDocument();
    expect(screen.getByText('1 order · 2 items')).toBeInTheDocument();
    expect(screen.getByText('1 finalized booth · 60 min')).toBeInTheDocument();
    expect(screen.getByText('Orders + Approved Show & Sell')).toBeInTheDocument();

    // The exact reconciled numbers as chips.
    expect(screen.getByText('Individual Sales: $10.00')).toBeInTheDocument();
    expect(screen.getByText('Approved Show & Sell Credits: $12.00')).toBeInTheDocument();
    expect(screen.getByText('Combined Total: $22.00')).toBeInTheDocument();

    // The customer orders table with its subtotal footer.
    const table = screen.getByRole('table', { name: 'Customer orders' });
    expect(within(table).getByText('Orders Subtotal')).toBeInTheDocument();
    expect(within(table).getAllByText('$10.00').length).toBeGreaterThanOrEqual(2);

    // The Unit Show & Sell Breakdown: all four tables plus the credit total footer.
    expect(screen.getByText('Unit Show & Sell Breakdown')).toBeInTheDocument();
    const credits = screen.getByRole('table', { name: 'Approved credits' });
    expect(within(credits).getByText('Community center')).toBeInTheDocument();
    expect(within(credits).getByText('Show & Sell Total')).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Pending Show & Sell hours' })).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Scout custody' })).toBeInTheDocument();
    const commitments = screen.getByRole('table', { name: 'Event commitments' });
    expect(within(commitments).getByText('Morning shift')).toBeInTheDocument();

    // The .ics download carries the booth-sheet URL, and the Booth PDF link points at the deep-link view.
    fireEvent.click(screen.getByRole('button', { name: 'Download .ics for Community center (Morning shift)' }));
    expect(vi.mocked(downloadSignupIcs)).toHaveBeenCalledWith(
      expect.objectContaining({
        showAndSellId: 'ss-1',
        boothSheetUrl: expect.stringContaining('/show-sells/ss-1/booth-sheet'),
      }),
    );
    expect(screen.getAllByRole('link', { name: /^Booth PDF/ })).toHaveLength(1);

    // SECURITY INVARIANT: zero finalization IDs anywhere on screen.
    expect(document.body.textContent).not.toMatch(/finalization/i);
  });

  test('joined campaign with zero orders still exports the workbook and shows the combined total', async () => {
    renderJoinedReportsPage([ordersPageMock([]), scoutDatasetMock(joinedScoutDataset)]);

    expect(await screen.findByText('No orders found for this campaign.')).toBeInTheDocument();
    // The joined KPI card is the dataset-driven signal that the layout has landed.
    expect(await screen.findByText('Show & Sell Credits')).toBeInTheDocument();
    expect(screen.getByText('Combined Total: $12.00')).toBeInTheDocument();
    expect(screen.getByText('Unit Show & Sell Breakdown')).toBeInTheDocument();

    // A credit-only scout can still download the workbook; CSV hides with no orders.
    expect(screen.getByTestId('download-scout-xlsx')).toBeInTheDocument();
    expect(screen.queryByTestId('download-scout-csv')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('download-scout-xlsx'));
    await waitFor(() => expect(vi.mocked(XLSX.writeFile)).toHaveBeenCalledTimes(1));
    const { workbook, filename } = lastWorkbook();
    expect(filename).toBe('Fall-2026-scout-report.xlsx');
    expect(workbook.SheetNames).toEqual([
      'Orders',
      'Scout Campaign Summary',
      'Approved Credits',
      'Pending Show & Sell',
      'Custody Scopes',
      'Commitments',
    ]);
    // The Orders sheet carries the header row only (no orders, no product columns).
    const ordersRows = XLSX.utils.sheet_to_json<(string | number)[]>(workbook.Sheets['Orders'], { header: 1 });
    expect(ordersRows).toEqual([['Name', 'Phone', 'Address', 'Total']]);
  });

  test('joined campaign exports a six-sheet workbook whose formula payloads are neutralized once', async () => {
    const formulaOrder = makeOrder({ orderId: 'of1', customerName: '=SUM(A1)' });
    renderJoinedReportsPage([ordersPageMock([formulaOrder]), scoutDatasetMock(joinedScoutDataset)]);

    expect(await screen.findByText('=SUM(A1)')).toBeInTheDocument();
    // Wait for the dataset-driven layout so the export takes the multi-sheet path.
    expect(await screen.findByText('Unit Show & Sell Breakdown')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('download-scout-xlsx'));
    await waitFor(() => expect(vi.mocked(XLSX.writeFile)).toHaveBeenCalledTimes(1));

    const { workbook, filename } = lastWorkbook();
    expect(filename).toBe('Fall-2026-scout-report.xlsx');
    expect(workbook.SheetNames).toEqual([
      'Orders',
      'Scout Campaign Summary',
      'Approved Credits',
      'Pending Show & Sell',
      'Custody Scopes',
      'Commitments',
    ]);
    const ordersRows = XLSX.utils.sheet_to_json<(string | number)[]>(workbook.Sheets['Orders'], { header: 1 });
    expect(ordersRows[0]).toEqual(['Name', 'Phone', 'Address', 'Caramel Corn', 'Total']);
    // downloadWorkbookXlsx neutralized the formula trigger exactly once.
    expect(ordersRows[1][0]).toBe("'=SUM(A1)");
    expect(String(ordersRows[1][1])).toBe('(555) 010-1234');
    expect(String(ordersRows[1][4])).toBe('$10.00');
  });

  test('standalone dataset still exports the six-sheet workbook (Orders sheet first)', async () => {
    renderJoinedReportsPage([ordersPageMock([makeOrder()]), scoutDatasetMock(unjoinedScoutDataset)]);

    expect(await screen.findByText('Alice Buyer')).toBeInTheDocument();
    // An unjoined campaign shows no dataset-driven UI, and the XLSX button
    // waits for the dataset (so a joined campaign never silently downgrades
    // to the orders-only workbook mid-load): await the button, then the first
    // click deterministically takes the multi-sheet path.
    fireEvent.click(await screen.findByTestId('download-scout-xlsx'));
    await waitFor(() =>
      expect(vi.mocked(downloadAsXLSX).mock.calls.length + vi.mocked(XLSX.writeFile).mock.calls.length).toBe(1),
    );
    if (vi.mocked(downloadAsXLSX).mock.calls.length > 0) {
      fireEvent.click(screen.getByTestId('download-scout-xlsx'));
      await waitFor(() => expect(vi.mocked(XLSX.writeFile)).toHaveBeenCalledTimes(1));
    }

    const { workbook } = lastWorkbook();
    expect(workbook.SheetNames).toEqual([
      'Orders',
      'Scout Campaign Summary',
      'Approved Credits',
      'Pending Show & Sell',
      'Custody Scopes',
      'Commitments',
    ]);
  });

  test('surfaces a Show & Sell credits load failure without hiding the customer orders', async () => {
    renderJoinedReportsPage([
      ordersPageMock([makeOrder()]),
      {
        request: { query: SCOUT_CAMPAIGN_DATASET, variables: { campaignId: CAMPAIGN_ID } },
        error: new Error('scout dataset boom'),
      },
    ]);

    const alert = await screen.findByTestId('scout-dataset-error');
    expect(alert).toHaveTextContent('Show & Sell credits could not be loaded');
    expect(alert).toHaveTextContent('scout dataset boom');
    // The orders survive the credits failure; the breakdown simply does not render.
    expect(await screen.findByText('Alice Buyer')).toBeInTheDocument();
    expect(await screen.findByText('Individual Orders')).toBeInTheDocument();
    expect(screen.queryByText('Unit Show & Sell Breakdown')).not.toBeInTheDocument();
  });

  test('Refresh re-runs the orders walk and the scout dataset query', async () => {
    renderJoinedReportsPage([
      ordersPageMock([makeOrder({ orderId: 'o1', customerName: 'Before Refresh Buyer' })]),
      scoutDatasetMock(joinedScoutDataset),
      ordersPageMock([makeOrder({ orderId: 'o2', customerName: 'After Refresh Buyer' })]),
      scoutDatasetMock(joinedScoutDataset),
    ]);

    expect(await screen.findByText('Before Refresh Buyer')).toBeInTheDocument();
    // The Refresh button lives on the dataset-driven breakdown card.
    fireEvent.click(await screen.findByRole('button', { name: 'Refresh' }));

    expect(await screen.findByText('After Refresh Buyer')).toBeInTheDocument();
    expect(screen.queryByText('Before Refresh Buyer')).not.toBeInTheDocument();
  });

  test('surfaces a non-Error orders rejection as a plain string message', async () => {
    renderReportsPage([
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID } },
        error: 'string failure' as unknown as Error,
      },
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('string failure');
  });

  test('maps a null order status and null fulfilled quantity into the scout workbook', async () => {
    const order = makeOrder({
      orderId: 'order-null',
      customerName: 'Null Fields Buyer',
      status: null,
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'prod-1',
          productName: 'Caramel Corn',
          quantity: 1,
          pricePerUnitCents: 500,
          subtotalCents: 500,
          fulfilledQuantity: null,
        },
      ],
    });
    renderJoinedReportsPage([ordersPageMock([order]), scoutDatasetMock(joinedScoutDataset)]);

    expect(await screen.findByText('Null Fields Buyer')).toBeInTheDocument();
    expect(await screen.findByText('Unit Show & Sell Breakdown')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('download-scout-xlsx'));
    await waitFor(() => expect(vi.mocked(XLSX.writeFile)).toHaveBeenCalledTimes(1));
    const { workbook } = lastWorkbook();
    expect(workbook.SheetNames[0]).toBe('Orders');
  });

  test('uses singular wording for a single order carrying a single item', async () => {
    const order = makeOrder({
      orderId: 'os1',
      customerName: 'Solo Buyer',
      totalAmountCents: 500,
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'prod-1',
          productName: 'Caramel Corn',
          quantity: 1,
          pricePerUnitCents: 500,
          subtotalCents: 500,
          fulfilledQuantity: 0,
        },
      ],
    });
    renderReportsPage([ordersPageMock([order])]);

    expect(await screen.findByText('1 order · 1 item')).toBeInTheDocument();
  });

  test('uses plural booth wording for multiple approved credits', async () => {
    const twoCreditDataset = {
      ...joinedScoutDataset,
      approvedCreditTotalCents: 2000,
      approvedCredits: [
        joinedScoutDataset.approvedCredits[0],
        {
          showAndSellId: 'ss-3',
          locationName: 'Library',
          startAt: '2026-03-01T09:00:00.000Z',
          endAt: '2026-03-01T12:00:00.000Z',
          amountCents: 800,
          actualMinutes: 30,
        },
      ],
    };
    renderJoinedReportsPage([ordersPageMock([]), scoutDatasetMock(twoCreditDataset)]);

    expect(await screen.findByText('2 finalized booths · 90 min')).toBeInTheDocument();
  });

  test('hides the export buttons and the summary strip while the orders walk loads', () => {
    renderReportsPage([
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID } },
        delay: 50,
        result: {
          data: { __typename: 'Query', listOrdersByCampaign: { __typename: 'OrderConnection', orders: [makeOrder()], nextToken: null } },
        },
      },
    ]);

    // While the walk is in flight, nothing authoritative is offered yet: no
    // exports (which could capture an empty/partial order set) and no summary
    // strip (an authoritative $0.00 would misrepresent a campaign still loading).
    expect(screen.queryByTestId('download-scout-csv')).not.toBeInTheDocument();
    expect(screen.queryByTestId('download-scout-xlsx')).not.toBeInTheDocument();
    expect(screen.queryByText('Individual Orders')).not.toBeInTheDocument();
    expect(screen.queryByText('$0.00')).not.toBeInTheDocument();
    // The Refresh action is always available, even mid-load.
    expect(screen.getByTestId('refresh-reports')).toBeInTheDocument();
  });

  test('hides the export buttons and the summary strip when the orders walk fails', async () => {
    renderReportsPage([
      {
        request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: CAMPAIGN_ID } },
        error: new Error('orders boom'),
      },
    ]);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('orders boom');
    expect(screen.queryByTestId('download-scout-csv')).not.toBeInTheDocument();
    expect(screen.queryByTestId('download-scout-xlsx')).not.toBeInTheDocument();
    expect(screen.queryByText('Individual Orders')).not.toBeInTheDocument();
    expect(screen.queryByText('$0.00')).not.toBeInTheDocument();
  });

  test('Retry on the scout dataset alert re-runs the orders walk and the dataset query', async () => {
    renderJoinedReportsPage([
      ordersPageMock([makeOrder({ orderId: 'o1', customerName: 'First Load Buyer' })]),
      {
        request: { query: SCOUT_CAMPAIGN_DATASET, variables: { campaignId: CAMPAIGN_ID } },
        error: new Error('first dataset boom'),
      },
      ordersPageMock([makeOrder({ orderId: 'o2', customerName: 'Retry Buyer' })]),
      scoutDatasetMock(joinedScoutDataset),
    ]);

    const alert = await screen.findByTestId('scout-dataset-error');
    expect(alert).toHaveTextContent('first dataset boom');
    // The orders walk runs independently of the dataset query; await its row.
    expect(await screen.findByText('First Load Buyer')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('scout-dataset-retry'));

    // The retry re-runs both walks; the dataset now succeeds and the breakdown lands.
    expect(await screen.findByText('Retry Buyer')).toBeInTheDocument();
    expect(await screen.findByText('Unit Show & Sell Breakdown')).toBeInTheDocument();
  });

  test('a failing scout dataset refetch on Refresh leaves the page usable without an unhandled rejection', async () => {
    renderJoinedReportsPage([
      ordersPageMock([makeOrder({ orderId: 'o1', customerName: 'Before Refresh Buyer' })]),
      scoutDatasetMock(joinedScoutDataset),
      ordersPageMock([makeOrder({ orderId: 'o2', customerName: 'After Refresh Buyer' })]),
      {
        request: { query: SCOUT_CAMPAIGN_DATASET, variables: { campaignId: CAMPAIGN_ID } },
        error: new Error('refetch boom'),
      },
    ]);

    expect(await screen.findByText('Before Refresh Buyer')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('refresh-reports'));

    // The orders walk re-runs and the page stays usable even though the dataset
    // refetch failed; the rejection is swallowed by handleRefresh's catch.
    expect(await screen.findByText('After Refresh Buyer')).toBeInTheDocument();
  });
});
