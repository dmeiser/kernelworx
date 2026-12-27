/**
 * Tests for EventFinalizationSection (Show & Sell, slice 5).
 *
 * Covers the status info alerts (SCHEDULED/ACTIVE/CANCELLED), the ENDED
 * workspace (summary tiles, blocking reasons, the return reconciliation table
 * with its validation gate, the cash reconciliation form with its signed
 * adjustment and discrepancy rules, and the Scout split preview with rounding
 * assignment), the three-way $100 rounding flow (block, draft save, assign,
 * finalize with AUTOMATIC_ALLOCATION_REDUCTION warnings), the finalized view
 * (approved snapshot or its absence) with the reopen dialog (required reason,
 * cancel, mutation error), the finalization history with all three status
 * chips and suspension metadata, and the mutation error alerts with dismissal.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { EventFinalizationSection } from '../../../src/components/showSell/EventFinalizationSection';
import {
  FINALIZE_SHOW_AND_SELL,
  REOPEN_SHOW_AND_SELL,
  UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
} from '../../../src/lib/showAndSellGraphql';
import type {
  GqlShowAndSellDatasetQuery,
  GqlShowAndSellSignupFieldsFragment,
} from '../../../src/types';

// Fixed idempotency key so the captured mutation inputs are deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];
type EventRow = DatasetRow['event'];
type PreviewRow = DatasetRow['finalizationPreview'];
type CreditRow = PreviewRow['scoutPreviews'][number];
type ExpectedReturnRow = PreviewRow['expectedReturns'][number];
type FinalizationRow = DatasetRow['finalizations'][number];
type WarningRow = DatasetRow['finalizations'][number]['warnings'][number];
type SignupRow = GqlShowAndSellSignupFieldsFragment;
type PaymentMethodRow = DatasetRow['unitPaymentMethods'][number];

/** One scout credit row (preview or history share the shape); overrides replace fields. */
const makeScout = (overrides: Partial<CreditRow> = {}): CreditRow => ({
  __typename: 'FinalizationScoutCredit',
  profileId: 'profile-1',
  sellerName: 'Ada Scout',
  campaignId: 'camp-1',
  actualMinutes: 60,
  baseShareCents: 0,
  roundingCents: 0,
  totalCreditCents: 0,
  ...overrides,
});

/** The default three-scout roster: Ada (60 min), an unnamed profile-2 (30 min), Casey (90 min). */
const DEFAULT_SCOUTS: CreditRow[] = [
  makeScout(),
  makeScout({ profileId: 'profile-2', sellerName: null, actualMinutes: 30 }),
  makeScout({ profileId: 'profile-3', sellerName: 'Casey Scout', actualMinutes: 90 }),
];

/** One expected return line; overrides replace fields. */
const makeExpectedReturn = (overrides: Partial<ExpectedReturnRow> = {}): ExpectedReturnRow => ({
  __typename: 'FinalizationExpectedReturn',
  productId: 'prod-1',
  productName: 'Popcorn',
  expectedReturnQty: 2,
  ...overrides,
});

/**
 * The default dry-run preview: a $100 pool split three ways (floor $33.33 each,
 * 1 unassigned cent) with $100 calculated expected cash.
 */
const makePreview = (overrides: Partial<PreviewRow> = {}): PreviewRow => ({
  __typename: 'ShowAndSellFinalizationPreview',
  wholePoolCents: 10000,
  calculatedExpectedCashCents: 10000,
  splitMethod: 'EQUAL',
  totalConfirmedMinutes: 180,
  unassignedCents: 1,
  openWeOweCount: 0,
  canFinalize: true,
  blockingReasons: [],
  expectedReturns: [makeExpectedReturn()],
  scoutPreviews: DEFAULT_SCOUTS,
  ...overrides,
});

/** One Show & Sell event; overrides replace individual fields. ENDED by default. */
const makeEvent = (overrides: Partial<EventRow> = {}): EventRow => ({
  __typename: 'ShowAndSell',
  showAndSellId: 'ss-1',
  unitId: 'unit-1',
  unitCampaignId: 'uc-1',
  locationName: 'Community Center',
  address: null,
  startAt: '2026-03-01T09:00:00.000Z',
  endAt: '2026-03-01T17:00:00.000Z',
  status: 'ENDED',
  effectiveStatus: 'ENDED',
  splitMethod: 'EQUAL',
  weOweEnabled: false,
  productIds: ['prod-1'],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 3,
  createdAt: '2026-02-01T00:00:00.000Z',
  updatedAt: '2026-02-02T00:00:00.000Z',
  roundingDraft: [],
  slots: [],
  ...overrides,
});

/** One approved finalization record; overrides replace individual fields. */
const makeFinalization = (overrides: Partial<FinalizationRow> = {}): FinalizationRow => ({
  __typename: 'ShowAndSellFinalization',
  finalizationId: 'fin-1',
  showAndSellId: 'ss-1',
  unitCampaignId: 'uc-1',
  versionNumber: 1,
  status: 'APPROVED',
  previousFinalizationId: null,
  sourceEventVersion: 3,
  wholePoolCents: 10000,
  splitMethod: 'EQUAL',
  saleCount: 2,
  totalConfirmedMinutes: 180,
  approvedByAccountId: 'admin-1',
  approvedAt: '2026-03-02T10:00:00.000Z',
  suspendedByAccountId: null,
  suspendedAt: null,
  suspensionReason: null,
  cash: {
    __typename: 'FinalizationCashSummary',
    calculatedExpectedCashCents: 10000,
    manualAdjustmentCents: 0,
    manualAdjustmentReason: null,
    adjustedExpectedCashCents: 10000,
    actualCashCents: 10000,
    discrepancyCents: 0,
    discrepancyExplanation: null,
  },
  returnLines: [
    {
      __typename: 'FinalizationReturnLine',
      productId: 'prod-1',
      productName: 'Popcorn',
      expectedReturnQty: 2,
      actualReturnQty: 2,
      varianceQty: 0,
      reason: null,
    },
  ],
  credits: [
    makeScout({ baseShareCents: 3333, roundingCents: 0, totalCreditCents: 3333 }),
    makeScout({ profileId: 'profile-2', sellerName: null, baseShareCents: 3333, totalCreditCents: 3333 }),
    makeScout({ profileId: 'profile-3', sellerName: 'Casey Scout', baseShareCents: 3334, totalCreditCents: 3334 }),
  ],
  warnings: [],
  ...overrides,
});

/** One allocation warning; overrides replace individual fields. */
const makeWarning = (overrides: Partial<WarningRow> = {}): WarningRow => ({
  __typename: 'AllocationWarning',
  code: 'AUTOMATIC_ALLOCATION_REDUCTION',
  productId: 'prod-1',
  productName: 'Popcorn',
  sellableKernelQty: 10,
  totalAssignedQty: 12,
  overageQty: 2,
  message: 'Assigned 12 kernels but only 10 are sellable; reduced to 10.',
  ...overrides,
});

/** One signup row (the dataset fixture only needs it to satisfy the type). */
const makeSignup = (overrides: Partial<SignupRow> = {}): SignupRow => ({
  __typename: 'ShowAndSellSignup',
  showAndSellId: 'ss-1',
  slotId: 'slot-1',
  unitCampaignId: 'uc-1',
  profileId: 'profile-1',
  sellerName: 'Ada Scout',
  campaignId: 'camp-1',
  status: 'ACTIVE',
  actualMinutes: 60,
  confirmedByAccountId: null,
  confirmedAt: null,
  version: 1,
  createdAt: '2026-02-01T00:00:00.000Z',
  updatedAt: '2026-02-02T00:00:00.000Z',
  ...overrides,
});

/** One payment-method summary row (the dataset fixture only needs it to satisfy the type). */
const makePaymentMethod = (overrides: Partial<PaymentMethodRow> = {}): PaymentMethodRow => ({
  __typename: 'UnitPaymentMethodSummary',
  paymentMethodId: 'pm-1',
  displayName: 'Cash',
  isBuiltIn: true,
  isActive: true,
  hasQrCode: false,
  ...overrides,
});

/** The full dataset row: every required field, with the fixtures above as defaults. */
const makeDataset = (overrides: Partial<DatasetRow> = {}): DatasetRow => ({
  __typename: 'ShowAndSellDataset',
  unitId: 'unit-1',
  unitDisplayName: 'Camp Council',
  unitTimezone: 'America/New_York',
  unitCampaignId: 'uc-1',
  campaignName: 'Spring Show',
  campaignYear: 2026,
  catalogId: 'cat-1',
  catalogProducts: [],
  unitPaymentMethods: [makePaymentMethod()],
  event: makeEvent(),
  allocations: [],
  signups: [makeSignup()],
  sales: [],
  weOweObligations: [],
  finalizationPreview: makePreview(),
  finalizations: [],
  selectedFinalization: null,
  ...overrides,
});

/** Captured mutation inputs, reset between tests. */
let capturedFinalizeInput: Record<string, unknown> | undefined;
let capturedDraftInput: Record<string, unknown> | undefined;
let capturedReopenInput: Record<string, unknown> | undefined;

/** The finalize mock: captures the input and returns the given event/finalization/warnings. */
const finalizeMock = (warnings: WarningRow[] = []): MockedResponse => ({
  request: {
    query: FINALIZE_SHOW_AND_SELL,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedFinalizeInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      finalizeShowAndSell: {
        __typename: 'FinalizeShowAndSellResult',
        event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
        finalization: makeFinalization(),
        warnings,
        positions: [],
      },
    },
  },
});

const finalizeErrorMock: MockedResponse = {
  request: { query: FINALIZE_SHOW_AND_SELL, variables: () => true },
  error: new Error('finalize refused'),
};

/** The rounding-draft mock: captures the input and returns the updated event. */
const draftMock = (): MockedResponse => ({
  request: {
    query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedDraftInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      updateShowAndSellRoundingDraft: makeEvent({
        roundingDraft: [{ __typename: 'RoundingAssignment', profileId: 'profile-3', cents: 1 }],
      }),
    },
  },
});

const draftErrorMock: MockedResponse = {
  request: { query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT, variables: () => true },
  error: new Error('draft refused'),
};

/** The reopen mock: captures the input and returns the reopened event and finalization. */
const reopenMock = (): MockedResponse => ({
  request: {
    query: REOPEN_SHOW_AND_SELL,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedReopenInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      reopenShowAndSell: {
        __typename: 'ReopenShowAndSellResult',
        event: makeEvent({ status: 'REOPENED', effectiveStatus: 'REOPENED' }),
        finalization: makeFinalization({ status: 'SUPERSEDED' }),
      },
    },
  },
});

const reopenErrorMock: MockedResponse = {
  request: { query: REOPEN_SHOW_AND_SELL, variables: () => true },
  error: new Error('reopen refused'),
};

/** Renders the section with the given dataset and mocks; returns the harness. */
const renderSection = (
  dataset: DatasetRow = makeDataset(),
  mocks: MockedResponse[] = [],
  onChanged = vi.fn(),
) => {
  const result = render(
    <MockedProvider mocks={mocks}>
      <EventFinalizationSection dataset={dataset} onChanged={onChanged} />
    </MockedProvider>,
  );
  return { ...result, onChanged };
};

/** Dismisses the currently visible error alert and waits for it to disappear. */
const dismissError = async (user: ReturnType<typeof userEvent.setup>) => {
  const alert = screen.getByRole('alert');
  await user.click(within(alert).getByRole('button'));
  await waitFor(() => {
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
};

/** The Finalize Show & Sell button. */
const finalizeButton = (): HTMLElement =>
  screen.getByRole('button', { name: /^Finalize Show & Sell$/ });

/** The Save Rounding Draft button. */
const draftButton = (): HTMLElement =>
  screen.getByRole('button', { name: /^Save Rounding Draft$/ });

/** Types a raw draft into a labelled text input (fireEvent keeps the raw value). */
const typeInto = (labelText: string | RegExp, value: string): void => {
  fireEvent.change(screen.getByLabelText(labelText), { target: { value } });
};

/** A two-scout preview: a $100 pool split evenly (no rounding cents left over). */
const TWO_SCOUT_PREVIEW = makePreview({
  scoutPreviews: [makeScout(), makeScout({ profileId: 'profile-2', sellerName: null, actualMinutes: 30 })],
  unassignedCents: 0,
});

/** A TIME_WORKED preview: a $60 pool across 60/30/90 minutes (exactly placed). */
const TIME_WORKED_PREVIEW = makePreview({
  splitMethod: 'TIME_WORKED',
  wholePoolCents: 6000,
  calculatedExpectedCashCents: 6000,
  unassignedCents: 0,
});

describe('EventFinalizationSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedFinalizeInput = undefined;
    capturedDraftInput = undefined;
    capturedReopenInput = undefined;
  });

  test('shows the scheduled info alert and no finalization workspace', () => {
    renderSection(makeDataset({ event: makeEvent({ status: 'SCHEDULED', effectiveStatus: 'SCHEDULED' }) }));

    expect(screen.getByText('Show & Sell Finalization')).toBeInTheDocument();
    expect(screen.getByText('Finalization opens once the Show & Sell ends.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Finalize Show & Sell$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Save Rounding Draft$/ })).not.toBeInTheDocument();
    expect(screen.queryByText('Finalization History')).not.toBeInTheDocument();
  });

  test('shows the active info alert', () => {
    renderSection(makeDataset({ event: makeEvent({ status: 'ACTIVE', effectiveStatus: 'ACTIVE' }) }));

    expect(screen.getByText('Finalization opens once the Show & Sell ends.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Finalize Show & Sell$/ })).not.toBeInTheDocument();
  });

  test('shows the cancelled info alert and no finalization workspace', () => {
    renderSection(
      makeDataset({ event: makeEvent({ status: 'CANCELLED', effectiveStatus: 'CANCELLED', cancellationReason: 'Storm' }) }),
    );

    expect(screen.getByText('This Show & Sell was cancelled and cannot be finalized.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Finalize Show & Sell$/ })).not.toBeInTheDocument();
  });

  test('lists the blocking reasons above the reconciliation workspace', () => {
    renderSection(
      makeDataset({
        finalizationPreview: makePreview({
          blockingReasons: ['Open we-owe obligations must be closed', 'Returns must be reconciled'],
        }),
      }),
    );

    expect(screen.getByText('Blocking reasons')).toBeInTheDocument();
    expect(screen.getByText('Open we-owe obligations must be closed')).toBeInTheDocument();
    expect(screen.getByText('Returns must be reconciled')).toBeInTheDocument();
    expect(finalizeButton()).toBeInTheDocument();
  });

  test('renders the tiles, return row, cash form, and split preview for an ENDED event', () => {
    renderSection();

    // Summary tiles.
    expect(screen.getByRole('heading', { name: 'Show & Sell Finalization' })).toBeInTheDocument();
    expect(screen.getByText('Whole-Event Pool')).toBeInTheDocument();
    expect(screen.getAllByText('$100.00')).toHaveLength(2);
    expect(screen.getByText('Split Method')).toBeInTheDocument();
    expect(screen.getByText('Equal Split')).toBeInTheDocument();
    expect(screen.getByText('Confirmed Minutes')).toBeInTheDocument();
    expect(screen.getByText('180')).toBeInTheDocument();
    expect(screen.getByText('Open We Owe')).toBeInTheDocument();

    // The return row seeds the expected quantity and shows no variance.
    expect(screen.getByLabelText('Actual Return for Popcorn')).toHaveValue(2);
    expect(screen.queryByLabelText('Variance Reason for Popcorn')).not.toBeInTheDocument();

    // The cash form seeds the calculated cash and shows no discrepancy.
    expect(screen.getByRole('heading', { name: 'Cash Reconciliation' })).toBeInTheDocument();
    expect(screen.getByText('Calculated Expected Cash: $100.00')).toBeInTheDocument();
    expect(screen.getByText('Adjusted Expected Cash: $100.00')).toBeInTheDocument();
    expect(screen.getByText('Cash Discrepancy: $0.00')).toBeInTheDocument();
    expect(screen.getByLabelText('Manual Cash Adjustment ($)')).toHaveValue('0.00');
    expect(screen.getByLabelText('Actual Cash Counted ($)')).toHaveValue('100.00');

    // The split preview floors $100 three ways and leaves 1 unassigned cent.
    const splitTable = screen.getByRole('table', { name: 'Scout split preview and rounding assignment' });
    expect(within(splitTable).getByText('Ada Scout')).toBeInTheDocument();
    expect(within(splitTable).getByText('profile-2')).toBeInTheDocument();
    expect(within(splitTable).getByText('Casey Scout')).toBeInTheDocument();
    expect(screen.getAllByText('$33.33')).toHaveLength(6);
    expect(screen.getByText('1 unassigned cent(s) remaining')).toBeInTheDocument();
    expect(screen.getByLabelText('Rounding Cents for Ada Scout')).toHaveValue(null);
    expect(screen.getByLabelText('Rounding Cents for profile-2')).toHaveValue(null);
    expect(screen.getByLabelText('Rounding Cents for Casey Scout')).toHaveValue(null);

    // Both actions are available (finalize is never disabled for unassigned cents).
    expect(draftButton()).toBeEnabled();
    expect(finalizeButton()).toBeEnabled();
  });

  test('splits a $60 pool by actual time worked and finalizes with no rounding inputs', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(makeDataset({ finalizationPreview: TIME_WORKED_PREVIEW }), [finalizeMock()]);

    expect(screen.getByText('Split by Actual Time Worked')).toBeInTheDocument();
    expect(screen.getAllByText('$60.00')).toHaveLength(2);

    // 6000 cents over 60/30/90 minutes lands exactly: $20/$10/$30 as base and total.
    expect(screen.getAllByText('$20.00')).toHaveLength(2);
    expect(screen.getAllByText('$10.00')).toHaveLength(2);
    expect(screen.getAllByText('$30.00')).toHaveLength(2);

    // No rounding inputs and no assignment status line when nothing is unassigned.
    expect(screen.queryByLabelText(/^Rounding Cents for/)).not.toBeInTheDocument();
    expect(screen.queryByText(/unassigned cent/)).not.toBeInTheDocument();
    expect(screen.queryByText('All rounding cents assigned')).not.toBeInTheDocument();

    // The cash form seeds the worked pool's calculated cash.
    expect(screen.getByLabelText('Actual Cash Counted ($)')).toHaveValue('60.00');

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(capturedFinalizeInput).toBeDefined();
    });
    expect(capturedFinalizeInput).toEqual({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
      returns: [{ productId: 'prod-1', actualReturnQty: 2, reason: null }],
      actualCashCents: 6000,
      manualCashAdjustmentCents: 0,
      manualCashAdjustmentReason: null,
      cashDiscrepancyExplanation: null,
      roundingAssignments: [],
    });
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('requires a variance reason when the actual return differs, then finalizes', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset({ finalizationPreview: TWO_SCOUT_PREVIEW }),
      [finalizeMock()],
    );

    // A one-unit shortfall surfaces the variance and reveals the reason input.
    typeInto('Actual Return for Popcorn', '1');
    expect(screen.getByText('-1')).toBeInTheDocument();
    expect(screen.getByLabelText('Variance Reason for Popcorn')).toBeInTheDocument();

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('Variance Reason for Popcorn is required when the actual quantity differs from expected.'),
      ).toBeInTheDocument();
    });
    expect(capturedFinalizeInput).toBeUndefined();
    await dismissError(user);

    typeInto('Variance Reason for Popcorn', 'Customer changed their mind');
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedFinalizeInput).toEqual({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
      returns: [{ productId: 'prod-1', actualReturnQty: 1, reason: 'Customer changed their mind' }],
      actualCashCents: 10000,
      manualCashAdjustmentCents: 0,
      manualCashAdjustmentReason: null,
      cashDiscrepancyExplanation: null,
      roundingAssignments: [],
    });
  });

  test('rejects a non-whole actual return with the whole-number message', async () => {
    const user = userEvent.setup();
    renderSection(makeDataset());

    // A number input sanitizes junk to an empty draft, which is not a whole number.
    typeInto('Actual Return for Popcorn', 'abc');
    expect(screen.getByText('-2')).toBeInTheDocument();

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(screen.getByText('Actual Return for Popcorn must be a whole number.')).toBeInTheDocument();
    });
    expect(capturedFinalizeInput).toBeUndefined();
  });

  test('rejects an invalid signed cash adjustment amount', async () => {
    const user = userEvent.setup();
    renderSection(makeDataset());

    // The invalid draft counts as 0 for display, so the adjusted cash stays $100.00.
    typeInto('Manual Cash Adjustment ($)', '+abc');
    expect(screen.getByText('Adjusted Expected Cash: $100.00')).toBeInTheDocument();

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(screen.getByText('Manual Cash Adjustment ($) must be a valid dollar amount.')).toBeInTheDocument();
    });
    expect(capturedFinalizeInput).toBeUndefined();
  });

  test('rejects an invalid counted cash amount and shows the zeroed discrepancy', async () => {
    const user = userEvent.setup();
    renderSection(makeDataset());

    // The invalid counted draft counts as 0, so the discrepancy is the full pool.
    typeInto('Actual Cash Counted ($)', 'abc');
    expect(screen.getByText('Cash Discrepancy: -$100.00')).toBeInTheDocument();

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(screen.getByText('Actual Cash Counted ($) must be a valid dollar amount.')).toBeInTheDocument();
    });
    expect(capturedFinalizeInput).toBeUndefined();
  });

  test('walks the positive cash adjustment through its required reasons and finalizes', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset({ finalizationPreview: TWO_SCOUT_PREVIEW }),
      [finalizeMock()],
    );

    // A signed +$10.00 adjustment raises the expected cash to $110.00.
    typeInto('Manual Cash Adjustment ($)', '+10.00');
    expect(screen.getByText('Adjusted Expected Cash: $110.00')).toBeInTheDocument();
    expect(screen.getByText('Cash Discrepancy: -$10.00')).toBeInTheDocument();

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('Adjustment Reason is required when the cash adjustment is not zero.'),
      ).toBeInTheDocument();
    });
    await dismissError(user);

    typeInto('Adjustment Reason', 'Register found extra cash');
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('Discrepancy Explanation is required when the cash discrepancy is not zero.'),
      ).toBeInTheDocument();
    });
    await dismissError(user);

    typeInto('Discrepancy Explanation', 'Counted mid-shift');
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedFinalizeInput).toEqual({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
      returns: [{ productId: 'prod-1', actualReturnQty: 2, reason: null }],
      actualCashCents: 10000,
      manualCashAdjustmentCents: 1000,
      manualCashAdjustmentReason: 'Register found extra cash',
      cashDiscrepancyExplanation: 'Counted mid-shift',
      roundingAssignments: [],
    });
  });

  test('captures a negative cash adjustment with its discrepancy explanation', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset({ finalizationPreview: TWO_SCOUT_PREVIEW }),
      [finalizeMock()],
    );

    // A signed -$1.00 adjustment lowers the expected cash to $99.00.
    typeInto('Manual Cash Adjustment ($)', '-1.00');
    expect(screen.getByText('Adjusted Expected Cash: $99.00')).toBeInTheDocument();
    expect(screen.getByText('Cash Discrepancy: $1.00')).toBeInTheDocument();

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('Adjustment Reason is required when the cash adjustment is not zero.'),
      ).toBeInTheDocument();
    });
    await dismissError(user);

    typeInto('Adjustment Reason', 'Bank deposit pending');
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('Discrepancy Explanation is required when the cash discrepancy is not zero.'),
      ).toBeInTheDocument();
    });
    await dismissError(user);

    typeInto('Discrepancy Explanation', 'Deposit arrives tomorrow');
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedFinalizeInput).toMatchObject({
      manualCashAdjustmentCents: -100,
      manualCashAdjustmentReason: 'Bank deposit pending',
      cashDiscrepancyExplanation: 'Deposit arrives tomorrow',
    });
  });

  test('captures a counted-cash shortfall with its explanation', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset({ finalizationPreview: TWO_SCOUT_PREVIEW }),
      [finalizeMock()],
    );

    // Counting $34.00 against $100.00 expected leaves a -$66.00 discrepancy.
    typeInto('Actual Cash Counted ($)', '34.00');
    expect(screen.getByText('Cash Discrepancy: -$66.00')).toBeInTheDocument();

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('Discrepancy Explanation is required when the cash discrepancy is not zero.'),
      ).toBeInTheDocument();
    });
    await dismissError(user);

    typeInto('Discrepancy Explanation', 'Register short at close');
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedFinalizeInput).toMatchObject({
      actualCashCents: 3400,
      manualCashAdjustmentCents: 0,
      manualCashAdjustmentReason: null,
      cashDiscrepancyExplanation: 'Register short at close',
    });
  });

  test('surfaces a refused finalize mutation with a dismissible alert', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset({ finalizationPreview: TWO_SCOUT_PREVIEW }),
      [finalizeErrorMock],
    );

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(screen.getByText('finalize refused')).toBeInTheDocument();
    });
    expect(rendered.onChanged).not.toHaveBeenCalled();

    await dismissError(user);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('blocks finalize until the last rounding cent is assigned, saves the draft, and finalizes with warnings', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset(),
      [finalizeMock([makeWarning()]), draftMock()],
    );

    // The three-way $100 split leaves exactly one cent unassigned.
    expect(screen.getByText('1 unassigned cent(s) remaining')).toBeInTheDocument();
    expect(finalizeButton()).toBeEnabled();

    // Finalize is not disabled, but clicking it refuses the incomplete draft.
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('1 unassigned cent(s) remain; assign all rounding cents before finalizing'),
      ).toBeInTheDocument();
    });
    expect(capturedFinalizeInput).toBeUndefined();
    await dismissError(user);

    // Assigning Casey the last cent completes the split.
    typeInto('Rounding Cents for Casey Scout', '1');
    expect(screen.getByText('All rounding cents assigned')).toBeInTheDocument();
    expect(screen.getAllByText('$33.34')).toHaveLength(1);

    // The draft save persists the assignments and refreshes the dataset.
    await user.click(draftButton());
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedDraftInput).toEqual({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
      roundingAssignments: [
        { profileId: 'profile-1', cents: 0 },
        { profileId: 'profile-2', cents: 0 },
        { profileId: 'profile-3', cents: 1 },
      ],
    });

    // Over-assigning exceeds the unassigned cents and blocks finalize.
    typeInto('Rounding Cents for Casey Scout', '2');
    expect(screen.getByText('Rounding assignments exceed unassigned cents')).toBeInTheDocument();
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('Rounding assignments exceed unassigned cents by 1 cent(s).'),
      ).toBeInTheDocument();
    });
    await dismissError(user);

    // Back to a complete assignment: finalize succeeds and surfaces the warnings.
    typeInto('Rounding Cents for Casey Scout', '1');
    await user.click(finalizeButton());
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByText('Finalization warnings')).toBeInTheDocument();
    expect(
      screen.getByText('AUTOMATIC_ALLOCATION_REDUCTION: Assigned 12 kernels but only 10 are sellable; reduced to 10.'),
    ).toBeInTheDocument();
    expect(capturedFinalizeInput).toMatchObject({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      actualCashCents: 10000,
      roundingAssignments: [
        { profileId: 'profile-1', cents: 0 },
        { profileId: 'profile-2', cents: 0 },
        { profileId: 'profile-3', cents: 1 },
      ],
    });
  });

  test('hydrates the rounding inputs from the saved event draft and finalizes with them', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset({
        event: makeEvent({
          roundingDraft: [{ __typename: 'RoundingAssignment', profileId: 'profile-3', cents: 1 }],
        }),
      }),
      [finalizeMock()],
    );

    // The saved draft seeds Casey's input and completes the assignment.
    expect(screen.getByLabelText('Rounding Cents for Casey Scout')).toHaveValue(1);
    expect(screen.getByLabelText('Rounding Cents for Ada Scout')).toHaveValue(null);
    expect(screen.getByText('All rounding cents assigned')).toBeInTheDocument();

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedFinalizeInput).toMatchObject({
      roundingAssignments: [
        { profileId: 'profile-1', cents: 0 },
        { profileId: 'profile-2', cents: 0 },
        { profileId: 'profile-3', cents: 1 },
      ],
    });
  });

  test('surfaces a refused rounding-draft save with a dismissible alert', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(makeDataset(), [draftErrorMock]);

    await user.click(draftButton());
    await waitFor(() => {
      expect(screen.getByText('draft refused')).toBeInTheDocument();
    });
    expect(rendered.onChanged).not.toHaveBeenCalled();

    await dismissError(user);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('renders the approved snapshot with its cash, returns, credits, and warnings', () => {
    renderSection(
      makeDataset({
        event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
        selectedFinalization: makeFinalization({ warnings: [makeWarning()] }),
      }),
    );

    expect(screen.getByText('Version 1')).toBeInTheDocument();
    expect(screen.getByText('APPROVED')).toBeInTheDocument();
    expect(screen.getByText('Approved at 2026-03-02T10:00:00.000Z by admin-1')).toBeInTheDocument();
    expect(screen.getByText('Whole-Event Pool: $100.00')).toBeInTheDocument();
    expect(screen.getByText('Calculated Expected Cash: $100.00')).toBeInTheDocument();
    expect(screen.getByText('Manual Adjustment: $0.00')).toBeInTheDocument();
    expect(screen.getByText('Adjusted Expected Cash: $100.00')).toBeInTheDocument();
    expect(screen.getByText('Actual Cash Counted: $100.00')).toBeInTheDocument();
    expect(screen.getByText('Cash Discrepancy: $0.00')).toBeInTheDocument();
    expect(screen.getByText('—')).toBeInTheDocument();
    expect(screen.getAllByText('$33.34')).toHaveLength(2);
    expect(screen.getByText('Finalization warnings')).toBeInTheDocument();
    expect(
      screen.getByText(
        'AUTOMATIC_ALLOCATION_REDUCTION: Assigned 12 kernels but only 10 are sellable; reduced to 10.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Reopen Show & Sell$/ })).toBeInTheDocument();

    // No status notice and no reconciliation workspace for a finalized event.
    expect(screen.queryByText(/Finalization opens/)).not.toBeInTheDocument();
    expect(screen.queryByText(/cancelled and cannot be finalized/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Finalize Show & Sell$/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Actual Return for Popcorn')).not.toBeInTheDocument();
  });

  test('reports the missing approved snapshot for a finalized event and still allows reopening', () => {
    renderSection(makeDataset({ event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }) }));

    expect(screen.getByText('No approved finalization snapshot is available.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Reopen Show & Sell$/ })).toBeInTheDocument();
  });

  test('reopens through the dialog with a required reason', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset({
        event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
        selectedFinalization: makeFinalization(),
      }),
      [reopenMock()],
    );

    await user.click(screen.getByRole('button', { name: /^Reopen Show & Sell$/ }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Reopen Show & Sell')).toBeInTheDocument();
    expect(screen.getByLabelText(/^Reopen Reason/)).toBeInTheDocument();

    // An empty reason is refused inside the dialog.
    await user.click(screen.getByRole('button', { name: /^Reopen Event$/ }));
    await waitFor(() => {
      expect(screen.getByText('A reason is required to reopen a Show & Sell.')).toBeInTheDocument();
    });
    expect(capturedReopenInput).toBeUndefined();
    await dismissError(user);

    typeInto(/^Reopen Reason/, 'Needed to correct a sale');
    await user.click(screen.getByRole('button', { name: /^Reopen Event$/ }));
    await waitFor(() => {
      expect(rendered.onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedReopenInput).toEqual({
      showAndSellId: 'ss-1',
      reason: 'Needed to correct a sale',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  test('closes the reopen dialog on cancel and keeps it open on a refused reopen', async () => {
    const user = userEvent.setup();
    const rendered = renderSection(
      makeDataset({
        event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
        selectedFinalization: makeFinalization(),
      }),
      [reopenErrorMock],
    );

    await user.click(screen.getByRole('button', { name: /^Reopen Show & Sell$/ }));
    await screen.findByRole('dialog');
    await user.click(screen.getByRole('button', { name: /^Cancel$/ }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedReopenInput).toBeUndefined();

    await user.click(screen.getByRole('button', { name: /^Reopen Show & Sell$/ }));
    const dialog = await screen.findByRole('dialog');
    typeInto(/^Reopen Reason/, 'Needed to correct a sale');
    await user.click(screen.getByRole('button', { name: /^Reopen Event$/ }));
    await waitFor(() => {
      expect(within(dialog).getByText('reopen refused')).toBeInTheDocument();
    });
    expect(rendered.onChanged).not.toHaveBeenCalled();
    // The dialog stays open so the reason can be corrected, and the error is dismissible inside it.
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.click(within(within(dialog).getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(within(dialog).queryByText('reopen refused')).not.toBeInTheDocument();
    });
  });

  test('renders every finalization history version with its chips and metadata', () => {
    renderSection(
      makeDataset({
        event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
        finalizations: [
          makeFinalization({
            finalizationId: 'fin-1',
            versionNumber: 1,
            status: 'SUSPENDED',
            suspendedAt: '2026-03-03T08:00:00.000Z',
            suspendedByAccountId: null,
            suspensionReason: 'Awaiting corrected cash count',
            cash: {
              __typename: 'FinalizationCashSummary',
              calculatedExpectedCashCents: 10000,
              manualAdjustmentCents: 1000,
              manualAdjustmentReason: 'Register found extra cash',
              adjustedExpectedCashCents: 11000,
              actualCashCents: 10500,
              discrepancyCents: -500,
              discrepancyExplanation: null,
            },
            returnLines: [
              {
                __typename: 'FinalizationReturnLine',
                productId: 'prod-1',
                productName: 'Popcorn',
                expectedReturnQty: 2,
                actualReturnQty: 1,
                varianceQty: -1,
                reason: 'Customer changed their mind',
              },
            ],
          }),
          makeFinalization({
            finalizationId: 'fin-2',
            versionNumber: 2,
            status: 'SUPERSEDED',
            approvedByAccountId: 'admin-2',
            approvedAt: '2026-03-04T09:00:00.000Z',
            cash: {
              __typename: 'FinalizationCashSummary',
              calculatedExpectedCashCents: 9000,
              manualAdjustmentCents: 0,
              manualAdjustmentReason: null,
              adjustedExpectedCashCents: 9000,
              actualCashCents: 9000,
              discrepancyCents: 0,
              discrepancyExplanation: null,
            },
            returnLines: [
              {
                __typename: 'FinalizationReturnLine',
                productId: 'prod-1',
                productName: 'Popcorn',
                expectedReturnQty: 2,
                actualReturnQty: 2,
                varianceQty: 0,
                reason: null,
              },
            ],
          }),
          makeFinalization({
            finalizationId: 'fin-3',
            versionNumber: 3,
            status: 'APPROVED',
            approvedByAccountId: 'admin-3',
            approvedAt: '2026-03-05T10:00:00.000Z',
            cash: {
              __typename: 'FinalizationCashSummary',
              calculatedExpectedCashCents: 12000,
              manualAdjustmentCents: 0,
              manualAdjustmentReason: null,
              adjustedExpectedCashCents: 12000,
              actualCashCents: 12000,
              discrepancyCents: 0,
              discrepancyExplanation: null,
            },
            returnLines: [
              {
                __typename: 'FinalizationReturnLine',
                productId: 'prod-2',
                productName: 'Lemonade',
                expectedReturnQty: 1,
                actualReturnQty: 1,
                varianceQty: 0,
                reason: null,
              },
            ],
          }),
        ],
      }),
    );

    expect(screen.getByRole('heading', { name: 'Finalization History' })).toBeInTheDocument();
    expect(screen.getByText('Version 1')).toBeInTheDocument();
    expect(screen.getByText('Version 2')).toBeInTheDocument();
    // Version 3 is APPROVED so it appears both as the fallback approved snapshot and in history.
    expect(screen.getAllByText('Version 3')).toHaveLength(2);
    expect(screen.getByText('SUSPENDED')).toBeInTheDocument();
    expect(screen.getByText('SUPERSEDED')).toBeInTheDocument();
    expect(screen.getAllByText('APPROVED')).toHaveLength(2);
    expect(screen.getByText('Approved at 2026-03-02T10:00:00.000Z by admin-1')).toBeInTheDocument();
    expect(
      screen.getByText('Suspended at 2026-03-03T08:00:00.000Z by unknown (Awaiting corrected cash count)'),
    ).toBeInTheDocument();
    expect(screen.getByText('Approved at 2026-03-04T09:00:00.000Z by admin-2')).toBeInTheDocument();
    expect(screen.getAllByText('Approved at 2026-03-05T10:00:00.000Z by admin-3')).toHaveLength(2);
    expect(screen.getByText('Manual Adjustment: $10.00 (Register found extra cash)')).toBeInTheDocument();
    expect(screen.getAllByText('Manual Adjustment: $0.00')).toHaveLength(3);
    expect(screen.getByText('Cash Discrepancy: -$5.00')).toBeInTheDocument();
    expect(screen.getAllByText('Cash Discrepancy: $0.00')).toHaveLength(3);
    expect(screen.getByText('Customer changed their mind')).toBeInTheDocument();
    expect(screen.getAllByText('—')).toHaveLength(3);
    expect(screen.getAllByText('Ada Scout')).toHaveLength(4);
    expect(screen.getAllByText('$33.34')).toHaveLength(8);
  });

  test('rejects invalid non-empty rounding inputs on draft save and finalize', async () => {
    const user = userEvent.setup();
    renderSection(makeDataset());

    typeInto('Rounding Cents for Casey Scout', '1.5');
    await user.click(draftButton());
    await waitFor(() => {
      expect(
        screen.getByText('Rounding Cents for Casey Scout must be a non-negative whole number.'),
      ).toBeInTheDocument();
    });
    expect(capturedDraftInput).toBeUndefined();
    await dismissError(user);

    await user.click(finalizeButton());
    await waitFor(() => {
      expect(
        screen.getByText('Rounding Cents for Casey Scout must be a non-negative whole number.'),
      ).toBeInTheDocument();
    });
    expect(capturedFinalizeInput).toBeUndefined();
  });

  test('disables both Save Rounding Draft and Finalize while a draft save is in flight', async () => {
    const user = userEvent.setup();
    const slowDraftMock: MockedResponse = {
      request: { query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT, variables: () => true },
      result: { data: { updateShowAndSellRoundingDraft: makeEvent() } },
      delay: Infinity,
    };
    renderSection(makeDataset(), [slowDraftMock]);

    await user.click(draftButton());
    await waitFor(() => {
      expect(draftButton()).toBeDisabled();
      expect(finalizeButton()).toBeDisabled();
    });
  });
});
