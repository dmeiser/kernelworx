
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { MockedProvider } from '@apollo/client/testing/react';
import { OrdersPage } from '../src/pages/OrdersPage';
import { GET_PROFILE, LIST_ORDERS_BY_CAMPAIGN, DELETE_ORDER } from '../src/lib/graphql';
import { GET_CAMPAIGN_ACCESS } from '../src/lib/sharedCampaignAccessRecheck';
import { REPORT_MAX_PAGE_SIZE } from '../src/lib/reportLoader';
import type { MockedResponse } from '@apollo/client/testing';

const DB_CAMPAIGN_ID = 'CAMPAIGN#c-1';
const DB_PROFILE_ID = 'PROFILE#p-1';

const order = (overrides: Record<string, unknown>) => ({
  __typename: 'Order',
  orderId: 'ORDER#c-1#pub',
  profileId: DB_PROFILE_ID,
  campaignId: DB_CAMPAIGN_ID,
  customerName: 'Public Buyer',
  customerPhone: '+15555550123',
  customerAddress: { __typename: 'Address', street: '1 Main', city: 'Anytown', state: 'TX', zipCode: '75001' },
  orderDate: '2026-03-01T00:00:00Z',
  paymentMethod: 'CASH',
  lineItems: [
    { __typename: 'LineItem', productId: 'P1', productName: 'Cookies', quantity: 2, pricePerUnit: 5, subtotal: 10 },
  ],
  totalAmount: 10,
  notes: null,
  createdAt: '2026-03-01T00:00:00Z',
  updatedAt: '2026-03-01T00:00:00Z',
  status: 'NEW',
  ...overrides,
});

const RouteProbe = () => {
  const location = useLocation();
  return <div data-testid="route">{location.pathname}</div>;
};

function makeHarness(
  options: { rows?: Record<string, unknown>[]; isOwner?: boolean; permissions?: string[] | null } = {},
) {
  const state = { listCalls: 0, deleteCalls: 0, deleted: false };

  const mocks: MockedResponse[] = [
    {
      request: { query: DELETE_ORDER, variables: { orderId: 'ORDER#c-1#pub' } },
      maxUsageCount: 5,
      result: () => {
        state.deleteCalls += 1;
        state.deleted = true;
        return { data: { deleteOrder: true } };
      },
    },
    {
      request: { query: GET_PROFILE, variables: { profileId: DB_PROFILE_ID } },
      maxUsageCount: 10,
      result: () => ({
        data: {
          getProfile: {
            __typename: 'SellerProfile',
            profileId: DB_PROFILE_ID,
            ownerAccountId: 'ACCOUNT#a-1',
            sellerName: 'Troop 42',
            createdAt: '2026-01-01T00:00:00Z',
            updatedAt: '2026-01-01T00:00:00Z',
            isOwner: options.isOwner ?? true,
            permissions: options.permissions === undefined ? [] : options.permissions,
          },
        },
      }),
    },
    {
      request: {
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
      },
      maxUsageCount: 20,
      result: () => {
        state.listCalls += 1;
        return {
          data: {
            listOrdersByCampaign: {
              __typename: 'OrderConnection',
              orders: state.deleted ? [] : options.rows ?? [order({})],
              nextToken: null,
            },
          },
        };
      },
    },
    {
      request: { query: GET_CAMPAIGN_ACCESS, variables: { campaignId: DB_CAMPAIGN_ID } },
      maxUsageCount: 20,
      result: { data: { getCampaign: { __typename: 'Campaign', campaignId: DB_CAMPAIGN_ID } } },
    },
  ];

  const ui = render(
    <MemoryRouter initialEntries={['/scouts/p-1/campaigns/c-1/orders']}>
      <MockedProvider mocks={mocks}>
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/orders" element={<OrdersPage />} />
          <Route path="*" element={<RouteProbe />} />
        </Routes>
      </MockedProvider>
    </MemoryRouter>,
  );

  return { ui, state };
}

const routePath = () => decodeURIComponent(screen.getByTestId('route').textContent ?? '');

describe('OrdersPage row and header actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('navigates to the new-order route from the header button', async () => {
    const { ui } = makeHarness();
    await userEvent.click(await screen.findByRole('button', { name: 'New Order' }));
    await waitFor(() => expect(routePath()).toBe('/scouts/p-1/campaigns/c-1/orders/new'));
    ui.unmount();
  });

  it('navigates to the edit route with the prefixed order ID encoded', async () => {
    const { ui } = makeHarness();
    await userEvent.click(await screen.findByRole('button', { name: 'Edit order for Public Buyer' }));
    await waitFor(() =>
      expect(routePath()).toBe('/scouts/p-1/campaigns/c-1/orders/ORDER#c-1#pub/edit'),
    );
    ui.unmount();
  });

  it('deletes through ConfirmDialog and refetches the list', async () => {
    const { ui, state } = makeHarness();
    await userEvent.click(await screen.findByRole('button', { name: 'Delete order for Public Buyer' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(state.deleteCalls).toBe(1));
    await waitFor(() => expect(screen.getByText(/No orders yet/)).toBeInTheDocument());
    expect(state.listCalls).toBeGreaterThan(1);
    ui.unmount();
  });

  it('sends no delete when the ConfirmDialog is cancelled', async () => {
    const { ui, state } = makeHarness();
    await userEvent.click(await screen.findByRole('button', { name: 'Delete order for Public Buyer' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.getByText('Public Buyer')).toBeInTheDocument());
    expect(state.deleteCalls).toBe(0);
    ui.unmount();
  });

  it('renders fallback cells for an order with no phone, no date, and an unmapped method', async () => {
    const { ui } = makeHarness({
      rows: [order({ customerPhone: null, orderDate: null, paymentMethod: 'WIRE' })],
    });
    await screen.findByText('Public Buyer');
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('WIRE')).toBeInTheDocument();
    ui.unmount();
  });

  it('hides the write actions when the share carries no permissions list', async () => {
    const { ui, state } = makeHarness({ isOwner: false, permissions: null });
    await screen.findByText('Public Buyer');
    await waitFor(() => expect(state.listCalls).toBeGreaterThan(0));
    expect(screen.queryByRole('button', { name: 'New Order' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Edit order for Public Buyer' })).toBeNull();
    ui.unmount();
  });

  it('collapses and re-expands the campaign summary', async () => {
    const { ui } = makeHarness();
    const toggle = await screen.findByRole('button', { name: 'Hide Summary' });
    await userEvent.click(toggle);
    await screen.findByRole('button', { name: 'Show Summary' });
    await userEvent.click(screen.getByRole('button', { name: 'Show Summary' }));
    await screen.findByRole('button', { name: 'Hide Summary' });
    ui.unmount();
  });

  it('drains all pages of orders and reflects every page in summary tiles', async () => {
    const page2Order = order({
      orderId: 'ORDER#c-1#p2',
      customerName: 'Page Two Buyer',
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'P2',
          productName: 'Caramel Corn',
          quantity: 3,
          pricePerUnit: 8,
          subtotal: 24,
          fulfilledQuantity: 3,
        },
      ],
      totalAmount: 24,
      status: null,
    });
    const mocks: MockedResponse[] = [
      {
        request: { query: GET_PROFILE, variables: { profileId: DB_PROFILE_ID } },
        result: {
          data: {
            getProfile: {
              __typename: 'SellerProfile',
              profileId: DB_PROFILE_ID,
              ownerAccountId: 'ACCOUNT#a-1',
              sellerName: 'Troop 42',
              createdAt: '2026-01-01T00:00:00Z',
              updatedAt: '2026-01-01T00:00:00Z',
              isOwner: true,
              permissions: [],
            },
          },
        },
      },
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
        },
        result: {
          data: {
            listOrdersByCampaign: {
              __typename: 'OrderConnection',
              orders: [order({})],
              nextToken: 'tok-page-2',
            },
          },
        },
      },
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE, nextToken: 'tok-page-2' },
        },
        result: {
          data: {
            listOrdersByCampaign: {
              __typename: 'OrderConnection',
              orders: [page2Order],
              nextToken: null,
            },
          },
        },
      },
      {
        request: { query: GET_CAMPAIGN_ACCESS, variables: { campaignId: DB_CAMPAIGN_ID } },
        result: { data: { getCampaign: { __typename: 'Campaign', campaignId: DB_CAMPAIGN_ID } } },
      },
    ];

    const ui = render(
      <MemoryRouter initialEntries={['/scouts/p-1/campaigns/c-1/orders']}>
        <MockedProvider mocks={mocks}>
          <Routes>
            <Route path="/scouts/:profileId/campaigns/:campaignId/orders" element={<OrdersPage />} />
          </Routes>
        </MockedProvider>
      </MemoryRouter>,
    );

    await screen.findByText('Public Buyer');
    expect(screen.getByText('Page Two Buyer')).toBeInTheDocument();
    expect(screen.getByText('$34.00')).toBeInTheDocument();
    expect(screen.getByText('Total Orders').previousSibling).toHaveTextContent('2');
    expect(screen.getByText('Unique Customers').previousSibling).toHaveTextContent('2');
    expect(screen.getByText('Items Sold').previousSibling).toHaveTextContent('5');
    ui.unmount();
  });

  it('re-drains all pages after deleting an order on a multi-page campaign', async () => {
    const state = { page1Calls: 0, page2Calls: 0, deleted: false };
    const mocks: MockedResponse[] = [
      {
        request: { query: DELETE_ORDER, variables: { orderId: 'ORDER#c-1#pub' } },
        result: () => {
          state.deleted = true;
          return { data: { deleteOrder: true } };
        },
      },
      {
        request: { query: GET_PROFILE, variables: { profileId: DB_PROFILE_ID } },
        maxUsageCount: 5,
        result: {
          data: {
            getProfile: {
              __typename: 'SellerProfile',
              profileId: DB_PROFILE_ID,
              ownerAccountId: 'ACCOUNT#a-1',
              sellerName: 'Troop 42',
              createdAt: '2026-01-01T00:00:00Z',
              updatedAt: '2026-01-01T00:00:00Z',
              isOwner: true,
              permissions: [],
            },
          },
        },
      },
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
        },
        maxUsageCount: 5,
        result: () => {
          state.page1Calls += 1;
          return {
            data: {
              listOrdersByCampaign: {
                __typename: 'OrderConnection',
                orders: state.deleted
                  ? [order({ orderId: 'ORDER#c-1#other', customerName: 'Remaining Buyer' })]
                  : [order({})],
                nextToken: 'tok-page-2',
              },
            },
          };
        },
      },
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE, nextToken: 'tok-page-2' },
        },
        maxUsageCount: 5,
        result: () => {
          state.page2Calls += 1;
          return {
            data: {
              listOrdersByCampaign: {
                __typename: 'OrderConnection',
                orders: [order({ orderId: 'ORDER#c-1#p2', customerName: 'Page Two Buyer' })],
                nextToken: null,
              },
            },
          };
        },
      },
      {
        request: { query: GET_CAMPAIGN_ACCESS, variables: { campaignId: DB_CAMPAIGN_ID } },
        maxUsageCount: 5,
        result: { data: { getCampaign: { __typename: 'Campaign', campaignId: DB_CAMPAIGN_ID } } },
      },
    ];

    const ui = render(
      <MemoryRouter initialEntries={['/scouts/p-1/campaigns/c-1/orders']}>
        <MockedProvider mocks={mocks}>
          <Routes>
            <Route path="/scouts/:profileId/campaigns/:campaignId/orders" element={<OrdersPage />} />
          </Routes>
        </MockedProvider>
      </MemoryRouter>,
    );

    await screen.findByText('Page Two Buyer');
    await userEvent.click(screen.getByRole('button', { name: 'Delete order for Public Buyer' }));
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(screen.getByText('Remaining Buyer')).toBeInTheDocument());
    await waitFor(() => expect(state.page2Calls).toBeGreaterThanOrEqual(2));
    expect(state.page1Calls).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('Page Two Buyer')).toBeInTheDocument();
    expect(screen.queryByText('Public Buyer')).not.toBeInTheDocument();
    ui.unmount();
  });

  it('displays fulfillment status chips derived from lineItems.fulfilledQuantity', async () => {
    const { ui } = makeHarness({
      rows: [
        order({
          orderId: 'ORDER#c-1#u',
          customerName: 'Unfulfilled Buyer',
          lineItems: [
            { __typename: 'LineItem', productId: 'P1', productName: 'Cookies', quantity: 2, pricePerUnit: 5, subtotal: 10, fulfilledQuantity: null },
          ],
        }),
        order({
          orderId: 'ORDER#c-1#p',
          customerName: 'Partial Buyer',
          lineItems: [
            { __typename: 'LineItem', productId: 'P1', productName: 'Cookies', quantity: 2, pricePerUnit: 5, subtotal: 10, fulfilledQuantity: 2 },
            { __typename: 'LineItem', productId: 'P2', productName: 'Popcorn', quantity: 3, pricePerUnit: 5, subtotal: 15, fulfilledQuantity: 0 },
          ],
        }),
        order({
          orderId: 'ORDER#c-1#f',
          customerName: 'Fulfilled Buyer',
          status: null,
          lineItems: [
            { __typename: 'LineItem', productId: 'P1', productName: 'Cookies', quantity: 2, pricePerUnit: 5, subtotal: 10, fulfilledQuantity: 2 },
          ],
        }),
        order({
          orderId: 'ORDER#c-1#e',
          customerName: 'Empty Buyer',
          status: null,
          lineItems: [],
        }),
      ],
    });

    await screen.findByText('Unfulfilled Buyer');
    const chipOf = (name: string, testId = 'order-fulfillment-chip') =>
      screen.getByText(name).closest('tr')?.querySelector(`[data-testid="${testId}"]`) ?? null;
    expect(chipOf('Unfulfilled Buyer')).toHaveTextContent('Unfulfilled');
    expect(chipOf('Partial Buyer')).toHaveTextContent('Partially fulfilled (2/5)');
    expect(chipOf('Fulfilled Buyer')).toHaveTextContent('Fulfilled');
    expect(chipOf('Fulfilled Buyer', 'order-status-chip')).toBeNull();
    expect(chipOf('Empty Buyer')).toBeNull();
    expect(chipOf('Partial Buyer', 'order-fulfillment-chip-mobile')).toHaveTextContent('Partially fulfilled (2/5)');
    expect(chipOf('Empty Buyer', 'order-fulfillment-chip-mobile')).toBeNull();
    ui.unmount();
  });

  it('paginates large drained order lists in the table while keeping full totals in summary tiles', async () => {
    const rows = Array.from({ length: 55 }, (_, i) =>
      order({ orderId: `ORDER#c-1#${i}`, customerName: `Buyer ${String(i + 1).padStart(2, '0')}` }),
    );
    const { ui } = makeHarness({ rows });

    await screen.findByText('Buyer 01');
    expect(screen.getByText('Total Orders').previousSibling).toHaveTextContent('55');
    expect(screen.queryByText('Buyer 51')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Go to next page' }));
    await screen.findByText('Buyer 51');
    expect(screen.queryByText('Buyer 01')).not.toBeInTheDocument();
    ui.unmount();
  });

  it('fails closed when access is revoked mid-walk and page 2 returns an empty terminal page', async () => {
    const mocks: MockedResponse[] = [
      {
        request: { query: GET_PROFILE, variables: { profileId: DB_PROFILE_ID } },
        result: {
          data: {
            getProfile: {
              __typename: 'SellerProfile',
              profileId: DB_PROFILE_ID,
              ownerAccountId: 'ACCOUNT#a-1',
              sellerName: 'Troop 42',
              createdAt: '2026-01-01T00:00:00Z',
              updatedAt: '2026-01-01T00:00:00Z',
              isOwner: true,
              permissions: [],
            },
          },
        },
      },
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
        },
        result: {
          data: {
            listOrdersByCampaign: {
              __typename: 'OrderConnection',
              orders: [order({})],
              nextToken: 'tok-page-2',
            },
          },
        },
      },
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE, nextToken: 'tok-page-2' },
        },
        result: {
          data: {
            listOrdersByCampaign: {
              __typename: 'OrderConnection',
              orders: [],
              nextToken: null,
            },
          },
        },
      },
      {
        request: { query: GET_CAMPAIGN_ACCESS, variables: { campaignId: DB_CAMPAIGN_ID } },
        result: { data: { getCampaign: null } },
      },
    ];

    const ui = render(
      <MemoryRouter initialEntries={['/scouts/p-1/campaigns/c-1/orders']}>
        <MockedProvider mocks={mocks}>
          <Routes>
            <Route path="/scouts/:profileId/campaigns/:campaignId/orders" element={<OrdersPage />} />
          </Routes>
        </MockedProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText(/Failed to load orders:/i)).toBeInTheDocument();
    expect(screen.queryByText('Public Buyer')).not.toBeInTheDocument();
    ui.unmount();
  });

  it('surfaces an error instead of showing truncated orders when a continuation page fails', async () => {
    const mocks: MockedResponse[] = [
      {
        request: { query: GET_PROFILE, variables: { profileId: DB_PROFILE_ID } },
        result: {
          data: {
            getProfile: {
              __typename: 'SellerProfile',
              profileId: DB_PROFILE_ID,
              ownerAccountId: 'ACCOUNT#a-1',
              sellerName: 'Troop 42',
              createdAt: '2026-01-01T00:00:00Z',
              updatedAt: '2026-01-01T00:00:00Z',
              isOwner: true,
              permissions: [],
            },
          },
        },
      },
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
        },
        result: {
          data: {
            listOrdersByCampaign: {
              __typename: 'OrderConnection',
              orders: [order({})],
              nextToken: 'tok-page-2',
            },
          },
        },
      },
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE, nextToken: 'tok-page-2' },
        },
        error: new Error('Page two boom'),
      },
    ];

    const ui = render(
      <MemoryRouter initialEntries={['/scouts/p-1/campaigns/c-1/orders']}>
        <MockedProvider mocks={mocks}>
          <Routes>
            <Route path="/scouts/:profileId/campaigns/:campaignId/orders" element={<OrdersPage />} />
          </Routes>
        </MockedProvider>
      </MemoryRouter>,
    );

    expect(
      await screen.findByText(/Failed to load orders: Could not load the report\. Please reload and try again\./i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Page two boom/i)).not.toBeInTheDocument();
    expect(screen.queryByText('Public Buyer')).not.toBeInTheDocument();
    ui.unmount();
  });
});
