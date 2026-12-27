/**
 * Tests for InventoryMovementsSection (Show & Sell, slice 3).
 *
 * Covers the loading / error / empty / table states, the row cells (date,
 * movement-type label, product name with id fallback, signed delta summary,
 * reason with em-dash fallback, actor), the product and movement-type filters
 * (set then cleared back to "no filter", each refetching the first page), and
 * the "Load More" pagination: the button appears only while a nextToken
 * exists, shows a transient "Loading…" label while the next page is in flight,
 * appends the next page to the rows, and a failed page surfaces a dismissible
 * alert.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { InventoryMovementsSection } from '../../../src/components/inventory/InventoryMovementsSection';
import { INVENTORY_MOVEMENTS } from '../../../src/lib/inventoryGraphql';
import type {
  GqlInventoryMovementFieldsFragment,
  GqlInventoryMovementsQueryVariables,
} from '../../../src/types';
import type { ProductOption } from '../../../src/components/inventory/ScoutCustodySection';

const PRODUCTS: ProductOption[] = [
  { productId: 'prod-1', productName: 'Popcorn' },
  { productId: 'prod-2', productName: 'Cookies' },
];

/** One ledger movement; overrides replace individual fields. */
const makeMovement = (
  overrides: Partial<GqlInventoryMovementFieldsFragment> = {},
): GqlInventoryMovementFieldsFragment => ({
  __typename: 'InventoryMovement',
  movementId: 'mov-1',
  unitCampaignId: 'uc-1',
  productId: 'prod-1',
  movementType: 'RECEIPT',
  physicalDelta: 4,
  soldInPossessionDelta: 0,
  councilOnOrderDelta: -1,
  custodyDelta: 2,
  profileId: null,
  orderId: null,
  fulfillmentId: null,
  showAndSellId: null,
  reason: 'restock',
  occurredAt: '2026-01-01T00:00:00.000Z',
  actorAccountId: 'actor-1',
  idempotencyKey: 'idem-1',
  ...overrides,
});

/** A movement whose product id has no name (renders the id) and whose deltas are all zero. */
const makeUnknownMovement = (): GqlInventoryMovementFieldsFragment =>
  makeMovement({
    movementId: 'mov-x',
    productId: 'prod-x',
    movementType: 'ADJUSTMENT',
    physicalDelta: 0,
    soldInPossessionDelta: 0,
    councilOnOrderDelta: 0,
    custodyDelta: 0,
    reason: null,
    actorAccountId: 'actor-2',
    occurredAt: '2026-02-02T00:00:00.000Z',
  });

/** Captured request variables, in order, reset between tests. */
let capturedQueryVars: GqlInventoryMovementsQueryVariables[] = [];
/** Captured variables of the Load More (next-page) request. */
let capturedLoadMoreVars: GqlInventoryMovementsQueryVariables | undefined;

/** A first page that matches only the un-paginated request and yields mov-1. */
const firstPageMock = (): MockedResponse => ({
  request: {
    query: INVENTORY_MOVEMENTS,
    variables: (vars: GqlInventoryMovementsQueryVariables) => vars.nextToken === undefined,
  },
  result: { data: { inventoryMovements: { items: [makeMovement()], nextToken: 'tok-2' } } },
});

/** The next page: matches the tok-2 request, captures its variables, yields mov-2. */
const secondPageMock = (delay?: number): MockedResponse => ({
  ...(delay !== undefined ? { delay } : {}),
  request: {
    query: INVENTORY_MOVEMENTS,
    variables: (vars: GqlInventoryMovementsQueryVariables) => {
      capturedLoadMoreVars = vars;
      return vars.nextToken === 'tok-2';
    },
  },
  result: {
    data: {
      inventoryMovements: {
        items: [makeMovement({ movementId: 'mov-2', actorAccountId: 'actor-2' })],
        nextToken: null,
      },
    },
  },
});

/** A page that matches any request and yields an empty result (for filter tests). */
const emptyPageMock = (): MockedResponse => ({
  request: {
    query: INVENTORY_MOVEMENTS,
    variables: (vars: GqlInventoryMovementsQueryVariables) => {
      capturedQueryVars.push(vars);
      return true;
    },
  },
  result: { data: { inventoryMovements: { items: [], nextToken: null } } },
});

const movementsErrorMock: MockedResponse = {
  request: { query: INVENTORY_MOVEMENTS, variables: () => true },
  error: new Error('movements refused'),
};

const secondPageErrorMock: MockedResponse = {
  request: {
    query: INVENTORY_MOVEMENTS,
    variables: (vars: GqlInventoryMovementsQueryVariables) => vars.nextToken === 'tok-2',
  },
  error: new Error('page refused'),
};

function renderMovements(mocks: MockedResponse[], products: ProductOption[] = PRODUCTS) {
  return render(
    <MockedProvider mocks={mocks}>
      <InventoryMovementsSection unitCampaignId="uc-1" products={products} />
    </MockedProvider>,
  );
}

const formatExpectedLocal = (iso: string): string =>
  new Intl.DateTimeFormat('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(iso));

describe('InventoryMovementsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedQueryVars = [];
    capturedLoadMoreVars = undefined;
  });

  test('shows the loading spinner while the first page is in flight', () => {
    renderMovements([firstPageMock()]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('surfaces a query error as an alert', async () => {
    renderMovements([movementsErrorMock]);
    await screen.findByText(/Failed to load movements: movements refused/);
  });

  test('shows the empty state and no pagination button when nothing is recorded', async () => {
    renderMovements([
      {
        request: { query: INVENTORY_MOVEMENTS, variables: () => true },
        result: { data: { inventoryMovements: { items: [], nextToken: null } } },
      },
    ]);
    await screen.findByText('No movements recorded yet.');
    expect(screen.queryByRole('button', { name: 'Load More' })).not.toBeInTheDocument();
  });

  test('renders rows with local date-time, type, product, change, reason, and actor fallbacks', async () => {
    const withTime: MockedResponse = {
      request: { query: INVENTORY_MOVEMENTS, variables: () => true },
      result: {
        data: {
          inventoryMovements: {
            items: [
              makeMovement({ occurredAt: '2026-03-15T18:45:00.000Z' }),
              makeUnknownMovement(),
            ],
            nextToken: null,
          },
        },
      },
    };
    renderMovements([withTime]);
    await screen.findByText('actor-1');

    // mov-1: known product, local date AND time (not date-only), mixed deltas.
    expect(screen.getByText(formatExpectedLocal('2026-03-15T18:45:00.000Z'))).toBeInTheDocument();
    expect(screen.getByText('Receipt')).toBeInTheDocument();
    expect(screen.getByText('Popcorn')).toBeInTheDocument();
    expect(screen.getByText('Physical +4, On Order -1, Custody +2')).toBeInTheDocument();
    expect(screen.getByText('restock')).toBeInTheDocument();
    expect(screen.getByText('actor-1')).toBeInTheDocument();

    // mov-x: unknown product (id fallback), all-zero deltas, null reason.
    expect(screen.getByText(formatExpectedLocal('2026-02-02T00:00:00.000Z'))).toBeInTheDocument();
    expect(screen.getByText('Stock Adjustment')).toBeInTheDocument();
    expect(screen.getByText('prod-x')).toBeInTheDocument();
    expect(screen.getByText('No stock changes')).toBeInTheDocument();
    expect(screen.getByText('—')).toBeInTheDocument();
    expect(screen.getByText('actor-2')).toBeInTheDocument();
  });

  test('filters by product and back to all products, refetching the first page', async () => {
    const user = userEvent.setup();
    renderMovements([emptyPageMock(), emptyPageMock(), emptyPageMock()]);
    await screen.findByText('No movements recorded yet.');

    await user.click(screen.getByRole('combobox', { name: /^Product$/i }));
    await user.click(await screen.findByRole('option', { name: /^Popcorn$/ }));
    await waitFor(() => expect(capturedQueryVars.length).toBe(2));
    expect(capturedQueryVars[1].productId).toBe('prod-1');

    await user.click(screen.getByRole('combobox', { name: /^Product$/i }));
    await user.click(await screen.findByRole('option', { name: /^All products$/ }));
    await waitFor(() => expect(capturedQueryVars.length).toBe(3));
    expect(capturedQueryVars[2].productId).toBeUndefined();
  });

  test('filters by movement type and back to all types, refetching the first page', async () => {
    const user = userEvent.setup();
    renderMovements([emptyPageMock(), emptyPageMock(), emptyPageMock()]);
    await screen.findByText('No movements recorded yet.');

    await user.click(screen.getByRole('combobox', { name: /^Movement Type$/i }));
    await user.click(await screen.findByRole('option', { name: /^Receipt$/ }));
    await waitFor(() => expect(capturedQueryVars.length).toBe(2));
    expect(capturedQueryVars[1].movementType).toBe('RECEIPT');

    await user.click(screen.getByRole('combobox', { name: /^Movement Type$/i }));
    await user.click(await screen.findByRole('option', { name: /^All types$/ }));
    await waitFor(() => expect(capturedQueryVars.length).toBe(3));
    expect(capturedQueryVars[2].movementType).toBeUndefined();
  });

  test('shows the loading label while Load More is in flight', async () => {
    const user = userEvent.setup();
    renderMovements([firstPageMock(), secondPageMock(Infinity)]);
    await screen.findByText('actor-1');

    await user.click(screen.getByRole('button', { name: 'Load More' }));

    const loadingButton = await screen.findByRole('button', { name: 'Loading…' });
    expect(loadingButton).toBeDisabled();
  });

  test('pages forward with Load More and appends the next page', async () => {
    const user = userEvent.setup();
    renderMovements([firstPageMock(), secondPageMock()]);
    await screen.findByText('actor-1');

    await user.click(screen.getByRole('button', { name: 'Load More' }));

    await screen.findByText('actor-2');
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: 'Load More' })).not.toBeInTheDocument();
    });
    expect(capturedLoadMoreVars?.nextToken).toBe('tok-2');
  });

  test('surfaces a Load More error and dismisses the alert', async () => {
    const user = userEvent.setup();
    renderMovements([firstPageMock(), secondPageErrorMock]);
    await screen.findByText('actor-1');

    await user.click(screen.getByRole('button', { name: 'Load More' }));

    await screen.findByText('page refused');
    // The alert sits outside any dialog, so it is reachable without hidden.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('page refused')).not.toBeInTheDocument();
    });
  });

  test('tracks pagination via hasLoadedMore even when an appended page is empty', async () => {
    const user = userEvent.setup();
    const requestedTokens: (string | null | undefined)[] = [];
    const makePage = (token: string | null | undefined, items: GqlInventoryMovementFieldsFragment[], nextToken: string | null): MockedResponse => ({
      request: {
        query: INVENTORY_MOVEMENTS,
        variables: (vars: GqlInventoryMovementsQueryVariables) => {
          if (vars.nextToken !== undefined) requestedTokens.push(vars.nextToken);
          return vars.nextToken === token;
        },
      },
      result: { data: { inventoryMovements: { items, nextToken } } },
    });
    renderMovements([
      makePage(undefined, [makeMovement()], 'tok-empty'),
      makePage('tok-empty', [], 'tok-third'),
      makePage('tok-third', [makeMovement({ movementId: 'mov-3', actorAccountId: 'third-actor' })], null),
    ]);
    await screen.findByText('actor-1');

    await user.click(screen.getByRole('button', { name: 'Load More' }));
    // After an empty appended page, the next Load More must follow the LAST page's token (tok-third).
    await screen.findByRole('button', { name: 'Load More' });
    await user.click(screen.getByRole('button', { name: 'Load More' }));

    await screen.findByText('third-actor');
    expect(requestedTokens).toEqual(['tok-empty', 'tok-third']);
  });

  test('resets pagination state when unitCampaignId changes', async () => {
    const user = userEvent.setup();
    const loadMoreVars: GqlInventoryMovementsQueryVariables[] = [];
    const mocks: MockedResponse[] = [
      {
        request: {
          query: INVENTORY_MOVEMENTS,
          variables: (vars: GqlInventoryMovementsQueryVariables) => vars.unitCampaignId === 'uc-1' && vars.nextToken === undefined,
        },
        result: { data: { inventoryMovements: { items: [makeMovement()], nextToken: 'tok-uc1-2' } } },
      },
      {
        request: {
          query: INVENTORY_MOVEMENTS,
          variables: (vars: GqlInventoryMovementsQueryVariables) => {
            if (vars.nextToken === 'tok-uc1-2') loadMoreVars.push(vars);
            return vars.nextToken === 'tok-uc1-2';
          },
        },
        result: {
          data: {
            inventoryMovements: {
              items: [makeMovement({ movementId: 'mov-2', actorAccountId: 'uc1-page2-actor' })],
              nextToken: null,
            },
          },
        },
      },
      {
        request: {
          query: INVENTORY_MOVEMENTS,
          variables: (vars: GqlInventoryMovementsQueryVariables) => vars.unitCampaignId === 'uc-2' && vars.nextToken === undefined,
        },
        result: {
          data: {
            inventoryMovements: {
              items: [makeMovement({ movementId: 'mov-uc2', unitCampaignId: 'uc-2', actorAccountId: 'uc2-actor' })],
              nextToken: 'tok-uc2-2',
            },
          },
        },
      },
      {
        request: {
          query: INVENTORY_MOVEMENTS,
          variables: (vars: GqlInventoryMovementsQueryVariables) => vars.nextToken === 'tok-uc2-2',
        },
        result: {
          data: {
            inventoryMovements: {
              items: [makeMovement({ movementId: 'mov-uc2-2', unitCampaignId: 'uc-2', actorAccountId: 'uc2-page2-actor' })],
              nextToken: null,
            },
          },
        },
      },
    ];
    const view = render(
      <MockedProvider mocks={mocks}>
        <InventoryMovementsSection unitCampaignId="uc-1" products={PRODUCTS} />
      </MockedProvider>,
    );
    await screen.findByText('actor-1');

    await user.click(screen.getByRole('button', { name: 'Load More' }));
    await screen.findByText('uc1-page2-actor');

    view.rerender(
      <MockedProvider mocks={mocks}>
        <InventoryMovementsSection unitCampaignId="uc-2" products={PRODUCTS} />
      </MockedProvider>,
    );

    await screen.findByText('uc2-actor');
    expect(screen.queryByText('uc1-page2-actor')).not.toBeInTheDocument();
    expect(screen.queryByText('actor-1')).not.toBeInTheDocument();

    // Pagination token reset back to the new campaign's first-page token.
    await user.click(await screen.findByRole('button', { name: 'Load More' }));
    await screen.findByText('uc2-page2-actor');
    expect(loadMoreVars[0]?.nextToken).toBe('tok-uc1-2');
    expect(loadMoreVars).toHaveLength(1);
  });

  test('ignores an in-flight Load More response after the filter changes', async () => {
    const user = userEvent.setup();
    const mocks: MockedResponse[] = [
      firstPageMock(),
      secondPageMock(500), // resolves late with actor-2, nextToken null
      {
        request: {
          query: INVENTORY_MOVEMENTS,
          variables: (vars: GqlInventoryMovementsQueryVariables) => vars.productId === 'prod-2',
        },
        result: {
          data: {
            inventoryMovements: {
              items: [makeMovement({ movementId: 'mov-cookie', productId: 'prod-2', actorAccountId: 'cookie-actor' })],
              nextToken: null,
            },
          },
        },
      },
    ];
    renderMovements(mocks);
    await screen.findByText('actor-1');

    await user.click(screen.getByRole('button', { name: 'Load More' }));
    await screen.findByRole('button', { name: 'Loading…' });

    await user.click(screen.getByRole('combobox', { name: /^Product$/i }));
    await user.click(await screen.findByRole('option', { name: /^Cookies$/ }));

    await screen.findByText('cookie-actor');
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 700));
    });
    expect(screen.queryByText('actor-2')).not.toBeInTheDocument();
    expect(screen.getByText('cookie-actor')).toBeInTheDocument();
  });
});
