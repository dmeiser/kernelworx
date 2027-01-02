/**
 * Tests for ShowAndSellsSection (Show & Sell, slice 3B).
 *
 * Covers the loading / query-error / empty states, the event cards (location,
 * optional address, the timezone-formatted window, status chip, slot count,
 * and the status-gated Open Event / Edit / Cancel
 * Event actions), Open Event navigation with encoded route params, the create
 * dialog (the single-day Date + Start/End time fields, the unit-timezone
 * conversion to ISO UTC instants including the DST-gap refusal, the shrunk
 * labels, cancel, submit with captured idempotency
 * input, refetch, mutation-error alert), the edit dialog (prefill from the
 * event including the unit-timezone Date/Start/End window, cancel, validation,
 * submit with the untouched window OMITTED from the input, resubmission of
 * both instants when the window moves, the changed-window validation walk,
 * mutation-error alert), the cancel dialog (the OPTIONAL reason: blank omits
 * it from the input, non-blank trims, over the 300-character cap is refused;
 * cancel, submit, mutation-error alert), the cancelled card's reason line
 * (a recorded reason renders trimmed; null/blank renders no line at all), and
 * the cancellation state matrix: Cancel Event is offered on every unlocked status
 * (SCHEDULED, ACTIVE, ENDED, REOPENED) and withheld on the locked pair
 * (FINALIZED, CANCELLED), with the ACTIVE-event submit proving the new
 * mid-event cancellation path end to end.
 *
 * The shared `CreateShowAndSellDialog` (the dialog the section's create
 * button opens, and the /show-sells hub reuses) is also covered directly:
 * a single target omits the Unit Campaign select and submits that target's
 * ids with the window resolved in its timezone; multiple targets render the
 * select, and switching switches the submitted ids, follows the new target's
 * default split method, and re-resolves the wall times in the new target's
 * timezone; a target the caller removes mid-flight falls back to the first
 * target, and removing the SELECTED target while 2+ targets remain keeps the
 * select on the fallback target (no out-of-range blank); a manual
 * split-method override does not carry over when the active target falls
 * back to another target (the select resets to the fallback's default, and
 * the user can still re-pick and submit a new one);
 * a non-Error rejection surfaces the fallback message; an unchanged
 * retry replays the same idempotency key while an edit mints a fresh one;
 * a mutation in flight locks the dialog against backdrop/Escape close;
 * a mutation still pending when the dialog unmounts cannot close a reopened
 * dialog; and an empty targets array (or a closed dialog) renders nothing.
 * The edit dialog's
 * single-endpoint validation walk (unparseable End, start after End on an
 * untouched date) runs through the shared `resolveEventWindow`.
 */

// cspell:ignore unshrunk multiday

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { ShowAndSellsSection } from '../../../src/components/showSell/ShowAndSellsSection';
import { CreateShowAndSellDialog } from '../../../src/components/showSell/CreateShowAndSellDialog';
import type {
  CreateShowAndSellSubmission,
  CreateShowAndSellTarget,
} from '../../../src/components/showSell/CreateShowAndSellDialog';
import {
  UNIT_CAMPAIGN_SHOW_AND_SELLS,
  CREATE_SHOW_AND_SELL,
  UPDATE_SHOW_AND_SELL,
  CANCEL_SHOW_AND_SELL,
} from '../../../src/lib/showAndSellGraphql';
import type { GqlShowAndSellFieldsFragment } from '../../../src/types';
import type { ShowAndSellsSectionProps } from '../../../src/components/showSell/ShowAndSellsSection';

// Fixed idempotency key so the captured mutation inputs are deterministic;
// the spy lets the dialog tests assert WHEN a fresh key is minted (a retried
// unchanged submission replays the original key, an edit mints a fresh one).
const { mockCreateIdempotencyKey } = vi.hoisted(() => ({
  mockCreateIdempotencyKey: vi.fn(() => 'test-idempotency-key'),
}));
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: mockCreateIdempotencyKey,
}));

// Mock navigate so Open Event asserts the route it builds.
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

/** One event row as fetched by the query; overrides replace individual fields. */
type EventRow = GqlShowAndSellFieldsFragment;
type SlotRow = EventRow['slots'][number];

/** One time slot; overrides replace individual fields. */
const makeSlot = (overrides: Partial<SlotRow> = {}): SlotRow => ({
  __typename: 'ShowAndSellSlot',
  slotId: 'slot-1',
  label: 'Morning',
  startAt: '2026-03-01T09:00:00.000Z',
  endAt: '2026-03-01T12:00:00.000Z',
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
  address: '123 Main St',
  startAt: '2026-03-01T15:00:00.000Z',
  endAt: '2026-03-01T23:00:00.000Z',
  status: 'SCHEDULED',
  effectiveStatus: 'SCHEDULED',
  splitMethod: 'EQUAL',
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

/**
 * The list used by most tests: a SCHEDULED event with everything set (Edit +
 * Cancel Event, address, two slots), an ACTIVE event without an
 * address (Edit + Cancel Event, since cancellation is offered on
 * every unlocked status, one slot), and FINALIZED / CANCELLED events that
 * offer neither action.
 */
const LIST_EVENTS: EventRow[] = [
  makeEvent({
    slots: [makeSlot(), makeSlot({ slotId: 'slot-2', label: 'Evening' })],
  }),
  makeEvent({
    showAndSellId: 'ss-2',
    locationName: 'Fairgrounds',
    address: null,
    effectiveStatus: 'ACTIVE',
    status: 'ACTIVE',
  }),
  makeEvent({
    showAndSellId: 'ss-3',
    locationName: 'School Gym',
    address: null,
    effectiveStatus: 'FINALIZED',
    status: 'FINALIZED',
  }),
  makeEvent({
    showAndSellId: 'ss-4',
    locationName: 'Park Pavilion',
    address: null,
    effectiveStatus: 'CANCELLED',
    status: 'CANCELLED',
  }),
];

/** Captured mutation inputs, reset between tests. */
let capturedCreateInput: Record<string, unknown> | undefined;
let capturedUpdateInput: Record<string, unknown> | undefined;
let capturedCancelInput: Record<string, unknown> | undefined;

/** An events list matching any request, yielding the given events. */
const eventsMock = (events: EventRow[]): MockedResponse => ({
  request: { query: UNIT_CAMPAIGN_SHOW_AND_SELLS, variables: () => true },
  result: { data: { unitCampaignShowAndSells: events } },
});

const eventsErrorMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_SHOW_AND_SELLS, variables: () => true },
  error: new Error('show&sells refused'),
};

const createMock = (): MockedResponse => ({
  request: {
    query: CREATE_SHOW_AND_SELL,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCreateInput = vars.input;
      return true;
    },
  },
  result: { data: { createShowAndSell: makeEvent() } },
});

const updateMock = (): MockedResponse => ({
  request: {
    query: UPDATE_SHOW_AND_SELL,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedUpdateInput = vars.input;
      return true;
    },
  },
  result: { data: { updateShowAndSell: makeEvent() } },
});

const cancelMock = (): MockedResponse => ({
  request: {
    query: CANCEL_SHOW_AND_SELL,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCancelInput = vars.input;
      return true;
    },
  },
  result: { data: { cancelShowAndSell: makeEvent() } },
});

const createErrorMock: MockedResponse = {
  request: { query: CREATE_SHOW_AND_SELL, variables: () => true },
  error: new Error('create refused'),
};

const updateErrorMock: MockedResponse = {
  request: { query: UPDATE_SHOW_AND_SELL, variables: () => true },
  error: new Error('update refused'),
};

const cancelErrorMock: MockedResponse = {
  request: { query: CANCEL_SHOW_AND_SELL, variables: () => true },
  error: new Error('cancel refused'),
};

/** The refetched list after a successful write: one renamed event. */
const refetchedMock = (): MockedResponse =>
  eventsMock([makeEvent({ showAndSellId: 'ss-9', locationName: 'Refetched Center' })]);

/** Picks a select option inside an open dialog by the option's accessible name. */
const pickOption = async (
  user: ReturnType<typeof userEvent.setup>,
  container: HTMLElement,
  selectName: RegExp,
  optionName: string,
) => {
  await user.click(within(container).getByRole('combobox', { name: selectName }));
  const option = await screen.findByRole('option', { name: optionName });
  await user.click(option);
};

/** Fills the create dialog's required fields with valid values. */
const fillCreateForm = async (user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement) => {
  await user.type(within(dialog).getByLabelText(/^Location Name/), 'Popcorn Stand');
  fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2026-04-01' } });
  fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '10:00' } });
  fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '18:00' } });
};

function renderSection(mocks: MockedResponse[], overrides: Partial<ShowAndSellsSectionProps> = {}) {
  return render(
    <MockedProvider mocks={mocks}>
      <ShowAndSellsSection
        unitId="unit-1"
        unitCampaignId="uc-1"
        unitTimezone="America/Chicago"
        defaultSplitMethod="EQUAL"
        {...overrides}
      />
    </MockedProvider>,
  );
}

/** The event card container whose location heading matches *locationName*. */
const cardFor = (locationName: string): HTMLElement => {
  const card = screen.getByText(locationName).closest('div');
  if (!card) {
    throw new Error(`No event card container found for ${locationName}`);
  }
  return card as HTMLElement;
};

describe('ShowAndSellsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedCreateInput = undefined;
    capturedUpdateInput = undefined;
    capturedCancelInput = undefined;
  });

  test('shows the loading spinner while the events query is in flight', () => {
    renderSection([eventsMock(LIST_EVENTS)]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('surfaces a query error as an alert', async () => {
    renderSection([eventsErrorMock]);
    await screen.findByText(/Failed to load Show & Sells: show&sells refused/);
  });

  test('shows the empty state when no Show & Sells are scheduled', async () => {
    renderSection([eventsMock([])]);
    await screen.findByText('No Show & Sells scheduled yet.');
  });

  test('renders the event cards with status-gated actions', async () => {
    renderSection([eventsMock(LIST_EVENTS)]);
    await screen.findByText('Community Center');

    // Locations and the one address (only the first event carries one).
    expect(screen.getByText('Community Center')).toBeInTheDocument();
    expect(screen.getByText('Fairgrounds')).toBeInTheDocument();
    expect(screen.getByText('School Gym')).toBeInTheDocument();
    expect(screen.getByText('Park Pavilion')).toBeInTheDocument();
    expect(screen.getByText('123 Main St')).toBeInTheDocument();

    // The window formatted in the unit's timezone (America/Chicago), once per card:
    // a same-day window collapses its date.
    expect(screen.getAllByText('Mar 1, 2026, 9:00 AM – 5:00 PM')).toHaveLength(4);

    // Status chips and slot counts (pluralized).
    expect(screen.getByText('Scheduled')).toBeInTheDocument();
    expect(screen.getByText('Active')).toBeInTheDocument();
    expect(screen.getByText('Finalized')).toBeInTheDocument();
    expect(screen.getByText('Cancelled')).toBeInTheDocument();
    expect(screen.getByText('2 slots')).toBeInTheDocument();
    expect(screen.getAllByText('1 slot')).toHaveLength(3);

    // Actions: Open Event on every card; Edit and Cancel Event on the
    // unlocked statuses (SCHEDULED/ACTIVE) only — FINALIZED and CANCELLED
    // offer neither (the backend's LOCKED_STATUSES, mirrored by isCancellable).
    expect(screen.getAllByRole('button', { name: /^Open Event$/ })).toHaveLength(4);
    expect(screen.getAllByRole('button', { name: /^Edit$/ })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: /^Cancel Event$/ })).toHaveLength(2);
    expect(within(cardFor('School Gym')).queryByRole('button', { name: /^Cancel Event$/ })).not.toBeInTheDocument();
    expect(within(cardFor('Park Pavilion')).queryByRole('button', { name: /^Cancel Event$/ })).not.toBeInTheDocument();
  });

  test('Open Event navigates to the event route with encoded params', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock([makeEvent({ showAndSellId: 'ss/2' })])], {
      unitCampaignId: 'uc/1',
    });

    await screen.findByText('Community Center');
    await user.click(screen.getByRole('button', { name: /^Open Event$/ }));

    expect(mockNavigate).toHaveBeenCalledWith('/units/unit-1/campaigns/uc%2F1/show-sells/ss%2F2');
  });

  test('Open Event strips the UC# composite from the campaign segment', async () => {
    const user = userEvent.setup();
    // The database id arrives in composite form; the clean URL carries only
    // the campaign UUID (toUnitCampaignUrlId strips the UC#unitId# prefix).
    renderSection([eventsMock([makeEvent()])], {
      unitCampaignId: 'UC#unit-1#uc-1',
    });

    await screen.findByText('Community Center');
    await user.click(screen.getByRole('button', { name: /^Open Event$/ }));

    expect(mockNavigate).toHaveBeenCalledWith('/units/unit-1/campaigns/uc-1/show-sells/ss-1');
  });

  test('creates a Show & Sell: validates the single-day window, submits, refetches, and closes', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), createMock(), refetchedMock()]);
    await screen.findByText('Community Center');

    // The header button opens the dialog; the dialog's Cancel button closes it.
    await user.click(screen.getByRole('button', { name: /^create show & sell$/i }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /^Cancel$/ }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    // Reopen and walk every validation branch.
    await user.click(screen.getByRole('button', { name: /^create show & sell$/i }));
    const reopened = await screen.findByRole('dialog');

    await user.click(within(reopened).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(screen.getByText('A location name is required.')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('A location name is required.')).not.toBeInTheDocument();
    });

    await user.type(within(reopened).getByLabelText(/^Location Name/), 'Popcorn Stand');
    await user.click(within(reopened).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid event date.')).toBeInTheDocument();
    });

    // A wall time that does not exist in the unit's timezone (the 2026-03-08
    // spring-forward gap in America/Chicago) is refused with the time message.
    fireEvent.change(within(reopened).getByLabelText(/^Date/), { target: { value: '2026-03-08' } });
    fireEvent.change(within(reopened).getByLabelText(/^Start/), { target: { value: '02:30' } });
    await user.click(within(reopened).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid start time.')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    // An unparseable time fails the same validation.
    fireEvent.change(within(reopened).getByLabelText(/^Start/), { target: { value: 'not-a-time' } });
    await user.click(within(reopened).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid start time.')).toBeInTheDocument();
    });

    // The valid date, then a missing end time.
    fireEvent.change(within(reopened).getByLabelText(/^Date/), { target: { value: '2026-04-01' } });
    fireEvent.change(within(reopened).getByLabelText(/^Start/), { target: { value: '10:00' } });
    await user.click(within(reopened).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid end time.')).toBeInTheDocument();
    });

    // An end at or before the start is refused.
    fireEvent.change(within(reopened).getByLabelText(/^End/), { target: { value: '09:00' } });
    await user.click(within(reopened).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(screen.getByText('The start time must be before the end time.')).toBeInTheDocument();
    });

    // A valid window, an optional address left blank, and a non-default split
    // method.
    fireEvent.change(within(reopened).getByLabelText(/^End/), { target: { value: '18:00' } });
    await user.type(within(reopened).getByLabelText(/^Address/), '789 Elm St');
    await user.clear(within(reopened).getByLabelText(/^Address/));
    await pickOption(user, reopened, /^split method$/i, 'Split by Actual Time Worked');
    await user.click(within(reopened).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(capturedCreateInput).toBeDefined();
    });
    // April 1 is CDT (UTC-5): 10:00 local is 15:00Z, 18:00 local is 23:00Z —
    // the conversion runs in the UNIT's timezone, never the browser's.
    expect(capturedCreateInput).toMatchObject({
      locationName: 'Popcorn Stand',
      address: null,
      startAt: '2026-04-01T15:00:00.000Z',
      endAt: '2026-04-01T23:00:00.000Z',
      splitMethod: 'TIME_WORKED',
      unitCampaignId: 'uc-1',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    await screen.findByText('Refetched Center');
  });

  test('the create dialog renders its date/time labels shrunk, clear of the placeholder', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS)]);
    await screen.findByText('Community Center');

    await user.click(screen.getByRole('button', { name: /^create show & sell$/i }));
    const dialog = await screen.findByRole('dialog');

    // The deployed bug: the labels were not shrunk and sat on top of the
    // native input placeholder text. A shrunk label floats above the input.
    // The single-day model: ONE date field plus time-of-day Start/End.
    for (const [label, type] of [[/^Date/, 'date'], [/^Start/, 'time'], [/^End/, 'time']] as const) {
      const input = within(dialog).getByLabelText(label);
      expect(input).toHaveAttribute('type', type);
      const formControl = input.closest('.MuiFormControl-root');
      expect(formControl).not.toBeNull();
      expect(formControl?.querySelector('label')).toHaveClass('MuiInputLabel-shrink');
    }

    // The single-day copy and the unit's timezone are stated in the dialog.
    expect(within(dialog).getByText(/Show & Sells run on a single day/)).toBeInTheDocument();
    expect(within(dialog).getByText(/America\/Chicago/)).toBeInTheDocument();
  });

  test('surfaces a create mutation error, keeps the dialog open, and dismisses the alert', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), createErrorMock]);
    await screen.findByText('Community Center');

    await user.click(screen.getByRole('button', { name: /^create show & sell$/i }));
    const dialog = await screen.findByRole('dialog');
    await fillCreateForm(user, dialog);
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('create refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Create Show & Sell' })).toBeInTheDocument();

    const alert = within(dialog).getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(within(dialog).queryByText('create refused')).not.toBeInTheDocument();
    });
    // The dialog stays open after the error.
    expect(screen.getByRole('heading', { name: 'Create Show & Sell' })).toBeInTheDocument();
  });

  test('the edit dialog prefills from the event and its Cancel button closes without writing', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS)]);

    // The first Edit button belongs to ss-1 (Community Center, the full event).
    await screen.findByText('Community Center');
    await user.click(screen.getAllByRole('button', { name: /^Edit$/ })[0]);
    const dialog = await screen.findByRole('dialog');

    expect(screen.getByRole('heading', { name: 'Edit Show & Sell' })).toBeInTheDocument();
    expect(within(dialog).getByLabelText(/^Location Name/)).toHaveValue('Community Center');
    expect(within(dialog).getByLabelText(/^Address/)).toHaveValue('123 Main St');
    // The window prefills from the event's instants in the UNIT's timezone
    // (America/Chicago runs CST on Mar 1): 15:00Z -> 09:00, 23:00Z -> 17:00.
    expect(within(dialog).getByLabelText(/^Date/)).toHaveValue('2026-03-01');
    expect(within(dialog).getByLabelText(/^Start/)).toHaveValue('09:00');
    expect(within(dialog).getByLabelText(/^End/)).toHaveValue('17:00');
    expect(within(dialog).getByText(/Times are in America\/Chicago/)).toBeInTheDocument();
    expect(within(dialog).getByText(/moves any existing slots to the new day/)).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: /^Cancel$/ }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedUpdateInput).toBeUndefined();
  });

  test('edits a Show & Sell: validates, submits with the new split, refetches, and closes', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), updateMock(), refetchedMock()]);

    // The second Edit button belongs to ss-2 (Fairgrounds, no address, ACTIVE).
    await screen.findByText('Fairgrounds');
    await user.click(screen.getAllByRole('button', { name: /^Edit$/ })[1]);
    const dialog = await screen.findByRole('dialog');

    // The null address prefills as empty text.
    expect(within(dialog).getByLabelText(/^Address/)).toHaveValue('');

    // An empty location name is refused (the prefill is cleared first).
    await user.clear(within(dialog).getByLabelText(/^Location Name/));
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(screen.getByText('A location name is required.')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('A location name is required.')).not.toBeInTheDocument();
    });

    await user.type(within(dialog).getByLabelText(/^Location Name/), 'New Location');
    await user.type(within(dialog).getByLabelText(/^Address/), '456 Oak Ave');
    await pickOption(user, dialog, /^split method$/i, 'Split by Actual Time Worked');
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      locationName: 'New Location',
      address: '456 Oak Ave',
      splitMethod: 'TIME_WORKED',
      showAndSellId: 'ss-2',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    // The window inputs were never touched: the update carries NO startAt/endAt,
    // so an unrelated edit can never shift the event's stored window.
    expect(capturedUpdateInput).not.toHaveProperty('startAt');
    expect(capturedUpdateInput).not.toHaveProperty('endAt');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    await screen.findByText('Refetched Center');
  });

  test('the edit dialog resubmits the window when only the Date changes', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), updateMock(), refetchedMock()]);
    await screen.findByText('Fairgrounds');

    await user.click(screen.getAllByRole('button', { name: /^Edit$/ })[1]);
    const dialog = await screen.findByRole('dialog');

    // Moving ONLY the date resubmits the window: Apr 15 is CDT (UTC-5), so
    // the untouched 09:00/17:00 wall times resolve to 14:00Z/22:00Z there.
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2026-04-15' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      locationName: 'Fairgrounds',
      address: null,
      startAt: '2026-04-15T14:00:00.000Z',
      endAt: '2026-04-15T22:00:00.000Z',
      showAndSellId: 'ss-2',
      expectedVersion: 3,
    });
  });

  test('the edit dialog resubmits the window when only the Start changes', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), updateMock(), refetchedMock()]);
    await screen.findByText('Fairgrounds');

    await user.click(screen.getAllByRole('button', { name: /^Edit$/ })[1]);
    const dialog = await screen.findByRole('dialog');

    // A Start-only change: 10:00 CST is 16:00Z, and the untouched End wall
    // time re-resolves to the event's stored 23:00Z instant unchanged.
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '10:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      startAt: '2026-03-01T16:00:00.000Z',
      endAt: '2026-03-01T23:00:00.000Z',
    });
  });

  test('the edit dialog resubmits the window when only the End changes', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), updateMock(), refetchedMock()]);
    await screen.findByText('Fairgrounds');

    await user.click(screen.getAllByRole('button', { name: /^Edit$/ })[1]);
    const dialog = await screen.findByRole('dialog');

    // An End-only change: 17:30 CST is 23:30Z, and the untouched Start wall
    // time re-resolves to the event's stored 15:00Z instant unchanged.
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '17:30' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      startAt: '2026-03-01T15:00:00.000Z',
      endAt: '2026-03-01T23:30:00.000Z',
    });
  });

  test('the edit dialog validates a changed window: DST gap, then start before end', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), updateMock(), refetchedMock()]);
    await screen.findByText('Fairgrounds');

    await user.click(screen.getAllByRole('button', { name: /^Edit$/ })[1]);
    const dialog = await screen.findByRole('dialog');

    // The 2026-03-08 spring-forward gap in America/Chicago: 02:30 never occurs.
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2026-03-08' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '02:30' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid start time.')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    // An end at or before the start is refused.
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2026-04-15' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '10:00' } });
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '09:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(screen.getByText('The start time must be before the end time.')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    // The fixed window submits both instants together, as the API requires.
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '18:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      startAt: '2026-04-15T15:00:00.000Z',
      endAt: '2026-04-15T23:00:00.000Z',
    });
  });

  test('the edit dialog validates single-endpoint changes on an untouched date', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), updateMock(), refetchedMock()]);
    await screen.findByText('Fairgrounds');

    // ss-2 prefills Date 2026-03-01, Start 09:00, End 17:00 (America/Chicago).
    await user.click(screen.getAllByRole('button', { name: /^Edit$/ })[1]);
    const dialog = await screen.findByRole('dialog');

    // An unparseable End on an UNTOUCHED date re-resolves through the unit's
    // zone and is refused with the same end-time message the create dialog shows.
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: 'not-a-time' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid end time.')).toBeInTheDocument();
    });
    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    // A Start pushed past the End on the same date is refused by the shared
    // ordering check (18:00 CST is 23:00Z, after 16:00 CST = 22:00Z).
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '16:00' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '18:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(screen.getByText('The start time must be before the end time.')).toBeInTheDocument();
    });
    // Nothing was submitted: both refusals keep the dialog open.
    expect(capturedUpdateInput).toBeUndefined();
  });

  test('surfaces an edit mutation error, keeps the dialog open, and dismisses the alert', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), updateErrorMock]);
    await screen.findByText('Fairgrounds');

    await user.click(screen.getAllByRole('button', { name: /^Edit$/ })[1]);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('update refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Edit Show & Sell' })).toBeInTheDocument();

    const alert = within(dialog).getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(within(dialog).queryByText('update refused')).not.toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Edit Show & Sell' })).toBeInTheDocument();
  });

  test('cancels a Show & Sell with a blank reason: no error, the reason is omitted', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), cancelMock(), refetchedMock()]);
    await screen.findByText('Community Center');

    // The SCHEDULED event's card offers Cancel Event (scoped so the ACTIVE
    // card's button — offered under the new contract — cannot absorb the click).
    await user.click(within(cardFor('Community Center')).getByRole('button', { name: /^Cancel Event$/ }));
    const dialog = await screen.findByRole('dialog');

    // The dialog's Cancel button closes it without writing.
    await user.click(within(dialog).getByRole('button', { name: /^Cancel$/ }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedCancelInput).toBeUndefined();

    await user.click(within(cardFor('Community Center')).getByRole('button', { name: /^Cancel Event$/ }));
    const reopened = await screen.findByRole('dialog');

    // The dialog states what cancelling does and — matching the backend's
    // _require_cancellable_ledger precondition — what blocks it: live sales
    // or stranded finalization variance. The old
    // "recorded sales ... are unaffected" claim is gone. The reason is
    // clearly OPTIONAL: the label stays exactly "Reason" (the E2E locator),
    // with the optionality stated in the placeholder and the helper text.
    expect(within(reopened).getByText(/open stock allocations/)).toBeInTheDocument();
    expect(within(reopened).getByText(/cannot be cancelled while it still has active/)).toBeInTheDocument();
    expect(within(reopened).queryByText(/unaffected/)).not.toBeInTheDocument();
    expect(within(reopened).getByLabelText(/^Reason$/)).not.toBeRequired();
    expect(within(reopened).getByPlaceholderText(/Optional \(e\.g\. Rained out\)/)).toBeInTheDocument();
    expect(within(reopened).getByText(/Optional — leave blank/)).toBeInTheDocument();

    // Submitting with the reason untouched (blank) cancels WITHOUT a reason:
    // no validation error fires and the input carries no reason key at all.
    await user.click(within(reopened).getByRole('button', { name: /^cancel event$/i }));
    await waitFor(() => {
      expect(capturedCancelInput).toBeDefined();
    });
    expect(capturedCancelInput).toMatchObject({
      showAndSellId: 'ss-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    expect(capturedCancelInput).not.toHaveProperty('reason');
    expect(screen.queryByText(/A reason is required/)).not.toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    await screen.findByText('Refetched Center');
  });

  test('cancels with an optional reason: trims it, and refuses more than 300 characters', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), cancelMock(), refetchedMock()]);
    await screen.findByText('Community Center');

    await user.click(within(cardFor('Community Center')).getByRole('button', { name: /^Cancel Event$/ }));
    const dialog = await screen.findByRole('dialog');

    // Over the backend's 300-character cap is refused and the dialog stays open.
    fireEvent.change(within(dialog).getByLabelText(/^Reason$/), { target: { value: 'x'.repeat(301) } });
    await user.click(within(dialog).getByRole('button', { name: /^cancel event$/i }));
    await waitFor(() => {
      expect(screen.getByText('The reason must be at most 300 characters.')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Cancel Show & Sell' })).toBeInTheDocument();
    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    // Exactly the cap is accepted, and surrounding whitespace is trimmed away.
    fireEvent.change(within(dialog).getByLabelText(/^Reason$/), {
      target: { value: `  ${'y'.repeat(300)}  ` },
    });
    await user.click(within(dialog).getByRole('button', { name: /^cancel event$/i }));
    await waitFor(() => {
      expect(capturedCancelInput).toBeDefined();
    });
    expect(capturedCancelInput).toMatchObject({
      showAndSellId: 'ss-1',
      reason: 'y'.repeat(300),
      expectedVersion: 3,
    });
  });

  test('a cancelled card shows the recorded reason and renders cleanly without one', async () => {
    const events: EventRow[] = [
      makeEvent({
        showAndSellId: 'ss-no-reason',
        locationName: 'Cancelled No Reason',
        effectiveStatus: 'CANCELLED',
        status: 'CANCELLED',
        cancellationReason: null,
      }),
      makeEvent({
        showAndSellId: 'ss-blank-reason',
        locationName: 'Cancelled Blank Reason',
        effectiveStatus: 'CANCELLED',
        status: 'CANCELLED',
        cancellationReason: '   ',
      }),
      makeEvent({
        showAndSellId: 'ss-with-reason',
        locationName: 'Cancelled With Reason',
        effectiveStatus: 'CANCELLED',
        status: 'CANCELLED',
        cancellationReason: '  Rained out  ',
      }),
    ];
    renderSection([eventsMock(events)]);
    await screen.findByText('Cancelled No Reason');

    // A null or blank reason records no line at all — no dangling "Reason:"
    // label on the card.
    expect(within(cardFor('Cancelled No Reason')).queryByText(/Reason:/)).not.toBeInTheDocument();
    expect(within(cardFor('Cancelled Blank Reason')).queryByText(/Reason:/)).not.toBeInTheDocument();
    // A recorded reason renders trimmed.
    expect(within(cardFor('Cancelled With Reason')).getByText('Reason: Rained out')).toBeInTheDocument();
  });

  test('offers Cancel Event on ENDED and REOPENED and withholds it on the locked pair', async () => {
    const events: EventRow[] = [
      makeEvent({
        showAndSellId: 'ss-ended',
        locationName: 'Ended Event',
        effectiveStatus: 'ENDED',
        status: 'ENDED',
      }),
      makeEvent({
        showAndSellId: 'ss-reopened',
        locationName: 'Reopened Event',
        effectiveStatus: 'REOPENED',
        status: 'REOPENED',
      }),
      makeEvent({
        showAndSellId: 'ss-finalized',
        locationName: 'Finalized Event',
        effectiveStatus: 'FINALIZED',
        status: 'FINALIZED',
      }),
      makeEvent({
        showAndSellId: 'ss-cancelled',
        locationName: 'Cancelled Event',
        effectiveStatus: 'CANCELLED',
        status: 'CANCELLED',
      }),
    ];
    renderSection([eventsMock(events)]);
    await screen.findByText('Ended Event');

    // Every unlocked status offers the action; the locked pair offers neither
    // Cancel Event nor Edit.
    for (const locationName of ['Ended Event', 'Reopened Event']) {
      expect(within(cardFor(locationName)).getByRole('button', { name: /^Cancel Event$/ })).toBeInTheDocument();
      expect(within(cardFor(locationName)).getByRole('button', { name: /^Edit$/ })).toBeInTheDocument();
    }
    for (const locationName of ['Finalized Event', 'Cancelled Event']) {
      expect(within(cardFor(locationName)).queryByRole('button', { name: /^Cancel Event$/ })).not.toBeInTheDocument();
      expect(within(cardFor(locationName)).queryByRole('button', { name: /^Edit$/ })).not.toBeInTheDocument();
    }
  });

  test('cancels an ACTIVE event: the dialog states the impact and submits the event’s version', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), cancelMock(), refetchedMock()]);
    await screen.findByText('Fairgrounds');

    // The ACTIVE card offers Cancel Event — the state the deployed defect hid.
    await user.click(within(cardFor('Fairgrounds')).getByRole('button', { name: /^Cancel Event$/ }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Cancelling releases the event/)).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText(/^Reason/), 'Weather forecast');
    await user.click(within(dialog).getByRole('button', { name: /^cancel event$/i }));

    await waitFor(() => {
      expect(capturedCancelInput).toBeDefined();
    });
    expect(capturedCancelInput).toMatchObject({
      showAndSellId: 'ss-2',
      reason: 'Weather forecast',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    await screen.findByText('Refetched Center');
  });

  test('surfaces a cancel mutation error, keeps the dialog open, and dismisses the alert', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock(LIST_EVENTS), cancelErrorMock]);
    await screen.findByText('Community Center');

    await user.click(within(cardFor('Community Center')).getByRole('button', { name: /^Cancel Event$/ }));
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText(/^Reason/), 'Weather forecast');
    await user.click(within(dialog).getByRole('button', { name: /^cancel event$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('cancel refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Cancel Show & Sell' })).toBeInTheDocument();

    const alert = within(dialog).getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(within(dialog).queryByText('cancel refused')).not.toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Cancel Show & Sell' })).toBeInTheDocument();
  });

  // ---------------------------------------------------------------------------
  // FUNC-3: legacy multi-day / DST fall-back window preservation in the edit
  // dialog, and FUNC-1: REOPENED window lock.
  // ---------------------------------------------------------------------------

  test('a legacy multi-day event opens datetime-local inputs and preserves the untouched endpoint', async () => {
    const user = userEvent.setup();
    // Multi-day event: Mar 1 09:00 CST – Mar 2 01:00 CST in America/Chicago.
    const multiDayEvent = makeEvent({
      showAndSellId: 'ss-multiday',
      locationName: 'Overnight Lodge',
      startAt: '2026-03-01T15:00:00.000Z',
      endAt: '2026-03-02T07:00:00.000Z',
    });
    renderSection([eventsMock([multiDayEvent]), updateMock(), refetchedMock()]);
    await screen.findByText('Overnight Lodge');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');

    // Legacy mode: two datetime-local inputs, no separate Date field.
    const startInput = within(dialog).getByLabelText(/^Start/);
    const endInput = within(dialog).getByLabelText(/^End/);
    expect(startInput).toHaveAttribute('type', 'datetime-local');
    expect(endInput).toHaveAttribute('type', 'datetime-local');
    expect(within(dialog).queryByLabelText(/^Date$/)).not.toBeInTheDocument();
    // Prefilled from the unit's wall clock.
    expect(startInput).toHaveValue('2026-03-01T09:00');
    expect(endInput).toHaveValue('2026-03-02T01:00');
    // The legacy-mode note is shown.
    expect(within(dialog).getByText(/multi-day or daylight-saving windows stay intact/)).toBeInTheDocument();

    // Editing ONLY Start preserves endAt verbatim — it does NOT collapse onto Day 1.
    fireEvent.change(startInput, { target: { value: '2026-03-01T10:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      startAt: '2026-03-01T16:00:00.000Z',
      endAt: '2026-03-02T07:00:00.000Z',
    });
  });

  test('a legacy multi-day event validates malformed datetime-local input', async () => {
    const user = userEvent.setup();
    const multiDayEvent = makeEvent({
      showAndSellId: 'ss-multiday2',
      locationName: 'Overnight Lodge 2',
      startAt: '2026-03-01T15:00:00.000Z',
      endAt: '2026-03-02T07:00:00.000Z',
    });
    renderSection([eventsMock([multiDayEvent]), updateMock(), refetchedMock()]);
    await screen.findByText('Overnight Lodge 2');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');

    // A malformed datetime-local value (no T separator) is refused.
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: 'not-a-datetime' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid start time.')).toBeInTheDocument();
    });
  });

  test('a second DST fall-back occurrence opens legacy mode and preserves the stored instant', async () => {
    const user = userEvent.setup();
    // 2026-10-25T01:30Z is the SECOND occurrence of 02:30 in Europe/Berlin
    // (02:30 CET, UTC+1). instantFromWallClock resolves 02:30 to the FIRST
    // occurrence (00:30Z, CEST), so a time-only input would shift the event.
    const dstEvent = makeEvent({
      showAndSellId: 'ss-dst',
      locationName: 'DST Event',
      startAt: '2026-10-25T01:30:00.000Z',
      endAt: '2026-10-25T05:00:00.000Z',
    });
    renderSection([eventsMock([dstEvent]), updateMock(), refetchedMock()], {
      unitTimezone: 'Europe/Berlin',
    });
    await screen.findByText('DST Event');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');

    // Legacy mode: datetime-local inputs.
    expect(within(dialog).getByLabelText(/^Start/)).toHaveAttribute('type', 'datetime-local');
    expect(within(dialog).getByLabelText(/^End/)).toHaveAttribute('type', 'datetime-local');
    // Prefilled: 01:30Z is 02:30 CET, 05:00Z is 06:00 CET.
    expect(within(dialog).getByLabelText(/^Start/)).toHaveValue('2026-10-25T02:30');
    expect(within(dialog).getByLabelText(/^End/)).toHaveValue('2026-10-25T06:00');

    // Editing ONLY Location Name omits startAt/endAt entirely.
    await user.clear(within(dialog).getByLabelText(/^Location Name/));
    await user.type(within(dialog).getByLabelText(/^Location Name/), 'Renamed DST Event');
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).not.toHaveProperty('startAt');
    expect(capturedUpdateInput).not.toHaveProperty('endAt');
  });

  test('editing only End on a DST fall-back event keeps startAt verbatim', async () => {
    const user = userEvent.setup();
    const dstEvent = makeEvent({
      showAndSellId: 'ss-dst2',
      locationName: 'DST Event 2',
      startAt: '2026-10-25T01:30:00.000Z',
      endAt: '2026-10-25T05:00:00.000Z',
    });
    renderSection([eventsMock([dstEvent]), updateMock(), refetchedMock()], {
      unitTimezone: 'Europe/Berlin',
    });
    await screen.findByText('DST Event 2');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');

    // Change only End: 06:00 -> 07:00 CET. Start is untouched, so its stored
    // instant (01:30Z, the second occurrence) is preserved verbatim — it must
    // NOT shift to 00:30Z (the first occurrence).
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '2026-10-25T07:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      startAt: '2026-10-25T01:30:00.000Z',
      endAt: '2026-10-25T06:00:00.000Z',
    });
  });

  test('a REOPENED event locks the window inputs and omits startAt/endAt on submit', async () => {
    const user = userEvent.setup();
    const reopenedEvent = makeEvent({
      showAndSellId: 'ss-reopened',
      locationName: 'Reopened Event',
      effectiveStatus: 'REOPENED',
      status: 'REOPENED',
    });
    renderSection([eventsMock([reopenedEvent]), updateMock(), refetchedMock()]);
    await screen.findByText('Reopened Event');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');

    // Date/Start/End are rendered but disabled.
    const dateInput = within(dialog).getByLabelText(/^Date/);
    const startInput = within(dialog).getByLabelText(/^Start/);
    const endInput = within(dialog).getByLabelText(/^End/);
    expect(dateInput).toBeDisabled();
    expect(startInput).toBeDisabled();
    expect(endInput).toBeDisabled();

    // The helper caption explains why.
    expect(within(dialog).getByText(/Reopened events cannot be rescheduled/)).toBeInTheDocument();

    // Location, address, and split method remain editable.
    expect(within(dialog).getByLabelText(/^Location Name/)).not.toBeDisabled();

    // Editing Location Name succeeds without sending startAt/endAt.
    await user.clear(within(dialog).getByLabelText(/^Location Name/));
    await user.type(within(dialog).getByLabelText(/^Location Name/), 'Fixed Location');
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).not.toHaveProperty('startAt');
    expect(capturedUpdateInput).not.toHaveProperty('endAt');
    expect(capturedUpdateInput).toMatchObject({
      locationName: 'Fixed Location',
    });
  });

  test('an event with latestFinalizationId also locks the edit window inputs', async () => {
    const user = userEvent.setup();
    const priorFinalized = makeEvent({
      showAndSellId: 'ss-prior-final',
      locationName: 'Prior Finalized',
      effectiveStatus: 'ENDED',
      status: 'ENDED',
      latestFinalizationId: 'fin-1',
    });
    renderSection([eventsMock([priorFinalized])]);
    await screen.findByText('Prior Finalized');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText(/^Date/)).toBeDisabled();
    expect(within(dialog).getByLabelText(/^Start/)).toBeDisabled();
    expect(within(dialog).getByLabelText(/^End/)).toBeDisabled();
  });

  test('clearing the edit dialog Date shows the date-specific validation error', async () => {
    const user = userEvent.setup();
    renderSection([eventsMock([makeEvent()])]);
    await screen.findByText('Community Center');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '' } });
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(screen.getByText('Enter a valid event date.')).toBeInTheDocument();
    });
  });

  test('editing a microsecond-precision stored window back to the same instant omits startAt/endAt', async () => {
    const user = userEvent.setup();
    const microEvent = makeEvent({
      showAndSellId: 'ss-micro',
      locationName: 'Micro Center',
      startAt: '2026-03-01T15:00:00.000000Z',
      endAt: '2026-03-01T23:00:00.000000Z',
    });
    renderSection([eventsMock([microEvent]), updateMock(), refetchedMock()]);
    await screen.findByText('Micro Center');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const dialog = await screen.findByRole('dialog');
    // Touch Start away and back to the prefill value (09:00 CST = 15:00:00.000Z)
    // and rename the location; equal timestamps must count as unchanged.
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '10:00' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '09:00' } });
    await user.clear(within(dialog).getByLabelText(/^Location Name/));
    await user.type(within(dialog).getByLabelText(/^Location Name/), 'Micro Center Renamed');
    await user.click(within(dialog).getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).not.toHaveProperty('startAt');
    expect(capturedUpdateInput).not.toHaveProperty('endAt');
  });

  test('update and cancel notify onInventoryChanged so Stock positions and versions refresh', async () => {
    const user = userEvent.setup();
    const onInventoryChanged = vi.fn();
    renderSection(
      [
        eventsMock([makeEvent()]),
        updateMock(),
        eventsMock([makeEvent({ version: 4 })]),
        cancelMock(),
        refetchedMock(),
      ],
      { onInventoryChanged },
    );
    await screen.findByText('Community Center');

    await user.click(screen.getByRole('button', { name: /^Edit$/ }));
    const editDialog = await screen.findByRole('dialog');
    await user.clear(within(editDialog).getByLabelText(/^Location Name/));
    await user.type(within(editDialog).getByLabelText(/^Location Name/), 'Updated Center');
    await user.click(within(editDialog).getByRole('button', { name: /^save changes$/i }));
    await waitFor(() => {
      expect(onInventoryChanged).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /^Cancel Event$/ }));
    const cancelDialog = await screen.findByRole('dialog');
    await user.click(within(cancelDialog).getByRole('button', { name: /^cancel event$/i }));
    await waitFor(() => {
      expect(onInventoryChanged).toHaveBeenCalledTimes(2);
    });
  });
});

// ---------------------------------------------------------------------------
// The shared CreateShowAndSellDialog (P2-F1): the canonical create dialog the
// unit campaign section and the /show-sells hub both mount. Covered directly
// here so the target-selection behavior (single vs. multiple unit campaigns)
// is pinned independently of the section's query/mutation wiring.
// ---------------------------------------------------------------------------

/** The create dialog's submit signature, for typed mock functions. */
type SubmitShowAndSell = (submission: CreateShowAndSellSubmission, idempotencyKey: string) => Promise<void>;

describe('CreateShowAndSellDialog', () => {
  /** The single-target fixture: the unit campaign section's own shape (label unused). */
  const SINGLE_TARGET: CreateShowAndSellTarget = {
    unitId: 'unit-1',
    unitCampaignId: 'uc-1',
    label: '',
    unitTimezone: 'America/Chicago',
    defaultSplitMethod: 'EQUAL',
  };

  /** A second target in a different zone with a different split default. */
  const SECOND_TARGET: CreateShowAndSellTarget = {
    unitId: 'unit-2',
    unitCampaignId: 'uc-2',
    label: 'Pack 5678 · Spring 2026',
    unitTimezone: 'America/New_York',
    defaultSplitMethod: 'TIME_WORKED',
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('a single target omits the Unit Campaign select and submits that target’s ids and window', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onSubmit = vi.fn<SubmitShowAndSell>().mockResolvedValue(undefined);
    render(
      <CreateShowAndSellDialog open targets={[SINGLE_TARGET]} isLoading={false} onClose={onClose} onSubmit={onSubmit} />,
    );
    const dialog = await screen.findByRole('dialog');

    // The identical single-target UI: title, fields, and NO Unit Campaign select.
    expect(screen.getByRole('heading', { name: 'Create Show & Sell' })).toBeInTheDocument();
    expect(within(dialog).queryByRole('combobox', { name: /^unit campaign$/i })).not.toBeInTheDocument();

    await user.type(within(dialog).getByLabelText(/^Location Name/), 'Popcorn Stand');
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2026-04-01' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '10:00' } });
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '18:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });
    // April 1 is CDT (UTC-5) in America/Chicago: 10:00 local is 15:00Z, 18:00 local is 23:00Z.
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      unitId: 'unit-1',
      unitCampaignId: 'uc-1',
      locationName: 'Popcorn Stand',
      address: null,
      startAt: '2026-04-01T15:00:00.000Z',
      endAt: '2026-04-01T23:00:00.000Z',
      splitMethod: 'EQUAL',
    });
    expect(onSubmit.mock.calls[0][1]).toBe('test-idempotency-key');
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  test('multiple targets: the select switches the submitted ids, the default split method, and the window timezone', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<SubmitShowAndSell>().mockResolvedValue(undefined);
    const targets: CreateShowAndSellTarget[] = [
      { ...SINGLE_TARGET, label: 'Pack 1234 · Fall 2026' },
      SECOND_TARGET,
    ];
    render(
      <CreateShowAndSellDialog open targets={targets} isLoading={false} onClose={vi.fn()} onSubmit={onSubmit} />,
    );
    const dialog = await screen.findByRole('dialog');

    // The select renders one option per target; the split method starts at the first target's default.
    expect(within(dialog).getByRole('combobox', { name: /^unit campaign$/i })).toBeInTheDocument();
    expect(within(dialog).getByText('Equal Split')).toBeInTheDocument();
    expect(within(dialog).queryByText('Split by Actual Time Worked')).not.toBeInTheDocument();

    await pickOption(user, dialog, /^unit campaign$/i, 'Pack 5678 · Spring 2026');

    // Switching targets follows the new target's default split method.
    expect(within(dialog).getByText('Split by Actual Time Worked')).toBeInTheDocument();

    await user.type(within(dialog).getByLabelText(/^Location Name/), 'Fair Stand');
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2026-04-01' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '10:00' } });
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '18:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });
    // April 1 is EDT (UTC-4) in America/New_York: the same wall times resolve
    // one hour LATER in UTC than in Chicago (14:00Z / 22:00Z).
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      unitId: 'unit-2',
      unitCampaignId: 'uc-2',
      locationName: 'Fair Stand',
      startAt: '2026-04-01T14:00:00.000Z',
      endAt: '2026-04-01T22:00:00.000Z',
      splitMethod: 'TIME_WORKED',
    });
  });

  test('a target the caller removes while the dialog is open falls back to the first target', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<SubmitShowAndSell>().mockResolvedValue(undefined);
    const utils = render(
      <CreateShowAndSellDialog
        open
        targets={[{ ...SINGLE_TARGET, label: 'Pack 1234 · Fall 2026' }, SECOND_TARGET]}
        isLoading={false}
        onClose={vi.fn()}
        onSubmit={onSubmit}
      />,
    );
    const dialog = await screen.findByRole('dialog');
    await pickOption(user, dialog, /^unit campaign$/i, 'Pack 5678 · Spring 2026');

    // The caller shrinks the list while the dialog is open: the stale selection
    // must not blank the form — it falls back to the remaining target.
    utils.rerender(
      <CreateShowAndSellDialog open targets={[SINGLE_TARGET]} isLoading={false} onClose={vi.fn()} onSubmit={onSubmit} />,
    );
    expect(within(dialog).queryByRole('combobox', { name: /^unit campaign$/i })).not.toBeInTheDocument();

    await user.type(within(dialog).getByLabelText(/^Location Name/), 'Fallback Stand');
    fireEvent.change(within(dialog).getByLabelText(/^Date/), { target: { value: '2026-04-01' } });
    fireEvent.change(within(dialog).getByLabelText(/^Start/), { target: { value: '10:00' } });
    fireEvent.change(within(dialog).getByLabelText(/^End/), { target: { value: '18:00' } });
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });
    // The fallback target's ids and timezone drive the submission.
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      unitId: 'unit-1',
      unitCampaignId: 'uc-1',
      startAt: '2026-04-01T15:00:00.000Z',
      endAt: '2026-04-01T23:00:00.000Z',
    });
  });

  test('removing the selected target while 2+ targets remain keeps the select on the fallback target', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<SubmitShowAndSell>().mockResolvedValue(undefined);
    const thirdTarget: CreateShowAndSellTarget = {
      unitId: 'unit-3',
      unitCampaignId: 'uc-3',
      label: 'Pack 9012 · Summer 2026',
      unitTimezone: 'America/Denver',
      defaultSplitMethod: 'EQUAL',
    };
    const utils = render(
      <CreateShowAndSellDialog
        open
        targets={[{ ...SINGLE_TARGET, label: 'Pack 1234 · Fall 2026' }, SECOND_TARGET, thirdTarget]}
        isLoading={false}
        onClose={vi.fn()}
        onSubmit={onSubmit}
      />,
    );
    const dialog = await screen.findByRole('dialog');
    await pickOption(user, dialog, /^unit campaign$/i, 'Pack 5678 · Spring 2026');

    // The caller removes the SELECTED target while two targets remain: the
    // select must not bind to the stale key (an out-of-range blank) — it
    // shows the fallback first target, and the split method follows that
    // target's default again.
    utils.rerender(
      <CreateShowAndSellDialog
        open
        targets={[{ ...SINGLE_TARGET, label: 'Pack 1234 · Fall 2026' }, thirdTarget]}
        isLoading={false}
        onClose={vi.fn()}
        onSubmit={onSubmit}
      />,
    );

    expect(within(dialog).getByText('Pack 1234 · Fall 2026')).toBeInTheDocument();
    expect(within(dialog).queryByText('Pack 5678 · Spring 2026')).not.toBeInTheDocument();
    expect(within(dialog).getByText('Equal Split')).toBeInTheDocument();
    expect(within(dialog).queryByText('Split by Actual Time Worked')).not.toBeInTheDocument();
  });

  test('a manual split-method override does not carry over when the active target falls back to another', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<SubmitShowAndSell>().mockResolvedValue(undefined);
    // Target B shares Target A's default split method, so the user's manual
    // pick on B (TIME_WORKED — B's non-default) is distinguishable from A's
    // default (EQUAL) once B is removed and the dialog falls back to A.
    const targetB: CreateShowAndSellTarget = {
      ...SECOND_TARGET,
      defaultSplitMethod: 'EQUAL',
    };
    const utils = render(
      <CreateShowAndSellDialog
        open
        targets={[{ ...SINGLE_TARGET, label: 'Pack 1234 · Fall 2026' }, targetB]}
        isLoading={false}
        onClose={vi.fn()}
        onSubmit={onSubmit}
      />,
    );
    const dialog = await screen.findByRole('dialog');

    // Select Target B, then manually pick its NON-default split method.
    await pickOption(user, dialog, /^unit campaign$/i, 'Pack 5678 · Spring 2026');
    await pickOption(user, dialog, /^split method$/i, 'Split by Actual Time Worked');
    expect(within(dialog).getByText('Split by Actual Time Worked')).toBeInTheDocument();

    // The caller removes Target B: the dialog falls back to Target A, and the
    // split method must reset to A's default (Equal Split). The stale override
    // picked against B must not carry over.
    utils.rerender(
      <CreateShowAndSellDialog
        open
        targets={[{ ...SINGLE_TARGET, label: 'Pack 1234 · Fall 2026' }]}
        isLoading={false}
        onClose={vi.fn()}
        onSubmit={onSubmit}
      />,
    );
    expect(within(dialog).getByText('Equal Split')).toBeInTheDocument();
    expect(within(dialog).queryByText('Split by Actual Time Worked')).not.toBeInTheDocument();

    // The user can still manually pick a new split method on the fallback
    // target and submit it.
    await pickOption(user, dialog, /^split method$/i, 'Split by Actual Time Worked');
    await fillCreateForm(user, dialog);
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });
    // Target A's ids and timezone drive the submission; the re-picked split
    // method (TIME_WORKED) is what submits, not the removed target's state.
    expect(onSubmit.mock.calls[0][0]).toMatchObject({
      unitId: 'unit-1',
      unitCampaignId: 'uc-1',
      startAt: '2026-04-01T15:00:00.000Z',
      endAt: '2026-04-01T23:00:00.000Z',
      splitMethod: 'TIME_WORKED',
    });
  });

  test('a non-Error mutation rejection surfaces the fallback message and the alert dismisses', async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn<SubmitShowAndSell>().mockRejectedValue('boom');
    render(
      <CreateShowAndSellDialog open targets={[SINGLE_TARGET]} isLoading={false} onClose={vi.fn()} onSubmit={onSubmit} />,
    );
    const dialog = await screen.findByRole('dialog');
    await fillCreateForm(user, dialog);
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));

    await waitFor(() => {
      expect(within(dialog).getByText('Failed to create Show & Sell.')).toBeInTheDocument();
    });
    // The dialog stays open after the error, and the alert is dismissible.
    expect(screen.getByRole('heading', { name: 'Create Show & Sell' })).toBeInTheDocument();
    const alert = within(dialog).getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(within(dialog).queryByText('Failed to create Show & Sell.')).not.toBeInTheDocument();
    });
  });

  test('an unchanged retry replays the same idempotency key; an edit mints a fresh one', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const onSubmit = vi.fn<SubmitShowAndSell>()
      .mockRejectedValueOnce(new Error('first attempt failed'))
      .mockResolvedValue(undefined);
    render(
      <CreateShowAndSellDialog open targets={[SINGLE_TARGET]} isLoading={false} onClose={onClose} onSubmit={onSubmit} />,
    );
    const dialog = await screen.findByRole('dialog');
    await fillCreateForm(user, dialog);

    // The first attempt is rejected: the dialog stays open and mints one key.
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(within(dialog).getByText('first attempt failed')).toBeInTheDocument();
    });
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);

    // Retrying the UNCHANGED form replays the same key — no second mint.
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(2);
    });
    expect(onSubmit.mock.calls[1][1]).toBe('test-idempotency-key');
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);

    // An EDIT to the fingerprinted payload mints a fresh key on the next attempt.
    await user.type(within(dialog).getByLabelText(/^Location Name/), ' Suite 2');
    await user.click(within(dialog).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(3);
    });
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(2);
    expect(onSubmit.mock.calls[2][0]).toMatchObject({ locationName: 'Popcorn Stand Suite 2' });
  });

  test('a mutation in flight locks the dialog: controls disable and backdrop/Escape cannot close it', async () => {
    const onClose = vi.fn();
    const onSubmit = vi.fn<SubmitShowAndSell>().mockResolvedValue(undefined);
    render(
      <CreateShowAndSellDialog open targets={[SINGLE_TARGET]} isLoading onClose={onClose} onSubmit={onSubmit} />,
    );
    const dialog = await screen.findByRole('dialog');

    // Every control is disabled while the mutation is in flight.
    for (const label of [/^Location Name/, /^Address/, /^Date/, /^Start/, /^End/]) {
      expect(within(dialog).getByLabelText(label)).toBeDisabled();
    }
    expect(within(dialog).getByRole('button', { name: /^Cancel$/ })).toBeDisabled();
    expect(within(dialog).getByRole('button', { name: /^create show & sell$/i })).toBeDisabled();

    // Backdrop clicks and Escape are both refused: the close lock holds.
    const backdrop = document.querySelector('.MuiBackdrop-root');
    expect(backdrop).not.toBeNull();
    fireEvent.click(backdrop as Element);
    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
  });

  test('a mutation pending when the dialog unmounts cannot close a reopened dialog', async () => {
    const user = userEvent.setup();
    let resolveFirst!: () => void;
    const firstSubmission = new Promise<void>((resolve) => {
      resolveFirst = resolve;
    });
    const onCloseFirst = vi.fn();
    const onCloseSecond = vi.fn();
    const onSubmit = vi.fn<SubmitShowAndSell>().mockReturnValue(firstSubmission);

    const first = render(
      <CreateShowAndSellDialog
        open
        targets={[SINGLE_TARGET]}
        isLoading={false}
        onClose={onCloseFirst}
        onSubmit={onSubmit}
      />,
    );
    const firstDialog = await screen.findByRole('dialog');
    await fillCreateForm(user, firstDialog);
    await user.click(within(firstDialog).getByRole('button', { name: /^create show & sell$/i }));
    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });

    // The dialog unmounts (the caller closed it) while the mutation is still
    // in flight, and a fresh instance opens in its place.
    first.unmount();
    render(
      <CreateShowAndSellDialog
        open
        targets={[SINGLE_TARGET]}
        isLoading={false}
        onClose={onCloseSecond}
        onSubmit={onSubmit}
      />,
    );
    const secondDialog = await screen.findByRole('dialog');

    // The stale promise resolves. Its continuation was queued before this
    // test's await resumes, so by then the unmounted instance has either
    // fired its close handler (the bug) or skipped it (the guard); the
    // reopened dialog must survive either way.
    resolveFirst();
    await firstSubmission;
    expect(onCloseFirst).not.toHaveBeenCalled();
    expect(onCloseSecond).not.toHaveBeenCalled();
    expect(secondDialog).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  test('an empty targets array renders nothing', () => {
    const { container } = render(
      <CreateShowAndSellDialog
        open
        targets={[]}
        isLoading={false}
        onClose={vi.fn()}
        onSubmit={vi.fn<SubmitShowAndSell>().mockResolvedValue(undefined)}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  test('a closed dialog renders nothing even with targets', () => {
    const { container } = render(
      <CreateShowAndSellDialog
        open={false}
        targets={[SINGLE_TARGET]}
        isLoading={false}
        onClose={vi.fn()}
        onSubmit={vi.fn<SubmitShowAndSell>().mockResolvedValue(undefined)}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
