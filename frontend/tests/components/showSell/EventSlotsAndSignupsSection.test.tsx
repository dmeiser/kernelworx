/**
 * Tests for EventSlotsAndSignupsSection (Show & Sell, slice 3C).
 *
 * Covers the slot list (the time-derived window identity in the unit's
 * timezone — never a label and never a generic "Shift" — the capacity chip,
 * the ACTIVE signups with seller-name display, the "Confirmed: N min" chip,
 * and Cancel Signup gated by the event status), the empty state, the §4.3
 * slot management actions — offered on every unlocked status (SCHEDULED,
 * ACTIVE, ENDED, REOPENED) and gone on FINALIZED/CANCELLED (Add Slot, Edit
 * Slot, Delete Slot with its activeCount>0 disable, Sign Up Scout with its
 * full-slot/empty-roster disable) — the add/edit slot dialogs: the shrunk
 * time-input labels, the absence of any Label field, time-only start/end
 * inheriting the event date, the unit-timezone conversion to ISO UTC
 * instants (including the DST spring-forward-gap refusal), the legacy
 * datetime-local mode for slots whose stored window falls off the event
 * date, the stored label riding through an edit untouched, the prefill from
 * the slot, and the upsert inputs with expectedEventVersion /
 * expectedSlotVersion — the signup dialog (selection validation and the
 * signup inputs), the Generate Slots bulk dialog (the live preview of the
 * exact windows, the slot-length/capacity/room validations, the opt-in
 * shorter final slot, the legacy multi-day untouched-window path, and the
 * one-mutation bulk submission), and the dismissible mutation-error alerts
 * for every mutation path.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { EventSlotsAndSignupsSection } from '../../../src/components/showSell/EventSlotsAndSignupsSection';
import { wallClockInTimezone } from '../../../src/lib/zoneTime';
import {
  UPSERT_SHOW_AND_SELL_SLOT,
  CREATE_SHOW_AND_SELL_SLOTS,
  DELETE_SHOW_AND_SELL_SLOT,
  SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
  CANCEL_SHOW_AND_SELL_SIGNUP,
} from '../../../src/lib/showAndSellGraphql';
import type {
  GqlShowAndSellFieldsFragment,
  GqlShowAndSellSignupFieldsFragment,
} from '../../../src/types';
import type { EventSlotsAndSignupsSectionProps, RosterScout } from '../../../src/components/showSell/EventSlotsAndSignupsSection';

// Fixed idempotency key so the captured mutation inputs are deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

type EventRow = GqlShowAndSellFieldsFragment;
type SlotRow = EventRow['slots'][number];
type SignupRow = GqlShowAndSellSignupFieldsFragment;

/** One time slot; overrides replace individual fields. */
const makeSlot = (overrides: Partial<SlotRow> = {}): SlotRow => ({
  __typename: 'ShowAndSellSlot',
  slotId: 'slot-1',
  label: 'Morning',
  startAt: '2026-01-15T15:00:00.000Z',
  endAt: '2026-01-15T17:30:00.000Z',
  capacity: 2,
  activeCount: 1,
  version: 11,
  ...overrides,
});

/** One admin-visible signup; overrides replace individual fields. */
const makeSignup = (overrides: Partial<SignupRow> = {}): SignupRow => ({
  __typename: 'ShowAndSellSignup',
  showAndSellId: 'ss-1',
  slotId: 'slot-1',
  unitCampaignId: 'uc-1',
  profileId: 'PROFILE#p-1',
  sellerName: 'Alice',
  campaignId: 'CAMPAIGN#c-1',
  status: 'ACTIVE',
  actualMinutes: 0,
  confirmedByAccountId: null,
  confirmedAt: null,
  version: 7,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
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
  startAt: '2026-01-15T15:00:00.000Z',
  endAt: '2026-01-15T23:00:00.000Z',
  status: 'SCHEDULED',
  effectiveStatus: 'SCHEDULED',
  splitMethod: 'EQUAL',
  weOweEnabled: false,
  productIds: [],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 3,
  createdAt: '2026-02-01T00:00:00.000Z',
  updatedAt: '2026-02-02T00:00:00.000Z',
  slots: [
    makeSlot(),
    makeSlot({ slotId: 'slot-2', label: null, capacity: 1, activeCount: 1, version: 12 }),
    makeSlot({ slotId: 'slot-3', label: null, capacity: 4, activeCount: 0, version: 13 }),
  ],
  ...overrides,
});

/** The default fixture signups: Alice (slot-1), Bob (slot-2, confirmed), Carol (cancelled). */
const DEFAULT_SIGNUPS: SignupRow[] = [
  makeSignup(),
  makeSignup({
    slotId: 'slot-2',
    profileId: 'PROFILE#p-4',
    sellerName: null,
    actualMinutes: 45,
    version: 8,
  }),
  makeSignup({
    slotId: 'slot-1',
    profileId: 'PROFILE#p-5',
    sellerName: 'Carol',
    status: 'CANCELLED',
    version: 9,
  }),
];

/** The default roster: Bob (named) and a profile-id-only scout. */
const DEFAULT_ROSTER: RosterScout[] = [
  { profileId: 'PROFILE#p-2', campaignId: 'CAMPAIGN#c-2', sellerName: 'Bob' },
  { profileId: 'PROFILE#p-3', campaignId: 'CAMPAIGN#c-3', sellerName: null },
];

/** Captured mutation inputs, reset between tests. */
let capturedUpsertInput: Record<string, unknown> | undefined;
let capturedDeleteInput: Record<string, unknown> | undefined;
let capturedSignupInput: Record<string, unknown> | undefined;
let capturedCancelInput: Record<string, unknown> | undefined;
let capturedBulkInput: Record<string, unknown> | undefined;

const upsertMock = (): MockedResponse => ({
  request: {
    query: UPSERT_SHOW_AND_SELL_SLOT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedUpsertInput = vars.input;
      return true;
    },
  },
  result: { data: { upsertShowAndSellSlot: makeEvent() } },
});

const deleteMock = (): MockedResponse => ({
  request: {
    query: DELETE_SHOW_AND_SELL_SLOT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedDeleteInput = vars.input;
      return true;
    },
  },
  result: { data: { deleteShowAndSellSlot: makeEvent() } },
});

const signupMock = (): MockedResponse => ({
  request: {
    query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedSignupInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      signupScoutForShowAndSellSlot: {
        __typename: 'ParticipantSignup',
        showAndSellId: 'ss-1',
        slotId: 'slot-1',
        unitCampaignId: 'uc-1',
        campaignId: 'CAMPAIGN#c-2',
        profileId: 'PROFILE#p-2',
        status: 'ACTIVE',
        actualMinutes: 0,
        version: 1,
      },
    },
  },
});

const cancelMock = (): MockedResponse => ({
  request: {
    query: CANCEL_SHOW_AND_SELL_SIGNUP,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCancelInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      cancelShowAndSellSignup: {
        __typename: 'ParticipantSignup',
        showAndSellId: 'ss-1',
        slotId: 'slot-1',
        unitCampaignId: 'uc-1',
        campaignId: 'CAMPAIGN#c-1',
        profileId: 'PROFILE#p-1',
        status: 'CANCELLED',
        actualMinutes: 0,
        version: 8,
      },
    },
  },
});

const upsertErrorMock: MockedResponse = {
  request: { query: UPSERT_SHOW_AND_SELL_SLOT, variables: () => true },
  error: new Error('upsert refused'),
};

const deleteErrorMock: MockedResponse = {
  request: { query: DELETE_SHOW_AND_SELL_SLOT, variables: () => true },
  error: new Error('delete refused'),
};

const signupErrorMock: MockedResponse = {
  request: { query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT, variables: () => true },
  error: new Error('signup refused'),
};

const cancelErrorMock: MockedResponse = {
  request: { query: CANCEL_SHOW_AND_SELL_SIGNUP, variables: () => true },
  error: new Error('cancel refused'),
};

/** The bulk-creation mock: captures the whole input and returns the updated event. */
const bulkSlotsMock = (): MockedResponse => ({
  request: {
    query: CREATE_SHOW_AND_SELL_SLOTS,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedBulkInput = vars.input;
      return true;
    },
  },
  result: { data: { createShowAndSellSlots: makeEvent() } },
});

const bulkSlotsErrorMock: MockedResponse = {
  request: { query: CREATE_SHOW_AND_SELL_SLOTS, variables: () => true },
  error: new Error('bulk slots refused'),
};

function renderSection(mocks: MockedResponse[], overrides: Partial<EventSlotsAndSignupsSectionProps> = {}) {
  const onChanged = vi.fn();
  const utils = render(
    <MockedProvider mocks={mocks}>
      <EventSlotsAndSignupsSection
        event={makeEvent()}
        unitTimezone="America/Chicago"
        signups={DEFAULT_SIGNUPS}
        roster={DEFAULT_ROSTER}
        onChanged={onChanged}
        {...overrides}
      />
    </MockedProvider>,
  );
  return { ...utils, onChanged };
}

/** The unit timezone every fixture renders in (January = CST, UTC-6). */
const UNIT_TZ = 'America/Chicago';

/**
 * The datetime-local value the legacy slot dialog prefills for an ISO
 * instant: the unit's wall clock, never the test runner's timezone.
 */
const legacyPrefill = (iso: string): string => {
  const wall = wallClockInTimezone(iso, UNIT_TZ);
  return `${wall.date}T${wall.time}`;
};

/** The time-only value a slot dialog prefills for an ISO instant (unit wall clock). */
const timePrefill = (iso: string): string => wallClockInTimezone(iso, UNIT_TZ).time;

/** Fills a slot dialog's start/end/capacity fields with the given raw values. */
const fillSlotForm = (
  dialog: HTMLElement,
  startRaw: string,
  endRaw: string,
  capacityRaw: string,
): void => {
  // The required fields render their labels with an asterisk, so match by prefix.
  fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: startRaw } });
  fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: endRaw } });
  fireEvent.change(within(dialog).getByLabelText(/^Capacity/), { target: { value: capacityRaw } });
};

/**
 * Asserts a dialog's start/end field renders its label shrunk: the shrunk
 * label sits above the input instead of on top of the native placeholder text
 * (the deployed-dialog overlap this lane fixed). Returns the field's input.
 */
const expectShrunkInput = (dialog: HTMLElement, label: RegExp, type: string): HTMLElement => {
  const input = within(dialog).getByLabelText(label);
  expect(input).toHaveAttribute('type', type);
  const formControl = input.closest('.MuiFormControl-root');
  expect(formControl).not.toBeNull();
  expect(formControl?.querySelector('label')).toHaveClass('MuiInputLabel-shrink');
  return input;
};

/** Dismisses the alert inside the open dialog. */
const dismissDialogAlert = async (
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
): Promise<void> => {
  const alert = within(dialog).getByRole('alert');
  await user.click(within(alert).getByRole('button'));
};

/** Opens the Generate Slots dialog from the header button. */
const openGenerateSlotsDialog = async (user: ReturnType<typeof userEvent.setup>): Promise<HTMLElement> => {
  await user.click(screen.getByRole('button', { name: /^Generate Slots$/ }));
  const dialog = await screen.findByRole('dialog');
  expect(screen.getByRole('heading', { name: 'Generate Slots' })).toBeInTheDocument();
  return dialog;
};

/** The planned slots the last bulk mutation carried, as a plain array. */
const capturedBulkSlots = (): Array<Record<string, unknown>> =>
  (capturedBulkInput?.slots as Array<Record<string, unknown>>) ?? [];

describe('EventSlotsAndSignupsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedUpsertInput = undefined;
    capturedDeleteInput = undefined;
    capturedSignupInput = undefined;
    capturedCancelInput = undefined;
    capturedBulkInput = undefined;
  });

  test('lists slots with time-derived windows, capacity chips, and ACTIVE signups', () => {
    renderSection([]);

    expect(screen.getByRole('heading', { name: 'Show & Sell Slots & Signups' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Add Slot$/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Generate Slots$/ })).toBeInTheDocument();

    // Every slot's identity is its start–end window in the unit's timezone
    // (America/Chicago, January = CST); the stored legacy label is never shown.
    expect(screen.getAllByText('Jan 15, 2026, 9:00 AM – 11:30 AM')).toHaveLength(3);
    expect(screen.queryByText('Morning')).not.toBeInTheDocument();
    expect(screen.queryByText('Shift')).not.toBeInTheDocument();

    // Capacity chips.
    expect(screen.getByText('1 / 2')).toBeInTheDocument();
    expect(screen.getByText('1 / 1')).toBeInTheDocument();
    expect(screen.getByText('0 / 4')).toBeInTheDocument();

    // ACTIVE signups: Alice on slot-1, Bob (profile id shown, confirmed minutes) on slot-2.
    expect(screen.getByText('Alice')).toBeInTheDocument();
    expect(screen.getByText('PROFILE#p-4')).toBeInTheDocument();
    expect(screen.getByText('Confirmed: 45 min')).toBeInTheDocument();

    // The CANCELLED signup is not listed; slot-3 has no signups.
    expect(screen.queryByText('Carol')).not.toBeInTheDocument();
    expect(screen.getByText('No signups yet.')).toBeInTheDocument();

    // The slot management actions on an unlocked event, one set per slot.
    expect(screen.getAllByRole('button', { name: /^Edit Slot$/ })).toHaveLength(3);
    expect(screen.getAllByRole('button', { name: /^Delete Slot$/ })).toHaveLength(3);
    expect(screen.getAllByRole('button', { name: /^Sign Up Scout$/ })).toHaveLength(3);
  });

  test.each(['ACTIVE', 'ENDED', 'REOPENED'] as const)(
    'a %s event keeps the full slot management surface (§4.3 locks only FINALIZED/CANCELLED)',
    (status) => {
      renderSection([], { event: makeEvent({ status, effectiveStatus: status }) });

      // The deployed bug: an ACTIVE event rendered no Add Slot control at all.
      expect(screen.getByRole('button', { name: /^Add Slot$/ })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /^Generate Slots$/ })).toBeInTheDocument();
      expect(screen.getAllByRole('button', { name: /^Edit Slot$/ })).toHaveLength(3);
      expect(screen.getAllByRole('button', { name: /^Delete Slot$/ })).toHaveLength(3);
      expect(screen.getAllByRole('button', { name: /^Sign Up Scout$/ })).toHaveLength(3);
      // The two ACTIVE signups still offer cancellation.
      expect(screen.getAllByRole('button', { name: /^Cancel Signup$/ })).toHaveLength(2);
    },
  );

  test('an ACTIVE event with no slots still offers Add Slot', async () => {
    const user = userEvent.setup();
    renderSection([upsertMock()], {
      event: makeEvent({ status: 'ACTIVE', effectiveStatus: 'ACTIVE', slots: [] }),
    });

    expect(screen.getByText('No slots configured yet.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Add Slot$/ }));
    expect(await screen.findByRole('heading', { name: 'Add Slot' })).toBeInTheDocument();
  });

  test('cancels a signup with the signup version and a fresh idempotency key', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection([cancelMock()]);

    await user.click(screen.getAllByRole('button', { name: /^Cancel Signup$/ })[0]);

    await waitFor(() => {
      expect(capturedCancelInput).toBeDefined();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedCancelInput).toMatchObject({
      showAndSellId: 'ss-1',
      slotId: 'slot-1',
      profileId: 'PROFILE#p-1',
      expectedVersion: 7,
      idempotencyKey: 'test-idempotency-key',
    });
  });

  test.each(['FINALIZED', 'CANCELLED'] as const)('a %s event offers no slot management and no signup cancellation', (lockedStatus) => {
    renderSection([], {
      event: makeEvent({ status: lockedStatus, effectiveStatus: lockedStatus }),
    });

    // Slots still render with their time-derived identity, but every management action is gone.
    expect(screen.getAllByText('Jan 15, 2026, 9:00 AM – 11:30 AM')).toHaveLength(3);
    expect(screen.queryByRole('button', { name: /^Add Slot$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Generate Slots$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Edit Slot$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Delete Slot$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Sign Up Scout$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Cancel Signup$/ })).not.toBeInTheDocument();
  });

  test('shows the empty state when the event has no slots', () => {
    renderSection([], { event: makeEvent({ slots: [] }) });

    expect(screen.getByText('No slots configured yet.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Edit Slot$/ })).not.toBeInTheDocument();
  });

  test('the add slot dialog validates the window and capacity, then saves without slot ids', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection([upsertMock()]);

    await user.click(screen.getByRole('button', { name: /^Add Slot$/ }));
    const dialog = await screen.findByRole('dialog');

    // The time inputs render their labels shrunk, clear of the native placeholder,
    // and the dialog collects no Label field at all.
    expectShrunkInput(dialog, /^Start/, 'time');
    expectShrunkInput(dialog, /^End/, 'time');
    expect(within(dialog).queryByLabelText(/^Label$/)).toBeNull();
    expect(screen.getByText(`Slots run on Jan 15, 2026 in ${UNIT_TZ}.`)).toBeInTheDocument();

    // The event runs Jan 15 in the unit's timezone (15:00Z–23:00Z = 9:00 AM–5:00 PM CST).
    // Every validation branch, each error dismissed before the next attempt.
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid start time.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    fillSlotForm(dialog, '12:00', '', '');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid end time.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    fillSlotForm(dialog, '14:00', '12:00', '');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(screen.getByText('The start time must be before the end time.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // Outside the event's [startAt, endAt] window: 08:00 CST is 14:00Z, before the 15:00Z event start.
    fillSlotForm(dialog, '08:00', '14:00', '3');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(screen.getByText('The slot window must be within the Show & Sell start and end times.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // A decimal capacity is not a whole number.
    fillSlotForm(dialog, '12:00', '14:00', '1.5');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(screen.getByText('Capacity must be a whole number from 1 to 100.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // Above the 100 cap.
    fillSlotForm(dialog, '12:00', '14:00', '101');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(screen.getAllByText(/Capacity must be a whole number from 1 to 100/).length).toBeGreaterThanOrEqual(1);
    });
    await dismissDialogAlert(user, dialog);

    // Below 1.
    fillSlotForm(dialog, '12:00', '14:00', '0');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(screen.getByText(/Capacity must be a whole number from 1 to 100/)).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // A valid form: the times convert through the unit's timezone to ISO UTC
    // instants, and the submission carries no label.
    fillSlotForm(dialog, '12:00', '14:00', '3');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
    });
    expect(capturedUpsertInput).toMatchObject({
      label: null,
      startAt: '2026-01-15T18:00:00.000Z',
      endAt: '2026-01-15T20:00:00.000Z',
      capacity: 3,
      showAndSellId: 'ss-1',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    expect(capturedUpsertInput).not.toHaveProperty('slotId');
    expect(capturedUpsertInput).not.toHaveProperty('expectedSlotVersion');

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('the add slot dialog refuses a wall time that does not exist in the unit zone (DST gap)', async () => {
    const user = userEvent.setup();
    // US DST starts 2026-03-08: local clocks jump 02:00 -> 03:00 in America/Chicago,
    // so 02:30 never occurs and the conversion must refuse it.
    renderSection([upsertMock()], {
      event: makeEvent({
        startAt: '2026-03-08T15:00:00.000Z',
        endAt: '2026-03-08T23:00:00.000Z',
      }),
    });

    await user.click(screen.getByRole('button', { name: /^Add Slot$/ }));
    const dialog = await screen.findByRole('dialog');

    fillSlotForm(dialog, '02:30', '12:00', '2');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid start time.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // The next valid time on the same date saves normally (11:30 CDT = 16:30Z).
    fillSlotForm(dialog, '11:30', '12:00', '2');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(capturedUpsertInput).toMatchObject({
        startAt: '2026-03-08T16:30:00.000Z',
        endAt: '2026-03-08T17:00:00.000Z',
        label: null,
      });
    });
  });

  test('the edit slot dialog has no label field, prefills unit-zone times, and saves with ids, versions, and the carried label', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection([upsertMock()]);

    await user.click(screen.getAllByRole('button', { name: /^Edit Slot$/ })[0]);
    const dialog = await screen.findByRole('dialog');

    expect(screen.getByRole('heading', { name: 'Edit Slot' })).toBeInTheDocument();
    // No Label field exists, and the times prefill from the unit's wall clock.
    expect(within(dialog).queryByLabelText(/^Label$/)).toBeNull();
    expect(within(dialog).getByLabelText(/^Start/)).toHaveValue(timePrefill('2026-01-15T15:00:00.000Z'));
    expect(within(dialog).getByLabelText(/^End/)).toHaveValue(timePrefill('2026-01-15T17:30:00.000Z'));
    expect(within(dialog).getByLabelText(/^Capacity/)).toHaveValue(2);

    fireEvent.change(within(dialog).getByLabelText(/^Capacity/), { target: { value: '3' } });
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // The stored legacy label rides through the edit untouched.
    expect(capturedUpsertInput).toMatchObject({
      label: 'Morning',
      startAt: '2026-01-15T15:00:00.000Z',
      endAt: '2026-01-15T17:30:00.000Z',
      capacity: 3,
      showAndSellId: 'ss-1',
      slotId: 'slot-1',
      expectedEventVersion: 3,
      expectedSlotVersion: 11,
      idempotencyKey: 'test-idempotency-key',
    });
  });

  test('a legacy slot off the event date keeps datetime-local inputs and saves its full window', async () => {
    const user = userEvent.setup();
    // A legacy multi-day event (Jan 15 11:00 PM – Jan 16 6:00 AM Chicago) whose
    // stored slot falls entirely on the day AFTER the event's date: the dialog
    // must keep full datetime-local inputs instead of forcing the event date.
    const { onChanged } = renderSection([upsertMock()], {
      event: makeEvent({
        startAt: '2026-01-16T05:00:00.000Z',
        endAt: '2026-01-16T12:00:00.000Z',
        slots: [
          makeSlot({
            slotId: 'slot-legacy',
            label: 'Legacy Shift',
            startAt: '2026-01-16T06:00:00.000Z',
            endAt: '2026-01-16T08:00:00.000Z',
            capacity: 2,
            activeCount: 0,
            version: 21,
          }),
        ],
      }),
    });

    await user.click(screen.getByRole('button', { name: /^Edit Slot$/ }));
    const dialog = await screen.findByRole('dialog');

    // The stored window falls on Jan 16, not the event's Jan 15: full
    // datetime-local inputs prefilled from the unit's wall clock, never the
    // event date, and the dialog explains itself.
    expectShrunkInput(dialog, /^Start/, 'datetime-local');
    expectShrunkInput(dialog, /^End/, 'datetime-local');
    expect(within(dialog).getByLabelText(/^Start/)).toHaveValue(legacyPrefill('2026-01-16T06:00:00.000Z'));
    expect(within(dialog).getByLabelText(/^End/)).toHaveValue(legacyPrefill('2026-01-16T08:00:00.000Z'));
    expect(screen.getByText('This slot keeps full date-and-time inputs: its stored window does not fall on the event date.')).toBeInTheDocument();

    fireEvent.change(within(dialog).getByLabelText(/^Capacity/), { target: { value: '4' } });
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // The full stored window round-trips through the unit's timezone, label included.
    expect(capturedUpsertInput).toMatchObject({
      label: 'Legacy Shift',
      startAt: '2026-01-16T06:00:00.000Z',
      endAt: '2026-01-16T08:00:00.000Z',
      capacity: 4,
      slotId: 'slot-legacy',
      expectedSlotVersion: 21,
    });
  });

  test('editing a legacy slot window validates malformed datetime-local input and submits updated instants', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection([upsertMock()], {
      event: makeEvent({
        startAt: '2026-01-15T12:00:00.000Z',
        endAt: '2026-01-16T12:00:00.000Z',
        slots: [
          makeSlot({
            slotId: 'slot-legacy-edit',
            label: 'Legacy Shift',
            startAt: '2026-01-16T06:00:00.000Z',
            endAt: '2026-01-16T08:00:00.000Z',
            capacity: 2,
            activeCount: 0,
            version: 22,
          }),
        ],
      }),
    });

    await user.click(screen.getByRole('button', { name: /^Edit Slot$/ }));
    const dialog = await screen.findByRole('dialog');

    // Clearing the start input (no 'T' separator) fails client-side validation.
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '' } });
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));
    await waitFor(() => {
      expect(within(dialog).getByText('Enter a valid start time.')).toBeInTheDocument();
    });

    // Updating both datetime-local fields resolves them through the unit timezone.
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: legacyPrefill('2026-01-16T07:00:00.000Z') } });
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: legacyPrefill('2026-01-16T09:00:00.000Z') } });
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedUpsertInput).toMatchObject({
      startAt: '2026-01-16T07:00:00.000Z',
      endAt: '2026-01-16T09:00:00.000Z',
      slotId: 'slot-legacy-edit',
    });
  });

  test('a slot on the second DST fall-back occurrence keeps datetime-local inputs and never shifts on a capacity edit', async () => {
    const user = userEvent.setup();
    // Europe/Berlin DST ends 2026-10-25: local 02:30 occurs twice. The slot is
    // stored on its SECOND (standard-time, CET) occurrence — 01:30Z — which
    // instantFromWallClock resolves to the FIRST (00:30Z). A time-only dialog
    // would silently move the slot an hour earlier on any edit, so the dialog
    // must keep full datetime-local inputs and the stored instants.
    const dstSlot = makeSlot({
      slotId: 'slot-dst',
      label: null,
      startAt: '2026-10-25T01:30:00.000Z',
      endAt: '2026-10-25T02:30:00.000Z',
      capacity: 2,
      activeCount: 0,
      version: 31,
    });
    const { onChanged } = renderSection([upsertMock()], {
      unitTimezone: 'Europe/Berlin',
      event: makeEvent({
        startAt: '2026-10-25T00:00:00.000Z',
        endAt: '2026-10-25T04:00:00.000Z',
        slots: [dstSlot],
      }),
    });

    await user.click(screen.getByRole('button', { name: /^Edit Slot$/ }));
    const dialog = await screen.findByRole('dialog');

    // Full datetime-local inputs (legacy mode), prefilled from the unit's wall clock.
    expect(within(dialog).getByLabelText(/^Start/)).toHaveAttribute('type', 'datetime-local');
    expect(within(dialog).getByLabelText(/^Start/)).toHaveValue('2026-10-25T02:30');
    expect(within(dialog).getByLabelText(/^End/)).toHaveValue('2026-10-25T03:30');

    // A capacity-only edit keeps the stored instants verbatim: the slot is NOT
    // shifted to the first (00:30Z) fall-back occurrence.
    fireEvent.change(within(dialog).getByLabelText(/^Capacity/), { target: { value: '5' } });
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedUpsertInput).toMatchObject({
      startAt: '2026-10-25T01:30:00.000Z',
      endAt: '2026-10-25T02:30:00.000Z',
      capacity: 5,
      slotId: 'slot-dst',
      expectedSlotVersion: 31,
    });
  });

  test('the edit dialog prefills times for an unlabelled slot, offers no label field, and Cancel writes nothing', async () => {
    const user = userEvent.setup();
    renderSection([]);

    await user.click(screen.getAllByRole('button', { name: /^Edit Slot$/ })[1]);
    const dialog = await screen.findByRole('dialog');

    // slot-2 has no label: there is no label field to prefill at all.
    expect(within(dialog).queryByLabelText(/^Label$/)).toBeNull();
    expect(within(dialog).getByLabelText(/^Start/)).toHaveValue(timePrefill('2026-01-15T15:00:00.000Z'));
    expect(within(dialog).getByLabelText(/^Capacity/)).toHaveValue(1);

    // Editing the capacity updates the form state...
    await user.type(within(dialog).getByLabelText(/^Capacity/), '2');

    // ...but Cancel still writes nothing.
    await user.click(within(dialog).getByRole('button', { name: /^Cancel$/ }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedUpsertInput).toBeUndefined();
  });

  test('Delete Slot is disabled while the slot has active signups and deletes empty slots', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection([deleteMock()]);

    const deleteButtons = screen.getAllByRole('button', { name: /^Delete Slot$/ });
    // slot-1 and slot-2 have active signups; slot-3 is empty.
    expect(deleteButtons[0]).toBeDisabled();
    expect(deleteButtons[1]).toBeDisabled();
    expect(deleteButtons[2]).toBeEnabled();

    await user.click(deleteButtons[2]);

    await waitFor(() => {
      expect(capturedDeleteInput).toBeDefined();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    expect(capturedDeleteInput).toMatchObject({
      showAndSellId: 'ss-1',
      slotId: 'slot-3',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
  });

  test('Sign Up Scout is disabled for full slots and for an empty roster', async () => {
    const { rerender, onChanged } = renderSection([]);

    const signupButtons = screen.getAllByRole('button', { name: /^Sign Up Scout$/ });
    // slot-1 (1/2) and slot-3 (0/4) have room; slot-2 (1/1) is full.
    expect(signupButtons[0]).toBeEnabled();
    expect(signupButtons[1]).toBeDisabled();
    expect(signupButtons[2]).toBeEnabled();

    rerender(
      <MockedProvider mocks={[]}>
        <EventSlotsAndSignupsSection
          event={makeEvent()}
          unitTimezone="America/Chicago"
          signups={DEFAULT_SIGNUPS}
          roster={[]}
          onChanged={onChanged}
        />
      </MockedProvider>,
    );

    // With no roster, every signup button is disabled.
    const emptyRosterButtons = screen.getAllByRole('button', { name: /^Sign Up Scout$/ });
    expect(emptyRosterButtons[0]).toBeDisabled();
    expect(emptyRosterButtons[1]).toBeDisabled();
    expect(emptyRosterButtons[2]).toBeDisabled();
  });

  test('the signup dialog validates the selection and signs up the chosen scout', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection([signupMock()]);

    await user.click(screen.getAllByRole('button', { name: /^Sign Up Scout$/ })[0]);
    const dialog = await screen.findByRole('dialog');

    expect(screen.getByRole('heading', { name: 'Sign Up Scout' })).toBeInTheDocument();

    // Submitting without a selection is refused.
    await user.click(within(dialog).getByRole('button', { name: /^Sign Up$/ }));
    await waitFor(() => {
      expect(screen.getByText('Choose a scout to sign up.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // Pick Bob from the roster select.
    await user.click(within(dialog).getByRole('combobox', { name: /^scout$/i }));
    const option = await screen.findByRole('option', { name: 'Bob' });
    await user.click(option);

    await user.click(within(dialog).getByRole('button', { name: /^Sign Up$/ }));

    await waitFor(() => {
      expect(capturedSignupInput).toBeDefined();
    });
    expect(capturedSignupInput).toMatchObject({
      showAndSellId: 'ss-1',
      slotId: 'slot-1',
      campaignId: 'CAMPAIGN#c-2',
      profileId: 'PROFILE#p-2',
      idempotencyKey: 'test-idempotency-key',
    });

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('a slot upsert error keeps the dialog open and surfaces a dismissible alert', async () => {
    const user = userEvent.setup();
    renderSection([upsertErrorMock]);

    await user.click(screen.getByRole('button', { name: /^Add Slot$/ }));
    const dialog = await screen.findByRole('dialog');
    fillSlotForm(dialog, '12:00', '14:00', '3');
    await user.click(within(dialog).getByRole('button', { name: /^Save Slot$/ }));

    await waitFor(() => {
      expect(within(dialog).getByText('upsert refused')).toBeInTheDocument();
    });
    // The dialog stays open after the error.
    expect(screen.getByRole('heading', { name: 'Add Slot' })).toBeInTheDocument();

    // The error alert is rendered inside the dialog and is dismissible.
    await dismissDialogAlert(user, dialog);
    expect(screen.getByRole('heading', { name: 'Add Slot' })).toBeInTheDocument();
  });

  test('a signup error keeps the dialog open and surfaces a dismissible alert', async () => {
    const user = userEvent.setup();
    renderSection([signupErrorMock]);

    await user.click(screen.getAllByRole('button', { name: /^Sign Up Scout$/ })[0]);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('combobox', { name: /^scout$/i }));
    const option = await screen.findByRole('option', { name: 'Bob' });
    await user.click(option);
    await user.click(within(dialog).getByRole('button', { name: /^Sign Up$/ }));

    await waitFor(() => {
      expect(within(dialog).getByText('signup refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Sign Up Scout' })).toBeInTheDocument();

    await dismissDialogAlert(user, dialog);
    expect(within(dialog).queryByText('signup refused')).not.toBeInTheDocument();
  });

  test('filters already-signed-up scouts out of the SignupDialog roster and calls onChanged on error', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection([deleteErrorMock], {
      roster: [
        { profileId: 'PROFILE#p-1', campaignId: 'CAMPAIGN#c-1', sellerName: 'Alice' },
        { profileId: 'PROFILE#p-2', campaignId: 'CAMPAIGN#c-2', sellerName: 'Bob' },
      ],
    });

    await user.click(screen.getAllByRole('button', { name: /^Sign Up Scout$/ })[0]);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('combobox', { name: /^scout$/i }));
    expect(screen.queryByRole('option', { name: 'Alice' })).not.toBeInTheDocument();
    expect(await screen.findByRole('option', { name: 'Bob' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await user.click(within(dialog).getByRole('button', { name: /^Cancel$/ }));

    await user.click(screen.getAllByRole('button', { name: /^Delete Slot$/ })[2]);
    await waitFor(() => {
      expect(screen.getByText('delete refused')).toBeInTheDocument();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('delete and cancel mutation errors surface dismissible alerts', async () => {
    const user = userEvent.setup();
    renderSection([deleteErrorMock, cancelErrorMock]);

    await user.click(screen.getAllByRole('button', { name: /^Delete Slot$/ })[2]);
    await waitFor(() => {
      expect(screen.getByText('delete refused')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('delete refused')).not.toBeInTheDocument();
    });

    await user.click(screen.getAllByRole('button', { name: /^Cancel Signup$/ })[0]);
    await waitFor(() => {
      expect(screen.getByText('cancel refused')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('cancel refused')).not.toBeInTheDocument();
    });
  });

  describe('Generate Slots dialog', () => {
    test('previews the default plan and creates every slot in one mutation', async () => {
      const user = userEvent.setup();
      const { onChanged } = renderSection([bulkSlotsMock()]);

      const dialog = await openGenerateSlotsDialog(user);

      // Time-only inputs prefilled from the event's wall clock in the unit's
      // zone (Jan 15, 2026: 15:00Z–23:00Z = 9:00 AM–5:00 PM CST), no Label field.
      expectShrunkInput(dialog, /^Start/, 'time');
      expectShrunkInput(dialog, /^End/, 'time');
      expect(within(dialog).getByLabelText(/^Start/)).toHaveValue(timePrefill('2026-01-15T15:00:00.000Z'));
      expect(within(dialog).getByLabelText(/^End/)).toHaveValue(timePrefill('2026-01-15T23:00:00.000Z'));
      expect(within(dialog).queryByLabelText(/^Label$/)).toBeNull();
      expect(within(dialog).getByRole('combobox')).toHaveTextContent('2 hours');
      expect(within(dialog).getByLabelText(/^Capacity per Slot/)).toHaveValue(2);

      // 8h window / 2h slots = 4 whole slots, no remainder: no final-slot toggle.
      expect(screen.getByTestId('bulk-slots-preview-count')).toHaveTextContent('4 slots will be created');
      expect(screen.queryByRole('switch')).not.toBeInTheDocument();
      expect(screen.getByText('Jan 15, 2026, 9:00 AM – 11:00 AM')).toBeInTheDocument();
      expect(screen.getByText('Jan 15, 2026, 3:00 PM – 5:00 PM')).toBeInTheDocument();

      const submit = within(dialog).getByRole('button', { name: /^Create 4 Slots$/ });
      expect(submit).toBeEnabled();
      await user.click(submit);

      await waitFor(() => {
        expect(capturedBulkInput).toBeDefined();
        expect(onChanged).toHaveBeenCalledTimes(1);
      });
      expect(capturedBulkInput).toEqual({
        showAndSellId: 'ss-1',
        expectedEventVersion: 3,
        idempotencyKey: 'test-idempotency-key',
        slots: [
          { startAt: '2026-01-15T15:00:00.000Z', endAt: '2026-01-15T17:00:00.000Z', capacity: 2 },
          { startAt: '2026-01-15T17:00:00.000Z', endAt: '2026-01-15T19:00:00.000Z', capacity: 2 },
          { startAt: '2026-01-15T19:00:00.000Z', endAt: '2026-01-15T21:00:00.000Z', capacity: 2 },
          { startAt: '2026-01-15T21:00:00.000Z', endAt: '2026-01-15T23:00:00.000Z', capacity: 2 },
        ],
      });

      await waitFor(() => {
        expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      });
    });

    test('the submit button pluralizes with the planned slot count', async () => {
      const user = userEvent.setup();
      renderSection([bulkSlotsMock()]);

      const dialog = await openGenerateSlotsDialog(user);

      // The default plan is 4 whole 2-hour slots: the plural label.
      expect(within(dialog).getByRole('button', { name: /^Create 4 Slots$/ })).toBeEnabled();

      // A 12:00–14:00 window is one 2-hour slot: the singular label.
      fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '12:00' } });
      fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '14:00' } });
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-preview-count')).toHaveTextContent('1 slot will be created');
      });
      expect(within(dialog).getByRole('button', { name: /^Create 1 Slot$/ })).toBeEnabled();
    });

    test('offers the shorter final slot only for an uneven window and appends it when toggled', async () => {
      const user = userEvent.setup();
      // 8.5h window (15:00Z–23:30Z) / 2h slots = 4 full slots + a 30-minute remainder.
      renderSection([bulkSlotsMock()], {
        event: makeEvent({ endAt: '2026-01-15T23:30:00.000Z' }),
      });

      const dialog = await openGenerateSlotsDialog(user);
      expect(screen.getByTestId('bulk-slots-preview-count')).toHaveTextContent('4 slots will be created');

      const toggle = within(dialog).getByRole('switch', { name: /include shorter final slot/i });
      expect(toggle).not.toBeChecked();
      await user.click(toggle);

      expect(screen.getByTestId('bulk-slots-preview-count')).toHaveTextContent('5 slots will be created');
      await user.click(within(dialog).getByRole('button', { name: /^Create 5 Slots$/ }));

      await waitFor(() => {
        expect(capturedBulkInput).toBeDefined();
      });
      const slots = capturedBulkSlots();
      expect(slots).toHaveLength(5);
      expect(slots[4]).toEqual({
        startAt: '2026-01-15T23:00:00.000Z',
        endAt: '2026-01-15T23:30:00.000Z',
        capacity: 2,
      });
    });

    test('Custom slot length reveals the Minutes field and validates 15..720', async () => {
      const user = userEvent.setup();
      renderSection([bulkSlotsMock()]);

      const dialog = await openGenerateSlotsDialog(user);

      // No Minutes field until Custom is chosen.
      expect(within(dialog).queryByLabelText(/^Minutes/)).toBeNull();
      fireEvent.mouseDown(within(dialog).getByRole('combobox'));
      await user.click(await screen.findByRole('option', { name: 'Custom' }));

      const minutes = within(dialog).getByLabelText(/^Minutes/);
      expect(minutes).toHaveAttribute('type', 'number');
      // An empty custom length refuses inline and disables submit.
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-validation')).toHaveTextContent(
          'Custom slot length must be a whole number of minutes from 15 to 720.',
        );
      });
      expect(within(dialog).getByRole('button', { name: /^Create Slots$/ })).toBeDisabled();

      fireEvent.change(minutes, { target: { value: '5' } });
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-validation')).toBeInTheDocument();
      });

      // 45 minutes: the 8h window yields 10 whole slots plus a 30-minute remainder.
      fireEvent.change(minutes, { target: { value: '45' } });
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-preview-count')).toHaveTextContent('10 slots will be created');
      });
      expect(screen.getByRole('switch', { name: /include shorter final slot/i })).toBeInTheDocument();
    });

    test('capacity per slot validates as a whole number from 1 to 100', async () => {
      const user = userEvent.setup();
      renderSection([bulkSlotsMock()]);
      const dialog = await openGenerateSlotsDialog(user);

      const capacity = within(dialog).getByLabelText(/^Capacity per Slot/);
      expect(capacity).toHaveValue(2);

      for (const invalid of ['0', '1.5', '101']) {
        fireEvent.change(capacity, { target: { value: invalid } });
        await waitFor(() => {
          expect(screen.getByTestId('bulk-slots-validation')).toHaveTextContent(
            'Capacity per slot must be a whole number from 1 to 100.',
          );
        });
        expect(within(dialog).getByRole('button', { name: /^Create Slots$/ })).toBeDisabled();
      }

      fireEvent.change(capacity, { target: { value: '3' } });
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-preview-count')).toHaveTextContent('4 slots will be created');
      });
      expect(within(dialog).getByRole('button', { name: /^Create 4 Slots$/ })).toBeEnabled();
    });

    test('refuses to exceed the 20-slot event limit and disables submit', async () => {
      const user = userEvent.setup();
      const nearlyFullEvent = makeEvent({
        slots: Array.from({ length: 19 }, (_, index) => makeSlot({ slotId: `slot-bulk-${index}`, activeCount: 0 })),
      });
      renderSection([bulkSlotsMock()], { event: nearlyFullEvent });

      const dialog = await openGenerateSlotsDialog(user);

      // 19 existing slots leave room for exactly 1; the 4-slot default plan refuses.
      expect(screen.getByTestId('bulk-slots-validation')).toHaveTextContent(
        'Only 1 more slot fits under the 20-slot event limit.',
      );
      expect(within(dialog).getByRole('button', { name: /^Create Slots$/ })).toBeDisabled();

      // A 30-minute length needs 16 slots — still over the single remaining slot.
      fireEvent.mouseDown(within(dialog).getByRole('combobox'));
      await user.click(await screen.findByRole('option', { name: '30 minutes' }));
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-validation')).toHaveTextContent(
          'Only 1 more slot fits under the 20-slot event limit.',
        );
      });
    });

    test('validates the window: unresolved times, a reversed window, and slots outside the event', async () => {
      const user = userEvent.setup();
      renderSection([bulkSlotsMock()]);
      const dialog = await openGenerateSlotsDialog(user);

      // A wall time that does not resolve (cleared input) refuses inline.
      fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '' } });
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-validation')).toHaveTextContent(
          'Enter a valid start and end time for the slots.',
        );
      });

      // End before start.
      fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '12:00' } });
      fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '10:00' } });
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-validation')).toHaveTextContent(
          'The end time must be after the start time.',
        );
      });

      // 08:00 CST is 14:00Z — before the event's 15:00Z start: outside the event.
      fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '08:00' } });
      fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '14:00' } });
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-validation')).toHaveTextContent(
          'The slot windows must be within the Show & Sell start and end times.',
        );
      });

      // A valid touched window: 12:00–14:00 CST is one 2-hour slot (singular preview).
      fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '12:00' } });
      fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '14:00' } });
      await waitFor(() => {
        expect(screen.getByTestId('bulk-slots-preview-count')).toHaveTextContent('1 slot will be created');
      });
    });

    test('a legacy multi-day event generates from its full window while the inputs stay untouched', async () => {
      const user = userEvent.setup();
      // Jan 15 11:00 PM – Jan 16 6:00 AM Chicago: time-only inputs cannot
      // express the second day, so untouched inputs must generate from the
      // event's own instants instead of erroring.
      renderSection([bulkSlotsMock()], {
        event: makeEvent({ startAt: '2026-01-16T05:00:00.000Z', endAt: '2026-01-16T12:00:00.000Z' }),
      });

      const dialog = await openGenerateSlotsDialog(user);

      // Prefilled wall times (23:00 and 06:00) plus the explanatory note...
      expect(within(dialog).getByLabelText(/^Start/)).toHaveValue('23:00');
      expect(within(dialog).getByLabelText(/^End/)).toHaveValue('06:00');
      expect(
        screen.getByText(
          'This event spans multiple days. Slots follow the full event window until you adjust the start or end times.',
        ),
      ).toBeInTheDocument();

      // ...and the untouched 7-hour window yields 3 whole 2-hour slots (05:00Z–11:00Z).
      expect(screen.getByTestId('bulk-slots-preview-count')).toHaveTextContent('3 slots will be created');
      await user.click(within(dialog).getByRole('button', { name: /^Create 3 Slots$/ }));

      await waitFor(() => {
        expect(capturedBulkInput).toBeDefined();
      });
      expect(capturedBulkSlots()).toEqual([
        { startAt: '2026-01-16T05:00:00.000Z', endAt: '2026-01-16T07:00:00.000Z', capacity: 2 },
        { startAt: '2026-01-16T07:00:00.000Z', endAt: '2026-01-16T09:00:00.000Z', capacity: 2 },
        { startAt: '2026-01-16T09:00:00.000Z', endAt: '2026-01-16T11:00:00.000Z', capacity: 2 },
      ]);
    });

    test('a bulk-creation error keeps the dialog open and surfaces a dismissible alert', async () => {
      const user = userEvent.setup();
      renderSection([bulkSlotsErrorMock]);

      const dialog = await openGenerateSlotsDialog(user);
      await user.click(within(dialog).getByRole('button', { name: /^Create 4 Slots$/ }));

      await waitFor(() => {
        expect(within(dialog).getByText('bulk slots refused')).toBeInTheDocument();
      });
      // The dialog stays open after the error.
      expect(screen.getByRole('heading', { name: 'Generate Slots' })).toBeInTheDocument();

      await dismissDialogAlert(user, dialog);
      expect(screen.getByRole('heading', { name: 'Generate Slots' })).toBeInTheDocument();
      expect(within(dialog).queryByText('bulk slots refused')).not.toBeInTheDocument();
    });
  });
});
