
import { StrictMode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { waitFor } from '@testing-library/react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloProvider } from '@apollo/client/react';
import { MockedProvider } from '@apollo/client/testing/react';
import { GraphQLError } from 'graphql';
import { InventoryMovementHistory } from '../src/components/InventoryMovementHistory';
import { InventoryPanel } from '../src/components/InventoryPanel';
import {
  ADJUST_COUNCIL_ON_ORDER,
  ADJUST_INVENTORY,
  GET_INVENTORY_MOVEMENTS,
  GET_INVENTORY_POSITIONS,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_UNIT_CAMPAIGN_ROSTER,
  RECORD_INVENTORY_RECEIPT,
} from '../src/lib/graphql';
import { INVENTORY_PAGE_SIZE, MAX_QUANTITY, STOCK_ONLY_NOTE } from '../src/lib/inventory';
import { UNIT_PAGE_SIZE } from '../src/lib/units';
import { chooseOption, clearAndType, clearField, typeInto } from './helpers/unitUi';

const UC = 'UNITCAMP#pack-3149-fall';
const CARAMEL = 'PROD#caramel';
const BUTTER = 'PROD#butter';

const POSITION_VARIABLES = { unitCampaignId: UC, productIds: [CARAMEL, BUTTER], page: { limit: INVENTORY_PAGE_SIZE } };
const MOVEMENT_VARIABLES = {
  unitCampaignId: UC,
  productId: undefined,
  movementType: undefined,
  profileId: undefined,
  dateRange: undefined,
  page: { limit: INVENTORY_PAGE_SIZE },
};

let keySequence = 0;

beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

function positionFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'InventoryPosition',
    unitCampaignId: UC,
    productId: CARAMEL,
    kernelPhysicalQty: 14,
    soldInPossessionQty: 0,
    councilOnOrderQty: 0,
    version: 3,
    createdAt: '2026-02-01T15:00:00Z',
    updatedAt: '2026-02-05T15:00:00Z',
    sellableKernelQty: 10,
    assignedOpenQty: 0,
    unassignedKernelQty: 10,
    assignmentOverageQty: 0,
    withScoutQty: 4,
    totalUnitOwnedUndeliveredQty: 14,
    ...overrides,
  };
}

const caramel = () => positionFixture();
const butter = () =>
  positionFixture({
    productId: BUTTER,
    kernelPhysicalQty: 24,
    sellableKernelQty: 14,
    unassignedKernelQty: 14,
    withScoutQty: 10,
    totalUnitOwnedUndeliveredQty: 24,
    councilOnOrderQty: 6,
    version: 5,
  });

function positionsQuery(items: unknown[], pageInfo: Record<string, unknown> = { endCursor: null, hasNextPage: false }) {
  return {
    request: { query: GET_INVENTORY_POSITIONS, variables: POSITION_VARIABLES },
    result: {
      data: {
        inventoryPositions: {
          __typename: 'InventoryPositionConnection',
          items,
          pageInfo: { __typename: 'PageInfo', ...pageInfo },
        },
      },
    },
  };
}

const catalogQuery = {
  request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } },
  result: {
    data: {
      unitCampaignCatalog: {
        __typename: 'UnitCampaignCatalog',
        catalogId: 'CATALOG#fall',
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

function movementFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'InventoryMovement',
    movementId: 'MOVE#receipt-1',
    unitCampaignId: UC,
    productId: CARAMEL,
    movementType: 'RECEIPT',
    kernelPhysicalDelta: 14,
    soldPossessionDelta: 0,
    withScoutDelta: 0,
    assignedDelta: 0,
    councilOnOrderDelta: 0,
    profileId: null,
    showAndSellId: null,
    orderId: null,
    fulfillmentId: null,
    reason: null,
    actorAccountId: 'ACCOUNT#avery',
    actorDisplayName: 'Avery Kernel',
    occurredAt: '2026-02-01T15:00:00Z',
    idempotencyKey: 'receipt-1',
    inventoryVersion: 1,
    ...overrides,
  };
}

function rosterQuery(
  items: unknown[] = [
    {
      __typename: 'UnitCampaignMembership',
      unitCampaignId: UC,
      unitId: 'UNIT#pack-3149',
      campaignId: 'CAMPAIGN#devon',
      profileId: 'PROFILE#devon',
      scoutName: 'Devon Scout',
      campaignName: 'Devon Fall',
      scoutCampaignCatalogId: 'CATALOG#fall',
      status: 'ACTIVE',
      joinedByAccountId: 'ACCOUNT#devon',
      joinedAt: '2026-01-10T15:00:00Z',
      removedByAccountId: null,
      removedAt: null,
      version: 1,
      guardVersion: 1,
    },
  ],
) {
  return {
    request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } } },
    result: {
      data: {
        unitCampaignRoster: {
          __typename: 'UnitCampaignMembershipConnection',
          items,
          pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
        },
      },
    },
  };
}

function movementsQuery(items: unknown[], variables: Record<string, unknown> = MOVEMENT_VARIABLES) {
  return {
    request: { query: GET_INVENTORY_MOVEMENTS, variables },
    result: {
      data: {
        inventoryMovements: {
          __typename: 'InventoryMovementConnection',
          items,
          pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
        },
      },
    },
  };
}

function renderPanel(mocks: unknown[], roster: unknown = rosterQuery()) {
  render(
    <MockedProvider mocks={[roster, ...mocks] as never}>
      <InventoryPanel unitCampaignId={UC} />
    </MockedProvider>,
  );
}

async function expectNoRefusal() {
  await waitFor(() => expect(screen.queryByTestId('form-dialog-confirm')).not.toBeInTheDocument());
  expect(screen.queryByText(/refused|could not be/)).not.toBeInTheDocument();
}

async function openAction(testId: string, user: ReturnType<typeof userEvent.setup>) {
  const button = await screen.findByTestId(testId);
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
}

async function fillStock(productId: string, quantity: string, user: ReturnType<typeof userEvent.setup>) {
  await chooseOption('stock-product', productId === CARAMEL ? 'Caramel Corn' : 'Butter Popcorn', user);
  if (quantity === '') {
    await clearField('stock-quantity', user);
    return;
  }
  await clearAndType('stock-quantity', quantity, user);
}

describe('InventoryPanel', () => {
  it('shows every derived balance the server computed, beside the stock it is derived from', async () => {
    renderPanel([catalogQuery, positionsQuery([caramel(), butter()]), movementsQuery([])]);

    const row = await screen.findByTestId(`position-row-${CARAMEL}`);
    expect(within(row).getByTestId(`position-kernel-${CARAMEL}`)).toHaveTextContent('14');
    expect(within(row).getByTestId(`position-sellable-${CARAMEL}`)).toHaveTextContent('10');
    expect(within(row).getByTestId(`position-unassigned-${CARAMEL}`)).toHaveTextContent('10');
    expect(within(row).getByTestId(`position-with-scout-${CARAMEL}`)).toHaveTextContent('4');
    expect(within(row).getByTestId(`position-owned-${CARAMEL}`)).toHaveTextContent('14');
    expect(within(row).getByTestId(`position-version-${CARAMEL}`)).toHaveTextContent('v3');

    const butterRow = screen.getByTestId(`position-row-${BUTTER}`);
    expect(within(butterRow).getByTestId(`position-kernel-${BUTTER}`)).toHaveTextContent('24');
    expect(within(butterRow).getByTestId(`position-on-order-${BUTTER}`)).toHaveTextContent('6');
    expect(screen.getByTestId('position-count')).toHaveTextContent('2 products in this campaign');
  });

  it('names an assignment overage instead of hiding it in a total', async () => {
    renderPanel([
      catalogQuery,
      positionsQuery([positionFixture({ assignmentOverageQty: 3, assignedOpenQty: 17, sellableKernelQty: 0 })]),
      movementsQuery([]),
    ]);

    expect(await screen.findByTestId(`position-overage-${CARAMEL}`)).toHaveTextContent('3');
  });

  it('says a stock change is stock only, where the write is offered', async () => {
    renderPanel([catalogQuery, positionsQuery([caramel()]), movementsQuery([])]);

    const note = await screen.findByTestId('stock-only-note');
    expect(note).toHaveTextContent(STOCK_ONLY_NOTE);
    expect(note.textContent).toContain('no order, sale, payment, trade record, fulfillment, or Scout credit');

    await openAction('record-receipt', userEvent.setup());
    expect(screen.getByTestId('stock-only-note')).toBeInTheDocument();
  });

  it('describes the stock quantity field in product units rather than the Kernel role', async () => {
    const user = userEvent.setup();
    renderPanel([catalogQuery, positionsQuery([caramel()]), movementsQuery([])]);

    await openAction('record-receipt', user);
    expect(screen.getByTestId('stock-quantity')).toHaveTextContent('Whole units only.');
    expect(screen.getByTestId('stock-quantity')).not.toHaveTextContent(/whole kernels/i);
  });

  it('records a receipt and shows the balance that write moved', async () => {
    const user = userEvent.setup();
    renderPanel([
      catalogQuery,
      positionsQuery([positionFixture({ kernelPhysicalQty: 0, sellableKernelQty: 0, unassignedKernelQty: 0, withScoutQty: 0, totalUnitOwnedUndeliveredQty: 0, version: 0 })]),
      movementsQuery([]),
      {
        request: {
          query: RECORD_INVENTORY_RECEIPT,
          variables: {
            input: { unitCampaignId: UC, productId: CARAMEL, quantity: 14, idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { recordInventoryReceipt: positionFixture({ kernelPhysicalQty: 14, version: 1 }) } },
      },
      positionsQuery([caramel()]),
    ]);

    await openAction('record-receipt', user);
    await fillStock(CARAMEL, '14', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.getByTestId(`position-kernel-${CARAMEL}`)).toHaveTextContent('14'));
    await expectNoRefusal();
  });

  it('mints a new idempotency key for a second identical receipt and reuses it across a failed retry', async () => {
    const user = userEvent.setup();
    const body = (idempotencyKey: string) => ({ unitCampaignId: UC, productId: CARAMEL, quantity: 14, idempotency: { idempotencyKey } });
    renderPanel([
      catalogQuery,
      positionsQuery([positionFixture({ kernelPhysicalQty: 0, sellableKernelQty: 0, unassignedKernelQty: 0, withScoutQty: 0, totalUnitOwnedUndeliveredQty: 0, version: 0 })]),
      movementsQuery([]),
      {
        request: { query: RECORD_INVENTORY_RECEIPT, variables: { input: body('test-idem-1') } },
        result: { data: { recordInventoryReceipt: positionFixture({ kernelPhysicalQty: 14, version: 1 }) } },
      },
      positionsQuery([caramel()]),
      movementsQuery([movementFixture()]),
      {
        request: { query: RECORD_INVENTORY_RECEIPT, variables: { input: body('test-idem-2') } },
        error: new GraphQLError('Network error on receipt.', { extensions: { code: 'NETWORK' } }),
      },
      {
        request: { query: RECORD_INVENTORY_RECEIPT, variables: { input: body('test-idem-2') } },
        result: { data: { recordInventoryReceipt: positionFixture({ kernelPhysicalQty: 28, version: 2 }) } },
      },
      positionsQuery([positionFixture({ kernelPhysicalQty: 28, version: 2 })]),
      movementsQuery([movementFixture(), movementFixture({ movementId: 'MOVE#receipt-2', idempotencyKey: 'test-idem-2' })]),
    ]);

    await openAction('record-receipt', user);
    await fillStock(CARAMEL, '14', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    await waitFor(() => expect(screen.getByTestId(`position-kernel-${CARAMEL}`)).toHaveTextContent('14'));
    await expectNoRefusal();

    await openAction('record-receipt', user);
    await fillStock(CARAMEL, '14', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText(/could not be recorded|Network error on receipt/)).toBeInTheDocument();

    await user.click(screen.getByTestId('form-dialog-confirm'));
    await waitFor(() => expect(screen.getByTestId(`position-kernel-${CARAMEL}`)).toHaveTextContent('28'), { timeout: 3000 });
    await expectNoRefusal();
    expect(screen.getByTestId('movement-count')).toHaveTextContent('2 movements');
  });

  it('moves the movement trail with the stock it just changed', async () => {
    const user = userEvent.setup();
    renderPanel([
      catalogQuery,
      positionsQuery([
        positionFixture({
          kernelPhysicalQty: 0,
          sellableKernelQty: 0,
          unassignedKernelQty: 0,
          withScoutQty: 0,
          totalUnitOwnedUndeliveredQty: 0,
          version: 0,
        }),
      ]),
      movementsQuery([]),
      {
        request: {
          query: RECORD_INVENTORY_RECEIPT,
          variables: {
            input: {
              unitCampaignId: UC,
              productId: CARAMEL,
              quantity: 14,
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { recordInventoryReceipt: positionFixture({ kernelPhysicalQty: 14, version: 1 }) } },
      },
      positionsQuery([caramel()]),
      movementsQuery([movementFixture()]),
    ]);

    expect(await screen.findByTestId('movement-count')).toHaveTextContent('0 movements');

    await openAction('record-receipt', user);
    await fillStock(CARAMEL, '14', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.getByTestId(`position-kernel-${CARAMEL}`)).toHaveTextContent('14'));
    expect(await screen.findByTestId('movement-row-MOVE#receipt-1', undefined, { timeout: 2000 })).toBeInTheDocument();
    expect(screen.getByTestId('movement-count')).toHaveTextContent('1 movement');
  });

  it('refuses the shapes an unsigned quantity field will not take, before any write is sent', async () => {
    const user = userEvent.setup();
    renderPanel([catalogQuery, positionsQuery([caramel()]), movementsQuery([])]);

    await openAction('record-receipt', user);
    await fillStock(CARAMEL, '2.5', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter a whole number.')).toBeInTheDocument();

    await fillStock(CARAMEL, 'two', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter a whole number.')).toBeInTheDocument();

    await fillStock(CARAMEL, '', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter a quantity.')).toBeInTheDocument();

    await fillStock(CARAMEL, '-3', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter a whole number.')).toBeInTheDocument();
    expect(screen.queryByTestId('form-dialog-confirm')).toBeInTheDocument();
  });

  it('refuses the shapes a signed change field will not take, in its own words', async () => {
    const user = userEvent.setup();
    renderPanel([catalogQuery, positionsQuery([caramel()]), movementsQuery([])]);

    await openAction('adjust-stock', user);
    await fillStock(CARAMEL, '2.5', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter a whole number, positive or negative.')).toBeInTheDocument();

    await fillStock(CARAMEL, '-2.5', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter a whole number, positive or negative.')).toBeInTheDocument();

    await fillStock(CARAMEL, '0', user);
    await typeInto('stock-reason', 'bin miscount', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText('Enter a change other than zero.')).toBeInTheDocument();

    await fillStock(CARAMEL, `-${MAX_QUANTITY + 1}`, user);
    await user.click(screen.getByTestId('form-dialog-confirm'));
    expect(await screen.findByText(`Enter a change between -${MAX_QUANTITY} and ${MAX_QUANTITY}.`)).toBeInTheDocument();
  });

  it('will not adjust stock without the reason the audit trail needs', async () => {
    const user = userEvent.setup();
    renderPanel([catalogQuery, positionsQuery([caramel()]), movementsQuery([])]);

    // The position table renders only after the catalog resolves and the chunked
    // positions query drains; under full-suite parallelism that chain can exceed
    // the 1000ms findByRole default (observed 1423ms in-suite, green in isolation).
    expect(
      await screen.findByRole('columnheader', { name: 'Unit stock on hand' }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Stock with Scouts' })).toBeInTheDocument();
    await openAction('adjust-stock', user);
    expect(screen.getByRole('dialog', { name: 'Adjust Unit stock' })).toBeInTheDocument();
    await fillStock(CARAMEL, '-2', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    expect(await screen.findByText('Say why the stock changed.')).toBeInTheDocument();
    expect(screen.getByTestId('stock-reason')).toBeInTheDocument();
    expect(screen.getByText('Note who this was for or why the count changed for the audit trail.')).toBeInTheDocument();
  });

  it('refuses to write a change it cannot name a product for, and lets the admin put the refusal away', async () => {
    const user = userEvent.setup();
    renderPanel([catalogQuery, positionsQuery([caramel()]), movementsQuery([])]);

    await openAction('record-receipt', user);
    await clearAndType('stock-quantity', '4', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText('Choose a product.')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Close' }));
    expect(within(dialog).queryByText('Choose a product.')).not.toBeInTheDocument();
    expect(screen.getByTestId('form-dialog-confirm')).toBeInTheDocument();
  });

  it('lets a Council on-order expectation fall to zero, and asks for no reason to do it', async () => {
    const user = userEvent.setup();
    renderPanel([
      catalogQuery,
      positionsQuery([butter()]),
      movementsQuery([]),
      {
        request: {
          query: ADJUST_COUNCIL_ON_ORDER,
          variables: {
            input: {
              unitCampaignId: UC,
              productId: BUTTER,
              quantityDelta: -6,
              reason: '',
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { adjustCouncilOnOrder: butter() } },
      },
      positionsQuery([positionFixture({ productId: BUTTER, councilOnOrderQty: 0 })]),
    ]);

    await openAction('adjust-on-order', user);
    expect(screen.getByText('Note why the expected quantity changed.')).toBeInTheDocument();
    await fillStock(BUTTER, '-6', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.getByTestId(`position-on-order-${BUTTER}`)).toHaveTextContent('0'));
    await expectNoRefusal();
  });

  it('replays one intent when a refused adjustment is confirmed again', async () => {
    const user = userEvent.setup();
    const body = {
      unitCampaignId: UC,
      productId: CARAMEL,
      quantityDelta: -2,
      reason: 'bin miscount',
      idempotency: { idempotencyKey: 'test-idem-1' },
    };
    renderPanel([
      catalogQuery,
      positionsQuery([caramel()]),
      movementsQuery([]),
      {
        request: { query: ADJUST_INVENTORY, variables: { input: body } },
        error: new GraphQLError('Kernel stock would go below what We Owe holds.', { extensions: { code: 'CONFLICT' } }),
      },
      {
        request: { query: ADJUST_INVENTORY, variables: { input: body } },
        result: { data: { adjustInventory: positionFixture({ kernelPhysicalQty: 12, version: 4 }) } },
      },
      positionsQuery([positionFixture({ kernelPhysicalQty: 12, version: 4 })]),
    ]);

    await openAction('adjust-stock', user);
    await fillStock(CARAMEL, '-2', user);
    await typeInto('stock-reason', 'bin miscount', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    expect(await screen.findByText('Kernel stock would go below what We Owe holds.')).toBeInTheDocument();
    await user.click(screen.getByTestId('form-dialog-confirm'));

    await waitFor(() => expect(screen.getByTestId(`position-kernel-${CARAMEL}`)).toHaveTextContent('12'));
  });

  it('says what the server said when a write is refused for a reason it named', async () => {
    const user = userEvent.setup();
    renderPanel([
      catalogQuery,
      positionsQuery([caramel()]),
      movementsQuery([]),
      {
        request: {
          query: ADJUST_INVENTORY,
          variables: {
            input: {
              unitCampaignId: UC,
              productId: CARAMEL,
              quantityDelta: -2,
              reason: 'damage',
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: new GraphQLError('Kernel stock cannot go below zero.'),
      },
      positionsQuery([caramel()]),
    ]);

    await openAction('adjust-stock', user);
    await fillStock(CARAMEL, '-2', user);
    await typeInto('stock-reason', 'damage', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    expect(await screen.findByText('Kernel stock cannot go below zero.')).toBeInTheDocument();
    expect(screen.getByTestId(`position-kernel-${CARAMEL}`)).toHaveTextContent('14');
  });

  it('filters the movement history to what the admin named', async () => {
    const user = userEvent.setup();
    const issue = movementFixture({
      movementId: 'MOVE#issue-1',
      movementType: 'SCOUT_ISSUE',
      kernelPhysicalDelta: -4,
      withScoutDelta: 4,
      profileId: 'PROFILE#devon',
      reason: null,
    });
    renderPanel([
      catalogQuery,
      positionsQuery([caramel()]),
      movementsQuery([]),
      movementsQuery([issue], { ...MOVEMENT_VARIABLES, productId: CARAMEL }),
      movementsQuery([issue], { ...MOVEMENT_VARIABLES, productId: CARAMEL, movementType: 'SCOUT_ISSUE' }),
      movementsQuery([issue], {
        ...MOVEMENT_VARIABLES,
        productId: CARAMEL,
        movementType: 'SCOUT_ISSUE',
        profileId: 'PROFILE#devon',
      }),
      movementsQuery([issue], {
        ...MOVEMENT_VARIABLES,
        productId: CARAMEL,
        movementType: 'SCOUT_ISSUE',
        profileId: 'PROFILE#devon',
        dateRange: { startAt: '2026-02-01T00:00:00.000Z', endAt: '2026-02-09T23:59:59.000Z' },
      }),
    ]);

    expect(await screen.findByText('No movements match these filters.')).toBeInTheDocument();

    await chooseOption('movement-filter-product', 'Caramel Corn', user);
    await user.click(screen.getByTestId('movement-filter-apply'));
    expect(await screen.findByTestId('movement-row-MOVE#issue-1')).toBeInTheDocument();
    expect(screen.getByTestId('movement-count')).toHaveTextContent('1 movement');

    await chooseOption('movement-filter-type', 'Issued to Scout', user);
    await user.click(screen.getByTestId('movement-filter-apply'));
    expect(await screen.findByTestId('movement-type-MOVE#issue-1')).toHaveTextContent('Issued to Scout');

    await chooseOption('movement-filter-scout', 'Devon Scout', user);
    await user.click(screen.getByTestId('movement-filter-apply'));
    expect(await screen.findByTestId('movement-delta-MOVE#issue-1')).toHaveTextContent(
      '-4 Unit stock · +4 Stock with Scouts',
    );
    expect(screen.getByTestId('movement-row-MOVE#issue-1')).toHaveTextContent('Devon Scout');
    expect(screen.getByTestId('movement-row-MOVE#issue-1')).not.toHaveTextContent('PROFILE#devon');

    await typeInto('movement-filter-from', '2026-02-01', user);
    await typeInto('movement-filter-to', '2026-02-09', user);
    await user.click(screen.getByTestId('movement-filter-apply'));
    expect(await screen.findByTestId('movement-actor-MOVE#issue-1')).toHaveTextContent('Avery Kernel');
    expect(screen.getByTestId('movement-actor-MOVE#issue-1')).not.toHaveTextContent('ACCOUNT#avery');
  });

  it('renders non-key placeholders when Scout or actor display names cannot be resolved', async () => {
    const user = userEvent.setup();
    const unnamed = movementFixture({
      movementId: 'MOVE#unknown-names',
      profileId: 'PROFILE#blank-name',
      actorDisplayName: null,
      reason: null,
    });
    const roster = rosterQuery([
      {
        __typename: 'UnitCampaignMembership',
        unitCampaignId: UC,
        unitId: 'UNIT#pack-3149',
        campaignId: 'CAMPAIGN#blank',
        profileId: 'PROFILE#blank-name',
        scoutName: '',
        campaignName: 'Blank Fall',
        scoutCampaignCatalogId: 'CATALOG#fall',
        status: 'ACTIVE',
        joinedByAccountId: 'ACCOUNT#devon',
        joinedAt: '2026-01-10T15:00:00Z',
        removedByAccountId: null,
        removedAt: null,
        version: 1,
        guardVersion: 1,
      },
    ]);
    renderPanel(
      [catalogQuery, positionsQuery([caramel()]), movementsQuery([unnamed])],
      roster,
    );

    const row = await screen.findByTestId('movement-row-MOVE#unknown-names');
    expect(row).toHaveTextContent('Unknown Scout');
    expect(row).not.toHaveTextContent('PROFILE#blank-name');
    expect(screen.getByTestId('movement-actor-MOVE#unknown-names')).toHaveTextContent('Unknown account');
    expect(screen.getByTestId('movement-actor-MOVE#unknown-names')).not.toHaveTextContent('ACCOUNT#avery');

    await chooseOption('movement-filter-scout', 'Unknown Scout', user);
  });

  it('surfaces a roster query failure near the Scout filter', async () => {
    renderPanel(
      [catalogQuery, positionsQuery([caramel()]), movementsQuery([])],
      {
        request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } } },
        error: new GraphQLError('roster offline'),
      },
    );

    const note = await screen.findByTestId('movement-roster-error');
    expect(note).toHaveTextContent(/roster|Scout|load/i);
  });

  it('indicates roster pages still loading and disables the Scout select until names are ready', async () => {
    const firstPage = {
      request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } } },
      result: {
        data: {
          unitCampaignRoster: {
            __typename: 'UnitCampaignMembershipConnection',
            items: rosterQuery().result.data.unitCampaignRoster.items,
            pageInfo: { __typename: 'PageInfo', endCursor: 'roster-cursor-2', hasNextPage: true },
          },
        },
      },
    };
    const secondPage = {
      request: {
        query: LIST_UNIT_CAMPAIGN_ROSTER,
        variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE, cursor: 'roster-cursor-2' } },
      },
      delay: 150,
      result: {
        data: {
          unitCampaignRoster: {
            __typename: 'UnitCampaignMembershipConnection',
            items: [],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      },
    };
    renderPanel([catalogQuery, positionsQuery([caramel()]), movementsQuery([]), secondPage], firstPage);

    expect(await screen.findByTestId('connection-rest-loading')).toBeInTheDocument();
    expect(screen.getByText('Loading Scouts…')).toBeInTheDocument();
    expect(screen.getByTestId('movement-filter-scout').querySelector('input')).toBeDisabled();
    await waitFor(() => expect(screen.queryByText('Loading Scouts…')).toBeNull());
    expect(screen.queryByTestId('connection-rest-loading')).toBeNull();
  });

  it('surfaces a failed roster rest page and retries it without leaking raw IDs', async () => {
    const user = userEvent.setup();
    const firstPage = {
      request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE } } },
      result: {
        data: {
          unitCampaignRoster: {
            __typename: 'UnitCampaignMembershipConnection',
            items: rosterQuery().result.data.unitCampaignRoster.items,
            pageInfo: { __typename: 'PageInfo', endCursor: 'roster-cursor-2', hasNextPage: true },
          },
        },
      },
    };
    const page2Request = {
      query: LIST_UNIT_CAMPAIGN_ROSTER,
      variables: { unitCampaignId: UC, page: { limit: UNIT_PAGE_SIZE, cursor: 'roster-cursor-2' } },
    };
    const riverItem = {
      __typename: 'UnitCampaignMembership',
      unitCampaignId: UC,
      unitId: 'UNIT#pack-3149',
      campaignId: 'CAMPAIGN#river',
      profileId: 'PROFILE#river',
      scoutName: 'River Scout',
      campaignName: 'River Fall',
      scoutCampaignCatalogId: 'CATALOG#fall',
      status: 'ACTIVE',
      joinedByAccountId: 'ACCOUNT#devon',
      joinedAt: '2026-01-10T15:00:00Z',
      removedByAccountId: null,
      removedAt: null,
      version: 1,
      guardVersion: 1,
    };
    const failedSecondPage = { request: page2Request, error: new GraphQLError('page two offline') };
    const retriedSecondPage = {
      request: page2Request,
      result: {
        data: {
          unitCampaignRoster: {
            __typename: 'UnitCampaignMembershipConnection',
            items: [riverItem],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      },
    };
    renderPanel(
      [catalogQuery, positionsQuery([caramel()]), movementsQuery([]), failedSecondPage, retriedSecondPage],
      firstPage,
    );

    const retryButton = await screen.findByTestId('movement-roster-retry');
    expect(screen.getByText(/The rest of this list could not be loaded/)).toBeInTheDocument();
    await user.click(retryButton);

    await waitFor(() => expect(screen.queryByTestId('movement-roster-retry')).toBeNull());
    await chooseOption('movement-filter-scout', 'River Scout', user);
  });

  it('refuses a movement window it would not be answered', async () => {
    const user = userEvent.setup();
    renderPanel([catalogQuery, positionsQuery([caramel()]), movementsQuery([])]);

    await typeInto('movement-filter-from', '2026-02-09', user);
    await typeInto('movement-filter-to', '2026-02-01', user);
    await user.click(screen.getByTestId('movement-filter-apply'));

    expect(await screen.findByText('The end date must be after the start date.')).toBeInTheDocument();
  });

  it('names the reason a movement carries and the dash when it carries none', async () => {
    renderPanel([
      catalogQuery,
      positionsQuery([caramel()]),
      movementsQuery([
        movementFixture({ movementId: 'MOVE#adjust-1', movementType: 'STOCK_ADJUSTMENT', reason: 'bin miscount' }),
        movementFixture({ movementId: 'MOVE#sale-1', movementType: 'EVENT_IMMEDIATE_SALE', productId: BUTTER, kernelPhysicalDelta: -1 }),
        movementFixture({ movementId: 'MOVE#odd-1', occurredAt: 'when the snowplow came' }),
      ]),
    ]);

    expect(await screen.findByTestId('movement-reason-MOVE#adjust-1')).toHaveTextContent('bin miscount');
    expect(screen.getByTestId('movement-reason-MOVE#sale-1')).toHaveTextContent('—');
    expect(screen.getByTestId('movement-delta-MOVE#sale-1')).toHaveTextContent('-1 Unit stock');
    expect(screen.getByTestId('movement-when-MOVE#odd-1')).toHaveTextContent('when the snowplow came');
  });

  it('walks the position cursor, so the board is the whole campaign and not page one', async () => {
    renderPanel([
      catalogQuery,
      movementsQuery([]),
      positionsQuery([caramel()], { endCursor: 'position-cursor-2', hasNextPage: true }),
      {
        request: {
          query: GET_INVENTORY_POSITIONS,
          variables: {
            unitCampaignId: UC,
            productIds: [CARAMEL, BUTTER],
            page: { limit: INVENTORY_PAGE_SIZE, cursor: 'position-cursor-2' },
          },
        },
        result: {
          data: {
            inventoryPositions: {
              __typename: 'InventoryPositionConnection',
              items: [butter()],
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        },
      },
    ]);

    expect(await screen.findByTestId(`position-row-${CARAMEL}`)).toBeInTheDocument();
    expect(await screen.findByTestId(`position-row-${BUTTER}`)).toBeInTheDocument();
  });

  it('a board that failed to read is not shown as an empty one', async () => {
    renderPanel([
      catalogQuery,
      movementsQuery([]),
      { request: { query: GET_INVENTORY_POSITIONS, variables: POSITION_VARIABLES }, error: new GraphQLError('offline') },
    ]);

    expect(await screen.findByText("Could not load this campaign's stock.", undefined, { timeout: 2000 })).toBeInTheDocument();
  });

  it('has nothing to receive when the campaign has no catalog', async () => {
    renderPanel([
      { request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } }, result: { data: { unitCampaignCatalog: null } } },
      positionsQuery([]),
      movementsQuery([]),
    ]);

    expect(await screen.findByTestId('no-catalog-note')).toBeInTheDocument();
    expect(screen.getByTestId('record-receipt')).toBeDisabled();
    expect(await screen.findByTestId('position-count')).toHaveTextContent('0 products in this campaign');
  });

  it('refuses a Council on-order change of zero before anything is written', async () => {
    const user = userEvent.setup();
    renderPanel([catalogQuery, movementsQuery([]), positionsQuery([caramel(), butter()])]);

    await openAction('adjust-on-order', user);
    expect(screen.getByText(/change must be a non-zero number/i)).toBeInTheDocument();
    expect(screen.queryByText(/write a movement/i)).toBeNull();
    await fillStock(BUTTER, '0', user);
    await user.click(screen.getByTestId('form-dialog-confirm'));

    expect(await screen.findByText('Enter a change other than zero.')).toBeInTheDocument();
    expect(screen.getByTestId('form-dialog-confirm')).toBeInTheDocument();
  });

  it('names every catalog product to the position read, in chunks the read accepts', async () => {
    const wide = Array.from({ length: 16 }, (_, index) => ({
      __typename: 'CatalogProduct',
      productId: `PROD#p${index}`,
      productName: `Product ${index}`,
      description: null,
      price: 6,
      sortOrder: index,
    }));
    const firstFifteen = wide.slice(0, 15).map((product) => product.productId);
    renderPanel([
      {
        request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } },
        result: {
          data: {
            unitCampaignCatalog: {
              __typename: 'UnitCampaignCatalog',
              catalogId: 'CATALOG#wide',
              catalogName: 'Wide catalog',
              products: wide,
            },
          },
        },
      },
      movementsQuery([]),
      {
        request: {
          query: GET_INVENTORY_POSITIONS,
          variables: { unitCampaignId: UC, productIds: firstFifteen, page: { limit: INVENTORY_PAGE_SIZE } },
        },
        result: {
          data: {
            inventoryPositions: {
              __typename: 'InventoryPositionConnection',
              items: firstFifteen.map((productId) => positionFixture({ productId })),
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        },
      },
      {
        request: {
          query: GET_INVENTORY_POSITIONS,
          variables: { unitCampaignId: UC, productIds: ['PROD#p15'], page: { limit: INVENTORY_PAGE_SIZE } },
        },
        result: {
          data: {
            inventoryPositions: {
              __typename: 'InventoryPositionConnection',
              items: [positionFixture({ productId: 'PROD#p15', kernelPhysicalQty: 0, sellableKernelQty: 0, unassignedKernelQty: 0, withScoutQty: 0, totalUnitOwnedUndeliveredQty: 0, version: 0 })],
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        },
      },
    ]);

    expect(await screen.findByTestId('position-count')).toHaveTextContent('16 products in this campaign');
    expect(await screen.findByTestId('position-row-PROD#p15')).toBeInTheDocument();
  });

  it('loads only page one of movement history on mount and paginates with Load more without caching continuation pages', async () => {
    const user = userEvent.setup();
    const seenCursors: Array<string | undefined> = [];
    const pages = new Map<string | undefined, { items: unknown[]; endCursor: string | null; hasNextPage: boolean }>([
      [undefined, { items: [movementFixture({ movementId: 'MOVE#page-1', reason: 'first page' })], endCursor: 'cursor-2', hasNextPage: true }],
      ['cursor-2', { items: [movementFixture({ movementId: 'MOVE#page-2', reason: 'second page' })], endCursor: 'cursor-3', hasNextPage: true }],
      ['cursor-3', { items: [movementFixture({ movementId: 'MOVE#page-3', reason: 'third page' })], endCursor: null, hasNextPage: false }],
    ]);

    const link = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor;
      if (operation.operationName !== 'ListUnitCampaignRoster') seenCursors.push(cursor);
      const reply = pages.get(cursor)!;
      return new Observable((observer) => {
        observer.next({
          data: {
            inventoryMovements: {
              __typename: 'InventoryMovementConnection',
              items: reply.items,
              pageInfo: { __typename: 'PageInfo', endCursor: reply.endCursor, hasNextPage: reply.hasNextPage },
            },
          },
        });
        observer.complete();
      });
    });

    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    const querySpy = vi.spyOn(client, 'query');
    const cursorKeys = () => {
      const root = (client.cache.extract() as { ROOT_QUERY?: Record<string, unknown> }).ROOT_QUERY ?? {};
      return Object.keys(root).filter((key) => key.includes('cursor'));
    };

    render(
      <StrictMode>
        <ApolloProvider client={client}>
          <InventoryMovementHistory
            unitCampaignId={UC}
            products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
            refreshToken={0}
          />
        </ApolloProvider>
      </StrictMode>,
    );

    expect(await screen.findByTestId('movement-row-MOVE#page-1')).toBeInTheDocument();
    expect(screen.queryByTestId('movement-row-MOVE#page-2')).not.toBeInTheDocument();
    expect(screen.getByTestId('movement-count')).toHaveTextContent('1 movement shown (more available)');
    expect(seenCursors).toEqual([undefined]);

    await user.click(screen.getByTestId('movement-load-more'));
    expect(await screen.findByTestId('movement-row-MOVE#page-2')).toBeInTheDocument();
    expect(screen.getByTestId('movement-row-MOVE#page-1')).toBeInTheDocument();
    expect(screen.queryByText(/cursor did not advance/i)).not.toBeInTheDocument();
    expect(screen.getByTestId('movement-load-more')).toBeEnabled();
    expect(screen.getByTestId('movement-count')).toHaveTextContent('2 movements shown (more available)');
    expect(seenCursors).toEqual([undefined, 'cursor-2']);
    expect(querySpy.mock.calls[0]?.[0]?.fetchPolicy).toBe('no-cache');
    expect(JSON.stringify(client.cache.extract())).not.toContain('MOVE#page-2');
    expect(cursorKeys()).toEqual([]);

    await user.click(screen.getByTestId('movement-load-more'));
    expect(await screen.findByTestId('movement-row-MOVE#page-3')).toBeInTheDocument();
    expect(screen.getByTestId('movement-count')).toHaveTextContent('3 movements');
    expect(screen.queryByTestId('movement-load-more')).not.toBeInTheDocument();
    expect(querySpy.mock.calls[1]?.[0]?.fetchPolicy).toBe('no-cache');
    expect(JSON.stringify(client.cache.extract())).not.toContain('MOVE#page-3');
    expect(cursorKeys()).toEqual([]);
  });

  it('keeps loaded movements and lets the admin retry when Load more fails', async () => {
    const user = userEvent.setup();
    const first = movementFixture({ movementId: 'MOVE#keep-1' });
    const second = movementFixture({ movementId: 'MOVE#retry-2' });
    let cursorAttempts = 0;

    const link = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor;
      return new Observable((observer) => {
        if (!cursor) {
          observer.next({
            data: {
              inventoryMovements: {
                __typename: 'InventoryMovementConnection',
                items: [first],
                pageInfo: { __typename: 'PageInfo', endCursor: 'cursor-2', hasNextPage: true },
              },
            },
          });
          observer.complete();
          return;
        }
        cursorAttempts += 1;
        if (cursorAttempts === 1) {
          observer.next({ errors: [new GraphQLError('temporarily unavailable')] });
          observer.complete();
          return;
        }
        observer.next({
          data: {
            inventoryMovements: {
              __typename: 'InventoryMovementConnection',
              items: [second],
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        });
        observer.complete();
      });
    });

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: { query: { errorPolicy: 'all' } } as unknown as NonNullable<
        ConstructorParameters<typeof ApolloClient>[0]['defaultOptions']
      >,
    });
    render(
      <ApolloProvider client={client}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={0}
        />
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('movement-row-MOVE#keep-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('movement-load-more'));

    expect(await screen.findByText('temporarily unavailable')).toBeInTheDocument();
    expect(screen.getByTestId('movement-row-MOVE#keep-1')).toBeInTheDocument();
    expect(screen.getByTestId('movement-load-more')).toBeEnabled();

    await user.click(screen.getByTestId('movement-load-more'));
    expect(await screen.findByTestId('movement-row-MOVE#retry-2')).toBeInTheDocument();
    expect(screen.queryByTestId('movement-load-more')).not.toBeInTheDocument();
    expect(cursorAttempts).toBe(2);
  });

  it('stops pagination with an error when the server omits or repeats the continuation cursor', async () => {
    const user = userEvent.setup();
    const first = movementFixture({ movementId: 'MOVE#loop-1' });
    const second = movementFixture({ movementId: 'MOVE#loop-2' });

    const link = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor;
      return new Observable((observer) => {
        if (!cursor) {
          observer.next({
            data: {
              inventoryMovements: {
                __typename: 'InventoryMovementConnection',
                items: [first],
                pageInfo: { __typename: 'PageInfo', endCursor: 'cursor-loop', hasNextPage: true },
              },
            },
          });
        } else {
          observer.next({
            data: {
              inventoryMovements: {
                __typename: 'InventoryMovementConnection',
                items: [second],
                pageInfo: { __typename: 'PageInfo', endCursor: 'cursor-loop', hasNextPage: true },
              },
            },
          });
        }
        observer.complete();
      });
    });

    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    render(
      <ApolloProvider client={client}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={0}
        />
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('movement-row-MOVE#loop-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('movement-load-more'));

    expect(await screen.findByText(/cursor did not advance/i)).toBeInTheDocument();
    expect(screen.queryByTestId('movement-load-more')).not.toBeInTheDocument();
  });

  it('reports missing cursors on page one or continuation pages and handles empty continuation payloads', async () => {
    const user = userEvent.setup();
    const first = movementFixture({ movementId: 'MOVE#missing-1' });

    const missingFirstLink = new ApolloLink(() =>
      new Observable((observer) => {
        observer.next({
          data: {
            inventoryMovements: {
              __typename: 'InventoryMovementConnection',
              items: [first],
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: true },
            },
          },
        });
        observer.complete();
      }),
    );
    const missingFirstClient = new ApolloClient({ link: missingFirstLink, cache: new InMemoryCache() });
    const firstView = render(
      <ApolloProvider client={missingFirstClient}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={0}
        />
      </ApolloProvider>,
    );
    expect(await screen.findByText(/returned no next cursor/i)).toBeInTheDocument();
    expect(screen.queryByTestId('movement-load-more')).not.toBeInTheDocument();
    firstView.unmount();

    const missingNextLink = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor;
      return new Observable((observer) => {
        observer.next({
          data: {
            inventoryMovements: {
              __typename: 'InventoryMovementConnection',
              items: cursor ? undefined : [first],
              pageInfo: { __typename: 'PageInfo', endCursor: cursor ? null : 'cursor-2', hasNextPage: true },
            },
          },
        });
        observer.complete();
      });
    });
    const missingNextClient = new ApolloClient({ link: missingNextLink, cache: new InMemoryCache() });
    const nextView = render(
      <ApolloProvider client={missingNextClient}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={0}
        />
      </ApolloProvider>,
    );
    expect(await screen.findByTestId('movement-row-MOVE#missing-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('movement-load-more'));
    expect(await screen.findByText(/returned no next cursor/i)).toBeInTheDocument();
    expect(screen.queryByTestId('movement-load-more')).not.toBeInTheDocument();
    nextView.unmount();

    const emptyPayloadLink = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor;
      return new Observable((observer) => {
        observer.next({
          data: {
            inventoryMovements: cursor
              ? null
              : {
                  __typename: 'InventoryMovementConnection',
                  items: [first],
                  pageInfo: { __typename: 'PageInfo', endCursor: 'cursor-2', hasNextPage: true },
                },
          },
        });
        observer.complete();
      });
    });
    const emptyPayloadClient = new ApolloClient({ link: emptyPayloadLink, cache: new InMemoryCache() });
    render(
      <ApolloProvider client={emptyPayloadClient}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={0}
        />
      </ApolloProvider>,
    );
    expect(await screen.findByTestId('movement-row-MOVE#missing-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('movement-load-more'));
    expect(await screen.findByText('Could not load more movements.')).toBeInTheDocument();
    expect(screen.getByTestId('movement-load-more')).toBeEnabled();
  });

  it('resets loaded continuation pages when filters are applied or refreshed', async () => {
    const user = userEvent.setup();
    const first = movementFixture({ movementId: 'MOVE#unfiltered-1' });
    const second = movementFixture({ movementId: 'MOVE#unfiltered-2' });
    const filtered = movementFixture({ movementId: 'MOVE#filtered-1', productId: CARAMEL });

    const link = new ApolloLink((operation) => {
      const vars = operation.variables as { productId?: string; page?: { cursor?: string } };
      return new Observable((observer) => {
        if (vars.productId === CARAMEL) {
          observer.next({
            data: {
              inventoryMovements: {
                __typename: 'InventoryMovementConnection',
                items: [filtered],
                pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
              },
            },
          });
        } else if (!vars.page?.cursor) {
          observer.next({
            data: {
              inventoryMovements: {
                __typename: 'InventoryMovementConnection',
                items: [first],
                pageInfo: { __typename: 'PageInfo', endCursor: 'cursor-2', hasNextPage: true },
              },
            },
          });
        } else {
          observer.next({
            data: {
              inventoryMovements: {
                __typename: 'InventoryMovementConnection',
                items: [second],
                pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
              },
            },
          });
        }
        observer.complete();
      });
    });

    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    const { rerender } = render(
      <ApolloProvider client={client}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={0}
        />
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('movement-row-MOVE#unfiltered-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('movement-load-more'));
    expect(await screen.findByTestId('movement-row-MOVE#unfiltered-2')).toBeInTheDocument();

    // Refresh resets continuation rows back to page 1.
    rerender(
      <ApolloProvider client={client}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={1}
        />
      </ApolloProvider>,
    );
    await waitFor(() => expect(screen.queryByTestId('movement-row-MOVE#unfiltered-2')).not.toBeInTheDocument());
    expect(screen.getByTestId('movement-row-MOVE#unfiltered-1')).toBeInTheDocument();
    expect(screen.getByTestId('movement-load-more')).toBeInTheDocument();

    // Load page 2 again, then apply filter to verify reset.
    await user.click(screen.getByTestId('movement-load-more'));
    expect(await screen.findByTestId('movement-row-MOVE#unfiltered-2')).toBeInTheDocument();

    await chooseOption('movement-filter-product', 'Caramel Corn', user);
    await user.click(screen.getByTestId('movement-filter-apply'));

    expect(await screen.findByTestId('movement-row-MOVE#filtered-1')).toBeInTheDocument();
    expect(screen.queryByTestId('movement-row-MOVE#unfiltered-2')).not.toBeInTheDocument();
    expect(screen.queryByTestId('movement-load-more')).not.toBeInTheDocument();
  });

  it('never flashes stale continuation rows from a previous filter when switching back to a cached filter', async () => {
    const user = userEvent.setup();
    const first = movementFixture({ movementId: 'MOVE#cache-a-1' });
    const second = movementFixture({ movementId: 'MOVE#cache-a-2' });
    const filtered = movementFixture({ movementId: 'MOVE#cache-b-1', productId: CARAMEL });

    const link = new ApolloLink((operation) => {
      const vars = operation.variables as { productId?: string; page?: { cursor?: string } };
      const data =
        vars.productId === CARAMEL
          ? { items: [filtered], endCursor: null, hasNextPage: false }
          : vars.page?.cursor
            ? { items: [second], endCursor: null, hasNextPage: false }
            : { items: [first], endCursor: 'cursor-2', hasNextPage: true };
      return new Observable((observer) => {
        observer.next({
          data: {
            inventoryMovements: {
              __typename: 'InventoryMovementConnection',
              items: data.items,
              pageInfo: { __typename: 'PageInfo', endCursor: data.endCursor, hasNextPage: data.hasNextPage },
            },
          },
        });
        observer.complete();
      });
    });

    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    const { container } = render(
      <ApolloProvider client={client}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={0}
        />
      </ApolloProvider>,
    );

    // Prime the cache for the Caramel Corn filter, then return to unfiltered and load page 2.
    expect(await screen.findByTestId('movement-row-MOVE#cache-a-1')).toBeInTheDocument();
    await chooseOption('movement-filter-product', 'Caramel Corn', user);
    await user.click(screen.getByTestId('movement-filter-apply'));
    expect(await screen.findByTestId('movement-row-MOVE#cache-b-1')).toBeInTheDocument();

    await chooseOption('movement-filter-product', 'Every product', user);
    await user.click(screen.getByTestId('movement-filter-apply'));
    expect(await screen.findByTestId('movement-row-MOVE#cache-a-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('movement-load-more'));
    expect(await screen.findByTestId('movement-row-MOVE#cache-a-2')).toBeInTheDocument();

    // Observe every DOM commit while switching back to the cached Caramel Corn filter.
    let sawStaleAndNewTogether = false;
    const observer = new MutationObserver(() => {
      const hasNew = container.querySelector('[data-testid="movement-row-MOVE#cache-b-1"]') !== null;
      const hasStale = container.querySelector('[data-testid="movement-row-MOVE#cache-a-2"]') !== null;
      if (hasNew && hasStale) sawStaleAndNewTogether = true;
    });
    observer.observe(container, { childList: true, subtree: true });
    try {
      await chooseOption('movement-filter-product', 'Caramel Corn', user);
      await user.click(screen.getByTestId('movement-filter-apply'));
      expect(await screen.findByTestId('movement-row-MOVE#cache-b-1')).toBeInTheDocument();
    } finally {
      observer.disconnect();
    }
    expect(sawStaleAndNewTogether).toBe(false);
    expect(screen.queryByTestId('movement-row-MOVE#cache-a-2')).not.toBeInTheDocument();
  });

  it('aborts an in-flight Load more request when filters change or the component unmounts', async () => {
    const user = userEvent.setup();
    const first = movementFixture({ movementId: 'MOVE#abort-1' });
    let capturedSignal: AbortSignal | undefined;
    let resolvePage2: ((data: unknown) => void) | undefined;

    const link = new ApolloLink((operation) => {
      const cursor = (operation.variables as { page?: { cursor?: string } }).page?.cursor;
      if (!cursor) {
        return new Observable((observer) => {
          observer.next({
            data: {
              inventoryMovements: {
                __typename: 'InventoryMovementConnection',
                items: [first],
                pageInfo: { __typename: 'PageInfo', endCursor: 'cursor-2', hasNextPage: true },
              },
            },
          });
          observer.complete();
        });
      }
      capturedSignal = (operation.getContext().fetchOptions as { signal?: AbortSignal } | undefined)?.signal;
      return new Observable((observer) => {
        resolvePage2 = (data) => {
          observer.next({ data: data as Record<string, unknown> });
          observer.complete();
        };
      });
    });

    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    const { unmount } = render(
      <ApolloProvider client={client}>
        <InventoryMovementHistory
          unitCampaignId={UC}
          products={[{ productId: CARAMEL, productName: 'Caramel Corn' }]}
          refreshToken={0}
        />
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('movement-row-MOVE#abort-1')).toBeInTheDocument();
    await user.click(screen.getByTestId('movement-load-more'));
    await waitFor(() => expect(capturedSignal).toBeInstanceOf(AbortSignal));
    expect(capturedSignal?.aborted).toBe(false);

    unmount();
    expect(capturedSignal?.aborted).toBe(true);
    resolvePage2?.({
      inventoryMovements: {
        __typename: 'InventoryMovementConnection',
        items: [movementFixture({ movementId: 'MOVE#late-2' })],
        pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
      },
    });
    await Promise.resolve();
  });
});
