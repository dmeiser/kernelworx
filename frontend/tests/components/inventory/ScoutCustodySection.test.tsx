/**
 * Tests for ScoutCustodySection (Show & Sell, slice 3).
 *
 * Covers the empty state, the compact Stock-tab-style custody table (one row
 * per scout: display-name fallback, bold total held, "Product: Qty" chips, and
 * the Issue More / Return Stock icon buttons — no inline text boxes on the
 * tab itself), the issue-stock dialog (the multi-product batch table:
 * available-quantity display and over-issuance rejection, live unit/product
 * summary, scout/quantity/reason validation, cancel, mutation-error alert with
 * the dialog staying open and the draft preserved for a same-key retry, and
 * the row "Issue More" pre-select), and the Return Stock dialog (the custody
 * table with per-product quantity fields, live summary, blank/"0" skipping,
 * empty-batch / invalid / over-custody / reason-length validation, a
 * successful batch with and without a reason, draft retention plus
 * idempotency-key reuse on mutation error, and in-flight disabling).
 * Zero-balance rows are filtered out before grouping, and a removed scout
 * (off the roster) still renders a clean Return Stock action. Issue and
 * return each carry the roster member's campaign and one reused idempotency
 * key per logical submission. Errors call onChanged so OCC conflicts recover:
 * an ambiguous (transport/5xx, DATABASE_ERROR) return failure replays the
 * frozen (key, items) pair under the same key whenever the user's raw draft
 * is unchanged — bypassing custody re-filtering and validation, so a drained
 * or version-bumped product cannot block or mutate the replay — while a
 * definitive pre-commit rejection or a draft edit re-validates against the
 * refreshed custody and mints a fresh key; both dialogs render their errors
 * inside the dialog.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { useState } from 'react';
import { act, render, screen, waitFor, within, fireEvent } from '@testing-library/react';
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
import { GraphQLError } from 'graphql';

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

/** The scout rows' Issue More buttons (queryAll: empty when no rows render). */
const issueMoreButtons = () => screen.queryAllByRole('button', { name: /^issue more$/i });

/** The scout rows' Return Stock buttons (queryAll: empty when no rows render). */
const returnStockButtons = () => screen.queryAllByRole('button', { name: /^return stock$/i });

/** Opens the Return Stock dialog for one scout row (0 = first group = Alice). */
const openReturnDialog = async (rowIndex = 0) => {
  const user = userEvent.setup();
  await user.click(returnStockButtons()[rowIndex] as HTMLElement);
  const dialog = await screen.findByRole('dialog');
  return { user, dialog };
};

/** The return dialog's quantity field for one product (matched by its aria-label). */
const returnQuantityField = (dialog: HTMLElement, productName: string): HTMLElement =>
  within(dialog).getByLabelText(`${productName} to return`);

/**
 * Re-renders with every custody version bumped once per onChanged refresh,
 * simulating the parent's refetch handing the dialog fresh versions between
 * submissions (shared by the return-retry idempotency tests).
 */
const VersionHarness = () => {
  const [refreshCount, setRefreshCount] = useState(0);
  const custody = DEFAULT_CUSTODY.map((row) => ({ ...row, version: row.version + refreshCount }));
  return (
    <ScoutCustodySection
      unitCampaignId="uc-1"
      scoutCustody={custody}
      products={DEFAULT_PRODUCTS}
      roster={DEFAULT_ROSTER}
      onChanged={() => setRefreshCount((count) => count + 1)}
    />
  );
};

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
    expect(screen.queryByRole('table', { name: 'Scout custody balances' })).not.toBeInTheDocument();
    expect(issueMoreButtons()).toHaveLength(0);
    expect(returnStockButtons()).toHaveLength(0);
  });

  test('filters out zero-custody rows so fully-returned scouts render no ghost rows', () => {
    renderSection([
      makeCustody({ profileId: 'profile-zero', sellerName: 'Zero Scout', withScoutQty: 0 }),
      makeCustody({ productId: 'prod-9', productName: 'Fudge', withScoutQty: 0 }),
      makeCustody({ productId: 'prod-1', withScoutQty: 4 }),
    ]);

    expect(screen.queryByText(/Zero Scout/)).not.toBeInTheDocument();
    expect(screen.queryByText('Fudge: 0')).not.toBeInTheDocument();
    expect(screen.getByText('Alice Seller')).toBeInTheDocument();
    expect(screen.getByText('4')).toBeInTheDocument();
    expect(screen.getByText('Popcorn: 4')).toBeInTheDocument();

    // And when only zero balances remain at all, the empty state renders.
    renderSection([makeCustody({ profileId: 'profile-zero', withScoutQty: 0 })]);
    expect(screen.getAllByText("No stock is in scouts' custody yet.")).toHaveLength(1);
  });

  test('renders one compact table row per scout with chips and row actions', () => {
    renderSection();

    const table = screen.getByRole('table', { name: 'Scout custody balances' });
    // Alice: two products grouped into one row with the summed total.
    expect(within(table).getByText('Alice Seller')).toBeInTheDocument();
    expect(within(table).getByText('8')).toBeInTheDocument();
    expect(within(table).getByText('Popcorn: 5')).toBeInTheDocument();
    expect(within(table).getByText('Cookies: 3')).toBeInTheDocument();
    // Bob: no seller name falls back to "Profile <id>"; a balance row without
    // a product name falls back to the product id.
    expect(within(table).getByText('Profile profile-2')).toBeInTheDocument();
    expect(within(table).getByText('4')).toBeInTheDocument();
    expect(within(table).getByText('prod-3: 4')).toBeInTheDocument();
    // Both scouts are on the roster: each row carries the two action icons.
    expect(issueMoreButtons()).toHaveLength(2);
    expect(returnStockButtons()).toHaveLength(2);
    // The tab itself holds no inline text boxes — every input lives in a dialog.
    expect(screen.queryAllByRole('textbox')).toHaveLength(0);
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

  test('Issue More on a scout row opens the issue dialog with that scout pre-selected', async () => {
    renderSection(DEFAULT_CUSTODY, [issueMock()]);

    const user = userEvent.setup();
    await user.click(issueMoreButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    expect(screen.getByRole('heading', { name: 'Issue Stock to Scout' })).toBeInTheDocument();

    // Alice is already selected — no dropdown pick needed before submitting.
    expect(within(dialog).getByText('Alice Seller')).toBeInTheDocument();
    await user.type(quantityField(dialog, 'Popcorn'), '2');
    await user.click(within(dialog).getByRole('button', { name: /^issue stock$/i }));

    await waitFor(() => {
      expect(capturedIssueInput).toBeDefined();
    });
    expect(capturedIssueInput).toMatchObject({
      profileId: 'profile-1',
      campaignId: 'campaign-1',
      items: [{ productId: 'prod-1', quantity: 2 }],
    });
  });

  test('opens the Return Stock dialog with the custody table, subtitle, and live summary', async () => {
    renderSection(DEFAULT_CUSTODY, [returnMock()]);

    const { dialog } = await openReturnDialog(0);
    expect(screen.getByRole('heading', { name: 'Return Stock' })).toBeInTheDocument();
    expect(within(dialog).getByText('Returning stock from Alice Seller (8 held)')).toBeInTheDocument();

    const table = within(dialog).getByRole('table', { name: 'Return stock items' });
    expect(within(table).getByText('Product')).toBeInTheDocument();
    expect(within(table).getByText('In Custody')).toBeInTheDocument();
    expect(within(table).getByText('Qty to Return')).toBeInTheDocument();
    // One row per held product: the in-custody reading and the quantity field.
    expect(returnQuantityField(dialog, 'Popcorn')).toBeInTheDocument();
    expect(returnQuantityField(dialog, 'Cookies')).toBeInTheDocument();
    expect(within(table).getByText('5')).toBeInTheDocument();
    expect(within(table).getByText('3')).toBeInTheDocument();

    expect(within(dialog).getByText('Enter quantities to return.')).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /^return to unit stock$/i })).toBeInTheDocument();
    expect(capturedReturnInput).toBeUndefined();
  });

  test('the live summary skips zero and blank rows', async () => {
    renderSection(DEFAULT_CUSTODY, [returnMock()]);

    const { user, dialog } = await openReturnDialog(0);
    await user.type(returnQuantityField(dialog, 'Popcorn'), '3');
    await waitFor(() => {
      expect(within(dialog).getByText('3 units across 1 product')).toBeInTheDocument();
    });

    // An explicit zero skips the row, exactly like the issue dialog.
    await user.type(returnQuantityField(dialog, 'Cookies'), '0');
    await waitFor(() => {
      expect(within(dialog).getByText('3 units across 1 product')).toBeInTheDocument();
    });

    await user.clear(returnQuantityField(dialog, 'Cookies'));
    await user.type(returnQuantityField(dialog, 'Cookies'), '2');
    await waitFor(() => {
      expect(within(dialog).getByText('5 units across 2 products')).toBeInTheDocument();
    });

    // Clearing every quantity returns the entry prompt.
    await user.clear(returnQuantityField(dialog, 'Popcorn'));
    await user.clear(returnQuantityField(dialog, 'Cookies'));
    await waitFor(() => {
      expect(within(dialog).getByText('Enter quantities to return.')).toBeInTheDocument();
    });
  });

  test('validates the return dialog: empty batch, invalid quantity, over-custody, and a long reason', async () => {
    renderSection(DEFAULT_CUSTODY, [returnMock()]);

    const { user, dialog } = await openReturnDialog(0);
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });

    // An empty batch is rejected.
    await user.click(submit);
    await waitFor(() => {
      expect(within(dialog).getByText('Enter at least one quantity to return.')).toBeInTheDocument();
    });
    expect(capturedReturnInput).toBeUndefined();

    // A non-whole-number quantity rejects the batch; dismissing the alert keeps the dialog open.
    await user.type(returnQuantityField(dialog, 'Popcorn'), 'abc');
    await user.click(submit);
    await waitFor(() => {
      expect(within(dialog).getByText('Enter a positive whole number for product prod-1.')).toBeInTheDocument();
    });
    expect(capturedReturnInput).toBeUndefined();
    await user.click(within(within(dialog).getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('Enter a positive whole number for product prod-1.')).not.toBeInTheDocument();
    });

    // Over-custody: Alice holds 5 Popcorn.
    await user.clear(returnQuantityField(dialog, 'Popcorn'));
    await user.type(returnQuantityField(dialog, 'Popcorn'), '9');
    await user.click(submit);
    await waitFor(() => {
      expect(within(dialog).getByText('Cannot return 9 of product prod-1: only 5 in custody.')).toBeInTheDocument();
    });
    expect(capturedReturnInput).toBeUndefined();

    // A reason longer than 300 characters rejects the batch.
    await user.click(within(within(dialog).getByRole('alert')).getByRole('button'));
    await user.clear(returnQuantityField(dialog, 'Popcorn'));
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    fireEvent.change(within(dialog).getByLabelText(/^Reason$/), { target: { value: 'a'.repeat(301) } });
    await user.click(submit);
    await waitFor(() => {
      expect(within(dialog).getByText('Reason must be at most 300 characters.')).toBeInTheDocument();
    });
    expect(capturedReturnInput).toBeUndefined();
  });

  test('returns stock with a reason and closes the dialog', async () => {
    const onChanged = vi.fn();
    renderSection(DEFAULT_CUSTODY, [returnMock()], onChanged);

    const { user, dialog } = await openReturnDialog(0);
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    await user.type(returnQuantityField(dialog, 'Cookies'), '1');
    await user.type(within(dialog).getByLabelText(/^Reason$/), ' camp over ');
    await user.click(within(dialog).getByRole('button', { name: /^return to unit stock$/i }));

    await waitFor(() => {
      expect(capturedReturnInput).toBeDefined();
    });
    expect(capturedReturnInput).toEqual({
      unitCampaignId: 'uc-1',
      profileId: 'profile-1',
      campaignId: 'campaign-1',
      items: [
        { productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 },
        { productId: 'prod-2', quantity: 1, expectedCustodyVersion: 3 },
      ],
      reason: 'camp over',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  test('returns stock without a reason', async () => {
    renderSection(DEFAULT_CUSTODY, [returnMock()]);

    const { user, dialog } = await openReturnDialog(0);
    await user.type(returnQuantityField(dialog, 'Cookies'), '1');
    await user.click(within(dialog).getByRole('button', { name: /^return to unit stock$/i }));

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

  test('a removed scout holding custody still gets a clean Return Stock action', async () => {
    renderSection(
      [
        makeCustody({
          profileId: 'profile-3',
          sellerName: 'Departed Scout',
          productId: 'prod-1',
          productName: 'Popcorn',
          withScoutQty: 4,
          version: 1,
        }),
      ],
      [returnMock()],
    );

    // The scout is off the roster: no Issue More icon, but Return Stock still works.
    expect(screen.getByText('Departed Scout')).toBeInTheDocument();
    expect(issueMoreButtons()).toHaveLength(0);
    expect(returnStockButtons()).toHaveLength(1);

    const { user, dialog } = await openReturnDialog(0);
    expect(screen.getByRole('heading', { name: 'Return Stock' })).toBeInTheDocument();
    expect(within(dialog).getByText('Returning stock from Departed Scout (4 held)')).toBeInTheDocument();

    await user.type(returnQuantityField(dialog, 'Popcorn'), '1');
    await user.click(within(dialog).getByRole('button', { name: /^return to unit stock$/i }));
    await waitFor(() => {
      expect(capturedReturnInput).toBeDefined();
    });
    expect(capturedReturnInput).toMatchObject({
      profileId: 'profile-3',
      campaignId: 'campaign-1',
      items: [{ productId: 'prod-1', quantity: 1, expectedCustodyVersion: 1 }],
    });
  });

  test('surfaces a return mutation error inside the dialog, refreshes via onChanged, and keeps the draft', async () => {
    const onChanged = vi.fn();
    renderSection(DEFAULT_CUSTODY, [returnErrorMock], onChanged);

    const { user, dialog } = await openReturnDialog(0);
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    await user.click(within(dialog).getByRole('button', { name: /^return to unit stock$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('return refused')).toBeInTheDocument();
    });
    expect(onChanged).toHaveBeenCalled();
    // The draft survives the failed batch for a retry.
    expect(returnQuantityField(dialog, 'Popcorn')).toHaveValue('2');
  });

  test('disables the dialog controls while a return is submitting', async () => {
    renderSection(DEFAULT_CUSTODY, [{ ...returnMock(), delay: 60_000 }]);

    const { user, dialog } = await openReturnDialog(0);
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    await user.click(within(dialog).getByRole('button', { name: /^return to unit stock$/i }));

    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: /^return to unit stock$/i })).toBeDisabled();
    });
    expect(returnQuantityField(dialog, 'Popcorn')).toBeDisabled();
    expect(within(dialog).getByRole('button', { name: /^cancel$/i })).toBeDisabled();
    expect(within(dialog).getByLabelText(/^Reason$/)).toBeDisabled();
  });

  test('keeps the draft and reuses the idempotency key on retry, rotating it when the batch changes', async () => {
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

    const { user, dialog } = await openReturnDialog(0);
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    await user.click(submit);
    await waitFor(() => expect(within(dialog).getByText('occ conflict')).toBeInTheDocument());

    // The dialog stays open with the draft intact.
    expect(screen.getByRole('heading', { name: 'Return Stock' })).toBeInTheDocument();
    expect(returnQuantityField(dialog, 'Popcorn')).toHaveValue('2');

    // Identical retry reuses return-key-1 and does not mint a new key.
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(inputs[0]?.idempotencyKey).toBe('return-key-1');
    expect(inputs[1]?.idempotencyKey).toBe('return-key-1');
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(within(dialog).getByText('occ conflict')).toBeInTheDocument(), { timeout: 5000 });

    // A changed payload is a new logical submission and mints a new key.
    await user.clear(returnQuantityField(dialog, 'Popcorn'));
    await user.type(returnQuantityField(dialog, 'Popcorn'), '1');
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(3));
    expect(inputs[2]?.idempotencyKey).toBe('return-key-2');
  });

  test('an ambiguous transport failure replays the frozen (key, items) pair even after custody versions move', async () => {
    mockCreateIdempotencyKey.mockReturnValueOnce('return-key-1');
    const inputs: Record<string, unknown>[] = [];
    // A transport-level failure carries no GraphQL errorCode: the server's
    // commit outcome may still be ambiguous (the version bump below shows the
    // server-side state may already have moved), so the retry must replay the
    // exact frozen payload under the same key.
    const captureReturnError: MockedResponse = {
      request: {
        query: RETURN_STOCK_FROM_SCOUT,
        variables: (vars: { input: Record<string, unknown> }) => {
          inputs.push(vars.input);
          return true;
        },
      },
      error: new Error('Network timeout'),
    };

    render(
      <MockedProvider mocks={[captureReturnError, captureReturnError]}>
        <VersionHarness />
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(returnStockButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });

    await user.click(submit);
    await waitFor(() => expect(within(dialog).getByText('Network timeout')).toBeInTheDocument());
    // The refresh bumped prod-1's custody version; wait for the retry to re-enable.
    await waitFor(() => expect(submit).toBeEnabled());

    // Identical retry (same quantities, same reason) despite the version change.
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));

    // The ambiguous failure replayed the EXACT same key AND the frozen items:
    // one key minted, both submissions carry it, and the retry's
    // expectedCustodyVersion stayed at the original 2 (not the refreshed 3)
    // so the backend's requestFingerprint matches byte-for-byte.
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
    expect(inputs[0]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }],
    });
    expect(inputs[1]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }],
    });
  });

  test('an ambiguous INTERNAL_ERROR (5xx) failure replays the frozen pair under the same key', async () => {
    mockCreateIdempotencyKey.mockReturnValueOnce('return-key-1');
    const inputs: Record<string, unknown>[] = [];
    const captureVariables = (vars: { input: Record<string, unknown> }) => {
      inputs.push(vars.input);
      return true;
    };
    // A 5xx backend fault keeps the commit outcome ambiguous (the idempotency
    // marker may already be stored), so the retry replays the frozen pair.
    const ambiguousFaultMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      result: {
        errors: [new GraphQLError('Transient backend fault', { extensions: { errorCode: 'INTERNAL_ERROR' } })],
      },
    };
    const successMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      result: {
        data: {
          returnStockFromScout: {
            positions: [makePosition()],
            custodyBalances: [makeCustody()],
          },
        },
      },
    };

    render(
      <MockedProvider mocks={[ambiguousFaultMock, successMock]}>
        <VersionHarness />
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(returnStockButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });

    await user.click(submit);
    await waitFor(() => expect(within(dialog).getByText('Transient backend fault')).toBeInTheDocument());
    await waitFor(() => expect(submit).toBeEnabled());

    // Unchanged retry: same key, frozen expectedCustodyVersion 2 (not 3).
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
    expect(inputs[0]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }],
    });
    expect(inputs[1]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }],
    });
    // The replayed request committed, so the dialog closes.
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  test('an ambiguous DATABASE_ERROR (DynamoDB 5xx) failure replays the frozen pair under the same key', async () => {
    mockCreateIdempotencyKey.mockReturnValueOnce('return-key-1');
    const inputs: Record<string, unknown>[] = [];
    const captureVariables = (vars: { input: Record<string, unknown> }) => {
      inputs.push(vars.input);
      return true;
    };
    // DynamoDB's HTTP 500 surfaces as DATABASE_ERROR, whose commit outcome is
    // unknown (the transaction may have committed and stored the idempotency
    // marker): it must NOT be treated as a definitive pre-commit rejection, so
    // the unchanged retry replays the frozen (key, items) pair instead of
    // minting a fresh key and double-committing.
    const databaseErrorMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      result: {
        errors: [new GraphQLError('Database error', { extensions: { errorCode: 'DATABASE_ERROR' } })],
      },
    };
    const successMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      result: {
        data: {
          returnStockFromScout: {
            positions: [makePosition()],
            custodyBalances: [makeCustody()],
          },
        },
      },
    };

    render(
      <MockedProvider mocks={[databaseErrorMock, successMock]}>
        <VersionHarness />
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(returnStockButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });

    await user.click(submit);
    await waitFor(() => expect(within(dialog).getByText('Database error')).toBeInTheDocument());
    await waitFor(() => expect(submit).toBeEnabled());

    // Unchanged retry: same key, frozen expectedCustodyVersion 2 (not 3).
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
    expect(inputs[0]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }],
    });
    expect(inputs[1]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }],
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  test('a definitive backend CONFLICT rejection clears the slot so the retry mints a fresh key with refreshed versions', async () => {
    mockCreateIdempotencyKey
      .mockReturnValueOnce('return-key-1')
      .mockReturnValueOnce('return-key-2');
    const inputs: Record<string, unknown>[] = [];
    const captureVariables = (vars: { input: Record<string, unknown> }) => {
      inputs.push(vars.input);
      return true;
    };
    // A structured non-5xx rejection failed before the transaction committed,
    // so no idempotency marker exists: the retry must mint a fresh key and
    // carry the refreshed expectedCustodyVersion (3), not replay the old one.
    const conflictMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      result: {
        errors: [new GraphQLError('Version mismatch', { extensions: { errorCode: 'CONFLICT' } })],
      },
    };
    const successMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      result: {
        data: {
          returnStockFromScout: {
            positions: [makePosition()],
            custodyBalances: [makeCustody()],
          },
        },
      },
    };

    render(
      <MockedProvider mocks={[conflictMock, successMock]}>
        <VersionHarness />
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(returnStockButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });

    await user.click(submit);
    await waitFor(() => expect(within(dialog).getByText('Version mismatch')).toBeInTheDocument());
    await waitFor(() => expect(submit).toBeEnabled());

    // Unchanged retry: a fresh key (return-key-2) with the refreshed version.
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(2);
    expect(inputs[0]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }],
    });
    expect(inputs[1]).toMatchObject({
      idempotencyKey: 'return-key-2',
      items: [{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 3 }],
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  test('a product that drops to 0 custody mid-dialog is filtered from the draft so the rest submits cleanly', async () => {
    const inputs: Record<string, unknown>[] = [];
    // A concurrent admin's write surfacing as a definitive CONFLICT is the
    // exact scenario where the drained product must be filtered out of the
    // draft and the rest submitted cleanly under a fresh key: the rejection
    // committed nothing, so the slot is cleared and the retry re-validates.
    const captureError: MockedResponse = {
      request: {
        query: RETURN_STOCK_FROM_SCOUT,
        variables: (vars: { input: Record<string, unknown> }) => {
          inputs.push(vars.input);
          return true;
        },
      },
      result: {
        errors: [new GraphQLError('occ conflict', { extensions: { errorCode: 'CONFLICT' } })],
      },
    };

    // The harness drains Cookies (prod-2) to 0 custody on each onChanged
    // refresh, simulating the concurrent refresh that unmounts its row while
    // the dialog is open but leaves the stale draft key behind.
    const DropHarness = () => {
      const [custody, setCustody] = useState(DEFAULT_CUSTODY);
      return (
        <ScoutCustodySection
          unitCampaignId="uc-1"
          scoutCustody={custody}
          products={DEFAULT_PRODUCTS}
          roster={DEFAULT_ROSTER}
          onChanged={() =>
            setCustody((previous) =>
              previous.map((row) => (row.productId === 'prod-2' ? { ...row, withScoutQty: 0 } : row)),
            )
          }
        />
      );
    };
    render(
      <MockedProvider mocks={[captureError, captureError]}>
        <DropHarness />
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(returnStockButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');

    // Draft both products while Cookies is still in custody.
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    await user.type(returnQuantityField(dialog, 'Cookies'), '1');
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });
    await user.click(submit);

    // The first write fails; its onChanged refresh drains Cookies to 0 custody,
    // unmounting its row while the stale draft key remains in the dialog.
    await waitFor(() => expect(within(dialog).getByText('occ conflict')).toBeInTheDocument());
    await waitFor(() => expect(within(dialog).queryByLabelText('Cookies to return')).toBeNull());

    // The retry must not hit the "No custody balance found for product prod-2"
    // trap: the stale prod-2 draft key is filtered, only Popcorn is submitted.
    await waitFor(() => expect(submit).toBeEnabled());
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));

    expect(inputs[0]?.items).toEqual([
      { productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 },
      { productId: 'prod-2', quantity: 1, expectedCustodyVersion: 3 },
    ]);
    expect(inputs[1]?.items).toEqual([{ productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 }]);
    expect(screen.queryByText(/No custody balance found/)).not.toBeInTheDocument();
  });

  test('an ambiguous timeout replays the frozen pair when a product drains to 0 custody on the refresh', async () => {
    mockCreateIdempotencyKey.mockReturnValueOnce('return-key-1');
    const inputs: Record<string, unknown>[] = [];
    const captureVariables = (vars: { input: Record<string, unknown> }) => {
      inputs.push(vars.input);
      return true;
    };
    const timeoutMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      error: new Error('Network timeout'),
    };
    const successMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      result: {
        data: {
          returnStockFromScout: {
            positions: [makePosition()],
            custodyBalances: [makeCustody()],
          },
        },
      },
    };

    // The refresh after the ambiguous failure drains Cookies (prod-2) to 0
    // custody and bumps Popcorn to 3/v3: the server-side state moved, but the
    // user's raw draft has not, so the unchanged retry must replay the exact
    // frozen pair instead of re-filtering the draft (which would drop Cookies
    // and change the fingerprint) or re-validating against the moved custody.
    const DrainOneHarness = () => {
      const [custody, setCustody] = useState<GqlScoutCustodyBalanceFieldsFragment[]>([
        makeCustody({ productId: 'prod-1', productName: 'Popcorn', withScoutQty: 5, version: 2 }),
        makeCustody({ productId: 'prod-2', productName: 'Cookies', withScoutQty: 5, version: 3 }),
      ]);
      return (
        <ScoutCustodySection
          unitCampaignId="uc-1"
          scoutCustody={custody}
          products={DEFAULT_PRODUCTS}
          roster={DEFAULT_ROSTER}
          onChanged={() =>
            setCustody((previous) =>
              previous.map((row) =>
                row.productId === 'prod-1'
                  ? { ...row, withScoutQty: 3, version: 3 }
                  : { ...row, withScoutQty: 0 },
              ),
            )
          }
        />
      );
    };
    render(
      <MockedProvider mocks={[timeoutMock, successMock]}>
        <DrainOneHarness />
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(returnStockButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    await user.type(returnQuantityField(dialog, 'Cookies'), '1');
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });

    await user.click(submit);
    await waitFor(() => expect(within(dialog).getByText('Network timeout')).toBeInTheDocument());
    // The refresh drained Cookies to 0 (its row unmounts) and bumped Popcorn;
    // wait for the retry to re-enable.
    await waitFor(() => expect(submit).toBeEnabled());
    await waitFor(() => expect(within(dialog).queryByLabelText('Cookies to return')).toBeNull());

    // Unchanged draft: the replay sends the EXACT frozen pair — both products
    // under the original versions and key — not a Popcorn-only resubmission
    // under a fresh key.
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
    const frozenPair = [
      { productId: 'prod-1', quantity: 2, expectedCustodyVersion: 2 },
      { productId: 'prod-2', quantity: 1, expectedCustodyVersion: 3 },
    ];
    expect(inputs[0]).toMatchObject({ idempotencyKey: 'return-key-1', items: frozenPair });
    expect(inputs[1]).toMatchObject({ idempotencyKey: 'return-key-1', items: frozenPair });
    expect(screen.queryByText(/Cannot return/)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  test('an ambiguous timeout replays the frozen pair when remaining custody drops below the entered quantity', async () => {
    mockCreateIdempotencyKey.mockReturnValueOnce('return-key-1');
    const inputs: Record<string, unknown>[] = [];
    const captureVariables = (vars: { input: Record<string, unknown> }) => {
      inputs.push(vars.input);
      return true;
    };
    const timeoutMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      error: new Error('Network timeout'),
    };
    const successMock: MockedResponse = {
      request: { query: RETURN_STOCK_FROM_SCOUT, variables: captureVariables },
      result: {
        data: {
          returnStockFromScout: {
            positions: [makePosition()],
            custodyBalances: [makeCustody()],
          },
        },
      },
    };

    // The refresh after the ambiguous failure drops Popcorn's custody from 5
    // to 2 (version 3) — below the entered 3. Re-validating against the
    // refreshed group would reject the replay with "Cannot return 3"; the
    // unchanged-draft replay must bypass that and resend the frozen pair.
    const DropBelowHarness = () => {
      const [custody, setCustody] = useState<GqlScoutCustodyBalanceFieldsFragment[]>([
        makeCustody({ withScoutQty: 5, version: 2 }),
      ]);
      return (
        <ScoutCustodySection
          unitCampaignId="uc-1"
          scoutCustody={custody}
          products={DEFAULT_PRODUCTS}
          roster={DEFAULT_ROSTER}
          onChanged={() =>
            setCustody((previous) => previous.map((row) => ({ ...row, withScoutQty: 2, version: 3 })))
          }
        />
      );
    };
    render(
      <MockedProvider mocks={[timeoutMock, successMock]}>
        <DropBelowHarness />
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(returnStockButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    await user.type(returnQuantityField(dialog, 'Popcorn'), '3');
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });

    await user.click(submit);
    await waitFor(() => expect(within(dialog).getByText('Network timeout')).toBeInTheDocument());
    await waitFor(() => expect(submit).toBeEnabled());

    // Unchanged draft: the replay resends the exact frozen pair (quantity 3 at
    // the ORIGINAL version 2) under the same key, without the over-custody
    // validation firing against the refreshed custody of 2.
    await user.click(submit);
    await waitFor(() => expect(inputs).toHaveLength(2));
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
    expect(inputs[0]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 3, expectedCustodyVersion: 2 }],
    });
    expect(inputs[1]).toMatchObject({
      idempotencyKey: 'return-key-1',
      items: [{ productId: 'prod-1', quantity: 3, expectedCustodyVersion: 2 }],
    });
    expect(screen.queryByText(/Cannot return 3/)).not.toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  test('a failed return that drains all custody keeps the dialog mounted with the error and a no-stock message', async () => {
    const DrainHarness = () => {
      const [custody, setCustody] = useState(DEFAULT_CUSTODY);
      return (
        <ScoutCustodySection
          unitCampaignId="uc-1"
          scoutCustody={custody}
          products={DEFAULT_PRODUCTS}
          roster={DEFAULT_ROSTER}
          onChanged={() =>
            setCustody((previous) =>
              previous.map((row) => (row.profileId === 'profile-1' ? { ...row, withScoutQty: 0 } : row)),
            )
          }
        />
      );
    };
    render(
      <MockedProvider mocks={[returnErrorMock]}>
        <DrainHarness />
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(returnStockButtons()[0] as HTMLElement);
    const dialog = await screen.findByRole('dialog');
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    const submit = within(dialog).getByRole('button', { name: /^return to unit stock$/i });
    await user.click(submit);

    // The write fails; its onChanged refresh drains all of Alice's custody to 0.
    await waitFor(() => expect(within(dialog).getByText('return refused')).toBeInTheDocument());

    // The dialog stays mounted (not silently unmounted) with the error alert and
    // a concise no-stock message, and the submit button disabled.
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(within(dialog).getByText('This scout no longer has any stock in custody.')).toBeInTheDocument();
    expect(submit).toBeDisabled();
    // The section-level fallback Alert must not double-render while the dialog is open.
    expect(screen.getAllByRole('alert')).toHaveLength(1);
  });

  test('a pending onChanged refresh keeps the Return button disabled until it resolves', async () => {
    let resolveRefresh: (() => void) | undefined;
    const refreshPromise = new Promise<void>((resolve) => {
      resolveRefresh = resolve;
    });
    const onChanged = vi.fn(() => refreshPromise);
    renderSection(DEFAULT_CUSTODY, [returnErrorMock], onChanged);

    const { user, dialog } = await openReturnDialog(0);
    await user.type(returnQuantityField(dialog, 'Popcorn'), '2');
    await user.click(within(dialog).getByRole('button', { name: /^return to unit stock$/i }));

    // The write fails; the mutation settles but the pending onChanged refresh
    // must hold the Return button disabled so a retry cannot submit a stale
    // expectedCustodyVersion.
    await waitFor(() => expect(within(dialog).getByText('return refused')).toBeInTheDocument());
    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: /^return to unit stock$/i })).toBeDisabled();
    });

    await act(async () => {
      resolveRefresh?.();
    });
    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: /^return to unit stock$/i })).toBeEnabled();
    });
  });
});
