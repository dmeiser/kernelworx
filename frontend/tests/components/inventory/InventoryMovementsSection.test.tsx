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
import { render, screen, waitFor, within } from '@testing-library/react';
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

const twoRowMock: MockedResponse = {
  request: { query: INVENTORY_MOVEMENTS, variables: () => true },
  result: {
    data: {
      inventoryMovements: { items: [makeMovement(), makeUnknownMovement()], nextToken: null },
    },
  },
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

  test('renders rows with type, product, change, reason, and actor fallbacks', async () => {
    renderMovements([twoRowMock]);
    await screen.findByText('actor-1');

    // mov-1: known product, mixed deltas, a reason.
    expect(screen.getByText('1/1/2026')).toBeInTheDocument();
    expect(screen.getByText('Receipt')).toBeInTheDocument();
    expect(screen.getByText('Popcorn')).toBeInTheDocument();
    expect(screen.getByText('Physical +4, On Order -1, Custody +2')).toBeInTheDocument();
    expect(screen.getByText('restock')).toBeInTheDocument();
    expect(screen.getByText('actor-1')).toBeInTheDocument();

    // mov-x: unknown product (id fallback), all-zero deltas, null reason.
    expect(screen.getByText('2/2/2026')).toBeInTheDocument();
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
});
