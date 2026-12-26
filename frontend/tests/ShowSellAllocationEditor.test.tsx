
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { ApolloClient, ApolloLink, InMemoryCache } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { AllocationEditor } from '../src/components/showSell/AllocationEditor';
import {
  ASSIGN_SHOW_AND_SELL_INVENTORY,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
} from '../src/lib/graphql';
import { SHOW_AND_SELL_PAGE_SIZE } from '../src/lib/showSell';
import { clearAndType } from './helpers/unitUi';
import type {
  GqlShowAndSellAdminFieldsFragment,
  GqlShowAndSellAllocationFieldsFragment,
} from '../src/types/graphql-generated';

const UC = 'UNITCAMP#pack-3149-fall';
const SSE = 'SSE#library';
const CARAMEL = 'PROD#caramel';
const BUTTER = 'PROD#butter';
const RETIRED = 'PROD#retired';

const ALLOC_VARIABLES = {
  unitCampaignId: UC,
  productId: undefined,
  showAndSellId: undefined,
  status: undefined,
  page: { limit: SHOW_AND_SELL_PAGE_SIZE },
};

let keySequence = 0;

beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

function productFixture(index: number) {
  const productId = index === 1 ? CARAMEL : `PROD#p${index}`;
  return {
    __typename: 'CatalogProduct',
    productId,
    productName: index === 1 ? 'Caramel Corn' : `Kernel ${index}`,
    description: null,
    price: 6,
    sortOrder: index,
  };
}

function catalogQuery(products: unknown[] = [{ __typename: 'CatalogProduct', productId: CARAMEL, productName: 'Caramel Corn', description: null, price: 6, sortOrder: 1 }, { __typename: 'CatalogProduct', productId: BUTTER, productName: 'Butter Popcorn', description: null, price: 6, sortOrder: 2 }]) {
  return {
    request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } },
    result: {
      data: {
        unitCampaignCatalog: { __typename: 'UnitCampaignCatalog', catalogId: 'CATALOG#popcorn-2026', catalogName: 'Popcorn 2026', products },
      },
    },
  };
}

function allocFixture(
  productId: string,
  showAndSellId: string,
  allocatedQty: number,
  overrides: Partial<GqlShowAndSellAllocationFieldsFragment> = {},
): GqlShowAndSellAllocationFieldsFragment {
  return {
    __typename: 'ShowAndSellAllocation',
    unitCampaignId: UC,
    productId,
    showAndSellId,
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T18:30:00.000Z',
    status: 'OPEN',
    allocatedQty,
    soldQty: 0,
    releasedQty: 0,
    remainingQty: allocatedQty,
    version: 2,
    createdAt: '2026-03-21T15:00:00.000Z',
    updatedAt: '2026-03-21T15:00:00.000Z',
    ...overrides,
  };
}

function allocationsQuery(items: unknown[], endCursor: string | null = null, hasNextPage = false) {
  return {
    request: { query: LIST_EVENT_INVENTORY_ALLOCATIONS, variables: ALLOC_VARIABLES },
    result: {
      data: {
        eventInventoryAllocations: {
          __typename: 'EventInventoryAllocationConnection',
          items,
          pageInfo: { __typename: 'PageInfo', endCursor, hasNextPage },
        },
      },
    },
  };
}

const CAMPAIGN_ROWS = [
  allocFixture(CARAMEL, SSE, 4, { soldQty: 1, remainingQty: 3 }),
  allocFixture(CARAMEL, 'SSE#grove', 2),
  allocFixture(BUTTER, 'SSE#grove', 5),
  allocFixture(CARAMEL, 'SSE#old', 7, { status: 'RELEASED', releasedQty: 7, remainingQty: 0 }),
];

function eventFixture(overrides: Partial<GqlShowAndSellAdminFieldsFragment> = {}): GqlShowAndSellAdminFieldsFragment {
  return {
    __typename: 'ShowAndSellAdmin',
    showAndSellId: SSE,
    unitId: 'UNIT#pack-3149',
    unitCampaignId: UC,
    locationName: 'Library on Main',
    address: null,
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T18:30:00.000Z',
    status: 'SCHEDULED',
    splitMethod: 'TIME_WORKED',
    weOweEnabled: false,
    productIds: [CARAMEL, RETIRED],
    allocations: [
      allocFixture(CARAMEL, SSE, 4, { soldQty: 1, remainingQty: 3 }),
      allocFixture(BUTTER, SSE, 2, { status: 'RELEASED', soldQty: 2, remainingQty: 0 }),
    ],
    slots: [],
    version: 7,
    createdAt: '2026-03-21T15:00:00.000Z',
    updatedAt: '2026-03-21T15:00:00.000Z',
    createdByAccountId: 'ACCOUNT#casey',
    updatedByAccountId: 'ACCOUNT#casey',
    cancelledByAccountId: null,
    cancelledAt: null,
    cancellationReason: null,
    ...overrides,
  };
}

function renderEditor(mocks: unknown[], event = eventFixture()) {
  const onChanged = vi.fn(async () => undefined);
  render(
    <MockedProvider mocks={mocks as never}>
      <AllocationEditor event={event} onChanged={onChanged} />
    </MockedProvider>,
  );
  return onChanged;
}

function assignMock(items: unknown[], warnings?: unknown[], keyIndex = 1, expectedVersion = 7) {
  return {
    request: {
      query: ASSIGN_SHOW_AND_SELL_INVENTORY,
      variables: {
        input: {
          showAndSellId: SSE,
          items,
          version: { expectedVersion },
          idempotency: { idempotencyKey: `test-idem-${keyIndex}` },
        },
      },
    },
    result: {
      data: {
        assignShowAndSellInventory: {
          __typename: 'AssignShowAndSellInventoryPayload',
          allocations: items.map((item) => {
            const row = item as { productId: string; quantity: number };
            return allocFixture(row.productId, SSE, row.quantity);
          }),
          inventoryPositions: [],
          ...(warnings === undefined ? {} : { warnings }),
        },
      },
    },
  };
}

function renderEditorRecording(mocks: unknown[], record: (variables: Record<string, unknown>) => void, event = eventFixture()) {
  const onChanged = vi.fn(async () => undefined);
  const recording = new ApolloLink((operation, forward) => {
    if (operation.operationName === 'AssignShowAndSellInventory') record(operation.variables as Record<string, unknown>);
    return forward(operation);
  });
  const client = new ApolloClient({ link: recording.concat(new MockLink(mocks as never)), cache: new InMemoryCache() });
  const view = (ev: GqlShowAndSellAdminFieldsFragment) => (
    <ApolloProvider client={client}>
      <AllocationEditor event={ev} onChanged={onChanged} />
    </ApolloProvider>
  );
  const rendered = render(view(event));
  return { onChanged, rerenderEvent: (ev: GqlShowAndSellAdminFieldsFragment) => rendered.rerender(view(ev)) };
}

describe('AllocationEditor', () => {
  it('ALLOC-01: each row carries the four numbers — what this event holds, sold, still unsold, and assigned across the campaign', async () => {
    renderEditor([catalogQuery(), allocationsQuery(CAMPAIGN_ROWS)]);

    const target = await screen.findByTestId(`allocation-target-${CARAMEL}`);
    expect(target).toHaveValue('4');
    expect(screen.getByTestId(`allocation-sold-${CARAMEL}`)).toHaveTextContent('1');
    expect(screen.getByTestId(`allocation-remaining-${CARAMEL}`)).toHaveTextContent('3');
    expect(screen.getByTestId(`allocation-assigned-${CARAMEL}`)).toHaveTextContent('5');

    expect(screen.getByTestId(`allocation-target-${BUTTER}`)).toHaveValue('');
    expect(screen.getByTestId(`allocation-sold-${BUTTER}`)).toHaveTextContent('0');
    expect(screen.getByTestId(`allocation-remaining-${BUTTER}`)).toHaveTextContent('0');
    expect(screen.getByTestId(`allocation-assigned-${BUTTER}`)).toHaveTextContent('5');

    expect(screen.getByTestId(`allocation-name-${RETIRED}`)).toHaveTextContent(RETIRED);

    expect(screen.getByTestId('allocation-event-version')).toHaveTextContent(
      'Physical stock does not move: this reserves stock for the event.',
    );
    expect(screen.getByTestId('allocation-event-version').textContent).not.toMatch(/version/i);
  });

  it('ALLOC-01: a target of zero for a product the event holds is sent as a zero row', async () => {
    const user = userEvent.setup();
    const onChanged = renderEditor([
      catalogQuery(),
      allocationsQuery(CAMPAIGN_ROWS),
      assignMock([{ productId: CARAMEL, quantity: 0 }]),
    ]);

    await clearAndType(`allocation-target-${CARAMEL}`, '0', user);
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(screen.queryByText('Saved, with a warning')).not.toBeInTheDocument();
  });

  it('ALLOC-01: a product never typed, or typed exactly as it already holds, is left out of the batch', async () => {
    const user = userEvent.setup();
    const onChanged = renderEditor([
      catalogQuery(),
      allocationsQuery(CAMPAIGN_ROWS),
      assignMock([{ productId: BUTTER, quantity: 2 }]),
    ]);

    expect(await screen.findByTestId('save-allocations')).toBeDisabled();

    await clearAndType(`allocation-target-${BUTTER}`, '2', user);
    await clearAndType(`allocation-target-${CARAMEL}`, '4', user);
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it('ALLOC-03/ALLOC-04 (SS-SM-05 step 2): the server’s overage sentence is rendered as written, and nothing was clamped', async () => {
    const user = userEvent.setup();
    const caramelWarning = {
      __typename: 'AllocationWarning',
      code: 'ASSIGNMENT_OVERAGE',
      productId: CARAMEL,
      currentStockQty: 4,
      assignedQty: 6,
      overageQty: 2,
      message: 'Only 4 Caramel Corn are in stock right now; 6 are assigned across this campaign’s events, an overage of 2.',
    };
    const butterWarning = {
      __typename: 'AllocationWarning',
      code: 'ASSIGNMENT_OVERAGE',
      productId: BUTTER,
      currentStockQty: 5,
      assignedQty: 8,
      overageQty: 3,
      message: null,
    };
    const onChanged = renderEditor([
      catalogQuery(),
      allocationsQuery(CAMPAIGN_ROWS),
      assignMock([{ productId: CARAMEL, quantity: 6 }], [caramelWarning, butterWarning]),
    ]);

    await clearAndType(`allocation-target-${CARAMEL}`, '6', user);
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));

    await waitFor(() => expect(screen.getByTestId('overage-warnings')).toBeInTheDocument());
    expect(screen.getByText('Saved, with a warning')).toBeInTheDocument();
    expect(screen.getByTestId('overage-warnings').textContent).toMatch(/promise more than it holds for 2 products/);
    expect(screen.getByTestId('overage-warnings').textContent).toContain('Your changes were saved as entered');
    expect(screen.getByTestId('overage-warnings').textContent).not.toMatch(/clamped|write/i);
    expect(screen.getByTestId(`overage-sentence-${CARAMEL}`)).toHaveTextContent(
      'Only 4 Caramel Corn are in stock right now; 6 are assigned across this campaign’s events, an overage of 2.',
    );
    expect(screen.getByTestId(`overage-sentence-${BUTTER}`)).toHaveTextContent(
      '8 assigned against 5 in stock — 3 more than the campaign holds.',
    );
    expect(screen.getByRole('button', { name: `Why this product is over-assigned: ${CARAMEL}` })).toBeInTheDocument();
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it('SS-SM-05 step 3: the overage help opens by keyboard and by touch hold, and its sentence is readable without hover', async () => {
    const caramelWarning = {
      __typename: 'AllocationWarning',
      code: 'ASSIGNMENT_OVERAGE',
      productId: CARAMEL,
      currentStockQty: 4,
      assignedQty: 6,
      overageQty: 2,
      message: 'Only 4 Caramel Corn are in stock right now; 6 are assigned across this campaign’s events, an overage of 2.',
    };
    const user = userEvent.setup();
    renderEditor([
      catalogQuery(),
      allocationsQuery(CAMPAIGN_ROWS),
      assignMock([{ productId: CARAMEL, quantity: 6 }], [caramelWarning]),
    ]);

    await clearAndType(`allocation-target-${CARAMEL}`, '6', user);
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));

    const sentence = await screen.findByTestId(`overage-sentence-${CARAMEL}`);
    expect(sentence).toBeVisible();
    expect(sentence.textContent).toContain('Caramel Corn');
    expect(sentence.textContent).toContain('4 Caramel Corn');
    expect(screen.getAllByText(sentence.textContent ?? '')).toHaveLength(1);

    const help = screen.getByTestId(`overage-help-${CARAMEL}`);
    let tabs = 0;
    while (document.activeElement !== help && tabs < 40) {
      await user.tab();
      tabs += 1;
    }
    expect(document.activeElement).toBe(help);
    expect(help).toHaveAccessibleName(`Why this product is over-assigned: ${CARAMEL}`);

    await user.keyboard('{Enter}');
    const tooltip = await screen.findByRole('tooltip');
    expect(tooltip.textContent).toContain('4 Caramel Corn');
    const describedBy = help.getAttribute('aria-describedby');
    expect(describedBy).toBeTruthy();
    expect(document.getElementById(describedBy as string)).toHaveTextContent(
      'Only 4 Caramel Corn are in stock right now',
    );

    await user.tab();
    await waitFor(() => expect(screen.queryByRole('tooltip')).not.toBeInTheDocument());
    expect(screen.getByTestId(`overage-sentence-${CARAMEL}`)).toBeVisible();

    fireEvent.touchStart(help);
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
    expect(screen.getByTestId(`overage-sentence-${CARAMEL}`)).toBeVisible();

    await waitFor(
      () => {
        const touched = screen.getByRole('tooltip');
        expect(touched.textContent).toContain('Only 4 Caramel Corn are in stock right now');
        expect(touched.textContent).toContain('overage of 2');
      },
      { timeout: 2000 },
    );
    expect(document.getElementById(help.getAttribute('aria-describedby') as string)).toHaveTextContent(
      'overage of 2',
    );

    fireEvent.touchEnd(help);
    expect(screen.getByRole('tooltip')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('tooltip')).not.toBeInTheDocument(), { timeout: 3000 });
    expect(screen.getByTestId(`overage-sentence-${CARAMEL}`)).toBeVisible();
  });

  it('§3.2.4: 16 products past the page size are all fetched before the totals are shown', async () => {
    const firstPage = [
      allocFixture(CARAMEL, SSE, 4),
      ...Array.from({ length: 14 }, (_, index) => allocFixture(`PROD#p${index + 2}`, 'SSE#grove', 1)),
    ];
    const continuation = {
      request: {
        query: LIST_EVENT_INVENTORY_ALLOCATIONS,
        variables: { ...ALLOC_VARIABLES, page: { limit: SHOW_AND_SELL_PAGE_SIZE, cursor: 'ALLOC-CURSOR-2' } },
      },
      result: {
        data: {
          eventInventoryAllocations: {
            __typename: 'EventInventoryAllocationConnection',
            items: [allocFixture('PROD#p16', 'SSE#grove', 3)],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      },
    };
    renderEditor(
      [catalogQuery(Array.from({ length: 16 }, (_, index) => productFixture(index + 1))), allocationsQuery(firstPage, 'ALLOC-CURSOR-2', true), continuation],
      eventFixture({ productIds: [CARAMEL] }),
    );

    const assigned = await screen.findByTestId('allocation-assigned-PROD#p16');
    await waitFor(() => expect(assigned).toHaveTextContent('3'));
    expect(screen.getAllByTestId(/^allocation-row-/)).toHaveLength(16);
  });

  it('ALLOC-08: a plan that is not a whole number is refused before any write exists', async () => {
    const user = userEvent.setup();
    const onChanged = renderEditor([catalogQuery(), allocationsQuery(CAMPAIGN_ROWS)]);

    await clearAndType(`allocation-target-${CARAMEL}`, 'nine', user);
    await clearAndType(`allocation-target-${BUTTER}`, '-1', user);

    expect(screen.getByTestId('allocation-note')).toHaveTextContent(
      'Enter how many units this event should hold for each product.',
    );
    expect(screen.getByTestId(`allocation-target-${CARAMEL}`)).toHaveAttribute(
      'aria-label',
      'Units this event should hold for Caramel Corn',
    );

    await user.click(await screen.findByTestId('save-allocations'));
    expect(
      await screen.findByText(
        "Enter a whole number of units for every product, or leave a product's box empty. Product PROD#caramel is not a quantity.",
      ),
    ).toBeTruthy();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it('§3.5.2: one box that is not a quantity refuses the whole batch, and the sound row is not saved either', async () => {
    const user = userEvent.setup();
    const onChanged = renderEditor([catalogQuery(), allocationsQuery(CAMPAIGN_ROWS)]);

    await clearAndType(`allocation-target-${CARAMEL}`, '9', user);
    await clearAndType(`allocation-target-${BUTTER}`, '12abc', user);

    const save = await screen.findByTestId('save-allocations');
    expect(save).toBeEnabled();
    await user.click(save);

    const refusal = await screen.findByText(/is not a quantity/);
    expect(refusal.textContent).toContain('PROD#butter');
    expect(onChanged).not.toHaveBeenCalled();
    expect(screen.getByTestId(`allocation-target-${CARAMEL}`)).toHaveValue('9');
    expect(screen.getByTestId(`allocation-target-${BUTTER}`)).toHaveValue('12abc');
  });

  it('§3.5.2: a target past the quantity the API takes is refused here, not by a failed write', async () => {
    const user = userEvent.setup();
    const onChanged = renderEditor([catalogQuery(), allocationsQuery(CAMPAIGN_ROWS)]);

    await clearAndType(`allocation-target-${CARAMEL}`, '1000001', user);
    await user.click(await screen.findByTestId('save-allocations'));

    expect((await screen.findByText(/at most 1000000/)).textContent).toContain('1000001');
    expect(onChanged).not.toHaveBeenCalled();
  });

  it('§3.5.2: after a save the assigned column is re-read, not left at the numbers the batch replaced', async () => {
    const user = userEvent.setup();
    const onChanged = renderEditor([
      catalogQuery(),
      allocationsQuery(CAMPAIGN_ROWS),
      allocationsQuery([
        allocFixture(CARAMEL, SSE, 9, { soldQty: 1, remainingQty: 8 }),
        allocFixture(CARAMEL, 'SSE#grove', 2),
        allocFixture(BUTTER, 'SSE#grove', 5),
      ]),
      assignMock([{ productId: CARAMEL, quantity: 9 }]),
    ]);

    await clearAndType(`allocation-target-${CARAMEL}`, '9', user);
    await user.click(await screen.findByTestId('save-allocations'));

    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByTestId(`allocation-assigned-${CARAMEL}`)).toHaveTextContent('10'));
  });

  it('§3.5.2: the editor is inert once the event is finalized', async () => {
    const event = eventFixture({ status: 'FINALIZED' });
    renderEditor([catalogQuery(), allocationsQuery(CAMPAIGN_ROWS)], event);

    expect(await screen.findByTestId('allocation-locked-note')).toHaveTextContent(
      'A finalized or cancelled event cannot change its allocations. Its rows stand as the history they were finalized with.',
    );
    expect(await screen.findByTestId(`allocation-target-${CARAMEL}`)).toBeDisabled();
    expect(screen.getByTestId('save-allocations')).toBeDisabled();
    expect(screen.queryByTestId('allocation-reopened-note')).not.toBeInTheDocument();
  });

  it('§3.5.2: a reopened event’s targets are a draft, and the screen says whose balances decide', async () => {
    const event = eventFixture({ status: 'REOPENED' });
    renderEditor([catalogQuery(), allocationsQuery(CAMPAIGN_ROWS)], event);

    expect(await screen.findByTestId('allocation-reopened-note')).toHaveTextContent(
      'This event is reopened: what you save here is a draft. The campaign’s stock answer belongs to re-finalization, which is what decides the real balances.',
    );
    expect(await screen.findByTestId(`allocation-target-${CARAMEL}`)).toBeEnabled();
    expect(screen.getByTestId('save-allocations')).toBeDisabled();
    expect(screen.queryByTestId('allocation-locked-note')).not.toBeInTheDocument();
  });

  it('ALLOC-08 (VER-01): a refused save names the refusal and keeps what the admin typed', async () => {
    const user = userEvent.setup();
    const onChanged = renderEditor([
      catalogQuery(),
      allocationsQuery(CAMPAIGN_ROWS),
      {
        request: {
          query: ASSIGN_SHOW_AND_SELL_INVENTORY,
          variables: {
            input: {
              showAndSellId: SSE,
              items: [{ productId: CARAMEL, quantity: 3 }],
              version: { expectedVersion: 7 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: new GraphQLError('the concurrent-stock rule refuses six assigned against four in stock for the same window', {
          extensions: { code: 'CONFLICT' },
        }),
      },
    ]);

    await clearAndType(`allocation-target-${CARAMEL}`, '3', user);
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));

    expect(
      await screen.findByText('the concurrent-stock rule refuses six assigned against four in stock for the same window'),
    ).toBeInTheDocument();
    expect(screen.getByTestId(`allocation-target-${CARAMEL}`)).toHaveValue('3');
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it('§3.5.2: an allocation read that failed is not shown as an empty one', async () => {
    renderEditor([
      catalogQuery(),
      {
        request: { query: LIST_EVENT_INVENTORY_ALLOCATIONS, variables: ALLOC_VARIABLES },
        error: new GraphQLError('Service unavailable.'),
      },
    ]);

    expect(await screen.findByText('Could not load this campaign’s allocations.')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('ARCH-4: saving again after a confirmed success mints a new idempotency key', async () => {
    const user = userEvent.setup();
    const keys: string[] = [];
    renderEditorRecording(
      [
        catalogQuery(),
        allocationsQuery(CAMPAIGN_ROWS),
        assignMock([{ productId: CARAMEL, quantity: 6 }], undefined, 1),
        allocationsQuery(CAMPAIGN_ROWS),
        assignMock([{ productId: CARAMEL, quantity: 6 }], undefined, 2),
        allocationsQuery(CAMPAIGN_ROWS),
      ],
      (variables) => {
        const input = variables.input as { idempotency: { idempotencyKey: string } };
        keys.push(input.idempotency.idempotencyKey);
      },
    );

    await clearAndType(`allocation-target-${CARAMEL}`, '6', user);
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));
    await waitFor(() => expect(keys).toHaveLength(1));
    expect(keys).toEqual(['test-idem-1']);
    expect(document.querySelectorAll('.MuiAlert-standardError')).toHaveLength(0);
    await waitFor(() => expect(screen.getByTestId(`allocation-target-${CARAMEL}`)).toBeEnabled());

    await clearAndType(`allocation-target-${CARAMEL}`, '6', user);
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));
    await waitFor(() => expect(keys).toHaveLength(2));
    expect(keys).toEqual(['test-idem-1', 'test-idem-2']);
    expect(document.querySelectorAll('.MuiAlert-standardError')).toHaveLength(0);
  });

  it('ARCH-4: saving the same items after an event version bump mints a new idempotency key', async () => {
    const user = userEvent.setup();
    const sent: Array<{ key: string; expectedVersion: number }> = [];
    const mocks = [
      catalogQuery(),
      allocationsQuery(CAMPAIGN_ROWS),
      {
        request: {
          query: ASSIGN_SHOW_AND_SELL_INVENTORY,
          variables: {
            input: {
              showAndSellId: SSE,
              items: [{ productId: CARAMEL, quantity: 6 }],
              version: { expectedVersion: 7 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: new GraphQLError('Version mismatch', {
          extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
      allocationsQuery(CAMPAIGN_ROWS),
      assignMock([{ productId: CARAMEL, quantity: 6 }], undefined, 2, 8),
      allocationsQuery(CAMPAIGN_ROWS),
    ];
    const { rerenderEvent } = renderEditorRecording(
      mocks,
      (variables) => {
        const input = variables.input as {
          idempotency: { idempotencyKey: string };
          version: { expectedVersion: number };
        };
        sent.push({ key: input.idempotency.idempotencyKey, expectedVersion: input.version.expectedVersion });
      },
      eventFixture({ version: 7 }),
    );

    await clearAndType(`allocation-target-${CARAMEL}`, '6', user);
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent).toEqual([{ key: 'test-idem-1', expectedVersion: 7 }]);
    expect(screen.queryByText(/No more mocked responses/)).not.toBeInTheDocument();
    expect(screen.getByTestId(`allocation-target-${CARAMEL}`)).toHaveValue('6');

    rerenderEvent(eventFixture({ version: 8 }));
    await waitFor(() => expect(screen.getByTestId('save-allocations')).toBeEnabled());
    await user.click(screen.getByTestId('save-allocations'));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent).toEqual([
      { key: 'test-idem-1', expectedVersion: 7 },
      { key: 'test-idem-2', expectedVersion: 8 },
    ]);
    expect(screen.queryByText(/No more mocked responses/)).not.toBeInTheDocument();
  });
});
