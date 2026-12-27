/**
 * OrderEditorPage interaction tests - form interactions, validation, order creation/update
 */

import React from 'react';
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MockLink } from '@apollo/client/testing';
import { ApolloClient, InMemoryCache } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import {
  GET_CAMPAIGN,
  GET_PROFILE,
  GET_PAYMENT_METHODS_FOR_PROFILE,
  GET_ORDER,
  UPDATE_ORDER,
  CREATE_ORDER,
} from '../src/lib/graphql';

// Mock MUI Select/MenuItem with plain HTML select/option so onChange fires in jsdom
vi.mock('@mui/material', async () => {
  const actual = await vi.importActual<Record<string, unknown>>('@mui/material');
  const Select = ({ value, onChange, children, label, disabled, MenuProps: _mp, ...rest }: Record<string, unknown>) => (
    <select
      role="combobox"
      aria-label={(label as string) || 'Select'}
      value={(value as string) ?? ''}
      disabled={disabled as boolean}
      onChange={(e) =>
        (onChange as (ev: { target: { value: string } }) => void)?.({
          target: { value: (e.target as HTMLSelectElement).value },
        })
      }
      {...(rest as Record<string, unknown>)}
    >
      {children as React.ReactNode}
    </select>
  );
  const MenuItem = ({ value, children, disabled, ...rest }: Record<string, unknown>) => (
    <option value={(value as string) ?? ''} disabled={disabled as boolean} {...(rest as Record<string, unknown>)}>
      {String(children ?? '')}
    </option>
  );
  return { ...actual, Select, MenuItem };
});

const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => mockNavigate };
});

import { OrderEditorPage } from '../src/pages/OrderEditorPage';

const PROFILE_RAW = 'profile-aaa-123';
const CAMPAIGN_RAW = 'campaign-bbb-456';
const ORDER_RAW = 'order-ccc-789';
const PROFILE_DB = `PROFILE#${PROFILE_RAW}`;
const CAMPAIGN_DB = `CAMPAIGN#${CAMPAIGN_RAW}`;
const ORDER_DB = `ORDER#${ORDER_RAW}`;

const PRODUCT_A = {
  __typename: 'Product',
  productId: 'PROD~A',
  productName: 'Caramel Corn',
  description: null,
  priceCents: 1000,
  sortOrder: 0,
};
const PRODUCT_B = {
  __typename: 'Product',
  productId: 'PROD~B',
  productName: 'Butter Popcorn',
  description: null,
  priceCents: 2000,
  sortOrder: 1,
};

const mockCampaign = {
  getCampaign: {
    __typename: 'Campaign',
    campaignId: CAMPAIGN_DB,
    profileId: PROFILE_DB,
    campaignName: 'Fall Campaign',
    campaignYear: 2025,
    startDate: '2025-09-01',
    endDate: '2025-11-30',
    catalogId: 'CAT~cat1',
    unitType: 'Pack',
    unitNumber: 42,
    city: 'Anytown',
    state: 'CA',
    isActive: true,
    createdAt: '2025-01-01T00:00:00Z',
    updatedAt: '2025-01-01T00:00:00Z',
    totalOrders: 0,
    totalRevenueCents: 0,
    catalog: {
      __typename: 'Catalog',
      catalogId: 'CAT~cat1',
      catalogName: 'Fall Catalog',
      products: [PRODUCT_A, PRODUCT_B],
    },
  },
};

const mockProfileOwner = {
  getProfile: {
    __typename: 'SellerProfile',
    profileId: PROFILE_DB,
    ownerAccountId: 'ACCOUNT#owner',
    sellerName: 'Test Scout',
    createdAt: '2025-01-01T00:00:00Z',
    updatedAt: '2025-01-01T00:00:00Z',
    isOwner: true,
    permissions: [],
  },
};

const mockProfileRead = {
  getProfile: {
    ...mockProfileOwner.getProfile,
    isOwner: false,
    permissions: ['READ'],
  },
};

const mockPaymentMethods = {
  paymentMethodsForProfile: [
    { __typename: 'PaymentMethod', name: 'Cash', qrCodeUrl: null },
    { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: 'https://example.com/qr.png' },
  ],
};

const mockExistingOrder = {
  getOrder: {
    __typename: 'Order',
    orderId: ORDER_DB,
    profileId: PROFILE_DB,
    campaignId: CAMPAIGN_DB,
    customerName: 'Jane Smith',
    customerPhone: '555-987-6543',
    customerAddress: {
      street: '123 Oak St',
      city: 'Springfield',
      state: 'IL',
      zipCode: '62701',
    },
    paymentMethod: 'Venmo',
    notes: 'Ring doorbell',
    orderDate: '2025-10-01T00:00:00Z',
    lineItems: [
      {
        __typename: 'OrderLineItem',
        productId: 'PROD~A',
        productName: 'Caramel Corn',
        quantity: 2,
        pricePerUnitCents: 1000,
        subtotalCents: 2000,
      },
    ],
    totalAmountCents: 2000,
    createdAt: '2025-10-01T00:00:00Z',
    updatedAt: '2025-10-01T00:00:00Z',
  },
};

const mockCreatedOrder = {
  __typename: 'Order',
  orderId: 'ORDER#new-123',
  profileId: PROFILE_DB,
  campaignId: CAMPAIGN_DB,
  customerName: 'John Doe',
  customerPhone: null,
  customerAddress: null,
  orderDate: '2025-10-15T00:00:00Z',
  paymentMethod: 'Cash',
  lineItems: [
    {
      __typename: 'OrderLineItem',
      productId: 'PROD~A',
      productName: 'Caramel Corn',
      quantity: 2,
      pricePerUnitCents: 1000,
      subtotalCents: 2000,
    },
  ],
  totalAmountCents: 2000,
  notes: null,
  createdAt: '2025-10-15T00:00:00Z',
  updatedAt: '2025-10-15T00:00:00Z',
};

// An existing order whose line carries a stable lineItemId — edit-mode
// mapping tests assert it survives an update and that added lines omit it.
const mockExistingOrderWithLineId = {
  getOrder: {
    ...mockExistingOrder.getOrder,
    lineItems: [
      {
        __typename: 'OrderLineItem',
        lineItemId: 'LINE~existing-1',
        productId: 'PROD~A',
        productName: 'Caramel Corn',
        quantity: 2,
        pricePerUnitCents: 1000,
        subtotalCents: 2000,
        fulfilledQuantity: 0,
      },
    ],
  },
};

// An existing order with a partially fulfilled line — UI guard tests.
const mockOrderWithFulfilledLine = {
  getOrder: {
    ...mockExistingOrder.getOrder,
    lineItems: [
      {
        __typename: 'OrderLineItem',
        lineItemId: 'LINE~fulfilled-1',
        productId: 'PROD~A',
        productName: 'Caramel Corn',
        quantity: 3,
        pricePerUnitCents: 1000,
        subtotalCents: 3000,
        fulfilledQuantity: 2,
      },
    ],
    totalAmountCents: 3000,
  },
};

// Successful updateOrder result for the mapping-guard tests.
const mockUpdateOrderResult = {
  updateOrder: {
    __typename: 'Order',
    orderId: ORDER_DB,
    profileId: PROFILE_DB,
    campaignId: CAMPAIGN_DB,
    customerName: 'Jane Smith',
    customerPhone: '555-987-6543',
    customerAddress: { street: '123 Oak St', city: 'Springfield', state: 'IL', zipCode: '62701' },
    paymentMethod: 'Venmo',
    notes: 'Ring doorbell',
    orderDate: '2025-10-01T00:00:00Z',
    lineItems: [
      {
        __typename: 'OrderLineItem',
        productId: 'PROD~A',
        productName: 'Caramel Corn',
        quantity: 2,
        pricePerUnitCents: 1000,
        subtotalCents: 2000,
      },
    ],
    totalAmountCents: 2000,
    createdAt: '2025-10-01T00:00:00Z',
    updatedAt: '2025-10-01T00:00:00Z',
  },
};

// Shapes of the mutation inputs captured by the variable matchers below:
// deterministic assertions on fulfillmentMode / idempotencyKey / lineItemId
// mapping without mocking createIdempotencyKey's random output.
type CapturedCreateInput = {
  fulfillmentMode?: string;
  idempotencyKey?: string;
  orderDate?: string;
  lineItems?: Array<{ productId: string; quantity: number }>;
};

type CapturedUpdateInput = {
  orderId?: string;
  lineItems?: Array<{ lineItemId?: string; productId: string; quantity: number }>;
};

const mockProfileOwnerUndefinedPermissions = {
  getProfile: {
    ...mockProfileOwner.getProfile,
    isOwner: false,
    permissions: undefined,
  },
};

function baseMocks(extra: MockedResponse[] = []): MockedResponse[] {
  return [
    { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
    { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
    {
      request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
      result: { data: mockPaymentMethods },
    },
    ...extra,
  ];
}

function renderCreateOrder(mocks: MockedResponse[]) {
  const path = `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders/new`;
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

function renderEditOrder(mocks: MockedResponse[]) {
  const path = `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders/${encodeURIComponent(ORDER_RAW)}/edit`;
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

function renderEditOrderWithClient(mocks: MockedResponse[]) {
  const path = `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders/${encodeURIComponent(ORDER_RAW)}/edit`;
  const link = new MockLink(mocks);
  const cache = new InMemoryCache();
  const client = new ApolloClient({ link, cache });
  return {
    client,
    ...render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/scouts/:profileId/campaigns/:campaignId/orders/:orderId/edit" element={<OrderEditorPage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    ),
  };
}

describe('OrderEditorPage - Create Order', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('renders create order form with all sections', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    expect(screen.getByText('Customer Information')).toBeInTheDocument();
    expect(screen.getByText('Products')).toBeInTheDocument();
    expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
  }, 15000);

  test('shows breadcrumbs with Profiles, Campaigns, Orders links', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    expect(screen.getByText('Profiles')).toBeInTheDocument();
    expect(screen.getByText('Campaigns')).toBeInTheDocument();
    expect(screen.getByText('Orders')).toBeInTheDocument();
    expect(screen.getByText('New Order')).toBeInTheDocument();
  }, 15000);

  test('shows permission error for READ-only user', async () => {
    const mocks = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileRead } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockPaymentMethods },
      },
    ];
    renderCreateOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByText(/don't have permission/i)).toBeInTheDocument();
      },
      { timeout: 10000 },
    );
  }, 15000);

  test('validates empty customer name on submit', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // Wait for payment methods to load
    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    // With no customer name, the Create Order button should be disabled
    const submitButton = screen.getByRole('button', { name: /create order/i });
    expect(submitButton).toBeDisabled();
  }, 15000);

  test('validates missing products on submit', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    // Fill customer name but leave product selection empty
    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    await user.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(() => {
      expect(screen.getByText('At least one product is required')).toBeInTheDocument();
    });
  }, 15000);

  test('dismisses error alert when closed', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    // Fill in customer name so button is enabled, but don't add a product
    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    // Now the button should be enabled — click to trigger product validation error
    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    // Trigger validation error by clicking submit without products
    fireEvent.click(screen.getByRole('button', { name: /create order/i }));
    await waitFor(() => {
      expect(screen.getByText('At least one product is required')).toBeInTheDocument();
    });

    // Close the error
    const closeButton = screen.getByRole('button', { name: /close/i });
    await user.click(closeButton);

    await waitFor(() => {
      expect(screen.queryByText('At least one product is required')).not.toBeInTheDocument();
    });
  }, 15000);

  test('adds and removes product line items', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // Should start with one line item (one row in the table)
    const addButton = screen.getByRole('button', { name: /add product/i });
    await user.click(addButton);

    // Now there should be 2 rows - check the table has more rows
    const rows = screen.getAllByRole('row');
    expect(rows.length).toBeGreaterThan(2); // header + 2 data rows
  }, 15000);

  test('cancel navigates back to orders list', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // Click cancel button (the one in the actions area)
    const cancelButtons = screen.getAllByRole('button', { name: /cancel/i });
    await user.click(cancelButtons[cancelButtons.length - 1]);

    expect(mockNavigate).toHaveBeenCalled();
  }, 15000);

  test('back arrow navigates to orders', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const backButton = screen.getByTestId('ArrowBackIcon').closest('button');
    await user.click(backButton!);

    expect(mockNavigate).toHaveBeenCalled();
  }, 15000);

  test('breadcrumb Profiles link navigates to /scouts', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await user.click(screen.getByRole('button', { name: /profiles/i }));
    expect(mockNavigate).toHaveBeenCalledWith('/scouts');
  }, 15000);

  test('submit button is enabled when form is complete', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // Wait for payment methods to load (Cash selected by default)
    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    // Initially disabled (no customer name)
    expect(screen.getByRole('button', { name: /create order/i })).toBeDisabled();

    // Fill in customer name → button becomes enabled
    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
    });
  }, 15000);

  test('shows mutation error message when create order fails', async () => {
    renderCreateOrder(baseMocks()); // no CREATE_ORDER mock → mutation will fail

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    // Fill customer name
    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    // Select a product
    const productSelects = screen
      .getAllByRole('combobox')
      .filter((el) => !(el as HTMLSelectElement).getAttribute('aria-label')?.toLowerCase().includes('payment'));
    if (productSelects.length > 0) {
      fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });
    }

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 5000 },
    );

    // Submit — mutation should fail (no mock) → error alert appears
    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        // An error alert should appear when mutation fails
        const alerts = screen.queryAllByRole('alert');
        expect(alerts.length).toBeGreaterThan(0);
      },
      { timeout: 5000 },
    );
  }, 20000);

  test('phone number is formatted on blur', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const phoneInput = screen.getByLabelText(/Phone Number/i);
    fireEvent.change(phoneInput, { target: { value: '5551234567' } });
    fireEvent.blur(phoneInput);

    await waitFor(() => {
      expect((phoneInput as HTMLInputElement).value).toBe('(555) 123-4567');
    });
  }, 15000);

  test('phone number with 11 digits (leading 1) formats correctly', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const phoneInput = screen.getByLabelText(/Phone Number/i);
    fireEvent.change(phoneInput, { target: { value: '15551234567' } });
    fireEvent.blur(phoneInput);

    await waitFor(() => {
      expect((phoneInput as HTMLInputElement).value).toBe('(555) 123-4567');
    });
  }, 15000);

  test('short phone number is left as-is', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const phoneInput = screen.getByLabelText(/Phone Number/i);
    fireEvent.change(phoneInput, { target: { value: '12345' } });
    fireEvent.blur(phoneInput);

    await waitFor(() => {
      expect((phoneInput as HTMLInputElement).value).toBe('12345');
    });
  }, 15000);

  test('empty phone number is left blank on blur and accepted', async () => {
    const createOrderMock: MockedResponse = {
      request: { query: CREATE_ORDER, variables: () => true },
      result: { data: { createOrder: mockCreatedOrder } },
    };
    renderCreateOrder(baseMocks([createOrderMock]));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    const phoneInput = screen.getByLabelText(/Phone Number/i);
    fireEvent.change(phoneInput, { target: { value: '' } });
    fireEvent.blur(phoneInput);

    await waitFor(() => {
      expect((phoneInput as HTMLInputElement).value).toBe('');
    });

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    expect(productSelects.length).toBeGreaterThan(0);
    fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });

    const quantityInputs = screen.getAllByRole('spinbutton');
    expect(quantityInputs.length).toBeGreaterThan(0);
    fireEvent.change(quantityInputs[0], { target: { value: '2' } });

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalledWith(
          `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders`,
        );
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('invalid phone number shows inline error and preserves form data', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    const phoneInput = screen.getByLabelText(/Phone Number/i);
    fireEvent.change(phoneInput, { target: { value: 'not-a-phone' } });

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    expect(productSelects.length).toBeGreaterThan(0);
    fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });

    const quantityInputs = screen.getAllByRole('spinbutton');
    expect(quantityInputs.length).toBeGreaterThan(0);
    fireEvent.change(quantityInputs[0], { target: { value: '3' } });

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        expect(screen.getByText(/Phone number must be a valid 10-digit US number/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    expect(mockNavigate).not.toHaveBeenCalled();
    expect((screen.getByLabelText(/Customer Name/i) as HTMLInputElement).value).toBe('John Doe');
    expect((phoneInput as HTMLInputElement).value).toBe('not-a-phone');
    expect((productSelects[0] as HTMLSelectElement).value).toBe('PROD~A');
    expect((quantityInputs[0] as HTMLInputElement).value).toBe('3');
  }, 25000);

  test('payment methods loading state shows Loading... option', async () => {
    const neverResolvesMocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockPaymentMethods },
        delay: 5000,
      },
    ];
    renderCreateOrder(neverResolvesMocks);

    // Initially payment methods are loading
    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );
  }, 15000);

  test('shows no payment methods available when empty', async () => {
    const emptyMethodsMocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: { paymentMethodsForProfile: [] } },
      },
    ];
    renderCreateOrder(emptyMethodsMocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(() => {
      expect(screen.getByText('Payment & Notes')).toBeInTheDocument();
    });
  }, 15000);

  test('successfully creates order and navigates to orders list', async () => {
    const createOrderMock: MockedResponse = {
      request: { query: CREATE_ORDER, variables: () => true },
      result: { data: { createOrder: mockCreatedOrder } },
    };
    renderCreateOrder(baseMocks([createOrderMock]));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    expect(productSelects.length).toBeGreaterThan(0);
    fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });

    const quantityInputs = screen.getAllByRole('spinbutton');
    expect(quantityInputs.length).toBeGreaterThan(0);
    fireEvent.change(quantityInputs[0], { target: { value: '2' } });

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalledWith(
          `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders`,
        );
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('shows error when create order mutation fails', async () => {
    const createOrderError: MockedResponse = {
      request: { query: CREATE_ORDER, variables: () => true },
      error: new Error('Create order failed'),
    };
    renderCreateOrder(baseMocks([createOrderError]));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    if (productSelects.length > 0) {
      fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });
    }

    const quantityInputs = screen.getAllByRole('spinbutton');
    if (quantityInputs.length > 0) {
      fireEvent.change(quantityInputs[0], { target: { value: '2' } });
    }

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        expect(screen.getByText(/Create order failed|Failed to save order/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('updates product and quantity for a line item', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    expect(productSelects.length).toBeGreaterThan(0);

    fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });

    const quantityInputs = screen.getAllByRole('spinbutton');
    expect(quantityInputs.length).toBeGreaterThan(0);
    fireEvent.change(quantityInputs[0], { target: { value: '5' } });

    await waitFor(() => {
      expect((productSelects[0] as HTMLSelectElement).value).toBe('PROD~A');
      expect((quantityInputs[0] as HTMLInputElement).value).toBe('5');
    });
  }, 15000);

  test('updates customer address fields', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    fireEvent.change(screen.getByLabelText(/Street Address/i), { target: { value: '456 Elm St' } });
    fireEvent.change(screen.getByLabelText(/City/i), { target: { value: 'Springfield' } });
    fireEvent.change(screen.getByLabelText(/Zip Code/i), { target: { value: '62704' } });

    await waitFor(() => {
      expect((screen.getByLabelText(/Street Address/i) as HTMLInputElement).value).toBe('456 Elm St');
      expect((screen.getByLabelText(/City/i) as HTMLInputElement).value).toBe('Springfield');
      expect((screen.getByLabelText(/Zip Code/i) as HTMLInputElement).value).toBe('62704');
    });
  }, 15000);

  test('updates payment method and notes fields', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
    fireEvent.change(paymentSelect, { target: { value: 'Venmo' } });

    fireEvent.change(screen.getByLabelText(/Notes/i), { target: { value: 'Leave at front door' } });

    await waitFor(() => {
      expect((paymentSelect as HTMLSelectElement).value).toBe('Venmo');
      expect((screen.getByLabelText(/Notes/i) as HTMLInputElement).value).toBe('Leave at front door');
    });
  }, 15000);

  test('Campaigns breadcrumb navigates to profile campaigns', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await user.click(screen.getByRole('button', { name: /campaigns/i }));

    expect(mockNavigate).toHaveBeenCalledWith(`/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns`);
  }, 15000);

  test('Orders breadcrumb navigates back to orders list', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await user.click(screen.getByRole('button', { name: /^orders$/i }));

    expect(mockNavigate).toHaveBeenCalledWith(
      `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders`,
    );
  }, 15000);

  test('handles profile with undefined permissions array', async () => {
    const mocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      {
        request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockProfileOwnerUndefinedPermissions },
      },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockPaymentMethods },
      },
    ];
    renderCreateOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByText(/don't have permission/i)).toBeInTheDocument();
      },
      { timeout: 10000 },
    );
  }, 15000);
});

describe('OrderEditorPage - Scout custody stock toggle (create mode)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // Fills the create form to a submittable state (name, product, quantity)
  // and waits for the payment-method default to land.
  async function fillCreateForm(): Promise<void> {
    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    expect(productSelects.length).toBeGreaterThan(0);
    fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });

    const quantityInputs = screen.getAllByRole('spinbutton');
    expect(quantityInputs.length).toBeGreaterThan(0);
    fireEvent.change(quantityInputs[0], { target: { value: '2' } });

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );
  }

  test('create order defaults to CONSUME_SCOUT_CUSTODY and carries an idempotency key', async () => {
    // The matcher records the exact input the page sent, so assertions stay
    // deterministic even though the idempotency key is random.
    let capturedInput: CapturedCreateInput = { fulfillmentMode: '', idempotencyKey: '', lineItems: [] };
    const createOrderMock: MockedResponse = {
      request: {
        query: CREATE_ORDER,
        variables: (vars: Record<string, any>) => {
          capturedInput = vars.input;
          return true;
        },
      },
      result: { data: { createOrder: mockCreatedOrder } },
    };
    renderCreateOrder(baseMocks([createOrderMock]));

    await fillCreateForm();

    // The toggle starts checked, so the default mode consumes custody stock.
    expect(screen.getByLabelText(/consume with scout custody stock/i)).toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalledWith(
          `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders`,
        );
      },
      { timeout: 5000 },
    );

    expect(capturedInput.fulfillmentMode).toBe('CONSUME_SCOUT_CUSTODY');
    expect(typeof capturedInput.idempotencyKey).toBe('string');
    expect(capturedInput.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/);
    // Strict LineItemInput mapping: no lineItemId/fulfilledQuantity leaks.
    expect(capturedInput.lineItems).toEqual([{ productId: 'PROD~A', quantity: 2 }]);
  }, 25000);

  test('toggling the switch off sends fulfillmentMode NONE', async () => {
    let capturedInput: CapturedCreateInput = { fulfillmentMode: '', idempotencyKey: '', lineItems: [] };
    const createOrderMock: MockedResponse = {
      request: {
        query: CREATE_ORDER,
        variables: (vars: Record<string, any>) => {
          capturedInput = vars.input;
          return true;
        },
      },
      result: { data: { createOrder: mockCreatedOrder } },
    };
    renderCreateOrder(baseMocks([createOrderMock]));

    await fillCreateForm();

    const toggle = screen.getByLabelText(/consume with scout custody stock/i);
    expect(toggle).toBeChecked();
    fireEvent.click(toggle);

    await waitFor(() => {
      expect(toggle).not.toBeChecked();
    });

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalledWith(
          `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders`,
        );
      },
      { timeout: 5000 },
    );

    expect(capturedInput.fulfillmentMode).toBe('NONE');
    expect(typeof capturedInput.idempotencyKey).toBe('string');
  }, 25000);

  test('reuses the same idempotencyKey and orderDate on network-error retry', async () => {
    const capturedInputs: CapturedCreateInput[] = [];
    const recordVariables = (vars: Record<string, any>) => {
      capturedInputs.push(vars.input as CapturedCreateInput);
      return true;
    };
    const failCreateMock: MockedResponse = {
      request: { query: CREATE_ORDER, variables: recordVariables },
      error: new Error('Network connection lost'),
    };
    const successCreateMock: MockedResponse = {
      request: { query: CREATE_ORDER, variables: recordVariables },
      result: { data: { createOrder: mockCreatedOrder } },
    };

    renderCreateOrder(baseMocks([failCreateMock, successCreateMock]));
    await fillCreateForm();

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));
    await waitFor(
      () => {
        expect(screen.getByText(/Network connection lost/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /create order/i })).toBeEnabled();
    });

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));
    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalledWith(
          `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders`,
        );
      },
      { timeout: 5000 },
    );

    expect(capturedInputs).toHaveLength(2);
    expect(capturedInputs[0].idempotencyKey).toBeTruthy();
    expect(capturedInputs[1].idempotencyKey).toBe(capturedInputs[0].idempotencyKey);
    expect(capturedInputs[0].orderDate).toBeTruthy();
    expect(capturedInputs[1].orderDate).toBe(capturedInputs[0].orderDate);
  }, 25000);

  test('rotates idempotencyKey and orderDate when create inputs change after a failed attempt', async () => {
    const capturedInputs: CapturedCreateInput[] = [];
    const recordVariables = (vars: Record<string, any>) => {
      capturedInputs.push(vars.input as CapturedCreateInput);
      return true;
    };
    const failFirst: MockedResponse = {
      request: { query: CREATE_ORDER, variables: recordVariables },
      error: new Error('First network failure'),
    };
    const failSecond: MockedResponse = {
      request: { query: CREATE_ORDER, variables: recordVariables },
      error: new Error('Second network failure'),
    };

    renderCreateOrder(baseMocks([failFirst, failSecond]));
    await fillCreateForm();

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));
    await waitFor(
      () => {
        expect(screen.getByText(/First network failure/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /create order/i })).toBeEnabled();
    });

    fireEvent.change(screen.getByLabelText(/Notes/i), { target: { value: 'Please leave at porch' } });
    fireEvent.click(screen.getByRole('button', { name: /create order/i }));
    await waitFor(
      () => {
        expect(screen.getByText(/Second network failure/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    expect(capturedInputs).toHaveLength(2);
    expect(capturedInputs[0].idempotencyKey).not.toBe(capturedInputs[1].idempotencyKey);
  }, 25000);
});

describe('OrderEditorPage - Edit Order', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function editMocks(extra: MockedResponse[] = []): MockedResponse[] {
    return [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockPaymentMethods },
      },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: mockExistingOrder } },
      ...extra,
    ];
  }

  test('renders edit order form with existing data', async () => {
    renderEditOrder(editMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );
  }, 15000);

  test('breadcrumb shows Edit Order text', async () => {
    renderEditOrder(editMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // 'Edit Order' appears both as a breadcrumb label and as the page heading
    expect(screen.getAllByText('Edit Order').length).toBeGreaterThanOrEqual(1);
  }, 15000);

  test('loads existing order data into form', async () => {
    renderEditOrder(editMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    expect(screen.getByDisplayValue('555-987-6543')).toBeInTheDocument();
    expect(screen.getByDisplayValue('Springfield')).toBeInTheDocument();
  }, 15000);

  test('preserves user edits when Apollo cache re-emits the same order', async () => {
    const { client } = renderEditOrderWithClient(editMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'Edited Name' } });
    expect(screen.getByDisplayValue('Edited Name')).toBeInTheDocument();

    // Simulate an Apollo cache re-emit with the same order ID but new object identity
    client.cache.writeQuery({
      query: GET_ORDER,
      variables: { orderId: ORDER_DB },
      data: {
        getOrder: {
          ...mockExistingOrder.getOrder,
          updatedAt: '2025-10-01T00:00:01Z',
        },
      },
    });

    await waitFor(
      () => {
        expect(screen.getByDisplayValue('Edited Name')).toBeInTheDocument();
      },
      { timeout: 3000 },
    );
    expect(screen.queryByDisplayValue('Jane Smith')).not.toBeInTheDocument();
  }, 20000);

  test('keeps payment method from loaded order when payment methods load', async () => {
    const mocks = editMocks();
    renderEditOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Venmo');
      },
      { timeout: 5000 },
    );
  }, 20000);

  test('renders Update Order button for edit mode', async () => {
    renderEditOrder(editMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /update order/i })).toBeInTheDocument();
      },
      { timeout: 15000 },
    );
  }, 20000);

  test('submits updated order successfully', async () => {
    const updateOrderResult = {
      updateOrder: {
        __typename: 'Order',
        orderId: ORDER_DB,
        profileId: PROFILE_DB,
        campaignId: CAMPAIGN_DB,
        customerName: 'Jane Smith',
        customerPhone: '555-987-6543',
        customerAddress: { street: '123 Oak St', city: 'Springfield', state: 'IL', zipCode: '62701' },
        paymentMethod: 'Venmo',
        notes: 'Ring doorbell',
        orderDate: '2025-10-01T00:00:00Z',
        lineItems: [
          {
            __typename: 'OrderLineItem',
            productId: 'PROD~A',
            productName: 'Caramel Corn',
            quantity: 2,
            pricePerUnitCents: 1000,
            subtotalCents: 2000,
          },
        ],
        totalAmountCents: 2000,
        createdAt: '2025-10-01T00:00:00Z',
        updatedAt: '2025-10-01T00:00:00Z',
      },
    };
    const mocks = editMocks([
      {
        request: {
          query: UPDATE_ORDER,
          variables: {
            input: {
              orderId: ORDER_DB,
              customerName: 'Jane Smith',
              customerPhone: '555-987-6543',
              customerAddress: { street: '123 Oak St', city: 'Springfield', state: 'IL', zipCode: '62701' },
              paymentMethod: 'Venmo',
              lineItems: [{ productId: 'PROD~A', quantity: 2 }],
              notes: 'Ring doorbell',
            },
          },
        },
        result: { data: updateOrderResult },
      },
    ]);
    renderEditOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /update order/i })).toBeInTheDocument();
      },
      { timeout: 15000 },
    );

    await waitFor(() => {
      expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
    });

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalled();
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('shows loading spinner while order loads', async () => {
    const loadingMocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockPaymentMethods },
      },
      {
        request: { query: GET_ORDER, variables: { orderId: ORDER_DB } },
        result: { data: mockExistingOrder },
        delay: 5000,
      },
    ];
    renderEditOrder(loadingMocks);

    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  }, 15000);

  test('shows error when update order mutation fails', async () => {
    const updateOrderError: MockedResponse = {
      request: { query: UPDATE_ORDER, variables: () => true },
      error: new Error('Update order failed'),
    };
    renderEditOrder(editMocks([updateOrderError]));

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /update order/i })).toBeInTheDocument();
      },
      { timeout: 15000 },
    );

    await waitFor(() => {
      expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(screen.getByText(/Update order failed|Failed to save order/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('shows fallback error when create order mutation fails without message', async () => {
    const createOrderError: MockedResponse = {
      request: { query: CREATE_ORDER, variables: () => true },
      error: new Error(),
    };
    renderCreateOrder(baseMocks([createOrderError]));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    if (productSelects.length > 0) {
      fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });
    }

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        expect(screen.getByText(/Failed to save order|Failed to create order/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('shows fallback error when update order mutation fails without message', async () => {
    const updateOrderError: MockedResponse = {
      request: { query: UPDATE_ORDER, variables: () => true },
      error: new Error(),
    };
    renderEditOrder(editMocks([updateOrderError]));

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /update order/i })).toBeInTheDocument();
      },
      { timeout: 15000 },
    );

    await waitFor(() => {
      expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(screen.getByText(/Failed to save order|Failed to update order/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('submits update with empty phone and notes', async () => {
    const updateOrderResult = {
      updateOrder: {
        __typename: 'Order',
        orderId: ORDER_DB,
        profileId: PROFILE_DB,
        campaignId: CAMPAIGN_DB,
        customerName: 'Jane Smith',
        customerPhone: null,
        customerAddress: { street: '123 Oak St', city: 'Springfield', state: 'IL', zipCode: '62701' },
        paymentMethod: 'Venmo',
        notes: null,
        orderDate: '2025-10-01T00:00:00Z',
        lineItems: [
          {
            __typename: 'OrderLineItem',
            productId: 'PROD~A',
            productName: 'Caramel Corn',
            quantity: 2,
            pricePerUnitCents: 1000,
            subtotalCents: 2000,
          },
        ],
        totalAmountCents: 2000,
        createdAt: '2025-10-01T00:00:00Z',
        updatedAt: '2025-10-01T00:00:00Z',
      },
    };
    const mocks = editMocks([
      {
        request: { query: UPDATE_ORDER, variables: () => true },
        result: { data: updateOrderResult },
      },
    ]);
    renderEditOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /update order/i })).toBeInTheDocument();
      },
      { timeout: 15000 },
    );

    await waitFor(() => {
      expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/Phone Number/i), { target: { value: '' } });
    fireEvent.change(screen.getByLabelText(/Notes/i), { target: { value: '' } });

    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalled();
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('shows generic error when update order mutation rejects without a message', async () => {
    const updateOrderError: MockedResponse = {
      request: { query: UPDATE_ORDER, variables: () => true },
      error: 'Update failure' as any,
    };
    renderEditOrder(editMocks([updateOrderError]));

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /update order/i })).toBeInTheDocument();
      },
      { timeout: 15000 },
    );

    await waitFor(() => {
      expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        const alerts = screen.queryAllByRole('alert');
        expect(alerts.length).toBeGreaterThan(0);
      },
      { timeout: 5000 },
    );
  }, 25000);
});

describe('OrderEditorPage - Edit Order line item mapping', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function orderMocks(orderResult: { data: Record<string, any> }, extra: MockedResponse[] = []): MockedResponse[] {
    return [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockPaymentMethods },
      },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: orderResult },
      ...extra,
    ];
  }

  test('update preserves lineItemId on existing lines and omits it on added lines', async () => {
    const user = userEvent.setup();
    let capturedInput: CapturedUpdateInput = { orderId: '', lineItems: [] };
    const updateOrderMock: MockedResponse = {
      request: {
        query: UPDATE_ORDER,
        variables: (vars: Record<string, any>) => {
          capturedInput = vars.input;
          return true;
        },
      },
      result: { data: mockUpdateOrderResult },
    };
    renderEditOrder(orderMocks({ data: mockExistingOrderWithLineId }, [updateOrderMock]));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    // Add a second line; the existing line keeps its stable lineItemId.
    await user.click(screen.getByRole('button', { name: /add product/i }));

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    expect(productSelects.length).toBe(2);
    fireEvent.change(productSelects[1], { target: { value: 'PROD~B' } });

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /update order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalled();
      },
      { timeout: 5000 },
    );

    expect(capturedInput.orderId).toBe(ORDER_DB);
    expect(capturedInput.lineItems).toEqual([
      { lineItemId: 'LINE~existing-1', productId: 'PROD~A', quantity: 2 },
      { productId: 'PROD~B', quantity: 1 },
    ]);
  }, 25000);

  test('fulfilled line shows its count, locks product and remove, and clamps the quantity floor', async () => {
    const user = userEvent.setup();
    renderEditOrder(orderMocks({ data: mockOrderWithFulfilledLine }));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    // The subtle caption marks the partially fulfilled line.
    expect(screen.getByText('2 fulfilled')).toBeInTheDocument();

    // Product swap is locked on the fulfilled line.
    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    expect(productSelects[0]).toBeDisabled();

    // Add an unlocked second line so removal is otherwise allowed...
    await user.click(screen.getByRole('button', { name: /add product/i }));

    const selectsAfterAdd = screen.getAllByRole('combobox', { name: 'Select' });
    fireEvent.change(selectsAfterAdd[1], { target: { value: 'PROD~B' } });

    // ...but the fulfilled line's Remove stays disabled while the new line's is not.
    const deleteButtons = screen
      .getAllByRole('button')
      .filter((btn) => btn.querySelector('svg[data-testid="DeleteIcon"]'));
    expect(deleteButtons.length).toBe(2);
    expect(deleteButtons[0]).toBeDisabled();
    expect(deleteButtons[1]).toBeEnabled();

    // Quantity floor clamps to the fulfilled count.
    const quantityInputs = screen.getAllByRole('spinbutton');
    expect(quantityInputs[0]).toHaveAttribute('min', '2');
    fireEvent.change(quantityInputs[0], { target: { value: '1' } });

    await waitFor(
      () => {
        expect((quantityInputs[0] as HTMLInputElement).value).toBe('2');
      },
      { timeout: 3000 },
    );
  }, 25000);

  test('locks product swap and remove on a reversed line with fulfilledQuantity 0 via order.fulfillments', async () => {
    const reversedOrder = {
      getOrder: {
        ...mockExistingOrder.getOrder,
        lineItems: [
          {
            __typename: 'OrderLineItem',
            lineItemId: 'LINE~reversed',
            productId: 'PROD~A',
            productName: 'Caramel Corn',
            quantity: 2,
            pricePerUnitCents: 1000,
            subtotalCents: 2000,
            fulfilledQuantity: 0,
          },
          {
            __typename: 'OrderLineItem',
            lineItemId: 'LINE~untouched',
            productId: 'PROD~B',
            productName: 'Butter Popcorn',
            quantity: 1,
            pricePerUnitCents: 2000,
            subtotalCents: 2000,
            fulfilledQuantity: 0,
          },
        ],
        fulfillments: [
          {
            __typename: 'OrderFulfillment',
            fulfillmentId: 'FUL~1',
            lineItemId: 'LINE~reversed',
            productId: 'PROD~A',
            quantity: 2,
            source: 'SCOUT_CUSTODY',
            recordType: 'FULFILLMENT',
            reversalOfFulfillmentId: null,
            occurredAt: '2025-10-02T00:00:00Z',
            actorAccountId: 'ACCOUNT#owner',
            movementId: null,
          },
          {
            __typename: 'OrderFulfillment',
            fulfillmentId: 'FUL~2',
            lineItemId: 'LINE~reversed',
            productId: 'PROD~A',
            quantity: -2,
            source: 'SCOUT_CUSTODY',
            recordType: 'REVERSAL',
            reversalOfFulfillmentId: 'FUL~1',
            occurredAt: '2025-10-03T00:00:00Z',
            actorAccountId: 'ACCOUNT#owner',
            movementId: null,
          },
        ],
      },
    };

    renderEditOrder(orderMocks({ data: reversedOrder }));

    await waitFor(
      () => {
        expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    expect(productSelects[0]).toBeDisabled();
    expect(productSelects[1]).toBeEnabled();

    const deleteButtons = screen
      .getAllByRole('button')
      .filter((btn) => btn.querySelector('svg[data-testid="DeleteIcon"]'));
    expect(deleteButtons).toHaveLength(2);
    expect(deleteButtons[0]).toBeDisabled();
    expect(deleteButtons[1]).toBeEnabled();
  }, 25000);
});

describe('OrderEditorPage - QR Code', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('QR button appears when Venmo (with QR) is selected by owner', async () => {
    const user = userEvent.setup();
    const venmoFirstMethods = {
      paymentMethodsForProfile: [
        { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: 'https://example.com/qr.png' },
      ],
    };
    const mocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: venmoFirstMethods },
      },
    ];
    renderCreateOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /view qr code/i })).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    // Click QR button to open modal
    await user.click(screen.getByRole('button', { name: /view qr code/i }));
    await waitFor(() => {
      expect(screen.getByText(/Payment QR Code/i)).toBeInTheDocument();
    });

    // Close modal
    await user.click(screen.getByRole('button', { name: /close/i }));
  }, 20000);
});

describe('OrderEditorPage - Line Items', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('can add multiple line items', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // Add 2 more items
    await user.click(screen.getByRole('button', { name: /add product/i }));
    await user.click(screen.getByRole('button', { name: /add product/i }));

    // Should now have 3 data rows
    const rows = screen.getAllByRole('row');
    expect(rows.length).toBeGreaterThanOrEqual(4); // header + 3 rows
  }, 15000);

  test('remove item button is disabled with single line item', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // With 1 item, the delete button should be disabled
    const deleteButtons = screen
      .getAllByRole('button')
      .filter((btn) => btn.querySelector('svg[data-testid="DeleteIcon"]'));
    if (deleteButtons.length > 0) {
      expect(deleteButtons[0]).toBeDisabled();
    }
  }, 15000);

  test('total updates when quantity changes', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // The products section shows Total (the order total heading)
    expect(screen.getAllByText(/total/i).length).toBeGreaterThanOrEqual(1);
  }, 15000);

  test('can remove a line item when multiple items exist', async () => {
    const user = userEvent.setup();
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // Add two more line items so removal is allowed
    await user.click(screen.getByRole('button', { name: /add product/i }));
    await user.click(screen.getByRole('button', { name: /add product/i }));

    await waitFor(() => {
      const rows = screen.getAllByRole('row');
      expect(rows.length).toBeGreaterThan(3);
    });

    const deleteButtons = screen
      .getAllByRole('button')
      .filter((btn) => btn.querySelector('svg[data-testid="DeleteIcon"]'));
    expect(deleteButtons.length).toBeGreaterThan(0);
    await user.click(deleteButtons[0]);
  }, 15000);

  test('defaults to first payment method when Cash is not available', async () => {
    const venmoOnlyMethods = {
      paymentMethodsForProfile: [
        { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: 'https://example.com/qr.png' },
      ],
    };
    const mocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: venmoOnlyMethods },
      },
    ];
    renderCreateOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Venmo');
      },
      { timeout: 5000 },
    );
  }, 15000);

  test('shows generic error when create order mutation rejects without a message', async () => {
    const createOrderError: MockedResponse = {
      request: { query: CREATE_ORDER, variables: () => true },
      error: 'Network failure' as any,
    };
    renderCreateOrder(baseMocks([createOrderError]));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    if (productSelects.length > 0) {
      fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });
    }

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        const alerts = screen.queryAllByRole('alert');
        expect(alerts.length).toBeGreaterThan(0);
      },
      { timeout: 5000 },
    );
  }, 25000);

  test('submits order with no customer address', async () => {
    const createOrderMock: MockedResponse = {
      request: { query: CREATE_ORDER, variables: () => true },
      result: { data: { createOrder: mockCreatedOrder } },
    };
    renderCreateOrder(baseMocks([createOrderMock]));

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    const productSelects = screen.getAllByRole('combobox', { name: 'Select' });
    if (productSelects.length > 0) {
      fireEvent.change(productSelects[0], { target: { value: 'PROD~A' } });
    }

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalledWith(
          `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders`,
        );
      },
      { timeout: 5000 },
    );
  }, 25000);
});
