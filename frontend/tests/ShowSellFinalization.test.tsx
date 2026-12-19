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
import { clearField, focusByTab, scrollContainerOf, typeInto, withViewport } from './helpers/unitUi';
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

function previewOf(
  overrides: Partial<GqlFinalizationPreviewFieldsFragment> = {},
): GqlFinalizationPreviewFieldsFragment {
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

function summaryOf(
  versionNumber: number,
  status: string,
  overrides: Partial<GqlShowAndSellFinalizationSummaryFieldsFragment> = {},
): GqlShowAndSellFinalizationSummaryFieldsFragment {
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

function detailOf(
  overrides: Partial<GqlShowAndSellFinalizationFieldsFragment> = {},
): GqlShowAndSellFinalizationFieldsFragment {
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
      manualAdjustmentReason: null,
      adjustedExpectedCents: 10000,
      actualCashCents: 10000,
      discrepancyCents: 0,
      discrepancyExplanation: null,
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
      // The writer commits exactly expectedVersion + 1, so the picture this write answers
      // with — and the read that follows it — are at version 8, not the 7 it conditioned on.
      const written = { ...after, eventVersion: 8 };
      live = written;
      return { data: { updateShowAndSellRoundingDraft: written } };
    },
  };
}

interface ExpectedApproval {
  returns: unknown[];
  cash: unknown;
  roundingAssignments: unknown[];
  key: string;
  /** The event version the approval is aimed at; the draft write this screen made moves it. */
  atVersion?: number;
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
          version: { expectedVersion: expected.atVersion ?? 7 },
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
function mocksFor(
  read: () => GqlFinalizationPreviewFieldsFragment,
  versions: GqlShowAndSellFinalizationSummaryFieldsFragment[],
  writes: unknown[] = [],
) {
  return [previewMock(read), historyMock(versions), ...writes];
}

const CLEAN = previewOf({
  unassignedCents: 1,
  issues: [],
  baseAllocations: [shareOf(AVERY), shareOf(BRIDGE, 1), shareOf(CHEN)],
});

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

  it('counts one Scout in the singular, because a one-Scout event is a real event', async () => {
    renderPanel(mocksFor(frozen(previewOf({ baseAllocations: [shareOf(AVERY, 1)] })), []));

    expect((await screen.findByTestId('finalization-participants')).textContent).toContain(
      '1 Scout with confirmed work',
    );
  });

  it('explains the residue for equal and time-based splits to a keyboard user without a hover', async () => {
    const user = userEvent.setup();
    renderPanel(mocksFor(frozen(previewOf()), []));
    await screen.findByTestId('finalization-preview');

    const toggle = screen.getByTestId('rounding-help-toggle');
    await focusByTab(toggle, user);
    await user.keyboard('{Enter}');

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const help = screen.getByTestId('rounding-help-text').textContent ?? '';
    expect(help).toContain('split equally or by confirmed minutes');
    expect(help).toContain('$100.00 across three equal Scouts is $33.33 each with one cent unplaced');
    expect(help).not.toContain('divided by the confirmed minutes');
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
    const expected = {
      returns: [],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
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

describe('the version the screen writes against', () => {
  it('approves against the version the displayed picture was computed for', async () => {
    // The event row and the preview are two reads. Binding the write to the event's own
    // version would let the screen print one picture and approve a newer row beside it;
    // the write names the version the picture was computed against.
    const user = userEvent.setup();
    const atNine = { ...CLEAN, eventVersion: 9 };
    const expected = {
      returns: [],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(atNine), [], [finalizeAt(9, expected)]) as unknown as never[], eventOf({ version: 7 }));
    await screen.findByTestId('finalization-preview');

    await typeInto('cash-actual', '10000', user);
    await user.click(screen.getByTestId('finalize-event'));

    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect((sent.finalize[0].input as Record<string, unknown>).version).toEqual({ expectedVersion: 9 });
  });

  it('refuses approval while the picture is older than the event it describes', async () => {
    renderPanel(mocksFor(frozen(CLEAN), []), eventOf({ version: 9 }));

    expect((await screen.findByTestId('finalization-picture-stale-note')).textContent).toContain(
      'computed against event version 7, and the event is now at version 9',
    );
    expect(screen.getByTestId('finalize-event')).toBeDisabled();
  });

  it('throws away the typed answer after a version conflict and re-keys the retry at the new version', async () => {
    const user = userEvent.setup();
    const conflict = new GraphQLError('version condition failed', { extensions: { code: 'CONFLICT' } });
    const atEight = previewOf({ eventVersion: 8, unassignedCents: 2 });
    // The refusal re-reads the picture, so this case hands the read a second answer: the
    // event moved to version 8 and a second cent appeared while the screen held version 7.
    renderPanel(
      [
        previewMock(frozen(previewOf())),
        historyMock([]),
        draftFailure(7, 'test-idem-1', conflict),
        previewMock(frozen(atEight)),
        draftSaved(8, 'test-idem-2', 2),
      ],
      eventOf({ version: 7 }),
    );
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect((await screen.findByTestId('finalization-stale-note')).textContent).toContain('have been cleared');

    // The re-read picture is on the screen now — two cents to place instead of one — and
    // the box holds no answer: the cent this screen typed is gone, because it was an
    // answer to figures that no longer exist.
    await waitFor(() => expect(screen.getByTestId('rounding-remaining').textContent).toContain('2 cents to place'));
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe('0');

    await typeInto(`rounding-cents-${BRIDGE}`, '2', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    await waitFor(() => expect(sent.rounding).toHaveLength(1));
    expect(sent.rounding[0]).toEqual({
      input: {
        showAndSellId: SSE,
        assignments: [{ profileId: BRIDGE, cents: 2 }],
        version: { expectedVersion: 8 },
        idempotency: { idempotencyKey: 'test-idem-2' },
      },
    });
  });

  it('names an oversized write as the event being too big, and keeps the answer typed', async () => {
    // The same CONFLICT, the opposite answer: re-reading does not shrink the event, and a
    // notice that blamed the figures would send the Kernel to fix numbers that are right.
    const user = userEvent.setup();
    const tooLarge = new GraphQLError(
      'This request is too large for one atomic write. Split it into smaller independent requests.',
      {
        extensions: { code: 'CONFLICT' },
      },
    );
    renderPanel(mocksFor(frozen(previewOf()), [], [draftFailure(7, 'test-idem-1', tooLarge)]));
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    const typed = (screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value;
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect((await screen.findByTestId('finalization-oversized-note')).textContent).toContain(
      'too large for one atomic transaction',
    );
    expect(screen.queryByTestId('finalization-stale-note')).toBeNull();
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe(typed);
  });

  it('clears the answers when a refresh brings a version this screen did not write', async () => {
    // The draft write succeeded, so the answers it carried still stand under the picture it
    // returned. The read that follows it comes back at version 8 — an edit made by somebody
    // else while the cent was being placed — and those answers may not be carried onto it:
    // the approval would then send returns, cents and counted cash nobody has seen.
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([]),
      draftSaved(7, 'test-idem-1'),
      // The write moved the event 7 → 8; the read that follows comes back at 9, an edit
      // made while the cent was being placed, not one this screen produced.
      previewMock(frozen(previewOf({ eventVersion: 9, unassignedCents: 2 }))),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    const typed = (screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value;
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(typed).toContain('1');
    const note = await screen.findByTestId('finalization-picture-moved');
    expect(note.textContent).toContain('version 9');
    await waitFor(() => expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe('0'));
    expect(sent.finalize).toHaveLength(0);
    expect(screen.getByTestId('finalization-unassigned').textContent).toContain('2 leftover cents');
  });

  it('keeps the answers through a refresh that repeats the version this screen is answering', async () => {
    // The same version read twice is not a move: only a different version is, and clearing
    // here would throw away the cent the Kernel just placed.
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([]),
      draftSaved(7, 'test-idem-1'),
      // The read after the write repeats the version the write produced: the cent stays.
      previewMock(frozen(previewOf({ eventVersion: 8 }))),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    const typed = (screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value;
    await user.click(screen.getByTestId('save-rounding-draft'));

    await waitFor(() => expect(sent.rounding).toHaveLength(1));
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe(typed);
    expect(typed).toContain('1');
    expect(screen.queryByTestId('finalization-picture-moved')).toBeNull();
    expect(await screen.findByTestId('finalization-unassigned')).toBeTruthy();
  });

  it('clears the answers when the save response itself carries an edit it did not make', async () => {
    // The write conditioned on version 7 and the event moved twice before the response was
    // built: the writer commits one version, then re-reads the live row, so a response at
    // version 9 has somebody else's edit inside it. Treating that as this screen's own
    // version would keep answers that were never shown against it.
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([]),
      draftSaved(7, 'test-idem-1', 1, 9),
      previewMock(frozen(previewOf({ eventVersion: 9, unassignedCents: 2 }))),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    const note = await screen.findByTestId('finalization-picture-moved');
    expect(note.textContent).toContain('version 9');
    expect(note.textContent).toContain('rounding draft saved here may already be committed');
    await waitFor(() => expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toBe('0'));
    expect(sent.rounding).toHaveLength(1);
    expect(sent.finalize).toHaveLength(0);
  });

  it('shows the server’s own sentence when a write fails for a third reason', async () => {
    // Neither of the two CONFLICTs: an internal refusal says nothing about the figures
    // or the version this screen holds, so the sentence the server sent is shown as it
    // arrived and the typed answer stays where it was.
    const user = userEvent.setup();
    const internal = new GraphQLError('The table exceeded its item limit.', { extensions: { code: 'INTERNAL' } });
    renderPanel(mocksFor(frozen(previewOf()), [], [draftFailure(7, 'test-idem-1', internal)]));
    await screen.findByTestId('finalization-preview');

    await typeInto(`rounding-cents-${BRIDGE}`, '1', user);
    await user.click(screen.getByTestId('save-rounding-draft'));

    expect(await screen.findByText('The table exceeded its item limit.')).toBeTruthy();
    expect(screen.queryByTestId('finalization-stale-note')).toBeNull();
    expect(screen.queryByTestId('finalization-oversized-note')).toBeNull();
    expect((screen.getByTestId(`rounding-cents-${BRIDGE}`) as HTMLInputElement).value).toContain('1');
  });
});

describe('a reopened event counts every product of the new version', () => {
  it('asks for a count for a product that joined while the event was open again', async () => {
    // The first approval released this event's allocations, so a preview drawn from OPEN
    // allocation rows would name no products at all. The form asks for a count for each
    // product the re-approval will demand one for — including one that joined while open.
    const user = userEvent.setup();
    const joined = 'PROD#cider';
    const preview = previewOf({
      issues: [],
      baseAllocations: [shareOf(AVERY, 1), shareOf(BRIDGE), shareOf(CHEN)],
      returnLines: [returnLineOf(CARAMEL, 2), returnLineOf(joined, 0)],
    });
    const expected = {
      returns: [
        { productId: CARAMEL, actualQty: 2 },
        { productId: joined, actualQty: 0 },
      ],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: AVERY, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel(mocksFor(frozen(preview), [], [finalizeMock(expected)]), eventOf({ status: 'REOPENED' }));
    await screen.findByTestId('return-card');

    expect(screen.getByTestId(`return-actual-${joined}`)).toBeTruthy();
    await typeInto('cash-actual', '10000', user);
    await typeInto(`return-actual-${CARAMEL}`, '2', user);
    await typeInto(`return-actual-${joined}`, '0', user);
    await user.click(screen.getByTestId('finalize-event'));

    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    expect((sent.finalize[0].input as Record<string, unknown>).returns).toEqual([
      { productId: CARAMEL, actualQty: 2 },
      { productId: joined, actualQty: 0 },
    ]);
  });
});

describe('the screen stays mounted through the write', () => {
  it('lists the version the approval just produced, without a reload', async () => {
    const user = userEvent.setup();
    const expected = {
      returns: [],
      cash: { actualCashCents: 10000 },
      roundingAssignments: [{ profileId: BRIDGE, cents: 1 }],
      key: 'test-idem-1',
    };
    renderPanel([
      previewMock(frozen(CLEAN)),
      historyMock([]),
      historyMock([summaryOf(1, 'APPROVED')]),
      finalizeMock(expected),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');

    await user.click(screen.getByTestId('finalization-history-tab'));
    await screen.findByTestId('history-empty');
    await user.click(screen.getByTestId('finalization-approval-section'));

    await typeInto('cash-actual', '10000', user);
    await user.click(screen.getByTestId('finalize-event'));

    await waitFor(() => expect(sent.finalize).toHaveLength(1));
    await user.click(screen.getByTestId('finalization-history-tab'));
    expect((await screen.findByTestId('history-state-1')).textContent).toBe('Approved');
    expect(screen.getByTestId('finalization-state-chip').textContent).toBe('Approved');
  });

  it('relabels the version a reopen suspended, in the history already on screen', async () => {
    const user = userEvent.setup();
    const suspended = detailOf({ status: 'SUSPENDED' });
    renderPanel(
      [
        historyMock([summaryOf(1, 'APPROVED')]),
        historyMock([summaryOf(1, 'SUSPENDED')]),
        reopenMock('Counted the returned boxes twice', suspended),
      ] as unknown as never[],
      eventOf({ status: 'FINALIZED' }),
    );
    expect((await screen.findByTestId('history-state-1')).textContent).toBe('Approved');

    await typeInto('reopen-reason', 'Counted the returned boxes twice', user);
    await user.click(screen.getByTestId('reopen-request'));
    await user.click(screen.getByTestId('reopen-confirm-yes'));

    await waitFor(() => expect(sent.reopen).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId('history-state-1').textContent).toBe('Suspended'));
    expect(screen.getByTestId('finalization-state-chip').textContent).toBe('Pending');
  });

  it('reads the explanation the Kernel wrote for cash that did not match', async () => {
    const user = userEvent.setup();
    const versions = [summaryOf(1, 'APPROVED')];
    const differed = detailOf({
      cash: {
        __typename: 'ShowAndSellCashReconciliation',
        calculatedExpectedCents: 10000,
        manualAdjustmentCents: 0,
        manualAdjustmentReason: null,
        adjustedExpectedCents: 10000,
        actualCashCents: 9850,
        discrepancyCents: -150,
        discrepancyExplanation: 'Two sales were refunded in cash before the count',
      },
    });
    renderPanel(mocksFor(frozen(previewOf()), versions, [detailMock(differed)]));
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    const record = await screen.findByTestId('version-record-1');
    expect(record.textContent).toContain('difference -$1.50');
    expect(screen.getByTestId('version-cash-explanation-1').textContent).toContain(
      'Difference explained: Two sales were refunded in cash before the count',
    );
    expect(screen.queryByTestId('version-cash-reason-1')).toBeNull();
  });

  it('says the history failed instead of saying the event has no versions', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(CLEAN)),
      {
        request: { query: LIST_SHOW_AND_SELL_FINALIZATIONS, variables: HISTORY_VARIABLES },
        error: new GraphQLError('read failed'),
      },
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));

    expect(screen.getByTestId('finalization-approval-section')).toBeTruthy();
    expect((await screen.findAllByText("Could not read this event's version history.")).length).toBeGreaterThan(0);
    expect(screen.queryByTestId('history-empty')).toBeNull();
  });

  it('keeps the history as it stands when the reopen is refused', async () => {
    // Nothing moved: the version the reopen was aimed at is still the current approval,
    // so the history this screen already printed is the truth, and the only change is
    // the notice that the event had moved.
    const user = userEvent.setup();
    const conflict = new GraphQLError('version condition failed', { extensions: { code: 'CONFLICT' } });
    renderPanel(
      [
        historyMock([summaryOf(1, 'APPROVED')]),
        reopenFailure('Counted the returned boxes twice', conflict),
      ] as unknown as never[],
      finalizedEvent(),
    );
    expect((await screen.findByTestId('history-state-1')).textContent).toBe('Approved');

    await typeInto('reopen-reason', 'Counted the returned boxes twice', user);
    await user.click(screen.getByTestId('reopen-request'));
    await user.click(screen.getByTestId('reopen-confirm-yes'));

    expect((await screen.findByTestId('finalization-stale-note')).textContent).toContain('Nothing was written');
    await waitFor(() => expect(sent.reopen).toHaveLength(0));
    expect(screen.getByTestId('history-state-1').textContent).toBe('Approved');
    expect(screen.queryByTestId('reopen-done')).toBeNull();
  });

  it('names the version that vanished between the list and the detail read, once the read has answered', async () => {
    // The resolver answers a missing version with null, so the card has to say what that
    // means rather than print an empty version — and the assertion has to wait for the
    // detail read, not catch the moment before it resolves.
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([summaryOf(1, 'APPROVED')]),
      detailVanishedMock(),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    const note = await screen.findByTestId('history-detail-missing');
    expect(note.textContent).toContain('no longer recorded');
    expect(note.textContent).toContain('Nothing here was changed');
    expect(screen.queryByTestId('version-record-1')).toBeNull();
    expect((await screen.findByTestId('history-row-1')).textContent).toContain('1');
  });

  it('says which read failed when the version detail cannot be read at all', async () => {
    const user = userEvent.setup();
    renderPanel([
      previewMock(frozen(previewOf())),
      historyMock([summaryOf(1, 'APPROVED')]),
      detailFailureMock(),
    ] as unknown as never[]);
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    expect((await screen.findByTestId('history-detail-failed')).textContent).toContain('Could not read that version.');
    expect(screen.queryByTestId('history-detail-missing')).toBeNull();
  });

  it('reads the adjusted cash, its reason and the difference off the version record', async () => {
    const user = userEvent.setup();
    const versions = [summaryOf(1, 'APPROVED')];
    const adjusted = detailOf({
      cash: {
        __typename: 'ShowAndSellCashReconciliation',
        calculatedExpectedCents: 10000,
        manualAdjustmentCents: -500,
        manualAdjustmentReason: 'Two refunds were already out of the till',
        adjustedExpectedCents: 9500,
        actualCashCents: 9500,
        discrepancyCents: 0,
        discrepancyExplanation: null,
      },
    });
    renderPanel(mocksFor(frozen(previewOf()), versions, [detailMock(adjusted)]));
    await screen.findByTestId('finalization-preview');
    await user.click(screen.getByTestId('finalization-history-tab'));
    await user.click(screen.getByTestId('history-select-1'));

    const record = await screen.findByTestId('version-record-1');
    expect(record.textContent).toContain('adjustment -$5.00 to $95.00 · counted $95.00');
    expect(screen.getByTestId('version-cash-reason-1').textContent).toContain(
      'Adjustment reason: Two refunds were already out of the till',
    );
    expect(screen.queryByTestId('version-cash-explanation-1')).toBeNull();
  });
});

/** The same approval the frozen picture answers, but against a named event version. */
/** A reopen the server refused. */
function reopenFailure(reason: string, error: GraphQLError) {
  return {
    request: {
      query: REOPEN_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          reason,
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey: 'test-idem-1' },
        },
      },
    },
    error,
  };
}

/** A detail read the transport refused. */
function detailFailureMock() {
  return {
    request: { query: GET_SHOW_AND_SELL_FINALIZATION, variables: DETAIL_VARIABLES },
    error: new Error('read failed'),
  };
}

/** A detail read that answers with nothing, because the version row is no longer there. */
function detailVanishedMock() {
  return {
    request: { query: GET_SHOW_AND_SELL_FINALIZATION, variables: DETAIL_VARIABLES },
    result: { data: { showAndSellFinalization: null } },
  };
}

/** A finalized event, for the reads a finished event offers. */
function finalizedEvent() {
  return eventOf({ status: 'FINALIZED' });
}

function finalizeAt(expectedVersion: number, expected: ExpectedApproval) {
  return {
    request: {
      query: FINALIZE_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          returns: expected.returns,
          cash: expected.cash,
          roundingAssignments: expected.roundingAssignments,
          version: { expectedVersion },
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
            finalization: detailOf(),
            scoutAllocations: [],
            warnings: [],
          },
        },
      };
    },
  };
}

function draftFailure(expectedVersion: number, key: string, error: GraphQLError, cents = 1) {
  return {
    request: {
      query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
      variables: {
        input: {
          showAndSellId: SSE,
          assignments: [{ profileId: BRIDGE, cents }],
          version: { expectedVersion },
          idempotency: { idempotencyKey: key },
        },
      },
    },
    error,
  };
}

function draftSaved(conditionedOn: number, key: string, cents = 1, respondedAt?: number) {
  return {
    request: {
      query: UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
      variables: {
        input: {
          showAndSellId: SSE,
          assignments: [{ profileId: BRIDGE, cents }],
          version: { expectedVersion: conditionedOn },
          idempotency: { idempotencyKey: key },
        },
      },
    },
    result: (variables: Record<string, unknown>) => {
      sent.rounding.push(variables);
      // The writer conditions on `conditionedOn` and commits exactly one version later. The
      // response is built by re-reading the live event, so `respondedAt` above that step is
      // an edit that landed between the commit and the read.
      const writtenAt = respondedAt ?? conditionedOn + 1;
      return { data: { updateShowAndSellRoundingDraft: { ...CLEAN, eventVersion: writtenAt } } };
    },
  };
}

describe('reopening a finalized event', () => {
  const finalized = eventOf({ status: 'FINALIZED' });
  const versions = [summaryOf(2, 'APPROVED', { previousFinalizationId: 'FIN#v1' }), summaryOf(1, 'SUPERSEDED')];

  it('says reopening suspends approved credit rather than clearing it', async () => {
    renderPanel(mocksFor(frozen(previewOf()), versions), finalized);
    await screen.findByTestId('history-row-2');

    const card = screen.getByTestId('reopen-card').textContent ?? '';
    expect(card).toContain('Approved credit is suspended');
    expect(card).not.toContain('Approved credit is cleared');
  });

  it('refuses to set aside a version with no reason on it', async () => {
    // The confirmation repeats a reason the Kernel typed; the box can still be emptied
    // between opening the confirmation and answering it. A version suspended for an
    // empty reason carries no account of why its credit stopped counting, so the write
    // is refused and the confirmation closes rather than sitting there unanswered.
    const user = userEvent.setup();
    renderPanel([historyMock([summaryOf(1, 'APPROVED')])] as unknown as never[], finalized);
    await screen.findByTestId('history-state-1');

    await typeInto('reopen-reason', 'Counted the returned boxes twice', user);
    await user.click(screen.getByTestId('reopen-request'));
    await clearField('reopen-reason', user);
    await user.click(screen.getByTestId('reopen-confirm-yes'));

    expect(
      await screen.findByText('Say why the approved version is being set aside. The reason is kept on it permanently.'),
    ).toBeTruthy();
    expect(sent.reopen).toHaveLength(0);
    expect(screen.queryByTestId('reopen-confirm')).toBeNull();
  });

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
    renderPanel(
      mocksFor(frozen(previewOf()), versions, [reopenMock('One sale was entered against the wrong Scout', suspended)]),
      finalized,
    );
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
    renderPanel(
      mocksFor(frozen(previewOf()), versions, [reopenMock('One sale was entered against the wrong Scout', suspended)]),
      finalized,
    );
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
    expect(record.textContent).toContain(
      'Expected $100.00 · adjustment $0.00 to $100.00 · counted $100.00 · difference $0.00',
    );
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
        atVersion: 8,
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
      expect(
        scrollContainerOf(table),
        'a phone would cut off the rounding column with nothing to scroll',
      ).not.toBeNull();
    });
  });
});

describe('the split oracles, printed as the Kernel computed them', () => {
  const DEVON = 'PROFILE#devon';

  /** One participant's row of the split, at the minutes and cents the server answered. */
  function worked(profileId: string, actualMinutes: number, baseAmountCents: number): GqlFinalizationBaseAllocationFieldsFragment {
    return {
      __typename: 'FinalizationBaseAllocation',
      profileId,
      campaignId: UC,
      actualMinutes,
      baseAmountCents,
      roundingCreditCents: 0,
      amountCents: baseAmountCents,
    };
  }

  function cleanPreview(
    overrides: Partial<GqlFinalizationPreviewFieldsFragment>,
  ): GqlFinalizationPreviewFieldsFragment {
    return previewOf({ unassignedCents: 0, issues: [], baseAllocations: [], ...overrides });
  }

  it('shows $60.00 worked 180/60/60/60 as $30.00 and three $10.00 shares', async () => {
    renderPanel(
      mocksFor(
        frozen(
          cleanPreview({
            wholePoolCents: 6000,
            cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 6000 },
            baseAllocations: [
              worked(AVERY, 180, 3000),
              worked(BRIDGE, 60, 1000),
              worked(CHEN, 60, 1000),
              worked(DEVON, 60, 1000),
            ],
          }),
        ),
        [],
      ),
    );

    expect((await screen.findByTestId('finalization-pool')).textContent).toContain('$60.00');
    expect(screen.getByTestId('finalization-participants').textContent).toContain('4 Scouts with confirmed work');
    expect(screen.getByTestId('finalization-unassigned').textContent).toContain('0 leftover cents');
    expect(screen.queryByTestId('finalization-issues')).toBeNull();
    for (const [profileId, minutes, cents] of [
      [AVERY, '180', '$30.00'],
      [BRIDGE, '60', '$10.00'],
      [CHEN, '60', '$10.00'],
      [DEVON, '60', '$10.00'],
    ] as const) {
      expect(screen.getByTestId(`rounding-minutes-${profileId}`)).toHaveTextContent(minutes);
      expect(screen.getByTestId(`rounding-base-${profileId}`)).toHaveTextContent(cents);
      expect(screen.getByTestId(`rounding-total-${profileId}`)).toHaveTextContent(cents);
    }
    expect(screen.getByTestId('finalize-event')).toBeEnabled();
  });

  it('shows one $400.00 pool at $100.00 each, never a pool per slot', async () => {
    renderPanel(
      mocksFor(
        frozen(
          cleanPreview({
            wholePoolCents: 40000,
            cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 40000 },
            baseAllocations: [
              worked(AVERY, 120, 10000),
              worked(BRIDGE, 120, 10000),
              worked(CHEN, 120, 10000),
              worked(DEVON, 120, 10000),
            ],
          }),
        ),
        [],
      ),
    );

    expect((await screen.findByTestId('finalization-pool')).textContent).toContain('$400.00');
    const totals = [AVERY, BRIDGE, CHEN, DEVON].map((profileId) =>
      screen.getByTestId(`rounding-total-${profileId}`).textContent,
    );
    expect(totals).toEqual(['$100.00', '$100.00', '$100.00', '$100.00']);
  });
});
