/**
 * ReportsPage tests — verifies nextToken pagination across all pages,
 * error surfacing (GraphQL/network/cyclic-token/missing-data), and the empty
 * orders state without silent truncation.
 */

import '@testing-library/jest-dom';
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { ReportsPage } from '../src/pages/ReportsPage';
import { LIST_ORDERS_BY_CAMPAIGN } from '../src/lib/graphql';
import { downloadAsCSV, downloadAsXLSX } from '../src/lib/reportExport';

vi.mock('../src/lib/reportExport', () => ({
  downloadAsCSV: vi.fn(),
  downloadAsXLSX: vi.fn(),
}));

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

const renderReportsPage = (mocks: MockedResponse[], route = '/reports/camp-1') =>
  render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route path="/reports/:campaignId" element={<ReportsPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );

describe('ReportsPage', () => {
  beforeEach(() => {
    vi.mocked(downloadAsCSV).mockReset();
    vi.mocked(downloadAsXLSX).mockReset();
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
  });

  test('handles missing/empty address, missing phone, multi-product dashes, and table collapse toggle', async () => {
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

    fireEvent.click(screen.getByRole('button', { name: /Hide Order Table/i }));
    expect(screen.queryByText('No Address Buyer')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Show Order Table/i }));
    expect(screen.getByText('No Address Buyer')).toBeInTheDocument();
  });

  test('invokes CSV and XLSX exports and shows snackbar when XLSX download fails', async () => {
    const order = makeOrder({ orderId: 'o1', customerName: 'Export Buyer' });
    vi.mocked(downloadAsXLSX)
      .mockResolvedValueOnce(undefined)
      .mockRejectedValueOnce(new Error('xlsx boom'));
    renderReportsPage([ordersPageMock([order])]);

    expect(await screen.findByText('Export Buyer')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^CSV$/ }));
    expect(downloadAsCSV).toHaveBeenCalledTimes(1);
    expect(downloadAsCSV).toHaveBeenCalledWith(expect.arrayContaining([expect.objectContaining({ orderId: 'o1' })]), 'camp-1');

    fireEvent.click(screen.getByRole('button', { name: /^XLSX$/ }));
    expect(downloadAsXLSX).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /^XLSX$/ }));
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

  test('shows mobile warning and starts with the order table collapsed on narrow viewports', async () => {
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
      expect(screen.getByRole('button', { name: /Show Order Table/i })).toBeInTheDocument();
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
});
