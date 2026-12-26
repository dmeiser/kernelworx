
import '@testing-library/jest-dom';
import { describe, test, expect } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { LIST_ORDERS_BY_CAMPAIGN, GET_PAYMENT_METHODS_FOR_PROFILE } from '../src/lib/graphql';
import { GET_CAMPAIGN_ACCESS } from '../src/lib/sharedCampaignAccessRecheck';
import { REPORT_MAX_PAGE_SIZE } from '../src/lib/reportLoader';
import { CampaignSummaryPage } from '../src/pages/CampaignSummaryPage';

const TEST_PROFILE_ID_RAW = 'test-profile-123';
const TEST_CAMPAIGN_ID_RAW = 'test-campaign-456';
const TEST_PROFILE_ID = `PROFILE#${TEST_PROFILE_ID_RAW}`;
const TEST_CAMPAIGN_ID = `CAMPAIGN#${TEST_CAMPAIGN_ID_RAW}`;

const mockOrdersData = {
  listOrdersByCampaign: {
    orders: [
    {
      __typename: 'Order',
      orderId: 'ORDER#1',
      profileId: TEST_PROFILE_ID,
      campaignId: TEST_CAMPAIGN_ID,
      customerName: 'John Doe',
      customerPhone: null,
      customerAddress: null,
      orderDate: '2024-01-01T00:00:00Z',
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'PROD~1',
          productName: 'Product A',
          pricePerUnit: 10.0,
          quantity: 2,
          subtotal: 20.0,
        },
      ],
      totalAmount: 20.0,
      paymentMethod: 'Cash',
      notes: null,
      createdAt: '2024-01-01T00:00:00Z',
      updatedAt: '2024-01-01T00:00:00Z',
    },
    {
      __typename: 'Order',
      orderId: 'ORDER#2',
      profileId: TEST_PROFILE_ID,
      campaignId: TEST_CAMPAIGN_ID,
      customerName: 'Jane Smith',
      customerPhone: null,
      customerAddress: null,
      orderDate: '2024-01-02T00:00:00Z',
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'PROD~1',
          productName: 'Product A',
          pricePerUnit: 10.0,
          quantity: 5,
          subtotal: 50.0,
        },
      ],
      totalAmount: 50.0,
      paymentMethod: 'Venmo',
      notes: null,
      createdAt: '2024-01-02T00:00:00Z',
      updatedAt: '2024-01-02T00:00:00Z',
    },
    {
      __typename: 'Order',
      orderId: 'ORDER#3',
      profileId: TEST_PROFILE_ID,
      campaignId: TEST_CAMPAIGN_ID,
      customerName: 'Bob Wilson',
      customerPhone: null,
      customerAddress: null,
      orderDate: '2024-01-03T00:00:00Z',
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'PROD~2',
          productName: 'Product B',
          pricePerUnit: 15.0,
          quantity: 2,
          subtotal: 30.0,
        },
      ],
      totalAmount: 30.0,
      paymentMethod: 'Cash',
      notes: null,
      createdAt: '2024-01-03T00:00:00Z',
      updatedAt: '2024-01-03T00:00:00Z',
    },
    {
      __typename: 'Order',
      orderId: 'ORDER#4',
      profileId: TEST_PROFILE_ID,
      campaignId: TEST_CAMPAIGN_ID,
      customerName: 'Alice Brown',
      customerPhone: null,
      customerAddress: null,
      orderDate: '2024-01-04T00:00:00Z',
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'PROD~1',
          productName: 'Product A',
          pricePerUnit: 10.0,
          quantity: 1,
          subtotal: 10.0,
        },
      ],
      totalAmount: 10.0,
      paymentMethod: 'Zelle',
      notes: null,
      createdAt: '2024-01-04T00:00:00Z',
      updatedAt: '2024-01-04T00:00:00Z',
    },
    ],
    nextToken: null,
  },
};

const mockPaymentMethods = {
  paymentMethodsForProfile: [
    { __typename: 'PaymentMethod', name: 'Cash', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Check', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: 'https://example.com/venmo-qr.png' },
  ],
};

function createMocks(orders = mockOrdersData, paymentMethods = mockPaymentMethods): MockedResponse[] {
  return [
    {
      request: {
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: TEST_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
      },
      result: { data: orders },
    },
    {
      request: {
        query: GET_CAMPAIGN_ACCESS,
        variables: { campaignId: TEST_CAMPAIGN_ID },
      },
      result: { data: { getCampaign: { __typename: 'Campaign', campaignId: TEST_CAMPAIGN_ID } } },
    },
    {
      request: {
        query: GET_PAYMENT_METHODS_FOR_PROFILE,
        variables: { profileId: TEST_PROFILE_ID },
      },
      result: { data: paymentMethods },
    },
  ];
}

function renderWithRouter(mocks: MockedResponse[]) {
  const path = `/scouts/${encodeURIComponent(TEST_PROFILE_ID_RAW)}/campaigns/${encodeURIComponent(TEST_CAMPAIGN_ID_RAW)}/summary`;

  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/summary" element={<CampaignSummaryPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

describe('CampaignSummaryPage - Payment Method Totals', () => {
  describe('Renders payment method totals', () => {
    test('displays payment methods section heading', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });
    });

    test('shows dollar amounts for each payment method', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      const fiftyElements = screen.getAllByText('$50.00');
      expect(fiftyElements.length).toBe(2);

      expect(screen.getByText('$10.00')).toBeInTheDocument();
    });

    test('shows payment methods sorted alphabetically', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      expect(screen.getByText('Cash')).toBeInTheDocument();
      expect(screen.getByText('Venmo')).toBeInTheDocument();
      expect(screen.getByText('Zelle')).toBeInTheDocument();
    });

    test('shows order count for each payment method', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      expect(screen.getByText('2 orders')).toBeInTheDocument();

      const singleOrderElements = screen.getAllByText('1 order');
      expect(singleOrderElements.length).toBe(2);
    });
  });

  describe('Calculates totals correctly', () => {
    test('sums amounts correctly across multiple orders with same payment method', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      const fiftyElements = screen.getAllByText('$50.00');
      expect(fiftyElements.length).toBeGreaterThanOrEqual(2);
    });

    test('shows total sales correctly', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('$110.00')).toBeInTheDocument();
      });
    });
  });

  describe('Inactive (deleted) payment methods', () => {
    test('shows "(inactive)" label for deleted payment methods', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('(inactive)')).toBeInTheDocument();
      });
    });

    test('still shows totals for deleted payment methods', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('$10.00')).toBeInTheDocument();
      });

      expect(screen.getByText('Zelle')).toBeInTheDocument();
    });

    test('active payment methods do not show "(inactive)" label', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Cash')).toBeInTheDocument();
      });

      const inactiveLabels = screen.getAllByText('(inactive)');
      expect(inactiveLabels).toHaveLength(1);
    });
  });

  describe('No orders state', () => {
    test('shows "No orders yet" when there are no orders', async () => {
      const emptyOrders = { listOrdersByCampaign: { orders: [], nextToken: null } };
      const mocks = createMocks(emptyOrders);
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('No orders yet')).toBeInTheDocument();
      });
    });
  });

  describe('QR codes are never shown', () => {
    test('does not render QR code images', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      const images = document.querySelectorAll('img[src*="qr"]');
      expect(images).toHaveLength(0);
    });

    test('does not render QR buttons', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      expect(screen.queryByLabelText(/qr/i)).not.toBeInTheDocument();
    });
  });

  describe('Key metrics', () => {
    test('shows total orders count', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Total Orders')).toBeInTheDocument();
      });

      const fourElements = screen.getAllByText('4');
      expect(fourElements.length).toBeGreaterThanOrEqual(1);
    });

    test('shows unique customers count', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Unique Customers')).toBeInTheDocument();
      });

      const fourElements = screen.getAllByText('4');
      expect(fourElements.length).toBeGreaterThanOrEqual(1);
    });
  });

  describe('Error state', () => {
    test('shows error message when orders query fails', async () => {
      const errorMock = {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: TEST_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
        },
        error: new Error('Network error loading orders'),
      };

      const mocks = [
        errorMock,
        {
          request: {
            query: GET_PAYMENT_METHODS_FOR_PROFILE,
            variables: { profileId: TEST_PROFILE_ID },
          },
          result: { data: mockPaymentMethods },
        },
      ];

      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText(/Failed to load summary/i)).toBeInTheDocument();
      });

      expect(screen.getByText(/Could not load the report\. Please reload and try again\./i)).toBeInTheDocument();
      expect(screen.queryByText(/Network error loading orders/i)).not.toBeInTheDocument();
    });
  });

  describe('Missing URL parameters', () => {
    test('renders empty summary when route params are absent', async () => {
      render(
        <MockedProvider mocks={[]}>
          <MemoryRouter initialEntries={['/no-params']}>
            <Routes>
              <Route path="/no-params" element={<CampaignSummaryPage />} />
            </Routes>
          </MemoryRouter>
        </MockedProvider>,
      );

      await waitFor(() => {
        expect(screen.getByText('Campaign Summary')).toBeInTheDocument();
      });

      expect(screen.getByText('No orders yet')).toBeInTheDocument();
      expect(screen.getByText('No product sales yet')).toBeInTheDocument();
    });
  });

  describe('Multi-page draining', () => {
    test('aggregates totals, payment methods, and top products across all pages', async () => {
      const page1 = {
        listOrdersByCampaign: {
          __typename: 'OrderConnection',
          orders: mockOrdersData.listOrdersByCampaign.orders.slice(0, 2),
          nextToken: 'tok-page-2',
        },
      };
      const page2 = {
        listOrdersByCampaign: {
          __typename: 'OrderConnection',
          orders: mockOrdersData.listOrdersByCampaign.orders.slice(2),
          nextToken: null,
        },
      };
      const mocks: MockedResponse[] = [
        {
          request: {
            query: LIST_ORDERS_BY_CAMPAIGN,
            variables: { campaignId: TEST_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
          },
          result: { data: page1 },
        },
        {
          request: {
            query: LIST_ORDERS_BY_CAMPAIGN,
            variables: { campaignId: TEST_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE, nextToken: 'tok-page-2' },
          },
          result: { data: page2 },
        },
        {
          request: {
            query: GET_CAMPAIGN_ACCESS,
            variables: { campaignId: TEST_CAMPAIGN_ID },
          },
          result: { data: { getCampaign: { __typename: 'Campaign', campaignId: TEST_CAMPAIGN_ID } } },
        },
        {
          request: {
            query: GET_PAYMENT_METHODS_FOR_PROFILE,
            variables: { profileId: TEST_PROFILE_ID },
          },
          result: { data: mockPaymentMethods },
        },
      ];

      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('$110.00')).toBeInTheDocument();
      });
      expect(screen.getByText('Total Orders').previousSibling).toHaveTextContent('4');
      expect(screen.getByText('Unique Customers').previousSibling).toHaveTextContent('4');
      expect(screen.getByText('Zelle')).toBeInTheDocument();
      expect(screen.getByText('Product B')).toBeInTheDocument();
      expect(screen.getByText('8 sold')).toBeInTheDocument();
    });

    test('surfaces an error instead of truncated totals when a continuation page fails', async () => {
      const mocks: MockedResponse[] = [
        {
          request: {
            query: LIST_ORDERS_BY_CAMPAIGN,
            variables: { campaignId: TEST_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
          },
          result: {
            data: {
              listOrdersByCampaign: {
                __typename: 'OrderConnection',
                orders: mockOrdersData.listOrdersByCampaign.orders.slice(0, 2),
                nextToken: 'tok-page-2',
              },
            },
          },
        },
        {
          request: {
            query: LIST_ORDERS_BY_CAMPAIGN,
            variables: { campaignId: TEST_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE, nextToken: 'tok-page-2' },
          },
          error: new Error('Page two boom'),
        },
        {
          request: {
            query: GET_PAYMENT_METHODS_FOR_PROFILE,
            variables: { profileId: TEST_PROFILE_ID },
          },
          result: { data: mockPaymentMethods },
        },
      ];

      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText(/Failed to load summary: Could not load the report\. Please reload and try again\./i)).toBeInTheDocument();
      });
      expect(screen.queryByText(/Page two boom/i)).not.toBeInTheDocument();
      expect(screen.queryByText('$70.00')).not.toBeInTheDocument();
    });

    test('fails closed when access is revoked mid-walk and page 2 returns an empty terminal page', async () => {
      const mocks: MockedResponse[] = [
        {
          request: {
            query: LIST_ORDERS_BY_CAMPAIGN,
            variables: { campaignId: TEST_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE },
          },
          result: {
            data: {
              listOrdersByCampaign: {
                __typename: 'OrderConnection',
                orders: mockOrdersData.listOrdersByCampaign.orders.slice(0, 2),
                nextToken: 'tok-page-2',
              },
            },
          },
        },
        {
          request: {
            query: LIST_ORDERS_BY_CAMPAIGN,
            variables: { campaignId: TEST_CAMPAIGN_ID, limit: REPORT_MAX_PAGE_SIZE, nextToken: 'tok-page-2' },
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
          request: {
            query: GET_CAMPAIGN_ACCESS,
            variables: { campaignId: TEST_CAMPAIGN_ID },
          },
          result: { data: { getCampaign: null } },
        },
        {
          request: {
            query: GET_PAYMENT_METHODS_FOR_PROFILE,
            variables: { profileId: TEST_PROFILE_ID },
          },
          result: { data: mockPaymentMethods },
        },
      ];

      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText(/Failed to load summary:/i)).toBeInTheDocument();
      });
      expect(screen.queryByText('$70.00')).not.toBeInTheDocument();
    });
  });
});
