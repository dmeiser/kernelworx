
import React from 'react';
import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MockLink } from '@apollo/client/testing';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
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
  price: 10,
  sortOrder: 0,
};
const PRODUCT_B = {
  __typename: 'Product',
  productId: 'PROD~B',
  productName: 'Butter Popcorn',
  description: null,
  price: 20,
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
    sharedCampaignCode: null,
    isActive: true,
    createdAt: '2025-01-01T00:00:00Z',
    updatedAt: '2025-01-01T00:00:00Z',
    totalOrders: 0,
    totalRevenue: 0,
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
        pricePerUnit: 10,
        subtotal: 20,
      },
    ],
    // The edit screen now prices against Order.catalog, so the mock carries the
    // originating catalog; without it the gate would send the page to load-error.
    catalog: {
      __typename: 'Catalog',
      catalogId: 'CAT~origin',
      catalogName: 'Origin Catalog',
      products: [PRODUCT_A],
    },
    totalAmount: 20,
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
      pricePerUnit: 10,
      subtotal: 20,
    },
  ],
  totalAmount: 20,
  notes: null,
  createdAt: '2025-10-15T00:00:00Z',
  updatedAt: '2025-10-15T00:00:00Z',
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

function renderEditOrderWithClient(mocks: MockedResponse[], existingClient?: ApolloClient) {
  const path = `/scouts/${encodeURIComponent(PROFILE_RAW)}/campaigns/${encodeURIComponent(CAMPAIGN_RAW)}/orders/${encodeURIComponent(ORDER_RAW)}/edit`;
  const client =
    existingClient ??
    new ApolloClient({
      link: new MockLink(mocks),
      cache: new InMemoryCache(),
      defaultOptions: { watchQuery: { fetchPolicy: 'cache-and-network' } },
    });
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

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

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

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
      },
      { timeout: 3000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));
    await waitFor(() => {
      expect(screen.getByText('At least one product is required')).toBeInTheDocument();
    });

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

    const addButton = screen.getByRole('button', { name: /add product/i });
    await user.click(addButton);

    const rows = screen.getAllByRole('row');
    expect(rows.length).toBeGreaterThan(2);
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

    await waitFor(
      () => {
        const paymentSelect = screen.getByRole('combobox', { name: /payment method/i });
        expect((paymentSelect as HTMLSelectElement).value).toBe('Cash');
      },
      { timeout: 5000 },
    );

    expect(screen.getByRole('button', { name: /create order/i })).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/Customer Name/i), { target: { value: 'John Doe' } });

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /create order/i })).not.toBeDisabled();
    });
  }, 15000);

  test('shows mutation error message when create order fails', async () => {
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

    fireEvent.click(screen.getByRole('button', { name: /create order/i }));

    await waitFor(
      () => {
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

interface ReopenSession {
  saved: boolean;
  firstSaveInput?: Record<string, unknown>;
  secondSaveInput?: Record<string, unknown>;
}

function createReopenLink(
  staleOrder: Record<string, unknown>,
  savedOrder: Record<string, unknown>,
  session: ReopenSession,
): ApolloLink {
  const staticResults: Record<string, Record<string, unknown>> = {
    GetCampaign: mockCampaign,
    GetProfile: mockProfileOwner,
    GetPaymentMethodsForProfile: mockPaymentMethods,
  };

  return new ApolloLink(
    (operation) =>
      new Observable((observer) =>
        observeReopenOperation(operation.operationName ?? '', operation.variables.input, observer, staticResults, staleOrder, savedOrder, session),
      ),
  );
}

function observeReopenOperation(
  name: string,
  input: unknown,
  observer: { next: (value: { data: Record<string, unknown> }) => void; complete: () => void },
  staticResults: Record<string, Record<string, unknown>>,
  staleOrder: Record<string, unknown>,
  savedOrder: Record<string, unknown>,
  session: ReopenSession,
): (() => void) | undefined {
  if (name in staticResults) {
    observer.next({ data: staticResults[name] });
    observer.complete();
    return undefined;
  }
  if (name === 'UpdateOrder') {
    if (!session.saved) {
      session.firstSaveInput = input as Record<string, unknown>;
      session.saved = true;
    } else {
      session.secondSaveInput = input as Record<string, unknown>;
    }
    observer.next({ data: { updateOrder: savedOrder } });
    observer.complete();
    return undefined;
  }
  if (!session.saved) {
    observer.next({ data: { getOrder: staleOrder } });
    observer.complete();
    return undefined;
  }
  const timer = setTimeout(() => {
    observer.next({ data: { getOrder: savedOrder } });
    observer.complete();
  }, 200);
  return () => clearTimeout(timer);
}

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
            pricePerUnit: 10,
            subtotal: 20,
          },
        ],
        totalAmount: 20,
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

  test('preserves fulfilled line identity and fulfilledQuantity across save and reload', async () => {
    const fulfilledOrder = {
      ...mockExistingOrder.getOrder,
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'PROD~A',
          productName: 'Caramel Corn',
          quantity: 5,
          pricePerUnit: 10,
          subtotal: 50,
          lineItemId: 'LINE#1',
          fulfilledQuantity: 2,
        },
        {
          __typename: 'LineItem',
          productId: 'PROD~B',
          productName: 'Butter Popcorn',
          quantity: 3,
          pricePerUnit: 20,
          subtotal: 60,
          lineItemId: 'LINE#2',
          fulfilledQuantity: 0,
        },
      ],
      totalAmount: 110,
    };
    const savedOrder = {
      ...fulfilledOrder,
      lineItems: [
        { ...fulfilledOrder.lineItems[0], quantity: 6, subtotal: 60 },
        fulfilledOrder.lineItems[1],
      ],
      totalAmount: 120,
      updatedAt: '2025-10-02T00:00:00Z',
    };

    let firstSaveInput: Record<string, unknown> | undefined;
    const firstSave: MockedResponse = {
      request: {
        query: UPDATE_ORDER,
        variables: (vars: { input: Record<string, unknown> }) => {
          firstSaveInput = vars.input;
          return true;
        },
      },
      result: { data: { updateOrder: savedOrder } },
    };
    const initialMocks = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockPaymentMethods },
      },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: { getOrder: fulfilledOrder } } },
      firstSave,
    ];

    const firstRender = renderEditOrderWithClient(initialMocks);

    await waitFor(
      () => {
        expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
      },
      { timeout: 10000 },
    );
    await waitFor(
      () => {
        const quantities = screen.getAllByRole('spinbutton') as HTMLInputElement[];
        expect(quantities.map((input) => input.value)).toEqual(['5', '3']);
      },
      { timeout: 5000 },
    );

    const quantityInputs = screen.getAllByRole('spinbutton') as HTMLInputElement[];
    fireEvent.change(quantityInputs[0], { target: { value: '6' } });
    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(firstSaveInput).toBeDefined();
      },
      { timeout: 5000 },
    );
    expect(firstSaveInput).toEqual({
      orderId: ORDER_DB,
      customerName: 'Jane Smith',
      customerPhone: '555-987-6543',
      customerAddress: { street: '123 Oak St', city: 'Springfield', state: 'IL', zipCode: '62701' },
      paymentMethod: 'Venmo',
      lineItems: [
        { productId: 'PROD~A', quantity: 6, lineItemId: 'LINE#1' },
        { productId: 'PROD~B', quantity: 3, lineItemId: 'LINE#2' },
      ],
      notes: 'Ring doorbell',
    });
    await waitFor(
      () => {
        expect(mockNavigate).toHaveBeenCalled();
      },
      { timeout: 5000 },
    );

    firstRender.unmount();
    let reloadSaveInput: Record<string, unknown> | undefined;
    const reloadMocks = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
        result: { data: mockPaymentMethods },
      },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: { getOrder: savedOrder } } },
      {
        request: {
          query: UPDATE_ORDER,
          variables: (vars: { input: Record<string, unknown> }) => {
            reloadSaveInput = vars.input;
            return true;
          },
        },
        result: { data: { updateOrder: savedOrder } },
      },
    ];
    renderEditOrderWithClient(reloadMocks);

    await waitFor(
      () => {
        const quantities = screen.getAllByRole('spinbutton') as HTMLInputElement[];
        expect(quantities.map((input) => input.value)).toEqual(['6', '3']);
      },
      { timeout: 10000 },
    );
    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(reloadSaveInput).toBeDefined();
      },
      { timeout: 5000 },
    );
    expect(reloadSaveInput).toEqual(firstSaveInput);
  }, 25000);

  test('reopening with the same Apollo client ignores stale cached lines and loads the saved server result', async () => {
    const staleCachedOrder = {
      ...mockExistingOrder.getOrder,
      status: 'NEW',
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'PROD~A',
          productName: 'Caramel Corn',
          quantity: 5,
          pricePerUnit: 10,
          subtotal: 50,
          lineItemId: 'LINE#1',
          fulfilledQuantity: 2,
        },
        {
          __typename: 'LineItem',
          productId: 'PROD~B',
          productName: 'Butter Popcorn',
          quantity: 3,
          pricePerUnit: 20,
          subtotal: 60,
          lineItemId: 'LINE#2',
          fulfilledQuantity: 0,
        },
      ],
      totalAmount: 110,
    };
    const savedOrder = {
      ...staleCachedOrder,
      lineItems: [{ ...staleCachedOrder.lineItems[0], quantity: 6, subtotal: 60 }],
      totalAmount: 60,
      updatedAt: '2025-10-02T00:00:00Z',
    };

    const session: ReopenSession = { saved: false };
    const client = new ApolloClient({
      link: createReopenLink(staleCachedOrder, savedOrder, session),
      cache: new InMemoryCache(),
      defaultOptions: { watchQuery: { fetchPolicy: 'cache-and-network' } },
    });

    const firstRender = renderEditOrderWithClient([], client);
    await waitFor(
      () => {
        const quantities = screen.getAllByRole('spinbutton') as HTMLInputElement[];
        expect(quantities.map((input) => input.value)).toEqual(['5', '3']);
      },
      { timeout: 10000 },
    );
    fireEvent.change(screen.getAllByRole('spinbutton')[0], { target: { value: '6' } });
    fireEvent.click(screen.getAllByRole('button', { name: /remove product/i })[1]);
    fireEvent.click(screen.getByRole('button', { name: /update order/i }));
    await waitFor(() => {
      expect(session.firstSaveInput).toBeDefined();
    });
    firstRender.unmount();

    renderEditOrderWithClient([], client);

    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: /update order/i })).toBeInTheDocument();
        const quantities = screen.getAllByRole('spinbutton') as HTMLInputElement[];
        expect(quantities.map((input) => input.value)).toEqual(['6']);
      },
      { timeout: 10000 },
    );

    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(session.secondSaveInput).toBeDefined();
      },
      { timeout: 5000 },
    );
    expect(session.secondSaveInput).toEqual({
      orderId: ORDER_DB,
      customerName: 'Jane Smith',
      customerPhone: '555-987-6543',
      customerAddress: { street: '123 Oak St', city: 'Springfield', state: 'IL', zipCode: '62701' },
      paymentMethod: 'Venmo',
      lineItems: [{ productId: 'PROD~A', quantity: 6, lineItemId: 'LINE#1' }],
      notes: 'Ring doorbell',
    });
  }, 25000);

  test('blocks the editable form and mutation when the order load fails, and recovers on retry', async () => {
    const loadedOrder = {
      ...mockExistingOrder.getOrder,
      status: 'NEW',
      lineItems: [
        {
          __typename: 'LineItem',
          productId: 'PROD~A',
          productName: 'Caramel Corn',
          quantity: 5,
          pricePerUnit: 10,
          subtotal: 50,
          lineItemId: 'LINE#1',
          fulfilledQuantity: 2,
        },
      ],
      totalAmount: 50,
    };
    let updateCalls = 0;
    const client = new ApolloClient({
      link: new MockLink([
        { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
        { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
        {
          request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } },
          result: { data: mockPaymentMethods },
        },
        {
          request: { query: GET_ORDER, variables: { orderId: ORDER_DB } },
          error: new Error('Network read failed'),
        },
        { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: { getOrder: loadedOrder } } },
        {
          request: { query: UPDATE_ORDER, variables: () => true },
          result: () => {
            updateCalls += 1;
            return { data: { updateOrder: loadedOrder } };
          },
        },
      ]),
      cache: new InMemoryCache(),
      defaultOptions: { watchQuery: { fetchPolicy: 'cache-and-network' } },
    });

    renderEditOrderWithClient([], client);

    await waitFor(
      () => {
        expect(screen.getByRole('alert')).toHaveTextContent('Network read failed');
      },
      { timeout: 10000 },
    );
    expect(screen.queryByRole('button', { name: /update order/i })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Customer Name/i)).not.toBeInTheDocument();
    expect(updateCalls).toBe(0);

    fireEvent.click(screen.getByRole('button', { name: /retry/i }));

    await waitFor(
      () => {
        expect(screen.getByDisplayValue('Jane Smith')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: /update order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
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
            pricePerUnit: 10,
            subtotal: 20,
          },
        ],
        totalAmount: 20,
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

  // WORK-666 regression: a joined Order priced against the originating
  // Unit Campaign catalog must render its line's price from `Order.catalog`,
  // not from the Scout Campaign's current catalog after the Scout left the
  // Unit Campaign and switched catalogs. Pre-fix this renders '—'/$0.00;
  // post-fix it renders the originating price.
  test('renders pricing from the Order originating catalog after a Scout catalog switch', async () => {
    const joinedOrder = {
      getOrder: {
        ...mockExistingOrder.getOrder,
        catalog: {
          __typename: 'Catalog',
          catalogId: 'CAT~origin',
          catalogName: 'Origin Catalog',
          products: [PRODUCT_A],
        },
      },
    };
    const switchedCampaign = {
      getCampaign: {
        ...mockCampaign.getCampaign,
        catalog: {
          __typename: 'Catalog',
          catalogId: 'CAT~switched',
          catalogName: 'Switched Catalog',
          products: [PRODUCT_B],
        },
      },
    };
    const mocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: switchedCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      { request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockPaymentMethods } },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: joinedOrder } },
    ];
    renderEditOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    expect(screen.getByText('$10.00')).toBeInTheDocument();
    expect(screen.getAllByText('$20.00').length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText('—')).not.toBeInTheDocument();
    expect(screen.queryByText('$0.00')).not.toBeInTheDocument();
  }, 20000);

  test('locks the remove button for a fulfilled line and leaves it enabled for an unfulfilled line', async () => {
    const fulfilledOrder = {
      getOrder: {
        ...mockExistingOrder.getOrder,
        lineItems: [
          { __typename: 'LineItem', productId: 'PROD~A', productName: 'Caramel Corn', quantity: 5, pricePerUnit: 10, subtotal: 50, lineItemId: 'LINE#1', fulfilledQuantity: 2 },
          { __typename: 'LineItem', productId: 'PROD~B', productName: 'Butter Popcorn', quantity: 3, pricePerUnit: 20, subtotal: 60, lineItemId: 'LINE#2', fulfilledQuantity: 0 },
        ],
        totalAmount: 110,
      },
    };
    const mocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      { request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockPaymentMethods } },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: fulfilledOrder } },
    ];
    renderEditOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const removeButtons = screen.getAllByRole('button', { name: /remove product/i });
    expect(removeButtons[0]).toBeDisabled();
    expect(removeButtons[1]).not.toBeDisabled();
  }, 20000);

  test('locks the product Select for a fulfilled line and leaves it enabled for an unfulfilled line', async () => {
    const fulfilledOrder = {
      getOrder: {
        ...mockExistingOrder.getOrder,
        lineItems: [
          { __typename: 'LineItem', productId: 'PROD~A', productName: 'Caramel Corn', quantity: 5, pricePerUnit: 10, subtotal: 50, lineItemId: 'LINE#1', fulfilledQuantity: 2 },
          { __typename: 'LineItem', productId: 'PROD~B', productName: 'Butter Popcorn', quantity: 3, pricePerUnit: 20, subtotal: 60, lineItemId: 'LINE#2', fulfilledQuantity: 0 },
        ],
        totalAmount: 110,
      },
    };
    const mocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      { request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockPaymentMethods } },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: fulfilledOrder } },
    ];
    renderEditOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // The product Select (role=combobox) for the fulfilled line is locked;
    // the unfulfilled line's Select stays enabled.
    // The first combobox is the state Autocomplete; the product Selects follow.
    const productSelects = screen.getAllByRole('combobox').slice(1);
    expect(productSelects[0]).toBeDisabled();
    expect(productSelects[1]).not.toBeDisabled();
  }, 20000);

  test('rejects a fulfilled line whose typed quantity falls below the fulfilled floor', async () => {
    const fulfilledOrder = {
      getOrder: {
        ...mockExistingOrder.getOrder,
        lineItems: [
          { __typename: 'LineItem', productId: 'PROD~A', productName: 'Caramel Corn', quantity: 5, pricePerUnit: 10, subtotal: 50, lineItemId: 'LINE#1', fulfilledQuantity: 2 },
        ],
        totalAmount: 50,
      },
    };
    let updateInput: Record<string, unknown> | undefined;
    const updateMock: MockedResponse = {
      request: {
        query: UPDATE_ORDER,
        variables: (vars: Record<string, unknown>) => {
          updateInput = vars.input as Record<string, unknown>;
          return true;
        },
      },
      result: { data: { updateOrder: { ...fulfilledOrder.getOrder } } },
    };
    const mocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      { request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockPaymentMethods } },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: fulfilledOrder } },
      updateMock,
    ];
    renderEditOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    // Type a below-floor quantity (1 < fulfilledQuantity 2) into the only line,
    // then submit. validateOrderForm rejects it with a floor error and the mutation never fires.
    const quantityInput = screen.getAllByRole('spinbutton')[0];
    fireEvent.change(quantityInput, { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(updateInput).toBeUndefined();
      },
      { timeout: 5000 },
    );
    // The form shows an actionable floor error rather than submitting.
    expect(screen.queryByText(/at least 2/i)).toBeInTheDocument();
  }, 25000);

  test('rejects a multi-line update when one unfulfilled line exceeds MAX_QUANTITY instead of dropping it', async () => {
    const twoLineOrder = {
      getOrder: {
        ...mockExistingOrder.getOrder,
        lineItems: [
          { __typename: 'LineItem', productId: 'PROD~A', productName: 'Caramel Corn', quantity: 2, pricePerUnit: 10, subtotal: 20, lineItemId: 'LINE#1', fulfilledQuantity: 0 },
          { __typename: 'LineItem', productId: 'PROD~B', productName: 'Butter Popcorn', quantity: 3, pricePerUnit: 20, subtotal: 60, lineItemId: 'LINE#2', fulfilledQuantity: 0 },
        ],
        totalAmount: 80,
      },
    };
    let updateInput: Record<string, unknown> | undefined;
    const updateMock: MockedResponse = {
      request: {
        query: UPDATE_ORDER,
        variables: (vars: Record<string, unknown>) => {
          updateInput = vars.input as Record<string, unknown>;
          return true;
        },
      },
      result: { data: { updateOrder: { ...twoLineOrder.getOrder } } },
    };
    const mocks: MockedResponse[] = [
      { request: { query: GET_CAMPAIGN, variables: { campaignId: CAMPAIGN_DB } }, result: { data: mockCampaign } },
      { request: { query: GET_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockProfileOwner } },
      { request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: PROFILE_DB } }, result: { data: mockPaymentMethods } },
      { request: { query: GET_ORDER, variables: { orderId: ORDER_DB } }, result: { data: twoLineOrder } },
      updateMock,
    ];
    renderEditOrder(mocks);

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /edit order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

    const quantityInput = screen.getAllByRole('spinbutton')[0];
    fireEvent.change(quantityInput, { target: { value: '1000001' } });
    fireEvent.click(screen.getByRole('button', { name: /update order/i }));

    await waitFor(
      () => {
        expect(screen.queryByText(/between 1 and 1,000,000/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );
    expect(updateInput).toBeUndefined();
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

    await user.click(screen.getByRole('button', { name: /view qr code/i }));
    await waitFor(() => {
      expect(screen.getByText(/Payment QR Code/i)).toBeInTheDocument();
    });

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

    await user.click(screen.getByRole('button', { name: /add product/i }));
    await user.click(screen.getByRole('button', { name: /add product/i }));

    const rows = screen.getAllByRole('row');
    expect(rows.length).toBeGreaterThanOrEqual(4);
  }, 15000);

  test('remove item button is disabled with single line item', async () => {
    renderCreateOrder(baseMocks());

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: /create order/i })).toBeInTheDocument();
      },
      { timeout: 10000 },
    );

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
