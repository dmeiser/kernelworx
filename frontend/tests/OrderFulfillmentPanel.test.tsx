
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, waitFor } from '@testing-library/react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CombinedGraphQLErrors } from '@apollo/client/errors';
import { MockedProvider } from '@apollo/client/testing/react';
import { GraphQLError } from 'graphql';
import { OrderFulfillmentPanel } from '../src/components/OrderFulfillmentPanel';
import {
  FULFILL_INDIVIDUAL_ORDER_LINE,
  GET_ORDER_FULFILLMENTS,
  GET_PAYMENT_METHODS_FOR_PROFILE,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_UNIT_SCOUT_CAMPAIGN_ORDERS,
  RECORD_CUSTODY_SALE,
  REVERSE_INDIVIDUAL_ORDER_FULFILLMENT,
} from '../src/lib/graphql';
import { INVENTORY_PAGE_SIZE, fulfillmentSourceLabel, page } from '../src/lib/inventory';
import { UNIT_PAGE_SIZE } from '../src/lib/units';
import { chooseOption, clearAndType, clearField, findOption, typeInto } from './helpers/unitUi';

const UC = 'UNITCAMP#pack-3149-fall';
const CAMP = 'CAMP#fall-2026';
const CATALOG_ID = 'CATALOG#fall';
const CARAMEL = 'PROD#caramel';
const BUTTER = 'PROD#butter';
const AVERY = 'PROFILE#avery';
const ORDER = 'ORDER#door-1';
const LINE = 'LINE#caramel-1';
const SALE_DATE = '2026-02-06';

const CATALOG_QUERY = {
  request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } },
  result: {
    data: {
      unitCampaignCatalog: {
        __typename: 'UnitCampaignCatalog',
        catalogId: CATALOG_ID,
        catalogName: 'Fall catalog',
        products: [
          {
            __typename: 'CatalogProduct',
            productId: CARAMEL,
            productName: 'Caramel Corn',
            description: null,
            price: 6,
            sortOrder: 1,
          },
          {
            __typename: 'CatalogProduct',
            productId: BUTTER,
            productName: 'Butter Popcorn',
            description: null,
            price: 6,
            sortOrder: 2,
          },
        ],
      },
    },
  },
};

const ROSTER_QUERY = rosterFixture();

const PAYMENT_METHODS_QUERY = {
  request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: AVERY } },
  result: {
    data: {
      paymentMethodsForProfile: [
        { __typename: 'PaymentMethod', name: 'Cash', qrCodeUrl: null },
        { __typename: 'PaymentMethod', name: 'Check', qrCodeUrl: null },
        { __typename: 'PaymentMethod', name: 'Venmo', qrCodeUrl: 'https://example.com/venmo-qr.png' },
      ],
    },
  },
};

/** A joined Scout. */
function rosterFixture(...rows: Record<string, unknown>[]) {
  return {
    request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } } },
    result: {
      data: {
        unitCampaignRoster: {
          __typename: 'UnitCampaignMembershipConnection',
          items: rows.length > 0 ? rows : [rosterRow()],
          pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
        },
      },
    },
  };
}

function rosterRow(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'UnitCampaignMembership',
    unitCampaignId: UC,
    unitId: 'UNIT#pack-3149',
    campaignId: CAMP,
    profileId: AVERY,
    scoutName: 'Avery Scout',
    campaignName: 'Fall 2026 Campaign',
    scoutCampaignCatalogId: CATALOG_ID,
    status: 'ACTIVE',
    joinedByAccountId: 'ACCOUNT#avery',
    joinedAt: '2026-01-20T15:00:00Z',
    removedByAccountId: null,
    removedAt: null,
    version: 1,
    guardVersion: 2,
    ...overrides,
  };
}

function lineFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'LineItem',
    productId: CARAMEL,
    productName: 'Caramel Corn',
    quantity: 3,
    pricePerUnit: 6,
    subtotal: 18,
    lineItemId: LINE,
    fulfilledQuantity: 1,
    ...overrides,
  };
}

function orderFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'Order',
    orderId: ORDER,
    profileId: AVERY,
    campaignId: CAMP,
    customerName: 'Nina Ngo',
    orderDate: '2026-02-06T15:00:00Z',
    paymentMethod: 'Cash',
    totalAmount: 18,
    status: 'NEW',
    createdAt: '2026-02-06T15:00:00Z',
    lineItems: [lineFixture()],
    unitId: 'UNIT#pack-3149',
    unitCampaignId: UC,
    fulfillmentVersion: 3,
    ...overrides,
  };
}

/** Allowlisted UnitOrder projection returned by fulfill and reverse mutations. */
function unitOrderFixture(overrides: Record<string, unknown> = {}) {
  const { paymentMethod: _paymentMethod, totalAmount: _totalAmount, status: _status, createdAt: _createdAt, ...rest } =
    orderFixture(overrides);
  const lineItems = (rest.lineItems as Record<string, unknown>[]).map(
    ({ pricePerUnit: _pricePerUnit, subtotal: _subtotal, ...line }) => line,
  );
  return { ...rest, __typename: 'UnitOrder', lineItems };
}

function ordersQuery(items: unknown[], endCursor: string | null = null, cursor: string | null = null, delay?: number) {
  return {
    request: {
      query: LIST_UNIT_SCOUT_CAMPAIGN_ORDERS,
      variables: {
        unitCampaignId: UC,
        campaignId: CAMP,
        page: cursor ? { limit: INVENTORY_PAGE_SIZE, cursor } : { limit: INVENTORY_PAGE_SIZE },
      },
    },
    result: {
      data: {
        unitScoutCampaignOrders: {
          __typename: 'UnitOrderConnection',
          items: (items as Record<string, unknown>[]).map((order) => ({ ...order, __typename: 'UnitOrder' })),
          pageInfo: { __typename: 'PageInfo', endCursor, hasNextPage: endCursor !== null },
        },
      },
    },
    ...(delay === undefined ? {} : { delay }),
  };
}

function fulfillmentFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'OrderFulfillment',
    fulfillmentId: 'FUL#custody-1',
    orderId: ORDER,
    campaignId: CAMP,
    profileId: AVERY,
    unitId: 'UNIT#pack-3149',
    unitCampaignId: UC,
    lineItemId: LINE,
    productId: CARAMEL,
    recordType: 'FULFILL',
    quantity: 1,
    source: 'SCOUT_CUSTODY',
    inventoryMovementId: 'MOVE#custody-sale-1',
    reversalOfFulfillmentId: null,
    actorAccountId: 'ACCOUNT#avery',
    createdAt: '2026-02-06T15:10:00Z',
    ...overrides,
  };
}

function adminHistoryQuery(records: unknown[], orderId: string = ORDER) {
  return {
    request: { query: GET_ORDER_FULFILLMENTS, variables: { orderId, page: page() } },
    result: {
      data: {
        orderFulfillments: {
          __typename: 'OrderFulfillmentConnection',
          items: records,
          pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
        },
      },
    },
  };
}

let keySequence = 0;

beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

function renderPanel(mocks: unknown[]) {
  render(
    <MockedProvider mocks={mocks as never}>
      <OrderFulfillmentPanel unitCampaignId={UC} />
    </MockedProvider>,
  );
}

async function chooseCampaign(user: ReturnType<typeof userEvent.setup>) {
  await chooseOption('fulfillment-campaign', /Avery Scout/, user);
}

async function openOrders(user: ReturnType<typeof userEvent.setup>) {
  await chooseCampaign(user);
  await screen.findByTestId(`order-block-${ORDER}`);
}

async function openFulfill(user: ReturnType<typeof userEvent.setup>, lineId = LINE) {
  await user.click(screen.getByTestId(`fulfill-${ORDER}-${lineId}`));
  await screen.findByTestId('fulfill-owed-note');
}

async function openHistory(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByTestId(`order-history-${ORDER}`));
  await screen.findByTestId('audit-note');
}

describe('OrderFulfillmentPanel', () => {
  it('shows each line as ordered, fulfilled, and still owed, following the Order cursor to the end', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()], 'PAGE#2'),
      ordersQuery(
        [
          orderFixture({
            orderId: 'ORDER#door-2',
            lineItems: [lineFixture({ lineItemId: 'LINE#caramel-2', fulfilledQuantity: null })],
          }),
        ],
        null,
        'PAGE#2',
      ),
    ]);

    await openOrders(user);
    expect(await screen.findByTestId(`line-fulfilled-${LINE}`)).toHaveTextContent('1');
    expect(screen.getByTestId(`line-owed-${LINE}`)).toHaveTextContent('2');
    const second = await screen.findByTestId('order-block-ORDER#door-2');
    expect(within(second).getByTestId('line-owed-LINE#caramel-2')).toHaveTextContent('3');
    expect(within(second).getByTestId('line-fulfilled-LINE#caramel-2')).toHaveTextContent('0');
  });

  it('says there is nothing to fulfill while no Scout Campaign is joined, and offers no sale', async () => {
    renderPanel([
      CATALOG_QUERY,
      {
        request: {
          query: LIST_UNIT_CAMPAIGN_ROSTER,
          variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } },
        },
        result: {
          data: {
            unitCampaignRoster: {
              __typename: 'UnitCampaignMembershipConnection',
              items: [],
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        },
      },
    ]);

    expect(await screen.findByTestId('no-campaign-note')).toHaveTextContent(
      'No Scout Campaign is joined to this Unit Campaign',
    );
    expect(screen.getByTestId('record-custody-sale')).toBeDisabled();
    expect(screen.getByTestId('no-order-selected-note')).toHaveTextContent(
      'Choose a Scout to see the individual Orders',
    );
  });

  it('names the Scout and their Campaign in the picker, because an id is not a choice an admin can make', async () => {
    const user = userEvent.setup();
    renderPanel([CATALOG_QUERY, ROSTER_QUERY]);

    const option = await findOption('fulfillment-campaign', /Avery Scout/, user);
    expect(option).toHaveTextContent('Fall 2026 Campaign');
    expect(option.textContent).not.toContain(AVERY);
  });

  it('says whose stock the sale consumes, in the dialog that records it', async () => {
    const user = userEvent.setup();
    renderPanel([CATALOG_QUERY, ROSTER_QUERY, ordersQuery([])]);

    await chooseCampaign(user);
    await user.click(screen.getByTestId('record-custody-sale'));
    expect(await screen.findByTestId('sale-mode-note')).toHaveTextContent("consuming Avery Scout's held stock");
  });

  it('withholds a sale the Scout Campaign cannot supply from its own catalog, and says why', async () => {
    const user = userEvent.setup();
    renderPanel([CATALOG_QUERY, rosterFixture(rosterRow({ scoutCampaignCatalogId: 'CATALOG#other' }))]);

    await chooseCampaign(user);
    expect(screen.getByTestId('record-custody-sale')).toBeDisabled();
    expect(screen.getByTestId('catalog-mismatch-note')).toHaveTextContent(
      "This Scout Campaign uses a different catalog than this campaign's stock, so sales recorded here cannot draw from it. The Scout's campaign must use this campaign's catalog to fulfill from this stock.",
    );
  });

  it('offers the sale when the roster cannot answer the Scout Campaign catalog', async () => {
    const user = userEvent.setup();
    renderPanel([CATALOG_QUERY, rosterFixture(rosterRow({ scoutCampaignCatalogId: null }))]);

    await chooseCampaign(user);
    expect(screen.getByTestId('record-custody-sale')).toBeEnabled();
    expect(screen.queryByTestId('catalog-mismatch-note')).not.toBeInTheDocument();
  });

  it('withholds the sale for a REMOVED roster member, and says why', async () => {
    const user = userEvent.setup();
    renderPanel([CATALOG_QUERY, rosterFixture(rosterRow({ status: 'REMOVED' }))]);

    await chooseCampaign(user);
    expect(screen.getByTestId('record-custody-sale')).toBeDisabled();
    expect(screen.getByTestId('catalog-mismatch-note')).toHaveTextContent('removed from the roster');
  });

  it('mints a new idempotency key for a second identical sale and reuses it across a failed retry', async () => {
    const user = userEvent.setup();
    const body = (idempotencyKey: string) => ({
      profileId: AVERY,
      campaignId: CAMP,
      customerName: 'Nina Ngo',
      orderDate: '2026-02-06T00:00:00.000Z',
      paymentMethod: 'Cash',
      lineItems: [{ productId: CARAMEL, quantity: 3 }],
      fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
      idempotencyKey,
    });
    const secondOrder = 'ORDER#door-2';
    const secondLine = 'LINE#caramel-2';
    const fillSale = async () => {
      await user.click(screen.getByTestId('record-custody-sale'));
      await typeInto('sale-customer', 'Nina Ngo', user);
      fireEvent.change(within(screen.getByTestId('sale-date')).getByRole('textbox'), { target: { value: SALE_DATE } });
      await chooseOption('sale-payment', 'Cash', user);
      await chooseOption('sale-product-0', 'Caramel Corn', user);
      fireEvent.change(within(screen.getByTestId('sale-quantity-0')).getByRole('spinbutton'), { target: { value: '3' } });
      await user.click(screen.getByTestId('form-dialog-confirm'));
    };
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([]),
      PAYMENT_METHODS_QUERY,
      { request: { query: RECORD_CUSTODY_SALE, variables: { input: body('test-idem-1') } }, result: { data: { createOrder: orderFixture() } } },
      ordersQuery([orderFixture()]),
      {
        request: { query: RECORD_CUSTODY_SALE, variables: { input: body('test-idem-2') } },
        error: new GraphQLError('Network error on sale.'),
      },
      ordersQuery([orderFixture()]),
      {
        request: { query: RECORD_CUSTODY_SALE, variables: { input: body('test-idem-2') } },
        result: {
          data: {
            createOrder: orderFixture({
              orderId: secondOrder,
              fulfillmentVersion: 1,
              lineItems: [lineFixture({ lineItemId: secondLine, fulfilledQuantity: 3 })],
            }),
          },
        },
      },
      ordersQuery([
        orderFixture(),
        orderFixture({
          orderId: secondOrder,
          fulfillmentVersion: 1,
          lineItems: [lineFixture({ lineItemId: secondLine, fulfilledQuantity: 3 })],
        }),
      ]),
    ]);

    await chooseCampaign(user);
    expect(await screen.findByTestId('no-orders-note')).toBeInTheDocument();

    await fillSale();
    await waitFor(() => expect(screen.getByTestId(`order-block-${ORDER}`)).toBeInTheDocument(), { timeout: 3000 });
    await waitFor(() => expect(screen.queryByTestId('form-dialog-confirm')).not.toBeInTheDocument());

    await fillSale();
    expect(await screen.findByText(/could not be recorded|Network error on sale/)).toBeInTheDocument();

    await user.click(screen.getByTestId('form-dialog-confirm'));
    await waitFor(() => expect(screen.getByTestId(`order-block-${secondOrder}`)).toBeInTheDocument(), { timeout: 3000 });
    await waitFor(() => expect(screen.queryByTestId('form-dialog-confirm')).not.toBeInTheDocument());
    expect(screen.getByTestId(`order-block-${ORDER}`)).toBeInTheDocument();
  }, 60000);

  it('DRY-2: a door-to-door sale uses the full Order editor with customer details, QR preview, notes, and custody mode', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([]),
      PAYMENT_METHODS_QUERY,
      {
        request: {
          query: RECORD_CUSTODY_SALE,
          variables: {
            input: {
              profileId: AVERY,
              campaignId: CAMP,
              customerName: 'Nina Ngo',
              customerPhone: '(555) 123-4567',
              customerAddress: { street: '12 Main St', city: 'Raleigh', state: 'NC', zipCode: '27601' },
              notes: 'Leave at side door',
              orderDate: '2026-02-06T00:00:00.000Z',
              paymentMethod: 'Venmo',
              lineItems: [{ productId: CARAMEL, quantity: 3 }],
              fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
              idempotencyKey: 'test-idem-1',
            },
          },
        },
        result: { data: { createOrder: orderFixture() } },
      },
      ordersQuery([orderFixture()]),
    ]);

    await chooseCampaign(user);
    await user.click(screen.getByTestId('record-custody-sale'));
    expect(await screen.findByTestId('sale-mode-note')).toHaveTextContent("consuming Avery Scout's held stock first");
    await typeInto('sale-customer', 'Nina Ngo', user);
    await typeInto('sale-phone', '(555) 123-4567', user);
    await typeInto('sale-street', '12 Main St', user);
    await typeInto('sale-city', 'Raleigh', user);
    await user.type(within(screen.getByTestId('sale-state')).getByRole('combobox'), 'NC');
    await typeInto('sale-zip', '27601', user);
    fireEvent.change(within(screen.getByTestId('sale-date')).getByRole('textbox'), { target: { value: SALE_DATE } });

    // The established structured payment dropdown and QR preview replace free text.
    await chooseOption('sale-payment', 'Venmo', user);
    await user.click(screen.getByRole('button', { name: 'View QR code' }));
    expect(await screen.findByRole('img', { name: 'QR code for Venmo' })).toHaveAttribute(
      'src',
      'https://example.com/venmo-qr.png',
    );
    await user.click(screen.getByRole('button', { name: 'Close' }));
    await typeInto('sale-notes', 'Leave at side door', user);

    await chooseOption('sale-product-0', 'Caramel Corn', user);
    fireEvent.change(within(screen.getByTestId('sale-quantity-0')).getByRole('spinbutton'), { target: { value: '3' } });
    // An extra blank row left over from "Add Product" is refused, not silently dropped.
    await user.click(screen.getByTestId('sale-add-line'));
    expect(screen.getByTestId('sale-product-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Choose a product and quantity for every line, or remove the empty line.')).toBeInTheDocument();
    await user.click(screen.getByTestId('sale-remove-line-1'));
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.getByTestId(`line-fulfilled-${LINE}`)).toHaveTextContent('1'));
    expect(screen.getByTestId(`line-owed-${LINE}`)).toHaveTextContent('2');
    await waitFor(() => expect(screen.queryByTestId('form-dialog-confirm')).not.toBeInTheDocument());
  }, 60000);

  it('DRY-2: a Unit Admin without a Profile share falls back to free-text payment and still records full details', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([]),
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: AVERY } },
        error: new CombinedGraphQLErrors({
          errors: [{ message: 'Unauthorized access to profile', path: ['paymentMethodsForProfile'], extensions: { code: 'FORBIDDEN' } }],
        }),
      },
      {
        request: {
          query: RECORD_CUSTODY_SALE,
          variables: {
            input: {
              profileId: AVERY,
              campaignId: CAMP,
              customerName: 'Nina Ngo',
              customerPhone: '(555) 123-4567',
              customerAddress: { street: '12 Main St', city: 'Raleigh', state: 'NC', zipCode: '27601' },
              notes: 'Cash at the door',
              orderDate: '2026-02-06T00:00:00.000Z',
              paymentMethod: 'Cash',
              lineItems: [{ productId: CARAMEL, quantity: 2 }],
              fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
              idempotencyKey: 'test-idem-1',
            },
          },
        },
        result: { data: { createOrder: orderFixture() } },
      },
      ordersQuery([orderFixture()]),
    ]);

    await chooseCampaign(user);
    await user.click(screen.getByTestId('record-custody-sale'));
    expect(await screen.findByTestId('sale-mode-note')).toHaveTextContent("consuming Avery Scout's held stock first");
    await typeInto('sale-customer', 'Nina Ngo', user);
    await typeInto('sale-phone', '(555) 123-4567', user);
    await typeInto('sale-street', '12 Main St', user);
    await typeInto('sale-city', 'Raleigh', user);
    await user.type(within(screen.getByTestId('sale-state')).getByRole('combobox'), 'NC');
    await typeInto('sale-zip', '27601', user);
    fireEvent.change(within(screen.getByTestId('sale-date')).getByRole('textbox'), { target: { value: SALE_DATE } });
    await waitFor(() => expect(within(screen.getByTestId('sale-payment')).getByRole('textbox')).toBeEnabled());
    await typeInto('sale-payment', 'Cash', user);
    await typeInto('sale-notes', 'Cash at the door', user);
    await chooseOption('sale-product-0', 'Caramel Corn', user);
    fireEvent.change(within(screen.getByTestId('sale-quantity-0')).getByRole('spinbutton'), { target: { value: '2' } });
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.queryByTestId('form-dialog-confirm')).not.toBeInTheDocument());
  }, 60000);

  it('disables the sale fields while the custody write is in flight', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([]),
      PAYMENT_METHODS_QUERY,
      {
        request: {
          query: RECORD_CUSTODY_SALE,
          variables: {
            input: {
              profileId: AVERY,
              campaignId: CAMP,
              customerName: 'Nina Ngo',
              orderDate: '2026-02-06T00:00:00.000Z',
              paymentMethod: 'Cash',
              lineItems: [{ productId: CARAMEL, quantity: 1 }],
              fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
              idempotencyKey: 'test-idem-1',
            },
          },
        },
        result: { data: { createOrder: orderFixture() } },
        delay: 300,
      },
      ordersQuery([orderFixture()]),
    ]);

    await chooseCampaign(user);
    await user.click(screen.getByTestId('record-custody-sale'));
    await typeInto('sale-customer', 'Nina Ngo', user);
    fireEvent.change(within(screen.getByTestId('sale-date')).getByRole('textbox'), { target: { value: SALE_DATE } });
    await chooseOption('sale-payment', 'Cash', user);
    await chooseOption('sale-product-0', 'Caramel Corn', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(within(screen.getByTestId('sale-customer')).getByRole('textbox')).toBeDisabled());
    expect(within(screen.getByTestId('sale-date')).getByRole('textbox')).toBeDisabled();
    await waitFor(() => expect(screen.queryByTestId('form-dialog-confirm')).not.toBeInTheDocument());
  }, 60000);

  it('surfaces a non-FORBIDDEN payment-method read failure with Retry that preserves entered details', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([]),
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: AVERY } },
        error: new GraphQLError('Service unavailable', { extensions: { code: 'INTERNAL_SERVER_ERROR' } }),
      },
      PAYMENT_METHODS_QUERY,
    ]);

    await chooseCampaign(user);
    await user.click(screen.getByTestId('record-custody-sale'));
    await typeInto('sale-customer', 'Nina Ngo', user);
    const alert = await screen.findByTestId('sale-payment-read-error');
    expect(alert).toHaveTextContent('Could not load this Scout');
    // The structured dropdown stays in place rather than presenting a read outage as "no methods".
    expect(screen.queryByText(/Cash and Check are always accepted/)).not.toBeInTheDocument();

    await user.click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByTestId('sale-payment-read-error')).not.toBeInTheDocument());
    expect(within(screen.getByTestId('sale-customer')).getByRole('textbox')).toHaveValue('Nina Ngo');
    await waitFor(() => expect(within(screen.getByTestId('sale-payment')).getByRole('combobox')).toBeEnabled());
  }, 60000);

  it('keeps the warning and entered details when a payment-method Retry fails again', async () => {
    const user = userEvent.setup();
    const readFailure = {
      request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: AVERY } },
      error: new GraphQLError('Service unavailable', { extensions: { code: 'INTERNAL_SERVER_ERROR' } }),
    };
    renderPanel([CATALOG_QUERY, ROSTER_QUERY, ordersQuery([]), readFailure, readFailure]);

    await chooseCampaign(user);
    await user.click(screen.getByTestId('record-custody-sale'));
    await typeInto('sale-customer', 'Nina Ngo', user);
    const alert = await screen.findByTestId('sale-payment-read-error');
    const retryButton = within(alert).getByRole('button', { name: 'Retry' });

    await user.click(retryButton);
    await waitFor(() => expect(retryButton).toBeEnabled());
    expect(screen.getByTestId('sale-payment-read-error')).toBeInTheDocument();
    expect(within(screen.getByTestId('sale-customer')).getByRole('textbox')).toHaveValue('Nina Ngo');
  }, 60000);

  it('refuses a sale it could not write, before sending it', async () => {
    const user = userEvent.setup();
    // No sale mock: nothing in this test may reach the Order API.
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([]),
      {
        request: { query: GET_PAYMENT_METHODS_FOR_PROFILE, variables: { profileId: AVERY } },
        error: new CombinedGraphQLErrors({
          errors: [{ message: 'Unauthorized access to profile', path: ['paymentMethodsForProfile'], extensions: { code: 'FORBIDDEN' } }],
        }),
      },
    ]);

    await chooseCampaign(user);
    await user.click(screen.getByTestId('record-custody-sale'));
    fireEvent.change(within(screen.getByTestId('sale-date')).getByRole('textbox'), { target: { value: SALE_DATE } });
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter the customer name.')).toBeInTheDocument();

    await typeInto('sale-customer', 'Nina Ngo', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter how the customer paid.')).toBeInTheDocument();

    await waitFor(() => expect(within(screen.getByTestId('sale-payment')).getByRole('textbox')).toBeEnabled());
    await typeInto('sale-payment', 'Cash', user);
    fireEvent.change(within(screen.getByTestId('sale-phone')).getByRole('textbox'), { target: { value: '123' } });
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Phone number must be a valid 10-digit US number')).toBeInTheDocument();
    await clearField('sale-phone', user);

    await clearAndType('sale-date', 'last tuesday', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter the order date as YYYY-MM-DD.')).toBeInTheDocument();

    await clearField('sale-date', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter the order date.')).toBeInTheDocument();

    fireEvent.change(within(screen.getByTestId('sale-date')).getByRole('textbox'), { target: { value: SALE_DATE } });
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Add at least one product line with a quantity above zero.')).toBeInTheDocument();

    // The shared editor adds and removes product rows with running totals.
    await chooseOption('sale-product-0', 'Caramel Corn', user);
    // Fractional, zero, and blank quantities are rejected rather than silently coerced.
    for (const badQty of ['2.5', '0', '']) {
      fireEvent.change(within(screen.getByTestId('sale-quantity-0')).getByRole('spinbutton'), {
        target: { value: badQty },
      });
      await user.click(screen.getByTestId('form-dialog-confirm'));
      expect(await screen.findByText('Enter a whole number quantity between 1 and 1,000,000.')).toBeInTheDocument();
    }
    fireEvent.change(within(screen.getByTestId('sale-quantity-0')).getByRole('spinbutton'), { target: { value: '2' } });
    expect(screen.getByText('Total: $12.00')).toBeInTheDocument();
    await user.click(screen.getByTestId('sale-add-line'));
    expect(screen.getByTestId('sale-product-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('sale-remove-line-1'));
    expect(screen.queryByTestId('sale-product-1')).not.toBeInTheDocument();
  }, 60000);

  it('describes the fulfillment limit in product units rather than the Kernel role', async () => {
    const user = userEvent.setup();
    renderPanel([CATALOG_QUERY, ROSTER_QUERY, ordersQuery([orderFixture()])]);

    await openOrders(user);
    await openFulfill(user);
    expect(screen.getByTestId('fulfill-quantity')).toHaveTextContent('At most 2 units.');
    expect(screen.getByTestId('fulfill-quantity')).not.toHaveTextContent(/whole kernels/i);
  });

  it('fulfilling a line names that line and carries the fulfillment version this screen read', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()]),
      {
        request: {
          query: FULFILL_INDIVIDUAL_ORDER_LINE,
          variables: {
            input: {
              orderId: ORDER,
              lineItemId: LINE,
              quantity: 2,
              source: 'KERNEL_STOCK',
              fulfillmentVersion: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: {
          data: {
            fulfillIndividualOrderLine: {
              __typename: 'FulfillIndividualOrderLinePayload',
              order: unitOrderFixture({ fulfillmentVersion: 4, lineItems: [lineFixture({ fulfilledQuantity: 3 })] }),
              fulfillment: fulfillmentFixture({
                fulfillmentId: 'FUL#kernel-1',
                quantity: 2,
                source: 'KERNEL_STOCK',
                inventoryMovementId: 'MOVE#kernel-1',
              }),
              inventoryPosition: { __typename: 'InventoryPosition', unitCampaignId: UC, productId: CARAMEL },
            },
          },
        },
      },
      ordersQuery([
        orderFixture({
          customerName: 'Reloaded',
          fulfillmentVersion: 4,
          lineItems: [lineFixture({ fulfilledQuantity: 3 })],
        }),
      ]),
    ]);

    await openOrders(user);
    await openFulfill(user);
    expect(screen.getByTestId('fulfill-owed-note')).toHaveTextContent('2 of 3 still owed on this line.');
    expect(screen.getByTestId('fulfill-source-note')).toHaveTextContent('Kernel stock moves out of unassigned stock');
    await clearAndType('fulfill-quantity', '2', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.getByTestId(`line-fulfilled-${LINE}`)).toHaveTextContent('3'));
    expect(screen.getByTestId(`line-owed-${LINE}`)).toHaveTextContent('0');
    expect(screen.getByTestId(`no-fulfill-${LINE}`)).toHaveTextContent('Nothing owed');
    expect(screen.getByTestId(`order-version-${ORDER}`)).toHaveTextContent('Fulfilled (3/3)');
    expect(screen.getByTestId(`order-version-${ORDER}`).textContent).not.toMatch(/version|update/i);
  });

  it('external-no-balance: a direct Council supply fills the line and says no Kernel stock moved', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()]),
      {
        request: {
          query: FULFILL_INDIVIDUAL_ORDER_LINE,
          variables: {
            input: {
              orderId: ORDER,
              lineItemId: LINE,
              quantity: 1,
              source: 'EXTERNAL_COUNCIL',
              fulfillmentVersion: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: {
          data: {
            fulfillIndividualOrderLine: {
              __typename: 'FulfillIndividualOrderLinePayload',
              order: unitOrderFixture({ fulfillmentVersion: 4, lineItems: [lineFixture({ fulfilledQuantity: 2 })] }),
              fulfillment: fulfillmentFixture({
                fulfillmentId: 'FUL#ext-1',
                quantity: 1,
                source: 'EXTERNAL_COUNCIL',
                inventoryMovementId: null,
              }),
              inventoryPosition: null,
            },
          },
        },
      },
      ordersQuery([orderFixture({ fulfillmentVersion: 4, lineItems: [lineFixture({ fulfilledQuantity: 2 })] })]),
    ]);

    await openOrders(user);
    await openFulfill(user);
    await chooseOption('fulfill-source', fulfillmentSourceLabel('EXTERNAL_COUNCIL'), user);
    expect(await screen.findByTestId('fulfill-source-note')).toHaveTextContent('records no balance movement');
    await clearAndType('fulfill-quantity', '1', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.getByTestId(`line-fulfilled-${LINE}`)).toHaveTextContent('2'));
    expect(screen.getByTestId(`line-owed-${LINE}`)).toHaveTextContent('1');
  });

  it('will not fulfill more than the line owes, and will not offer the Scout custody source a second time', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([
        orderFixture(),
        orderFixture({
          orderId: 'ORDER#door-2',
          lineItems: [lineFixture({ productId: BUTTER, lineItemId: 'LINE#butter-1', fulfilledQuantity: 2 })],
        }),
      ]),
    ]);

    await openOrders(user);
    await openFulfill(user);
    await clearAndType('fulfill-quantity', '3', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Only 2 units are left to fulfill on this line.')).toBeInTheDocument();

    await clearAndType('fulfill-quantity', 'x', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter a whole number.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    await user.click(screen.getByTestId('fulfill-ORDER#door-2-LINE#butter-1'));
    await clearAndType('fulfill-quantity', '2', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Only 1 unit is left to fulfill on this line.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    await openFulfill(user);
    const sourceField = await screen.findByTestId('fulfill-source');
    await user.click(sourceField.querySelector('.MuiSelect-select') as HTMLElement);
    const sources = await screen.findAllByRole('option');
    expect(sources.map((option) => option.textContent)).toEqual(['Kernel stock', 'Direct from Council']);
  });

  it('stale-version: a refused write re-reads the Order, and the next attempt carries the version that read brought back', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()]),
      {
        request: {
          query: FULFILL_INDIVIDUAL_ORDER_LINE,
          variables: {
            input: {
              orderId: ORDER,
              lineItemId: LINE,
              quantity: 2,
              source: 'KERNEL_STOCK',
              fulfillmentVersion: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: new GraphQLError('The fulfillment version has moved.', {
          extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
      ordersQuery([orderFixture({ fulfillmentVersion: 4, lineItems: [lineFixture({ fulfilledQuantity: 2 })] })]),
      {
        request: {
          query: FULFILL_INDIVIDUAL_ORDER_LINE,
          variables: {
            input: {
              orderId: ORDER,
              lineItemId: LINE,
              quantity: 1,
              source: 'KERNEL_STOCK',
              fulfillmentVersion: { expectedVersion: 4 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: {
          data: {
            fulfillIndividualOrderLine: {
              __typename: 'FulfillIndividualOrderLinePayload',
              order: unitOrderFixture({ fulfillmentVersion: 5, lineItems: [lineFixture({ fulfilledQuantity: 3 })] }),
              fulfillment: fulfillmentFixture({
                fulfillmentId: 'FUL#kernel-2',
                quantity: 1,
                source: 'KERNEL_STOCK',
                inventoryMovementId: 'MOVE#kernel-2',
              }),
              inventoryPosition: { __typename: 'InventoryPosition', unitCampaignId: UC, productId: CARAMEL },
            },
          },
        },
      },
      ordersQuery([orderFixture({ fulfillmentVersion: 5, lineItems: [lineFixture({ fulfilledQuantity: 3 })] })]),
    ]);

    await openOrders(user);
    expect(await screen.findByTestId(`order-version-${ORDER}`)).toHaveTextContent('1 of 3 fulfilled');
    await openFulfill(user);
    await clearAndType('fulfill-quantity', '2', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    expect(await screen.findByText(/stock or a version has already moved/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(await screen.findByTestId(`order-version-${ORDER}`)).toHaveTextContent('2 of 3 fulfilled');
    expect(screen.getByTestId(`line-owed-${LINE}`)).toHaveTextContent('1');
    await openFulfill(user);
    expect(screen.getByTestId('fulfill-owed-note')).toHaveTextContent('1 of 3 still owed on this line.');
    await clearAndType('fulfill-quantity', '1', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.getByTestId(`line-fulfilled-${LINE}`)).toHaveTextContent('3'));
  });

  it('duplicate-reversal: a fulfillment that already has a reversal offers no second Reverse', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()]),
      adminHistoryQuery([
        fulfillmentFixture(),
        fulfillmentFixture({
          fulfillmentId: 'REV#custody-1',
          recordType: 'REVERSAL',
          quantity: 1,
          source: 'SCOUT_CUSTODY',
          inventoryMovementId: 'MOVE#reversal-1',
          reversalOfFulfillmentId: 'FUL#custody-1',
          createdAt: '2026-02-07T15:00:00Z',
        }),
      ]),
    ]);

    await openOrders(user);
    await openHistory(user);
    expect(await screen.findByTestId('custody-sale-note')).toHaveTextContent("drew on the Scout's held stock first");
    expect(screen.getByTestId('reversal-state-FUL#custody-1')).toHaveTextContent('Already reversed');
    expect(screen.getByTestId('reversal-state-REV#custody-1')).toHaveTextContent('Reversal record');
    expect(screen.queryByTestId('reverse-FUL#custody-1')).not.toBeInTheDocument();
    expect(screen.queryByTestId('reverse-REV#custody-1')).not.toBeInTheDocument();
  });

  it('a second reversal in the open history carries the version the first reversal produced', async () => {
    const user = userEvent.setup();
    const kernelFulfillment = fulfillmentFixture({
      fulfillmentId: 'FUL#kernel-1',
      quantity: 2,
      source: 'KERNEL_STOCK',
      inventoryMovementId: 'MOVE#kernel-1',
      createdAt: '2026-02-06T16:00:00Z',
    });
    const custodyReversal = fulfillmentFixture({
      fulfillmentId: 'REV#custody-1',
      recordType: 'REVERSAL',
      reversalOfFulfillmentId: 'FUL#custody-1',
      inventoryMovementId: 'MOVE#reversal-1',
      createdAt: '2026-02-07T15:00:00Z',
    });
    const kernelReversal = fulfillmentFixture({
      fulfillmentId: 'REV#kernel-1',
      quantity: 2,
      recordType: 'REVERSAL',
      source: 'KERNEL_STOCK',
      reversalOfFulfillmentId: 'FUL#kernel-1',
      inventoryMovementId: 'MOVE#reversal-2',
      createdAt: '2026-02-07T16:00:00Z',
    });
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()]),
      adminHistoryQuery([fulfillmentFixture(), kernelFulfillment]),
      {
        request: {
          query: REVERSE_INDIVIDUAL_ORDER_FULFILLMENT,
          variables: {
            input: {
              orderId: ORDER,
              fulfillmentId: 'FUL#custody-1',
              fulfillmentVersion: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: {
          data: {
            reverseIndividualOrderFulfillment: {
              __typename: 'ReverseIndividualOrderFulfillmentPayload',
              order: unitOrderFixture({ fulfillmentVersion: 4 }),
              reversal: custodyReversal,
              inventoryPosition: null,
            },
          },
        },
      },
      adminHistoryQuery([fulfillmentFixture(), kernelFulfillment, custodyReversal]),
      ordersQuery([orderFixture({ fulfillmentVersion: 4, lineItems: [lineFixture({ fulfilledQuantity: 0 })] })]),
      {
        request: {
          query: REVERSE_INDIVIDUAL_ORDER_FULFILLMENT,
          variables: {
            input: {
              orderId: ORDER,
              fulfillmentId: 'FUL#kernel-1',
              fulfillmentVersion: { expectedVersion: 4 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: {
          data: {
            reverseIndividualOrderFulfillment: {
              __typename: 'ReverseIndividualOrderFulfillmentPayload',
              order: unitOrderFixture({ fulfillmentVersion: 5 }),
              reversal: kernelReversal,
              inventoryPosition: { __typename: 'InventoryPosition', unitCampaignId: UC, productId: CARAMEL },
            },
          },
        },
      },
      adminHistoryQuery([fulfillmentFixture(), kernelFulfillment, custodyReversal, kernelReversal]),
      ordersQuery([orderFixture({ fulfillmentVersion: 5, lineItems: [lineFixture({ fulfilledQuantity: 0 })] })]),
    ]);

    await openOrders(user);
    await openHistory(user);
    await user.click(await screen.findByTestId('reverse-FUL#custody-1'));

    const custodyConfirm = screen.getByRole('dialog', { name: 'Reverse this fulfillment' });
    expect(within(custodyConfirm).getByTestId('reversal-copy')).toHaveTextContent(
      `Reversing returns 1 unit to ${fulfillmentSourceLabel('SCOUT_CUSTODY')}`,
    );
    await user.click(within(custodyConfirm).getByRole('button', { name: 'Reverse' }));

    await waitFor(() =>
      expect(screen.getByTestId('reversal-state-FUL#custody-1')).toHaveTextContent('Already reversed'),
    );
    expect(screen.getByTestId('fulfillment-source-REV#custody-1')).toHaveTextContent(
      "Scout's custody · Kernel stock moved",
    );

    await waitFor(() =>
      expect(screen.getByTestId(`order-version-${ORDER}`)).toHaveTextContent('0 of 3 fulfilled'),
    );

    await user.click(await screen.findByTestId('reverse-FUL#kernel-1'));
    const kernelConfirm = screen.getByRole('dialog', { name: 'Reverse this fulfillment' });
    expect(within(kernelConfirm).getByTestId('reversal-copy')).toHaveTextContent(
      'Reversing returns 2 units to Kernel stock',
    );
    await user.click(within(kernelConfirm).getByRole('button', { name: 'Reverse' }));

    await waitFor(() =>
      expect(screen.getByTestId('reversal-state-FUL#kernel-1')).toHaveTextContent('Already reversed'),
    );
  });

  it('withholds the second reversal until the read that follows the first one has landed', async () => {
    const user = userEvent.setup();
    const kernelFulfillment = fulfillmentFixture({
      fulfillmentId: 'FUL#kernel-1',
      quantity: 2,
      source: 'KERNEL_STOCK',
      inventoryMovementId: 'MOVE#kernel-1',
      createdAt: '2026-02-06T16:00:00Z',
    });
    const custodyReversal = fulfillmentFixture({
      fulfillmentId: 'REV#custody-1',
      recordType: 'REVERSAL',
      reversalOfFulfillmentId: 'FUL#custody-1',
      inventoryMovementId: 'MOVE#reversal-1',
      createdAt: '2026-02-07T15:00:00Z',
    });
    const reversedOrder = (version: number) =>
      unitOrderFixture({ fulfillmentVersion: version, lineItems: [lineFixture({ fulfilledQuantity: 0 })] });
    const kernelReversal = fulfillmentFixture({
      fulfillmentId: 'REV#kernel-1',
      quantity: 2,
      recordType: 'REVERSAL',
      source: 'KERNEL_STOCK',
      reversalOfFulfillmentId: 'FUL#kernel-1',
      inventoryMovementId: 'MOVE#reversal-2',
      createdAt: '2026-02-07T16:00:00Z',
    });
    const reversal = (fulfillmentId: string, version: number, key: string, answer: number, record: unknown) => ({
      request: {
        query: REVERSE_INDIVIDUAL_ORDER_FULFILLMENT,
        variables: {
          input: {
            orderId: ORDER,
            fulfillmentId,
            fulfillmentVersion: { expectedVersion: version },
            idempotency: { idempotencyKey: key },
          },
        },
      },
      result: {
        data: {
          reverseIndividualOrderFulfillment: {
            __typename: 'ReverseIndividualOrderFulfillmentPayload',
            order: reversedOrder(answer),
            reversal: record,
            inventoryPosition: null,
          },
        },
      },
    });

    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()]),
      adminHistoryQuery([fulfillmentFixture(), kernelFulfillment]),
      reversal('FUL#custody-1', 3, 'test-idem-1', 4, custodyReversal),
      adminHistoryQuery([fulfillmentFixture(), kernelFulfillment, custodyReversal]),
      ordersQuery([reversedOrder(4)], null, null, 1200),
      reversal('FUL#kernel-1', 4, 'test-idem-2', 5, kernelReversal),
      adminHistoryQuery([fulfillmentFixture(), kernelFulfillment, custodyReversal, kernelReversal]),
      ordersQuery([reversedOrder(5)]),
    ]);

    await openOrders(user);
    await openHistory(user);
    await user.click(await screen.findByTestId('reverse-FUL#custody-1'));
    const first = screen.getByRole('dialog', { name: 'Reverse this fulfillment' });
    await user.click(within(first).getByRole('button', { name: 'Reverse' }));

    expect(await screen.findByTestId('reversal-state-FUL#kernel-1', undefined, { timeout: 2000 })).toHaveTextContent(
      'Reading the Order again before the next reversal',
    );
    expect(screen.queryByTestId('reverse-FUL#kernel-1')).toBeNull();

    await waitFor(
      () => expect(screen.getByTestId(`order-version-${ORDER}`)).toHaveTextContent('0 of 3 fulfilled'),
      {
        timeout: 4000,
      },
    );
    await user.click(await screen.findByTestId('reverse-FUL#kernel-1', undefined, { timeout: 4000 }));
    const second = await screen.findByRole('dialog', { name: 'Reverse this fulfillment' });
    await user.click(within(second).getByRole('button', { name: 'Reverse' }));

    await waitFor(() =>
      expect(screen.getByTestId('reversal-state-FUL#kernel-1')).toHaveTextContent('Already reversed'),
    );
  });

  it('privacy: what the Scout sees is the participant projection, with no actor account and no movement', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()]),
      adminHistoryQuery([
        fulfillmentFixture(),
        fulfillmentFixture({
          fulfillmentId: 'FUL#kernel-1',
          quantity: 2,
          source: 'KERNEL_STOCK',
          inventoryMovementId: 'MOVE#kernel-1',
          createdAt: '2026-02-06T16:00:00Z',
        }),
        fulfillmentFixture({
          fulfillmentId: 'REV#custody-1',
          recordType: 'REVERSAL',
          reversalOfFulfillmentId: 'FUL#custody-1',
          inventoryMovementId: 'MOVE#reversal-1',
          createdAt: '2026-02-07T15:00:00Z',
        }),
      ]),
    ]);

    await openOrders(user);
    await openHistory(user);

    expect(await screen.findByTestId(`fulfillment-actor-${'FUL#custody-1'}`)).toHaveTextContent(
      'ACCOUNT#avery · MOVE#custody-sale-1',
    );

    await user.click(screen.getByTestId('participant-view-toggle'));
    const view = await screen.findByTestId('participant-view');
    expect(within(view).getByTestId('participant-note')).toHaveTextContent(
      "Preview of what the Scout's family sees: the same records without the admin account or stock movement details.",
    );
    expect(within(view).getByTestId('participant-row-FUL#custody-1')).toHaveTextContent(
      "Fulfilled · Caramel Corn · 1 · Scout's custody",
    );
    expect(within(view).getByTestId('participant-row-FUL#kernel-1')).toHaveTextContent(
      'Fulfilled · Caramel Corn · 2 · Kernel stock',
    );
    expect(within(view).getByTestId('participant-row-REV#custody-1')).toHaveTextContent(
      "Reversal · Caramel Corn · 1 · Scout's custody",
    );
    expect(within(view).queryByText(/ACCOUNT#/)).not.toBeInTheDocument();
    expect(within(view).queryByText(/MOVE#/)).not.toBeInTheDocument();
  });

  it('an Order with no records yet says so, and a Council supply records no movement', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([
        orderFixture(),
        orderFixture({ orderId: 'ORDER#legacy-9', lineItems: [lineFixture({ lineItemId: 'LINE#legacy-1' })] }),
      ]),
      adminHistoryQuery([]),
      adminHistoryQuery(
        [
          fulfillmentFixture({
            fulfillmentId: 'FUL#ext-1',
            quantity: 3,
            source: 'EXTERNAL_COUNCIL',
            lineItemId: 'LINE#legacy-1',
            inventoryMovementId: null,
          }),
        ],
        'ORDER#legacy-9',
      ),
    ]);

    await openOrders(user);
    await user.click(await screen.findByTestId('order-history-ORDER#door-1'));
    expect(await screen.findByTestId('no-fulfillments-note')).toHaveTextContent(
      'Nothing has been fulfilled on this Order yet.',
    );
    expect(screen.queryByTestId('custody-sale-note')).not.toBeInTheDocument();
    await user.click(screen.getByTestId('participant-view-toggle'));
    expect(await screen.findByTestId('no-participant-fulfillments-note')).toHaveTextContent(
      'No records to show the Scout.',
    );
    await user.click(screen.getByRole('button', { name: 'Done' }));

    await user.click(await screen.findByTestId('order-history-ORDER#legacy-9'));
    expect(await screen.findByTestId('fulfillment-actor-FUL#ext-1')).toHaveTextContent('ACCOUNT#avery · no movement');
    expect(screen.getByTestId('fulfillment-source-FUL#ext-1')).toHaveTextContent(
      'Direct from Council · No Kernel stock changed',
    );
  });

  it("the Scout's view asks for nothing beyond the audit this screen already holds", async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([orderFixture()]),
      adminHistoryQuery([fulfillmentFixture()]),
    ]);

    await openOrders(user);
    await openHistory(user);
    await user.click(screen.getByTestId('participant-view-toggle'));

    expect(await screen.findByTestId('participant-row-FUL#custody-1')).toBeInTheDocument();
    expect(screen.queryByText("The Scout's own view of these records could not be loaded.")).not.toBeInTheDocument();
  });

  it('a version-less Order shows its audit but offers no reversal against nothing', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([
        orderFixture({
          orderId: 'ORDER#legacy-9',
          fulfillmentVersion: null,
          lineItems: [lineFixture({ lineItemId: 'LINE#legacy-1' })],
        }),
      ]),
      adminHistoryQuery([fulfillmentFixture({ lineItemId: 'LINE#legacy-1' })], 'ORDER#legacy-9'),
    ]);

    await chooseCampaign(user);
    await screen.findByTestId('order-block-ORDER#legacy-9');
    await user.click(await screen.findByTestId('order-history-ORDER#legacy-9'));
    await screen.findByTestId('audit-note');

    expect(await screen.findByTestId('reversal-state-FUL#custody-1')).toHaveTextContent(
      'Reversals are not available for this order',
    );
    expect(screen.queryByTestId('reverse-FUL#custody-1')).not.toBeInTheDocument();
  });

  it('shows a line it cannot act on, and says why in words the admin can act on', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      ordersQuery([
        orderFixture({
          lineItems: [
            lineFixture({ productId: BUTTER, lineItemId: null, fulfilledQuantity: null }),
            lineFixture({ productId: CARAMEL, fulfilledQuantity: 3 }),
          ],
        }),
        orderFixture({
          orderId: 'ORDER#legacy-9',
          fulfillmentVersion: null,
          lineItems: [lineFixture({ lineItemId: 'LINE#legacy-1' })],
        }),
      ]),
    ]);

    await openOrders(user);
    expect(await screen.findByTestId('line-row-ORDER#door-1#PROD#butter')).toBeInTheDocument();
    expect(screen.getByTestId('no-fulfill-ORDER#door-1#PROD#butter')).toHaveTextContent(
      'Older order line; cannot be fulfilled individually',
    );
    expect(screen.getByTestId(`no-fulfill-${LINE}`)).toHaveTextContent('Nothing owed');
    expect(screen.getByTestId('order-version-ORDER#legacy-9')).toHaveTextContent('1 of 3 fulfilled');
    expect(screen.getByTestId('no-fulfill-LINE#legacy-1')).toHaveTextContent(
      'Individual fulfillment is not available for this order',
    );
    expect(screen.getByTestId('no-fulfill-ORDER#door-1#PROD#butter').textContent).not.toMatch(/stable line id/i);
    expect(screen.getByTestId('order-version-ORDER#legacy-9').textContent).not.toMatch(/version|update/i);
    expect(screen.getByTestId('no-fulfill-LINE#legacy-1').textContent).not.toMatch(/version/i);
  });

  it('an Order list that failed to read is not shown as an empty one', async () => {
    const user = userEvent.setup();
    renderPanel([
      CATALOG_QUERY,
      ROSTER_QUERY,
      {
        request: {
          query: LIST_UNIT_SCOUT_CAMPAIGN_ORDERS,
          variables: { unitCampaignId: UC, campaignId: CAMP, page: { limit: INVENTORY_PAGE_SIZE } },
        },
        error: new GraphQLError('Service unavailable.'),
      },
    ]);

    await chooseCampaign(user);
    expect(await screen.findByText("Could not load this Scout's individual Orders.")).toBeInTheDocument();
    expect(screen.queryByTestId('no-orders-note')).not.toBeInTheDocument();
  });

  it('a Scout with no Orders says so, rather than showing an empty table', async () => {
    const user = userEvent.setup();
    renderPanel([CATALOG_QUERY, ROSTER_QUERY, ordersQuery([])]);

    await chooseCampaign(user);
    expect(await screen.findByTestId('no-orders-note')).toHaveTextContent(
      'This Scout has no individual Orders in this campaign.',
    );
  });

  it('an Orders read that lands after the screen has gone writes nothing', async () => {
    const user = userEvent.setup();
    const view = render(
      <MockedProvider
        mocks={
          [
            CATALOG_QUERY,
            ROSTER_QUERY,
            { ...ordersQuery([orderFixture()]), delay: 60 },
          ] as never[]
        }
      >
        <OrderFulfillmentPanel unitCampaignId={UC} />
      </MockedProvider>,
    );

    await chooseCampaign(user);
    view.unmount();
    await new Promise((resolve) => setTimeout(resolve, 120));

    expect(screen.queryByTestId(`order-block-${ORDER}`)).not.toBeInTheDocument();
  });

  it('displays a UTC-midnight orderDate as the selected calendar date in a UTC-8 timezone', async () => {
    const previousTz = process.env.TZ;
    process.env.TZ = 'America/Los_Angeles';
    try {
      const user = userEvent.setup();
      renderPanel([CATALOG_QUERY, ROSTER_QUERY, ordersQuery([orderFixture({ orderDate: '2026-02-06T00:00:00.000Z' })])]);

      await openOrders(user);
      const heading = await screen.findByTestId(`order-customer-${ORDER}`);
      expect(heading).toHaveTextContent('Nina Ngo · 2/6/2026');
      expect(heading).not.toHaveTextContent('2/5/2026');
    } finally {
      if (previousTz === undefined) {
        delete process.env.TZ;
      } else {
        process.env.TZ = previousTz;
      }
    }
  });

  it('defaults the new sale order date to the browser-local calendar date in a UTC-8 evening', async () => {
    const previousTz = process.env.TZ;
    process.env.TZ = 'America/Los_Angeles';
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-02-07T02:30:00.000Z'));
    try {
      const user = userEvent.setup();
      renderPanel([CATALOG_QUERY, ROSTER_QUERY, ordersQuery([])]);

      await chooseCampaign(user);
      await user.click(screen.getByTestId('record-custody-sale'));
      const dateInput = (await screen.findByTestId('sale-date')).querySelector('input') as HTMLInputElement;
      expect(dateInput.value).toBe('2026-02-06');
    } finally {
      vi.useRealTimers();
      if (previousTz === undefined) {
        delete process.env.TZ;
      } else {
        process.env.TZ = previousTz;
      }
    }
  });
});
