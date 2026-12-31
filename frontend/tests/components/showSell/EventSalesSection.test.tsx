/**
 * Tests for EventSalesSection (Show & Sell, slice 5).
 *
 * Covers the sales-desk header (heading, the We Owe Enabled chip, the
 * Printable Sheets button only when the callback is supplied), the SCHEDULED
 * info notice and the FINALIZED/CANCELLED locked warnings with the disabled
 * desk, the sale rows (buyer with the Walk-up fallback, the Rev N chip, the
 * Voided chip, payment/time/total line, product-line labels with the owed
 * suffix, and Correct/Void only on ACTIVE sales of an open event), the ENDED
 * and REOPENED open statuses, the record dialog (PAY-05 hint, payment
 * selector with built-ins and active customs only, allocation remaining hint,
 * we-owe-disabled notice), the validation gates (invalid quantities across
 * every parse branch, the empty batch, the nameless we-owe buyer, blank Other
 * details), the create/correct/void mutation inputs with their versions and
 * the idempotency key, the correction prefill (including a deactivated
 * snapshot method and the we-owe zeroing on a disabled event), the blank
 * correction/void reasons, the mutation-error alerts keeping the dialogs
 * open, and Cancel closing without writing.
 *
 * The quick-entry batch contract: per-entry idempotency keyed by the draft
 * groupKey (two identical rows in one batch get distinct keys and both
 * commit; a later identical batch mints fresh; an unchanged failed entry
 * replays its original key AND attempted version when the failure was
 * ambiguous, while a definitive backend rejection drops the attempt slot so
 * the retry mints a fresh key at the refetched version, and the batch
 * cursor never advances backwards after a replay), the no-latch validation
 * alerts, the empty-batch hint lifecycle, the "Could not save" wording,
 * the per-event panel key, and the shared busy state that disables every
 * overlapping write while a batch (or its async refresh) is in flight.
 */

// The deactivated-snapshot fixture's id token (pm-oldpay) is not a dictionary word.
// cspell:ignore oldpay

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent, cleanup, act } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { EventSalesSection } from '../../../src/components/showSell/EventSalesSection';
import {
  CREATE_SHOW_AND_SELL_SALE,
  CORRECT_SHOW_AND_SELL_SALE,
  VOID_SHOW_AND_SELL_SALE,
} from '../../../src/lib/showAndSellGraphql';
import type { GqlShowAndSellDatasetQuery } from '../../../src/types';

// Monotonic test keys so a test can tell two mints apart: identical drafts
// in one batch must not share a key, and a later identical batch must mint
// fresh. Each test's beforeEach resets the counter, so the Nth key of a
// test is `test-idempotency-key-N`.
const { idempotencyKeyState } = vi.hoisted(() => ({ idempotencyKeyState: { count: 0 } }));

vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => {
    idempotencyKeyState.count += 1;
    return `test-idempotency-key-${idempotencyKeyState.count}`;
  },
}));

/**
 * Control seam for the mutation hook. While `active`, `useMutation` returns a
 * fake whose `mutate` settles per `run`, letting a test feed the panel two
 * result shapes Apollo's own stack never delivers to it: a resolved result
 * carrying a GraphQL `error` (what `errorPolicy: 'all'` produces; the default
 * `'none'` policy rejects instead) and a bare non-Error rejection (the link
 * layer normalizes link rejections into `Error` via `toErrorLike` before the
 * panel sees them). Inactive tests delegate to the real hook, so every other
 * test in the file runs unmocked.
 */
const { deskMutation } = vi.hoisted(() => ({
  deskMutation: {
    active: false,
    run: undefined as ((input: Record<string, unknown>) => Promise<unknown>) | undefined,
  },
}));

vi.mock('@apollo/client/react', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@apollo/client/react')>();
  const realUseMutation = actual.useMutation;
  const useControlledMutation = (mutation: unknown, options?: unknown): unknown => {
    if (!deskMutation.active || deskMutation.run === undefined) {
      return (realUseMutation as (m: unknown, o?: unknown) => unknown)(mutation, options);
    }
    const run = deskMutation.run;
    const mutate = (callOptions?: { variables?: { input: Record<string, unknown> } }): Promise<unknown> =>
      run(callOptions?.variables?.input ?? {});
    return [mutate, { loading: false, called: false, data: undefined, error: undefined, client: undefined, reset: () => {} }];
  };
  return { ...actual, useMutation: useControlledMutation as typeof realUseMutation };
});

type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];
type EventRow = DatasetRow['event'];
type ProductRow = DatasetRow['catalogProducts'][number];
type PaymentMethodRow = DatasetRow['unitPaymentMethods'][number];
type AllocationRow = DatasetRow['allocations'][number];
type SaleRow = DatasetRow['sales'][number];

/** One catalog product; overrides replace individual fields. */
const makeProduct = (overrides: Partial<ProductRow> = {}): ProductRow => ({
  __typename: 'Product',
  productId: 'prod-1',
  productName: 'Cookie',
  description: null,
  priceCents: 500,
  sortOrder: 1,
  ...overrides,
});

/** One payment method summary; overrides replace individual fields. */
const makePaymentMethod = (overrides: Partial<PaymentMethodRow> = {}): PaymentMethodRow => ({
  __typename: 'UnitPaymentMethodSummary',
  paymentMethodId: 'pm-venmo',
  displayName: 'Venmo',
  isBuiltIn: false,
  isActive: true,
  hasQrCode: true,
  ...overrides,
});

/** One stock allocation; overrides replace individual fields. */
const makeAllocation = (overrides: Partial<AllocationRow> = {}): AllocationRow => ({
  __typename: 'EventInventoryAllocation',
  unitCampaignId: 'uc-1',
  showAndSellId: 'ss-1',
  productId: 'prod-1',
  productName: 'Cookie',
  startAt: '2026-03-01T09:00:00.000Z',
  endAt: '2026-03-01T17:00:00.000Z',
  status: 'OPEN',
  allocatedQty: 10,
  soldQty: 0,
  releasedQty: 0,
  remainingQty: 10,
  version: 1,
  updatedAt: null,
  ...overrides,
});

/** One sale line; overrides replace individual fields. */
const makeSaleLine = (overrides: Partial<SaleRow['lineItems'][number]> = {}): SaleRow['lineItems'][number] => ({
  __typename: 'ShowAndSellSaleLine',
  lineItemId: 'line-1',
  productId: 'prod-1',
  productNameSnapshot: 'Cookie',
  unitPriceCentsSnapshot: 500,
  immediateQty: 2,
  weOweQty: 0,
  subtotalCents: 1000,
  ...overrides,
});

/** One recorded sale; overrides replace individual fields. */
const makeSale = (overrides: Partial<SaleRow> = {}): SaleRow => ({
  __typename: 'ShowAndSellSale',
  saleId: 'sale-1',
  showAndSellId: 'ss-1',
  unitCampaignId: 'uc-1',
  saleAt: '2026-03-01T10:00:00.000Z',
  status: 'ACTIVE',
  revision: 0,
  buyerName: 'Ada Buyer',
  buyerPhone: null,
  buyerEmail: null,
  totalCents: 1000,
  enteredByAccountId: 'acct-1',
  voidedByAccountId: null,
  voidedAt: null,
  voidReason: null,
  version: 7,
  createdAt: '2026-03-01T10:00:00.000Z',
  updatedAt: '2026-03-01T10:00:00.000Z',
  paymentMethodSnapshot: {
    __typename: 'PaymentMethodSnapshot',
    methodCode: 'CASH',
    displayName: 'Cash',
    otherDetails: null,
  },
  lineItems: [makeSaleLine()],
  priorRevisions: [],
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
  weOweEnabled: true,
  productIds: ['prod-1', 'prod-2'],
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

/** The default catalog: a Cookie and a Muffin. */
const DEFAULT_PRODUCTS: ProductRow[] = [
  makeProduct(),
  makeProduct({ productId: 'prod-2', productName: 'Muffin', priceCents: 300, sortOrder: 2 }),
];

/** The default payment methods: three built-ins, an active custom Venmo, and an inactive OldPay. */
const PAYMENT_METHODS: PaymentMethodRow[] = [
  makePaymentMethod({ paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, hasQrCode: false }),
  makePaymentMethod({ paymentMethodId: 'BUILTIN#CHECK', displayName: 'Check', isBuiltIn: true, hasQrCode: false }),
  makePaymentMethod({ paymentMethodId: 'BUILTIN#OTHER', displayName: 'Other', isBuiltIn: true, hasQrCode: false }),
  makePaymentMethod(),
  makePaymentMethod({ paymentMethodId: 'pm-oldpay', displayName: 'OldPay', isActive: false, hasQrCode: false }),
];

/** The default allocations: an OPEN Cookie allocation and a RELEASED Muffin one. */
const DEFAULT_ALLOCATIONS: AllocationRow[] = [
  makeAllocation(),
  makeAllocation({
    productId: 'prod-2',
    productName: 'Muffin',
    status: 'RELEASED',
    allocatedQty: 4,
    releasedQty: 4,
    remainingQty: 0,
  }),
];

/** Both products OPEN so quick-entry batches pass the allocation pre-validation. */
const OPEN_ALLOCATIONS: AllocationRow[] = [
  makeAllocation(),
  makeAllocation({
    productId: 'prod-2',
    productName: 'Muffin',
    status: 'OPEN',
    allocatedQty: 4,
    releasedQty: 0,
    remainingQty: 4,
  }),
];

/** Captured mutation inputs, reset between tests. */
let capturedCreateInput: Record<string, unknown> | undefined;
let capturedCorrectInput: Record<string, unknown> | undefined;
let capturedVoidInput: Record<string, unknown> | undefined;
/** Every input a quick-entry batch submitted, in order; reset between tests. */
let capturedCreateInputs: Record<string, unknown>[] = [];

/**
 * A create-sale mock that appends each submitted input to the batch capture.
 * An optional `delay` (ms) holds the response back so a test can unmount the
 * panel while the mutation is still in flight.
 */
const capturingCreateSaleMock = (delay?: number): MockedResponse => ({
  request: {
    query: CREATE_SHOW_AND_SELL_SALE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCreateInputs.push(vars.input);
      return true;
    },
  },
  result: { data: { createShowAndSellSale: makeSale() } },
  delay,
});

/** A create-sale mock that captures each submitted input AND fails with the given message. */
const failingCapturingCreateSaleMock = (message: string): MockedResponse => ({
  request: {
    query: CREATE_SHOW_AND_SELL_SALE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCreateInputs.push(vars.input);
      return true;
    },
  },
  error: new Error(message),
});

/** A create-sale mock that captures the submitted input. */
const createSaleMock = (): MockedResponse => ({
  request: {
    query: CREATE_SHOW_AND_SELL_SALE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCreateInput = vars.input;
      return true;
    },
  },
  result: { data: { createShowAndSellSale: makeSale() } },
});

/** A correct-sale mock that captures the submitted input. */
const correctSaleMock = (): MockedResponse => ({
  request: {
    query: CORRECT_SHOW_AND_SELL_SALE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCorrectInput = vars.input;
      return true;
    },
  },
  result: { data: { correctShowAndSellSale: makeSale() } },
});

/** A void-sale mock that captures the submitted input. */
const voidSaleMock = (): MockedResponse => ({
  request: {
    query: VOID_SHOW_AND_SELL_SALE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedVoidInput = vars.input;
      return true;
    },
  },
  result: { data: { voidShowAndSellSale: makeSale() } },
});

/** A mutation mock that rejects with the given message, optionally after a `delay` (ms). */
const saleErrorMock = (
  query: MockedResponse['request']['query'],
  message: string,
  delay?: number,
): MockedResponse => ({
  request: { query, variables: () => true },
  error: new Error(message),
  delay,
});

/** Renders the section with the given overrides/mocks; returns the harness. */
const renderSection = (
  overrides: {
    event?: EventRow;
    sales?: SaleRow[];
    catalogProducts?: ProductRow[];
    unitPaymentMethods?: PaymentMethodRow[];
    allocations?: AllocationRow[];
  } = {},
  mocks: MockedResponse[] = [],
  onOpenPrintableSheets?: () => void,
  onChanged = vi.fn(),
) => {
  const props = {
    event: makeEvent(),
    sales: [] as SaleRow[],
    catalogProducts: DEFAULT_PRODUCTS,
    unitPaymentMethods: PAYMENT_METHODS,
    allocations: DEFAULT_ALLOCATIONS,
    ...overrides,
  };
  const result = render(
    <MockedProvider mocks={mocks}>
      <EventSalesSection
        event={props.event}
        unitTimezone="America/Chicago"
        catalogProducts={props.catalogProducts}
        unitPaymentMethods={props.unitPaymentMethods}
        allocations={props.allocations}
        sales={props.sales}
        onChanged={onChanged}
        onOpenPrintableSheets={onOpenPrintableSheets}
      />
    </MockedProvider>,
  );
  return { ...result, onChanged };
};

/**
 * The EventSalesSection element for a `rerender`: the same tree shape
 * `renderSection` renders, so a test can swap the `event` prop - a version
 * bump landing from `onChanged()`'s refresh, or a different `showAndSellId`
 * under the pathless layout route - without remounting anything the first
 * render did not.
 */
const sectionElement = (
  event: EventRow,
  overrides: { allocations?: AllocationRow[] } = {},
  onChanged = vi.fn(),
) => (
  <MockedProvider mocks={[]}>
    <EventSalesSection
      event={event}
      unitTimezone="America/Chicago"
      catalogProducts={DEFAULT_PRODUCTS}
      unitPaymentMethods={PAYMENT_METHODS}
      allocations={overrides.allocations ?? DEFAULT_ALLOCATIONS}
      sales={[]}
      onChanged={onChanged}
    />
  </MockedProvider>
);

/** The Record Sale trigger button, by its accessible name. */
const recordButton = (): HTMLElement => screen.getByRole('button', { name: /^Record Sale$/ });

/** Opens the record dialog and returns it. */
const openRecordDialog = async (user: ReturnType<typeof userEvent.setup>): Promise<HTMLElement> => {
  await user.click(recordButton());
  return screen.findByRole('dialog');
};

/** Fills a labeled field inside the dialog. */
const fillField = (dialog: HTMLElement, label: string, value: string): void => {
  fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
};

/** Picks a payment option from the dialog's Payment Method selector. */
const selectPayment = async (
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  optionName: string,
): Promise<void> => {
  await user.click(within(dialog).getByRole('combobox', { name: /^payment method$/i }));
  const option = await screen.findByRole('option', { name: optionName });
  await user.click(option);
};

/** Dismisses the dialog's error alert. */
const dismissDialogAlert = async (user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement): Promise<void> => {
  const alert = within(dialog).getByRole('alert');
  await user.click(within(alert).getByRole('button'));
};

/** Clicks the dialog's submit button. */
const submitDialog = async (user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, label: string): Promise<void> => {
  await user.click(within(dialog).getByRole('button', { name: new RegExp(`^${label}$`) }));
};

describe('EventSalesSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInput = undefined;
    capturedCorrectInput = undefined;
    capturedVoidInput = undefined;
    capturedCreateInputs = [];
  });

  test('shows the scheduled notice and disables the desk', async () => {
    renderSection({ event: makeEvent({ status: 'SCHEDULED', effectiveStatus: 'SCHEDULED' }) });

    expect(await screen.findByText('Sales entry opens once the Show & Sell starts.')).toBeInTheDocument();
    expect(recordButton()).toBeDisabled();
    expect(screen.getByText('No sales recorded yet.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Sales Desk' })).toBeInTheDocument();
  });

  test('locks the desk for a finalized event', async () => {
    renderSection({
      event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
      sales: [makeSale()],
    });

    expect(await screen.findByText('Sales are locked because this Show & Sell is Finalized.')).toBeInTheDocument();
    expect(recordButton()).toBeDisabled();
    expect(screen.getByText('Ada Buyer')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Correct$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Void$/ })).not.toBeInTheDocument();
  });

  test('locks the desk for a cancelled event', async () => {
    renderSection({
      event: makeEvent({ status: 'CANCELLED', effectiveStatus: 'CANCELLED' }),
      sales: [makeSale()],
    });

    expect(await screen.findByText('Sales are locked because this Show & Sell is Cancelled.')).toBeInTheDocument();
    expect(recordButton()).toBeDisabled();
  });

  test('opens the desk for ended and reopened events', async () => {
    renderSection({ event: makeEvent({ status: 'ENDED', effectiveStatus: 'ENDED' }) });
    expect(recordButton()).toBeEnabled();
    expect(screen.queryByText(/Sales are locked/)).not.toBeInTheDocument();
    cleanup();

    renderSection({ event: makeEvent({ status: 'REOPENED', effectiveStatus: 'REOPENED' }) });
    expect(recordButton()).toBeEnabled();
    expect(screen.queryByText(/Sales are locked/)).not.toBeInTheDocument();
  });

  test('renders sale rows with buyer, revision, void, payment, totals, and lines', async () => {
    renderSection({
      sales: [
        makeSale(),
        makeSale({
          saleId: 'sale-2',
          buyerName: null,
          revision: 2,
          saleAt: '2026-03-01T11:00:00.000Z',
          paymentMethodSnapshot: {
            __typename: 'PaymentMethodSnapshot',
            methodCode: 'pm-venmo',
            displayName: 'Venmo',
            otherDetails: null,
          },
          lineItems: [
            makeSaleLine({
              lineItemId: 'line-2',
              productId: 'prod-2',
              productNameSnapshot: 'Muffin',
              unitPriceCentsSnapshot: 300,
              immediateQty: 2,
              weOweQty: 1,
              subtotalCents: 900,
            }),
          ],
          totalCents: 900,
        }),
        makeSale({
          saleId: 'sale-3',
          buyerName: 'Cy Buyer',
          status: 'VOIDED',
          voidReason: 'Duplicate sale',
          lineItems: [makeSaleLine({ lineItemId: 'line-3', immediateQty: 1, subtotalCents: 500 })],
          totalCents: 500,
        }),
      ],
    });

    // The buyer display, the Walk-up fallback, and the revision/void markers.
    expect(screen.getByText('Ada Buyer')).toBeInTheDocument();
    expect(screen.getByText('Walk-up')).toBeInTheDocument();
    expect(screen.getByText('Cy Buyer')).toBeInTheDocument();
    expect(screen.getByText('Rev 2')).toBeInTheDocument();
    expect(screen.getByText('Voided')).toBeInTheDocument();

    // The payment/time/total line and the product-line labels with the owed suffix.
    expect(screen.getByText(/· Cash · \$10\.00/)).toBeInTheDocument();
    expect(screen.getByText(/· Venmo · \$9\.00/)).toBeInTheDocument();
    expect(screen.getByText(/· Cash · \$5\.00/)).toBeInTheDocument();
    expect(screen.getByText('Cookie × 2')).toBeInTheDocument();
    expect(screen.getByText('Muffin × 3 · 1 owed')).toBeInTheDocument();
    expect(screen.getByText('Cookie × 1')).toBeInTheDocument();

    // Only the ACTIVE sales of an open event offer Correct/Void.
    expect(screen.getAllByRole('button', { name: /^Correct$/ })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: /^Void$/ })).toHaveLength(2);
    expect(screen.getByText('We Owe Enabled')).toBeInTheDocument();
  });

  test('offers Printable Sheets only when the callback is supplied', async () => {
    renderSection();
    expect(screen.queryByRole('button', { name: /^Printable Sheets$/ })).not.toBeInTheDocument();

    const onOpenPrintableSheets = vi.fn();
    renderSection({}, [], onOpenPrintableSheets);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /^Printable Sheets$/ }));
    expect(onOpenPrintableSheets).toHaveBeenCalledTimes(1);
  });

  test('records a sale with the exact create variables', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({}, [createSaleMock()]);

    const dialog = await openRecordDialog(user);

    // The PAY-05 split-payment hint and the allocation remaining hint are visible.
    expect(
      screen.getByText('For split payments, select Other and enter each payment method and amount.'),
    ).toBeInTheDocument();
    expect(screen.getByText('10 remaining')).toBeInTheDocument();

    fillField(dialog, 'Buyer Phone (optional)', '555-0100');
    fillField(dialog, 'Buyer Email (optional)', 'buyer@example.com');
    fillField(dialog, 'Immediate Qty for Cookie', '2');
    await submitDialog(user, dialog, 'Save Sale');

    await waitFor(() => {
      expect(capturedCreateInput).toBeDefined();
    });
    expect(capturedCreateInput).toMatchObject({
      showAndSellId: 'ss-1',
      paymentMethodCode: 'CASH',
      otherDetails: null,
      buyerName: null,
      buyerPhone: '555-0100',
      buyerEmail: 'buyer@example.com',
      lineItems: [{ productId: 'prod-1', immediateQty: 2, weOweQty: 0 }],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('records an Other payment with details and a we-owe buyer name', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({}, [createSaleMock()]);

    const dialog = await openRecordDialog(user);
    await selectPayment(user, dialog, 'Other');

    // Selecting Other reveals the Other Payment Details field.
    expect(within(dialog).getByLabelText('Other Payment Details')).toBeInTheDocument();
    fillField(dialog, 'Other Payment Details', 'Venmo 10 + cash 5');
    fillField(dialog, 'Buyer Name', 'Walk-in Dave');
    fillField(dialog, 'Immediate Qty for Cookie', '1');
    fillField(dialog, 'We Owe Qty for Muffin', '1');
    await submitDialog(user, dialog, 'Save Sale');

    await waitFor(() => {
      expect(capturedCreateInput).toBeDefined();
    });
    expect(capturedCreateInput).toMatchObject({
      paymentMethodCode: 'OTHER',
      otherDetails: 'Venmo 10 + cash 5',
      buyerName: 'Walk-in Dave',
      buyerPhone: null,
      buyerEmail: null,
      lineItems: [
        { productId: 'prod-1', immediateQty: 1, weOweQty: 0 },
        { productId: 'prod-2', immediateQty: 0, weOweQty: 1 },
      ],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('refuses invalid quantities with a dismissible alert', async () => {
    const user = userEvent.setup();
    renderSection({}, []);

    const dialog = await openRecordDialog(user);
    const input = within(dialog).getByLabelText('Immediate Qty for Cookie');

    // A non-numeric draft is refused.
    fireEvent.change(input, { target: { value: 'abc' } });
    await submitDialog(user, dialog, 'Save Sale');
    await waitFor(() => {
      expect(screen.getByText('Quantities for Cookie must be whole numbers from 0 to 1,000,000.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // A draft above the quantity cap is refused.
    fireEvent.change(input, { target: { value: '1000001' } });
    await submitDialog(user, dialog, 'Save Sale');
    await waitFor(() => {
      expect(screen.getByText('Quantities for Cookie must be whole numbers from 0 to 1,000,000.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // A draft beyond the safe-integer range is refused.
    fireEvent.change(input, { target: { value: '9007199254740993' } });
    await submitDialog(user, dialog, 'Save Sale');
    await waitFor(() => {
      expect(screen.getByText('Quantities for Cookie must be whole numbers from 0 to 1,000,000.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);
    expect(capturedCreateInput).toBeUndefined();
  });

  test('refuses the empty batch, the nameless we-owe buyer, and blank Other details', async () => {
    const user = userEvent.setup();
    renderSection({}, []);

    const dialog = await openRecordDialog(user);

    // Every quantity at 0: the batch is empty.
    await submitDialog(user, dialog, 'Save Sale');
    await waitFor(() => {
      expect(screen.getByText('Enter a quantity of at least 1 for at least one product.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // A we-owe line without a buyer name is refused.
    fillField(dialog, 'We Owe Qty for Cookie', '1');
    await submitDialog(user, dialog, 'Save Sale');
    await waitFor(() => {
      expect(screen.getByText('Buyer Name is required when the sale carries We Owe quantity.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // Other without details is refused (the buyer name now satisfies the we-owe rule).
    fillField(dialog, 'Buyer Name', 'Dave');
    await selectPayment(user, dialog, 'Other');
    await submitDialog(user, dialog, 'Save Sale');
    await waitFor(() => {
      expect(screen.getByText('Other Payment Details must be non-blank text.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);
    expect(capturedCreateInput).toBeUndefined();
  });

  test('a create mutation error keeps the dialog open and surfaces a dismissible alert', async () => {
    const user = userEvent.setup();
    renderSection({}, [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'sale refused')]);

    const dialog = await openRecordDialog(user);
    fillField(dialog, 'Immediate Qty for Cookie', '2');
    await submitDialog(user, dialog, 'Save Sale');

    await waitFor(() => {
      expect(screen.getByText('sale refused')).toBeInTheDocument();
    });
    // The dialog stays open after the error.
    expect(screen.getByRole('heading', { name: 'Record Sale' })).toBeInTheDocument();
    await dismissDialogAlert(user, dialog);
    expect(capturedCreateInput).toBeUndefined();
  });

  test('a we-owe-disabled event shows the notice and hides the we-owe inputs', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { event: makeEvent({ weOweEnabled: false }) },
      [createSaleMock()],
    );

    // The header carries no We Owe Enabled chip.
    expect(screen.queryByText('We Owe Enabled')).not.toBeInTheDocument();

    const dialog = await openRecordDialog(user);
    expect(screen.getByText('We Owe is disabled for this Show & Sell')).toBeInTheDocument();
    expect(within(dialog).queryByLabelText('We Owe Qty for Cookie')).not.toBeInTheDocument();

    fillField(dialog, 'Immediate Qty for Cookie', '1');
    await submitDialog(user, dialog, 'Save Sale');

    await waitFor(() => {
      expect(capturedCreateInput).toBeDefined();
    });
    expect(capturedCreateInput).toMatchObject({
      lineItems: [{ productId: 'prod-1', immediateQty: 1, weOweQty: 0 }],
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('the payment selector offers the built-ins and active customs only', async () => {
    const user = userEvent.setup();
    renderSection({}, []);

    const dialog = await openRecordDialog(user);
    await user.click(within(dialog).getByRole('combobox', { name: /^payment method$/i }));

    expect(await screen.findByRole('option', { name: 'Cash' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Check' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Other' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Venmo' })).toBeInTheDocument();
    // The inactive custom method is not selectable.
    expect(screen.queryByRole('option', { name: 'OldPay' })).not.toBeInTheDocument();
  });

  test('the correct dialog prefills from the sale and submits the correction variables', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ sales: [makeSale()] }, [correctSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    expect(screen.getByRole('heading', { name: 'Correct Sale' })).toBeInTheDocument();

    // The buyer fields and the sale's quantities are prefilled.
    expect(within(dialog).getByLabelText('Buyer Name')).toHaveValue('Ada Buyer');
    expect(within(dialog).getByLabelText('Buyer Phone (optional)')).toHaveValue('');
    expect(within(dialog).getByLabelText('Immediate Qty for Cookie')).toHaveValue('2');
    expect(within(dialog).getByLabelText('We Owe Qty for Cookie')).toHaveValue('0');
    expect(within(dialog).getByLabelText('Correction Reason')).toBeInTheDocument();

    fillField(dialog, 'Correction Reason', 'Wrong quantity');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(capturedCorrectInput).toBeDefined();
    });
    expect(capturedCorrectInput).toMatchObject({
      saleId: 'sale-1',
      showAndSellId: 'ss-1',
      paymentMethodCode: 'CASH',
      otherDetails: null,
      buyerName: 'Ada Buyer',
      buyerPhone: null,
      buyerEmail: null,
      lineItems: [{ productId: 'prod-1', immediateQty: 2, weOweQty: 0 }],
      reason: 'Wrong quantity',
      expectedEventVersion: 3,
      expectedSaleVersion: 7,
      idempotencyKey: 'test-idempotency-key-1',
    });

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('the correct dialog refuses a blank reason', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, []);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');

    await submitDialog(user, dialog, 'Save Correction');
    await waitFor(() => {
      expect(screen.getByText('Correction Reason must not be blank.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);
    expect(capturedCorrectInput).toBeUndefined();
  });

  test('the correct dialog keeps a deactivated snapshot method selectable', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      {
        sales: [
          makeSale({
            paymentMethodSnapshot: {
              __typename: 'PaymentMethodSnapshot',
              methodCode: 'pm-oldpay',
              displayName: 'OldPay',
              otherDetails: null,
            },
          }),
        ],
      },
      [correctSaleMock()],
    );

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');

    // The sale's deactivated method stays in the selector; selecting it
    // proves the correction can keep referencing it (and closes the menu).
    await selectPayment(user, dialog, 'OldPay');

    fillField(dialog, 'Correction Reason', 'Method was deactivated');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(capturedCorrectInput).toBeDefined();
    });
    expect(capturedCorrectInput).toMatchObject({
      saleId: 'sale-1',
      paymentMethodCode: 'pm-oldpay',
      reason: 'Method was deactivated',
      expectedSaleVersion: 7,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('the correct dialog zeroes we-owe quantities on a we-owe-disabled event', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      {
        event: makeEvent({ weOweEnabled: false }),
        sales: [
          makeSale({
            lineItems: [
              makeSaleLine({
                lineItemId: 'line-2',
                productId: 'prod-2',
                productNameSnapshot: 'Muffin',
                immediateQty: 1,
                weOweQty: 2,
                subtotalCents: 300,
              }),
            ],
            totalCents: 300,
          }),
        ],
      },
      [correctSaleMock()],
    );

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');

    expect(within(dialog).queryByLabelText('We Owe Qty for Muffin')).not.toBeInTheDocument();
    fillField(dialog, 'Correction Reason', 'We owe no longer applies');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(capturedCorrectInput).toBeDefined();
    });
    expect(capturedCorrectInput).toMatchObject({
      lineItems: [{ productId: 'prod-2', immediateQty: 1, weOweQty: 0 }],
      reason: 'We owe no longer applies',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('a correct mutation error keeps the dialog open', async () => {
    const user = userEvent.setup();
    renderSection(
      { sales: [makeSale()] },
      [saleErrorMock(CORRECT_SHOW_AND_SELL_SALE, 'correction refused')],
    );

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Correction Reason', 'Wrong quantity');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(screen.getByText('correction refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Correct Sale' })).toBeInTheDocument();
  });

  test('voids a sale with the void variables after the reason check', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ sales: [makeSale()] }, [voidSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Void$/ }));
    const dialog = await screen.findByRole('dialog');
    expect(screen.getByRole('heading', { name: 'Void Sale' })).toBeInTheDocument();

    // The blank reason is refused first.
    await submitDialog(user, dialog, 'Void Sale');
    await waitFor(() => {
      expect(screen.getByText('Void Reason must not be blank.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    fillField(dialog, 'Void Reason', 'Buyer paid in the wrong currency');
    await submitDialog(user, dialog, 'Void Sale');

    await waitFor(() => {
      expect(capturedVoidInput).toBeDefined();
    });
    expect(capturedVoidInput).toMatchObject({
      saleId: 'sale-1',
      showAndSellId: 'ss-1',
      reason: 'Buyer paid in the wrong currency',
      expectedEventVersion: 3,
      expectedSaleVersion: 7,
      idempotencyKey: 'test-idempotency-key-1',
    });

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('a void mutation error keeps the dialog open', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, [saleErrorMock(VOID_SHOW_AND_SELL_SALE, 'void refused')]);

    await user.click(screen.getByRole('button', { name: /^Void$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Void Reason', 'Duplicate sale');
    await submitDialog(user, dialog, 'Void Sale');

    await waitFor(() => {
      expect(screen.getByText('void refused')).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'Void Sale' })).toBeInTheDocument();
  });

  test('Cancel closes the record dialog without writing', async () => {
    const user = userEvent.setup();
    renderSection({}, [createSaleMock()]);

    const dialog = await openRecordDialog(user);
    fillField(dialog, 'Immediate Qty for Cookie', '2');
    await user.click(within(dialog).getByRole('button', { name: /^Cancel$/ }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedCreateInput).toBeUndefined();
  });

  test('warns when correcting stored we-owe on a disabled event, blocks missing products, and shows otherDetails', async () => {
    const user = userEvent.setup();
    renderSection(
      {
        event: makeEvent({ weOweEnabled: false }),
        sales: [
          makeSale({
            paymentMethodSnapshot: {
              __typename: 'PaymentMethodSnapshot',
              methodCode: 'OTHER',
              displayName: 'Other',
              otherDetails: 'Split cash + check',
            },
            lineItems: [
              makeSaleLine({
                lineItemId: 'line-we-owe',
                productId: 'prod-missing',
                productNameSnapshot: 'Archived Popcorn',
                immediateQty: 1,
                weOweQty: 2,
                subtotalCents: 300,
              }),
            ],
            totalCents: 300,
          }),
        ],
      },
      [],
    );

    expect(screen.getByText('Split cash + check')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText(
        /We Owe is disabled for this Show & Sell\. Saving this correction will set stored We Owe quantities to 0\./,
      ),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText(/Cannot correct this sale because these products are missing from the catalog: Archived Popcorn\./),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /^Save Correction$/ })).toBeDisabled();
  });

  test('calls onChanged when a sale mutation fails', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({}, [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'sale refused')]);

    const dialog = await openRecordDialog(user);
    fillField(dialog, 'Immediate Qty for Cookie', '2');
    await submitDialog(user, dialog, 'Save Sale');

    await waitFor(() => {
      expect(screen.getByText('sale refused')).toBeInTheDocument();
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });
});

/**
 * The Sales Desk quick-entry panel (SalesDeskBatchPanel): the default
 * Tallied Totals grid with live sums and sequential per-column saves, the
 * Spreadsheet Entry mode with running totals and method chips, the
 * mid-batch failure contract (saved entries clear, the rest stay and retry
 * alone; an ambiguous failure replays the failed entry's key and attempted
 * version while a definitive backend rejection drops the attempt slot for a
 * fresh key at the refetched version, and the batch cursor never advances
 * backwards after a replay), the aggregate allocation pre-validation, the
 * per-entry idempotency contract (distinct keys per draft group, fresh keys
 * per later batch), the no-latch validation alerts, the status gates that
 * hide the panel, row removal and per-row Other details, the dismissible
 * batch-error alert, bare non-Error rejection handling, the per-event panel
 * key, the busy-gated Save click and the null mode-toggle click, and the
 * unmount-mid-batch refresh contract.
 */
describe('EventSalesSection quick entry', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInput = undefined;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('tallied totals shows live sums and saves one sequential sale per payment column', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(), capturingCreateSaleMock()],
    );

    // The Tallied Totals grid is the default mode, in booth-sheet column order.
    const table = screen.getByRole('table', { name: 'Tallied sales entry' });
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['Product', 'Price', 'Left', 'Cash', 'Check', 'Venmo', 'Other', 'Row Qty', 'Row Total']);
    // The Left column shows the open allocation remaining while pre-finalized.
    expect(within(table).getByText('10')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Muffin — Cash'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Cookie — Venmo'), { target: { value: '1' } });

    // Live column and row sums while typing: Cash 2x$5 + 1x$3, Cookie row 3x$5.
    expect(screen.getByText('$13.00')).toBeInTheDocument();
    expect(screen.getByText('$15.00')).toBeInTheDocument();
    // The shaded Totals footer carries the per-method sums, units, and grand total.
    const footer = within(table).getByText('Totals').closest('tr') as HTMLElement;
    expect(within(footer).getByText('$5.00')).toBeInTheDocument();
    expect(within(footer).getByText('4')).toBeInTheDocument();
    expect(within(footer).getByText('$18.00')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    // One CREATE_SHOW_AND_SELL_SALE per payment column, versions v then v+1.
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-1',
      paymentMethodCode: 'CASH',
      otherDetails: null,
      lineItems: [
        { productId: 'prod-1', immediateQty: 2, weOweQty: 0 },
        { productId: 'prod-2', immediateQty: 1, weOweQty: 0 },
      ],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'pm-venmo',
      lineItems: [{ productId: 'prod-1', immediateQty: 1, weOweQty: 0 }],
      expectedEventVersion: 4,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // The tally draft is reset after the batch.
    expect(screen.getByLabelText('Cookie — Cash')).toHaveValue('');
  });

  test('tallied totals reveals the Other details field only when the Other column is used', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    expect(screen.queryByLabelText('Other Payment Details')).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Cookie — Other'), { target: { value: '1' } });
    // The `required` star rides the label text, so match it as a prefix.
    expect(screen.getByLabelText(/Other Payment Details/)).toBeInTheDocument();
    // The blank-details refusal shows live, before any mutation goes out.
    expect(screen.getByText('Other Payment Details must be non-blank text.')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Other Payment Details/), { target: { value: 'Venmo $5' } });
    expect(screen.queryByText('Other Payment Details must be non-blank text.')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      paymentMethodCode: 'OTHER',
      otherDetails: 'Venmo $5',
      lineItems: [{ productId: 'prod-1', immediateQty: 1, weOweQty: 0 }],
      expectedEventVersion: 3,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('spreadsheet entry shows live running totals and method chips, then saves one sale per row', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(), capturingCreateSaleMock()],
    );

    await user.click(screen.getByRole('button', { name: /^Spreadsheet Entry$/ }));
    const table = screen.getByRole('table', { name: 'Spreadsheet sales entry' });

    // Three blank rows to start.
    expect(screen.getByLabelText('Row 1 Cookie')).toBeInTheDocument();
    expect(screen.getByLabelText('Row 3 Muffin')).toBeInTheDocument();
    expect(screen.queryByLabelText('Row 4 Cookie')).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Row 2 Muffin'), { target: { value: '1' } });

    // Row 2 pays with Venmo.
    await user.click(screen.getByRole('combobox', { name: 'Row 2 Payment Method' }));
    await user.click(await screen.findByRole('option', { name: 'Venmo' }));

    // Live row total and the per-method chips remove every ounce of mental math.
    expect(screen.getByText('$10.00')).toBeInTheDocument();
    expect(screen.getByText('Cash: $10.00')).toBeInTheDocument();
    expect(screen.getByText('Venmo: $3.00')).toBeInTheDocument();
    expect(screen.getByText('Grand Total: $13.00')).toBeInTheDocument();
    const footer = within(table).getByText('Running Totals').closest('tr') as HTMLElement;
    expect(within(footer).getByText('2')).toBeInTheDocument();
    expect(within(footer).getByText('1')).toBeInTheDocument();
    expect(within(footer).getByText('$13.00')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^\+ Add Row$/ }));
    expect(screen.getByLabelText('Row 4 Cookie')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Spreadsheet Sales$/ }));

    // One sale per non-empty row (the blank added row is skipped), v then v+1.
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-1',
      paymentMethodCode: 'CASH',
      lineItems: [{ productId: 'prod-1', immediateQty: 2, weOweQty: 0 }],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'pm-venmo',
      lineItems: [{ productId: 'prod-2', immediateQty: 1, weOweQty: 0 }],
      expectedEventVersion: 4,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // The rows reset to three fresh blanks.
    expect(screen.queryByLabelText('Row 4 Cookie')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
  });

  test('a mid-batch failure clears the saved sale, keeps the rest, and retries only the remainder', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [
        capturingCreateSaleMock(),
        saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'version conflict'),
        capturingCreateSaleMock(),
      ],
    );

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Cookie — Venmo'), { target: { value: '2' } });

    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    // Sale 1 (Cash) saved and cleared from the draft; sale 2 (Venmo) failed and stayed.
    await waitFor(() => {
      expect(screen.getByText(/Saved 1 of 2 sales/)).toBeInTheDocument();
    });
    expect(screen.getByText(/version conflict/)).toBeInTheDocument();
    expect(screen.getByLabelText('Cookie — Cash')).toHaveValue('');
    expect(screen.getByLabelText('Cookie — Venmo')).toHaveValue('2');
    expect(onChanged).toHaveBeenCalledTimes(1);

    // The panel is idle again once the post-failure refresh settles.
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
    });

    // The retry submits only the remaining Venmo sale (the failed attempt
    // never reached a capturing mock, so this is the second capture).
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'pm-venmo',
      lineItems: [{ productId: 'prod-1', immediateQty: 2, weOweQty: 0 }],
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByLabelText('Cookie — Venmo')).toHaveValue('');
  });

  test('an aggregate over-allocation refuses before any mutation', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: [makeAllocation({ remainingQty: 3 })] }, []);

    // Cash 2 + Venmo 2 = 4 units against an open allocation of 3.
    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Cookie — Venmo'), { target: { value: '2' } });

    // The refusal shows live, naming the product and the remaining allocation.
    expect(
      screen.getByText('Cookie: entered 4 units but only 3 remain in the open allocation.'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    expect(capturedCreateInputs).toHaveLength(0);
    expect(onChanged).not.toHaveBeenCalled();
  });

  test('the quick-entry panel hides for scheduled, finalized, and cancelled events', () => {
    renderSection({ event: makeEvent({ status: 'SCHEDULED', effectiveStatus: 'SCHEDULED' }) });
    expect(screen.queryByRole('table', { name: 'Tallied sales entry' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Save Tallied Sales$/ })).not.toBeInTheDocument();
    cleanup();

    renderSection({
      event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
      sales: [makeSale()],
    });
    expect(screen.queryByRole('table', { name: 'Tallied sales entry' })).not.toBeInTheDocument();
    cleanup();

    renderSection({ event: makeEvent({ status: 'CANCELLED', effectiveStatus: 'CANCELLED' }) });
    expect(screen.queryByRole('table', { name: 'Spreadsheet sales entry' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Save Spreadsheet Sales$/ })).not.toBeInTheDocument();
    cleanup();

    // An open (ENDED) event shows the panel; an empty catalog hides it too.
    renderSection({ event: makeEvent({ status: 'ENDED', effectiveStatus: 'ENDED' }) });
    expect(screen.getByRole('table', { name: 'Tallied sales entry' })).toBeInTheDocument();
    cleanup();

    renderSection({ catalogProducts: [] });
    expect(screen.queryByRole('table', { name: 'Tallied sales entry' })).not.toBeInTheDocument();
  });

  test('a finalized-event reopen shows the em-dash Left column and skips the allocation gate', () => {
    renderSection({
      event: makeEvent({ status: 'REOPENED', effectiveStatus: 'REOPENED', latestFinalizationId: 'fin-1' }),
      allocations: [makeAllocation({ status: 'OPEN', remainingQty: 0 })],
    });

    // Post-finalization, the Left column reads '—' for every product.
    expect(screen.getAllByText('—')).toHaveLength(2);

    // And a quantity beyond the stale allocation still plans cleanly (no refusal).
    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '9' } });
    expect(screen.queryByText(/remain in the open allocation/)).not.toBeInTheDocument();
  });

  test('two identical spreadsheet rows get distinct idempotency keys and both commit', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(), capturingCreateSaleMock()],
    );

    await user.click(screen.getByRole('button', { name: /^Spreadsheet Entry$/ }));

    // Two rows, same payment, same product, same quantity: two logical writes.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Row 2 Cookie'), { target: { value: '2' } });

    await user.click(screen.getByRole('button', { name: /^Save Spreadsheet Sales$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      paymentMethodCode: 'CASH',
      lineItems: [{ productId: 'prod-1', immediateQty: 2, weOweQty: 0 }],
      expectedEventVersion: 3,
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'CASH',
      lineItems: [{ productId: 'prod-1', immediateQty: 2, weOweQty: 0 }],
      expectedEventVersion: 4,
    });
    // Identical payloads in distinct draft groups (row ids) get distinct keys.
    expect(capturedCreateInputs[0].idempotencyKey).toBe('test-idempotency-key-1');
    expect(capturedCreateInputs[1].idempotencyKey).toBe('test-idempotency-key-2');
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // Both rows cleared from the draft after the batch.
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    expect(screen.getByLabelText('Row 2 Cookie')).toHaveValue('');
  });

  test('a second identical batch on the same mounted page mints a fresh idempotency key', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(), capturingCreateSaleMock()],
    );

    // Batch 1: one Cash sale.
    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0].idempotencyKey).toBe('test-idempotency-key-1');
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });

    // The panel is idle again and the draft reset; the same cell filled the
    // same way is a brand-new logical write and must mint a fresh key.
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
    });
    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1].idempotencyKey).toBe('test-idempotency-key-2');
    expect(capturedCreateInputs[1].idempotencyKey).not.toBe(capturedCreateInputs[0].idempotencyKey);
  });

  test('an unchanged failed entry retries with its original key and attempted version', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [
        capturingCreateSaleMock(),
        failingCapturingCreateSaleMock('ambiguous timeout'),
        capturingCreateSaleMock(),
      ],
    );

    // Cash commits at v3; the Venmo attempt at v4 fails ambiguously (the
    // write may have committed server-side while the response was dropped).
    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Cookie — Venmo'), { target: { value: '2' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'pm-venmo',
      expectedEventVersion: 4,
      idempotencyKey: 'test-idempotency-key-2',
    });
    await waitFor(() => {
      expect(screen.getByText(/Saved 1 of 2 sales/)).toBeInTheDocument();
    });

    // The panel is idle again once the post-failure refresh settles.
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
    });

    // Retry with the draft unchanged: the Venmo entry replays its ORIGINAL
    // key and its ORIGINAL attempted version (4) - not the freshly-read
    // event.version (3) - so the backend's replay cache answers the retry
    // cleanly instead of refusing a key reuse or double-selling.
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      paymentMethodCode: 'pm-venmo',
      lineItems: [{ productId: 'prod-1', immediateQty: 2, weOweQty: 0 }],
      expectedEventVersion: 4,
      idempotencyKey: 'test-idempotency-key-2',
    });
    expect(capturedCreateInputs[2].idempotencyKey).toBe(capturedCreateInputs[1].idempotencyKey);
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByLabelText('Cookie — Venmo')).toHaveValue('');
  });

  test('a definitive backend CONFLICT clears the attempt slot: the unchanged retry mints a fresh key at the refreshed version', async () => {
    const user = userEvent.setup();
    // Attempt 1 resolves with the structured GraphQL error the backend emits
    // for the OCC version guard: a definitive rejection (no IDEM# marker was
    // stored), so the frozen (key, version) pair must NOT be replayed.
    let attempt = 0;
    deskMutation.active = true;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      attempt += 1;
      if (attempt === 1) {
        return {
          data: undefined,
          error: {
            message: 'Show & Sell event version changed; re-read and retry',
            errors: [
              { message: 'Show & Sell event version changed; re-read and retry', extensions: { errorCode: 'CONFLICT' } },
            ],
          },
        };
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };
    const { rerender, onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    // Attempt 1 fails at event.version 3 with the definitive CONFLICT.
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(await screen.findByText(/Could not save: Show & Sell event version changed/)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
    });

    // onChanged()'s refresh landed: the event moved from v3 to v5.
    rerender(sectionElement(makeEvent({ version: 5 }), { allocations: OPEN_ALLOCATIONS }, onChanged));

    // Saving again WITHOUT editing any cell: the dropped attempt record
    // mints a FRESH key at the refreshed version 5 - replaying the frozen
    // (key-1, version 3) pair could only fail the same OCC check forever.
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 5,
    });
    expect(capturedCreateInputs[1].idempotencyKey).toBe('test-idempotency-key-2');

    // The retry commits: the batch error clears and the draft resets.
    await waitFor(() => {
      expect(screen.queryByText(/Could not save/)).not.toBeInTheDocument();
      expect(screen.getByLabelText('Cookie — Cash')).toHaveValue('');
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(2);
    });
  });

  test('an ambiguous INTERNAL_ERROR preserves the frozen (key, version) for an exact replay', async () => {
    const user = userEvent.setup();
    // A 5xx-shaped rejection is ambiguous: the commit outcome is unknown, so
    // the attempt record survives and the unchanged retry replays exactly.
    let attempt = 0;
    deskMutation.active = true;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      attempt += 1;
      if (attempt === 1) {
        return {
          data: undefined,
          error: {
            message: 'The service is temporarily unavailable',
            errors: [{ message: 'The service is temporarily unavailable', extensions: { errorCode: 'INTERNAL_ERROR' } }],
          },
        };
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };
    const { rerender, onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
    });

    // The refresh moved the event to v5, but the ambiguous 5xx keeps the
    // frozen pair: the unchanged retry replays (key-1, version 3) exactly,
    // which the backend's replay cache answers cleanly if the write
    // committed, or the OCC check passes against an untouched v3 if not.
    rerender(sectionElement(makeEvent({ version: 5 }), { allocations: OPEN_ALLOCATIONS }, onChanged));

    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[1].idempotencyKey).toBe(capturedCreateInputs[0].idempotencyKey);
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(2);
    });
  });

  test('a DATABASE_ERROR (DynamoDB HTTP 500) is ambiguous: the unchanged retry replays the frozen pair', async () => {
    const user = userEvent.setup();
    // `classify_dynamodb_error` maps DynamoDB HTTP 500 to DATABASE_ERROR; the
    // commit outcome is unknown, so the old non-5xx denylist failed open on
    // it. The fail-safe pre-commit allowlist must keep the attempt record and
    // replay the frozen (key, version) instead of minting a fresh key.
    let attempt = 0;
    deskMutation.active = true;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      attempt += 1;
      if (attempt === 1) {
        return {
          data: undefined,
          error: {
            message: 'A DynamoDB error occurred',
            errors: [{ message: 'A DynamoDB error occurred', extensions: { errorCode: 'DATABASE_ERROR' } }],
          },
        };
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };
    const { rerender, onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
    });

    // The refresh moved the event to v5, but DATABASE_ERROR is not on the
    // pre-commit allowlist: the unchanged retry replays (key-1, version 3)
    // exactly instead of minting a fresh key at the refetched version.
    rerender(sectionElement(makeEvent({ version: 5 }), { allocations: OPEN_ALLOCATIONS }, onChanged));

    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[1].idempotencyKey).toBe(capturedCreateInputs[0].idempotencyKey);
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(2);
    });
  });

  test('after an ambiguous replay, the next batch entry advances from the refreshed version, not the replayed one', async () => {
    const user = userEvent.setup();
    let call = 0;
    deskMutation.active = true;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      call += 1;
      if (call === 1) {
        // The ambiguous transport timeout: no structured code, the commit
        // outcome is unknown, and the (key, version) pair stays frozen.
        throw new Error('network timeout');
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };
    const { rerender, onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // Two entries - Cash and Check - both against the OPEN allocations.
    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Cookie — Check'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    // Entry 1 (Cash) fails ambiguously at v3; the batch stops, nothing saved.
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(await screen.findByText(/Could not save: network timeout/)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
    });

    // The refresh moved the event to v5 (the timed-out write committed and
    // another writer landed on top of it).
    rerender(sectionElement(makeEvent({ version: 5 }), { allocations: OPEN_ALLOCATIONS }, onChanged));

    // The unchanged retry replays Cash with (key-1, version 3) - clean
    // against the committed write - and Check must then advance from the
    // REFRESHED v5, not v3+1=4, or its OCC check would fail.
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      paymentMethodCode: 'CASH',
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      paymentMethodCode: 'CHECK',
      expectedEventVersion: 5,
      idempotencyKey: 'test-idempotency-key-2',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(2);
    });
  });

  test('switching the event under a mounted section remounts the panel and resets the draft', async () => {
    const { rerender } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '2' } });
    expect(screen.getByLabelText('Cookie — Cash')).toHaveValue('2');

    // ShowAndSellDetailPage's pathless layout can swap :showAndSellId under
    // a mounted EventSalesSection; the panel's key={event.showAndSellId}
    // forces a clean remount, so the old event's draft (and its attempt
    // records) can never leak into the new event's desk.
    rerender(sectionElement(makeEvent({ showAndSellId: 'ss-2' }), { allocations: OPEN_ALLOCATIONS }));

    expect(screen.getByLabelText('Cookie — Cash')).toHaveValue('');
    expect(screen.getByRole('table', { name: 'Tallied sales entry' })).toBeInTheDocument();
  });

  test('a batch that saves nothing says "Could not save", never "No sales were saved"', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'the booth sheet went offline')],
    );

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    await waitFor(() => {
      expect(screen.getByText('Could not save: the booth sheet went offline')).toBeInTheDocument();
    });
    // Never claim nothing saved in a way a retry would contradict - and the
    // entry stays in the draft for the retry.
    expect(screen.queryByText(/No sales were saved/)).not.toBeInTheDocument();
    expect(screen.getByLabelText('Cookie — Cash')).toHaveValue('1');
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('fixing an invalid cell clears the validation alert with no latched batch error', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: 'abc' } });
    await waitFor(() => {
      expect(
        screen.getByText('Quantity for Cookie must be a whole number from 0 to 1,000,000.'),
      ).toBeInTheDocument();
    });

    // Clicking Save must NOT latch the refusal into a dismissible batch
    // error; the live validation alert is the only alert.
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Quantity for Cookie must be a whole number from 0 to 1,000,000.',
    );

    // Fixing the cell clears the refusal immediately - no stale latched alert.
    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('the empty-batch hint shows on Save and clears on edit or mode switch', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // A fresh empty form shows no alert.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    // Clicking Save on the empty form shows the empty-batch hint.
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    await waitFor(() => {
      expect(
        screen.getByText('Enter a quantity of at least 1 for at least one product.'),
      ).toBeInTheDocument();
    });

    // A mode switch clears the hint.
    await user.click(screen.getByRole('button', { name: /^Spreadsheet Entry$/ }));
    expect(
      screen.queryByText('Enter a quantity of at least 1 for at least one product.'),
    ).not.toBeInTheDocument();

    // Saving the empty spreadsheet form shows it again; editing a cell clears it.
    await user.click(screen.getByRole('button', { name: /^Save Spreadsheet Sales$/ }));
    await waitFor(() => {
      expect(
        screen.getByText('Enter a quantity of at least 1 for at least one product.'),
      ).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    expect(
      screen.queryByText('Enter a quantity of at least 1 for at least one product.'),
    ).not.toBeInTheDocument();
  });

  test('a pending batch disables the mode toggle, the panel save, and the section write buttons', async () => {
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const onChanged = vi.fn(() => refreshGate);
    renderSection(
      { allocations: OPEN_ALLOCATIONS, sales: [makeSale()] },
      [capturingCreateSaleMock()],
      undefined,
      onChanged,
    );

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });

    // Clicking Save latches the busy gate synchronously, before the first
    // mutation resolves: the panel's own Save and mode toggle are shut.
    fireEvent.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Tallied Totals$/ })).toBeDisabled();

    // The batch's mutation lands and the panel holds the gate through its
    // pending async refresh; the section's writes are gated by the panel's
    // busy flag (batchBusy via onBusyChange).
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeDisabled();
      expect(screen.getByRole('button', { name: /^Spreadsheet Entry$/ })).toBeDisabled();
      expect(recordButton()).toBeDisabled();
      expect(screen.getByRole('button', { name: /^Correct$/ })).toBeDisabled();
      expect(screen.getByRole('button', { name: /^Void$/ })).toBeDisabled();
    });

    // Releasing the refresh clears the gate everywhere.
    await act(async () => {
      releaseRefresh?.();
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
      expect(screen.getByRole('button', { name: /^Spreadsheet Entry$/ })).toBeEnabled();
      expect(recordButton()).toBeEnabled();
      expect(screen.getByRole('button', { name: /^Correct$/ })).toBeEnabled();
      expect(screen.getByRole('button', { name: /^Void$/ })).toBeEnabled();
    });
  });

  test('a spreadsheet row paid Other reveals its own details field and submits them', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Spreadsheet Entry$/ }));

    // Row 1 pays with Other: its own details field appears under the selector.
    await user.click(screen.getByRole('combobox', { name: 'Row 1 Payment Method' }));
    await user.click(await screen.findByRole('option', { name: 'Other' }));
    expect(screen.getByLabelText('Row 1 Other Details')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });

    // The blank-details refusal shows live for the row, before any mutation.
    expect(screen.getByText('Other Payment Details must be non-blank text.')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Row 1 Other Details'), { target: { value: 'split tender' } });
    expect(screen.queryByText('Other Payment Details must be non-blank text.')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Spreadsheet Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      paymentMethodCode: 'OTHER',
      otherDetails: 'split tender',
      lineItems: [{ productId: 'prod-1', immediateQty: 1, weOweQty: 0 }],
      expectedEventVersion: 3,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('removing spreadsheet rows renumbers the ledger and emptying it refuses the empty batch', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    await user.click(screen.getByRole('button', { name: /^Spreadsheet Entry$/ }));
    expect(screen.getByRole('button', { name: 'Remove row 3' })).toBeInTheDocument();

    // Removing the first row shifts every later row up one index.
    await user.click(screen.getByRole('button', { name: 'Remove row 1' }));
    expect(screen.queryByRole('button', { name: 'Remove row 3' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove row 2' })).toBeInTheDocument();

    // Removing the rest empties the ledger; Save then shows the empty-batch hint.
    await user.click(screen.getByRole('button', { name: 'Remove row 1' }));
    await user.click(screen.getByRole('button', { name: 'Remove row 1' }));
    expect(screen.queryByLabelText('Row 1 Cookie')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Spreadsheet Sales$/ }));
    expect(
      await screen.findByText('Enter a quantity of at least 1 for at least one product.'),
    ).toBeInTheDocument();
  });

  test('dismissing the batch error alert clears it and keeps the draft for a retry', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'the booth sheet went offline')],
    );

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not save: the booth sheet went offline');

    // Dismiss closes the alert; the unsaved entry stays in the draft.
    await user.click(within(alert).getByRole('button'));
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
    expect(screen.getByLabelText('Cookie — Cash')).toHaveValue('1');
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('a mutation result carrying a GraphQL error fails the batch', async () => {
    const user = userEvent.setup();
    // The resolved-with-error shape `errorPolicy: 'all'` produces: the panel
    // must treat it as a failure instead of reading missing `data`. The seam
    // must be active before the first render so every render takes the same
    // hook path.
    deskMutation.active = true;
    deskMutation.run = async () => ({
      data: undefined,
      // Apollo v4's resolved-with-error shape: the error carries the GraphQL
      // error list (CombinedGraphQLErrors has `message` plus `errors`), which
      // is what the panel now throws through for getErrorMessage/getErrorCode.
      error: { message: 'the allocation moved', errors: [{ message: 'the allocation moved' }] },
    });
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    expect(await screen.findByText('Could not save: the allocation moved')).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('a bare non-Error rejection still reports the plain failure message', async () => {
    const user = userEvent.setup();
    // A transport can reject with a bare value; the batch message must not
    // depend on the rejection being an Error instance. getErrorMessage
    // surfaces a bare string verbatim (every other non-Apollo shape falls
    // back to the plain failure message). Active before render, like the
    // resolved-error test above.
    deskMutation.active = true;
    deskMutation.run = async () => {
      throw 'the transport exploded';
    };
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    expect(await screen.findByText('Could not save: the transport exploded')).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('unmounting mid-batch still refreshes the parent once the committed sale lands', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(75), capturingCreateSaleMock()],
    );

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Cookie — Venmo'), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    // The first mutation is in flight when the panel unmounts.
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    // The committed Cash sale still refreshes the parent exactly once, and
    // the uncommitted Venmo entry never goes out.
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(capturedCreateInputs).toHaveLength(1);
  });

  test('unmounting after the last mutation lands refreshes the parent for the committed sale', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(75)],
    );

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('unmounting on a failed batch leaves the parent dataset alone', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'offline', 75)],
    );

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    // Nothing committed: the unmounted panel must not ask for a refresh.
    expect(onChanged).not.toHaveBeenCalled();
  });

  test('unmounting while the post-batch refresh is pending leaves no panel state behind', async () => {
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const onChanged = vi.fn(() => refreshGate);
    const { unmount } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock()],
      undefined,
      onChanged,
    );

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    // The batch committed and the refresh is in flight; unmount before it settles.
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    unmount();
    await act(async () => {
      releaseRefresh?.();
    });
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('a Save click while the panel is busy is swallowed without a second batch', async () => {
    const user = userEvent.setup();
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const onChanged = vi.fn(() => refreshGate);
    renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()], undefined, onChanged);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    // The batch is busy through its pending refresh; the Save button is shut.
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeDisabled();
    });

    // A click attempted while busy must not start a second batch. (The
    // disabled attribute already blocks delivery - React never routes
    // synthetic clicks to a disabled button - so handleSubmit's busy gate is
    // defense-in-depth for states the DOM cannot express.)
    fireEvent.click(screen.getByRole('button', { name: /^Save Tallied Sales$/ }));

    await act(async () => {
      releaseRefresh?.();
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Tallied Sales$/ })).toBeEnabled();
    });
    expect(capturedCreateInputs).toHaveLength(1);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('clicking the already-active mode toggle keeps the mode and the draft', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Cookie — Cash'), { target: { value: '2' } });

    // An exclusive toggle group reports a click on its selected button as a
    // null change; the panel must ignore it (no mode switch, no draft loss).
    await user.click(screen.getByRole('button', { name: /^Tallied Totals$/ }));
    expect(screen.getByLabelText('Cookie — Cash')).toHaveValue('2');
    expect(screen.getByRole('button', { name: /^Tallied Totals$/ })).toHaveAttribute('aria-pressed', 'true');
  });
});
