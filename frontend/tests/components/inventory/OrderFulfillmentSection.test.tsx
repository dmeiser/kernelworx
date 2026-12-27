/**
 * Tests for OrderFulfillmentSection (Show & Sell, slice 3).
 *
 * Covers the loading / error / empty states, the order card (seller-name
 * fallback, per-line ordered/fulfilled/remaining with a Fulfill action only
 * while remaining > 0, and the fulfillment history with a Reverse action only
 * on a non-reversed FULFILLMENT record), the fulfill dialog (stock-source
 * selection limited to KERNEL_STOCK / COUNCIL_DIRECT, quantity validation,
 * cancel, mutation-error alert inside the dialog with the dialog staying open,
 * and the orders refetch on success), the reverse dialog (required reason,
 * cancel, mutation error), and the "Load More" pagination with its transient
 * loading label and a dismissible page-error alert. Fulfill and reverse reuse
 * one idempotency key per dialog open/payload, reset appended pagination on
 * refetch and on unitCampaignId change, and invoke onInventoryChanged.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { OrderFulfillmentSection } from '../../../src/components/inventory/OrderFulfillmentSection';
import {
  UNIT_SCOUT_CAMPAIGN_ORDERS,
  FULFILL_INDIVIDUAL_ORDER_LINE,
  REVERSE_INDIVIDUAL_ORDER_FULFILLMENT,
} from '../../../src/lib/inventoryGraphql';
import type { GqlUnitOrderFieldsFragment } from '../../../src/types';
import { createIdempotencyKey } from '../../../src/lib/idempotency';

// Controllable idempotency key mock so key reuse across retries is testable.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: vi.fn(() => 'test-idempotency-key'),
}));

const mockCreateIdempotencyKey = vi.mocked(createIdempotencyKey);

/** One unit order with two lines and a fulfillment history; overrides replace fields. */
const makeOrder = (overrides: Partial<GqlUnitOrderFieldsFragment> = {}): GqlUnitOrderFieldsFragment => ({
  __typename: 'UnitOrder',
  orderId: 'order-1',
  profileId: 'profile-1',
  campaignId: 'campaign-1',
  sellerName: 'Alice Seller',
  unitId: 'unit-1',
  unitCampaignId: 'uc-1',
  orderDate: '2026-01-01T00:00:00.000Z',
  fulfillmentVersion: 3,
  lineItems: [
    {
      __typename: 'UnitOrderLine',
      lineItemId: 'line-1',
      productId: 'prod-1',
      productName: 'Popcorn',
      quantity: 5,
      fulfilledQuantity: 0,
    },
    {
      __typename: 'UnitOrderLine',
      lineItemId: 'line-2',
      productId: 'prod-2',
      productName: 'Cookies',
      quantity: 3,
      fulfilledQuantity: 3,
    },
  ],
  fulfillments: [
    {
      __typename: 'OrderFulfillment',
      fulfillmentId: 'ful-1',
      lineItemId: 'line-1',
      productId: 'prod-1',
      quantity: 5,
      source: 'KERNEL_STOCK',
      recordType: 'FULFILLMENT',
      reversalOfFulfillmentId: null,
      occurredAt: '2026-01-02T00:00:00.000Z',
      actorAccountId: 'actor-1',
      movementId: null,
    },
    {
      __typename: 'OrderFulfillment',
      fulfillmentId: 'ful-2',
      lineItemId: 'line-1',
      productId: 'prod-1',
      quantity: 5,
      source: 'KERNEL_STOCK',
      recordType: 'REVERSAL',
      reversalOfFulfillmentId: 'ful-1',
      occurredAt: '2026-01-03T00:00:00.000Z',
      actorAccountId: 'actor-1',
      movementId: null,
    },
    {
      __typename: 'OrderFulfillment',
      fulfillmentId: 'ful-3',
      lineItemId: 'line-2',
      productId: 'prod-2',
      quantity: 2,
      source: 'COUNCIL_DIRECT',
      recordType: 'FULFILLMENT',
      reversalOfFulfillmentId: null,
      occurredAt: '2026-01-04T00:00:00.000Z',
      actorAccountId: 'actor-1',
      movementId: null,
    },
  ],
  ...overrides,
});

/** Captured mutation inputs, reset between tests. */
let capturedFulfillInput: Record<string, unknown> | undefined;
let capturedReverseInput: Record<string, unknown> | undefined;

/** An orders page matching any request, yielding the default order. */
const ordersMock = (sellerName: string | null = 'Alice Seller'): MockedResponse => ({
  request: { query: UNIT_SCOUT_CAMPAIGN_ORDERS, variables: () => true },
  result: {
    data: { unitScoutCampaignOrders: { items: [makeOrder({ sellerName })], nextToken: null } },
  },
});

const ordersErrorMock: MockedResponse = {
  request: { query: UNIT_SCOUT_CAMPAIGN_ORDERS, variables: () => true },
  error: new Error('orders refused'),
};

const emptyOrdersMock: MockedResponse = {
  request: { query: UNIT_SCOUT_CAMPAIGN_ORDERS, variables: () => true },
  result: { data: { unitScoutCampaignOrders: { items: [], nextToken: null } } },
};

const fulfillMock = (): MockedResponse => ({
  request: {
    query: FULFILL_INDIVIDUAL_ORDER_LINE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedFulfillInput = vars.input;
      return true;
    },
  },
  result: { data: { fulfillIndividualOrderLine: makeOrder() } },
});

const reverseMock = (): MockedResponse => ({
  request: {
    query: REVERSE_INDIVIDUAL_ORDER_FULFILLMENT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedReverseInput = vars.input;
      return true;
    },
  },
  result: { data: { reverseIndividualOrderFulfillment: makeOrder() } },
});

const fulfillErrorMock: MockedResponse = {
  request: { query: FULFILL_INDIVIDUAL_ORDER_LINE, variables: () => true },
  error: new Error('fulfill refused'),
};

const reverseErrorMock: MockedResponse = {
  request: { query: REVERSE_INDIVIDUAL_ORDER_FULFILLMENT, variables: () => true },
  error: new Error('reverse refused'),
};

/** The first orders page: matches the un-paginated request, advertises a next page. */
const ordersFirstMock = (): MockedResponse => ({
  request: {
    query: UNIT_SCOUT_CAMPAIGN_ORDERS,
    variables: (vars: { nextToken?: string }) => vars.nextToken === undefined,
  },
  result: {
    data: { unitScoutCampaignOrders: { items: [makeOrder()], nextToken: 'tok-2' } },
  },
});

/** The next orders page: matches the tok-2 request, ends pagination. */
const ordersSecondMock = (delay?: number): MockedResponse => ({
  ...(delay !== undefined ? { delay } : {}),
  request: {
    query: UNIT_SCOUT_CAMPAIGN_ORDERS,
    variables: (vars: { nextToken?: string }) => vars.nextToken === 'tok-2',
  },
  result: {
    data: {
      unitScoutCampaignOrders: {
        items: [makeOrder({ orderId: 'order-2', sellerName: 'Bob Seller' })],
        nextToken: null,
      },
    },
  },
});

const ordersSecondErrorMock: MockedResponse = {
  request: {
    query: UNIT_SCOUT_CAMPAIGN_ORDERS,
    variables: (vars: { nextToken?: string }) => vars.nextToken === 'tok-2',
  },
  error: new Error('page refused'),
};

/** Picks a select option inside an open dialog by the option's accessible name. */
const pickOption = async (
  user: ReturnType<typeof userEvent.setup>,
  container: HTMLElement,
  selectName: RegExp,
  optionName: string,
) => {
  await user.click(within(container).getByRole('combobox', { name: selectName }));
  const option = await screen.findByRole('option', { name: optionName });
  await user.click(option);
};

function renderSection(mocks: MockedResponse[], onInventoryChanged?: () => void, unitCampaignId = 'uc-1') {
  return render(
    <MockedProvider mocks={mocks}>
      <OrderFulfillmentSection unitCampaignId={unitCampaignId} onInventoryChanged={onInventoryChanged} />
    </MockedProvider>,
  );
}

describe('OrderFulfillmentSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockCreateIdempotencyKey.mockReset();
    mockCreateIdempotencyKey.mockReturnValue('test-idempotency-key');
    capturedFulfillInput = undefined;
    capturedReverseInput = undefined;
  });

  test('shows the loading spinner while the orders query is in flight', () => {
    renderSection([ordersMock()]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('surfaces a query error as an alert', async () => {
    renderSection([ordersErrorMock]);
    await screen.findByText(/Failed to load orders: orders refused/);
  });

  test('shows the empty state when the campaign has no orders', async () => {
    renderSection([emptyOrdersMock]);
    await screen.findByText('No orders recorded for this campaign yet.');
    expect(screen.queryByRole('button', { name: 'Load More' })).not.toBeInTheDocument();
  });

  test('renders the order card with line actions and fulfillment history', async () => {
    renderSection([ordersMock()]);
    await screen.findByText(/Alice Seller .* Ordered 1\/1\/2026/);

    // Line items: Popcorn has remaining work (Fulfill), Cookies is fully fulfilled (—).
    expect(screen.getByText('Popcorn')).toBeInTheDocument();
    expect(screen.getByText('Cookies')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Fulfill$/ })).toBeInTheDocument();

    // Fulfillment history: dates, source/type labels.
    expect(screen.getByText('1/2/2026')).toBeInTheDocument();
    expect(screen.getByText('1/3/2026')).toBeInTheDocument();
    expect(screen.getByText('1/4/2026')).toBeInTheDocument();
    expect(screen.getByText('Council Direct')).toBeInTheDocument();
    expect(screen.getAllByText('Kernel Stock')).toHaveLength(2);
    expect(screen.getByText('Reversal')).toBeInTheDocument();
    expect(screen.getAllByText('Fulfillment')).toHaveLength(2);

    // Two em-dash fallbacks: the fully-fulfilled line and the REVERSAL record.
    expect(screen.getAllByText('—')).toHaveLength(2);

    // Reverse: ful-1 is reversed by ful-2 (disabled), ful-3 is not (enabled).
    const reverseButtons = screen.getAllByRole('button', { name: /^Reverse$/ });
    expect(reverseButtons).toHaveLength(2);
    expect(reverseButtons[0]).toBeDisabled();
    expect(reverseButtons[1]).toBeEnabled();
  });

  test('falls back to "Seller <id>" when the order has no seller name', async () => {
    renderSection([ordersMock(null)]);
    await screen.findByText(/Seller profile-1 .* Ordered 1\/1\/2026/);
  });

  test('fulfills an order line: validates, writes, refetches, and closes', async () => {
    const user = userEvent.setup();
    renderSection([ordersMock(), fulfillMock(), ordersMock('Refetched Seller')]);
    await screen.findByText(/Alice Seller/);

    await user.click(screen.getByRole('button', { name: /^Fulfill$/ }));
    const dialog = await screen.findByRole('dialog');

    // No stock source selected yet.
    await user.click(within(dialog).getByRole('button', { name: /^fulfill line$/i }));
    await waitFor(() => {
      expect(screen.getByText('Select where the stock comes from.')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('Select where the stock comes from.')).not.toBeInTheDocument();
    });

    await pickOption(user, dialog, /^stock source$/i, 'Kernel Stock');
    await user.type(within(dialog).getByLabelText(/^Quantity/), 'abc');
    await user.click(within(dialog).getByRole('button', { name: /^fulfill line$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a whole-number quantity.')).toBeInTheDocument();
    });
    expect(capturedFulfillInput).toBeUndefined();

    // A zero quantity is rejected too (exercising the positive-value guard).
    await user.clear(within(dialog).getByLabelText(/^Quantity/));
    await user.type(within(dialog).getByLabelText(/^Quantity/), '0');
    await user.click(within(dialog).getByRole('button', { name: /^fulfill line$/i }));
    expect(capturedFulfillInput).toBeUndefined();

    // More than the line's remaining quantity.
    await user.clear(within(dialog).getByLabelText(/^Quantity/));
    await user.type(within(dialog).getByLabelText(/^Quantity/), '9');
    await user.click(within(dialog).getByRole('button', { name: /^fulfill line$/i }));
    await waitFor(() => {
      expect(screen.getByText('Cannot fulfill 9: only 5 remaining.')).toBeInTheDocument();
    });
    expect(capturedFulfillInput).toBeUndefined();

    // A valid submit writes the line and refreshes the orders.
    await user.clear(within(dialog).getByLabelText(/^Quantity/));
    await user.type(within(dialog).getByLabelText(/^Quantity/), '2');
    await user.click(within(dialog).getByRole('button', { name: /^fulfill line$/i }));

    await waitFor(() => {
      expect(capturedFulfillInput).toBeDefined();
    });
    expect(capturedFulfillInput).toMatchObject({
      unitCampaignId: 'uc-1',
      orderId: 'order-1',
      lineItemId: 'line-1',
      quantity: 2,
      source: 'KERNEL_STOCK',
      expectedFulfillmentVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    await screen.findByText(/Refetched Seller/);
  });

  test('surfaces a fulfill mutation error inside the dialog, keeps the dialog open, and dismisses the alert', async () => {
    const user = userEvent.setup();
    renderSection([ordersMock(), fulfillErrorMock]);
    await screen.findByText(/Alice Seller/);

    await user.click(screen.getByRole('button', { name: /^Fulfill$/ }));
    const dialog = await screen.findByRole('dialog');
    await pickOption(user, dialog, /^stock source$/i, 'Kernel Stock');
    await user.type(within(dialog).getByLabelText(/^Quantity/), '2');
    await user.click(within(dialog).getByRole('button', { name: /^fulfill line$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('fulfill refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Fulfill Order Line' })).toBeInTheDocument();

    // The alert renders inside the dialog (not aria-hidden behind the backdrop).
    const alert = within(dialog).getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('fulfill refused')).not.toBeInTheDocument();
    });
    // The dialog stays open after the error.
    expect(screen.getByRole('heading', { name: 'Fulfill Order Line' })).toBeInTheDocument();
  });

  test('reverses a fulfillment: requires a reason, writes, refetches, and closes', async () => {
    const user = userEvent.setup();
    renderSection([ordersMock(), reverseMock(), ordersMock('Refetched Seller')]);
    await screen.findByText(/Alice Seller/);

    const reverseButtons = screen.getAllByRole('button', { name: /^Reverse$/ });
    await user.click(reverseButtons[1]); // ful-3, the non-reversed record
    const dialog = await screen.findByRole('dialog');

    // An empty reason is rejected.
    await user.click(within(dialog).getByRole('button', { name: /^reverse fulfillment$/i }));
    await waitFor(() => {
      expect(screen.getByText('A reason is required to reverse a fulfillment.')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('A reason is required to reverse a fulfillment.')).not.toBeInTheDocument();
    });

    await user.type(within(dialog).getByLabelText(/^Reason/), 'wrong stock shipped');
    await user.click(within(dialog).getByRole('button', { name: /^reverse fulfillment$/i }));

    await waitFor(() => {
      expect(capturedReverseInput).toBeDefined();
    });
    expect(capturedReverseInput).toMatchObject({
      unitCampaignId: 'uc-1',
      orderId: 'order-1',
      fulfillmentId: 'ful-3',
      reason: 'wrong stock shipped',
      expectedFulfillmentVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    await screen.findByText(/Refetched Seller/);
  });

  test('surfaces a reverse mutation error inside the dialog, keeps the dialog open, and dismisses the alert', async () => {
    const user = userEvent.setup();
    renderSection([ordersMock(), reverseErrorMock]);
    await screen.findByText(/Alice Seller/);

    const reverseButtons = screen.getAllByRole('button', { name: /^Reverse$/ });
    await user.click(reverseButtons[1]);
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText(/^Reason/), 'wrong stock shipped');
    await user.click(within(dialog).getByRole('button', { name: /^reverse fulfillment$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('reverse refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Reverse Fulfillment' })).toBeInTheDocument();
    const alert = within(dialog).getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('reverse refused')).not.toBeInTheDocument();
    });
  });

  test('shows the loading label while Load More is in flight', async () => {
    const user = userEvent.setup();
    renderSection([ordersFirstMock(), ordersSecondMock(Infinity)]);
    await screen.findByText(/Alice Seller/);

    await user.click(screen.getByRole('button', { name: 'Load More' }));

    const loadingButton = await screen.findByRole('button', { name: 'Loading…' });
    expect(loadingButton).toBeDisabled();
  });

  test('pages forward with Load More and appends the next page', async () => {
    const user = userEvent.setup();
    renderSection([ordersFirstMock(), ordersSecondMock()]);
    await screen.findByText(/Alice Seller/);

    await user.click(screen.getByRole('button', { name: 'Load More' }));

    await screen.findByText(/Bob Seller/);
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: 'Load More' })).not.toBeInTheDocument();
    });
  });

  test('surfaces a Load More error and dismisses the alert', async () => {
    const user = userEvent.setup();
    renderSection([ordersFirstMock(), ordersSecondErrorMock]);
    await screen.findByText(/Alice Seller/);

    await user.click(screen.getByRole('button', { name: 'Load More' }));

    await screen.findByText('page refused');
    // No dialog is open, so the section alert is reachable without hidden.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('page refused')).not.toBeInTheDocument();
    });
  });

  test('calls onInventoryChanged after fulfill and reverse and resets appended pages on refetch', async () => {
    const user = userEvent.setup();
    const onInventoryChanged = vi.fn();
    const requestedTokens: (string | undefined)[] = [];
    const ordersPage = (
      token: string | undefined,
      sellerName: string,
      orderId: string,
      nextToken: string | null,
    ): MockedResponse => ({
      request: {
        query: UNIT_SCOUT_CAMPAIGN_ORDERS,
        variables: (vars: { nextToken?: string }) => {
          if (vars.nextToken !== undefined) requestedTokens.push(vars.nextToken);
          return vars.nextToken === token;
        },
      },
      result: {
        data: {
          unitScoutCampaignOrders: { items: [makeOrder({ orderId, sellerName })], nextToken },
        },
      },
    });

    renderSection(
      [
        ordersPage(undefined, 'Alice Seller', 'order-1', 'tok-2'),
        ordersPage('tok-2', 'Bob Seller', 'order-2', null),
        fulfillMock(),
        ordersPage(undefined, 'Refetched First', 'order-1', 'tok-fresh-2'),
        ordersPage('tok-fresh-2', 'Fresh Page Two', 'order-3', null),
      ],
      onInventoryChanged,
    );
    await screen.findByText(/Alice Seller .* Ordered/);

    // Page forward so an appended order (Bob Seller) is visible.
    await user.click(screen.getByRole('button', { name: 'Load More' }));
    await screen.findByText(/Bob Seller .* Ordered/);
    expect(requestedTokens).toEqual(['tok-2']);

    // Fulfilling refreshes from page 1, resets appended orders, and calls onInventoryChanged.
    await user.click(screen.getAllByRole('button', { name: /^Fulfill$/ })[0]);
    const dialog = await screen.findByRole('dialog');
    await pickOption(user, dialog, /^stock source$/i, 'Kernel Stock');
    await user.type(within(dialog).getByLabelText(/^Quantity/), '2');
    await user.click(within(dialog).getByRole('button', { name: /^fulfill line$/i }));

    await screen.findByText(/Refetched First .* Ordered/);
    await waitFor(() => expect(onInventoryChanged).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(/Bob Seller .* Ordered/)).not.toBeInTheDocument();

    // Load More after refetch uses the fresh first-page token (tok-fresh-2), not stale pagination.
    await user.click(await screen.findByRole('button', { name: 'Load More' }));
    await screen.findByText(/Fresh Page Two .* Ordered/);
    expect(requestedTokens).toEqual(['tok-2', 'tok-fresh-2']);
  });

  test('calls onInventoryChanged after a reversal', async () => {
    const user = userEvent.setup();
    const onInventoryChanged = vi.fn();
    renderSection([ordersMock(), reverseMock(), ordersMock('Refetched Seller')], onInventoryChanged);
    await screen.findByText(/Alice Seller/);

    const reverseButtons = screen.getAllByRole('button', { name: /^Reverse$/ });
    await user.click(reverseButtons[1]);
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText(/^Reason/), 'shipped wrong item');
    await user.click(within(dialog).getByRole('button', { name: /^reverse fulfillment$/i }));

    await screen.findByText(/Refetched Seller/);
    expect(onInventoryChanged).toHaveBeenCalledTimes(1);
  });

  test('resets appendedOrders and pagination state when unitCampaignId changes', async () => {
    const user = userEvent.setup();
    const nextPageVars: (string | undefined)[] = [];
    const mocks: MockedResponse[] = [
      {
        request: {
          query: UNIT_SCOUT_CAMPAIGN_ORDERS,
          variables: (vars: { unitCampaignId: string; nextToken?: string }) =>
            vars.unitCampaignId === 'uc-1' && vars.nextToken === undefined,
        },
        result: {
          data: { unitScoutCampaignOrders: { items: [makeOrder()], nextToken: 'tok-uc1-2' } },
        },
      },
      {
        request: {
          query: UNIT_SCOUT_CAMPAIGN_ORDERS,
          variables: (vars: { nextToken?: string }) => {
            if (vars.nextToken === 'tok-uc1-2') nextPageVars.push(vars.nextToken);
            return vars.nextToken === 'tok-uc1-2';
          },
        },
        result: {
          data: {
            unitScoutCampaignOrders: {
              items: [makeOrder({ orderId: 'order-2', sellerName: 'Bob Seller' })],
              nextToken: null,
            },
          },
        },
      },
      {
        request: {
          query: UNIT_SCOUT_CAMPAIGN_ORDERS,
          variables: (vars: { unitCampaignId: string; nextToken?: string }) =>
            vars.unitCampaignId === 'uc-2' && vars.nextToken === undefined,
        },
        result: {
          data: {
            unitScoutCampaignOrders: {
              items: [makeOrder({ orderId: 'uc2-order-1', sellerName: 'Second Campaign Seller' })],
              nextToken: 'tok-uc2-2',
            },
          },
        },
      },
      {
        request: {
          query: UNIT_SCOUT_CAMPAIGN_ORDERS,
          variables: (vars: { nextToken?: string }) => {
            if (vars.nextToken === 'tok-uc2-2') nextPageVars.push(vars.nextToken);
            return vars.nextToken === 'tok-uc2-2';
          },
        },
        result: {
          data: {
            unitScoutCampaignOrders: {
              items: [makeOrder({ orderId: 'uc2-order-2', sellerName: 'Second Campaign Page Two' })],
              nextToken: null,
            },
          },
        },
      },
    ];
    const renderTree = (id: string) => (
      <MockedProvider mocks={mocks}>
        <OrderFulfillmentSection unitCampaignId={id} />
      </MockedProvider>
    );
    const view = render(renderTree('uc-1'));
    await screen.findByText(/Alice Seller/);

    await user.click(screen.getByRole('button', { name: 'Load More' }));
    await screen.findByText(/Bob Seller/);

    view.rerender(renderTree('uc-2'));
    await screen.findByText(/Second Campaign Seller/);
    expect(screen.queryByText(/Bob Seller/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Alice Seller/)).not.toBeInTheDocument();

    await user.click(await screen.findByRole('button', { name: 'Load More' }));
    await screen.findByText(/Second Campaign Page Two/);
    expect(nextPageVars).toEqual(['tok-uc1-2', 'tok-uc2-2']);
  });

  test('reuses one fulfill idempotency key for an unchanged retry and rotates it for a changed payload', async () => {
    mockCreateIdempotencyKey.mockReturnValueOnce('ful-key-1').mockReturnValueOnce('ful-key-2');
    const inputs: Record<string, unknown>[] = [];
    const captureFulfill = (error?: Error): MockedResponse => ({
      request: {
        query: FULFILL_INDIVIDUAL_ORDER_LINE,
        variables: (vars: { input: Record<string, unknown> }) => {
          inputs.push(vars.input);
          return true;
        },
      },
      ...(error !== undefined ? { error } : { result: { data: { fulfillIndividualOrderLine: makeOrder() } } }),
    });
    const user = userEvent.setup();
    renderSection([
      ordersMock(),
      captureFulfill(new Error('occ conflict')),
      captureFulfill(new Error('occ conflict')),
      captureFulfill(),
      ordersMock('Refetched Seller'),
    ]);
    await screen.findByText(/Alice Seller/);

    await user.click(screen.getByRole('button', { name: /^Fulfill$/ }));
    const dialog = await screen.findByRole('dialog');
    await pickOption(user, dialog, /^stock source$/i, 'Kernel Stock');
    await user.type(within(dialog).getByLabelText(/^Quantity/), '2');
    const submit = within(dialog).getByRole('button', { name: /^fulfill line$/i });

    await user.click(submit);
    await within(dialog).findByText('occ conflict');
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));
    await waitFor(() => expect(submit).toBeEnabled());
    expect(inputs[0]?.idempotencyKey).toBe('ful-key-1');
    expect(inputs[1]?.idempotencyKey).toBe('ful-key-1');
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);

    await user.clear(within(dialog).getByLabelText(/^Quantity/));
    await user.type(within(dialog).getByLabelText(/^Quantity/), '3');
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(3));
    expect(inputs[2]?.idempotencyKey).toBe('ful-key-2');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  test('reuses one reverse idempotency key for an unchanged retry and rotates it on a new dialog open', async () => {
    mockCreateIdempotencyKey.mockReturnValueOnce('rev-key-1').mockReturnValueOnce('rev-key-2');
    const inputs: Record<string, unknown>[] = [];
    const captureReverse = (): MockedResponse => ({
      request: {
        query: REVERSE_INDIVIDUAL_ORDER_FULFILLMENT,
        variables: (vars: { input: Record<string, unknown> }) => {
          inputs.push(vars.input);
          return true;
        },
      },
      error: new Error('reverse refused'),
    });
    const user = userEvent.setup();
    renderSection([ordersMock(), captureReverse(), captureReverse(), captureReverse()]);
    await screen.findByText(/Alice Seller/);

    const openReverse = async () => {
      const buttons = screen.getAllByRole('button', { name: /^Reverse$/ });
      await user.click(buttons[1]);
      return screen.findByRole('dialog');
    };

    const dialog = await openReverse();
    await user.type(within(dialog).getByLabelText(/^Reason/), 'fix count');
    const submit = within(dialog).getByRole('button', { name: /^reverse fulfillment$/i });
    await user.click(submit);
    await within(dialog).findByText('reverse refused');
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(inputs[0]?.idempotencyKey).toBe('rev-key-1');
    expect(inputs[1]?.idempotencyKey).toBe('rev-key-1');

    const cancel = within(dialog).getByRole('button', { name: /^cancel$/i });
    await waitFor(() => expect(cancel).toBeEnabled());
    await user.click(cancel);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const dialog2 = await openReverse();
    await user.type(within(dialog2).getByLabelText(/^Reason/), 'fix count');
    await user.click(within(dialog2).getByRole('button', { name: /^reverse fulfillment$/i }));
    await waitFor(() => expect(inputs).toHaveLength(3));
    expect(inputs[2]?.idempotencyKey).toBe('rev-key-2');
  });
});
