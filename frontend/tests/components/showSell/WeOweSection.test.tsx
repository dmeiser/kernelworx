/**
 * Tests for WeOweSection (Show & Sell, slice OWE-06 / SS-SM-07 step 14).
 *
 * Covers the loading / query-error / empty states, the All/Open/Closed status
 * filter switching (each switch refetches with the selected status), the
 * obligation cards (buyer with optional phone/email, location and product
 * snapshot, the quantity chips, the total value, the status chip with and
 * without a close reason, and the fulfillment history with missing, filled,
 * and blank notes), the closed-obligation case (no actions, history rendered),
 * the reserve dialog (initialized draft, over-range / junk / unsafe-integer
 * validation, dismissible validation error, valid submit with captured input,
 * refetch, onInventoryChanged, Cancel without writing, mutation error), and
 * the fulfill dialog (default quantity, Reserved Kernel Stock submit with a
 * note, Council Direct submit with a blank note, quantity validation, mutation
 * error).
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { WeOweSection } from '../../../src/components/showSell/WeOweSection';
import {
  UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS,
  SET_WE_OWE_RESERVATION,
  FULFILL_WE_OWE,
} from '../../../src/lib/showAndSellGraphql';
import type {
  GqlWeOweObligationFieldsFragment,
  GqlInventoryPositionFieldsFragment,
} from '../../../src/types';

// Fixed idempotency key so the captured mutation inputs are deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

type ObligationRow = GqlWeOweObligationFieldsFragment;
type FulfillmentRow = ObligationRow['fulfillments'][number];

/** One we-owe obligation; overrides replace individual fields. */
const makeObligation = (overrides: Partial<ObligationRow> = {}): ObligationRow => ({
  __typename: 'WeOweObligation',
  weOweId: 'we-owe-1',
  unitId: 'unit-1',
  unitCampaignId: 'uc-1',
  showAndSellId: 'ss-1',
  locationName: 'Community Center',
  saleId: 'sale-1',
  lineItemId: 'line-1',
  productId: 'prod-1',
  productNameSnapshot: 'Popcorn',
  unitPriceCentsSnapshot: 250,
  buyerName: 'Alice Buyer',
  buyerPhone: null,
  buyerEmail: null,
  originalQty: 6,
  fulfilledQty: 2,
  cancelledQty: 0,
  remainingQty: 4,
  reservedQty: 1,
  uncoveredQty: 3,
  totalValueCents: 1500,
  status: 'OPEN',
  closeReason: null,
  version: 3,
  createdAt: '2026-03-01T00:00:00.000Z',
  updatedAt: '2026-03-02T00:00:00.000Z',
  fulfillments: [],
  ...overrides,
});

/** One fulfillment entry; overrides replace individual fields. */
const makeFulfillment = (overrides: Partial<FulfillmentRow> = {}): FulfillmentRow => ({
  __typename: 'WeOweFulfillment',
  fulfillmentId: 'ful-1',
  quantity: 2,
  source: 'RESERVED_KERNEL',
  movementId: null,
  occurredAt: '2026-03-05T14:30:00.000Z',
  actorAccountId: 'acct-1',
  note: null,
  ...overrides,
});

/** One inventory position returned by the we-owe mutations. */
const makePosition = (): GqlInventoryPositionFieldsFragment => ({
  __typename: 'InventoryPosition',
  productId: 'prod-1',
  productName: 'Popcorn',
  kernelPhysicalQty: 20,
  soldInPossessionQty: 0,
  sellableKernelQty: 12,
  assignedOpenQty: 0,
  unassignedKernelQty: 12,
  assignmentOverageQty: 0,
  withScoutQty: 0,
  totalUnitOwnedUndeliveredQty: 20,
  councilOnOrderQty: 0,
  unfulfilledIndividualQty: 0,
  uncoveredWeOweQty: 0,
  actualCouncilDemandQty: 0,
  physicalStockCouncilNeed: 0,
  afterAssignmentsCouncilNeed: 0,
  version: 1,
  updatedAt: null,
});

/** The OPEN obligation the dialog tests act on (reserved 1 of 4 remaining). */
const ALICE_OPEN = makeObligation();

/** An OPEN obligation with both buyer contact fields present. */
const ALICE_CONTACT = makeObligation({
  buyerPhone: '555-0100',
  buyerEmail: 'alice@example.com',
});

/** An OPEN obligation whose contact fields are null and blank (no contact line). */
const CAROL_NO_CONTACT = makeObligation({
  weOweId: 'we-owe-2',
  buyerName: 'Carol Buyer',
  locationName: 'Fairgrounds',
  buyerEmail: '',
  originalQty: 3,
  fulfilledQty: 0,
  cancelledQty: 1,
  remainingQty: 2,
  reservedQty: 0,
  uncoveredQty: 2,
  totalValueCents: 750,
});

/** A CLOSED obligation fulfilled from both sources, with three fulfillments. */
const BOB_CLOSED = makeObligation({
  weOweId: 'we-owe-3',
  buyerName: 'Bob Buyer',
  locationName: 'School Gym',
  status: 'CLOSED',
  closeReason: 'FULFILLED',
  originalQty: 8,
  fulfilledQty: 5,
  remainingQty: 0,
  reservedQty: 0,
  uncoveredQty: 0,
  totalValueCents: 2000,
  fulfillments: [
    makeFulfillment(),
    makeFulfillment({
      fulfillmentId: 'ful-2',
      source: 'COUNCIL_DIRECT',
      note: 'Brought from the council store',
      occurredAt: '2026-03-06T09:00:00.000Z',
    }),
    makeFulfillment({
      fulfillmentId: 'ful-3',
      quantity: 1,
      occurredAt: '2026-03-07T08:00:00.000Z',
      note: '',
    }),
  ],
});

/** A CLOSED obligation without a close reason. */
const DAVE_CLOSED = makeObligation({
  weOweId: 'we-owe-4',
  buyerName: 'Dave Buyer',
  locationName: 'Park Pavilion',
  status: 'CLOSED',
  closeReason: null,
  originalQty: 2,
  fulfilledQty: 0,
  remainingQty: 2,
  reservedQty: 0,
  uncoveredQty: 2,
  totalValueCents: 500,
});

/** A CLOSED obligation whose close reason is undefined. */
const ERIN_CLOSED = makeObligation({
  weOweId: 'we-owe-5',
  buyerName: 'Erin Buyer',
  locationName: 'Library Annex',
  status: 'CLOSED',
  closeReason: undefined,
  originalQty: 1,
  fulfilledQty: 1,
  remainingQty: 0,
  reservedQty: 0,
  uncoveredQty: 0,
  totalValueCents: 250,
});

/** An obligations mock matching any request, yielding the given obligations. */
const obligationsMock = (obligations: ObligationRow[]): MockedResponse => ({
  request: { query: UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS, variables: () => true },
  result: { data: { unitCampaignWeOweObligations: obligations } },
});

const obligationsErrorMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS, variables: () => true },
  error: new Error('we-owe refused'),
};

/** Captured mutation inputs, reset between tests. */
let capturedReservationInput: Record<string, unknown> | undefined;
let capturedFulfillInput: Record<string, unknown> | undefined;

/** A reservation mock that captures the input and returns the updated obligation. */
const setReservationMock = (): MockedResponse => ({
  request: {
    query: SET_WE_OWE_RESERVATION,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedReservationInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      setWeOweReservation: {
        __typename: 'WeOweMutationResult',
        obligation: makeObligation(),
        position: makePosition(),
      },
    },
  },
});

/** A fulfillment mock that captures the input and returns the updated obligation. */
const fulfillMock = (): MockedResponse => ({
  request: {
    query: FULFILL_WE_OWE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedFulfillInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      fulfillWeOwe: {
        __typename: 'WeOweMutationResult',
        obligation: makeObligation(),
        position: makePosition(),
      },
    },
  },
});

const setReservationErrorMock: MockedResponse = {
  request: { query: SET_WE_OWE_RESERVATION, variables: () => true },
  error: new Error('reserve refused'),
};

const fulfillErrorMock: MockedResponse = {
  request: { query: FULFILL_WE_OWE, variables: () => true },
  error: new Error('fulfill refused'),
};

/** The refetched list after a successful write: one renamed obligation. */
const refetchedMock = (): MockedResponse =>
  obligationsMock([makeObligation({ weOweId: 'we-owe-9', buyerName: 'Refetched Buyer' })]);

/** Picks a select option inside a container by the option's accessible name. */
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

function renderSection(mocks: MockedResponse[]) {
  const onInventoryChanged = vi.fn();
  const utils = render(
    <MockedProvider mocks={mocks}>
      <WeOweSection unitCampaignId="uc-1" onInventoryChanged={onInventoryChanged} />
    </MockedProvider>,
  );
  return { ...utils, onInventoryChanged };
}

describe('WeOweSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedReservationInput = undefined;
    capturedFulfillInput = undefined;
  });

  test('shows the loading spinner while the obligations query is in flight', () => {
    renderSection([
      {
        request: { query: UNIT_CAMPAIGN_WE_OWE_OBLIGATIONS, variables: () => true },
        result: { data: { unitCampaignWeOweObligations: [] } },
        delay: Infinity, // Never resolves
      },
    ]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('surfaces a query error as an alert', async () => {
    renderSection([obligationsErrorMock]);
    await screen.findByText(/Failed to load We Owe obligations: we-owe refused/);
  });

  test('shows the empty state when there are no obligations', async () => {
    renderSection([obligationsMock([])]);
    await screen.findByText('No we-owe obligations yet.');
  });

  test('renders the obligation cards with buyer contact, quantities, value, and status', async () => {
    renderSection([
      obligationsMock([ALICE_CONTACT, CAROL_NO_CONTACT, BOB_CLOSED, DAVE_CLOSED, ERIN_CLOSED]),
    ]);
    await screen.findByText('Alice Buyer');

    // The buyer's name with the optional phone/email contact line.
    expect(screen.getByText('555-0100 · alice@example.com')).toBeInTheDocument();

    // Location and product snapshot per card.
    expect(screen.getByText('Community Center · Popcorn')).toBeInTheDocument();

    // Quantity chips and the formatted total value (one set per obligation).
    expect(screen.getByText('Original: 6')).toBeInTheDocument();
    expect(screen.getByText('Fulfilled: 2')).toBeInTheDocument();
    expect(screen.getByText('Remaining: 4')).toBeInTheDocument();
    expect(screen.getByText('Covered: 1')).toBeInTheDocument();
    expect(screen.getByText('Uncovered: 3')).toBeInTheDocument();
    expect(screen.getByText('$15.00')).toBeInTheDocument();
    expect(screen.getByText('Original: 3')).toBeInTheDocument();
    expect(screen.getByText('$7.50')).toBeInTheDocument();
    expect(screen.getByText('Original: 8')).toBeInTheDocument();
    expect(screen.getByText('$20.00')).toBeInTheDocument();
    expect(screen.getByText('Original: 2')).toBeInTheDocument();
    expect(screen.getByText('$5.00')).toBeInTheDocument();
    expect(screen.getByText('Original: 1')).toBeInTheDocument();
    expect(screen.getByText('$2.50')).toBeInTheDocument();

    // Status chips: Open for the two open obligations; Closed with and
    // without the close reason for the three closed ones.
    expect(screen.getAllByText('Open')).toHaveLength(2);
    expect(screen.getByText('Closed · Fulfilled')).toBeInTheDocument();
    expect(screen.getAllByText('Closed')).toHaveLength(2);

    // The fulfillment history renders only on the obligation that has any.
    expect(screen.getAllByText('Fulfillment history')).toHaveLength(1);
    expect(screen.getByText('2 from Reserved Kernel Stock on Mar 5, 2026')).toBeInTheDocument();
    expect(
      screen.getByText('2 from Council Direct (Brought from the council store) on Mar 6, 2026'),
    ).toBeInTheDocument();
    expect(screen.getByText('1 from Reserved Kernel Stock on Mar 7, 2026')).toBeInTheDocument();

    // Actions: Reserve Stock and Fulfill on the two OPEN obligations only.
    expect(screen.getAllByRole('button', { name: /^reserve stock$/i })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: /^fulfill$/i })).toHaveLength(2);
  });

  test('switching the status filter refetches with the selected status', async () => {
    const user = userEvent.setup();
    const openListMock = obligationsMock([
      makeObligation({ weOweId: 'we-owe-open', buyerName: 'Open List Scout' }),
    ]);
    const closedListMock = obligationsMock([
      makeObligation({
        weOweId: 'we-owe-closed',
        buyerName: 'Closed List Scout',
        status: 'CLOSED',
        closeReason: 'FULFILLED',
      }),
    ]);
    renderSection([obligationsMock([ALICE_OPEN, CAROL_NO_CONTACT, BOB_CLOSED]), openListMock, closedListMock]);

    await screen.findByText('Alice Buyer');
    expect(screen.getByText('Bob Buyer')).toBeInTheDocument();

    // Switch to Open: the refetch replaces the list with the open-only mock.
    await user.click(screen.getByRole('combobox', { name: /obligation status/i }));
    await user.click(await screen.findByRole('option', { name: 'Open' }));
    await waitFor(() => {
      expect(screen.getByText('Open List Scout')).toBeInTheDocument();
    });
    expect(screen.queryByText('Alice Buyer')).not.toBeInTheDocument();

    // Switch to Closed: the next refetch serves the closed-only mock.
    await user.click(screen.getByRole('combobox', { name: /obligation status/i }));
    await user.click(await screen.findByRole('option', { name: 'Closed' }));
    await waitFor(() => {
      expect(screen.getByText('Closed List Scout')).toBeInTheDocument();
    });
    expect(screen.queryByText('Open List Scout')).not.toBeInTheDocument();
  });

  test('a closed obligation hides its actions and renders the fulfillment history', async () => {
    renderSection([obligationsMock([BOB_CLOSED, DAVE_CLOSED, ERIN_CLOSED])]);
    await screen.findByText('Bob Buyer');

    // No reserve or fulfill actions on closed obligations.
    expect(screen.queryByRole('button', { name: /^reserve stock$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^fulfill$/i })).not.toBeInTheDocument();

    // The close reason joins the Closed chip when known; the other two
    // closed obligations (null and undefined reasons) render a bare Closed.
    expect(screen.getByText('Closed · Fulfilled')).toBeInTheDocument();
    expect(screen.getAllByText('Closed')).toHaveLength(2);

    // The history covers a missing, a filled, and a blank note.
    expect(screen.getAllByText('Fulfillment history')).toHaveLength(1);
    expect(screen.getByText('2 from Reserved Kernel Stock on Mar 5, 2026')).toBeInTheDocument();
    expect(
      screen.getByText('2 from Council Direct (Brought from the council store) on Mar 6, 2026'),
    ).toBeInTheDocument();
    expect(screen.getByText('1 from Reserved Kernel Stock on Mar 7, 2026')).toBeInTheDocument();
  });

  test('the reserve dialog validates, submits, refetches, and closes', async () => {
    const user = userEvent.setup();
    const { onInventoryChanged } = renderSection([obligationsMock([ALICE_OPEN]), setReservationMock(), refetchedMock()]);
    await screen.findByText('Alice Buyer');

    await user.click(screen.getByRole('button', { name: /^reserve stock$/i }));
    const dialog = await screen.findByRole('dialog');
    expect(screen.getByRole('heading', { name: 'Reserve Stock' })).toBeInTheDocument();

    // The draft initializes to the obligation's current reservation.
    const quantityInput = within(dialog).getByLabelText(/^Reserved Quantity/);
    expect(quantityInput).toHaveValue(1);

    // Over the remaining bound: refused, alert dismissible, dialog stays open.
    fireEvent.change(quantityInput, { target: { value: '9' } });
    await user.click(within(dialog).getByRole('button', { name: /^save reservation$/i }));
    await waitFor(() => {
      expect(
        screen.getByText('Reserved Quantity must be a whole number from 0 to 4.'),
      ).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Reserve Stock' })).toBeInTheDocument();
    expect(capturedReservationInput).toBeUndefined();

    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText(/must be a whole number/)).not.toBeInTheDocument();
    });

    // Junk input (the number input sanitizes it to "") is invalid too.
    fireEvent.change(quantityInput, { target: { value: 'abc' } });
    expect(quantityInput).toHaveValue(null);
    await user.click(within(dialog).getByRole('button', { name: /^save reservation$/i }));
    await waitFor(() => {
      expect(screen.getByText(/must be a whole number/)).toBeInTheDocument();
    });

    // A value beyond the safe-integer range is invalid as well.
    fireEvent.change(quantityInput, { target: { value: '99999999999999999999' } });
    await user.click(within(dialog).getByRole('button', { name: /^save reservation$/i }));
    await waitFor(() => {
      expect(screen.getAllByText(/must be a whole number/).length).toBeGreaterThanOrEqual(1);
    });

    // A valid reservation submits with the obligation's version and a fresh key.
    fireEvent.change(quantityInput, { target: { value: '3' } });
    await user.click(within(dialog).getByRole('button', { name: /^save reservation$/i }));

    await waitFor(() => {
      expect(capturedReservationInput).toBeDefined();
    });
    expect(capturedReservationInput).toMatchObject({
      weOweId: 'we-owe-1',
      reservedQty: 3,
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });

    // Success closes the dialog, refetches the list, and reports the change.
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onInventoryChanged).toHaveBeenCalledTimes(1);
    await screen.findByText('Refetched Buyer');
  });

  test('the reserve dialog Cancel button closes without writing', async () => {
    const user = userEvent.setup();
    renderSection([obligationsMock([ALICE_OPEN])]);
    await screen.findByText('Alice Buyer');

    await user.click(screen.getByRole('button', { name: /^reserve stock$/i }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /^cancel$/i }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedReservationInput).toBeUndefined();
  });

  test('surfaces a reservation mutation error, keeps the dialog open, and dismisses', async () => {
    const user = userEvent.setup();
    renderSection([obligationsMock([ALICE_OPEN]), setReservationErrorMock]);
    await screen.findByText('Alice Buyer');

    await user.click(screen.getByRole('button', { name: /^reserve stock$/i }));
    const dialog = await screen.findByRole('dialog');

    // The initialized draft (1 of 4 remaining) is valid, so the write is sent.
    await user.click(within(dialog).getByRole('button', { name: /^save reservation$/i }));

    await waitFor(() => {
      expect(screen.getByText('reserve refused')).toBeInTheDocument();
    });
    // The dialog stays open after the error.
    expect(screen.getByRole('heading', { name: 'Reserve Stock' })).toBeInTheDocument();

    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('reserve refused')).not.toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Reserve Stock' })).toBeInTheDocument();
  });

  test('fulfills from reserved kernel stock with a note', async () => {
    const user = userEvent.setup();
    const { onInventoryChanged } = renderSection([obligationsMock([ALICE_OPEN]), fulfillMock(), refetchedMock()]);
    await screen.findByText('Alice Buyer');

    await user.click(screen.getByRole('button', { name: /^fulfill$/i }));
    const dialog = await screen.findByRole('dialog');
    expect(screen.getByRole('heading', { name: 'Fulfill We Owe' })).toBeInTheDocument();

    // The quantity draft defaults to 1 and the source defaults to Reserved Kernel Stock.
    expect(within(dialog).getByLabelText(/^Fulfill Quantity/)).toHaveValue(1);

    await user.type(within(dialog).getByLabelText(/^Note/), 'Delivered at the rally');
    await user.click(within(dialog).getByRole('button', { name: /^deliver stock$/i }));

    await waitFor(() => {
      expect(capturedFulfillInput).toBeDefined();
    });
    expect(capturedFulfillInput).toMatchObject({
      weOweId: 'we-owe-1',
      quantity: 1,
      source: 'RESERVED_KERNEL',
      note: 'Delivered at the rally',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });

    // Success closes the dialog, refetches the list, and reports the change.
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onInventoryChanged).toHaveBeenCalledTimes(1);
    await screen.findByText('Refetched Buyer');
  });

  test('fulfills from council direct with a blank note', async () => {
    const user = userEvent.setup();
    const { onInventoryChanged } = renderSection([obligationsMock([ALICE_OPEN]), fulfillMock(), refetchedMock()]);
    await screen.findByText('Alice Buyer');

    await user.click(screen.getByRole('button', { name: /^fulfill$/i }));
    const dialog = await screen.findByRole('dialog');

    // A changed quantity, the Council Direct source, and the note left blank.
    fireEvent.change(within(dialog).getByLabelText(/^Fulfill Quantity/), { target: { value: '2' } });
    await pickOption(user, dialog, /^stock source$/i, 'Council Direct');
    await user.click(within(dialog).getByRole('button', { name: /^deliver stock$/i }));

    await waitFor(() => {
      expect(capturedFulfillInput).toBeDefined();
    });
    expect(capturedFulfillInput).toMatchObject({
      weOweId: 'we-owe-1',
      quantity: 2,
      source: 'COUNCIL_DIRECT',
      note: null,
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onInventoryChanged).toHaveBeenCalledTimes(1);
    await screen.findByText('Refetched Buyer');
  });

  test('the fulfill dialog validates the quantity range', async () => {
    const user = userEvent.setup();
    renderSection([obligationsMock([ALICE_OPEN])]);
    await screen.findByText('Alice Buyer');

    await user.click(screen.getByRole('button', { name: /^fulfill$/i }));
    const dialog = await screen.findByRole('dialog');
    const quantityInput = within(dialog).getByLabelText(/^Fulfill Quantity/);

    // Zero is below the 1..remaining range.
    fireEvent.change(quantityInput, { target: { value: '0' } });
    await user.click(within(dialog).getByRole('button', { name: /^deliver stock$/i }));
    await waitFor(() => {
      expect(
        screen.getByText('Fulfill Quantity must be a whole number from 1 to 4.'),
      ).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Fulfill We Owe' })).toBeInTheDocument();
    expect(capturedFulfillInput).toBeUndefined();

    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText(/must be a whole number/)).not.toBeInTheDocument();
    });

    // Above the remaining bound.
    fireEvent.change(quantityInput, { target: { value: '9' } });
    await user.click(within(dialog).getByRole('button', { name: /^deliver stock$/i }));
    await waitFor(() => {
      expect(screen.getByText(/must be a whole number from 1 to 4/)).toBeInTheDocument();
    });

    // Junk input (sanitized to "") and an unsafe integer are invalid too.
    fireEvent.change(quantityInput, { target: { value: 'abc' } });
    expect(quantityInput).toHaveValue(null);
    await user.click(within(dialog).getByRole('button', { name: /^deliver stock$/i }));
    await waitFor(() => {
      expect(screen.getAllByText(/must be a whole number/).length).toBeGreaterThanOrEqual(1);
    });

    fireEvent.change(quantityInput, { target: { value: '99999999999999999999' } });
    await user.click(within(dialog).getByRole('button', { name: /^deliver stock$/i }));
    await waitFor(() => {
      expect(screen.getAllByText(/must be a whole number/).length).toBeGreaterThanOrEqual(1);
    });

    expect(capturedFulfillInput).toBeUndefined();
  });

  test('surfaces a fulfillment mutation error, keeps the dialog open, and dismisses', async () => {
    const user = userEvent.setup();
    renderSection([obligationsMock([ALICE_OPEN]), fulfillErrorMock]);
    await screen.findByText('Alice Buyer');

    await user.click(screen.getByRole('button', { name: /^fulfill$/i }));
    const dialog = await screen.findByRole('dialog');

    // The default draft (1 of 4 remaining) is valid, so the write is sent.
    await user.click(within(dialog).getByRole('button', { name: /^deliver stock$/i }));

    await waitFor(() => {
      expect(screen.getByText('fulfill refused')).toBeInTheDocument();
    });
    // The dialog stays open after the error.
    expect(screen.getByRole('heading', { name: 'Fulfill We Owe' })).toBeInTheDocument();

    await user.click(within(screen.getByRole('alert')).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByText('fulfill refused')).not.toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Fulfill We Owe' })).toBeInTheDocument();
  });

  test('defaults fulfill source to Council Direct when reservedQty is 0 and validates against uncoveredQty', async () => {
    const user = userEvent.setup();
    renderSection([
      obligationsMock([
        makeObligation({
          weOweId: 'we-owe-zero-reserved',
          buyerName: 'Zero Reserved Buyer',
          remainingQty: 4,
          reservedQty: 0,
          uncoveredQty: 2,
        }),
      ]),
    ]);
    await screen.findByText('Zero Reserved Buyer');

    await user.click(screen.getByRole('button', { name: /^fulfill$/i }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('combobox', { name: /^stock source$/i })).toHaveTextContent('Council Direct');

    fireEvent.change(within(dialog).getByLabelText(/^Fulfill Quantity/), { target: { value: '3' } });
    await user.click(within(dialog).getByRole('button', { name: /^deliver stock$/i }));
    await waitFor(() => {
      expect(
        screen.getByText('Fulfill Quantity from Council Direct must be a whole number from 1 to 2.'),
      ).toBeInTheDocument();
    });
    expect(capturedFulfillInput).toBeUndefined();
  });
});
