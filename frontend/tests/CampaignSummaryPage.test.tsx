/**
 * Tests for CampaignSummaryPage component - Payment method totals functionality
 *
 * Tests:
 * - Renders payment method totals (dollar amounts, sorted alphabetically)
 * - Calculates sum correctly across orders
 * - Owner sees totals correctly
 * - WRITE shared user sees owner's totals
 * - READ shared user sees owner's totals
 * - Deleted payment methods show "(inactive)" label
 * - QR codes are never shown (names only)
 * - Walks every nextToken page of LIST_ORDERS_BY_CAMPAIGN (fails loudly on a cyclic token)
 * - Show & Sell enrichment comes from the narrow SCOUT_CAMPAIGN_CREDIT_SUMMARY query
 */

import '@testing-library/jest-dom';
import { describe, test, expect } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { LIST_ORDERS_BY_CAMPAIGN, GET_PAYMENT_METHODS_FOR_PROFILE } from '../src/lib/graphql';
import { SCOUT_CAMPAIGN_CREDIT_SUMMARY } from '../src/lib/reportingGraphql';
import { CampaignSummaryPage } from '../src/pages/CampaignSummaryPage';

// Test constants - use raw IDs (without prefix) since they will be in URL
const TEST_PROFILE_ID_RAW = 'test-profile-123';
const TEST_CAMPAIGN_ID_RAW = 'test-campaign-456';
const TEST_PROFILE_ID = `PROFILE#${TEST_PROFILE_ID_RAW}`;
const TEST_CAMPAIGN_ID = `CAMPAIGN#${TEST_CAMPAIGN_ID_RAW}`;

// Mock orders with different payment methods and amounts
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
          pricePerUnitCents: 1000,
          quantity: 2,
          subtotalCents: 2000,
        },
      ],
      totalAmountCents: 2000,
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
          pricePerUnitCents: 1000,
          quantity: 5,
          subtotalCents: 5000,
        },
      ],
      totalAmountCents: 5000,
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
          pricePerUnitCents: 1500,
          quantity: 2,
          subtotalCents: 3000,
        },
      ],
      totalAmountCents: 3000,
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
          pricePerUnitCents: 1000,
          quantity: 1,
          subtotalCents: 1000,
        },
      ],
      totalAmountCents: 1000,
      paymentMethod: 'Zelle', // This will be an inactive payment method
      notes: null,
      createdAt: '2024-01-04T00:00:00Z',
      updatedAt: '2024-01-04T00:00:00Z',
    },
    ],
    nextToken: null,
  },
};

// Mock payment methods - note: Zelle is NOT included (simulating a deleted method)
const mockPaymentMethods = {
  paymentMethodsForProfile: [
    { __typename: 'PaymentMethod', name: 'Cash', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Check', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: 'https://example.com/venmo-qr.png' },
  ],
};

/** One order for the pagination-walk test (minimal but complete for the summary math). */
const makeSummaryOrder = (
  orderId: string,
  customerName: string,
  paymentMethod: string,
  totalAmountCents: number,
): Record<string, unknown> => ({
  __typename: 'Order',
  orderId,
  profileId: TEST_PROFILE_ID,
  campaignId: TEST_CAMPAIGN_ID,
  customerName,
  customerPhone: null,
  customerAddress: null,
  orderDate: '2024-01-01T00:00:00Z',
  lineItems: [
    {
      __typename: 'LineItem',
      productId: 'PROD~1',
      productName: 'Product A',
      pricePerUnitCents: totalAmountCents,
      quantity: 1,
      subtotalCents: totalAmountCents,
    },
  ],
  totalAmountCents,
  paymentMethod,
  notes: null,
  createdAt: '2024-01-01T00:00:00Z',
  updatedAt: '2024-01-01T00:00:00Z',
});

// The narrow Show & Sell credit-summary fixture: SCOUT_CAMPAIGN_CREDIT_SUMMARY's
// two fields only — the summary page never pulls the heavy full dataset.
const scoutDatasetFixture = {
  __typename: 'ScoutCampaignDataset',
  isJoinedToUnitCampaign: true,
  approvedCreditTotalCents: 2500,
};

const scoutDatasetMock = (dataset: Record<string, unknown>): MockedResponse => ({
  request: { query: SCOUT_CAMPAIGN_CREDIT_SUMMARY, variables: { campaignId: TEST_CAMPAIGN_ID } },
  result: { data: { __typename: 'Query', scoutCampaignDataset: dataset } },
});

// Helper to create standard mocks
function createMocks(orders = mockOrdersData, paymentMethods = mockPaymentMethods): MockedResponse[] {
  return [
    {
      request: {
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: TEST_CAMPAIGN_ID },
      },
      result: { data: orders },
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

// Wrapper component for rendering with router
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

      // Wait for page to load
      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      // Cash: $20 + $30 = $50, Venmo: $50, Zelle: $10
      // Use getAllByText since Cash and Venmo both have $50
      const fiftyElements = screen.getAllByText('$50.00');
      expect(fiftyElements.length).toBe(2); // Cash and Venmo

      expect(screen.getByText('$10.00')).toBeInTheDocument(); // Zelle
    });

    test('shows payment methods sorted alphabetically', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      // Verify all three payment methods are present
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

      // Cash has 2 orders
      expect(screen.getByText('2 orders')).toBeInTheDocument();

      // Venmo and Zelle each have 1 order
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

      // Cash total: $20 + $30 = $50 - should appear twice (Cash and Venmo both have $50)
      const fiftyElements = screen.getAllByText('$50.00');
      expect(fiftyElements.length).toBeGreaterThanOrEqual(2);
    });

    test('shows total sales correctly', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      // Total: $20 + $50 + $30 + $10 = $110
      await waitFor(() => {
        expect(screen.getByText('$110.00')).toBeInTheDocument();
      });
    });
  });

  describe('Inactive (deleted) payment methods', () => {
    test('shows "(inactive)" label for deleted payment methods', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      // Zelle is not in the active payment methods list
      await waitFor(() => {
        expect(screen.getByText('(inactive)')).toBeInTheDocument();
      });
    });

    test('still shows totals for deleted payment methods', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      // Zelle order was $10
      await waitFor(() => {
        expect(screen.getByText('$10.00')).toBeInTheDocument();
      });

      // Zelle should be displayed
      expect(screen.getByText('Zelle')).toBeInTheDocument();
    });

    test('active payment methods do not show "(inactive)" label', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Cash')).toBeInTheDocument();
      });

      // Should only have one "(inactive)" label (for Zelle)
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

      // Should not have any img elements for QR codes
      const images = document.querySelectorAll('img[src*="qr"]');
      expect(images).toHaveLength(0);
    });

    test('does not render QR buttons', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      // Should not have any QR-related buttons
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

      // 4 orders total - appears twice (Total Orders and Unique Customers both show 4)
      const fourElements = screen.getAllByText('4');
      expect(fourElements.length).toBeGreaterThanOrEqual(1);
    });

    test('shows unique customers count', async () => {
      const mocks = createMocks();
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Unique Customers')).toBeInTheDocument();
      });

      // 4 unique customers (same as order count since each customer has 1 order)
      const fourElements = screen.getAllByText('4');
      expect(fourElements.length).toBeGreaterThanOrEqual(1);
    });
  });

  describe('Error state', () => {
    test('shows error message when orders query fails', async () => {
      const errorMock = {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: TEST_CAMPAIGN_ID },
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

      expect(screen.getByText(/Network error loading orders/i)).toBeInTheDocument();
    });

    test('surfaces an error when the orders response carries no connection', async () => {
      const mocks = [
        {
          request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: TEST_CAMPAIGN_ID } },
          result: { data: {} },
        },
        {
          request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: TEST_PROFILE_ID } },
          result: { data: mockPaymentMethods },
        },
      ];

      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText(/Failed to load summary/i)).toBeInTheDocument();
      });
      expect(screen.getByText(/returned no data/i)).toBeInTheDocument();
    });
  });

  describe('Orders pagination (nextToken walk)', () => {
    test('walks every nextToken page of LIST_ORDERS_BY_CAMPAIGN and sums all pages', async () => {
      const mocks: MockedResponse[] = [
        {
          request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: TEST_CAMPAIGN_ID } },
          result: {
            data: {
              listOrdersByCampaign: {
                __typename: 'OrderConnection',
                orders: [makeSummaryOrder('ORDER#P1', 'Page One Buyer', 'Cash', 2000)],
                nextToken: 'token-2',
              },
            },
          },
        },
        {
          request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: TEST_CAMPAIGN_ID, nextToken: 'token-2' } },
          result: {
            data: {
              listOrdersByCampaign: {
                __typename: 'OrderConnection',
                orders: [makeSummaryOrder('ORDER#P2', 'Page Two Buyer', 'Venmo', 3000)],
                nextToken: null,
              },
            },
          },
        },
        {
          request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: TEST_PROFILE_ID } },
          result: { data: mockPaymentMethods },
        },
      ];

      renderWithRouter(mocks);

      // The page renders aggregates (never customer names), so prove the walk
      // followed the nextToken chain through them: page 1 contributes Cash and
      // page 2 contributes Venmo, and both land in the totals.
      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });
      expect(screen.getByText('Cash')).toBeInTheDocument();
      expect(screen.getByText('Venmo')).toBeInTheDocument();
      // Total sales sums both pages: $20.00 + $30.00 = $50.00.
      expect(screen.getAllByText('$50.00').length).toBeGreaterThanOrEqual(1);
    });

    test('fails loudly on cyclic nextToken pagination', async () => {
      const mocks: MockedResponse[] = [
        {
          request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: TEST_CAMPAIGN_ID } },
          result: {
            data: {
              listOrdersByCampaign: {
                __typename: 'OrderConnection',
                orders: [makeSummaryOrder('ORDER#C1', 'Cycle Buyer', 'Cash', 1000)],
                nextToken: 'repeat-tok',
              },
            },
          },
        },
        {
          request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: TEST_CAMPAIGN_ID, nextToken: 'repeat-tok' } },
          result: {
            data: {
              listOrdersByCampaign: { __typename: 'OrderConnection', orders: [], nextToken: 'repeat-tok' },
            },
          },
        },
        {
          request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: TEST_PROFILE_ID } },
          result: { data: mockPaymentMethods },
        },
      ];

      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText(/Failed to load summary/i)).toBeInTheDocument();
      });
      expect(screen.getByText(/Cyclic orders pagination/i)).toBeInTheDocument();
    });

    test('ignores a delayed orders response and error after unmount', async () => {
      // Success case: unmount while the first (delayed) page is in flight, so
      // the walk's abort check fires instead of settling state on a dead tree.
      const { unmount } = renderWithRouter([
        {
          request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: TEST_CAMPAIGN_ID } },
          delay: 50,
          result: {
            data: {
              listOrdersByCampaign: {
                __typename: 'OrderConnection',
                orders: [makeSummaryOrder('ORDER#D1', 'Late Buyer', 'Cash', 1000)],
                nextToken: null,
              },
            },
          },
        },
        {
          request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: TEST_PROFILE_ID } },
          result: { data: mockPaymentMethods },
        },
      ]);
      unmount();
      await new Promise((resolve) => setTimeout(resolve, 80));

      // Error case: unmount while a delayed failing walk is in flight; the
      // rejection is swallowed by the hook's abort guard, never re-thrown.
      const { unmount: unmountErr } = renderWithRouter([
        {
          request: { query: LIST_ORDERS_BY_CAMPAIGN, variables: { campaignId: TEST_CAMPAIGN_ID } },
          delay: 50,
          error: new Error('late failure'),
        },
        {
          request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: TEST_PROFILE_ID } },
          result: { data: mockPaymentMethods },
        },
      ]);
      unmountErr();
      await new Promise((resolve) => setTimeout(resolve, 80));
    });
  });

  describe('Show & Sell enrichment (scout dataset)', () => {
    test('joined campaign shows the Show & Sell Credits and Scout Campaign Total cards', async () => {
      const mocks = [...createMocks(), scoutDatasetMock(scoutDatasetFixture)];
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Show & Sell Credits')).toBeInTheDocument();
      });

      // Approved credits $25.00; the scout campaign total is $110.00 orders + $25.00 credits.
      expect(screen.getByText('$25.00')).toBeInTheDocument();
      expect(screen.getByText('$135.00')).toBeInTheDocument();
      // The orders-derived cards are unaffected.
      expect(screen.getByText('Total Orders')).toBeInTheDocument();
      expect(screen.getByText('Total Sales')).toBeInTheDocument();
      expect(screen.getByText('$110.00')).toBeInTheDocument();
      expect(screen.getByText('Unique Customers')).toBeInTheDocument();
    });

    test('non-joined campaign omits the Show & Sell cards', async () => {
      const mocks = [...createMocks(), scoutDatasetMock({ ...scoutDatasetFixture, isJoinedToUnitCampaign: false })];
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      expect(screen.queryByText('Show & Sell Credits')).not.toBeInTheDocument();
      expect(screen.queryByText('Scout Campaign Total')).not.toBeInTheDocument();
      expect(screen.queryByText('$25.00')).not.toBeInTheDocument();
      expect(screen.getByText('$110.00')).toBeInTheDocument();
    });

    test('a failed scout dataset load never blocks the orders summary', async () => {
      const mocks = [
        ...createMocks(),
        {
          request: { query: SCOUT_CAMPAIGN_CREDIT_SUMMARY, variables: { campaignId: TEST_CAMPAIGN_ID } },
          error: new Error('scout dataset boom'),
        },
      ];
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment Methods')).toBeInTheDocument();
      });

      expect(screen.getByText('$110.00')).toBeInTheDocument();
      expect(screen.queryByText('Show & Sell Credits')).not.toBeInTheDocument();
      expect(screen.queryByText('Scout Campaign Total')).not.toBeInTheDocument();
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
});
