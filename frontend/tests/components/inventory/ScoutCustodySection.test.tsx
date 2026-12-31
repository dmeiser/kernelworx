/**
 * Tests for ScoutCustodySection (Show & Sell, slice 3).
 *
 * Covers the empty state, the per-scout custody cards (display-name fallback,
 * per-product breakdown, grouped totals), the issue-stock dialog (the
 * multi-product batch table: available-quantity display and over-issuance
 * rejection, live unit/product summary, scout/quantity/reason validation,
 * cancel, mutation-error alert with the dialog staying open and the draft
 * preserved for a same-key retry), and the per-scout inline return form
 * (empty-batch and per-line rejection messages, a successful batch with and
 * without a reason, draft retention on mutation error, in-flight disabling).
 * Zero-balance rows are filtered out before grouping. Issue and return each
 * carry the roster member's campaign and one reused idempotency key per
 * logical submission. Errors call onChanged so OCC conflicts recover; issue
 * errors render inside the issue dialog.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { ScoutCustodySection } from '../../../src/components/inventory/ScoutCustodySection';
import {
  ISSUE_STOCK_BATCH_TO_SCOUT,
  RETURN_STOCK_FROM_SCOUT,
} from '../../../src/lib/inventoryGraphql';
import type {
  GqlScoutCustodyBalanceFieldsFragment,
  GqlInventoryPositionFieldsFragment,
} from '../../../src/types';
import type { RosterMember, ProductOption } from '../../../src/components/inventory/ScoutCustodySection';
import { createIdempotencyKey } from '../../../src/lib/idempotency';

// Controllable idempotency key mock so key reuse across retries is testable.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: vi.fn(() => 'test-idempotency-key'),
}));

const mockCreateIdempotencyKey = vi.mocked(createIdempotencyKey);

/** One scout custody balance; overrides replace individual fields. */
const makeCustody = (
  overrides: Partial<GqlScoutCustodyBalanceFieldsFragment> = {},
): GqlScoutCustodyBalanceFieldsFragment => ({
  __typename: 'ScoutCustodyBalance',
  unitCampaignId: 'uc-1',
  profileId: 'profile-1',
  sellerName: 'Alice Seller',
  campaignId: 'campaign-1',
  productId: 'prod-1',
  productName: 'Popcorn',
  withScoutQty: 5,
  version: 2,
  updatedAt: '2026-01-01T00:00:00.000Z',
  ...overrides,
});

/** One inventory position (the return mutation's result shape). */
const makePosition = (): GqlInventoryPositionFieldsFragment => ({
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
});

/** Alice holds two products; Bob (no seller name) holds one with no product name. */
const DEFAULT_CUSTODY: GqlScoutCustodyBalanceFieldsFragment[] = [
  makeCustody(),
  makeCustody({ productId: 'prod-2', productName: 'Cookies', withScoutQty: 3, version: 3 }),
  makeCustody({
    profileId: 'profile-2',
    sellerName: null,
    productId: 'prod-3',
    productName: undefined,
    withScoutQty: 4,
    version: 1,
  }),
];

const DEFAULT_PRODUCTS: ProductOption[] = [
  { productId: 'prod-1', productName: 'Popcorn', availableQty: 10 },
  { productId: 'prod-2', productName: 'Cookies', availableQty: 0 },
  { productId: 'prod-3', productName: 'Nuts' },
  { productId: 'prod-4', productName: 'Lemonade', availableQty: 5 },
];

const DEFAULT_ROSTER: RosterMember[] = [
  { profileId: 'profile-1', campaignId: 'campaign-1', sellerName: 'Alice Seller' },
  { profileId: 'profile-2', campaignId: 'campaign-1', sellerName: null },
];

/** Captured inputs for each mutation, reset between tests. */
let capturedIssueInput: Record<string, unknown> | undefined;
let capturedReturnInput: Record<string, unknown> | undefined;

const issueMock = (): MockedResponse => ({
  request: {
    query: ISSUE_STOCK_BATCH_TO_SCOUT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedIssueInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      issueStockBatchToScout: {
        positions: [makePosition()],
        custodyBalances: [makeCustody()],
      },
    },
  },
});

const returnMock = (): MockedResponse => ({
  request: {
    query: RETURN_STOCK_FROM_SCOUT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedReturnInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      returnStockFromScout: {
        positions: [makePosition()],
        custodyBalances: [makeCustody()],
      },
    },
  },
});

const issueErrorMock: MockedResponse = {
  request: { query: ISSUE_STOCK_BATCH_TO_SCOUT, variables: () => true },
  error: new Error('issue refused'),
};

const returnErrorMock: MockedResponse = {
  request: { query: RETURN_STOCK_FROM_SCOUT, variables: () => true },
  error: new Error('return refused'),
};

function renderSection(
  scoutCustody: GqlScoutCustodyBalanceFieldsFragment[] = DEFAULT_CUSTODY,
  mocks: MockedResponse[] = [],
  onChanged = vi.fn(),
) {
  return render(
    <MockedProvider mocks={mocks}>
      <ScoutCustodySection
        unitCampaignId="uc-1"
        scoutCustody={scoutCustody}
        products={DEFAULT_PRODUCTS}
        roster={DEFAULT_ROSTER}
        onChanged={onChanged}
      />
    </MockedProvider>,
  );
}

/** Opens the issue-stock dialog from the section's button. */
const openIssueDialog = async () => {
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: /^issue stock to scout$/i }));
  const dialog = await screen.findByRole('dialog');
  return { user, dialog };
};

/** Picks a select option inside the open dialog by option name. */
const pickOption = async (
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  selectName: RegExp,
  optionName: string,
) => {
  await user.click(within(dialog).getByRole('combobox', { name: selectName }));
  const option = await screen.findByRole('option', { name: optionName });
  await user.click(option);
};

/** The issue dialog's quantity field for one product (matched by its aria-label). */
const quantityField = (dialog: HTMLElement, productName: string): HTMLElement =>
  within(dialog).getByLabelText(`Quantity to issue for ${productName}`);

describe('ScoutCustodySection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockCreateIdempotencyKey.mockReset();
    mockCreateIdempotencyKey.mockReturnValue('test-idempotency-key');
    capturedIssueInput = undefined;
    capturedReturnInput = undefined;
  });

  test('shows the empty state when no stock is in custody', () => {
    renderSection([]);

    expect(screen.getByText("No stock is in scouts' custody yet.")).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /return to unit stock/i })).not.toBeInTheDocument();
  });

  test('filters out zero-custody rows so fully-returned scouts render no ghost cards', () => {
    renderSection([
      makeCustody({ profileId: 'profile-zero', sellerName: 'Zero Scout', withScoutQty: 0 }),
      makeCustody({ productId: 'prod-9', productName: 'Fudge', withScoutQty: 0 }),
      makeCustody({ productId: 'prod-1', withScoutQty: 4 }),
    ]);

    expect(screen.queryByText(/Zero Scout/)).not.toBeInTheDocument();
    expect(screen.queryByText('Fudge: 0')).not.toBeInTheDocument();
    expect(screen.getByText(/Alice Seller .* 4 in custody/)).toBeInTheDocument();

    // And when only zero balances remain at all, the empty state renders.
    renderSection([makeCustody({ profileId: 'profile-zero', withScoutQty: 0 })]);
    expect(screen.getAllByText("No stock is in scouts' custody yet.")).toHaveLength(1);
  });

  test('renders one card per scout with grouped totals and name fallbacks', () => {
    renderSection();

    // Alice: two products grouped into one card with the summed total.
    expect(screen.getByText(/Alice Seller .* 8 in custody/)).toBeInTheDocument();
    expect(screen.getByText('Popcorn: 5')).toBeInTheDocument();
    expect(screen.getByText('Cookies: 3')).toBeInTheDocument();
    // Bob: no seller name falls back to "Profile <id>"; a balance row without
    // a product name falls back to the product id.
    expect(screen.getByText(/Profile profile-2 .* 4 in custody/)).toBeInTheDocument();
    expect(screen.getByText('prod-3: 4')).toBeInTheDocument();
  });

  test('validates the issue dialog: scout, quantities, and batch shape', async () => {
    const onChanged = vi.fn();
    renderSection(DEFAULT_CUSTODY, [issueMock()], onChanged);

    const { user, dialog } = await openIssueDialog();

    // The batch table renders one row per product with its available stock.
    expect(within(dialog).getByRole('table', { name: 'Issue stock items' })).toBeInTheDocument();
    expect(within(dialog).getByText('Enter quantities for the products to issue.')).toBeInTheDocument();

    // No scout selected yet.
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(screen.getByText('Select a scout to issue stock to.')).toBeInTheDocument();
    });

    await pickOption(user, dialog, /^scout$/i, 'Alice Seller');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a quantity for at least one product.')).toBeInTheDocument();
    });

    await user.type(quantityField(dialog, 'Popcorn'), 'abc');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a whole number for Popcorn.')).toBeInTheDocument();
    });
    expect(capturedIssueInput).toBeUndefined();

    // A negative quantity is rejected the same way; dismissing the alert keeps the dialog open.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await user.clear(quantityField(dialog, 'Popcorn'));
    await user.type(quantityField(dialog, 'Popcorn'), '-2');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a whole number for Popcorn.')).toBeInTheDocument();
    });
    expect(capturedIssueInput).toBeUndefined();

    await user.click(within(dialog).getByRole('button', { name: /^cancel$/i }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedIssueInput).toBeUndefined();
    expect(onChanged).not.toHaveBeenCalled();
  });

  test('issues a multi-product batch: zero and blank rows are skipped, reason trimmed', async () => {
    const onChanged = vi.fn();
    renderSection(DEFAULT_CUSTODY, [issueMock()], onChanged);

    const { user, dialog } = await openIssueDialog();
    await pickOption(user, dialog, /^scout$/i, 'Profile profile-2');

    await user.type(quantityField(dialog, 'Popcorn'), '4');
    await waitFor(() => {
      expect(screen.getByText('4 units across 1 product')).toBeInTheDocument();
    });

    await user.type(quantityField(dialog, 'Nuts'), '3');
    await waitFor(() => {
      expect(screen.getByText('7 units across 2 products')).toBeInTheDocument();
    });

    // An explicit zero and a blank row are both skipped by the live summary.
    await user.type(quantityField(dialog, 'Cookies'), '0');
    await waitFor(() => {
      expect(screen.getByText('7 units across 2 products')).toBeInTheDocument();
    });

    await user.type(within(dialog).getByLabelText(/^Reason$/), ' weekend wagon sale ');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));

    await waitFor(() => {
      expect(capturedIssueInput).toBeDefined();
    });
    expect(capturedIssueInput).toEqual({
      unitCampaignId: 'uc-1',
      profileId: 'profile-2',
      campaignId: 'campaign-1',
      items: [
        { productId: 'prod-1', quantity: 4 },
        { productId: 'prod-3', quantity: 3 },
      ],
      reason: 'weekend wagon sale',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  test('issues a single-product batch without a reason', async () => {
    renderSection(DEFAULT_CUSTODY, [issueMock()]);

    const { user, dialog } = await openIssueDialog();
    await pickOption(user, dialog, /^scout$/i, 'Alice Seller');
    await user.type(quantityField(dialog, 'Popcorn'), '2');
    await waitFor(() => {
      expect(screen.getByText('2 units across 1 product')).toBeInTheDocument();
    });
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));

    await waitFor(() => {
      expect(capturedIssueInput).toBeDefined();
    });
    expect(capturedIssueInput).toEqual({
      unitCampaignId: 'uc-1',
      profileId: 'profile-1',
      campaignId: 'campaign-1',
      items: [{ productId: 'prod-1', quantity: 2 }],
      idempotencyKey: 'test-idempotency-key',
    });
    expect(capturedIssueInput?.reason).toBeUndefined();
  });

  test('cancels the issue dialog without writing', async () => {
    renderSection(DEFAULT_CUSTODY, [issueMock()]);

    const { user, dialog } = await openIssueDialog();
    await user.click(within(dialog).getByRole('button', { name: /^cancel$/i }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedIssueInput).toBeUndefined();
  });

  test('shows available quantities, rejects over-issuance, and accepts unknown availability', async () => {
    renderSection(DEFAULT_CUSTODY, [issueMock()]);

    const { user, dialog } = await openIssueDialog();

    // The Available column: known counts, zero stock, and an em dash when unknown.
    expect(within(dialog).getByText('10')).toBeInTheDocument();
    expect(within(dialog).getByText('0')).toBeInTheDocument();
    expect(within(dialog).getByText('—')).toBeInTheDocument();
    expect(within(dialog).getByText('5')).toBeInTheDocument();

    await pickOption(user, dialog, /^scout$/i, 'Alice Seller');
    await user.type(quantityField(dialog, 'Popcorn'), '11');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(screen.getByText('Cannot issue 11 of Popcorn: only 10 available.')).toBeInTheDocument();
    });
    expect(capturedIssueInput).toBeUndefined();

    // Zero-availability stock rejects any quantity.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await user.clear(quantityField(dialog, 'Popcorn'));
    await user.type(quantityField(dialog, 'Cookies'), '1');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(screen.getByText('Cannot issue 1 of Cookies: only 0 available.')).toBeInTheDocument();
    });
    expect(capturedIssueInput).toBeUndefined();

    // A product without availableQty carries no client-side cap.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await user.clear(quantityField(dialog, 'Cookies'));
    await user.type(quantityField(dialog, 'Nuts'), '999');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(capturedIssueInput).toBeDefined();
    });
    expect(capturedIssueInput).toMatchObject({
      items: [{ productId: 'prod-3', quantity: 999 }],
    });
  });

  test('rejects a reason longer than 300 characters', async () => {
    renderSection(DEFAULT_CUSTODY, [issueMock()]);

    const { user, dialog } = await openIssueDialog();
    await pickOption(user, dialog, /^scout$/i, 'Alice Seller');
    await user.type(quantityField(dialog, 'Popcorn'), '1');

    const reasonField = within(dialog).getByLabelText(/^Reason$/);
    fireEvent.change(reasonField, { target: { value: 'a'.repeat(301) } });
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(screen.getByText('Reason must be at most 300 characters.')).toBeInTheDocument();
    });
    expect(capturedIssueInput).toBeUndefined();

    // Exactly 300 trimmed characters is accepted and sent trimmed.
    fireEvent.change(reasonField, { target: { value: ` ${'a'.repeat(300)} ` } });
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));
    await waitFor(() => {
      expect(capturedIssueInput).toBeDefined();
    });
    expect(capturedIssueInput?.reason).toBe('a'.repeat(300));
  });

  test('surfaces a batch mutation error inside the dialog, dismisses the alert, and refreshes via onChanged', async () => {
    const onChanged = vi.fn();
    renderSection(DEFAULT_CUSTODY, [issueErrorMock], onChanged);

    const { user, dialog } = await openIssueDialog();
    await pickOption(user, dialog, /^scout$/i, 'Alice Seller');
    await user.type(quantityField(dialog, 'Popcorn'), '3');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('issue refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Issue Stock to Scout' })).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalled();

    // The alert renders inside the dialog (not aria-hidden behind the backdrop).
    const alert = within(dialog).getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('issue refused')).not.toBeInTheDocument();
    });
  });

  test('closes the issue dialog on Escape when idle but blocks Escape and backdrop close while loading', async () => {
    renderSection(DEFAULT_CUSTODY, [{ ...issueMock(), delay: 60_000 }]);

    const { user } = await openIssueDialog();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /^issue stock to scout$/i }));
    const dialog2 = await screen.findByRole('dialog');
    await pickOption(user, dialog2, /^scout$/i, 'Alice Seller');
    await user.type(quantityField(dialog2, 'Popcorn'), '3');
    await user.click(within(dialog2).getByRole('button', { name: /^issue stock$/i }));

    const submitButton = await within(dialog2).findByRole('button', { name: /^issue stock$/i });
    await waitFor(() => expect(submitButton).toBeDisabled());

    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    const backdrop = document.querySelector('.MuiBackdrop-root') as HTMLElement;
    fireEvent.click(backdrop);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  test('keeps the draft on a mutation error and retries with the same idempotency key', async () => {
    mockCreateIdempotencyKey
      .mockReturnValueOnce('issue-key-1')
      .mockReturnValueOnce('issue-key-2');
    const inputs: Record<string, unknown>[] = [];
    const captureIssueError = (delay?: number): MockedResponse => ({
      ...(delay !== undefined ? { delay } : {}),
      request: {
        query: ISSUE_STOCK_BATCH_TO_SCOUT,
        variables: (vars: { input: Record<string, unknown> }) => {
          inputs.push(vars.input);
          return true;
        },
      },
      error: new Error('occ conflict'),
    });
    // The retry's error is delayed so the "cleared on resubmit" assertion below
    // is deterministic; the request matcher still captures the input at once.
    renderSection(DEFAULT_CUSTODY, [captureIssueError(), captureIssueError(300)]);

    const { user, dialog } = await openIssueDialog();
    await pickOption(user, dialog, /^scout$/i, 'Alice Seller');
    await user.type(quantityField(dialog, 'Popcorn'), '3');
    const submit = within(dialog).getByRole('button', { name: /^issue stock$/i });

    await user.click(submit);
    await waitFor(() => expect(within(dialog).getByText('occ conflict')).toBeInTheDocument());

    // The dialog stays open with the draft and the scout selection intact.
    expect(screen.getByRole('heading', { name: 'Issue Stock to Scout' })).toBeInTheDocument();
    expect(quantityField(dialog, 'Popcorn')).toHaveValue('3');
    expect(within(dialog).getByText('Alice Seller')).toBeInTheDocument();

    // Identical retry reuses issue-key-1 and does not mint a new key.
    await user.click(submit);
    expect(within(dialog).queryByText('occ conflict')).toBeNull();
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(inputs[0]?.idempotencyKey).toBe('issue-key-1');
    expect(inputs[1]?.idempotencyKey).toBe('issue-key-1');
    await waitFor(() => expect(within(dialog).getByText('occ conflict')).toBeInTheDocument(), { timeout: 5000 });
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
  });

  /** Alice's card is the first group; its return button is the first match. */
  const aliceReturnButton = () =>
    screen.getAllByRole('button', { name: /^return to unit stock$/i })[0] as HTMLElement;

  test('rejects an empty return batch', async () => {
    const user = userEvent.setup();
    renderSection(DEFAULT_CUSTODY, [returnMock()]);

    await user.click(aliceReturnButton());

    await waitFor(() => {
      expect(screen.getByText('Enter at least one quantity to return.')).toBeInTheDocument();
    });
    expect(capturedReturnInput).toBeUndefined();
  });

  test('rejects an invalid quantity, dismisses the error, then rejects an over-custody quantity', async () => {
    const user = userEvent.setup();
    renderSection(DEFAULT_CUSTODY, [returnMock()]);

    await user.type(screen.getByLabelText(/^Popcorn to return/), 'abc');
    await user.click(aliceReturnButton());

    await waitFor(() => {
      expect(
        screen.getByText('Enter a positive whole number for product prod-1.'),
      ).toBeInTheDocument();
    });
    expect(capturedReturnInput).toBeUndefined();

    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('Enter a positive whole number for product prod-1.')).not.toBeInTheDocument();
    });

    await user.clear(screen.getByLabelText(/^Popcorn to return/));
    await user.type(screen.getByLabelText(/^Popcorn to return/), '9');
    await user.click(aliceReturnButton());

    await waitFor(() => {
      expect(
        screen.getByText('Cannot return 9 of product prod-1: only 5 in custody.'),
      ).toBeInTheDocument();
    });
    expect(capturedReturnInput).toBeUndefined();
  });

  test('returns stock with a reason and resets the draft', async () => {
    const onChanged = vi.fn();
    renderSection(DEFAULT_CUSTODY, [returnMock()], onChanged);

    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/^Popcorn to return/), '2');
    // Both scout cards carry a Reason field; Alice's form renders first.
    await user.type(screen.getAllByLabelText(/^Reason$/)[0] as HTMLElement, 'camp over');
    await user.click(aliceReturnButton());

    await waitFor(() => {
      expect(capturedReturnInput).toBeDefined();
    });
    expect(capturedReturnInput).toMatchObject({
      unitCampaignId: 'uc-1',
      profileId: 'profile-1',
      campaignId: 'campaign-1',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }],
      reason: 'camp over',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalled();
    });
    // The draft resets after a successful batch.
    await waitFor(() => {
      expect(screen.getByLabelText(/^Popcorn to return/)).toHaveValue('');
    });
  });

  test('returns stock without a reason', async () => {
    renderSection(DEFAULT_CUSTODY, [returnMock()]);

    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/^Cookies to return/), '1');
    await user.click(aliceReturnButton());

    await waitFor(() => {
      expect(capturedReturnInput).toBeDefined();
    });
    expect(capturedReturnInput).toMatchObject({
      unitCampaignId: 'uc-1',
      profileId: 'profile-1',
      campaignId: 'campaign-1',
      items: [{ productId: 'prod-2', quantity: 1, expectedCustodyVersion: 3 }],
      idempotencyKey: 'test-idempotency-key',
    });
    expect(capturedReturnInput?.reason).toBeUndefined();
  });

  test('surfaces a return mutation error, refreshes via onChanged for OCC recovery, and keeps the draft', async () => {
    const onChanged = vi.fn();
    renderSection(DEFAULT_CUSTODY, [returnErrorMock], onChanged);

    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/^Popcorn to return/), '2');
    await user.click(aliceReturnButton());

    await waitFor(() => {
      expect(screen.getByText('return refused')).toBeInTheDocument();
    });
    expect(onChanged).toHaveBeenCalled();
    // The draft survives the failed batch for a retry.
    expect(screen.getByLabelText(/^Popcorn to return/)).toHaveValue('2');
  });

  test('disables ScoutReturnForm while a return is submitting', async () => {
    renderSection(DEFAULT_CUSTODY, [{ ...returnMock(), delay: 60_000 }]);

    const user = userEvent.setup();
    const popcornInput = screen.getByLabelText(/^Popcorn to return/);
    await user.type(popcornInput, '2');
    await user.click(aliceReturnButton());

    await waitFor(() => expect(aliceReturnButton()).toBeDisabled());
    expect(screen.getByLabelText(/^Popcorn to return/)).toBeDisabled();
    expect(screen.getAllByLabelText(/^Reason$/)[0]).toBeDisabled();
  });

  test('reuses the return idempotency key for a retried batch and rotates it when the batch changes', async () => {
    mockCreateIdempotencyKey
      .mockReturnValueOnce('return-key-1')
      .mockReturnValueOnce('return-key-2');
    const inputs: Record<string, unknown>[] = [];
    const captureReturn = (error?: Error): MockedResponse => ({
      request: {
        query: RETURN_STOCK_FROM_SCOUT,
        variables: (vars: { input: Record<string, unknown> }) => {
          inputs.push(vars.input);
          return true;
        },
      },
      ...(error !== undefined
        ? { error }
        : {
            result: {
              data: {
                returnStockFromScout: {
                  positions: [makePosition()],
                  custodyBalances: [makeCustody()],
                },
              },
            },
          }),
    });
    renderSection(DEFAULT_CUSTODY, [
      captureReturn(new Error('occ conflict')),
      captureReturn(new Error('occ conflict')),
      captureReturn(),
    ]);

    const user = userEvent.setup();
    await user.type(screen.getByLabelText(/^Popcorn to return/), '2');
    await user.click(aliceReturnButton());
    await screen.findByText('occ conflict');

    // Identical retry reuses return-key-1 and does not mint a new key.
    await user.click(aliceReturnButton());
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(inputs[0]?.idempotencyKey).toBe('return-key-1');
    expect(inputs[1]?.idempotencyKey).toBe('return-key-1');
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);

    // A changed payload is a new logical submission and mints a new key.
    await waitFor(() => expect(screen.getByLabelText(/^Popcorn to return/)).toBeEnabled());
    await user.clear(screen.getByLabelText(/^Popcorn to return/));
    await user.type(screen.getByLabelText(/^Popcorn to return/), '1');
    await user.click(aliceReturnButton());
    await waitFor(() => expect(inputs).toHaveLength(3));
    expect(inputs[2]?.idempotencyKey).toBe('return-key-2');
  });
});
