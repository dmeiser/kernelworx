
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import {
  type EventUnitContext,
  EventActionDialogs,
  type PendingEventAction,
} from '../src/components/showSell/EventDialogs';
import { CANCEL_SHOW_AND_SELL, CREATE_SHOW_AND_SELL, UPDATE_SHOW_AND_SELL } from '../src/lib/graphql';
import type { GqlShowAndSellAdminFieldsFragment } from '../src/types/graphql-generated';
import { chooseOption, clearAndType, clearField, typeInto } from './helpers/unitUi';

type User = ReturnType<typeof userEvent.setup>;

const UC = 'UNITCAMP#pack-3149-fall';
const SSE = 'SSE#library';

const UNIT: EventUnitContext = {
  unitCampaignId: UC,
  timezone: 'America/Denver',
  splitDefault: 'EQUAL',
  campaignName: 'Fall Popcorn 2026',
};

function eventFixture(overrides: Partial<GqlShowAndSellAdminFieldsFragment> = {}): GqlShowAndSellAdminFieldsFragment {
  return {
    __typename: 'ShowAndSellAdmin',
    showAndSellId: SSE,
    unitId: 'UNIT#pack-3149',
    unitCampaignId: UC,
    locationName: 'Library on Main',
    address: '200 Main St',
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T18:30:00.000Z',
    status: 'SCHEDULED',
    splitMethod: 'EQUAL',
    weOweEnabled: true,
    productIds: ['PROD#caramel'],
    allocations: [],
    slots: [],
    version: 3,
    createdAt: '2026-03-01T15:00:00.000Z',
    updatedAt: '2026-03-20T15:00:00.000Z',
    createdByAccountId: 'ACCOUNT#admin',
    updatedByAccountId: 'ACCOUNT#admin',
    cancelledByAccountId: null,
    cancelledAt: null,
    cancellationReason: null,
    ...overrides,
  };
}

const FIRST_KEY = 'test-idem-1';

let keySequence = 0;

beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

function renderDialogs(
  pending: PendingEventAction,
  mocks: MockedResponse[] = [],
  liveEvent?: (showAndSellId: string) => never,
) {
  const harness = { onClose: vi.fn(), onRefresh: vi.fn(), onCancelled: vi.fn() };
  render(
    <MockedProvider mocks={mocks}>
      <EventActionDialogs
        pending={pending}
        context={UNIT}
        onClose={harness.onClose}
        onRefresh={harness.onRefresh}
        onCancelled={harness.onCancelled}
        liveEvent={liveEvent}
      />
    </MockedProvider>,
  );
  return harness;
}

describe('EVT-M-01: creating an event', () => {
  it('writes the words the admin typed, as UTC instants in the Unit zone', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'create' }, [
      {
        request: {
          query: CREATE_SHOW_AND_SELL,
          variables: {
            input: {
              unitCampaignId: UC,
              locationName: 'Library on Main',
              address: '200 Main St',
              startAt: '2026-03-28T15:00:00.000Z',
              endAt: '2026-03-28T18:30:00.000Z',
              splitMethod: null,
              weOweEnabled: true,
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        result: { data: { createShowAndSell: eventFixture() } },
      },
    ]);

    await typeInto('event-location-input', 'Library on Main', user);
    await typeInto('event-address-input', '200 Main St', user);
    await typeInto('event-start-input', '2026-03-28T09:00', user);
    await typeInto('event-end-input', '2026-03-28T12:30', user);
    await user.click(screen.getByTestId('event-we-owe-switch'));
    await user.click(screen.getByTestId('submit-create-event'));

    await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
    expect(harness.onRefresh).toHaveBeenCalledTimes(1);
  });

  it('carries the split override only when the admin chose one', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'create' }, [
      {
        request: {
          query: CREATE_SHOW_AND_SELL,
          variables: {
            input: {
              unitCampaignId: UC,
              locationName: 'Library on Main',
              address: null,
              startAt: '2026-03-28T15:00:00.000Z',
              endAt: '2026-03-28T18:30:00.000Z',
              splitMethod: 'TIME_WORKED',
              weOweEnabled: false,
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        result: { data: { createShowAndSell: eventFixture() } },
      },
    ]);

    await typeInto('event-location-input', 'Library on Main', user);
    await typeInto('event-start-input', '2026-03-28T09:00', user);
    await typeInto('event-end-input', '2026-03-28T12:30', user);
    await chooseOption('event-split-select', 'Split by worked time', user);
    await user.click(screen.getByTestId('submit-create-event'));

    await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
  });

  it('refuses a form whose location is missing, with the field’s own sentence and no write', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'create' }, []);

    await typeInto('event-start-input', '2026-03-28T09:00', user);
    await typeInto('event-end-input', '2026-03-28T12:30', user);
    await user.click(screen.getByTestId('submit-create-event'));

    await screen.findByText('Name where the event is, such as “Kroger on Monroe”.');
    expect(harness.onClose).not.toHaveBeenCalled();
  });

  it('refuses an end that is not after the start, before any write', async () => {
    const user = userEvent.setup();
    renderDialogs({ kind: 'create' }, []);

    await typeInto('event-location-input', 'Library on Main', user);
    await typeInto('event-start-input', '2026-03-28T12:30', user);
    await typeInto('event-end-input', '2026-03-28T09:00', user);
    await user.click(screen.getByTestId('submit-create-event'));

    await screen.findByText('The end must be after the start — an event cannot end before it begins.');
  });

  it('keeps the form when the create write is refused, and says why in the refusal’s words', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'create' }, [
      {
        request: {
          query: CREATE_SHOW_AND_SELL,
          variables: {
            input: {
              unitCampaignId: UC,
              locationName: 'Library on Main',
              address: null,
              startAt: '2026-03-28T15:00:00.000Z',
              endAt: '2026-03-28T18:30:00.000Z',
              splitMethod: null,
              weOweEnabled: false,
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        error: new GraphQLError('This Unit is at its event limit.', { extensions: { errorCode: 'INVALID_INPUT' } }),
      },
    ]);

    await typeInto('event-location-input', 'Library on Main', user);
    await typeInto('event-start-input', '2026-03-28T09:00', user);
    await typeInto('event-end-input', '2026-03-28T12:30', user);
    await user.click(screen.getByTestId('submit-create-event'));

    await screen.findByText('This Unit is at its event limit.');
    expect(harness.onClose).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Where is it')).toHaveValue('Library on Main');
  });

  it('mounts no dialog at all when no action is pending', () => {
    renderDialogs(null);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('names the zone the times are entered in, because a wrong-zone reading moves the event', () => {
    renderDialogs({ kind: 'create' });
    expect(screen.getByTestId('event-timezone-note')).toHaveTextContent('Times are entered in America/Denver');
  });

  it('opens with focus moved into the dialog, so keyboard and mobile flow start in the same place', () => {
    renderDialogs({ kind: 'create' });
    expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement | null);
  });

  it('closes on Escape, the dismissal a keyboard-only admin reaches for', () => {
    const harness = renderDialogs({ kind: 'create' });
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(harness.onClose).toHaveBeenCalledTimes(1);
  });
});

describe('EVT-M-02: editing an event', () => {
  it('shows the stored interval in the Unit zone and locks every time field', () => {
    renderDialogs({ kind: 'edit', event: eventFixture() });

    expect(screen.getByTestId('edit-event-times')).toHaveTextContent('9:00 AM');
    expect(screen.getByTestId('times-immutable-note')).toHaveTextContent('read-only');
    expect(screen.getByLabelText('Starts')).toBeDisabled();
    expect(screen.getByLabelText('Ends')).toBeDisabled();
  });

  it('saves location, address and the split, with the version it read and no times', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'edit', event: eventFixture() }, [
      {
        request: {
          query: UPDATE_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              locationName: 'Library on Main',
              address: '210 Main St',
              splitMethod: 'EQUAL',
              weOweEnabled: true,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        result: { data: { updateShowAndSell: eventFixture({ address: '210 Main St' }) } },
      },
    ]);

    await clearAndType('event-address-input', '210 Main St', user);
    await user.click(screen.getByTestId('submit-edit-event'));

    await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
    expect(harness.onRefresh).toHaveBeenCalledTimes(1);
  });

  it('refuses an edit that would empty the location, with no write', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'edit', event: eventFixture() }, []);

    await clearField('event-location-input', user);
    await user.click(screen.getByTestId('submit-edit-event'));

    await screen.findByText('Name where the event is, such as “Kroger on Monroe”.');
    expect(harness.onClose).not.toHaveBeenCalled();
  });

  it('reloads the board and says so when the row moved under the dialog', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'edit', event: eventFixture() }, [
      {
        request: {
          query: UPDATE_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              locationName: 'Library on Main',
              address: '200 Main St',
              splitMethod: 'EQUAL',
              weOweEnabled: true,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        error: new GraphQLError('The row already moved.', {
          extensions: { errorCode: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
    ]);

    await user.click(screen.getByTestId('submit-edit-event'));

    await screen.findByText(/already moved/);
    await waitFor(() => expect(harness.onRefresh).toHaveBeenCalledTimes(1));
    expect(harness.onClose).not.toHaveBeenCalled();
  });

  it('sends the Unit’s current default when the admin chooses “inherit”', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'edit', event: eventFixture({ splitMethod: 'TIME_WORKED' }) }, [
      {
        request: {
          query: UPDATE_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              locationName: 'Library on Main',
              address: '200 Main St',
              splitMethod: 'EQUAL',
              weOweEnabled: true,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        result: { data: { updateShowAndSell: eventFixture({ splitMethod: 'EQUAL' }) } },
      },
    ]);

    await chooseOption('event-split-select', 'Inherit the Unit default', user);
    await user.click(screen.getByTestId('submit-edit-event'));

    await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
  });

  it('offers nothing on an event that is finalized or cancelled', () => {
    renderDialogs({ kind: 'edit', event: eventFixture({ status: 'FINALIZED' }) });

    expect(screen.getByLabelText('Where is it')).toBeDisabled();
    expect(screen.getByLabelText('Address')).toBeDisabled();
    const split = screen.getByTestId('event-split-select').querySelector('.MuiSelect-select') as HTMLElement;
    expect(split).toHaveClass('Mui-disabled');
    expect(split).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByTestId('event-we-owe-switch')).toHaveClass('Mui-disabled');
  });
});

describe('EVT-M-03: cancelling an event', () => {
  it('states that signups are cancelled but downloaded calendar invites are not updated', () => {
    renderDialogs({ kind: 'cancel', event: eventFixture() });

    const consequence = screen.getByTestId('cancel-consequence');
    expect(consequence).toHaveTextContent('cancels every Scout signup');
    expect(consequence).toHaveTextContent('Downloaded calendar invites are snapshots');
    expect(consequence).toHaveTextContent('not updated');
    expect(consequence).not.toHaveTextContent('calendar commitment');
  });

  it('states the consequence, names the interval, and refuses to cancel without a reason', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'cancel', event: eventFixture() }, []);

    expect(screen.getByTestId('cancel-consequence')).toHaveTextContent('releases every stock allocation');
    expect(screen.getByTestId('cancel-event-when')).toHaveTextContent('9:00 AM');

    await user.click(screen.getByTestId('submit-cancel-event'));

    await screen.findByText('Say why this event is being cancelled — the reason is kept in the audit record.');
    expect(harness.onCancelled).not.toHaveBeenCalled();
  });

  it('cancels with the version it read and reports what the server released', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'cancel', event: eventFixture() }, [
      {
        request: {
          query: CANCEL_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              reason: 'Store closed for the holiday',
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        result: {
          data: {
            cancelShowAndSell: {
              __typename: 'CancelShowAndSellResult',
              event: eventFixture({ status: 'CANCELLED' }),
              releasedAllocations: [{ __typename: 'ShowAndSellAllocation', productId: 'PROD#caramel' }],
              cancelledSignups: [
                { __typename: 'ShowAndSellSignup', profileId: 'PROFILE#avery' },
                { __typename: 'ShowAndSellSignup', profileId: 'PROFILE#blake' },
              ],
            },
          },
        },
      },
    ]);

    await typeInto('cancellation-reason-input', 'Store closed for the holiday', user);
    await user.click(screen.getByTestId('submit-cancel-event'));

    await waitFor(() =>
      expect(harness.onCancelled).toHaveBeenCalledWith({ locationName: 'Library on Main', released: 1, signups: 2 }),
    );
  });

  it('replays the same write on the same idempotency key when the transport fails', async () => {
    const user = userEvent.setup();
    const variables = {
      input: {
        showAndSellId: SSE,
        reason: 'Store closed for the holiday',
        version: { expectedVersion: 3 },
        idempotency: { idempotencyKey: FIRST_KEY },
      },
    };
    const harness = renderDialogs({ kind: 'cancel', event: eventFixture() }, [
      {
        request: { query: CANCEL_SHOW_AND_SELL, variables },
        error: new GraphQLError('The service is busy.', { extensions: { errorCode: 'RESOURCE_BUSY' } }),
      },
      {
        request: { query: CANCEL_SHOW_AND_SELL, variables },
        result: {
          data: {
            cancelShowAndSell: {
              __typename: 'CancelShowAndSellResult',
              event: eventFixture({ status: 'CANCELLED' }),
              releasedAllocations: [],
              cancelledSignups: [],
            },
          },
        },
      },
    ]);

    await typeInto('cancellation-reason-input', 'Store closed for the holiday', user);
    await user.click(screen.getByTestId('submit-cancel-event'));
    await screen.findByText(/nothing was changed/);

    await user.click(screen.getByTestId('submit-cancel-event'));
    await waitFor(() => expect(harness.onCancelled).toHaveBeenCalledTimes(1));
  });

  it('reloads and says so when the event moved under the cancel dialog', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'cancel', event: eventFixture() }, [
      {
        request: {
          query: CANCEL_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              reason: 'Store closed for the holiday',
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        error: new GraphQLError('The row already moved.', {
          extensions: { errorCode: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
    ]);

    await typeInto('cancellation-reason-input', 'Store closed for the holiday', user);
    await user.click(screen.getByTestId('submit-cancel-event'));

    await screen.findByText(/already moved/);
    await waitFor(() => expect(harness.onRefresh).toHaveBeenCalledTimes(1));
    expect(harness.onCancelled).not.toHaveBeenCalled();
  });

  it('§6.1: recreating an event that had no address leaves the address box empty', async () => {
    renderDialogs({ kind: 'recreate', from: eventFixture({ status: 'CANCELLED', address: null }) });

    expect(screen.getByLabelText('Where is it')).toHaveValue('Library on Main');
    expect(screen.getByLabelText('Address')).toHaveValue('');
  });
});

function renderLiveRows(
  pending: PendingEventAction,
  refreshed: GqlShowAndSellAdminFieldsFragment,
  mocks: MockedResponse[],
) {
  const harness = { onClose: vi.fn(), onRefresh: vi.fn(), onCancelled: vi.fn() };
  const Host = () => {
    const [rows, setRows] = useState<GqlShowAndSellAdminFieldsFragment[]>([rowOf(pending)]);
    const refresh = async () => {
      harness.onRefresh();
      setRows([refreshed]);
    };
    return (
      <MockedProvider mocks={mocks}>
        <EventActionDialogs
          pending={pending}
          context={UNIT}
          onClose={harness.onClose}
          onRefresh={refresh}
          onCancelled={harness.onCancelled}
          liveEvent={(target) => rows.find((row) => idOf(row) === target) ?? null}
        />
      </MockedProvider>
    );
  };
  render(<Host />);
  return harness;
}

function rowOf(pending: PendingEventAction): GqlShowAndSellAdminFieldsFragment {
  return (pending && 'event' in pending ? pending.event : eventFixture()) as GqlShowAndSellAdminFieldsFragment;
}

function selectedOptionName(): string | null {
  const chosen = screen.getAllByRole('option').find((option) => option.getAttribute('aria-selected') === 'true');
  return chosen?.textContent ?? null;
}

function idOf(row: GqlShowAndSellAdminFieldsFragment): string {
  return row.showAndSellId;
}

describe('EVT-M-02/03: a stale write is retried against the row the page re-read', () => {
  it('saves on the second attempt, with the version the reload brought back', async () => {
    const user = userEvent.setup();
    const harness = renderLiveRows({ kind: 'edit', event: eventFixture() }, eventFixture({ version: 7 }), [
      {
        request: {
          query: UPDATE_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              locationName: 'Library on Main',
              address: '210 Main St',
              splitMethod: 'EQUAL',
              weOweEnabled: true,
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        error: new GraphQLError('The row already moved.', {
          extensions: { errorCode: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
      {
        request: {
          query: UPDATE_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              locationName: 'Library on Main',
              address: '210 Main St',
              splitMethod: 'EQUAL',
              weOweEnabled: true,
              version: { expectedVersion: 7 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: { data: { updateShowAndSell: eventFixture({ version: 7, address: '210 Main St' }) } },
      },
    ]);

    await clearAndType('event-address-input', '210 Main St', user);
    await user.click(screen.getByTestId('submit-edit-event'));
    await screen.findByText(/already moved/);

    expect(screen.getByLabelText('Address')).toHaveValue('210 Main St');
    await user.click(screen.getByTestId('submit-edit-event'));

    await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
    expect(harness.onRefresh).toHaveBeenCalledTimes(2);
  });

  it('cancels on the second attempt, with the version the reload brought back', async () => {
    const user = userEvent.setup();
    const harness = renderLiveRows({ kind: 'cancel', event: eventFixture() }, eventFixture({ version: 9 }), [
      {
        request: {
          query: CANCEL_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              reason: 'Store closed for the holiday',
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        error: new GraphQLError('The row already moved.', {
          extensions: { errorCode: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
      {
        request: {
          query: CANCEL_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              reason: 'Store closed for the holiday',
              version: { expectedVersion: 9 },
              idempotency: { idempotencyKey: 'test-idem-2' },
            },
          },
        },
        result: {
          data: {
            cancelShowAndSell: {
              __typename: 'CancelShowAndSellResult',
              event: eventFixture({ version: 9, status: 'CANCELLED' }),
              releasedAllocations: [],
              cancelledSignups: [],
            },
          },
        },
      },
    ]);

    await typeInto('cancellation-reason-input', 'Store closed for the holiday', user);
    await user.click(screen.getByTestId('submit-cancel-event'));
    await screen.findByText(/already moved/);
    expect(screen.getByLabelText('Why is it being cancelled')).toHaveValue('Store closed for the holiday');

    await user.click(screen.getByTestId('submit-cancel-event'));
    await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
    expect(harness.onCancelled).toHaveBeenCalledTimes(1);
  });

  it('leaves a create alone: a replacement event has no row to re-read', async () => {
    const user = userEvent.setup();
    const from = eventFixture({ status: 'CANCELLED' });
    const harness = renderLiveRows({ kind: 'recreate', from }, eventFixture({ version: 7 }), [
      {
        request: {
          query: CREATE_SHOW_AND_SELL,
          variables: {
            input: {
              unitCampaignId: UC,
              locationName: 'Library on Main',
              address: '200 Main St',
              startAt: '2026-04-04T15:00:00.000Z',
              endAt: '2026-04-04T18:30:00.000Z',
              splitMethod: null,
              weOweEnabled: false,
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        result: { data: { createShowAndSell: eventFixture({ showAndSellId: 'SSE#makeup' }) } },
      },
    ]);

    await typeInto('event-start-input', '2026-04-04T09:00', user);
    await typeInto('event-end-input', '2026-04-04T12:30', user);
    await user.click(screen.getByTestId('submit-create-event'));

    await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
  });
});

describe('EVT-M-01: two events that look alike are still two events', () => {
  it('starts a new write intent every time the create dialog is opened', async () => {
    const user = userEvent.setup();
    const harness = { onClose: vi.fn(), onRefresh: vi.fn(), onCancelled: vi.fn() };
    const body = (idempotencyKey: string) => ({
      unitCampaignId: UC,
      locationName: 'Library on Main',
      address: '200 Main St',
      startAt: '2026-03-28T15:00:00.000Z',
      endAt: '2026-03-28T18:30:00.000Z',
      splitMethod: null,
      weOweEnabled: false,
      idempotency: { idempotencyKey },
    });
    const Host = () => {
      const [pending, setPending] = useState<PendingEventAction>(null);
      return (
        <>
          <button type="button" data-testid="open-create" onClick={() => setPending({ kind: 'create' })}>
            Create a Show &amp; Sell
          </button>
          <MockedProvider
            mocks={[
              {
                request: { query: CREATE_SHOW_AND_SELL, variables: { input: body(FIRST_KEY) } },
                result: { data: { createShowAndSell: eventFixture() } },
              },
              {
                request: { query: CREATE_SHOW_AND_SELL, variables: { input: body('test-idem-2') } },
                result: { data: { createShowAndSell: eventFixture({ showAndSellId: 'SSE#second' }) } },
              },
            ]}
          >
            <EventActionDialogs
              pending={pending}
              context={UNIT}
              onClose={() => setPending(null)}
              onRefresh={harness.onRefresh}
              onCancelled={harness.onCancelled}
            />
          </MockedProvider>
        </>
      );
    };
    render(<Host />);

    for (let attempt = 0; attempt < 2; attempt += 1) {
      await user.click(screen.getByTestId('open-create'));
      await typeInto('event-location-input', 'Library on Main', user);
      await typeInto('event-address-input', '200 Main St', user);
      await typeInto('event-start-input', '2026-03-28T09:00', user);
      await typeInto('event-end-input', '2026-03-28T12:30', user);
      await user.click(screen.getByTestId('submit-create-event'));
      await waitFor(() => expect(screen.queryByTestId('submit-create-event')).toBeNull());
    }

    expect(harness.onRefresh).toHaveBeenCalledTimes(2);
  });
});

describe('SS-SM-11: the cancel path, and the seat it is refused from', () => {
  it('SS-SM-11: a Scout who is not a Unit Admin is refused the cancel, and the event stays where it was', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'cancel', event: eventFixture() }, [
      {
        request: {
          query: CANCEL_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: SSE,
              reason: 'Try it from the wrong seat',
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        error: new GraphQLError('not an admin', { extensions: { errorCode: 'FORBIDDEN' } }),
      },
    ]);

    await typeInto('cancellation-reason-input', 'Try it from the wrong seat', user);
    await user.click(screen.getByTestId('submit-cancel-event'));

    await screen.findByText('Only a Unit Admin of this Unit can make this change.');
    expect(harness.onCancelled).not.toHaveBeenCalled();
    expect(harness.onClose).not.toHaveBeenCalled();
  });

  it('SS-SM-11 step 3: the cancel dialog offers no way to move the event', async () => {
    renderDialogs({ kind: 'cancel', event: eventFixture() });

    expect(screen.queryByRole('button', { name: /reschedule|move this event/i })).toBeNull();
    expect(screen.queryByTestId('event-start-input')).toBeNull();
  });
});

describe('§6.1: the replacement event is a new event', () => {
  it('prefills the words, never the times, and carries nothing over', async () => {
    const user = userEvent.setup();
    const harness = renderDialogs({ kind: 'recreate', from: eventFixture({ status: 'CANCELLED' }) }, [
      {
        request: {
          query: CREATE_SHOW_AND_SELL,
          variables: {
            input: {
              unitCampaignId: UC,
              locationName: 'Library on Main (makeup)',
              address: '200 Main St',
              startAt: '2026-04-04T15:00:00.000Z',
              endAt: '2026-04-04T18:30:00.000Z',
              splitMethod: null,
              weOweEnabled: false,
              idempotency: { idempotencyKey: FIRST_KEY },
            },
          },
        },
        result: {
          data: {
            createShowAndSell: eventFixture({ showAndSellId: 'SSE#library-makeup', locationName: 'Library on Main (makeup)' }),
          },
        },
      },
    ]);

    expect(screen.getByTestId('create-event-title')).toHaveTextContent('Create the replacement event');
    expect(screen.getByTestId('recreate-note')).toHaveTextContent('nothing — stock, slots, or Scouts — moves');

    expect(screen.getByLabelText('Where is it')).toHaveValue('Library on Main');
    expect(screen.getByLabelText('Starts')).toHaveValue('');
    await user.click(screen.getByRole('combobox', { name: 'Earnings split' }));
    expect(selectedOptionName()).toBe('Inherit the Unit default');
    await user.keyboard('{Escape}');
    expect(screen.getByTestId('event-we-owe-switch')).not.toHaveAttribute('aria-checked', 'true');

    await clearAndType('event-location-input', 'Library on Main (makeup)', user);
    await typeInto('event-start-input', '2026-04-04T09:00', user);
    await typeInto('event-end-input', '2026-04-04T12:30', user);
    await user.click(screen.getByTestId('submit-create-event'));

    await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
  });
});

describe('§3.5.1: keyboard-only and phone-width runs of the four workflows', () => {
  async function withViewport<T>(width: number, run: () => Promise<T>): Promise<T> {
    const kept = ['innerWidth', 'outerWidth', 'matchMedia'].map((key) => [key, Object.getOwnPropertyDescriptor(window, key)] as const);
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
    Object.defineProperty(window, 'outerWidth', { configurable: true, value: width });
    Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: responsiveMedia(width) });
    try {
      return await run();
    } finally {
      for (const [key, descriptor] of kept) {
        if (descriptor) Object.defineProperty(window, key, descriptor);
      }
    }
  }

  function responsiveMedia(width: number) {
    return (query: string) => {
      const max = /max-width:\s*(\d+)px/.exec(query);
      const min = /min-width:\s*(\d+)px/.exec(query);
      const matches = (max === null || width <= Number(max[1])) && (min === null || width >= Number(min[1]));
      return {
        matches,
        media: query,
        onchange: null,
        addListener: () => undefined,
        removeListener: () => undefined,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
        dispatchEvent: () => true,
      };
    };
  }

  function expectPhonePaper(): void {
    const paper = document.querySelector('.MuiDialog-paper') as HTMLElement;
    expect(paper).toHaveClass('MuiDialog-paperFullWidth');
  }

  async function focusByTab(element: HTMLElement, user: User): Promise<void> {
    for (let step = 0; step < 15; step += 1) {
      if (document.activeElement === element) return;
      await user.tab();
    }
    throw new Error(`Tab never reached ${element.getAttribute('data-testid') ?? element.getAttribute('aria-label')}`);
  }

  it('creates an event by Tab and Enter, on a 390-pixel viewport', async () => {
    const user = userEvent.setup();
    await withViewport(390, async () => {
      const harness = renderDialogs(
        { kind: 'create' },
        [
          {
            request: {
              query: CREATE_SHOW_AND_SELL,
              variables: {
                input: {
                  unitCampaignId: UC,
                  locationName: 'Library on Main',
                  address: '200 Main St',
                  startAt: '2026-03-28T15:00:00.000Z',
                  endAt: '2026-03-28T18:30:00.000Z',
                  splitMethod: null,
                  weOweEnabled: false,
                  idempotency: { idempotencyKey: FIRST_KEY },
                },
              },
            },
            result: { data: { createShowAndSell: eventFixture() } },
          },
        ],
      );
      expectPhonePaper();

      await focusByTab(screen.getByTestId('event-location-input'), user);
      await user.keyboard('Library on Main');
      await focusByTab(screen.getByTestId('event-address-input'), user);
      await user.keyboard('200 Main St');
      await focusByTab(screen.getByTestId('event-start-input'), user);
      await user.keyboard('2026-03-28T09:00');
      await focusByTab(screen.getByTestId('event-end-input'), user);
      await user.keyboard('2026-03-28T12:30');
      await focusByTab(screen.getByRole('combobox', { name: 'Earnings split' }), user);
      await focusByTab(screen.getByTestId('submit-create-event'), user);
      await user.keyboard('{Enter}');

      await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
    });
  });

  it('edits an event by Tab and Enter, on a 390-pixel viewport', async () => {
    const user = userEvent.setup();
    await withViewport(390, async () => {
      const harness = renderDialogs({ kind: 'edit', event: eventFixture() }, [
        {
          request: {
            query: UPDATE_SHOW_AND_SELL,
            variables: {
              input: {
                showAndSellId: SSE,
                locationName: 'Library on Main',
                address: '212 Main St',
                splitMethod: 'EQUAL',
                weOweEnabled: true,
                version: { expectedVersion: 3 },
                idempotency: { idempotencyKey: FIRST_KEY },
              },
            },
          },
          result: { data: { updateShowAndSell: eventFixture({ address: '212 Main St' }) } },
        },
      ]);
      expectPhonePaper();
      const starts = screen.getByLabelText('Starts');
      expect(starts).toBeDisabled();
      expect(screen.getByTestId('times-immutable-note')).toBeVisible();

      await focusByTab(screen.getByTestId('event-address-input'), user);
      await user.clear(document.activeElement as HTMLElement);
      await user.keyboard('212 Main St');
      await focusByTab(screen.getByTestId('submit-edit-event'), user);
      await user.keyboard('{Enter}');

      await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
    });
  });

  it('cancels an event by Tab and Enter, on a 390-pixel viewport', async () => {
    const user = userEvent.setup();
    await withViewport(390, async () => {
      const harness = renderDialogs({ kind: 'cancel', event: eventFixture() }, [
        {
          request: {
            query: CANCEL_SHOW_AND_SELL,
            variables: {
              input: {
                showAndSellId: SSE,
                reason: 'Store closed',
                version: { expectedVersion: 3 },
                idempotency: { idempotencyKey: FIRST_KEY },
              },
            },
          },
          result: {
            data: {
              cancelShowAndSell: {
                __typename: 'CancelShowAndSellResult',
                event: eventFixture({ status: 'CANCELLED' }),
                releasedAllocations: [],
                cancelledSignups: [],
              },
            },
          },
        },
      ]);
      expectPhonePaper();
      expect(screen.getByTestId('cancel-consequence')).toBeVisible();

      await focusByTab(screen.getByTestId('cancellation-reason-input'), user);
      await user.keyboard('Store closed');
      await focusByTab(screen.getByTestId('submit-cancel-event'), user);
      await user.keyboard('{Enter}');

      await waitFor(() => expect(harness.onCancelled).toHaveBeenCalledTimes(1));
    });
  });

  it('creates the replacement event by Tab and Enter, on a 390-pixel viewport', async () => {
    const user = userEvent.setup();
    await withViewport(390, async () => {
      const harness = renderDialogs({ kind: 'recreate', from: eventFixture({ status: 'CANCELLED' }) }, [
        {
          request: {
            query: CREATE_SHOW_AND_SELL,
            variables: {
              input: {
                unitCampaignId: UC,
                locationName: 'Library on Main',
                address: '200 Main St',
                startAt: '2026-04-04T15:00:00.000Z',
                endAt: '2026-04-04T18:30:00.000Z',
                splitMethod: null,
                weOweEnabled: false,
                idempotency: { idempotencyKey: FIRST_KEY },
              },
            },
          },
          result: { data: { createShowAndSell: eventFixture({ showAndSellId: 'SSE#makeup' }) } },
        },
      ]);
      expectPhonePaper();
      expect(screen.getByTestId('event-location-input')).toHaveValue('Library on Main');

      await focusByTab(screen.getByTestId('event-start-input'), user);
      await user.keyboard('2026-04-04T09:00');
      await focusByTab(screen.getByTestId('event-end-input'), user);
      await user.keyboard('2026-04-04T12:30');
      await focusByTab(screen.getByTestId('submit-create-event'), user);
      await user.keyboard('{Enter}');

      await waitFor(() => expect(harness.onClose).toHaveBeenCalledTimes(1));
    });
  });
});
