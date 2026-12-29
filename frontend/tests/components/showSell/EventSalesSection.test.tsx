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
 */

// The deactivated-snapshot fixture's id token (pm-oldpay) is not a dictionary word.
// cspell:ignore oldpay

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent, cleanup } from '@testing-library/react';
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

// Fixed idempotency key so the captured mutation inputs are deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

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

/** Captured mutation inputs, reset between tests. */
let capturedCreateInput: Record<string, unknown> | undefined;
let capturedCorrectInput: Record<string, unknown> | undefined;
let capturedVoidInput: Record<string, unknown> | undefined;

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

/** A mutation mock that rejects with the given message. */
const saleErrorMock = (query: MockedResponse['request']['query'], message: string): MockedResponse => ({
  request: { query, variables: () => true },
  error: new Error(message),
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
    capturedCreateInput = undefined;
    capturedCorrectInput = undefined;
    capturedVoidInput = undefined;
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
      idempotencyKey: 'test-idempotency-key',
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
      idempotencyKey: 'test-idempotency-key',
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
      idempotencyKey: 'test-idempotency-key',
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
      idempotencyKey: 'test-idempotency-key',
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
