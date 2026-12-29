/**
 * Tests for EventWorkSection (Show & Sell, slice 3C).
 *
 * Covers the SCHEDULED info alert with disabled inputs/submit, the FINALIZED
 * and CANCELLED locked states (disabled inputs/submit, no info alert), the
 * no-active-signups empty state, the per-signup rows (name fallback to the
 * profile id, slot label fallback to the formatted time window in the unit's
 * timezone — never the raw slot id — with the missing-slot fallback to the id,
 * duration and confirmed minutes, seeded drafts, and the running total),
 * the validation gate (non-integer, negative, and out-of-range drafts with
 * the dismissible alert), a full-duration confirmation, the other
 * confirmable statuses (ENDED, REOPENED), a valid submit asserting the
 * exact CONFIRM_SHOW_AND_SELL_WORK variables and the onChanged() callback,
 * and the mutation-error alert with dismissal.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { EventWorkSection } from '../../../src/components/showSell/EventWorkSection';
import { CONFIRM_SHOW_AND_SELL_WORK } from '../../../src/lib/showAndSellGraphql';
import type {
  GqlShowAndSellFieldsFragment,
  GqlShowAndSellSignupFieldsFragment,
} from '../../../src/types';

// Fixed idempotency key so the captured mutation inputs are deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

type EventRow = GqlShowAndSellFieldsFragment;
type SlotRow = EventRow['slots'][number];
type SignupRow = GqlShowAndSellSignupFieldsFragment;

/** One time slot; overrides replace individual fields. Morning spans 120 minutes. */
const makeSlot = (overrides: Partial<SlotRow> = {}): SlotRow => ({
  __typename: 'ShowAndSellSlot',
  slotId: 'slot-1',
  label: 'Morning',
  startAt: '2026-03-01T09:00:00.000Z',
  endAt: '2026-03-01T11:00:00.000Z',
  capacity: 5,
  activeCount: 0,
  version: 1,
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
  startAt: '2026-03-01T09:00:00.000Z',
  endAt: '2026-03-01T17:00:00.000Z',
  status: 'ACTIVE',
  effectiveStatus: 'ACTIVE',
  splitMethod: 'EQUAL',
  weOweEnabled: false,
  productIds: [],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 3,
  createdAt: '2026-02-01T00:00:00.000Z',
  updatedAt: '2026-02-02T00:00:00.000Z',
  slots: [makeSlot()],
  ...overrides,
});

/** One scout signup; overrides replace individual fields. */
const makeSignup = (overrides: Partial<SignupRow> = {}): SignupRow => ({
  __typename: 'ShowAndSellSignup',
  showAndSellId: 'ss-1',
  slotId: 'slot-1',
  unitCampaignId: 'uc-1',
  profileId: 'profile-1',
  sellerName: 'Ada Scout',
  campaignId: 'camp-1',
  status: 'ACTIVE',
  actualMinutes: 45,
  confirmedByAccountId: null,
  confirmedAt: null,
  version: 1,
  createdAt: '2026-02-01T00:00:00.000Z',
  updatedAt: '2026-02-02T00:00:00.000Z',
  ...overrides,
});

/** Captured mutation inputs, reset between tests. */
let capturedConfirmInput: Record<string, unknown> | undefined;

/** A confirmation mock that captures the submitted input. */
const confirmMock = (): MockedResponse => ({
  request: {
    query: CONFIRM_SHOW_AND_SELL_WORK,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedConfirmInput = vars.input;
      return true;
    },
  },
  result: { data: { confirmShowAndSellWork: [makeSignup()] } },
});

const confirmErrorMock: MockedResponse = {
  request: { query: CONFIRM_SHOW_AND_SELL_WORK, variables: () => true },
  error: new Error('confirm refused'),
};

/** The unit timezone every fixture renders in (March 1 = CST, UTC-6). */
const UNIT_TZ = 'America/Chicago';

/** Renders the section with the given event/signups/mocks; returns the harness. */
const renderSection = (
  event: EventRow,
  signups: SignupRow[],
  mocks: MockedResponse[] = [],
  onChanged = vi.fn(),
) => {
  const result = render(
    <MockedProvider mocks={mocks}>
      <EventWorkSection event={event} unitTimezone={UNIT_TZ} signups={signups} onChanged={onChanged} />
    </MockedProvider>,
  );
  return { ...result, onChanged };
};

/** The save button, by its accessible name. */
const saveButton = (): HTMLElement => screen.getByRole('button', { name: /^save work confirmation$/i });

/** Dismisses the currently visible error alert. */
const dismissError = async (user: ReturnType<typeof userEvent.setup>) => {
  const alert = screen.getByRole('alert');
  await user.click(within(alert).getByRole('button'));
  await waitFor(() => {
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
};

describe('EventWorkSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedConfirmInput = undefined;
  });

  test('shows the scheduled info alert and disables the inputs and submit', async () => {
    renderSection(makeEvent({ effectiveStatus: 'SCHEDULED' }), [makeSignup()]);

    expect(await screen.findByText('Work confirmation opens once the Show & Sell starts.')).toBeInTheDocument();
    expect(screen.getByLabelText('Minutes for Ada Scout (Morning)')).toBeDisabled();
    expect(saveButton()).toBeDisabled();
    expect(capturedConfirmInput).toBeUndefined();
  });

  test('disables the inputs and submit for a finalized event', async () => {
    renderSection(makeEvent({ effectiveStatus: 'FINALIZED', status: 'FINALIZED' }), [makeSignup()]);

    await screen.findByText('Ada Scout');
    expect(screen.queryByText(/Work confirmation opens/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('Minutes for Ada Scout (Morning)')).toBeDisabled();
    expect(saveButton()).toBeDisabled();
    expect(capturedConfirmInput).toBeUndefined();
  });

  test('disables the inputs and submit for a cancelled event', async () => {
    renderSection(makeEvent({ effectiveStatus: 'CANCELLED', status: 'CANCELLED' }), [makeSignup()]);

    await screen.findByText('Ada Scout');
    expect(screen.queryByText(/Work confirmation opens/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('Minutes for Ada Scout (Morning)')).toBeDisabled();
    expect(saveButton()).toBeDisabled();
    expect(capturedConfirmInput).toBeUndefined();
  });

  test('shows the empty state when no scout signups are active', async () => {
    renderSection(makeEvent(), [makeSignup({ status: 'CANCELLED' })]);

    await screen.findByText('No active scout signups to confirm.');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  test('renders each active signup with its slot facts, seeds the drafts, and totals them', async () => {
    const afternoon = makeSlot({
      slotId: 'slot-2',
      label: null,
      startAt: '2026-03-01T13:00:00.000Z',
      endAt: '2026-03-01T15:30:00.000Z',
    });
    const event = makeEvent({ slots: [makeSlot(), afternoon] });
    const signups = [
      makeSignup(),
      makeSignup({ sellerName: null, profileId: 'profile-2', slotId: 'slot-2', actualMinutes: 0 }),
      makeSignup({ sellerName: 'Cy Scout', profileId: 'profile-3', slotId: 'slot-9', actualMinutes: 10 }),
    ];
    renderSection(event, signups);

    // The labeled slot shows its label; the unlabeled slot shows its formatted
    // window; the removed slot (no longer on the event) falls back to its id.
    await screen.findByText('Morning · 120 min max · Confirmed: 45 min');
    expect(screen.getByText('Mar 1, 2026, 7:00 AM – 9:30 AM · 150 min max · Confirmed: 0 min')).toBeInTheDocument();
    expect(screen.getByText('slot-9 · 0 min max · Confirmed: 10 min')).toBeInTheDocument();

    // The name falls back to the profile id when sellerName is null.
    expect(screen.getByText('Ada Scout')).toBeInTheDocument();
    expect(screen.getByText('profile-2')).toBeInTheDocument();
    expect(screen.getByText('Cy Scout')).toBeInTheDocument();

    // Each draft is seeded with the signup's current confirmed minutes.
    expect(screen.getByLabelText('Minutes for Ada Scout (Morning)')).toHaveValue('45');
    expect(screen.getByLabelText('Minutes for profile-2 (Mar 1, 2026, 7:00 AM – 9:30 AM)')).toHaveValue('0');
    expect(screen.getByLabelText('Minutes for Cy Scout (slot-9)')).toHaveValue('10');

    // The total sums the seeded drafts.
    expect(screen.getByText('Total Confirmed Minutes: 55')).toBeInTheDocument();
    expect(saveButton()).toBeEnabled();
  });

  test('a null or blank slot label renders the formatted time window, never the raw slot id', async () => {
    // Two slots without a usable label: one null, one whitespace-only. Both must
    // render their formatted window in the unit's timezone, never the raw
    // 36-char slotId UUID (the deployed bug surfaced the UUID as the identity).
    const nullLabelSlot = makeSlot({
      slotId: 'slot-null-label',
      label: null,
      startAt: '2026-03-01T13:00:00.000Z',
      endAt: '2026-03-01T15:30:00.000Z',
    });
    const blankLabelSlot = makeSlot({
      slotId: 'slot-blank-label',
      label: '   ',
      startAt: '2026-03-01T16:00:00.000Z',
      endAt: '2026-03-01T17:00:00.000Z',
    });
    const event = makeEvent({ slots: [nullLabelSlot, blankLabelSlot] });
    const signups = [
      makeSignup({ slotId: 'slot-null-label', profileId: 'profile-null', sellerName: 'Null Scout', actualMinutes: 0 }),
      makeSignup({ slotId: 'slot-blank-label', profileId: 'profile-blank', sellerName: 'Blank Scout', actualMinutes: 0 }),
    ];
    renderSection(event, signups);

    // 13:00Z–15:30Z = 7:00–9:30 AM CST (150 min); 16:00Z–17:00Z = 10:00–11:00 AM CST (60 min).
    expect(screen.getByText('Mar 1, 2026, 7:00 AM – 9:30 AM · 150 min max · Confirmed: 0 min')).toBeInTheDocument();
    expect(screen.getByText('Mar 1, 2026, 10:00 AM – 11:00 AM · 60 min max · Confirmed: 0 min')).toBeInTheDocument();
    expect(screen.getByLabelText('Minutes for Null Scout (Mar 1, 2026, 7:00 AM – 9:30 AM)')).toBeInTheDocument();
    expect(screen.getByLabelText('Minutes for Blank Scout (Mar 1, 2026, 10:00 AM – 11:00 AM)')).toBeInTheDocument();

    // The raw slot ids never surface as the slot identity.
    expect(screen.queryByText(/slot-null-label/)).not.toBeInTheDocument();
    expect(screen.queryByText(/slot-blank-label/)).not.toBeInTheDocument();
  });

  test('rejects non-integer, negative, and out-of-range drafts with a dismissible alert', async () => {
    const user = userEvent.setup();
    renderSection(makeEvent(), [makeSignup()], []);

    const input = screen.getByLabelText('Minutes for Ada Scout (Morning)');

    // A non-integer draft is refused.
    await user.clear(input);
    await user.type(input, 'abc');
    await user.click(saveButton());
    await waitFor(() => {
      expect(screen.getByText('Minutes for Ada Scout must be a whole number.')).toBeInTheDocument();
    });
    await dismissError(user);

    // A negative draft is out of range.
    await user.clear(input);
    await user.type(input, '-5');
    await user.click(saveButton());
    await waitFor(() => {
      expect(screen.getByText('Minutes for Ada Scout must be between 0 and 120.')).toBeInTheDocument();
    });
    await dismissError(user);

    // A draft above the slot duration is out of range.
    await user.clear(input);
    await user.type(input, '121');
    await user.click(saveButton());
    await waitFor(() => {
      expect(screen.getByText('Minutes for Ada Scout must be between 0 and 120.')).toBeInTheDocument();
    });
    await dismissError(user);
    expect(capturedConfirmInput).toBeUndefined();
  });

  test('confirms 0 (undoing a confirmation) and partial minutes, and submits the exact variables', async () => {
    const user = userEvent.setup();
    const afternoon = makeSlot({
      slotId: 'slot-2',
      label: null,
      startAt: '2026-03-01T13:00:00.000Z',
      endAt: '2026-03-01T15:30:00.000Z',
    });
    const event = makeEvent({ slots: [makeSlot(), afternoon] });
    const signups = [
      makeSignup(),
      makeSignup({ sellerName: 'Bo Scout', profileId: 'profile-2', actualMinutes: 0 }),
      makeSignup({ sellerName: 'Cy Scout', profileId: 'profile-3', slotId: 'slot-2', actualMinutes: 10 }),
    ];
    const { onChanged } = renderSection(event, signups, [confirmMock()]);

    // 0 un-confirms Ada, 75 and 115 confirm Bo and Cy partially.
    await user.clear(screen.getByLabelText('Minutes for Ada Scout (Morning)'));
    await user.type(screen.getByLabelText('Minutes for Ada Scout (Morning)'), '0');
    await user.clear(screen.getByLabelText('Minutes for Bo Scout (Morning)'));
    await user.type(screen.getByLabelText('Minutes for Bo Scout (Morning)'), '75');
    await user.clear(screen.getByLabelText('Minutes for Cy Scout (Mar 1, 2026, 7:00 AM – 9:30 AM)'));
    await user.type(screen.getByLabelText('Minutes for Cy Scout (Mar 1, 2026, 7:00 AM – 9:30 AM)'), '115');

    expect(screen.getByText('Total Confirmed Minutes: 190')).toBeInTheDocument();
    await user.click(saveButton());

    await waitFor(() => {
      expect(capturedConfirmInput).toBeDefined();
    });
    expect(capturedConfirmInput).toMatchObject({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
      work: [
        { profileId: 'profile-1', slotId: 'slot-1', actualMinutes: 0 },
        { profileId: 'profile-2', slotId: 'slot-1', actualMinutes: 75 },
        { profileId: 'profile-3', slotId: 'slot-2', actualMinutes: 115 },
      ],
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('accepts the full slot duration for a confirmable event', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(makeEvent(), [makeSignup()], [confirmMock()]);

    await user.clear(screen.getByLabelText('Minutes for Ada Scout (Morning)'));
    await user.type(screen.getByLabelText('Minutes for Ada Scout (Morning)'), '120');
    await user.click(saveButton());

    await waitFor(() => {
      expect(capturedConfirmInput).toBeDefined();
    });
    expect(capturedConfirmInput).toMatchObject({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
      work: [{ profileId: 'profile-1', slotId: 'slot-1', actualMinutes: 120 }],
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('ENDED and REOPENED events also allow confirmation', async () => {
    const user = userEvent.setup();

    for (const status of ['ENDED', 'REOPENED'] as const) {
      const harness = renderSection(
        makeEvent({ effectiveStatus: status, status }),
        [makeSignup()],
        [confirmMock()],
      );

      // The inputs and submit are enabled in both confirmable states.
      expect(screen.getByLabelText('Minutes for Ada Scout (Morning)')).toBeEnabled();
      expect(saveButton()).toBeEnabled();

      await user.click(saveButton());
      await waitFor(() => {
        expect(capturedConfirmInput).toMatchObject({
          showAndSellId: 'ss-1',
          expectedVersion: 3,
          work: [{ profileId: 'profile-1', slotId: 'slot-1', actualMinutes: 45 }],
        });
      });
      await waitFor(() => {
        expect(harness.onChanged).toHaveBeenCalledTimes(1);
      });
      harness.unmount();
    }
  });

  test('surfaces a mutation error in a dismissible alert and does not notify the parent', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(makeEvent(), [makeSignup()], [confirmErrorMock]);

    await user.click(saveButton());

    await waitFor(() => {
      expect(screen.getByText('confirm refused')).toBeInTheDocument();
    });
    await dismissError(user);
    expect(onChanged).not.toHaveBeenCalled();
  });

  test('keeps inputs disabled until async onChanged completes before clearing overrides', async () => {
    const user = userEvent.setup();
    let resolveRefresh!: () => void;
    const onChanged = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveRefresh = resolve;
        }),
    );
    renderSection(makeEvent(), [makeSignup({ actualMinutes: 45 })], [confirmMock()], onChanged);

    const input = screen.getByLabelText('Minutes for Ada Scout (Morning)');
    await user.clear(input);
    await user.type(input, '60');
    await user.click(saveButton());

    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    expect(input).toBeDisabled();
    expect(saveButton()).toBeDisabled();
    expect(input).toHaveValue('60');

    resolveRefresh();
    await waitFor(() => {
      expect(input).toBeEnabled();
      expect(input).toHaveValue('45');
    });
  });

  test('submits only changed entries when more than 98 active signups exist', async () => {
    const user = userEvent.setup();
    const signups = Array.from({ length: 99 }, (_, index) =>
      makeSignup({
        profileId: `profile-${index + 1}`,
        sellerName: `Scout ${index + 1}`,
        actualMinutes: 10,
      }),
    );
    const { onChanged } = renderSection(makeEvent(), signups, [confirmMock()]);

    const firstInput = screen.getByLabelText('Minutes for Scout 1 (Morning)');
    fireEvent.change(firstInput, { target: { value: '20' } });
    await user.click(saveButton());

    await waitFor(() => {
      expect(capturedConfirmInput).toBeDefined();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedConfirmInput).toMatchObject({
      work: [{ profileId: 'profile-1', slotId: 'slot-1', actualMinutes: 20 }],
    });
  }, 45_000);
});
