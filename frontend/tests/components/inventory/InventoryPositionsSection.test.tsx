/**
 * Tests for InventoryPositionsSection (Show & Sell, slice 3).
 *
 * Covers the empty state, the §4.1 metric row (council-need primary/secondary
 * labels follow the unit's basis), and the three ledger writes —
 * RECORD_INVENTORY_RECEIPT, ADJUST_INVENTORY (reason required), and
 * ADJUST_COUNCIL_ON_ORDER — each opened through the shared position-action
 * dialog: quantity/delta validation messages, the required-reason guard,
 * cancel, mutation-error alerts (dialog stays open, alert dismissible), and
 * the onChanged refresh callback on success. Every write carries the
 * position's version as expectedVersion and a fresh idempotency key.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { InventoryPositionsSection } from '../../../src/components/inventory/InventoryPositionsSection';
import {
  RECORD_INVENTORY_RECEIPT,
  ADJUST_INVENTORY,
  ADJUST_COUNCIL_ON_ORDER,
} from '../../../src/lib/inventoryGraphql';
import type { GqlInventoryPositionFieldsFragment } from '../../../src/types';
import type { CouncilNeedBasis } from '../../../src/lib/inventoryMath';

// Fixed idempotency key so the captured mutation inputs are deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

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
    capturedReceiptInput = undefined;
    capturedAdjustInput = undefined;
    capturedOnOrderInput = undefined;
  });

  test('shows the empty state when there are no positions', () => {
    renderSection([]);

    expect(
      screen.getByText(/No inventory positions yet\. Receipts and adjustments create them/i),
    ).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  test('renders every §4.1 metric with council needs on the basis reading', () => {
    renderSection([makePosition()]);

    expect(screen.getByText('Popcorn')).toBeInTheDocument();
    expect(screen.getByText('Kernel Physical')).toBeInTheDocument();
    expect(screen.getByText('Council On Order')).toBeInTheDocument();
    // PHYSICAL_STOCK basis: the physical reading is the primary highlight.
    expect(screen.getByText(/Physical Stock: 4/)).toBeInTheDocument();
    expect(screen.getByText(/After Assignments: 6/)).toBeInTheDocument();
  });

  test('the AFTER_ASSIGNMENTS basis makes the other reading primary', () => {
    renderSection([makePosition()], [], vi.fn(), 'AFTER_ASSIGNMENTS');

    expect(screen.getByText(/After Assignments: 6/)).toBeInTheDocument();
    expect(screen.getByText(/Physical Stock: 4/)).toBeInTheDocument();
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

  test('surfaces a receipt mutation error, keeps the dialog open, and dismisses the alert', async () => {
    const onChanged = vi.fn();
    renderSection([makePosition()], [receiptErrorMock], onChanged);

    const { user, dialog } = await openActionDialog(/^record receipt$/i);
    await user.type(within(dialog).getByLabelText(/^Quantity/), '5');
    await user.click(within(dialog).getByRole('button', { name: /^record receipt$/i }));

    await waitFor(() => {
      expect(screen.getByText('receipt refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Record Receipt' })).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();

    // The dialog stays open, and MUI's modal aria-hides non-modal siblings,
    // so the section-level alert is only reachable with hidden: true.
    const alert = screen.getByRole('alert', { hidden: true });
    await user.click(within(alert).getByRole('button', { hidden: true }));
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
      expect(screen.getByText('adjustment refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Adjust Stock' })).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });
});
