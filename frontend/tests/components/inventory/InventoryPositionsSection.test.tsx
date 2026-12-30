/**
 * Tests for InventoryPositionsSection (Show & Sell, slice 3).
 *
 * Covers the empty state, the compact default table (the focused columns and
 * the primary council need), the "Show all columns" toggle revealing every
 * §4.1 metric column (council-need primary/secondary labels follow the unit's
 * basis), the three ledger-write action icon buttons (exact accessible names
 * and SVG icons), and the three ledger writes —
 * RECORD_INVENTORY_RECEIPT, ADJUST_INVENTORY (reason required), and
 * ADJUST_COUNCIL_ON_ORDER — each opened through the shared position-action
 * dialog: quantity/delta validation messages, the required-reason guard,
 * reason length cap (300), cancel, mutation-error alerts inside the dialog
 * (dialog stays open, alert dismissible, cleared on resubmit/success), and
 * the onChanged refresh callback on success. Every write carries the
 * position's current version as expectedVersion and reuses one idempotency
 * key per dialog open/payload.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { InventoryPositionsSection } from '../../../src/components/inventory/InventoryPositionsSection';
import {
  RECORD_INVENTORY_RECEIPT,
  ADJUST_INVENTORY,
  ADJUST_COUNCIL_ON_ORDER,
} from '../../../src/lib/inventoryGraphql';
import { createIdempotencyKey } from '../../../src/lib/idempotency';
import type { GqlInventoryPositionFieldsFragment } from '../../../src/types';
import type { CouncilNeedBasis } from '../../../src/lib/inventoryMath';

// Controllable idempotency key mock so key reuse across retries is testable.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: vi.fn(() => 'test-idempotency-key'),
}));

const mockCreateIdempotencyKey = vi.mocked(createIdempotencyKey);

/** One inventory position; overrides replace individual fields. */
const makePosition = (
  overrides: Partial<GqlInventoryPositionFieldsFragment> = {},
): GqlInventoryPositionFieldsFragment => ({
  __typename: 'InventoryPosition',
  productId: 'prod-1',
  productName: 'Popcorn',
  kernelPhysicalQty: 10,
  soldInPossessionQty: 2,
  sellableKernelQty: 8,
  assignedOpenQty: 3,
  unassignedKernelQty: 5,
  assignmentOverageQty: 0,
  withScoutQty: 4,
  totalUnitOwnedUndeliveredQty: 12,
  councilOnOrderQty: 6,
  unfulfilledIndividualQty: 2,
  uncoveredWeOweQty: 0,
  actualCouncilDemandQty: 6,
  physicalStockCouncilNeed: 4,
  afterAssignmentsCouncilNeed: 6,
  version: 2,
  updatedAt: '2026-01-01T00:00:00.000Z',
  ...overrides,
});

/** Captured inputs for each mutation, reset between tests. */
let capturedReceiptInput: Record<string, unknown> | undefined;
let capturedAdjustInput: Record<string, unknown> | undefined;
let capturedOnOrderInput: Record<string, unknown> | undefined;

const receiptMock = (): MockedResponse => ({
  request: {
    query: RECORD_INVENTORY_RECEIPT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedReceiptInput = vars.input;
      return true;
    },
  },
  result: { data: { recordInventoryReceipt: makePosition() } },
});

const adjustMock = (): MockedResponse => ({
  request: {
    query: ADJUST_INVENTORY,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedAdjustInput = vars.input;
      return true;
    },
  },
  result: { data: { adjustInventory: makePosition() } },
});

const onOrderMock = (): MockedResponse => ({
  request: {
    query: ADJUST_COUNCIL_ON_ORDER,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedOnOrderInput = vars.input;
      return true;
    },
  },
  result: { data: { adjustCouncilOnOrder: makePosition() } },
});

const receiptErrorMock: MockedResponse = {
  request: { query: RECORD_INVENTORY_RECEIPT, variables: () => true },
  error: new Error('receipt refused'),
};

const adjustErrorMock: MockedResponse = {
  request: { query: ADJUST_INVENTORY, variables: () => true },
  error: new Error('adjustment refused'),
};

function renderSection(
  positions: GqlInventoryPositionFieldsFragment[] = [makePosition()],
  mocks: MockedResponse[] = [],
  onChanged = vi.fn(),
  councilNeedBasis: CouncilNeedBasis = 'PHYSICAL_STOCK',
) {
  return render(
    <MockedProvider mocks={mocks}>
      <InventoryPositionsSection
        unitCampaignId="uc-1"
        positions={positions}
        councilNeedBasis={councilNeedBasis}
        onChanged={onChanged}
      />
    </MockedProvider>,
  );
}

/** Opens the position-action dialog for the row's first action button. */
const openActionDialog = async (actionName: RegExp) => {
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: actionName }));
  const dialog = await screen.findByRole('dialog');
  return { user, dialog };
};

describe('InventoryPositionsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockCreateIdempotencyKey.mockReset();
    mockCreateIdempotencyKey.mockReturnValue('test-idempotency-key');
    capturedReceiptInput = undefined;
    capturedAdjustInput = undefined;
    capturedOnOrderInput = undefined;
  });

  test('shows the empty state when there are no positions', () => {
    renderSection([]);

    expect(
      screen.getByText(/No inventory positions yet\. Receipts and adjustments create them/i),
    ).toBeInTheDocument();
    // The column toggle only exists for a table to toggle columns for: with
    // no positions, the "Show all columns" switch must not render above the
    // empty-state hint.
    expect(screen.queryByRole('switch', { name: /show all columns/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  test('the default compact table shows the focused columns and the primary council need', () => {
    renderSection([makePosition()]);

    expect(screen.getByText('Popcorn')).toBeInTheDocument();
    // The focused compact columns lead; the wide §4.1 ledger stays behind the
    // "Show all columns" toggle.
    expect(screen.getByRole('columnheader', { name: /^On Hand$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Available$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Assigned$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^With Scouts$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Council Need$/ })).toBeInTheDocument();
    // Every compact numeric cell renders the position's own quantity: On Hand
    // (kernelPhysicalQty 10), Available (unassignedKernelQty 5), Assigned
    // (assignedOpenQty 3), and With Scouts (withScoutQty 4). The council-need
    // cell below carries its own "Physical Stock: 4" text, so the bare '4'
    // matches only the With Scouts cell.
    expect(screen.getByText('10')).toBeInTheDocument();
    expect(screen.getByText('5')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('4')).toBeInTheDocument();
    // PHYSICAL_STOCK basis: the physical reading is the primary highlight; the
    // secondary reading stays hidden until the toggle reveals it.
    expect(screen.getByText(/Physical Stock: 4/)).toBeInTheDocument();
    expect(screen.queryByText(/After Assignments: 6/)).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^Sold in Possession$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: /^Assignment Overage$/ })).not.toBeInTheDocument();
  });

  test('the default compact table stays narrow: Product + five focused columns + Actions', () => {
    renderSection([makePosition()]);

    // Product + On Hand + Available + Assigned + With Scouts + Council Need + Actions.
    expect(screen.getAllByRole('columnheader')).toHaveLength(7);
  });

  test('the "Show all columns" toggle reveals every §4.1 metric column', async () => {
    const user = userEvent.setup();
    renderSection([makePosition()]);

    expect(screen.getAllByRole('columnheader')).toHaveLength(7);

    await user.click(screen.getByRole('switch', { name: /show all columns/i }));

    // Product + all twelve §4.1 metric columns + Actions.
    expect(screen.getAllByRole('columnheader')).toHaveLength(14);
    expect(screen.getByRole('columnheader', { name: /^Kernel Physical$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Sold in Possession$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Sellable$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Assigned$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Unassigned$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Assignment Overage$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^With Scout$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Total Unit-Owned$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Council On Order$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Unfulfilled Demand$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Council Need \(primary\)$/ })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: /^Council Need \(secondary\)$/ })).toBeInTheDocument();
    // The detailed row shows BOTH council-need readings.
    expect(screen.getByText(/Physical Stock: 4/)).toBeInTheDocument();
    expect(screen.getByText(/After Assignments: 6/)).toBeInTheDocument();
  });

  test('the three ledger writes render as compact icon buttons with their exact accessible names', () => {
    renderSection([makePosition()]);

    const actions = [
      { name: /^record receipt$/i, ariaLabel: 'Record Receipt' },
      { name: /^adjust stock$/i, ariaLabel: 'Adjust Stock' },
      { name: /^adjust on order$/i, ariaLabel: 'Adjust On Order' },
    ];
    for (const { name, ariaLabel } of actions) {
      const button = screen.getByRole('button', { name });
      expect(button).toHaveAttribute('aria-label', ariaLabel);
      expect(button.querySelector('svg')).toBeInTheDocument();
    }
  });

  test('pins the Product column to the left so identity survives horizontal scroll', () => {
    renderSection([makePosition()]);

    // The Product header and every body Product cell are sticky at left: 0 with
    // an opaque paper background and a z-index that keeps the scrolling metric
    // cells from showing through or sliding over the row identity.
    const productHeader = screen.getByRole('columnheader', { name: /^Product$/ });
    const productCell = screen.getByText('Popcorn').closest('td') as HTMLElement;

    expect(productHeader).toHaveStyle({ position: 'sticky', left: '0px' });
    expect(productCell).toHaveStyle({ position: 'sticky', left: '0px' });
    // Header sits one layer above the body cells; both above the static metric cells.
    expect(productHeader).toHaveStyle({ zIndex: '3', backgroundColor: '#ffffff' });
    expect(productCell).toHaveStyle({ zIndex: '2', backgroundColor: '#ffffff' });
  });

  test('preserves the wide ledger behind the toggle: the nowrap action icons remain in both modes', async () => {
    const user = userEvent.setup();
    renderSection([makePosition()]);

    // The three ledger writes stay on one line (nowrap) as icon buttons in the
    // compact default...
    expect(screen.getByRole('button', { name: /^record receipt$/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^adjust stock$/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^adjust on order$/i })).toBeInTheDocument();

    // ...and in the detailed mode the TableContainer's horizontal scroll is
    // still what reveals the metrics — the sticky Product column is the fix
    // for identity, not a reason to crush it.
    await user.click(screen.getByRole('switch', { name: /show all columns/i }));
    expect(screen.getAllByRole('columnheader')).toHaveLength(14);
    expect(screen.getByRole('button', { name: /^record receipt$/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^adjust stock$/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^adjust on order$/i })).toBeInTheDocument();
  });

  test('the AFTER_ASSIGNMENTS basis makes the other reading primary', () => {
    renderSection([makePosition()], [], vi.fn(), 'AFTER_ASSIGNMENTS');

    // Compact mode shows the primary reading only: with the basis flipped, the
    // After Assignments reading is primary and the physical reading hides.
    expect(screen.getByText(/After Assignments: 6/)).toBeInTheDocument();
    expect(screen.queryByText(/Physical Stock: 4/)).not.toBeInTheDocument();
  });

  test('records a receipt with a reason and refreshes the snapshot', async () => {
    const onChanged = vi.fn();
    renderSection([makePosition()], [receiptMock()], onChanged);

    const { user, dialog } = await openActionDialog(/^record receipt$/i);
    await user.type(within(dialog).getByLabelText(/^Quantity/), '5');
    await user.type(within(dialog).getByLabelText(/^Reason/), 'camp delivery');
    await user.click(within(dialog).getByRole('button', { name: /^record receipt$/i }));

    await waitFor(() => {
      expect(capturedReceiptInput).toBeDefined();
    });
    expect(capturedReceiptInput).toMatchObject({
      unitCampaignId: 'uc-1',
      productId: 'prod-1',
      quantity: 5,
      reason: 'camp delivery',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  test('records a receipt without a reason', async () => {
    renderSection([makePosition()], [receiptMock()]);

    const { user, dialog } = await openActionDialog(/^record receipt$/i);
    await user.type(within(dialog).getByLabelText(/^Quantity/), '3');
    await user.click(within(dialog).getByRole('button', { name: /^record receipt$/i }));

    await waitFor(() => {
      expect(capturedReceiptInput).toBeDefined();
    });
    expect(capturedReceiptInput).toMatchObject({
      unitCampaignId: 'uc-1',
      productId: 'prod-1',
      quantity: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    expect(capturedReceiptInput?.reason).toBeUndefined();
  });

  test('rejects a non-positive or malformed receipt quantity, then accepts a valid one', async () => {
    renderSection([makePosition()], [receiptMock()]);

    const { user, dialog } = await openActionDialog(/^record receipt$/i);

    await user.type(within(dialog).getByLabelText(/^Quantity/), 'abc');
    await user.click(within(dialog).getByRole('button', { name: /^record receipt$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a positive whole-number quantity.')).toBeInTheDocument();
    });
    expect(capturedReceiptInput).toBeUndefined();

    await user.clear(within(dialog).getByLabelText(/^Quantity/));
    await user.type(within(dialog).getByLabelText(/^Quantity/), '0');
    await user.click(within(dialog).getByRole('button', { name: /^record receipt$/i }));
    await waitFor(() => {
      expect(capturedReceiptInput).toBeUndefined();
    });

    await user.clear(within(dialog).getByLabelText(/^Quantity/));
    await user.type(within(dialog).getByLabelText(/^Quantity/), '7');
    await user.click(within(dialog).getByRole('button', { name: /^record receipt$/i }));
    await waitFor(() => {
      expect(capturedReceiptInput).toMatchObject({ quantity: 7 });
    });
  });

  test('dismisses the receipt form error and cancels without writing', async () => {
    const user = userEvent.setup();
    renderSection([makePosition()], [receiptMock()]);

    await user.click(screen.getByRole('button', { name: /^record receipt$/i }));
    const dialog = await screen.findByRole('dialog');

    await user.click(within(dialog).getByRole('button', { name: /^record receipt$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a positive whole-number quantity.')).toBeInTheDocument();
    });

    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('Enter a positive whole-number quantity.')).not.toBeInTheDocument();
    });
    // The dialog itself stays open.
    expect(screen.getByRole('heading', { name: 'Record Receipt' })).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: /^cancel$/i }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedReceiptInput).toBeUndefined();
  });

  test('surfaces a receipt mutation error inside the dialog, keeps it open, and dismisses the alert', async () => {
    const onChanged = vi.fn();
    renderSection([makePosition()], [receiptErrorMock], onChanged);

    const { user, dialog } = await openActionDialog(/^record receipt$/i);
    await user.type(within(dialog).getByLabelText(/^Quantity/), '5');
    await user.click(within(dialog).getByRole('button', { name: /^record receipt$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('receipt refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Record Receipt' })).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();

    // The alert renders inside the dialog (not aria-hidden behind the backdrop).
    const alert = within(dialog).getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('receipt refused')).not.toBeInTheDocument();
    });
  });

  test('adjusts stock with a required reason and the position version', async () => {
    const onChanged = vi.fn();
    renderSection([makePosition({ version: 7 })], [adjustMock()], onChanged);

    const { user, dialog } = await openActionDialog(/^adjust stock$/i);
    await user.type(within(dialog).getByLabelText(/^Delta/), '+3');
    await user.type(within(dialog).getByLabelText(/^Reason/), 'count fix');
    await user.click(within(dialog).getByRole('button', { name: /^adjust stock$/i }));

    await waitFor(() => {
      expect(capturedAdjustInput).toBeDefined();
    });
    expect(capturedAdjustInput).toMatchObject({
      unitCampaignId: 'uc-1',
      productId: 'prod-1',
      quantityDelta: 3,
      reason: 'count fix',
      expectedVersion: 7,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalled();
    });
  });

  test('requires a reason for a stock adjustment', async () => {
    renderSection([makePosition()], [adjustMock()]);

    const { user, dialog } = await openActionDialog(/^adjust stock$/i);
    await user.type(within(dialog).getByLabelText(/^Delta/), '+3');
    await user.click(within(dialog).getByRole('button', { name: /^adjust stock$/i }));

    await waitFor(() => {
      expect(screen.getByText('A reason is required for this adjustment.')).toBeInTheDocument();
    });
    expect(capturedAdjustInput).toBeUndefined();

    await user.type(within(dialog).getByLabelText(/^Reason/), 'count fix');
    await user.click(within(dialog).getByRole('button', { name: /^adjust stock$/i }));
    await waitFor(() => {
      expect(capturedAdjustInput).toMatchObject({ quantityDelta: 3, reason: 'count fix' });
    });
  });

  test('rejects a zero or malformed delta, then accepts a negative one', async () => {
    renderSection([makePosition()], [onOrderMock()]);

    const { user, dialog } = await openActionDialog(/^adjust on order$/i);

    await user.type(within(dialog).getByLabelText(/^Delta/), '0');
    await user.click(within(dialog).getByRole('button', { name: /^adjust on order$/i }));
    await waitFor(() => {
      expect(
        screen.getByText('Enter a non-zero whole-number delta; use + or - to sign it.'),
      ).toBeInTheDocument();
    });

    await user.clear(within(dialog).getByLabelText(/^Delta/));
    await user.type(within(dialog).getByLabelText(/^Delta/), 'oops');
    await user.click(within(dialog).getByRole('button', { name: /^adjust on order$/i }));
    await waitFor(() => {
      expect(capturedOnOrderInput).toBeUndefined();
    });

    await user.clear(within(dialog).getByLabelText(/^Delta/));
    await user.type(within(dialog).getByLabelText(/^Delta/), '-2');
    await user.click(within(dialog).getByRole('button', { name: /^adjust on order$/i }));
    await waitFor(() => {
      expect(capturedOnOrderInput).toMatchObject({ quantityDelta: -2 });
    });
  });

  test('adjusts council on order with an optional reason', async () => {
    renderSection([makePosition({ version: 4 })], [onOrderMock()]);

    const { user, dialog } = await openActionDialog(/^adjust on order$/i);
    await user.type(within(dialog).getByLabelText(/^Delta/), '-2');
    await user.type(within(dialog).getByLabelText(/^Reason/), 'council correction');
    await user.click(within(dialog).getByRole('button', { name: /^adjust on order$/i }));

    await waitFor(() => {
      expect(capturedOnOrderInput).toBeDefined();
    });
    expect(capturedOnOrderInput).toMatchObject({
      unitCampaignId: 'uc-1',
      productId: 'prod-1',
      quantityDelta: -2,
      reason: 'council correction',
      expectedVersion: 4,
      idempotencyKey: 'test-idempotency-key',
    });
  });

  test('surfaces an adjustment mutation error and keeps the dialog open', async () => {
    const onChanged = vi.fn();
    renderSection([makePosition()], [adjustErrorMock], onChanged);

    const { user, dialog } = await openActionDialog(/^adjust stock$/i);
    await user.type(within(dialog).getByLabelText(/^Delta/), '+1');
    await user.type(within(dialog).getByLabelText(/^Reason/), 'count fix');
    await user.click(within(dialog).getByRole('button', { name: /^adjust stock$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('adjustment refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Adjust Stock' })).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });

  test('rejects a reason longer than 300 characters and accepts exactly 300', async () => {
    renderSection([makePosition()], [adjustMock()]);

    const { user, dialog } = await openActionDialog(/^adjust stock$/i);
    await user.type(within(dialog).getByLabelText(/^Delta/), '+1');
    fireEvent.change(within(dialog).getByLabelText(/^Reason/), {
      target: { value: 'x'.repeat(301) },
    });
    await user.click(within(dialog).getByRole('button', { name: /^adjust stock$/i }));

    await screen.findByText('Reason must be at most 300 characters.');
    expect(capturedAdjustInput).toBeUndefined();

    fireEvent.change(within(dialog).getByLabelText(/^Reason/), {
      target: { value: 'y'.repeat(300) },
    });
    await user.click(within(dialog).getByRole('button', { name: /^adjust stock$/i }));

    await waitFor(() => {
      expect(capturedAdjustInput).toMatchObject({ reason: 'y'.repeat(300) });
    });
  });

  test('reads the fresh position.version from the positions prop on submit', async () => {
    const renderTree = (version: number) => (
      <MockedProvider mocks={[adjustMock()]}>
        <InventoryPositionsSection
          unitCampaignId="uc-1"
          positions={[makePosition({ version })]}
          councilNeedBasis="PHYSICAL_STOCK"
          onChanged={vi.fn()}
        />
      </MockedProvider>
    );
    const view = render(renderTree(2));
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: /^adjust stock$/i }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText(/^Delta/), '+2');
    await user.type(within(dialog).getByLabelText(/^Reason/), 'restock check');

    // The parent snapshot refreshes while the dialog is still open.
    view.rerender(renderTree(9));
    await user.click(within(dialog).getByRole('button', { name: /^adjust stock$/i }));

    await waitFor(() => {
      expect(capturedAdjustInput).toMatchObject({ expectedVersion: 9 });
    });
  });

  test('reuses one idempotency key for an unchanged retry, clears error on resubmit, and rotates on new dialog open', async () => {
    mockCreateIdempotencyKey
      .mockReturnValueOnce('key-open-1')
      .mockReturnValueOnce('key-open-2');
    const inputs: Record<string, unknown>[] = [];
    const captureMock = (error?: Error, delay?: number): MockedResponse => ({
      ...(delay !== undefined ? { delay } : {}),
      request: {
        query: RECORD_INVENTORY_RECEIPT,
        variables: (vars: { input: Record<string, unknown> }) => {
          inputs.push(vars.input);
          return true;
        },
      },
      ...(error !== undefined
        ? { error }
        : { result: { data: { recordInventoryReceipt: makePosition() } } }),
    });
    renderSection([makePosition()], [
      captureMock(new Error('occ conflict')),
      captureMock(new Error('occ conflict'), 300),
      captureMock(),
    ]);

    const { user, dialog } = await openActionDialog(/^record receipt$/i);
    await user.type(within(dialog).getByLabelText(/^Quantity/), '5');
    const submitButton = within(dialog).getByRole('button', { name: /^record receipt$/i });

    await user.click(submitButton);
    await waitFor(() => expect(screen.getByText('occ conflict')).toBeInTheDocument());
    expect(inputs).toHaveLength(1);

    // Retry the identical payload: clears the old alert immediately, then reuses the key.
    await user.click(submitButton);
    expect(screen.queryByText('occ conflict')).toBeNull();
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(inputs[0]?.idempotencyKey).toBe('key-open-1');
    expect(inputs[1]?.idempotencyKey).toBe('key-open-1');
    await waitFor(() => expect(screen.getByText('occ conflict')).toBeInTheDocument());

    // Close and reopen the dialog for the same payload: a new dialog open gets a fresh key.
    await user.click(within(dialog).getByRole('button', { name: /^cancel$/i }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const reopened = await openActionDialog(/^record receipt$/i);
    await user.type(within(reopened.dialog).getByLabelText(/^Quantity/), '5');
    await user.click(within(reopened.dialog).getByRole('button', { name: /^record receipt$/i }));

    await waitFor(() => expect(inputs).toHaveLength(3));
    expect(inputs[2]?.idempotencyKey).toBe('key-open-2');
  });
});
