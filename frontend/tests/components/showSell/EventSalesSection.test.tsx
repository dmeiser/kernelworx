/**
 * Tests for EventSalesSection (Show & Sell, slice 5; PR 2 split payments).
 *
 * Covers the sales-desk header (heading, the Printable Sheets button only
 * when the callback is supplied, and the ABSENCE of any Record Sale
 * button), the SCHEDULED info notice and the FINALIZED/CANCELLED locked
 * warnings with the disabled desk, the sale rows (buyer with the Walk-up
 * fallback, the Rev N chip, the Voided chip, the payment summary from the
 * recorded `payments` legs - single methods render bare, split sales
 * render `Cash $20.00 + Venmo $25.00` - the Other details line collected
 * from the OTHER leg, product-line labels, and Correct/Void only on
 * ACTIVE sales of an open event), the ENDED and REOPENED open statuses,
 * the correction dialog (payment-leg prefill including a deactivated
 * snapshot method, the Split action, split-leg editing, the validation
 * gates - invalid quantities, the empty batch, unbalanced legs, blank
 * Other details, the blank correction reason - and the correct/void
 * mutation inputs with their `payments` arrays, versions, and the
 * idempotency key), the mutation-error alerts keeping the dialogs open,
 * and Cancel closing without writing.
 *
 * The quick-entry batch contract: the default Record Individual Sales
 * ledger (three blank rows, per-row single and split payments, the Split
 * and + Add Payment actions, the live balance caption, running totals and
 * method chips) and Record Tallied Totals (Products Sold + Payments
 * Collected, Fill remaining, the inline Other details, the live balance
 * bar), both saving first-class `payments` legs through ONE
 * CREATE_SHOW_AND_SELL_SALE per sale. The two-channel validation alerts
 * (impossible inputs live; missing-details and balance refusals only
 * after a Save click, cleared on any edit or mode switch), zero numeric
 * placeholders, per-entry idempotency keyed by the draft groupKey (two
 * identical rows in one batch get distinct keys and both commit; a later
 * identical batch mints fresh; an unchanged failed entry replays its
 * original key AND attempted version when the failure was ambiguous,
 * while a definitive backend rejection drops the attempt slot so the
 * retry mints a fresh key at the refetched version, and the batch cursor
 * never advances backwards after a replay), the "Could not save" wording,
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
  subtotalCents: 1000,
  ...overrides,
});

/** One recorded sale's payment leg; overrides replace individual fields. */
const makeSalePayment = (overrides: Partial<SaleRow['payments'][number]> = {}): SaleRow['payments'][number] => ({
  __typename: 'SalePaymentSnapshot',
  methodCode: 'CASH',
  displayName: 'Cash',
  otherDetails: null,
  amountCents: 1000,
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
  payments: [makeSalePayment()],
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

/** The Record Individual Sales ledger table, by its accessible name. */
const individualTable = (): HTMLElement => screen.getByRole('table', { name: 'Individual sales entry' });

/** The Nth ledger row's Split button (1-based), by its accessible name. */
const splitButtonForRow = (rowNumber: number): HTMLElement =>
  within(individualTable()).getAllByRole('button', { name: new RegExp(`^Split payment for row ${rowNumber}$`) })[0];

/** Fills a labeled or aria-labeled field inside a container. */
const fillField = (scope: HTMLElement, label: string, value: string): void => {
  fireEvent.change(within(scope).getByLabelText(label), { target: { value } });
};

/** Picks a payment option from a labeled select by its accessible name. */
const selectPaymentIn = async (
  user: ReturnType<typeof userEvent.setup>,
  scope: HTMLElement,
  selectName: RegExp | string,
  optionName: string,
): Promise<void> => {
  await user.click(within(scope).getByRole('combobox', { name: selectName }));
  const option = await screen.findByRole('option', { name: optionName });
  await user.click(option);
};

/** Dismisses a dialog's error alert. */
const dismissDialogAlert = async (user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement): Promise<void> => {
  const alert = within(dialog).getByRole('alert');
  await user.click(within(alert).getByRole('button'));
};

/** Clicks a dialog's submit button. */
const submitDialog = async (user: ReturnType<typeof userEvent.setup>, dialog: HTMLElement, label: string): Promise<void> => {
  await user.click(within(dialog).getByRole('button', { name: new RegExp(`^${label}$`) }));
};

/** Asserts the deleted Record Sale trigger is gone from the desk. */
const expectNoRecordSaleButton = (): void => {
  expect(screen.queryByRole('button', { name: /record sale/i })).toBeNull();
};

describe('EventSalesSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCorrectInput = undefined;
    capturedVoidInput = undefined;
    capturedCreateInputs = [];
  });

  test('shows the scheduled notice and disables the desk', async () => {
    renderSection({ event: makeEvent({ status: 'SCHEDULED', effectiveStatus: 'SCHEDULED' }) });

    expect(await screen.findByText('Sales entry opens once the Show & Sell starts.')).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Individual sales entry' })).not.toBeInTheDocument();
    expectNoRecordSaleButton();
    expect(screen.getByText('No sales recorded yet.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Sales Desk' })).toBeInTheDocument();
  });

  test('locks the desk for a finalized event', async () => {
    renderSection({
      event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
      sales: [makeSale()],
    });

    expect(await screen.findByText('Sales are locked because this Show & Sell is Finalized.')).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Individual sales entry' })).not.toBeInTheDocument();
    expectNoRecordSaleButton();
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
    expect(screen.queryByRole('button', { name: /^Save Individual Sales$/ })).not.toBeInTheDocument();
    expectNoRecordSaleButton();
  });

  test('opens the desk for ended and reopened events', async () => {
    renderSection({ event: makeEvent({ status: 'ENDED', effectiveStatus: 'ENDED' }) });
    expect(screen.getByRole('table', { name: 'Individual sales entry' })).toBeInTheDocument();
    expect(screen.queryByText(/Sales are locked/)).not.toBeInTheDocument();
    expectNoRecordSaleButton();
    cleanup();

    renderSection({ event: makeEvent({ status: 'REOPENED', effectiveStatus: 'REOPENED' }) });
    expect(screen.getByRole('table', { name: 'Individual sales entry' })).toBeInTheDocument();
    expect(screen.queryByText(/Sales are locked/)).not.toBeInTheDocument();
    expectNoRecordSaleButton();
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
          payments: [makeSalePayment({ methodCode: 'pm-venmo', displayName: 'Venmo', amountCents: 900 })],
          lineItems: [
            makeSaleLine({
              lineItemId: 'line-2',
              productId: 'prod-2',
              productNameSnapshot: 'Muffin',
              unitPriceCentsSnapshot: 300,
              immediateQty: 3,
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

    // The payment/time/total line and the product-line labels.
    expect(screen.getByText(/· Cash · \$10\.00/)).toBeInTheDocument();
    expect(screen.getByText(/· Venmo · \$9\.00/)).toBeInTheDocument();
    expect(screen.getByText(/· Cash · \$5\.00/)).toBeInTheDocument();
    expect(screen.getByText('Cookie × 2')).toBeInTheDocument();
    expect(screen.getByText('Muffin × 3')).toBeInTheDocument();
    expect(screen.getByText('Cookie × 1')).toBeInTheDocument();

    // Only the ACTIVE sales of an open event offer Correct/Void.
    expect(screen.getAllByRole('button', { name: /^Correct$/ })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: /^Void$/ })).toHaveLength(2);
  });

  test('renders a split sale payment summary from its legs', async () => {
    renderSection({
      sales: [
        makeSale({
          totalCents: 4500,
          payments: [
            makeSalePayment({ amountCents: 2000 }),
            makeSalePayment({ methodCode: 'pm-venmo', displayName: 'Venmo', amountCents: 2500 }),
          ],
          lineItems: [makeSaleLine({ immediateQty: 9, subtotalCents: 4500 })],
        }),
      ],
    });

    expect(screen.getByText(/· Cash \$20\.00 \+ Venmo \$25\.00 · \$45\.00/)).toBeInTheDocument();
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

  test('the correct dialog prefills from the sale and submits the payments correction variables', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ sales: [makeSale()] }, [correctSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    expect(screen.getByRole('heading', { name: 'Correct Sale' })).toBeInTheDocument();

    // The buyer fields, the sale's single payment leg, and the quantities are prefilled.
    expect(within(dialog).getByLabelText('Buyer Name')).toHaveValue('Ada Buyer');
    expect(within(dialog).getByLabelText('Buyer Phone (optional)')).toHaveValue('');
    expect(within(dialog).getByLabelText('Immediate Qty for Cookie')).toHaveValue('2');
    expect(within(dialog).getByRole('combobox', { name: /^payment method$/i })).toHaveTextContent('Cash');
    expect(within(dialog).getByRole('button', { name: /^Split$/ })).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Correction Reason')).toBeInTheDocument();

    fillField(dialog, 'Correction Reason', 'Wrong quantity');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(capturedCorrectInput).toBeDefined();
    });
    expect(capturedCorrectInput).toMatchObject({
      saleId: 'sale-1',
      showAndSellId: 'ss-1',
      payments: [{ paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null }],
      buyerName: 'Ada Buyer',
      buyerPhone: null,
      buyerEmail: null,
      lineItems: [{ productId: 'prod-1', immediateQty: 2 }],
      reason: 'Wrong quantity',
      expectedEventVersion: 3,
      expectedSaleVersion: 7,
      idempotencyKey: 'test-idempotency-key-1',
    });
    // The top-level shorthand is gone: a correction always travels as `payments`.
    expect((capturedCorrectInput as { paymentMethodCode?: unknown }).paymentMethodCode).toBeUndefined();
    expect((capturedCorrectInput as { otherDetails?: unknown }).otherDetails).toBeUndefined();

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('the correct dialog splits a sale into balanced payment legs', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ sales: [makeSale()] }, [correctSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');

    // Splitting turns the single leg into two; the amounts start blank.
    await user.click(within(dialog).getByRole('button', { name: /^Split$/ }));
    expect(within(dialog).getByRole('combobox', { name: 'Payment 1 Method' })).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Payment 1 Amount')).toHaveValue('');
    expect(within(dialog).getByLabelText('Payment 2 Amount')).toHaveValue('');

    fillField(dialog, 'Payment 1 Amount', '6.00');
    await selectPaymentIn(user, dialog, 'Payment 2 Method', 'Venmo');
    fillField(dialog, 'Payment 2 Amount', '4.00');
    fillField(dialog, 'Correction Reason', 'Buyer split the tender');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(capturedCorrectInput).toBeDefined();
    });
    expect(capturedCorrectInput).toMatchObject({
      saleId: 'sale-1',
      payments: [
        { paymentMethodCode: 'CASH', amountCents: 600, otherDetails: null },
        { paymentMethodCode: 'pm-venmo', amountCents: 400, otherDetails: null },
      ],
      reason: 'Buyer split the tender',
      expectedSaleVersion: 7,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('the correct dialog refuses unbalanced legs and a blank reason', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, []);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');

    // The blank reason is refused first.
    await submitDialog(user, dialog, 'Save Correction');
    await waitFor(() => {
      expect(screen.getByText('Correction Reason must not be blank.')).toBeInTheDocument();
    });
    await dismissDialogAlert(user, dialog);

    // Splitting and entering unbalanced legs is refused on Save.
    await user.click(within(dialog).getByRole('button', { name: /^Split$/ }));
    fillField(dialog, 'Payment 1 Amount', '6.00');
    await selectPaymentIn(user, dialog, 'Payment 2 Method', 'Venmo');
    fillField(dialog, 'Payment 2 Amount', '3.00');
    fillField(dialog, 'Correction Reason', 'Wrong quantity');
    await submitDialog(user, dialog, 'Save Correction');
    await waitFor(() => {
      expect(screen.getByText('payments ($9.00) must match the sale total ($10.00).')).toBeInTheDocument();
    });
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
            payments: [makeSalePayment({ methodCode: 'pm-oldpay', displayName: 'OldPay' })],
          }),
        ],
      },
      [correctSaleMock()],
    );

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');

    // The sale's deactivated method stays in the selector; selecting it
    // proves the correction can keep referencing it (and closes the menu).
    await selectPaymentIn(user, dialog, /^payment method$/i, 'OldPay');

    fillField(dialog, 'Correction Reason', 'Method was deactivated');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(capturedCorrectInput).toBeDefined();
    });
    expect(capturedCorrectInput).toMatchObject({
      saleId: 'sale-1',
      payments: [{ paymentMethodCode: 'pm-oldpay', amountCents: 1000, otherDetails: null }],
      reason: 'Method was deactivated',
      expectedSaleVersion: 7,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('the correct dialog refuses invalid quantities', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, []);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');

    fillField(dialog, 'Correction Reason', 'Typo in the qty');
    fillField(dialog, 'Immediate Qty for Cookie', 'abc');
    await submitDialog(user, dialog, 'Save Correction');
    await waitFor(() => {
      expect(screen.getByText('Quantities for Cookie must be whole numbers from 0 to 1,000,000.')).toBeInTheDocument();
    });
    expect(capturedCorrectInput).toBeUndefined();
  });

  test('a correct mutation error keeps the dialog open and refreshes the dataset', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { sales: [makeSale()] },
      [saleErrorMock(CORRECT_SHOW_AND_SELL_SALE, 'correction refused')],
    );

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Correction Reason', 'Wrong quantity');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(screen.getByText('correction refused')).toBeInTheDocument();
      expect(onChanged).toHaveBeenCalledTimes(1);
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

  test('Cancel closes the correct dialog without writing', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, [correctSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Correction Reason', 'Never saved');
    await user.click(within(dialog).getByRole('button', { name: /^Cancel$/ }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedCorrectInput).toBeUndefined();
  });

  test('blocks correcting a sale with products missing from the catalog, and shows otherDetails', async () => {
    const user = userEvent.setup();
    renderSection(
      {
        sales: [
          makeSale({
            paymentMethodSnapshot: {
              __typename: 'PaymentMethodSnapshot',
              methodCode: 'OTHER',
              displayName: 'Other',
              otherDetails: 'Split cash + check',
            },
            payments: [
              makeSalePayment({ methodCode: 'OTHER', displayName: 'Other', otherDetails: 'Split cash + check', amountCents: 300 }),
            ],
            lineItems: [
              makeSaleLine({
                lineItemId: 'line-missing',
                productId: 'prod-missing',
                productNameSnapshot: 'Archived Popcorn',
                immediateQty: 1,
                subtotalCents: 300,
              }),
            ],
            totalCents: 300,
          }),
        ],
      },
      [],
    );

    // The Other details line is collected from the OTHER payment leg.
    expect(screen.getByText('Split cash + check')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText(/Cannot correct this sale because these products are missing from the catalog: Archived Popcorn\./),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /^Save Correction$/ })).toBeDisabled();
  });

  test('the correct dialog refuses a quantity above the backend cap', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, []);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Immediate Qty for Cookie', '1000001');
    fillField(dialog, 'Correction Reason', 'Typo in the qty');
    await submitDialog(user, dialog, 'Save Correction');

    // The digits parse, but 1,000,001 exceeds the backend's MAX_SALE_QTY cap.
    await waitFor(() => {
      expect(
        screen.getByText('Quantities for Cookie must be whole numbers from 0 to 1,000,000.'),
      ).toBeInTheDocument();
    });
    expect(capturedCorrectInput).toBeUndefined();
  });

  test('the correct dialog refuses a correction with no positive quantity', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, []);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    // The Cookie draft was 2; zeroing it empties the batch (the Muffin draft
    // never had a line, so it already reads 0).
    fillField(dialog, 'Immediate Qty for Cookie', '0');
    fillField(dialog, 'Correction Reason', 'Wrong product entirely');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(
        screen.getByText('Enter a quantity of at least 1 for at least one product.'),
      ).toBeInTheDocument();
    });
    expect(capturedCorrectInput).toBeUndefined();
  });

  test('the correct dialog submits the edited buyer fields', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ sales: [makeSale()] }, [correctSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Buyer Name', 'Grace Buyer');
    fillField(dialog, 'Buyer Phone (optional)', '555-0100');
    fillField(dialog, 'Buyer Email (optional)', 'grace@example.com');
    fillField(dialog, 'Correction Reason', 'Wrong buyer recorded');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(capturedCorrectInput).toMatchObject({
        buyerName: 'Grace Buyer',
        buyerPhone: '555-0100',
        buyerEmail: 'grace@example.com',
      });
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('the correct dialog switches the single leg to Other and submits its details', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, [correctSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    await selectPaymentIn(user, dialog, /^payment method$/i, 'Other');
    fireEvent.change(within(dialog).getByLabelText('Other Payment Details'), {
      target: { value: 'gift card' },
    });
    fillField(dialog, 'Correction Reason', 'Wrong payment method recorded');
    await submitDialog(user, dialog, 'Save Correction');

    await waitFor(() => {
      expect(capturedCorrectInput).toMatchObject({
        payments: [{ paymentMethodCode: 'OTHER', amountCents: 1000, otherDetails: 'gift card' }],
      });
    });
  });

  test('the correct dialog edits a split leg\u2019s Other details and removes the leg', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, [correctSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: /^Split$/ }));

    fillField(dialog, 'Payment 1 Amount', '6.00');
    await selectPaymentIn(user, dialog, 'Payment 2 Method', 'Other');
    // The split leg on Other carries its own inline details field.
    fireEvent.change(within(dialog).getByLabelText('Payment 2 Other Details'), {
      target: { value: 'split card' },
    });

    // Removing the second leg collapses the correction back to the
    // single-leg layout; the surviving leg auto-covers the sale total.
    await user.click(within(dialog).getByRole('button', { name: 'Remove payment 2' }));
    expect(within(dialog).getByRole('combobox', { name: /^payment method$/i })).toBeInTheDocument();
    expect(within(dialog).queryByLabelText('Payment 2 Amount')).not.toBeInTheDocument();

    fillField(dialog, 'Correction Reason', 'The tender was really one payment');
    await submitDialog(user, dialog, 'Save Correction');
    await waitFor(() => {
      expect(capturedCorrectInput).toMatchObject({
        payments: [{ paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null }],
      });
    });
  });

  test('the correct dialog prefills a split sale\u2019s captured leg amounts', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      {
        sales: [
          makeSale({
            totalCents: 4500,
            payments: [
              makeSalePayment({ amountCents: 2000 }),
              makeSalePayment({ methodCode: 'pm-venmo', displayName: 'Venmo', amountCents: 2500 }),
            ],
            lineItems: [makeSaleLine({ immediateQty: 9, subtotalCents: 4500 })],
          }),
        ],
      },
      [correctSaleMock()],
    );

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    // A split sale's legs are prefilled with their captured amounts (a
    // single-leg sale's amount stays blank - it is hidden).
    expect(within(dialog).getByLabelText('Payment 1 Amount')).toHaveValue('20.00');
    expect(within(dialog).getByLabelText('Payment 2 Amount')).toHaveValue('25.00');

    fillField(dialog, 'Correction Reason', 'Split confirmed against the sheet');
    await submitDialog(user, dialog, 'Save Correction');
    await waitFor(() => {
      expect(capturedCorrectInput).toMatchObject({
        payments: [
          { paymentMethodCode: 'CASH', amountCents: 2000, otherDetails: null },
          { paymentMethodCode: 'pm-venmo', amountCents: 2500, otherDetails: null },
        ],
        lineItems: [{ productId: 'prod-1', immediateQty: 9 }],
      });
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('an unchanged correction submitted twice reuses its idempotency key', async () => {
    const user = userEvent.setup();
    renderSection(
      { sales: [makeSale()] },
      [saleErrorMock(CORRECT_SHOW_AND_SELL_SALE, 'correction refused'), correctSaleMock()],
    );

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Correction Reason', 'Wrong quantity');
    await submitDialog(user, dialog, 'Save Correction');
    await waitFor(() => {
      expect(screen.getByText('correction refused')).toBeInTheDocument();
    });
    expect(idempotencyKeyState.count).toBe(1);

    // The identical second submit replays the SAME key - the dialog's ref
    // matches the payload fingerprint, so no second key is minted. The dialog
    // closing proves the second submit ran to completion; onChanged is not a
    // clean signal here because the failed first submit already fired it once
    // through the mutation's onError handler.
    await submitDialog(user, dialog, 'Save Correction');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(idempotencyKeyState.count).toBe(1);
    expect(capturedCorrectInput).toMatchObject({ idempotencyKey: 'test-idempotency-key-1' });
  });

  test('Cancel closes the void dialog without writing', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, [voidSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Void$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Void Reason', 'Never voided after all');
    await user.click(within(dialog).getByRole('button', { name: /^Cancel$/ }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(capturedVoidInput).toBeUndefined();
  });

  test('Escape cannot close the void dialog while its write is in flight', async () => {
    const user = userEvent.setup();
    renderSection({ sales: [makeSale()] }, [saleErrorMock(VOID_SHOW_AND_SELL_SALE, 'void refused', 600)]);

    await user.click(screen.getByRole('button', { name: /^Void$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Void Reason', 'Wrong tender');
    fireEvent.click(within(dialog).getByRole('button', { name: /^Void Sale$/ }));
    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: /^Cancel$/ })).toBeDisabled();
    });

    // The write is still in flight: the dialog's close guard must refuse the
    // Escape dismissal instead of closing mid-write.
    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(within(dialog).getByRole('heading', { name: 'Void Sale' })).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('void refused')).toBeInTheDocument();
    });
    expect(within(dialog).getByRole('heading', { name: 'Void Sale' })).toBeInTheDocument();
  });

  test('Escape cannot close the correct dialog while its write is in flight', async () => {
    const user = userEvent.setup();
    renderSection(
      { sales: [makeSale()] },
      [saleErrorMock(CORRECT_SHOW_AND_SELL_SALE, 'correction refused', 600)],
    );

    await user.click(screen.getByRole('button', { name: /^Correct$/ }));
    const dialog = await screen.findByRole('dialog');
    fillField(dialog, 'Correction Reason', 'Wrong quantity');
    fireEvent.click(within(dialog).getByRole('button', { name: /^Save Correction$/ }));
    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: /^Cancel$/ })).toBeDisabled();
    });

    // The write is still in flight: the dialog's close guard must refuse the
    // Escape dismissal instead of closing mid-write.
    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(within(dialog).getByRole('heading', { name: 'Correct Sale' })).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('correction refused')).toBeInTheDocument();
    });
    expect(within(dialog).getByRole('heading', { name: 'Correct Sale' })).toBeInTheDocument();
  });
});

/**
 * The Sales Desk quick-entry panel (SalesDeskBatchPanel): the default
 * Record Individual Sales ledger (three blank rows, single-payment rows,
 * Split into first-class legs, + Add Payment with the remaining-cents
 * pre-fill, the live balance caption, running totals, and method chips),
 * Record Tallied Totals (Products Sold + Payments Collected, Fill
 * remaining, the inline Other details, the live balance bar), the
 * mid-batch failure contract (saved entries clear, the rest stay and
 * retry alone; an ambiguous failure replays the failed entry's key and
 * attempted version while a definitive backend rejection drops the attempt
 * slot for a fresh key at the refetched version, and the batch cursor never
 * advances backwards after a replay), the aggregate allocation
 * pre-validation, the per-entry idempotency contract (distinct keys per
 * draft group, fresh keys per later batch), the two-channel validation
 * alerts (impossible inputs live; missing-details and balance refusals
 * only after a Save click, cleared on any edit or mode switch), zero
 * numeric placeholders, the status gates that hide the panel, the
 * dismissible batch-error alert, bare non-Error rejection handling, the
 * per-event panel key, the busy-gated Save click and the null mode-toggle
 * click, and the unmount-mid-batch refresh contract.
 */
describe('EventSalesSection quick entry', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('individual mode is the default with three blank rows and no numeric placeholders', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // The Record Individual Sales ledger is the default mode.
    const table = individualTable();
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['#', 'Cookie $5.00', 'Muffin $3.00', 'Payment', 'Total', '']);
    expect(screen.getByRole('button', { name: /^Record Individual Sales$/ })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: /^Record Tallied Totals$/ })).toHaveAttribute('aria-pressed', 'false');

    // Three blank rows to start, each with one Split action; nothing is seeded with a zero.
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    expect(screen.getByLabelText('Row 3 Muffin')).toBeInTheDocument();
    expect(screen.queryByLabelText('Row 4 Cookie')).not.toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /^Split payment for row/ })).toHaveLength(3);
    expect(screen.queryAllByPlaceholderText('0')).toHaveLength(0);

    // Switching to the tallied mode keeps the zero-placeholder contract.
    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    expect(screen.queryAllByPlaceholderText('0')).toHaveLength(0);
  });

  test('records single-payment rows with the exact payments variables and live chips', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [
      capturingCreateSaleMock(),
      capturingCreateSaleMock(),
    ]);

    // Row 1 pays $10 Cash for 2 Cookies; row 2 pays $3 Venmo for 1 Muffin.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Row 2 Muffin'), { target: { value: '1' } });
    await selectPaymentIn(user, individualTable(), 'Row 2 Payment Method', 'Venmo');

    // Live row total, per-method chips, and the Running Totals footer.
    expect(screen.getByText('Cash: $10.00')).toBeInTheDocument();
    expect(screen.getByText('Venmo: $3.00')).toBeInTheDocument();
    expect(screen.getByText('Grand Total: $13.00')).toBeInTheDocument();
    const footer = within(individualTable()).getByText('Running Totals').closest('tr') as HTMLElement;
    expect(within(footer).getByText('2')).toBeInTheDocument();
    expect(within(footer).getByText('1')).toBeInTheDocument();
    expect(within(footer).getByText('$13.00')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    // One sale per non-empty row, each carrying its `payments` legs, v then v+1.
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-1',
      payments: [{ paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null }],
      lineItems: [{ productId: 'prod-1', immediateQty: 2 }],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      payments: [{ paymentMethodCode: 'pm-venmo', amountCents: 300, otherDetails: null }],
      lineItems: [{ productId: 'prod-2', immediateQty: 1 }],
      expectedEventVersion: 4,
      idempotencyKey: 'test-idempotency-key-2',
    });
    // The top-level shorthand is never sent.
    expect((capturedCreateInputs[0] as { paymentMethodCode?: unknown }).paymentMethodCode).toBeUndefined();
    expect((capturedCreateInputs[0] as { otherDetails?: unknown }).otherDetails).toBeUndefined();
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // The rows reset to three fresh blanks.
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    expect(screen.queryByLabelText('Row 3 Muffin')).toBeInTheDocument();
  });

  test('splits a ledger row into balanced payment legs and saves both', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    // 9 Cookies at $5.00 = $45.00: the row total cell and the Running
    // Totals footer both read $45.00 while this is the only populated row.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '9' } });
    expect(screen.getAllByText('$45.00')).toHaveLength(2);

    // Split appends a second leg on the next unused option (Check) with blank amounts.
    await user.click(splitButtonForRow(1));
    expect(screen.getByLabelText('Row 1 Payment 1 Amount')).toHaveValue('');
    expect(screen.getByLabelText('Row 1 Payment 2 Amount')).toHaveValue('');
    expect(screen.getByRole('combobox', { name: 'Row 1 Payment 2 Method' })).toBeInTheDocument();

    // $20 Cash + $25 Venmo balances the row; the caption tracks the balance live.
    fireEvent.change(screen.getByLabelText('Row 1 Payment 1 Amount'), { target: { value: '20.00' } });
    expect(screen.getByText('$25.00 left')).toBeInTheDocument();
    await selectPaymentIn(user, individualTable(), 'Row 1 Payment 2 Method', 'Venmo');
    fireEvent.change(screen.getByLabelText('Row 1 Payment 2 Amount'), { target: { value: '25' } });
    expect(screen.getByText('Balanced')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-1',
      payments: [
        { paymentMethodCode: 'CASH', amountCents: 2000, otherDetails: null },
        { paymentMethodCode: 'pm-venmo', amountCents: 2500, otherDetails: null },
      ],
      lineItems: [{ productId: 'prod-1', immediateQty: 9 }],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('refuses an unbalanced split row only after Save, and clears on edit', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '9' } });
    await user.click(splitButtonForRow(1));
    fireEvent.change(screen.getByLabelText('Row 1 Payment 1 Amount'), { target: { value: '20.00' } });

    // The balance refusal is a submit-time refusal: nothing renders before Save.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(
        screen.getByText('Row 1: payments ($20.00) must match the row total ($45.00).'),
      ).toBeInTheDocument();
    });
    expect(capturedCreateInputs).toHaveLength(0);

    // Fixing the second leg clears the refusal immediately - no latched alert.
    fireEvent.change(screen.getByLabelText('Row 1 Payment 2 Amount'), { target: { value: '25.00' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      payments: [
        { paymentMethodCode: 'CASH', amountCents: 2000, otherDetails: null },
        { paymentMethodCode: 'CHECK', amountCents: 2500, otherDetails: null },
      ],
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('an Other row demands its details only after Save, then submits them', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    // Row 1 pays with Other: its own details field appears under the selector.
    await selectPaymentIn(user, individualTable(), 'Row 1 Payment Method', 'Other');
    expect(screen.getByLabelText('Row 1 Other Details')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });

    // The blank-details refusal is a submit-time refusal: nothing renders before Save.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(screen.getByText('Row 1: Other Payment Details must be non-blank text.')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText('Row 1 Other Details'), { target: { value: 'split tender' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      payments: [{ paymentMethodCode: 'OTHER', amountCents: 500, otherDetails: 'split tender' }],
      lineItems: [{ productId: 'prod-1', immediateQty: 1 }],
      expectedEventVersion: 3,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('+ Add Payment appends the next unused method pre-filled with the remaining cents', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // 9 Cookies = $45.00; split into CASH + CHECK, then pay $20 with the first leg.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '9' } });
    await user.click(splitButtonForRow(1));
    fireEvent.change(screen.getByLabelText('Row 1 Payment 1 Amount'), { target: { value: '20.00' } });
    expect(screen.getByText('$25.00 left')).toBeInTheDocument();

    // + Add Payment appends the next unused option (Venmo) pre-filled with $25.00.
    await user.click(within(individualTable()).getByRole('button', { name: /^Add payment for row 1$/ }));
    expect(screen.getByLabelText('Row 1 Payment 3 Amount')).toHaveValue('25.00');
    expect(screen.getByRole('combobox', { name: 'Row 1 Payment 3 Method' })).toHaveTextContent('Venmo');
    expect(screen.getByText('Balanced')).toBeInTheDocument();
  });

  test('removing a split leg collapses the row back to single-leg mode', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(splitButtonForRow(1));
    expect(screen.getByRole('button', { name: 'Remove payment 2 for row 1' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Remove payment 2 for row 1' }));
    expect(screen.queryByRole('combobox', { name: 'Row 1 Payment 1 Method' })).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Row 1 Payment Method' })).toBeInTheDocument();
    expect(splitButtonForRow(1)).toBeEnabled();
  });

  test('flags a duplicate payment method on one row immediately', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '9' } });
    await user.click(splitButtonForRow(1));
    // The second leg defaults to Check; switching it back to Cash sets up the
    // duplicate. Both legs must carry amounts: a blank sibling leg is inert
    // and never flagged (the checked-legs filter drops legs with no money).
    await selectPaymentIn(user, individualTable(), 'Row 1 Payment 2 Method', 'Cash');
    fireEvent.change(screen.getByLabelText('Row 1 Payment 1 Amount'), { target: { value: '20.00' } });
    fireEvent.change(screen.getByLabelText('Row 1 Payment 2 Amount'), { target: { value: '25.00' } });

    expect(screen.getByText('Row 1: choose each payment method at most once.')).toBeInTheDocument();
  });

  test('flags invalid split dollar text immediately with the row number', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(splitButtonForRow(1));
    fireEvent.change(screen.getByLabelText('Row 1 Payment 2 Amount'), { target: { value: '-5' } });

    // With 2+ legs the dollar text is parsed live; junk is refused immediately.
    expect(screen.getByText('Row 1: enter a valid dollar amount.')).toBeInTheDocument();
  });

  test('the row payment selector offers the built-ins and active customs only', async () => {
    const user = userEvent.setup();
    renderSection({}, []);

    await user.click(screen.getByRole('combobox', { name: 'Row 1 Payment Method' }));

    expect(await screen.findByRole('option', { name: 'Cash' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Check' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Other' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Venmo' })).toBeInTheDocument();
    // The inactive custom method is not selectable.
    expect(screen.queryByRole('option', { name: 'OldPay' })).not.toBeInTheDocument();
  });

  test('adding and removing ledger rows renumbers the ledger and emptying it refuses the empty batch', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    expect(screen.getByRole('button', { name: 'Remove row 3' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^\+ Add Row$/ }));
    expect(screen.getByLabelText('Row 4 Cookie')).toBeInTheDocument();

    // Removing the first row shifts every later row up one index.
    await user.click(screen.getByRole('button', { name: 'Remove row 1' }));
    expect(screen.queryByRole('button', { name: 'Remove row 4' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove row 3' })).toBeInTheDocument();

    // Removing the rest empties the ledger; Save then shows the empty-batch hint.
    await user.click(screen.getByRole('button', { name: 'Remove row 1' }));
    await user.click(screen.getByRole('button', { name: 'Remove row 1' }));
    await user.click(screen.getByRole('button', { name: 'Remove row 1' }));
    expect(screen.queryByLabelText('Row 1 Cookie')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    expect(
      await screen.findByText('Enter a quantity of at least 1 for at least one product.'),
    ).toBeInTheDocument();

    // Adding a row back is an edit: the hint clears with it.
    await user.click(screen.getByRole('button', { name: /^\+ Add Row$/ }));
    expect(screen.getByLabelText('Row 1 Cookie')).toBeInTheDocument();
    expect(
      screen.queryByText('Enter a quantity of at least 1 for at least one product.'),
    ).not.toBeInTheDocument();
  });

  test('a split row with an invalid leg amount never shows the Balanced caption', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // 9 Cookies = $45.00: Leg 1 covers it, but Leg 2 holds junk text.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '9' } });
    await user.click(splitButtonForRow(1));
    fireEvent.change(screen.getByLabelText('Row 1 Payment 1 Amount'), { target: { value: '45.00' } });
    fireEvent.change(screen.getByLabelText('Row 1 Payment 2 Amount'), { target: { value: 'abc' } });

    // The live invalid-dollar refusal renders, and the balance caption stays
    // suppressed - "Balanced" beside the warning would contradict it (the
    // refused leg contributes nothing to the leg sum, so the balance is
    // meaningless while any leg's text is invalid).
    expect(screen.getByText('Row 1: enter a valid dollar amount.')).toBeInTheDocument();
    expect(screen.queryByText('Balanced')).not.toBeInTheDocument();
    expect(within(individualTable()).queryByText(/\$45\.00 left|Balanced/)).not.toBeInTheDocument();
  });

  test('a split leg on Other carries its own details field in the ledger row', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(splitButtonForRow(1));
    await selectPaymentIn(user, individualTable(), 'Row 1 Payment 2 Method', 'Other');

    const details = screen.getByLabelText('Row 1 Payment 2 Other Details');
    fireEvent.change(details, { target: { value: 'split tender' } });
    expect(details).toHaveValue('split tender');
  });

  test('an over-paid split row shows the over caption', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // $45.00 of Cookies, but Leg 1 alone enters $50.00.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '9' } });
    await user.click(splitButtonForRow(1));
    fireEvent.change(screen.getByLabelText('Row 1 Payment 1 Amount'), { target: { value: '50.00' } });

    expect(screen.getByText('$5.00 over')).toBeInTheDocument();
  });

  test('a split row without any quantity shows no balance caption', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // Splitting an empty row leaves both legs blank: the balance is neither
    // positive nor negative, and there is no row total to balance against,
    // so no caption renders at all.
    await user.click(splitButtonForRow(1));
    expect(within(individualTable()).queryByText(/Balanced|left|over/)).not.toBeInTheDocument();
  });
});

/** The quick-entry panel's Record Tallied Totals mode: the Products Sold grid,
 * the Payments Collected grid with Fill remaining and the inline Other
 * details, the live balance bar, the live and submit-time refusals, the
 * em-dash Left column on finalized-event reopens, and the ONE atomic
 * CreateShowAndSellSale carrying both `lineItems` and `payments`. */
describe('EventSalesSection quick entry — tallied totals', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('collects products and payments, balances, and saves ONE atomic sale', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));

    // The Products Sold grid: every product, its price, the open left, the qty cell.
    const products = screen.getByRole('table', { name: 'Tallied products sold' });
    expect(
      within(products)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['Product', 'Price', 'Left', 'Qty Sold', 'Line Total']);
    expect(screen.getByLabelText('Qty sold for Cookie')).toHaveValue('');
    expect(screen.getByLabelText('Qty sold for Muffin')).toBeInTheDocument();
    expect(within(products).getByText('10')).toBeInTheDocument();

    // The Payments Collected grid: one row per payment option, Other last.
    const payments = screen.getByRole('table', { name: 'Tallied payments collected' });
    expect(
      within(payments)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['Payment Method', 'Amount ($)', '']);
    expect(screen.getByLabelText('Amount for Cash')).toHaveValue('');
    expect(screen.getByLabelText('Amount for Venmo')).toHaveValue('');
    expect(screen.getByLabelText('Amount for Other')).toHaveValue('');

    // The balance bar tracks sales vs payments live.
    expect(screen.getByText('Sales Total: $0.00')).toBeInTheDocument();
    expect(screen.getByText('Payments Total: $0.00')).toBeInTheDocument();

    // 5 Cookies = $25.00; the chip tracks the shortfall, then balances.
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '5' } });
    expect(screen.getByText('Sales Total: $25.00')).toBeInTheDocument();
    expect(screen.getByText('Remaining: $25.00')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '10' } });
    expect(screen.getByText('Payments Total: $10.00')).toBeInTheDocument();
    expect(screen.getByText('Remaining: $15.00')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Amount for Venmo'), { target: { value: '15' } });
    expect(screen.getByText('Payments Total: $25.00')).toBeInTheDocument();
    expect(screen.getByText('Balanced')).toBeInTheDocument();

    // ONE atomic sale: both grids submit together through one mutation.
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-1',
      payments: [
        { paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null },
        { paymentMethodCode: 'pm-venmo', amountCents: 1500, otherDetails: null },
      ],
      lineItems: [{ productId: 'prod-1', immediateQty: 5 }],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // The draft resets after the save.
    expect(screen.getByLabelText('Qty sold for Cookie')).toHaveValue('');
    expect(screen.getByLabelText('Amount for Cash')).toHaveValue('');
  });

  test('Fill remaining jumps the payments to the balance', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '9' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '10' } });
    expect(screen.getByText('Remaining: $35.00')).toBeInTheDocument();

    // Fill remaining pre-fills the option's cell with what the tally still owes.
    await user.click(screen.getByRole('button', { name: 'Fill remaining for Venmo' }));
    expect(screen.getByLabelText('Amount for Venmo')).toHaveValue('35.00');
    expect(screen.getByText('Balanced')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      payments: [
        { paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null },
        { paymentMethodCode: 'pm-venmo', amountCents: 3500, otherDetails: null },
      ],
      lineItems: [{ productId: 'prod-1', immediateQty: 9 }],
      expectedEventVersion: 3,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('the Other payment row carries its own details field once Other has money', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });

    // No details field until the Other row actually carries money. The
    // MUI `required` asterisk renders INSIDE the label ("Other Payment
    // Details *"), so the queries match the label's prefix, not its
    // exact text.
    expect(screen.queryByLabelText(/^Other Payment Details/)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Amount for Other'), { target: { value: '5' } });
    expect(screen.getByLabelText(/^Other Payment Details/)).toBeInTheDocument();

    // The blank-details refusal is a submit-time refusal: nothing renders before Save.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(screen.getByText('Other Payment Details must be non-blank text.')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/^Other Payment Details/), { target: { value: 'gift card' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      payments: [{ paymentMethodCode: 'OTHER', amountCents: 500, otherDetails: 'gift card' }],
      lineItems: [{ productId: 'prod-1', immediateQty: 1 }],
      expectedEventVersion: 3,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('an unbalanced tallied batch refuses only after Save, and over-paying flips the chip', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '9' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '20' } });

    // The chip and bar track the shortfall live; no alert before Save.
    expect(screen.getByText('Remaining: $25.00')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(screen.getByText('Payments ($20.00) must equal Sales Total ($45.00).')).toBeInTheDocument();
    });
    expect(capturedCreateInputs).toHaveLength(0);

    // Over-paying flips the chip live and still refuses on Save.
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '50' } });
    expect(screen.getByText('Over by: $5.00')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(screen.getByText('Payments ($50.00) must equal Sales Total ($45.00).')).toBeInTheDocument();
    });

    // Balancing clears everything and the single save lands.
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '45' } });
    expect(screen.getByText('Balanced')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      payments: [{ paymentMethodCode: 'CASH', amountCents: 4500, otherDetails: null }],
      lineItems: [{ productId: 'prod-1', immediateQty: 9 }],
      expectedEventVersion: 3,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('invalid tallied inputs refuse immediately, naming the product or method', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));

    await act(async () => {
      fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: 'abc' } });
    });
    expect(
      screen.getByText('Quantity for Cookie must be a whole number from 0 to 1,000,000.'),
    ).toBeInTheDocument();

    // One alert renders at a time and the quantity refusal comes first, so
    // the product cell must be valid before the dollar refusal can surface;
    // the invalid dollar text then names the method (the exact wording
    // `salesDeskMath.ts` generates).
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '12.345' } });
    expect(screen.getByText('Enter a valid dollar amount for Cash.')).toBeInTheDocument();
  });

  test('over-allocation refuses live and blocks Save', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: [makeAllocation({ allocatedQty: 3, remainingQty: 3 })] }, []);

    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '4' } });

    expect(
      screen.getByText('Cookie: entered 4 units but only 3 remain in the open allocation.'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    expect(capturedCreateInputs).toHaveLength(0);
  });

  test('a finalized-event reopen shows the em-dash Left column and skips the allocation gate', async () => {
    const user = userEvent.setup();
    renderSection(
      {
        event: makeEvent({ status: 'REOPENED', effectiveStatus: 'REOPENED', latestFinalizationId: 'fin-1' }),
        allocations: [makeAllocation({ status: 'OPEN', remainingQty: 0 })],
      },
      [],
    );

    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));

    // Post-finalization, the Left column reads '—' for every product.
    expect(screen.getAllByText('—')).toHaveLength(2);

    // And a quantity beyond the stale allocation still plans cleanly (no refusal).
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '9' } });
    expect(screen.queryByText(/remain in the open allocation/)).not.toBeInTheDocument();
  });

  test('the quick-entry panel hides for scheduled, finalized, and cancelled events', () => {
    renderSection({ event: makeEvent({ status: 'SCHEDULED', effectiveStatus: 'SCHEDULED' }) });
    expect(screen.queryByRole('table', { name: 'Individual sales entry' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Save Tallied Totals$/ })).not.toBeInTheDocument();
    cleanup();

    renderSection({
      event: makeEvent({ status: 'FINALIZED', effectiveStatus: 'FINALIZED' }),
      sales: [makeSale()],
    });
    expect(screen.queryByRole('table', { name: 'Individual sales entry' })).not.toBeInTheDocument();
    cleanup();

    renderSection({ event: makeEvent({ status: 'CANCELLED', effectiveStatus: 'CANCELLED' }) });
    expect(screen.queryByRole('table', { name: 'Individual sales entry' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Save Individual Sales$/ })).not.toBeInTheDocument();
    cleanup();

    // An open (ENDED) event shows the panel; an empty catalog hides it too.
    renderSection({ event: makeEvent({ status: 'ENDED', effectiveStatus: 'ENDED' }) });
    expect(screen.getByRole('table', { name: 'Individual sales entry' })).toBeInTheDocument();
    cleanup();

    renderSection({ catalogProducts: [] });
    expect(screen.queryByRole('table', { name: 'Individual sales entry' })).not.toBeInTheDocument();
  });

  test('a clean batch resets only the submitted mode draft, and the other mode draft survives the commit', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [
      capturingCreateSaleMock(),
      capturingCreateSaleMock(),
    ]);

    // A half-entered ledger row and a half-entered tallied draft.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '2' } });
    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '5' } });

    // Committing Tallied Totals resets ONLY the tallied draft...
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByLabelText('Qty sold for Cookie')).toHaveValue('');
    expect(screen.getByLabelText('Amount for Cash')).toHaveValue('');

    // ...and the in-progress Individual row survives the tallied commit.
    await user.click(screen.getByRole('button', { name: /^Record Individual Sales$/ }));
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('2');

    // Half-enter the tallied draft again, then commit the individual batch.
    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '5' } });
    await user.click(screen.getByRole('button', { name: /^Record Individual Sales$/ }));
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(2);
    });

    // The ledger reset; the tallied draft survived the individual commit.
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    expect(screen.getByLabelText('Qty sold for Cookie')).toHaveValue('1');
    expect(screen.getByLabelText('Amount for Cash')).toHaveValue('5');
  });

  test('the balance bar withholds the green Balanced chip while a live refusal is showing', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    // $45 of Cookies balanced by $45 Cash - but the Venmo cell holds junk
    // text, so the batch carries a live refusal the green chip must not contradict.
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '9' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '45' } });
    fireEvent.change(screen.getByLabelText('Amount for Venmo'), { target: { value: 'abc' } });

    expect(screen.getByText('Enter a valid dollar amount for Venmo.')).toBeInTheDocument();
    expect(screen.queryByText('Balanced')).not.toBeInTheDocument();
  });
});

/** The structured GraphQL-error result the controlled mutation seam hands
 * back: `errorPolicy: 'all'`-shaped, so the panel's commit path sees
 * `result.error` and classifies it through `isDefinitivePreCommitRejection`. */
const structuredRejection = (errorCode: string, message: string): { data?: undefined; error: { message: string; errors: { message: string; extensions: { errorCode: string } }[] } } => ({
  data: undefined,
  error: { message, errors: [{ message, extensions: { errorCode } }] },
});

/** The per-entry idempotency, retry, failure-wording, busy-gate, panel-key,
 * and unmount contracts of the quick-entry panel: distinct keys per draft
 * group in one batch, fresh keys per later batch, an unchanged failed entry
 * replaying its frozen (key, attempted version) while a definitive backend
 * rejection drops the attempt slot for a fresh key at the refetched version,
 * the batch cursor never advancing backwards after an ambiguous replay, the
 * partial-failure wording that never claims nothing saved, the two
 * validation channels with no latched alert, the busy gate across the panel
 * and the section's write buttons, the per-event panel key, and the
 * unmount-mid-batch refresh contract. */
describe('EventSalesSection quick entry — idempotency, retry, and lifecycle', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('two identical ledger rows get distinct idempotency keys and both commit', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [
      capturingCreateSaleMock(),
      capturingCreateSaleMock(),
    ]);

    // Two rows, same product, same quantity, same method: two logical writes.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Row 2 Cookie'), { target: { value: '2' } });

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
      payments: [{ paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null }],
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 4,
      idempotencyKey: 'test-idempotency-key-2',
    });
    expect(capturedCreateInputs[0].idempotencyKey).not.toBe(capturedCreateInputs[1].idempotencyKey);
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // Both rows cleared: the ledger is three fresh blanks again.
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    expect(screen.getByLabelText('Row 3 Cookie')).toBeInTheDocument();
  });

  test('a second identical batch on the same mounted page mints a fresh idempotency key', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, [
      capturingCreateSaleMock(),
      capturingCreateSaleMock(),
    ]);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    // The successful batch resets the draft; the next identical entry is a
    // new logical write and must not replay the first batch's key. The reset
    // settles after the request was captured, so wait for the cleared row.
    await waitFor(() => {
      expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    });

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1].idempotencyKey).toBe('test-idempotency-key-2');
    expect(capturedCreateInputs[0].idempotencyKey).toBe('test-idempotency-key-1');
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

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Row 2 Cookie'), { target: { value: '2' } });
    await selectPaymentIn(user, individualTable(), 'Row 2 Payment Method', 'Venmo');

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    // The first sale saved; the second failed. The wording names both facts.
    expect(
      await screen.findByText(
        'Saved 1 of 2 sales. The remaining 1 stay in the form — fix or save again to retry: version conflict',
      ),
    ).toBeInTheDocument();
    expect(capturedCreateInputs).toHaveLength(1);

    // The saved row cleared; the failed row stayed (and renumbered to Row 1).
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('2');
    expect(screen.getByRole('combobox', { name: 'Row 1 Payment Method' })).toHaveTextContent('Venmo');
    expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeEnabled();
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });

    // Saving again retries ONLY the remainder; the saved sale is not repeated.
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      payments: [{ paymentMethodCode: 'pm-venmo', amountCents: 1000, otherDetails: null }],
      lineItems: [{ productId: 'prod-1', immediateQty: 2 }],
      expectedEventVersion: 4,
      idempotencyKey: 'test-idempotency-key-2',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
  });

  test('an unchanged failed entry retries with its original key and attempted version', async () => {
    const user = userEvent.setup();
    renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [
        capturingCreateSaleMock(),
        failingCapturingCreateSaleMock('ambiguous timeout'),
        capturingCreateSaleMock(),
      ],
    );

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Row 2 Cookie'), { target: { value: '2' } });
    await selectPaymentIn(user, individualTable(), 'Row 2 Payment Method', 'Venmo');

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(
        screen.getByText(
          'Saved 1 of 2 sales. The remaining 1 stay in the form — fix or save again to retry: ambiguous timeout',
        ),
      ).toBeInTheDocument();
    });
    expect(capturedCreateInputs).toHaveLength(2);

    // The unchanged retry replays the failed entry's exact (key, version).
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      expectedEventVersion: capturedCreateInputs[1].expectedEventVersion,
      idempotencyKey: capturedCreateInputs[1].idempotencyKey,
    });
    expect(capturedCreateInputs[2].idempotencyKey).toBe('test-idempotency-key-2');
    // The replayed entry's commit resolves after the request was captured
    // (the capture pushes synchronously in the click handler; the mock's
    // result settles later), so the cleared form must be waited for.
    await waitFor(() => {
      expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    });
  });

  test('a definitive backend CONFLICT clears the attempt slot so the retry mints a fresh key at the refetched version', async () => {
    const user = userEvent.setup();
    deskMutation.active = true;
    let calls = 0;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      calls += 1;
      if (calls === 1) {
        return structuredRejection('CONFLICT', 'Show & Sell event version changed; re-read and retry');
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };

    const base = renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    await waitFor(() => {
      expect(
        screen.getByText('Could not save: Show & Sell event version changed; re-read and retry'),
      ).toBeInTheDocument();
    });
    // The panel is idle again and the draft survives.
    expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeEnabled();
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('1');

    // The event version lands from the parent's refresh; the retry must mint
    // a fresh key and target the refetched version.
    base.rerender(sectionElement(makeEvent({ version: 5 }), { allocations: OPEN_ALLOCATIONS }, base.onChanged));
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    // The CONFLICT attempt is already in the capture list (the controlled
    // seam pushes every call), so the retry's fresh-key input is the SECOND
    // captured one.
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 5,
      idempotencyKey: 'test-idempotency-key-2',
    });
    await waitFor(() => {
      expect(base.onChanged).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
  });

  test('an ambiguous INTERNAL_ERROR preserves the frozen (key, version) for an exact replay', async () => {
    const user = userEvent.setup();
    deskMutation.active = true;
    let calls = 0;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      calls += 1;
      if (calls === 1) {
        return { data: undefined, error: new Error('internal failure') };
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };

    const base = renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    await waitFor(() => {
      expect(screen.getByText('Could not save: internal failure')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeEnabled();

    // The unchanged retry replays the exact frozen pair - no new key, and the
    // attempted version (not the refetched one) because the event never moved.
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(base.onChanged).toHaveBeenCalledTimes(2);
    });
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
  });

  test('a DATABASE_ERROR (DynamoDB HTTP 500) is ambiguous: the unchanged retry replays the frozen pair', async () => {
    const user = userEvent.setup();
    deskMutation.active = true;
    let calls = 0;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      calls += 1;
      if (calls === 1) {
        return structuredRejection('DATABASE_ERROR', 'DynamoDB internal error');
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };

    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    await waitFor(() => {
      expect(screen.getByText('Could not save: DynamoDB internal error')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
  });

  test('after an ambiguous replay, the next batch entry advances from the refreshed version, not the replayed one', async () => {
    const user = userEvent.setup();
    deskMutation.active = true;
    let calls = 0;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      calls += 1;
      if (calls === 1) {
        throw new Error('network timeout');
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };

    const base = renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Row 2 Cookie'), { target: { value: '1' } });
    await selectPaymentIn(user, individualTable(), 'Row 2 Payment Method', 'Check');

    // The first entry's mutation fails ambiguously; the batch stops there.
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: network timeout')).toBeInTheDocument();
    });
    expect(capturedCreateInputs).toHaveLength(1);
    expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeEnabled();

    // The parent's refresh lands the bumped version. The unchanged failed
    // entry replays its frozen (key-1, v3); the NEXT entry must advance from
    // the refreshed version (v5), never from the replayed one (v3 + 1 = v4).
    base.rerender(sectionElement(makeEvent({ version: 5 }), { allocations: OPEN_ALLOCATIONS }));
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
      payments: [{ paymentMethodCode: 'CASH', amountCents: 500, otherDetails: null }],
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      expectedEventVersion: 5,
      idempotencyKey: 'test-idempotency-key-2',
      payments: [{ paymentMethodCode: 'CHECK', amountCents: 500, otherDetails: null }],
    });
  });

  test('a mutation result carrying a GraphQL error fails the batch and keeps the draft', async () => {
    const user = userEvent.setup();
    deskMutation.active = true;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      return { data: undefined, error: new Error('version conflict') };
    };

    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    expect(await screen.findByText('Could not save: version conflict')).toBeInTheDocument();
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('1');
    expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeEnabled();
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('a bare non-Error rejection still reports the plain failure message', async () => {
    const user = userEvent.setup();
    // A transport can reject with a bare value; the batch message must not
    // depend on the rejection being an Error instance. getErrorMessage
    // surfaces a bare string verbatim.
    deskMutation.active = true;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      throw 'the transport exploded';
    };

    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    expect(await screen.findByText('Could not save: the transport exploded')).toBeInTheDocument();
  });

  test('a batch that saves nothing says "Could not save", never "No sales were saved"', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'offline')],
    );

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    expect(await screen.findByText('Could not save: offline')).toBeInTheDocument();
    expect(screen.queryByText(/No sales were saved/)).not.toBeInTheDocument();
    // The entry stays in the draft for a retry.
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('1');
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('dismissing the batch error alert clears it and keeps the draft for a retry', async () => {
    const user = userEvent.setup();
    renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'offline'), capturingCreateSaleMock()],
    );

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    expect(await screen.findByText('Could not save: offline')).toBeInTheDocument();

    // The dismissible error channel closes on its own button...
    const alert = screen.getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    // ...and the draft survives for the retry, which lands.
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('1');
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    // The success that clears the row settles after the request was captured,
    // so the cleared draft must be waited for rather than read synchronously.
    await waitFor(() => {
      expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    });
  });

  test('fixing an invalid cell clears the validation alert with no latched batch error', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: 'abc' } });
    expect(
      screen.getByText('Row 1: Quantity for Cookie must be a whole number from 0 to 1,000,000.'),
    ).toBeInTheDocument();

    // Save with the invalid cell: the live refusal re-renders, never latches
    // into the dismissible batch-error channel.
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    expect(
      screen.getByText('Row 1: Quantity for Cookie must be a whole number from 0 to 1,000,000.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Could not save/)).not.toBeInTheDocument();

    // Fixing the cell clears the alert with no further Save click.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('the empty-batch hint shows on Save and clears on edit or mode switch', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // Nothing entered: Save refuses the empty batch with the hint.
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    expect(
      await screen.findByText('Enter a quantity of at least 1 for at least one product.'),
    ).toBeInTheDocument();

    // Any edit clears it...
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    expect(
      screen.queryByText('Enter a quantity of at least 1 for at least one product.'),
    ).not.toBeInTheDocument();

    // ...and so does a mode switch: the empty tallied draft refuses again.
    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    expect(
      await screen.findByText('Enter a quantity of at least 1 for at least one product.'),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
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

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });

    // Clicking Save latches the busy gate synchronously, before the first
    // mutation resolves: the panel's own Save and mode toggle are shut.
    fireEvent.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Record Tallied Totals$/ })).toBeDisabled();

    // The batch's mutation lands and the panel holds the gate through its
    // pending async refresh; the section's writes are gated by the panel's
    // busy flag (batchBusy via onBusyChange).
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeDisabled();
      expect(screen.getByRole('button', { name: /^Record Individual Sales$/ })).toBeDisabled();
      expect(screen.getByRole('button', { name: /^Correct$/ })).toBeDisabled();
      expect(screen.getByRole('button', { name: /^Void$/ })).toBeDisabled();
    });

    // Releasing the refresh clears the gate everywhere.
    await act(async () => {
      releaseRefresh?.();
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeEnabled();
      expect(screen.getByRole('button', { name: /^Record Tallied Totals$/ })).toBeEnabled();
      expect(screen.getByRole('button', { name: /^Correct$/ })).toBeEnabled();
      expect(screen.getByRole('button', { name: /^Void$/ })).toBeEnabled();
    });
  });

  test('a Save click while the panel is busy is swallowed without a second batch', async () => {
    const user = userEvent.setup();
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const onChanged = vi.fn(() => refreshGate);
    renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()], undefined, onChanged);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    // The batch is busy through its pending refresh; the Save button is shut.
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeDisabled();
    });

    // A click attempted while busy must not start a second batch. (The
    // disabled attribute already blocks delivery - React never routes
    // synthetic clicks to a disabled button - so handleSubmit's busy gate is
    // defense-in-depth for states the DOM cannot express.)
    fireEvent.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    await act(async () => {
      releaseRefresh?.();
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeEnabled();
    });
    expect(capturedCreateInputs).toHaveLength(1);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('clicking the already-active mode toggle keeps the mode and the draft', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '2' } });

    // An exclusive toggle group reports a click on its selected button as a
    // null change; the panel must ignore it (no mode switch, no draft loss).
    await user.click(screen.getByRole('button', { name: /^Record Individual Sales$/ }));
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('2');
    expect(screen.getByRole('button', { name: /^Record Individual Sales$/ })).toHaveAttribute('aria-pressed', 'true');
  });

  test('switching the event under a mounted section remounts the panel and resets the draft', async () => {
    const user = userEvent.setup();
    const base = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '2' } });

    // The pathless layout route swaps :showAndSellId under the mounted
    // section; the per-event panel key forces a clean remount.
    base.rerender(sectionElement(makeEvent({ showAndSellId: 'ss-2', version: 9 }), { allocations: OPEN_ALLOCATIONS }));
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');

    // The fresh panel targets the new event at its own version.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-2',
      expectedEventVersion: 9,
      idempotencyKey: 'test-idempotency-key-1',
    });
  });

  test('unmounting mid-batch still refreshes the parent once the committed sale lands', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(75), capturingCreateSaleMock()],
    );

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Row 2 Cookie'), { target: { value: '2' } });
    await selectPaymentIn(userEvent.setup(), individualTable(), 'Row 2 Payment Method', 'Venmo');
    fireEvent.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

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

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('unmounting on a failed batch leaves the parent dataset alone', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'offline', 75)],
    );

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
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

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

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

  test('an individual record survives a clean tallied commit and replays its frozen pair after a version bump', async () => {
    const user = userEvent.setup();
    deskMutation.active = true;
    let calls = 0;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      calls += 1;
      if (calls === 1) {
        return structuredRejection('DATABASE_ERROR', 'ambiguous timeout');
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };

    const base = renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // The individual row fails ambiguously: its (key-1, v3) record is
    // preserved for an exact replay.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    });

    // A clean tallied commit resets ONLY the tallied draft and the 'tallied'
    // attempt record - the individual record must survive.
    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '5' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-2',
    });

    // Back in Individual mode the failed row survived; the event version has
    // moved on, but the unchanged retry still replays the frozen (key-1, v3)
    // pair - never the refetched version.
    await user.click(screen.getByRole('button', { name: /^Record Individual Sales$/ }));
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('1');
    base.rerender(sectionElement(makeEvent({ version: 9 }), { allocations: OPEN_ALLOCATIONS }, base.onChanged));
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    // The replayed commit resolves after the request was captured, so the
    // cleared row must be waited for.
    await waitFor(() => {
      expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
    });
  });

  test('a clean individual commit prunes stale row records but keeps the tallied record', async () => {
    const user = userEvent.setup();
    deskMutation.active = true;
    let calls = 0;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      calls += 1;
      if (calls <= 2) {
        return structuredRejection('DATABASE_ERROR', 'ambiguous timeout');
      }
      return { data: { createShowAndSellSale: makeSale() } };
    };

    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // A tallied batch fails ambiguously first: its 'tallied' record is
    // preserved.
    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '5' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    });

    // An individual row then fails ambiguously too: its record is preserved.
    await user.click(screen.getByRole('button', { name: /^Record Individual Sales$/ }));
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '2' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    });

    // Emptying row 1 takes it out of the plan but NOT out of the attempt map.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '' } });

    // A clean commit of row 2 must prune row 1's stale record while the
    // tallied record survives for its own retry.
    fireEvent.change(screen.getByLabelText('Row 2 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-3',
    });

    // The tallied record survived the individual cleanup: switching back and
    // saving replays its frozen (key-1, v3).
    await user.click(screen.getByRole('button', { name: /^Record Tallied Totals$/ }));
    expect(screen.getByLabelText('Qty sold for Cookie')).toHaveValue('1');
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(4);
    });
    expect(capturedCreateInputs[3]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
  });

  test('a rejecting onChanged surfaces a user-facing error instead of an unhandled rejection', async () => {
    const user = userEvent.setup();
    const onChanged = vi.fn(() => Promise.reject(new Error('refresh exploded')));
    renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()], undefined, onChanged);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));

    // The sale committed; the refresh rejected. The panel turns the rejection
    // into the dismissible batch error instead of letting it escape as an
    // unhandled promise rejection.
    expect(
      await screen.findByText(
        'Saved, but refreshing the event failed. Refresh before retrying: refresh exploded',
      ),
    ).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: /^Save Individual Sales$/ })).toBeEnabled();
    // The clean batch still reset the draft.
    expect(screen.getByLabelText('Row 1 Cookie')).toHaveValue('');
  });

  test('an unmounted panel swallows a rejecting refresh without an unhandled rejection', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(75)],
      undefined,
      vi.fn(() => Promise.reject(new Error('refresh exploded'))),
    );

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    // The committed sale still notified the parent exactly once; the
    // rejection was swallowed by the unmounted branch's catch.
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(capturedCreateInputs).toHaveLength(1);
  });
});

/** The Record Individual Sales mode's aggregate allocation gate: the batch
 * refuses live when a product's total entered units exceed its OPEN
 * allocation, blocks Save, and skips the gate entirely on finalized-event
 * reopens (where the Left column's premise no longer holds). */
describe('EventSalesSection quick entry — individual allocation gate', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('individual mode refuses over-allocation live and blocks Save', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: [makeAllocation({ allocatedQty: 3, remainingQty: 3 })] }, []);

    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '4' } });

    expect(
      screen.getByText('Cookie: entered 4 units but only 3 remain in the open allocation.'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    expect(capturedCreateInputs).toHaveLength(0);
  });

  test('a finalized-event reopen skips the individual mode allocation gate', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      {
        event: makeEvent({ status: 'REOPENED', effectiveStatus: 'REOPENED', latestFinalizationId: 'fin-1' }),
        allocations: [makeAllocation({ status: 'OPEN', remainingQty: 0 })],
      },
      [capturingCreateSaleMock()],
    );

    // The stale allocation no longer gates entry post-finalization.
    fireEvent.change(screen.getByLabelText('Row 1 Cookie'), { target: { value: '9' } });
    expect(screen.queryByText(/remain in the open allocation/)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Individual Sales$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      payments: [{ paymentMethodCode: 'CASH', amountCents: 4500, otherDetails: null }],
      lineItems: [{ productId: 'prod-1', immediateQty: 9 }],
      expectedEventVersion: 3,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });
});
