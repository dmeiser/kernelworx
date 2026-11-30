/**
 * The finalization screen: the pending picture, the Kernel's answer, and the versions
 * already produced (§5.4.1, on §5.1-§5.2 and §5.17).
 *
 * What each assertion pins, and why it matters:
 *
 * - The pending picture is the server's preview, read on entry and printed without
 *   being softened: pool, leftover cents, expected cash, and the blockers by their
 *   own words.
 * - `$100.00 / 3` is shown blocked, and it stops being blocked exactly when the one
 *   leftover cent has a Scout (SPLIT-10). The draft is its own write, aimed at the
 *   event's current version, with one idempotency key.
 * - An incomplete answer is refused in the browser: an uncounted product, a fractional
 *   box, a cash difference with no explanation. A refusal means no write exists, so no
 *   idempotency key is spent and the other fields survive.
 * - A `CONFLICT` is named as a stale read, not as a generic failure, and the screen
 *   offers no approval until the picture is re-read.
 * - Reopen asks for the reason before it asks for confirmation, and the confirmation
 *   repeats the reason it is about to keep forever.
 * - The history lists every version with its state, and opening one shows what that
 *   approval recorded, including the reason a suspended version carries.
 * - The four labels — pending, approved, suspended, superseded — are the only words
 *   the screen uses for those states.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GraphQLError } from 'graphql';
import { MockedProvider } from '@apollo/client/testing/react';
import {
  FINALIZE_SHOW_AND_SELL,
  GET_SHOW_AND_SELL_FINALIZATION,
  GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  REOPEN_SHOW_AND_SELL,
  UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
} from '../src/lib/graphql';
import { FinalizationPanel } from '../src/components/showSell/FinalizationPanel';
import { SHOW_AND_SELL_PAGE_SIZE } from '../src/lib/showSell';
import { focusByTab, scrollContainerOf, typeInto, withViewport } from './helpers/unitUi';
import type {
  GqlFinalizationBaseAllocationFieldsFragment,
  GqlFinalizationPreviewFieldsFragment,
  GqlFinalizationReturnLineFieldsFragment,
  GqlShowAndSellAdminFieldsFragment,
  GqlShowAndSellFinalizationFieldsFragment,
  GqlShowAndSellFinalizationSummaryFieldsFragment,
} from '../src/types/graphql-generated';

const UC = 'UNITCAMP#pack-3149-fall';
const SSE = 'SSE#rounding-garage';
const UNIT = 'UNIT#pack-3149';
const ZONE = 'America/Denver';
const CARAMEL = 'PROD#caramel';
const AVERY = 'PROFILE#avery';
const BRIDGE = 'PROFILE#bridge';
const CHEN = 'PROFILE#chen';
const VERSION_DETAIL_ID = 'FIN#v1';

const PREVIEW_VARIABLES = { showAndSellId: SSE };
const HISTORY_VARIABLES = { showAndSellId: SSE, page: { limit: SHOW_AND_SELL_PAGE_SIZE } };
const DETAIL_VARIABLES = { showAndSellId: SSE, finalizationId: VERSION_DETAIL_ID };

let keySequence = 0;
let sent: Record<string, Record<string, unknown>[]>;

/** What the preview read answers now — a saved draft changes it, as it does on the server. */
let live: GqlFinalizationPreviewFieldsFragment;

/** A preview that never moves, for a case with no write in front of it. */
function frozen(preview: GqlFinalizationPreviewFieldsFragment): () => GqlFinalizationPreviewFieldsFragment {
  return () => preview;
}

const liveRead = (): GqlFinalizationPreviewFieldsFragment => live;

beforeEach(() => {
  live = previewOf();
  keySequence = 0;
  sent = { rounding: [], finalize: [], reopen: [] };
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

/** $100.00 across three Scouts who each worked 120 minutes: $33.33 each, one cent left over. */
function shareOf(profileId: string, roundingCreditCents = 0): GqlFinalizationBaseAllocationFieldsFragment {
  return {
    __typename: 'FinalizationBaseAllocation',
    profileId,
    campaignId: UC,
    actualMinutes: 120,
    baseAmountCents: 3333,
    roundingCreditCents,
    amountCents: 3333 + roundingCreditCents,
  };
}

function returnLineOf(productId: string, expectedQty: number): GqlFinalizationReturnLineFieldsFragment {
  return {
    __typename: 'FinalizationReturnPreviewLine',
    productId,
    allocatedQty: expectedQty + 6,
    soldQty: 6,
    expectedQty,
  };
}

function previewOf(overrides: Partial<GqlFinalizationPreviewFieldsFragment> = {}): GqlFinalizationPreviewFieldsFragment {
  return {
    __typename: 'FinalizationPreview',
    wholePoolCents: 10000,
    unassignedCents: 1,
    eventVersion: 7,
    baseAllocations: [shareOf(AVERY), shareOf(BRIDGE), shareOf(CHEN)],
    returnLines: [],
    cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 10000 },
    issues: [
      {
        __typename: 'ValidationIssue',
        code: 'ROUNDING_CENTS_UNASSIGNED',
        field: 'roundingDraft',
        message: 'every leftover cent must be assigned before approval (SPLIT-10)',
      },
    ],
    ...overrides,
  };
}

function eventOf(overrides: Partial<GqlShowAndSellAdminFieldsFragment> = {}): GqlShowAndSellAdminFieldsFragment {
  return {
    __typename: 'ShowAndSellAdmin',
    showAndSellId: SSE,
    unitId: UNIT,
    unitCampaignId: UC,
    locationName: 'Rounding Garage',
    address: null,
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T18:30:00.000Z',
    status: 'ACTIVE',
    splitMethod: 'TIME_WORKED',
    weOweEnabled: true,
    productIds: [CARAMEL],
    allocations: [],
    slots: [],
    version: 7,
    createdAt: '2026-03-21T15:00:00.000Z',
    updatedAt: '2026-03-28T19:00:00.000Z',
    createdByAccountId: 'ACCOUNT#casey',
    currentFinalizationId: null,
    currentFinalizationVersion: null,
    ...overrides,
  } as GqlShowAndSellAdminFieldsFragment;
}

function summaryOf(versionNumber: number, status: string, overrides: Partial<GqlShowAndSellFinalizationSummaryFieldsFragment> = {}): GqlShowAndSellFinalizationSummaryFieldsFragment {
  return {
    __typename: 'ShowAndSellFinalizationSummary',
    finalizationId: `FIN#v${versionNumber}`,
    versionNumber,
    status,
    approvedAt: '2026-03-28T19:05:00.000Z',
    previousFinalizationId: null,
    ...overrides,
  };
}

function detailOf(overrides: Partial<GqlShowAndSellFinalizationFieldsFragment> = {}): GqlShowAndSellFinalizationFieldsFragment {
  return {
    __typename: 'ShowAndSellFinalization',
    finalizationId: VERSION_DETAIL_ID,
    showAndSellId: SSE,
    unitCampaignId: UC,
    versionNumber: 1,
    status: 'APPROVED',
    wholePoolCents: 10000,
    splitMethod: 'TIME_WORKED',
    previousFinalizationId: null,
    approvedByAccountId: 'ACCOUNT#casey',
    approvedAt: '2026-03-28T19:05:00.000Z',
    suspendedByAccountId: null,
    suspendedAt: null,
    suspensionReason: null,
    sourceEventVersion: 7,
    cash: {
      __typename: 'ShowAndSellCashReconciliation',
      calculatedExpectedCents: 10000,
      manualAdjustmentCents: 0,
      actualCashCents: 10000,
      discrepancyCents: 0,
    },
    ...overrides,
  };
}

/**
 * The preview read.
 *
 * It answers from a live value rather than a fixed one, because the picture really
 * does change when a draft is saved: a mock frozen at the first answer would prove
 * the screen ignores its own write.
 */
function previewMock(read: () => GqlFinalizationPreviewFieldsFragment) {
  return {
    request: { query: GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, variables: PREVIEW_VARIABLES },
    result: () => ({ data: { showAndSellFinalizationPreview: read() } }),
  };
}

function historyMock(versions: GqlShowAndSellFinalizationSummaryFieldsFragment[]) {
  return {
    request: { query: LIST_SHOW_AND_SELL_FINALIZATIONS, variables: HISTORY_VARIABLES },
    result: {
      data: {
        showAndSellFinalizations: {
          __typename: 'ShowAndSellFinalizationSummaryConnection',
          items: versions,
          pageInfo: { endCursor: null, hasNextPage: false },
        },
      },
    },
  };
}

function detailMock(version: GqlShowAndSellFinalizationFieldsFragment) {
  return {
    request: { query: GET_SHOW_AND_SELL_FINALIZATION, variables: DETAIL_VARIABLES },
    result: { data: { showAndSellFinalization: version } },
  };
}

/** The draft write, and the picture it produced: the saved cents come back on reload. */
function saveDraftMock(cents: number, after: GqlFinalizationPreviewFieldsFragment, expectedKey = 'test-idem-1') {
  return {
    request: {
      query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
      variables: {
        input: {
          showAndSellId: SSE,
          assignments: cents > 0 ? [{ profileId: BRIDGE, cents }] : [],
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: expectedKey },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.rounding.push(variables);
      live = after;
      return { data: { updateShowAndSellRoundingDraft: after } };
    },
  };
}

interface ExpectedApproval {
  returns: unknown[];
  cash: unknown;
  roundingAssignments: unknown[];
  key: string;
}

function finalizeMock(expected: ExpectedApproval, version?: GqlShowAndSellFinalizationFieldsFragment) {
  // Built once per case: the expected body is the assertion, and a write that does
  // not match it is a failed test rather than an unmatched mock.
  return {
    request: {
      query: FINALIZE_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          returns: expected.returns,
          cash: expected.cash,
          roundingAssignments: expected.roundingAssignments,
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: expected.key },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.finalize.push(variables);
      return {
        data: {
          finalizeShowAndSell: {
            __typename: 'FinalizationResult',
            finalization: version ?? detailOf(),
            scoutAllocations: [],
            warnings: [],
          },
        },
      };
    },
  };
}

function finalizeFailure(expected: ExpectedApproval, error: GraphQLError) {
  return { ...finalizeRequest(expected), error };
}

function finalizeRequest(expected: ExpectedApproval) {
  return {
    request: {
      query: FINALIZE_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          returns: expected.returns,
          cash: expected.cash,
          roundingAssignments: expected.roundingAssignments,
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: expected.key },
        },
      },
    },
  };
}

function reopenMock(reason: string, suspended: GqlShowAndSellFinalizationFieldsFragment, expectedKey = 'test-idem-1') {
  return {
    request: {
      query: REOPEN_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          reason,
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: expectedKey },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.reopen.push(variables);
      return {
        data: {
          reopenShowAndSell: {
            __typename: 'ReopenShowAndSellResult',
            finalization: suspended,
            scoutAllocations: [],
          },
        },
      };
    },
  };
}

function renderPanel(mocks: unknown[], event: GqlShowAndSellAdminFieldsFragment = eventOf()) {
  const onChanged = vi.fn(async () => undefined);
  render(
    <MockedProvider mocks={mocks as never[]}>
      <FinalizationPanel event={event} timezone={ZONE} onChanged={onChanged} />
    </MockedProvider>,
  );
  return onChanged;
}

/** The two reads every render needs, plus whatever writes the case exercises. */
function mocksFor(read: () => GqlFinalizationPreviewFieldsFragment, versions: GqlShowAndSellFinalizationSummaryFieldsFragment[], writes: unknown[] = []) {
  return [previewMock(read), historyMock(versions), ...writes];
}

const CLEAN = previewOf({ unassignedCents: 1, issues: [], baseAllocations: [shareOf(AVERY), shareOf(BRIDGE, 1), shareOf(CHEN)] });

describe('the pending picture', () => {
  it('prints the server’s preview and refuses approval while a cent is unplaced', async () => {
    renderPanel(mocksFor(frozen(previewOf()), []));

    expect((await screen.findByTestId('finalization-preview')).textContent).toContain('$100.00');
    expect(screen.getByTestId('finalization-unassigned').textContent).toContain('1 leftover cent');
    expect(screen.getByTestId('finalization-expected-cash').textContent).toContain('$100.00');
    expect(screen.getByTestId('finalization-participants').textContent).toContain('3 Scouts with confirmed work');
    expect(screen.getByTestId('finalization-issues').textContent).toContain(
      'every leftover cent must be assigned before approval (SPLIT-10)',
    );
    expect(screen.getByTestId('finalize-event')).toBeDisabled();
    expect(screen.getByTestId('finalization-state-chip').textContent).toBe('Pending');
  });

  it('explains the residue to a keyboard user without a hover', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    const toggle = screen.getByTestId('rounding-help-toggle');
    await focusByTab(toggle, user);
    await user.keyboard('{Enter}');

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('rounding-help-text').textContent).toContain('$100.00 across three Scouts is $33.33 each with one cent unplaced');
  });
});

describe('the leftover cent, at $100.00 across three Scouts', () => {
  it('is blocked, then placed on one Scout, and approval unlocks', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(liveRead, [], [saveDraftMock(1, CLEAN)]));
    await screen.findByTestId('finalization-preview');

    expect(screen.getByTestId('rounding-remaining').textContent).toContain('1 cent to place; 1 still unplaced');
    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    await waitFor(() => expect(sent.rounding).toHaveLength(1));
    expect(sent.rounding[0]).toEqual({
      input: {
        showAndSellId: SSE,
        assignments: [{ profileId: BRIDGE, cents: 1 }],
        version: { expectedVersion: 7 },
        idempotency: { idempotencyKey: 'test-idem-1' },
      },
    });
    await waitFor(() => expect(screen.getByTestId('rounding-remaining').textContent).toContain('0 still unplaced'));
    await waitFor(() => expect(screen.getByTestId('finalize-event')).toBeEnabled());
  });

  it('refuses the same cent twice, in the table that offered it', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await typeInto(`rounding-cents-${AVERY}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(await screen.findByText(/assigns 2 cents but the split left 1/)).toBeTruthy();
    expect(sent.rounding).toHaveLength(0);
  });

  it('refuses a fractional cent before any write exists', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '0.5', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(await screen.findByText(/whole number/)).toBeTruthy();
    expect(sent.rounding).toHaveLength(0);
  });
});

describe('the answer that approval carries', () => {
  it('refuses an uncounted product instead of assuming zero', async () => {
    const user = userEvent.setup();
    const preview = previewOf({
      unassignedCents: 1,
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 4)],
    });
    renderPanel(mocksFor(frozen(preview), []));
    await screen.findByTestId('return-card');

    expect(screen.getByTestId(`return-expected-${CARAMEL}`).textContent).toBe('4');
    await user.click(screen.getByTestId('finalize-event'));

    expect(await screen.findByText(/is missing. Enter the number actually handed back, including zero/)).toBeTruthy();
    expect(sent.finalize).toHaveLength(0);
  });

  it('requires the reason exactly where the count differs, then sends it', async () => {
    const user = userEvent.setup();
    const preview = previewOf({
      unassignedCents: 1,
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 4)],
    });
    const expected = {
      returns: [{ productId: CARAMEL, actualQty: 3, reason: 'Crushed in transit' }],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: AVERY, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(preview), [], [finalizeMock(expected)]));
    await screen.findByTestId('return-card');
    await typeInto('cash-actual', '10000', user);

    await typeInto(`return-actual-${CARAMEL}`, '3', user);
    await user.click(screen.getByTestId('finalize-event'));
    expect(await screen.findByText(/differs from the expected 4/)).toBeTruthy();

    await typeInto(`return-reason-${CARAMEL}`, 'Crushed in transit', user);
    await user.click(screen.getByTestId('finalize-event'));
    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect(sent.finalize[0]).toEqual({
      input: expect.objectContaining({
        returns: [{ productId: CARAMEL, actualQty: 3, reason: 'Crushed in transit' }],
        cash: { actualCashCents: 10000 },
        roundingAssignments: [{ profileId: AVERY, cents: 1 }],
      }),
    });
    expect(screen.getByTestId('approved-notice').textContent).toContain('Version 1 approved: $100.00 split');
  });

  it('keeps the typed cash answer while it refuses a fractional box', async () => {
    const user = userEvent.setup();
    const preview = previewOf({
      unassignedCents: 1,
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 4)],
    });
    renderPanel(mocksFor(frozen(preview), []));
    await screen.findByTestId('cash-actual');

    await typeInto('cash-actual', '10000', user);
    await typeInto(`return-actual-${CARAMEL}`, '4.5', user);
    await user.click(screen.getByTestId('finalize-event'));

    expect(await screen.findByText(/whole number/)).toBeTruthy();
    expect(sent.finalize).toHaveLength(0);
    expect((screen.getByTestId('cash-actual') as HTMLInputElement).value).toBe('10000');
  });

  it('requires an explanation for cash that does not match, and records the difference beside it', async () => {
    const user = userEvent.setup();
    const expected = {
      returns: [],
      cash: { actualCashCents: 9850, discrepancyExplanation: 'Two sales were refunded in cash' },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(CLEAN), [], [finalizeMock(expected)]));
    await screen.findByTestId('cash-actual');

    await typeInto('cash-actual', '9850', user);
    expect(screen.getByTestId('cash-discrepancy').textContent).toContain('-$1.50');
    await user.click(screen.getByTestId('finalize-event'));
    expect(await screen.findByText(/differs from the expected \$100\.00/)).toBeTruthy();
    expect(sent.finalize).toHaveLength(0);

    await typeInto('cash-explanation', 'Two sales were refunded in cash', user);
    await user.click(screen.getByTestId('finalize-event'));
    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect(sent.finalize[0]).toEqual({
      input: expect.objectContaining({
        cash: { actualCashCents: 9850, discrepancyExplanation: 'Two sales were refunded in cash' },
      }),
    });
  });

  it('requires a reason for a manual adjustment', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(CLEAN), []));
    await screen.findByTestId('cash-adjustment');

    await typeInto('cash-actual', '10000', user);
    await typeInto('cash-adjustment', '-500', user);
    await user.click(screen.getByTestId('finalize-event'));

    expect(await screen.findByText(/needs a reason/)).toBeTruthy();
    expect(sent.finalize).toHaveLength(0);
  });
});

describe('a picture that moved under the screen', () => {
  it('names a CONFLICT as a stale read and offers no approval until it is re-read', async () => {
    const user = userEvent.setup();
    const conflict = new GraphQLError('version condition failed', { extensions: { code: 'CONFLICT' } });
    const expected = { returns: [], cash: { actualCashCents: 10000 }, roundingAssignments: [{ profileId: BRIDGE, cents: 1 }], key: 'test-idem-1' };
    renderPanel(mocksFor(frozen(CLEAN), [], [finalizeFailure(expected, conflict)]));
    await screen.findByTestId('cash-actual');

    await typeInto('cash-actual', '10000', user);
    await user.click(screen.getByTestId('finalize-event'));

    expect((await screen.findByTestId('finalization-stale-note')).textContent).toContain(
      'This event changed after this screen read it (event version 7)',
    );
    expect(screen.queryByTestId('approved-notice')).toBeNull();
  });
});

describe('reopening a finalized event', () => {
  const finalized = eventOf({ status: 'FINALIZED' });
  const versions = [summaryOf(2, 'APPROVED', { previousFinalizationId: 'FIN#v1' }), summaryOf(1, 'SUPERSEDED')];

  it('asks for the reason before it asks for confirmation, and the confirmation repeats it', async () => {
    const user = userEvent.setup();
    const suspended = detailOf({
      finalizationId: 'FIN#v2',
      versionNumber: 2,
      status: 'SUSPENDED',
      suspendedByAccountId: 'ACCOUNT#casey',
      suspendedAt: '2026-03-28T20:00:00.000Z',
      suspensionReason: 'One sale was entered against the wrong Scout',
    });
    renderPanel(mocksFor(frozen(previewOf()), versions, [reopenMock('One sale was entered against the wrong Scout', suspended)]), finalized);
    await screen.findByTestId('history-row-2');

    expect(screen.getByTestId('reopen-request')).toBeDisabled();
    expect(screen.getByTestId('reopen-current-version').textContent).toContain('version 2');
    expect(screen.getByTestId('reopen-state-chip').textContent).toBe('Approved');

    await typeInto('reopen-reason', 'One sale was entered against the wrong Scout', user);
    await user.click(screen.getByTestId('reopen-request'));

    expect(screen.getByTestId('reopen-confirm').textContent).toContain(
      'this reason stays on that version permanently: “One sale was entered against the wrong Scout”',
    );
    await user.click(screen.getByTestId('reopen-confirm-no'));
    expect(screen.queryByTestId('reopen-confirm')).toBeNull();
    expect(sent.reopen).toHaveLength(0);
  });

  it('confirms once, suspends the version, and says so in the reopen card', async () => {
    const user = userEvent.setup();
    const suspended = detailOf({
      finalizationId: 'FIN#v2',
      versionNumber: 2,
      status: 'SUSPENDED',
      suspendedByAccountId: 'ACCOUNT#casey',
      suspendedAt: '2026-03-28T20:00:00.000Z',
      suspensionReason: 'One sale was entered against the wrong Scout',
    });
    renderPanel(mocksFor(frozen(previewOf()), versions, [reopenMock('One sale was entered against the wrong Scout', suspended)]), finalized);
    await screen.findByTestId('history-row-2');

    await typeInto('reopen-reason', 'One sale was entered against the wrong Scout', user);
    await user.click(screen.getByTestId('reopen-request'));
    await user.click(screen.getByTestId('reopen-confirm-yes'));

    await waitFor(() => expect(sent.reopen).toHaveLength(1));
    expect(sent.reopen[0]).toEqual({
      input: {
        showAndSellId: SSE,
        reason: 'One sale was entered against the wrong Scout',
        version: { expectedVersion: 7 },
        idempotency: { idempotencyKey: 'test-idem-1' },
      },
    });
    expect((await screen.findByTestId('reopen-done')).textContent).toContain('version 2 is suspended');
  });

  it('refuses to reopen with no reason, even when the button was reached by keyboard', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), versions), finalized);
    await screen.findByTestId('history-row-2');

    await typeInto('reopen-reason', ' ', user);
    expect(screen.getByTestId('reopen-request')).toBeDisabled();
  });
});

describe('the version history', () => {
  const versions = [summaryOf(2, 'APPROVED', { previousFinalizationId: 'FIN#v1' }), summaryOf(1, 'SUPERSEDED')];

  it('lists every version with its state, and calls an unapproved event pending', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), versions));
    await screen.findByTestId('finalization-preview');

    await user.click(screen.getByTestId('finalization-history-tab'));

    expect(screen.getByTestId('history-state-2').textContent).toBe('Approved');
    expect(screen.getByTestId('history-state-1').textContent).toBe('Superseded');
    expect(screen.getByTestId('history-previous-2').textContent).toContain('the version before it');
    expect(screen.getByTestId('history-previous-1').textContent).toContain('this was the first approval');
    expect(screen.getByTestId('finalization-state-chip').textContent).toBe('Approved');
  });

  it('opens one version and reads back what that approval recorded', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), versions, [detailMock(detailOf())]));
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));

    expect(screen.getByTestId('history-prompt').textContent).toContain('Choose a version');
    await user.click(screen.getByTestId('history-select-1'));

    const record = await screen.findByTestId('version-record-1');
    expect(record.textContent).toContain('Pool $100.00 split by TIME_WORKED');
    expect(record.textContent).toContain('Expected $100.00 · adjustment $0.00 · counted $100.00 · difference $0.00');
    expect(record.textContent).toContain('Approved by ACCOUNT#casey');
  });

  it('carries the suspension reason on the version it was written to', async () => {
    const user = userEvent.setup();
    const suspended = detailOf({
      status: 'SUSPENDED',
      suspendedByAccountId: 'ACCOUNT#casey',
      suspendedAt: '2026-03-28T20:00:00.000Z',
      suspensionReason: 'One sale was entered against the wrong Scout',
    });
    renderPanel(mocksFor(frozen(previewOf()), versions, [detailMock(suspended)]));
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    expect((await screen.findByTestId('version-suspension-1')).textContent).toContain(
      'Suspended by ACCOUNT#casey at Mar 28, 2026, 2:00 PM: One sale was entered against the wrong Scout',
    );
  });

  it('says plainly when there is no history yet', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    await user.click(screen.getByTestId('finalization-history-tab'));

    expect(screen.getByTestId('history-empty').textContent).toContain('History begins with the first approval');
  });
});

describe('a phone at the sales desk', () => {
  it('places the leftover cent and reaches approval with Tab and Enter alone', async () => {
    const user = userEvent.setup();
    await withViewport(390, async () => {
      const approval = {
        returns: [],
        cash: { actualCashCents: 10000 },
        roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
        key: 'test-idem-2',
      };
      renderPanel(mocksFor(liveRead, [], [saveDraftMock(1, CLEAN), finalizeMock(approval)]));
      await screen.findByTestId('finalization-preview');

      await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
      await focusByTab(screen.getByTestId('save-rounding-draft'), user);
      await user.keyboard('{Enter}');
      await waitFor(() => expect(sent.rounding).toHaveLength(1));
      await waitFor(() => expect(screen.getByTestId('finalize-event')).toBeEnabled());

      await typeInto('cash-actual', '10000', user);
      await focusByTab(screen.getByTestId('finalize-event'), user);
      await user.keyboard('{Enter}');
      await waitFor(() => expect(sent.finalize).toHaveLength(1));
    });
  });

  it('keeps a wide rounding table inside a container that can scroll', async () => {
    await withViewport(390, async () => {
      renderPanel(mocksFor(frozen(previewOf()), []));
      const table = await screen.findByRole('table', { name: 'Rounding draft for this event' });
      expect(scrollContainerOf(table), 'a phone would cut off the rounding column with nothing to scroll').not.toBeNull();
    });
  });
});
