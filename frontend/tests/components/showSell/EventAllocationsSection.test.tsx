/**
 * Tests for EventAllocationsSection (Show & Sell, slice 3C).
 *
 * Covers the products table (product name, sellable Kernel stock, the current
 * allocation summary, and the target-quantity inputs initialized from the open
 * allocation's remaining quantity or 0), the locked-event (FINALIZED/CANCELLED)
 * disabled controls, the non-negative-integer validation (blank, decimal,
 * over-cap, and not-a-safe-integer drafts), the save flow (only the
 * changed/specified products are sent, with the event's expectedVersion and a
 * fresh idempotency key), the returned warnings, the derived over-assignment
 * warnings and their per-product merge, the accessible keyboard/touch
 * "Over-assignment help" toggle (SS-SM-05 step 3), the mutation-error alert
 * and its dismissal, and the nothing-changed validation message.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { EventAllocationsSection } from '../../../src/components/showSell/EventAllocationsSection';
import { ASSIGN_SHOW_AND_SELL_INVENTORY } from '../../../src/lib/showAndSellGraphql';
import type {
  GqlShowAndSellFieldsFragment,
  GqlEventInventoryAllocationFieldsFragment,
  GqlInventoryPositionFieldsFragment,
  GqlAllocationWarningFieldsFragment,
  GqlEventAllocationStatus,
} from '../../../src/types';
import type { EventAllocationsSectionProps } from '../../../src/components/showSell/EventAllocationsSection';

// Fixed idempotency key so the captured mutation inputs are deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

type EventRow = GqlShowAndSellFieldsFragment;
type PositionRow = GqlInventoryPositionFieldsFragment;
type AllocationRow = GqlEventInventoryAllocationFieldsFragment;

/** One inventory position (catalog product); overrides replace individual fields. */
const makePosition = (overrides: Partial<PositionRow> = {}): PositionRow => ({
  __typename: 'InventoryPosition',
  productId: 'CATALOG#prod-1',
  productName: 'Popcorn',
  kernelPhysicalQty: 20,
  soldInPossessionQty: 0,
  sellableKernelQty: 12,
  assignedOpenQty: 0,
  unassignedKernelQty: 12,
  assignmentOverageQty: 0,
  withScoutQty: 0,
  totalUnitOwnedUndeliveredQty: 20,
  councilOnOrderQty: 0,
  unfulfilledIndividualQty: 0,
  uncoveredWeOweQty: 0,
  actualCouncilDemandQty: 0,
  physicalStockCouncilNeed: 0,
  afterAssignmentsCouncilNeed: 0,
  version: 1,
  updatedAt: null,
  ...overrides,
});

/** One event allocation; overrides replace individual fields. */
const makeAllocation = (overrides: Partial<AllocationRow> = {}): AllocationRow => ({
  __typename: 'EventInventoryAllocation',
  unitCampaignId: 'uc-1',
  showAndSellId: 'ss-1',
  productId: 'CATALOG#prod-1',
  productName: 'Popcorn',
  startAt: '2026-03-01T15:00:00.000Z',
  endAt: '2026-03-01T23:00:00.000Z',
  status: 'OPEN' satisfies GqlEventAllocationStatus,
  allocatedQty: 4,
  soldQty: 2,
  releasedQty: 0,
  remainingQty: 4,
  version: 1,
  updatedAt: null,
  ...overrides,
});

/** One allocation warning returned by the assignment mutation. */
const makeWarning = (overrides: Partial<GqlAllocationWarningFieldsFragment> = {}): GqlAllocationWarningFieldsFragment => ({
  __typename: 'AllocationWarning',
  code: 'OVER_ASSIGNED',
  productId: 'CATALOG#prod-2',
  productName: 'Tacos',
  sellableKernelQty: 5,
  totalAssignedQty: 8,
  overageQty: 3,
  message: 'Assignment exceeds sellable stock.',
  ...overrides,
});

/** One Show & Sell event; overrides replace individual fields. */
const makeEvent = (overrides: Partial<EventRow> = {}): EventRow => ({
  __typename: 'ShowAndSell',
  showAndSellId: 'ss-1',
  unitId: 'unit-1',
  unitCampaignId: 'uc-1',
  locationName: 'Community Center',
  address: null,
  startAt: '2026-03-01T15:00:00.000Z',
  endAt: '2026-03-01T23:00:00.000Z',
  status: 'SCHEDULED',
  effectiveStatus: 'SCHEDULED',
  splitMethod: 'EQUAL',
  weOweEnabled: false,
  productIds: ['CATALOG#prod-1', 'CATALOG#prod-2', 'CATALOG#prod-3'],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 3,
  createdAt: '2026-02-01T00:00:00.000Z',
  updatedAt: '2026-02-02T00:00:00.000Z',
  slots: [],
  ...overrides,
});

/** The default fixture: three products, one OPEN allocation, one RELEASED allocation. */
const DEFAULT_POSITIONS: PositionRow[] = [
  makePosition(),
  makePosition({ productId: 'CATALOG#prod-2', productName: 'Tacos', sellableKernelQty: 5 }),
  makePosition({ productId: 'CATALOG#prod-3', productName: 'Widgets', sellableKernelQty: 30 }),
];

const DEFAULT_ALLOCATIONS: AllocationRow[] = [
  makeAllocation(),
  makeAllocation({
    productId: 'CATALOG#prod-2',
    productName: 'Tacos',
    status: 'RELEASED' satisfies GqlEventAllocationStatus,
    allocatedQty: 4,
    soldQty: 3,
    releasedQty: 1,
    remainingQty: 1,
  }),
];

/** Captured mutation inputs, reset between tests. */
let capturedAssignInput: Record<string, unknown> | undefined;

/** An assignment mock that captures the input and returns the given warnings. */
const assignMock = (warnings: GqlAllocationWarningFieldsFragment[]): MockedResponse => ({
  request: {
    query: ASSIGN_SHOW_AND_SELL_INVENTORY,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedAssignInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      assignShowAndSellInventory: {
        __typename: 'AssignShowAndSellInventoryResult',
        event: makeEvent(),
        allocations: [],
        positions: [],
        warnings,
      },
    },
  },
});

const assignErrorMock: MockedResponse = {
  request: { query: ASSIGN_SHOW_AND_SELL_INVENTORY, variables: () => true },
  error: new Error('assign refused'),
};

function renderSection(mocks: MockedResponse[], overrides: Partial<EventAllocationsSectionProps> = {}) {
  const onChanged = vi.fn();
  const utils = render(
    <MockedProvider mocks={mocks}>
      <EventAllocationsSection
        event={makeEvent()}
        allocations={DEFAULT_ALLOCATIONS}
        positions={DEFAULT_POSITIONS}
        onChanged={onChanged}
        {...overrides}
      />
    </MockedProvider>,
  );
  return { ...utils, onChanged };
}

/** The target-quantity input for one product. */
const targetInput = (productName: string): HTMLElement =>
  screen.getByLabelText(new RegExp(`^Target Quantity for ${productName}$`));

/** Types a raw draft into one product's target-quantity input. */
const typeDraft = (productName: string, value: string): void => {
  fireEvent.change(targetInput(productName), { target: { value } });
};

describe('EventAllocationsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedAssignInput = undefined;
  });

  test('renders the products table with sellable stock, allocation summaries, and initialized drafts', () => {
    renderSection([]);

    expect(screen.getByRole('heading', { name: 'Show & Sell Inventory Allocations' })).toBeInTheDocument();
    expect(screen.getByText('Popcorn')).toBeInTheDocument();
    expect(screen.getByText('Tacos')).toBeInTheDocument();
    expect(screen.getByText('Widgets')).toBeInTheDocument();

    // Sellable Kernel stock per product.
    expect(screen.getByText('12')).toBeInTheDocument();
    expect(screen.getByText('5')).toBeInTheDocument();
    expect(screen.getByText('30')).toBeInTheDocument();

    // Current allocation summaries: OPEN, RELEASED, and none.
    expect(screen.getByText('4 remaining, 2 sold (OPEN)')).toBeInTheDocument();
    expect(screen.getByText('1 remaining, 3 sold (RELEASED)')).toBeInTheDocument();
    expect(screen.getByText('No allocation')).toBeInTheDocument();

    // Drafts initialize to the open allocation's remaining quantity, else 0.
    expect(targetInput('Popcorn')).toHaveValue(4);
    expect(targetInput('Tacos')).toHaveValue(0);
    expect(targetInput('Widgets')).toHaveValue(0);

    expect(screen.getByRole('button', { name: /^Save Allocations$/ })).toBeInTheDocument();
  });

  test('disables every control when the event is FINALIZED', () => {
    renderSection([], { event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }) });

    expect(targetInput('Popcorn')).toBeDisabled();
    expect(targetInput('Tacos')).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Save Allocations$/ })).toBeDisabled();
  });

  test('disables every control when the event is CANCELLED', () => {
    renderSection([], { event: makeEvent({ status: 'CANCELLED', effectiveStatus: 'CANCELLED' }) });

    expect(targetInput('Popcorn')).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Save Allocations$/ })).toBeDisabled();
  });

  test('rejects invalid target-quantity drafts with a dismissible error', async () => {
    const user = userEvent.setup();
    renderSection([]);

    // A decimal draft is not a whole number.
    typeDraft('Popcorn', '1.5');
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));
    await waitFor(() => {
      expect(
        screen.getByText('Target Quantity for Popcorn must be a whole number from 0 to 1,000,000.'),
      ).toBeInTheDocument();
    });
    expect(capturedAssignInput).toBeUndefined();

    // Dismiss the error alert.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText(/must be a whole number/)).not.toBeInTheDocument();
    });

    // Above the 1,000,000 cap.
    typeDraft('Popcorn', '1000001');
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));
    await waitFor(() => {
      expect(screen.getByText(/must be a whole number from 0 to 1,000,000/)).toBeInTheDocument();
    });

    // Not a safe integer.
    typeDraft('Popcorn', '99999999999999999999');
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));
    await waitFor(() => {
      expect(screen.getAllByText(/must be a whole number from 0 to 1,000,000/).length).toBeGreaterThanOrEqual(1);
    });

    // A blank draft (a number input sanitizes junk to "") is also invalid.
    fireEvent.change(targetInput('Popcorn'), { target: { value: 'abc' } });
    expect(targetInput('Popcorn')).toHaveValue(null);
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));
    await waitFor(() => {
      expect(screen.getByText(/Target Quantity for Popcorn must be a whole number/)).toBeInTheDocument();
    });
  });

  test('warns and sends nothing when no draft was changed', async () => {
    const user = userEvent.setup();
    renderSection([]);

    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));
    await waitFor(() => {
      expect(
        screen.getByText('Change at least one target quantity before saving allocations.'),
      ).toBeInTheDocument();
    });
    expect(capturedAssignInput).toBeUndefined();
  });

  test('saves only the changed product and displays the returned warnings', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection([assignMock([makeWarning()])]);

    typeDraft('Popcorn', '7');
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));

    await waitFor(() => {
      expect(capturedAssignInput).toBeDefined();
    });
    expect(capturedAssignInput).toMatchObject({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
      items: [{ productId: 'CATALOG#prod-1', quantity: 7 }],
    });

    // The warning the mutation returned is displayed with its numbers.
    await screen.findByText('Tacos: sellable 5, total assigned 8, overage 3');
    expect(screen.getByRole('button', { name: /^Over-assignment help$/ })).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('derives over-assignment warnings from the positions', () => {
    const positions = [
      makePosition({
        productId: 'CATALOG#prod-9',
        productName: 'Lemonade',
        sellableKernelQty: 10,
        assignedOpenQty: 12,
        assignmentOverageQty: 2,
      }),
    ];
    renderSection([], { positions });

    expect(screen.getByText('Lemonade: sellable 10, total assigned 12, overage 2')).toBeInTheDocument();
    expect(screen.getByText('Over-assignment warnings')).toBeInTheDocument();
  });

  test('merges server warnings with derived ones, one line per product', async () => {
    const user = userEvent.setup();
    // Popcorn has a derived overage; the mutation also warns about Popcorn and Tacos.
    const positions = [
      makePosition({ sellableKernelQty: 12, assignedOpenQty: 14, assignmentOverageQty: 2 }),
      makePosition({ productId: 'CATALOG#prod-2', productName: 'Tacos', sellableKernelQty: 5 }),
    ];
    renderSection([assignMock([makeWarning(), makeWarning({ productName: 'Popcorn', productId: 'CATALOG#prod-1', sellableKernelQty: 10, totalAssignedQty: 12, overageQty: 2 })])], {
      positions,
    });

    typeDraft('Popcorn', '7');
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));

    await waitFor(() => {
      expect(capturedAssignInput).toBeDefined();
    });
    expect(capturedAssignInput).toMatchObject({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
      items: [{ productId: 'CATALOG#prod-1', quantity: 7 }],
    });

    // Fresh server-returned warnings win over prop-derived rows for Popcorn;
    // Tacos joins it once the write lands.
    await waitFor(() => {
      expect(screen.getAllByText(/Popcorn: sellable/)).toHaveLength(1);
      expect(screen.getByText('Popcorn: sellable 10, total assigned 12, overage 2')).toBeInTheDocument();
      expect(screen.getByText('Tacos: sellable 5, total assigned 8, overage 3')).toBeInTheDocument();
    });
  });

  test('the over-assignment help toggle works by keyboard and click (SS-SM-05 step 3)', async () => {
    const user = userEvent.setup();
    renderSection([], {
      positions: [
        makePosition({
          productId: 'CATALOG#prod-9',
          productName: 'Lemonade',
          sellableKernelQty: 10,
          assignedOpenQty: 12,
          assignmentOverageQty: 2,
        }),
      ],
    });

    const helpButton = screen.getByRole('button', { name: /^Over-assignment help$/ });
    // Accessible toggle wiring: expanded state + the controlled region id.
    expect(helpButton).toHaveAttribute('aria-expanded', 'false');
    expect(helpButton).toHaveAttribute('aria-controls', 'allocation-warning-help');

    // Click (touch/mouse) opens the explanation region.
    await user.click(helpButton);
    expect(helpButton).toHaveAttribute('aria-expanded', 'true');
    const region = screen.getByRole('region');
    expect(region).toHaveAttribute('id', 'allocation-warning-help');
    expect(screen.getByText(/Stock is assigned in sequence/)).toBeInTheDocument();
    expect(screen.getByText(/blocked concurrently/)).toBeInTheDocument();
    expect(screen.getByText(/earlier event keeps priority/)).toBeInTheDocument();

    // Keyboard activation (Enter on the focused button) closes it again.
    await user.keyboard('{Enter}');
    expect(helpButton).toHaveAttribute('aria-expanded', 'false');
  });

  test('surfaces a dismissible mutation error', async () => {
    const user = userEvent.setup();
    renderSection([assignErrorMock]);

    typeDraft('Popcorn', '7');
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));

    await waitFor(() => {
      expect(screen.getByText('assign refused')).toBeInTheDocument();
    });

    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('assign refused')).not.toBeInTheDocument();
    });
  });

  test('picks up products added by a refetch without auto-including them', async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <MockedProvider mocks={[assignMock([])]}>
        <EventAllocationsSection
          event={makeEvent()}
          allocations={DEFAULT_ALLOCATIONS}
          positions={[makePosition()]}
          onChanged={vi.fn()}
        />
      </MockedProvider>,
    );

    expect(screen.queryByText('Tacos')).not.toBeInTheDocument();

    rerender(
      <MockedProvider mocks={[assignMock([])]}>
        <EventAllocationsSection
          event={makeEvent()}
          allocations={DEFAULT_ALLOCATIONS}
          positions={[makePosition(), makePosition({ productId: 'CATALOG#prod-2', productName: 'Tacos', sellableKernelQty: 5 })]}
          onChanged={vi.fn()}
        />
      </MockedProvider>,
    );

    // The new product renders with a 0 draft (the state has no key for it yet).
    expect(screen.getByText('Tacos')).toBeInTheDocument();
    expect(targetInput('Tacos')).toHaveValue(0);

    // Saving sends only the product the user actually changed; the untouched
    // new product falls back to its 0 draft and is not treated as specified.
    typeDraft('Popcorn', '7');
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));
    await waitFor(() => {
      expect(capturedAssignInput).toBeDefined();
    });
    expect(capturedAssignInput).toMatchObject({
      items: [{ productId: 'CATALOG#prod-1', quantity: 7 }],
    });
  });

  test('calls onChanged on mutation error, rejects > 28 items, and resets overrides on event switch', async () => {
    const user = userEvent.setup();
    const { onChanged, rerender } = renderSection([assignErrorMock]);

    typeDraft('Popcorn', '7');
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));
    await waitFor(() => {
      expect(screen.getByText('assign refused')).toBeInTheDocument();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });

    // Switching showAndSellId clears overrides and server error state.
    rerender(
      <MockedProvider mocks={[]}>
        <EventAllocationsSection
          event={makeEvent({ showAndSellId: 'ss-2' })}
          allocations={DEFAULT_ALLOCATIONS}
          positions={DEFAULT_POSITIONS}
          onChanged={onChanged}
        />
      </MockedProvider>,
    );
    expect(targetInput('Popcorn')).toHaveValue(4);
    expect(screen.queryByText('assign refused')).not.toBeInTheDocument();

    // More than 28 modified products is blocked client-side.
    const manyPositions = Array.from({ length: 29 }, (_, idx) =>
      makePosition({ productId: `CATALOG#prod-${idx + 1}`, productName: `Item ${idx + 1}` }),
    );
    rerender(
      <MockedProvider mocks={[]}>
        <EventAllocationsSection
          event={makeEvent({ showAndSellId: 'ss-3' })}
          allocations={[]}
          positions={manyPositions}
          onChanged={onChanged}
        />
      </MockedProvider>,
    );
    for (const pos of manyPositions) {
      typeDraft(pos.productName, '1');
    }
    await user.click(screen.getByRole('button', { name: /^Save Allocations$/ }));
    await waitFor(() => {
      expect(screen.getByText('Save at most 28 products at a time.')).toBeInTheDocument();
    });
  }, 45_000);
});
