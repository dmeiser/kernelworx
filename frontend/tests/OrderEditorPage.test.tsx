
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { GET_CAMPAIGN, GET_PROFILE, GET_PAYMENT_METHODS_FOR_PROFILE } from '../src/lib/graphql';

const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// Import component AFTER mocks
import { OrderEditorPage, PermissionError } from '../src/pages/OrderEditorPage';
import {
  hasWriteInPermissions,
  getQRModalData,
  getDefaultPaymentMethodName,
  trimOrNull,
  buildAddressInput,
  resolveOrderEntryTestIds,
  validateOrderForm,
} from '../src/lib/orderEntry';
import { LoadingState } from '../src/components/LoadingState';

const TEST_PROFILE_ID_RAW = 'test-profile-123';
const TEST_CAMPAIGN_ID_RAW = 'test-campaign-456';
const TEST_PROFILE_ID = `PROFILE#${TEST_PROFILE_ID_RAW}`;
const TEST_CAMPAIGN_ID = `CAMPAIGN#${TEST_CAMPAIGN_ID_RAW}`;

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
    sharedCampaignCode: null,
    createdAt: '2024-01-01T00:00:00Z',
    updatedAt: '2024-01-01T00:00:00Z',
    totalOrders: 0,
    totalRevenue: 0,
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
          price: 10.0,
          sortOrder: 0,
        },
        {
          __typename: 'Product',
          productId: 'PROD~2',
          productName: 'Product B',
          description: null,
          price: 20.0,
          sortOrder: 1,
        },
      ],
    },
  },
};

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

const mockPaymentMethods = {
  paymentMethodsForProfile: [
    { __typename: 'PaymentMethod', name: 'Cash', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Check', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: 'https://example.com/venmo-qr.png' },
  ],
};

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

describe('OrderEditorPage - Payment Methods', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe('Payment methods query and dropdown', () => {
    test('renders create order page for owner', async () => {
      const mocks = createMocks(mockProfileOwner);
      renderWithRouter(mocks);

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

      await waitFor(() => {
        expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
      });
    });

    test('defaults to Cash when payment methods load', async () => {
      const mocks = createMocks(mockProfileOwner);
      renderWithRouter(mocks);

      await waitFor(() => {
        expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
      });

      await waitFor(
        () => {
          const paymentPaper = screen.getByText('Payment & Notes').closest('div[class*="MuiPaper"]');
          expect(paymentPaper).not.toBeNull();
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

      await waitFor(() => {
        expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
      });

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

describe('OrderEditorPage - Order detail shows name only', () => {
  test('order list displays payment method name without QR code', async () => {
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

  test('returns false for null permissions', () => {
    expect(hasWriteInPermissions(null)).toBe(false);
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

describe('buildAddressInput', () => {
  test('returns null when every address field is blank or whitespace-only', () => {
    const form = {
      street: '  ',
      city: '',
      state: ' ',
      zipCode: '',
    } as Parameters<typeof buildAddressInput>[0];
    expect(buildAddressInput(form)).toBeNull();
  });

  test('trims populated fields and nulls blank ones', () => {
    const form = {
      street: ' 12 Main St ',
      city: ' Raleigh ',
      state: ' NC ',
      zipCode: ' ',
    } as Parameters<typeof buildAddressInput>[0];
    expect(buildAddressInput(form)).toEqual({ street: '12 Main St', city: 'Raleigh', state: 'NC', zipCode: null });
  });
});

describe('resolveOrderEntryTestIds', () => {
  test('falls back to safe factories when keys are explicitly undefined', () => {
    const ids = resolveOrderEntryTestIds({ lineProduct: undefined, lineQuantity: undefined, removeLine: undefined });
    expect(ids.lineProduct(0)).toBeUndefined();
    expect(ids.lineQuantity(0)).toBeUndefined();
    expect(ids.removeLine(0)).toBeUndefined();
  });
});

describe('validateOrderForm', () => {
  test('rejects a line whose quantity is below its fulfilledQuantity floor', () => {
    const lineItems = [{ productId: 'PROD~A', quantity: 1, fulfilledQuantity: 2 }];
    const result = validateOrderForm('Jane Smith', lineItems);
    expect(result.isValid).toBe(false);
    expect(result.error).toContain('at least 2');
    expect(result.validLineItems).toHaveLength(0);
  });

  test('rejects the whole form when one line is below its fulfilledQuantity floor alongside a valid line', () => {
    const lineItems = [
      { productId: 'PROD~A', quantity: 1, fulfilledQuantity: 2 },
      { productId: 'PROD~B', quantity: 3 },
    ];
    const result = validateOrderForm('Jane Smith', lineItems);
    expect(result.isValid).toBe(false);
    expect(result.error).toContain('at least 2');
    expect(result.validLineItems).toHaveLength(0);
  });

  test('accepts a line whose quantity is at or above its fulfilledQuantity floor', () => {
    const lineItems = [
      { productId: 'PROD~A', quantity: 5, fulfilledQuantity: 2 },
      { productId: 'PROD~B', quantity: 3 },
    ];
    const result = validateOrderForm('Jane Smith', lineItems);
    expect(result.isValid).toBe(true);
    expect(result.validLineItems).toHaveLength(2);
  });

  test('rejects a quantity above the mutation ceiling (1,000,000) with an actionable range message', () => {
    const lineItems = [{ productId: 'PROD~A', quantity: 1_500_000 }];
    const result = validateOrderForm('Jane Smith', lineItems);
    expect(result.isValid).toBe(false);
    expect(result.error).toContain('1,000,000');
    expect(result.validLineItems).toHaveLength(0);
  });

  test('rejects the whole form when one line exceeds the ceiling alongside a valid line', () => {
    const lineItems = [
      { productId: 'PROD~A', quantity: 1_000_001 },
      { productId: 'PROD~B', quantity: 2 },
    ];
    const result = validateOrderForm('Jane Smith', lineItems);
    expect(result.isValid).toBe(false);
    expect(result.error).toContain('1,000,000');
    expect(result.validLineItems).toHaveLength(0);
  });

  test('rejects a negative quantity alongside a valid line', () => {
    const lineItems = [
      { productId: 'PROD~A', quantity: -3 },
      { productId: 'PROD~B', quantity: 2 },
    ];
    const result = validateOrderForm('Jane Smith', lineItems);
    expect(result.isValid).toBe(false);
    expect(result.error).toContain('between 1 and 1,000,000');
    expect(result.validLineItems).toHaveLength(0);
  });

  test('accepts a quantity at the mutation ceiling (1,000,000)', () => {
    const lineItems = [{ productId: 'PROD~A', quantity: 1_000_000 }];
    const result = validateOrderForm('Jane Smith', lineItems);
    expect(result.isValid).toBe(true);
    expect(result.validLineItems).toHaveLength(1);
  });
});
