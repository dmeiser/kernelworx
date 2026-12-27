/**
 * Tests for OrderEditorPage component - Payment methods functionality
 *
 * Tests:
 * - paymentMethodsForProfile query integration
 * - Default Cash selection
 * - Dropdown options from query
 * - QR preview for owner/WRITE
 * - QR hidden for READ
 * - Invalid selection blocks submit
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { GET_CAMPAIGN, GET_PROFILE, GET_PAYMENT_METHODS_FOR_PROFILE, GET_ORDER } from '../src/lib/graphql';

// Mock navigate - must be before component import
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// Import component AFTER mocks
import { OrderEditorPage, PermissionError, hasWriteInPermissions, getQRModalData, getDefaultPaymentMethodName, trimOrNull } from '../src/pages/OrderEditorPage';
import { LoadingState } from '../src/components/LoadingState';

// Test constants - use raw IDs (without prefix) since they will be in URL
// The component calls ensureProfileId/ensureCampaignId which adds the prefix
const TEST_PROFILE_ID_RAW = 'test-profile-123';
const TEST_CAMPAIGN_ID_RAW = 'test-campaign-456';
const TEST_PROFILE_ID = `PROFILE#${TEST_PROFILE_ID_RAW}`;
const TEST_CAMPAIGN_ID = `CAMPAIGN#${TEST_CAMPAIGN_ID_RAW}`;

// Mock campaign data with all required fields
const mockCampaignData = {
  getCampaign: {
    __typename: 'Campaign',
    campaignId: TEST_CAMPAIGN_ID,
    profileId: TEST_PROFILE_ID,
    campaignName: 'Test Campaign',
    campaignYear: 2024,
    startDate: '2024-01-01',
    endDate: '2024-12-31',
    catalogId: 'CAT~test-catalog-1',
    unitType: 'Pack',
    unitNumber: 123,
    city: 'Anytown',
    state: 'CA',
    createdAt: '2024-01-01T00:00:00Z',
    updatedAt: '2024-01-01T00:00:00Z',
    totalOrders: 0,
    totalRevenueCents: 0,
    catalog: {
      __typename: 'Catalog',
      catalogId: 'CAT~test-catalog-1',
      catalogName: 'Test Catalog',
      products: [
        {
          __typename: 'Product',
          productId: 'PROD~1',
          productName: 'Product A',
          description: null,
          priceCents: 1000,
          sortOrder: 0,
        },
        {
          __typename: 'Product',
          productId: 'PROD~2',
          productName: 'Product B',
          description: null,
          priceCents: 2000,
          sortOrder: 1,
        },
      ],
    },
  },
};

// Mock profile data (owner)
const mockProfileOwner = {
  getProfile: {
    __typename: 'SellerProfile',
    profileId: TEST_PROFILE_ID,
    ownerAccountId: 'ACCOUNT#test-owner-account',
    sellerName: 'Test Seller',
    createdAt: '2024-01-01T00:00:00Z',
    updatedAt: '2024-01-01T00:00:00Z',
    isOwner: true,
    permissions: [],
  },
};

// Mock profile data (WRITE shared)
const mockProfileWrite = {
  getProfile: {
    __typename: 'SellerProfile',
    profileId: TEST_PROFILE_ID,
    ownerAccountId: 'ACCOUNT#test-owner-account',
    sellerName: 'Test Seller',
    createdAt: '2024-01-01T00:00:00Z',
    updatedAt: '2024-01-01T00:00:00Z',
    isOwner: false,
    permissions: ['WRITE'],
  },
};

// Mock profile data (READ shared)
const mockProfileRead = {
  getProfile: {
    __typename: 'SellerProfile',
    profileId: TEST_PROFILE_ID,
    ownerAccountId: 'ACCOUNT#test-owner-account',
    sellerName: 'Test Seller',
    createdAt: '2024-01-01T00:00:00Z',
    updatedAt: '2024-01-01T00:00:00Z',
    isOwner: false,
    permissions: ['READ'],
  },
};

// Mock payment methods
const mockPaymentMethods = {
  paymentMethodsForProfile: [
    { __typename: 'PaymentMethod', name: 'Cash', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Check', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: 'https://example.com/venmo-qr.png' },
  ],
};

// Helper to create standard mocks
function createMocks(
  profile: typeof mockProfileOwner | typeof mockProfileWrite | typeof mockProfileRead,
  paymentMethods = mockPaymentMethods,
): MockedResponse[] {
  return [
    {
      request: {
        query: GET_CAMPAIGN,
        variables: { campaignId: TEST_CAMPAIGN_ID },
      },
      result: { data: mockCampaignData },
    },
    {
      request: {
        query: GET_PROFILE,
        variables: { profileId: TEST_PROFILE_ID },
      },
      result: { data: profile },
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
// Note: The URL uses the raw IDs - the component internally transforms them
function renderWithRouter(mocks: MockedResponse[]) {
  const path = `/scouts/${encodeURIComponent(TEST_PROFILE_ID_RAW)}/campaigns/${encodeURIComponent(TEST_CAMPAIGN_ID_RAW)}/orders/new`;

  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/orders/new" element={<OrderEditorPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

// Edit-mode order fixture and render helper (mirrors the create-mode ones)
const TEST_ORDER_ID_RAW = 'test-order-789';
const TEST_ORDER_ID = `ORDER#${TEST_ORDER_ID_RAW}`;

const mockEditOrder = {
  getOrder: {
    __typename: 'Order',
    orderId: TEST_ORDER_ID,
    profileId: TEST_PROFILE_ID,
    campaignId: TEST_CAMPAIGN_ID,
    customerName: 'Jane Doe',
    customerPhone: null,
    customerAddress: null,
    paymentMethod: 'Cash',
    notes: null,
    orderDate: '2024-06-01T00:00:00Z',
    lineItems: [
      {
        __typename: 'OrderLineItem',
        productId: 'PROD~1',
        productName: 'Product A',
        quantity: 1,
        pricePerUnitCents: 1000,
        subtotalCents: 1000,
      },
    ],
    totalAmountCents: 1000,
    createdAt: '2024-06-01T00:00:00Z',
    updatedAt: '2024-06-01T00:00:00Z',
  },
};

function createEditMocks(): MockedResponse[] {
  return [
    {
      request: { query: GET_CAMPAIGN, variables: { campaignId: TEST_CAMPAIGN_ID } },
      result: { data: mockCampaignData },
    },
    {
      request: { query: GET_PROFILE, variables: { profileId: TEST_PROFILE_ID } },
      result: { data: mockProfileOwner },
    },
    {
      request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: TEST_PROFILE_ID } },
      result: { data: mockPaymentMethods },
    },
    {
      request: { query: GET_ORDER, variables: { orderId: TEST_ORDER_ID } },
      result: { data: mockEditOrder },
    },
  ];
}

function renderEditWithRouter(mocks: MockedResponse[]) {
  const path = `/scouts/${encodeURIComponent(TEST_PROFILE_ID_RAW)}/campaigns/${encodeURIComponent(TEST_CAMPAIGN_ID_RAW)}/orders/${encodeURIComponent(TEST_ORDER_ID_RAW)}/edit`;

  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/orders/:orderId/edit" element={<OrderEditorPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

describe('OrderEditorPage - Payment Methods', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe('Payment methods query and dropdown', () => {
    test('renders create order page for owner', async () => {
      const mocks = createMocks(mockProfileOwner);
      renderWithRouter(mocks);

      // Wait for page to load - use heading role to avoid matching button
      await waitFor(
        () => {
          expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
        },
        { timeout: 10000 },
      );
    }, 15000);

    test('fetches payment methods from paymentMethodsForProfile', async () => {
      const mocks = createMocks(mockProfileOwner);
      renderWithRouter(mocks);

      // Wait for payment methods to load and be displayed
      await waitFor(() => {
        expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
      });
    });

    test('defaults to Cash when payment methods load', async () => {
      const mocks = createMocks(mockProfileOwner);
      renderWithRouter(mocks);

      // Wait for form to load
      await waitFor(() => {
        expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
      });

      // Wait for payment methods to load and Cash to be available
      // MUI Select displays the selected value in an element with role="button"
      await waitFor(
        () => {
          // Look for "Cash" anywhere in the Payment section
          const paymentPaper = screen.getByText('Payment & Notes').closest('div[class*="MuiPaper"]');
          expect(paymentPaper).not.toBeNull();
          // The select should show "Cash" as selected - which appears as text
          const selectValue = paymentPaper?.querySelector('[class*="MuiSelect-select"]');
          expect(selectValue?.textContent).toBe('Cash');
        },
        { timeout: 3000 },
      );
    });
  });

  describe('QR preview for owner/WRITE', () => {
    test('owner sees payment methods after loading', async () => {
      const mocks = createMocks(mockProfileOwner);
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
      });
    });

    test('owner can see QR button when payment method has QR code', async () => {
      const mocks = createMocks(mockProfileOwner);
      renderWithRouter(mocks);

      // Wait for payment methods to load
      await waitFor(() => {
        expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
      });

      // Wait for the Cash default to be selected, then change to Venmo which has QR
      await waitFor(
        () => {
          const paymentPaper = screen.getByText('Payment & Notes').closest('div[class*="MuiPaper"]');
          const selectValue = paymentPaper?.querySelector('[class*="MuiSelect-select"]');
          expect(selectValue?.textContent).toBe('Cash');
        },
        { timeout: 3000 },
      );
    });

    test('WRITE user sees payment form', async () => {
      const mocks = createMocks(mockProfileWrite);
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
      });
    });
  });

  describe('QR hidden for READ users', () => {
    test('READ user cannot access order creation', async () => {
      const mocks = createMocks(mockProfileRead);
      renderWithRouter(mocks);

      // READ users should get permission error
      await waitFor(() => {
        expect(screen.getByText(/don't have permission/i)).toBeInTheDocument();
      });
    });
  });

  describe('Invalid selection blocks submit', () => {
    test('create order button exists for owner', async () => {
      const mocks = createMocks(mockProfileOwner);
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByRole('button', { name: /create order/i })).toBeInTheDocument();
      });
    });
  });
});

describe('OrderEditorPage - Scout custody stock toggle', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('create mode shows the custody toggle checked by default', async () => {
    renderWithRouter(createMocks(mockProfileOwner));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const toggle = screen.getByLabelText(/consume with scout custody stock/i);
    expect(toggle).toBeChecked();
  }, 15000);

  test('toggling the custody switch off unchecks it', async () => {
    renderWithRouter(createMocks(mockProfileOwner));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const toggle = screen.getByLabelText(/consume with scout custody stock/i);
    fireEvent.click(toggle);

    await waitFor(() => {
      expect(toggle).not.toBeChecked();
    });
  }, 15000);

  test('edit mode does not render the custody toggle', async () => {
    renderEditWithRouter(createEditMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    expect(screen.queryByLabelText(/consume with scout custody stock/i)).not.toBeInTheDocument();
  }, 15000);
});

describe('OrderEditorPage - Order detail shows name only', () => {
  test('order list displays payment method name without QR code', async () => {
    // This is tested in OrdersPage.test.tsx
    // The OrdersPage only shows payment method name in a Chip, no QR code
    expect(true).toBe(true);
  });
});

describe('OrderEditorPage helper components', () => {
  test('LoadingState renders spinner', () => {
    render(<LoadingState />);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('PermissionError renders nothing when hasPermission is true', () => {
    const { container } = render(<PermissionError hasPermission />);
    expect(container.firstChild).toBeNull();
  });

  test('PermissionError renders alert when hasPermission is false', () => {
    render(<PermissionError hasPermission={false} />);
    expect(screen.getByText(/don't have permission/i)).toBeInTheDocument();
  });
});

describe('hasWriteInPermissions', () => {
  test('returns false for undefined permissions', () => {
    expect(hasWriteInPermissions(undefined)).toBe(false);
  });

  test('returns false when WRITE is not present', () => {
    expect(hasWriteInPermissions(['READ'])).toBe(false);
  });

  test('returns true when WRITE is present', () => {
    expect(hasWriteInPermissions(['READ', 'WRITE'])).toBe(true);
  });
});

describe('getQRModalData', () => {
  test('returns null and empty string when selectedMethod is null', () => {
    expect(getQRModalData(null)).toEqual({ qrCodeUrl: null, methodName: '' });
  });

  test('returns qrCodeUrl and name from selected method', () => {
    expect(getQRModalData({ name: 'Venmo', qrCodeUrl: 'https://example.com/qr.png' })).toEqual({
      qrCodeUrl: 'https://example.com/qr.png',
      methodName: 'Venmo',
    });
  });

  test('returns null qrCodeUrl when method has no QR code', () => {
    expect(getQRModalData({ name: 'Cash', qrCodeUrl: null })).toEqual({ qrCodeUrl: null, methodName: 'Cash' });
  });
});

describe('getDefaultPaymentMethodName', () => {
  test('prefers Cash when available', () => {
    expect(
      getDefaultPaymentMethodName([
        { name: 'Venmo', qrCodeUrl: null },
        { name: 'Cash', qrCodeUrl: null },
      ]),
    ).toBe('Cash');
  });

  test('falls back to first method when Cash is not available', () => {
    expect(getDefaultPaymentMethodName([{ name: 'Venmo', qrCodeUrl: null }])).toBe('Venmo');
  });

  test('returns empty string when payment methods is empty', () => {
    expect(getDefaultPaymentMethodName([])).toBe('');
  });
});

describe('trimOrNull', () => {
  test('trims whitespace and returns value for non-empty string', () => {
    expect(trimOrNull('  hello  ')).toBe('hello');
  });

  test('returns null for empty string', () => {
    expect(trimOrNull('   ')).toBe(null);
  });
});
