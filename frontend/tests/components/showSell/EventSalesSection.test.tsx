/**
 * Tests for EventSalesSection (Show & Sell, slice 5; Sales Desk Option C).
 *
 * Covers the sales-desk header (the heading only - the Printable Sheets
 * action lives in the event header of ShowAndSellDetailPage, so the section
 * offers no second one, and there is still no Record Sale button), the
 * SCHEDULED info notice and the FINALIZED/CANCELLED locked warnings with
 * the hidden desk, the sale rows (buyer with the Walk-up fallback, the
 * Rev N chip, the Voided chip, the payment summary from the recorded
 * `payments` legs - single methods render bare, split sales render
 * `Cash $20.00 + Venmo $25.00` - the Other details line collected from
 * the OTHER leg, product-line labels, and Correct/Void only on ACTIVE
 * sales of an open event), the ENDED and REOPENED open statuses, the
 * correction dialog (payment-leg prefill including a deactivated snapshot
 * method, the Split action, split-leg editing, the validation gates -
 * invalid quantities, the empty batch, unbalanced legs, blank Other
 * details, the blank correction reason - and the correct/void mutation
 * inputs with their `payments` arrays, versions, and the idempotency key),
 * the mutation-error alerts keeping the dialogs open, and Cancel closing
 * without writing.
 *
 * The quick-entry batch contract (Option C): the panel lands UNSELECTED -
 * plain instructions, both mode cards with aria-pressed false and Select
 * chips, and a dashed prompt, with NO product table or Save button until a
 * mode card is clicked. Record Individual Sales opens the unified vertical
 * table (Product | Left | Qty | Total, no unit prices, '0' placeholders
 * that select-on-focus replace) plus the payment card (method buttons,
 * Split Payment into first-class legs with + Add Payment, the live balance
 * chip and its suppression, Clear, Save Sale). Record Tallied Totals opens
 * the same table (Sold column) plus Payments Collected (0.00 defaults,
 * Fill, inline Other details only while Other carries money, Save Tallied
 * Totals). Both save first-class `payments` legs through ONE
 * CREATE_SHOW_AND_SELL_SALE per save. The 24-product Pecatonica booth
 * sheet exercises the search filter, the At Booth / All allocation filter
 * (partial allocation only, All by default), and a multi-item split sale.
 * The two-channel validation alerts (impossible inputs live; missing-
 * details and balance refusals only after a Save click, cleared on any
 * edit or mode switch), mode-scoped idempotency (a definitive backend
 * rejection drops ONLY that mode's attempt slot so the retry mints a fresh
 * key at the refetched version; an ambiguous failure replays the frozen
 * (key, attempted version); a clean commit resets ONLY the submitted
 * mode's draft and record), the "Could not save" wording, the per-event
 * panel key, and the shared busy state that disables every overlapping
 * write while a save (or its async refresh) is in flight.
 */

// The deactivated-snapshot fixture's id token (pm-oldpay) is not a dictionary
// word; `qtys` is the draft field name; the booth fixture town is
// `pecatonica`. None are dictionary words.
// cspell:ignore oldpay qtys pecatonica replayable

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

// Monotonic test keys so a test can tell two mints apart: the Nth key a test
// mints is `test-idempotency-key-N`. Each test's beforeEach resets the counter.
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

/** Three built-in methods only (Cash, Check, Other): a 3-option pool so the
 * + Add Payment option-count boundary is reachable with the fewest legs. */
const BUILT_IN_ONLY_METHODS: PaymentMethodRow[] = PAYMENT_METHODS.slice(0, 3);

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

/** The 24-product Pecatonica River Popcorn booth catalog as [productName, priceCents] pairs. */
const PECATONICA_ITEMS: Array<[string, number]> = [
  ['Caramel Corn 50ct Bag', 500],
  ['Kettle Corn 1lb Box', 400],
  ['Cheese Corn 8oz Bag', 350],
  ['Caramel Popcorn Tin', 1200],
  ['Cheddar Cheese Corn', 450],
  ['Hot Cheese Corn', 475],
  ['Dill Pickle Corn', 425],
  ['Buttered Topping Mix', 300],
  ['Cheese Powder Single', 250],
  ['Cinnamon Sugar Mix', 275],
  ['Cherry Popcorn 8oz', 550],
  ['Popcorn Salt Shaker', 150],
  ['Kettle Corn Gift Box', 1500],
  ['Nacho Cheese Corn', 450],
  ['Chili Lime Corn Mix', 475],
  ['Honey Butter Topping', 325],
  ['Maple Butter Topping', 350],
  ['White Cheddar Cheese', 400],
  ['Toffee Drizzle Syrup', 600],
  ['Booth Tote Bag', 200],
  ['Gift Card Sleeve', 100],
  ['Sticker Pack', 175],
  ['Pecatonica Magnet', 300],
  ['Cheddar Cheese Popcorn Tub', 800],
];

/** The realistic 24-product fixture catalog for the sales-desk filtering tests. */
const PECATONICA_PRODUCTS: ProductRow[] = PECATONICA_ITEMS.map(([productName, priceCents], index) =>
  makeProduct({
    productId: `pec-${String(index + 1).padStart(2, '0')}`,
    productName,
    priceCents,
    sortOrder: index + 1,
  }),
);

/**
 * The booth's OPEN allocations: the first 12 products keep 12 units each;
 * the last 12 have no OPEN allocation at all, so the catalog is partially
 * allocated (the At Booth / All filter chips appear) and `At Booth` counts 12.
 */
const PECATONICA_ALLOCATIONS: AllocationRow[] = PECATONICA_PRODUCTS.slice(0, 12).map((product) =>
  makeAllocation({
    productId: product.productId,
    productName: product.productName,
    status: 'OPEN',
    allocatedQty: 12,
    soldQty: 0,
    releasedQty: 0,
    remainingQty: 12,
  }),
);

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
      />
    </MockedProvider>,
  );
  return { ...result, onChanged };
};

/** Resolves a rerender's dataset overrides to their committed defaults. */
const resolvedSectionData = (
  overrides: { allocations?: AllocationRow[]; catalogProducts?: ProductRow[]; unitPaymentMethods?: PaymentMethodRow[] },
): { catalogProducts: ProductRow[]; unitPaymentMethods: PaymentMethodRow[]; allocations: AllocationRow[] } => ({
  catalogProducts: overrides.catalogProducts ?? DEFAULT_PRODUCTS,
  unitPaymentMethods: overrides.unitPaymentMethods ?? PAYMENT_METHODS,
  allocations: overrides.allocations ?? DEFAULT_ALLOCATIONS,
});

/**
 * The EventSalesSection element for a `rerender`: the same tree shape
 * `renderSection` renders, so a test can swap the `event` prop - a version
 * bump landing from `onChanged()`'s refresh, or a different `showAndSellId`
 * under the pathless layout route - without remounting anything the first
 * render did not.
 */
const sectionElement = (
  event: EventRow,
  overrides: { allocations?: AllocationRow[]; catalogProducts?: ProductRow[]; unitPaymentMethods?: PaymentMethodRow[] } = {},
  onChanged = vi.fn(),
) => {
  const data = resolvedSectionData(overrides);
  return (
    <MockedProvider mocks={[]}>
      <EventSalesSection
        event={event}
        unitTimezone="America/Chicago"
        catalogProducts={data.catalogProducts}
        unitPaymentMethods={data.unitPaymentMethods}
        allocations={data.allocations}
        sales={[]}
        onChanged={onChanged}
      />
    </MockedProvider>
  );
};

/** The unified vertical product table for the given mode, by its accessible name. */
const productTable = (mode: 'individual' | 'tallied'): HTMLElement =>
  screen.getByRole('table', { name: mode === 'individual' ? 'Individual sale items' : 'Tallied products sold' });

/** Clicks one of the two explicit mode cards to open its entry form. */
const selectMode = async (user: ReturnType<typeof userEvent.setup>, label: 'Record Individual Sales' | 'Record Tallied Totals'): Promise<void> => {
  await user.click(screen.getByRole('button', { name: label }));
};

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

/** Asserts the panel is hidden entirely (scheduled, finalized, or cancelled events). */
const expectDeskHidden = (): void => {
  expect(screen.queryByRole('button', { name: 'Record Individual Sales' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Record Tallied Totals' })).not.toBeInTheDocument();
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
    expectDeskHidden();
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
    expectDeskHidden();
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
    expectDeskHidden();
    expectNoRecordSaleButton();
  });

  test('opens the desk for ended and reopened events', async () => {
    renderSection({ event: makeEvent({ status: 'ENDED', effectiveStatus: 'ENDED' }) });
    expect(screen.getByRole('button', { name: 'Record Individual Sales' })).toBeInTheDocument();
    expect(
      screen.getByText('Pick Record Tallied Totals or Record Individual Sales above to open the entry form.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Sales are locked/)).not.toBeInTheDocument();
    expectNoRecordSaleButton();
    cleanup();

    renderSection({ event: makeEvent({ status: 'REOPENED', effectiveStatus: 'REOPENED' }) });
    expect(screen.getByRole('button', { name: 'Record Individual Sales' })).toBeInTheDocument();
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

/** The Sales Desk quick-entry panel (Option C): the explicit two-card mode
 * choice over one unified vertical product table, the Record Individual
 * Sales workflow (0 placeholders with select-on-focus, single-payment method
 * buttons, Split Payment into first-class legs with + Add Payment, the live
 * balance chip and its suppression, Clear, Save Sale), and the shared
 * two-channel validation. The mode-isolated draft/attempt preservation and
 * the retry lifecycle live in the describes below. */
describe('EventSalesSection quick entry — mode choice and landing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('lands unselected: instructions, both mode cards, and the prompt — no table or save until a mode is picked', async () => {
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    // The plain-English instruction with the bolded choice sentence.
    expect(screen.getByText(/Enter what was sold at this booth/)).toBeInTheDocument();
    expect(screen.getByText('Pick one method below')).toBeInTheDocument();
    expect(screen.getByText(/you do not need to fill out both/)).toBeInTheDocument();

    // Both mode cards render unselected: aria-pressed false + Select chips.
    const talliedCard = screen.getByRole('button', { name: 'Record Tallied Totals' });
    const individualCard = screen.getByRole('button', { name: 'Record Individual Sales' });
    expect(talliedCard).toHaveAttribute('aria-pressed', 'false');
    expect(individualCard).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getAllByText('Select')).toHaveLength(2);
    expect(screen.queryByText('Selected')).not.toBeInTheDocument();

    // The card subtitles are plain English.
    expect(
      screen.getByText('Already counted your sheet or leftover boxes? Enter total units sold and total money collected once.'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Enter each customer sale separately (live at the booth or line-by-line from your sheet) so the totals add up for you.'),
    ).toBeInTheDocument();

    // The dashed prompt, and NEITHER product table, save button, or Clear.
    expect(
      screen.getByText('Pick Record Tallied Totals or Record Individual Sales above to open the entry form.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Individual sale items' })).not.toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Tallied products sold' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Save Sale$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Save Tallied Totals$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Clear$/ })).not.toBeInTheDocument();
    expectNoRecordSaleButton();
  });

  test('picking a mode card marks it Selected and opens its entry form', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    await selectMode(user, 'Record Individual Sales');
    expect(screen.getByRole('button', { name: 'Record Individual Sales' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Record Individual Sales' }).textContent).toContain('Selected');
    expect(screen.getByRole('button', { name: 'Record Tallied Totals' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('table', { name: 'Individual sale items' })).toBeInTheDocument();
    expect(screen.queryByText('Pick Record Tallied Totals or Record Individual Sales above to open the entry form.')).not.toBeInTheDocument();

    // Switching to the tallied card flips the selection.
    await selectMode(user, 'Record Tallied Totals');
    expect(screen.getByRole('button', { name: 'Record Tallied Totals' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Record Individual Sales' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('table', { name: 'Tallied products sold' })).toBeInTheDocument();
    expect(screen.queryByRole('table', { name: 'Individual sale items' })).not.toBeInTheDocument();
  });

  test('clicking the already-selected mode card keeps the mode and the draft', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);

    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '2' } });

    // A click on the selected card is not a mode switch: the draft survives.
    await user.click(screen.getByRole('button', { name: 'Record Individual Sales' }));
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('2');
    expect(screen.getByRole('button', { name: 'Record Individual Sales' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('table', { name: 'Individual sale items' })).toBeInTheDocument();
  });
});

/** The Record Individual Sales mode: the unified vertical table (no unit
 * prices, '0' placeholders that select-on-focus replace), the single-payment
 * method buttons, Split Payment into first-class legs with + Add Payment and
 * the live balance chip, Clear, and Save Sale. */
describe('EventSalesSection quick entry — Record Individual Sales', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('opens the unified table with 0 placeholders, no unit prices, and the payment card', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    // The unified vertical table: Product | Left | Qty | Total - no Price column.
    const table = productTable('individual');
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['Product', 'Left', 'Qty', 'Total']);
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
    expect(screen.getByLabelText('Qty for Muffin')).toHaveValue('0');
    // The open allocation shows in Left; no unit price renders anywhere.
    expect(within(table).getByText('10')).toBeInTheDocument();
    expect(within(table).queryByText('$5.00')).not.toBeInTheDocument();
    expect(within(table).queryByText('$3.00')).not.toBeInTheDocument();

    // The one-line hint and the empty-sale summary.
    expect(screen.getByText('Click any 0 and type — it replaces 0 automatically.')).toBeInTheDocument();
    expect(screen.getByText('1. Items in This Sale')).toBeInTheDocument();
    expect(screen.getByText('0 items · $0.00')).toBeInTheDocument();

    // The payment card: no Clear yet, the empty-sale hint, Cash pre-selected.
    expect(screen.getByText('2. Payment & Save')).toBeInTheDocument();
    expect(screen.getByText('Enter quantities on the left for one customer sale.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Clear$/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Split payment' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cash' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Check' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: 'Other' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByText('Sale Total')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeInTheDocument();
  });

  test('the 0 placeholder yields on focus, typing replaces it, and blur restores it', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    const input = screen.getByLabelText('Qty for Cookie') as HTMLInputElement;
    expect(input).toHaveValue('0');

    // Focus yields the placeholder: the focused cell shows its raw (empty)
    // text, so the first typed digit starts fresh instead of appending to a 0.
    await user.click(input);
    expect(input).toHaveValue('');
    await user.type(input, '1');
    expect(input).toHaveValue('1');
    expect(screen.getByText('1 item · $5.00')).toBeInTheDocument();

    // Clearing while focused stays empty (no snap-back), and blurring the
    // empty cell restores the 0 placeholder.
    await user.keyboard('{Backspace}');
    expect(input).toHaveValue('');
    await user.tab();
    expect(input).toHaveValue('0');
  });

  test('records a single-payment sale with the exact payments variables and resets the draft', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '2' } });

    // The selected-items summary and the sale total track live.
    expect(screen.getByText('Cookie × 2')).toBeInTheDocument();
    expect(screen.getByText('2 items · $10.00')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Clear$/ })).toBeInTheDocument();

    // Cash is the pre-selected method; switching to Check re-presses it.
    await user.click(screen.getByRole('button', { name: 'Check' }));
    expect(screen.getByRole('button', { name: 'Check' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Cash' })).toHaveAttribute('aria-pressed', 'false');

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-1',
      payments: [{ paymentMethodCode: 'CHECK', amountCents: 1000, otherDetails: null }],
      lineItems: [{ productId: 'prod-1', immediateQty: 2 }],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    // The top-level shorthand is never sent.
    expect((capturedCreateInputs[0] as { paymentMethodCode?: unknown }).paymentMethodCode).toBeUndefined();
    expect((capturedCreateInputs[0] as { otherDetails?: unknown }).otherDetails).toBeUndefined();
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // The draft resets: the qty cell is back to its 0 placeholder.
    await waitFor(() => {
      expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
    });
    expect(screen.getByText('Enter quantities on the left for one customer sale.')).toBeInTheDocument();
  });

  test('the method buttons offer the built-ins and active customs only', async () => {
    const user = userEvent.setup();
    renderSection({}, []);
    await selectMode(user, 'Record Individual Sales');

    // Cash, Check, the active custom Venmo, and Other last; the inactive
    // custom method is not offered.
    expect(screen.getByRole('button', { name: 'Cash' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Venmo' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Other' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'OldPay' })).not.toBeInTheDocument();
  });

  test('the single-leg Other method demands its details only after Save, then submits them', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);
    await selectMode(user, 'Record Individual Sales');

    await user.click(screen.getByRole('button', { name: 'Other' }));
    expect(screen.getByLabelText('Other Payment Details')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });

    // The blank-details refusal is a submit-time refusal: nothing renders before Save.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(screen.getByText('Other Payment Details must be non-blank text.')).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText('Other Payment Details'), { target: { value: 'gift card' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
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

  test('splits a sale into balanced payment legs and saves both', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);
    await selectMode(user, 'Record Individual Sales');

    // 9 Cookies at $5.00 = $45.00.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '9' } });
    expect(screen.getByText('Cookie × 9')).toBeInTheDocument();
    expect(screen.getByText('9 items · $45.00')).toBeInTheDocument();

    // Split Payment appends a second leg on the next unused option (Check)
    // with 0.00 amounts.
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    expect(screen.getByRole('combobox', { name: 'Payment 1 Method' })).toHaveTextContent('Cash');
    expect(screen.getByRole('combobox', { name: 'Payment 2 Method' })).toHaveTextContent('Check');
    expect(screen.getByLabelText('Payment 1 Amount')).toHaveValue('0.00');
    expect(screen.getByLabelText('Payment 2 Amount')).toHaveValue('0.00');
    expect(screen.getByRole('button', { name: 'Single payment' })).toBeInTheDocument();

    // The 0.00 amount placeholder yields on focus, like the qty cells.
    const amountInput = screen.getByLabelText('Payment 1 Amount') as HTMLInputElement;
    fireEvent.focus(amountInput);
    expect(amountInput).toHaveValue('');

    // $20 Cash + $25 Venmo balances the sale; the chip tracks the balance live.
    fireEvent.change(amountInput, { target: { value: '20.00' } });
    expect(screen.getByText('$25.00 left')).toBeInTheDocument();
    await selectPaymentIn(user, document.body, 'Payment 2 Method', 'Venmo');
    fireEvent.change(screen.getByLabelText('Payment 2 Amount'), { target: { value: '25' } });
    expect(screen.getByText('Balanced')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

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

  test('an unbalanced split refuses only after Save, and clears on edit', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '9' } });
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    fireEvent.change(screen.getByLabelText('Payment 1 Amount'), { target: { value: '20.00' } });

    // The balance refusal is a submit-time refusal: nothing renders before Save.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(screen.getByText('payments ($20.00) must match the sale total ($45.00).')).toBeInTheDocument();
    });
    expect(capturedCreateInputs).toHaveLength(0);

    // Fixing the second leg clears the refusal immediately - no latched alert.
    fireEvent.change(screen.getByLabelText('Payment 2 Amount'), { target: { value: '25.00' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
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

  test('+ Add Payment appends the next unused method pre-filled with the remaining cents, and stops at the option count', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    // 9 Cookies = $45.00; split into CASH + CHECK, then pay $20 with the first leg.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '9' } });
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    fireEvent.change(screen.getByLabelText('Payment 1 Amount'), { target: { value: '20.00' } });
    expect(screen.getByText('$25.00 left')).toBeInTheDocument();

    // + Add Payment appends the next unused option (Venmo) pre-filled with $25.00.
    await user.click(screen.getByRole('button', { name: 'Add payment' }));
    expect(screen.getByLabelText('Payment 3 Amount')).toHaveValue('25.00');
    expect(screen.getByRole('combobox', { name: 'Payment 3 Method' })).toHaveTextContent('Venmo');
    expect(screen.getByText('Balanced')).toBeInTheDocument();

    // A third leg lands on Other; with every option used the button is gone.
    await user.click(screen.getByRole('button', { name: 'Add payment' }));
    expect(screen.getByRole('combobox', { name: 'Payment 4 Method' })).toHaveTextContent('Other');
    expect(screen.getByLabelText('Payment 4 Other Details')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add payment' })).not.toBeInTheDocument();
  });

  test('removing a split leg and collapsing back via Single Payment', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    expect(screen.getByRole('button', { name: 'Remove payment 2' })).toBeInTheDocument();

    // Removing the second leg leaves one leg...
    await user.click(screen.getByRole('button', { name: 'Remove payment 2' }));
    expect(screen.getByRole('button', { name: 'Split payment' })).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Payment 1 Method' })).not.toBeInTheDocument();

    // ...and Single Payment collapses a split sale back to its first leg.
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    await user.click(screen.getByRole('button', { name: 'Add payment' }));
    expect(screen.getByRole('combobox', { name: 'Payment 2 Method' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Single payment' }));
    expect(screen.queryByRole('combobox', { name: 'Payment 2 Method' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cash' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Split payment' })).toBeInTheDocument();
  });

  test('a split leg on Other carries its own details field', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    await selectPaymentIn(user, document.body, 'Payment 2 Method', 'Other');

    const details = screen.getByLabelText('Payment 2 Other Details');
    fireEvent.change(details, { target: { value: 'split tender' } });
    expect(details).toHaveValue('split tender');
  });

  test('the balance chip suppresses on invalid leg text, duplicate methods, and an empty sale', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    // Splitting an empty sale leaves the balance meaningless: no chip.
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    expect(screen.queryByText('Balanced')).not.toBeInTheDocument();
    expect(screen.queryByText(/\$0\.00 left|Over by/)).not.toBeInTheDocument();

    // 9 Cookies = $45.00: Leg 1 covers it, but Leg 2 holds junk text.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '9' } });
    fireEvent.change(screen.getByLabelText('Payment 1 Amount'), { target: { value: '45.00' } });
    fireEvent.change(screen.getByLabelText('Payment 2 Amount'), { target: { value: 'abc' } });
    expect(screen.getByText('enter a valid dollar amount.')).toBeInTheDocument();
    expect(screen.queryByText('Balanced')).not.toBeInTheDocument();
    expect(screen.queryByText(/\$45\.00 left/)).not.toBeInTheDocument();

    // Valid amounts on a duplicated method suppress the chip too.
    await selectPaymentIn(user, document.body, 'Payment 2 Method', 'Cash');
    fireEvent.change(screen.getByLabelText('Payment 2 Amount'), { target: { value: '25.00' } });
    expect(screen.getByText('choose each payment method at most once.')).toBeInTheDocument();
    expect(screen.queryByText('Balanced')).not.toBeInTheDocument();

    // Over-paying flips the chip to the over label.
    await selectPaymentIn(user, document.body, 'Payment 2 Method', 'Check');
    fireEvent.change(screen.getByLabelText('Payment 2 Amount'), { target: { value: '10.00' } });
    expect(screen.getByText('Over by $10.00')).toBeInTheDocument();
  });

  test('Clear empties the sale draft', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '2' } });
    expect(screen.getByText('Cookie × 2')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Clear$/ }));
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
    expect(screen.getByText('Enter quantities on the left for one customer sale.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Clear$/ })).not.toBeInTheDocument();
    expect(screen.getByText('0 items · $0.00')).toBeInTheDocument();
  });

  test('an invalid quantity refuses immediately, naming the product', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: 'abc' } });
    expect(
      screen.getByText('Quantity for Cookie must be a whole number from 0 to 1,000,000.'),
    ).toBeInTheDocument();

    // Fixing the cell clears the alert with no further Save click.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('an empty sale refuses on Save with the empty-batch hint, cleared by any edit', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    expect(
      await screen.findByText('Enter a quantity of at least 1 for at least one product.'),
    ).toBeInTheDocument();

    // Any edit clears it...
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    expect(
      screen.queryByText('Enter a quantity of at least 1 for at least one product.'),
    ).not.toBeInTheDocument();
  });
});

/** The Record Tallied Totals mode: the Sold column beside Left, the
 * Payments Collected grid (one dollar row per payment option, Other last,
 * each with its Fill action), the inline Other details row that appears only
 * while Other carries money, and Save Tallied Totals. */
describe('EventSalesSection quick entry — Record Tallied Totals', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('opens the tallied table with the Sold column and the per-option payments grid', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Tallied Totals');

    // Same unified table, renamed headers: Product | Left | Sold | Total.
    const table = productTable('tallied');
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual(['Product', 'Left', 'Sold', 'Total']);
    expect(screen.getByLabelText('Qty sold for Cookie')).toHaveValue('0');
    expect(screen.getByLabelText('Qty sold for Muffin')).toHaveValue('0');
    expect(within(table).getByText('10')).toBeInTheDocument();
    // No unit prices: every row's Total stays $0.00 until quantities land.
    expect(within(table).getAllByText('$0.00')).toHaveLength(2);
    expect(within(table).queryByText('$5.00')).not.toBeInTheDocument();

    // The left card's title and summary.
    expect(screen.getByText('1. Total Products Sold')).toBeInTheDocument();
    expect(screen.getByText('0 units · $0.00')).toBeInTheDocument();

    // The payments grid: one dollar row per option (Other last), each with
    // its own Fill; no inline Other details row while Other is empty.
    expect(screen.getByText('2. Payments Collected')).toBeInTheDocument();
    const paymentsTable = screen.getByRole('table', { name: 'Tallied payments collected' });
    expect(within(paymentsTable).getAllByRole('row')).toHaveLength(4);
    expect(screen.getByLabelText('Amount for Cash')).toHaveValue('0.00');
    expect(screen.getByLabelText('Amount for Check')).toHaveValue('0.00');
    expect(screen.getByLabelText('Amount for Venmo')).toHaveValue('0.00');
    expect(screen.getByLabelText('Amount for Other')).toHaveValue('0.00');
    expect(screen.getByRole('button', { name: 'Fill remaining for Cash' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fill remaining for Other' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Other Payment Details')).not.toBeInTheDocument();

    // The totals and the save button; no Clear and no balance chip yet.
    expect(screen.getByText('Products Total')).toBeInTheDocument();
    expect(screen.getByText('Payments Entered')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Clear$/ })).not.toBeInTheDocument();
    expect(screen.queryByText('Balanced')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Save Tallied Totals$/ })).toBeInTheDocument();
  });

  test('Fill remaining sets the cash leg to the exact total and saves ONE walk-up sale', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);
    await selectMode(user, 'Record Tallied Totals');

    // Cookie 2, Muffin 3: 2 × $5.00 + 3 × $3.00 = $19.00.
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Qty sold for Muffin'), { target: { value: '3' } });
    expect(screen.getByText('5 units · $19.00')).toBeInTheDocument();

    // The 0.00 amount placeholder yields on focus, like the qty cells. A real
    // click (not fireEvent.focus) so the later Fill-button click blurs it and
    // the post-reset assertion sees the restored 0.00 placeholder, not a stuck focus.
    const cashAmount = screen.getByLabelText('Amount for Cash') as HTMLInputElement;
    await user.click(cashAmount);
    expect(cashAmount).toHaveValue('');

    await user.click(screen.getByRole('button', { name: 'Fill remaining for Cash' }));
    expect(screen.getByLabelText('Amount for Cash')).toHaveValue('19.00');
    expect(screen.getByText('Balanced')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-1',
      payments: [{ paymentMethodCode: 'CASH', amountCents: 1900, otherDetails: null }],
      lineItems: [
        { productId: 'prod-1', immediateQty: 2 },
        { productId: 'prod-2', immediateQty: 3 },
      ],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
    // The tallied draft resets to zeros and 0.00 legs.
    await waitFor(() => {
      expect(screen.getByLabelText('Qty sold for Cookie')).toHaveValue('0');
      expect(screen.getByLabelText('Amount for Cash')).toHaveValue('0.00');
    });
  });

  test('the Other row carries its inline details field only while Other has money', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Tallied Totals');

    // The inline details row is hidden while Other is empty...
    expect(screen.queryByLabelText('Other Payment Details')).not.toBeInTheDocument();

    // ...and appears the moment Other carries money, then hides again at zero.
    fireEvent.change(screen.getByLabelText('Amount for Other'), { target: { value: '4.00' } });
    const details = screen.getByLabelText('Other Payment Details');
    fireEvent.change(details, { target: { value: 'check no. 1234' } });
    expect(details).toHaveValue('check no. 1234');

    fireEvent.change(screen.getByLabelText('Amount for Other'), { target: { value: '0' } });
    expect(screen.queryByLabelText('Other Payment Details')).not.toBeInTheDocument();
  });

  test('collects a split tallied payment across two methods and saves both legs', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);
    await selectMode(user, 'Record Tallied Totals');

    // Cookie 9 = $45.00.
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '9' } });
    expect(screen.getByText('9 units · $45.00')).toBeInTheDocument();

    // Cash $20 by hand, then Fill the Venmo remainder.
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '20.00' } });
    expect(screen.getByText('$25.00 left')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Fill remaining for Venmo' }));
    expect(screen.getByLabelText('Amount for Venmo')).toHaveValue('25.00');
    expect(screen.getByText('Balanced')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      payments: [
        { paymentMethodCode: 'CASH', amountCents: 2000, otherDetails: null },
        { paymentMethodCode: 'pm-venmo', amountCents: 2500, otherDetails: null },
      ],
      lineItems: [{ productId: 'prod-1', immediateQty: 9 }],
      expectedEventVersion: 3,
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('an unbalanced tallied payment refuses only after Save, and clears on edit', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);
    await selectMode(user, 'Record Tallied Totals');

    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '3.00' } });
    fireEvent.change(screen.getByLabelText('Amount for Check'), { target: { value: '2.00' } });
    // $5.00 collected against a $10.00 sale: the chip tracks the shortfall.
    expect(screen.getByText('$5.00 left')).toBeInTheDocument();

    // The refusal is a submit-time refusal: nothing renders before Save.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(
        screen.getByText('Payments ($5.00) must equal Sales Total ($10.00).'),
      ).toBeInTheDocument();
    });
    expect(capturedCreateInputs).toHaveLength(0);

    // Balance it and the refusal clears with no further Save click.
    fireEvent.change(screen.getByLabelText('Amount for Check'), { target: { value: '7.00' } });
    expect(screen.getByText('Balanced')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      payments: [
        { paymentMethodCode: 'CASH', amountCents: 300, otherDetails: null },
        { paymentMethodCode: 'CHECK', amountCents: 700, otherDetails: null },
      ],
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('an empty tallied sale refuses on Save with the empty-batch hint', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Tallied Totals');

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    expect(
      await screen.findByText('Enter a quantity of at least 1 for at least one product.'),
    ).toBeInTheDocument();
    expect(capturedCreateInputs).toHaveLength(0);
  });

  test('invalid tallied inputs refuse immediately, naming the product or method', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Tallied Totals');

    // The first invalid qty cell names its product...
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: 'abc' } });
    expect(
      screen.getByText('Quantity for Cookie must be a whole number from 0 to 1,000,000.'),
    ).toBeInTheDocument();

    // ...and a valid qty plus invalid dollar text names the method.
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: 'abc' } });
    expect(screen.getByText('Enter a valid dollar amount for Cash.')).toBeInTheDocument();
  });

  test('the tallied balance chip withholds Balanced while a live refusal shows', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Tallied Totals');

    // A $5.00 sale: Check covers it exactly, but Cash holds junk text. The
    // junk contributes nothing, so the payments total reads $5.00 - yet the
    // green Balanced chip must NOT render beside the live refusal.
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: 'abc' } });
    fireEvent.change(screen.getByLabelText('Amount for Check'), { target: { value: '5.00' } });
    expect(screen.getByText('Enter a valid dollar amount for Cash.')).toBeInTheDocument();
    expect(screen.queryByText('Balanced')).not.toBeInTheDocument();
    expect(screen.queryByText('$5.00 left')).not.toBeInTheDocument();

    // Fixing the cell clears the warning and lets the green chip show.
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '0.00' } });
    expect(screen.queryByText('Enter a valid dollar amount for Cash.')).not.toBeInTheDocument();
    expect(screen.getByText('Balanced')).toBeInTheDocument();
  });
});

/** The realistic 24-product "Pecatonica River Popcorn" booth sheet: search
 * filtering, the At Booth / All allocation filter (partial allocation only,
 * All by default), and a multi-item split sale across the catalog. */
describe('EventSalesSection quick entry — Pecatonica booth (24 products)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  const renderBooth = (overrides: { allocations?: AllocationRow[] } = {}) =>
    renderSection(
      {
        allocations: overrides.allocations ?? PECATONICA_ALLOCATIONS,
        catalogProducts: PECATONICA_PRODUCTS,
        event: makeEvent({ productIds: PECATONICA_PRODUCTS.map((p) => p.productId) }),
      },
      [capturingCreateSaleMock()],
    );

  test('renders all 24 product rows with 0 placeholders and no unit prices', async () => {
    const user = userEvent.setup();
    renderBooth();
    await selectMode(user, 'Record Individual Sales');

    const table = productTable('individual');
    const rows = within(table).getAllByRole('row');
    // 24 product rows plus the header row.
    expect(rows).toHaveLength(25);
    // Every Qty cell starts at its 0 placeholder; no unit price renders.
    expect(screen.getByLabelText('Qty for Caramel Corn 50ct Bag')).toHaveValue('0');
    expect(screen.getByLabelText('Qty for Pecatonica Magnet')).toHaveValue('0');
    expect(within(table).queryByText('$5.00')).not.toBeInTheDocument();
    expect(within(table).queryByText('$12.00')).not.toBeInTheDocument();
    // The Left column shows each allocated product's 12; the unallocated
    // products (the last 12) show 0.
    expect(within(table).getAllByText('12')).toHaveLength(12);
  });

  test('searches by product name and reports no matches', async () => {
    const user = userEvent.setup();
    renderBooth();
    await selectMode(user, 'Record Individual Sales');

    const search = screen.getByLabelText('Filter products');
    fireEvent.change(search, { target: { value: 'caramel' } });

    // Two of the 24 products carry "Caramel" in their names.
    expect(screen.getByRole('cell', { name: 'Caramel Corn 50ct Bag' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: 'Caramel Popcorn Tin' })).toBeInTheDocument();
    const rows = within(productTable('individual')).getAllByRole('row');
    expect(rows).toHaveLength(3); // header + 2 matches

    // A search with no matches shows the pinned empty message.
    fireEvent.change(search, { target: { value: 'zzz' } });
    expect(screen.getByText('No products match your filter.')).toBeInTheDocument();

    // Clearing the search restores the full catalog.
    fireEvent.change(search, { target: { value: '' } });
    expect(within(productTable('individual')).getAllByRole('row')).toHaveLength(25);
  });

  test('the At Booth / All chips default to All and filter to the 12 allocated products', async () => {
    const user = userEvent.setup();
    renderBooth();
    await selectMode(user, 'Record Individual Sales');

    // The chips render with the partial-allocation counts; All is selected.
    expect(screen.getByRole('button', { name: 'At Booth (12)' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'All (24)' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'All (24)' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'At Booth (12)' })).toHaveAttribute('aria-pressed', 'false');

    // At Booth narrows to the 12 allocated products.
    await user.click(screen.getByRole('button', { name: 'At Booth (12)' }));
    expect(screen.getByRole('button', { name: 'At Booth (12)' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(productTable('individual')).getAllByRole('row')).toHaveLength(13); // header + 12

    // And back to All.
    await user.click(screen.getByRole('button', { name: 'All (24)' }));
    expect(within(productTable('individual')).getAllByRole('row')).toHaveLength(25);
  });

  test('the allocation chips are hidden when every booth product is allocated', async () => {
    const user = userEvent.setup();
    // All 24 products hold an OPEN allocation: no partial allocation, so no chips.
    const allAllocated = PECATONICA_PRODUCTS.map((product) =>
      makeAllocation({
        productId: product.productId,
        productName: product.productName,
        status: 'OPEN',
        allocatedQty: 5,
        soldQty: 0,
        releasedQty: 0,
        remainingQty: 5,
      }),
    );
    renderBooth({ allocations: allAllocated });
    await selectMode(user, 'Record Individual Sales');

    expect(screen.queryByRole('button', { name: /^At Booth/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^All \(/ })).not.toBeInTheDocument();
    expect(within(productTable('individual')).getAllByRole('row')).toHaveLength(25);
  });

  test('records a multi-item split sale across the catalog in one mutation', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderBooth();
    await selectMode(user, 'Record Individual Sales');

    // Three allocated products across the catalog: 3 Caramel Corn bags
    // ($5.00 ea), 2 Kettle Corn boxes ($4.00 ea), 1 Caramel Popcorn Tin
    // ($12.00) = $15.00 + $8.00 + $12.00 = $35.00.
    fireEvent.change(screen.getByLabelText('Qty for Caramel Corn 50ct Bag'), { target: { value: '3' } });
    fireEvent.change(screen.getByLabelText('Qty for Kettle Corn 1lb Box'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Qty for Caramel Popcorn Tin'), { target: { value: '1' } });
    expect(screen.getByText('6 items · $35.00')).toBeInTheDocument();

    // Split: $20 Cash + $15 Venmo.
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    fireEvent.change(screen.getByLabelText('Payment 1 Amount'), { target: { value: '20.00' } });
    await selectPaymentIn(user, document.body, 'Payment 2 Method', 'Venmo');
    fireEvent.change(screen.getByLabelText('Payment 2 Amount'), { target: { value: '15.00' } });
    expect(screen.getByText('Balanced')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    // ONE CREATE_SHOW_AND_SELL_SALE carries every line and both legs.
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-1',
      payments: [
        { paymentMethodCode: 'CASH', amountCents: 2000, otherDetails: null },
        { paymentMethodCode: 'pm-venmo', amountCents: 1500, otherDetails: null },
      ],
      lineItems: [
        { productId: 'pec-01', immediateQty: 3 },
        { productId: 'pec-02', immediateQty: 2 },
        { productId: 'pec-04', immediateQty: 1 },
      ],
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });
});

/** One structured GraphQL-error rejection for the controlled mutation seam:
 * the resolved-result shape Apollo's `errorPolicy: 'all'` stack produces,
 * carrying the backend's error code where `isDefinitivePreCommitRejection`
 * can classify it. */
const structuredRejection = (
  errorCode: string,
  message: string,
): { data?: undefined; error: { message: string; errors: { message: string; extensions: { errorCode: string } }[] } } => ({
  data: undefined,
  error: { message, errors: [{ message, extensions: { errorCode } }] },
});

/** The per-mode idempotency, retry, failure-wording, busy-gate, panel-key,
 * and unmount contracts of the Option C quick-entry panel: a clean commit
 * deletes only the submitted mode's attempt record (a later identical entry
 * mints a fresh key), an ambiguous failure replays the frozen
 * (key, attempted version) even across a version bump, a definitive backend
 * rejection drops the slot for a fresh key at the refetched version, the
 * two validation channels never latch, the busy gate spans the panel and the
 * section's write buttons, the per-event panel key remounts the desk, and
 * the unmount-mid-save refresh contract. */
describe('EventSalesSection quick entry — idempotency, retry, and lifecycle', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('a second identical sale on the same mounted panel mints a fresh idempotency key', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, [
      capturingCreateSaleMock(),
      capturingCreateSaleMock(),
    ]);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    // The clean commit deleted the 'individual' attempt record; the next
    // identical entry is a new logical write and must not replay key-1. The
    // reset settles after the request was captured, so wait for the cleared
    // qty cell.
    await waitFor(() => {
      expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
    });

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[0].idempotencyKey).toBe('test-idempotency-key-1');
    expect(capturedCreateInputs[1].idempotencyKey).toBe('test-idempotency-key-2');
  });

  test('an unchanged failed sale retries with its original key and attempted version', async () => {
    const user = userEvent.setup();
    renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [failingCapturingCreateSaleMock('ambiguous timeout'), capturingCreateSaleMock()],
    );
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    expect(await screen.findByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    expect(capturedCreateInputs).toHaveLength(1);
    // The draft survives the ambiguous failure for the retry.
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('1');

    // The unchanged retry replays the exact frozen (key, version) pair.
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: capturedCreateInputs[0].expectedEventVersion,
      idempotencyKey: capturedCreateInputs[0].idempotencyKey,
    });
    expect(capturedCreateInputs[1].idempotencyKey).toBe('test-idempotency-key-1');
    await waitFor(() => {
      expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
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
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    await waitFor(() => {
      expect(
        screen.getByText('Could not save: Show & Sell event version changed; re-read and retry'),
      ).toBeInTheDocument();
    });
    // The panel is idle again and the draft survives.
    expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeEnabled();
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('1');

    // The event version lands from the parent's refresh; the retry must mint
    // a fresh key and target the refetched version.
    base.rerender(sectionElement(makeEvent({ version: 5 }), { allocations: OPEN_ALLOCATIONS }, base.onChanged));
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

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
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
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
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    await waitFor(() => {
      expect(screen.getByText('Could not save: internal failure')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeEnabled();

    // The unchanged retry replays the exact frozen pair - no new key, and the
    // attempted version (not a refetched one) because the event never moved.
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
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
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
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
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    await waitFor(() => {
      expect(screen.getByText('Could not save: DynamoDB internal error')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
  });

  test('after an ambiguous replay succeeds, the next edited save advances from the refreshed version', async () => {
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
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });

    // The mutation fails ambiguously; the draft and its record survive.
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: network timeout')).toBeInTheDocument();
    });
    expect(capturedCreateInputs).toHaveLength(1);

    // The parent's refresh lands the bumped version. The unchanged failed
    // sale replays its frozen (key-1, v3) - never the refetched v5.
    base.rerender(sectionElement(makeEvent({ version: 5 }), { allocations: OPEN_ALLOCATIONS }, base.onChanged));
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });

    // The replay committed cleanly; the next EDITED sale is a new logical
    // write and advances from the refreshed version (v5), not the replayed
    // one (v3 + 1 = v4).
    await waitFor(() => {
      expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
    });
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '2' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      expectedEventVersion: 5,
      idempotencyKey: 'test-idempotency-key-2',
    });
  });

  test('a mutation result carrying a GraphQL error fails the save and keeps the draft', async () => {
    const user = userEvent.setup();
    deskMutation.active = true;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      return { data: undefined, error: new Error('version conflict') };
    };

    const { onChanged } = renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    expect(await screen.findByText('Could not save: version conflict')).toBeInTheDocument();
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('1');
    expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeEnabled();
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
    });
  });

  test('a bare non-Error rejection still reports the plain failure message', async () => {
    const user = userEvent.setup();
    // A transport can reject with a bare value; the save message must not
    // depend on the rejection being an Error instance. getErrorMessage
    // surfaces a bare string verbatim.
    deskMutation.active = true;
    deskMutation.run = async (input: Record<string, unknown>) => {
      capturedCreateInputs.push(input);
      throw 'the transport exploded';
    };

    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    expect(await screen.findByText('Could not save: the transport exploded')).toBeInTheDocument();
  });

  test('a failed save says "Could not save", never "No sales were saved"', async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'offline')],
    );
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    expect(await screen.findByText('Could not save: offline')).toBeInTheDocument();
    expect(screen.queryByText(/No sales were saved/)).not.toBeInTheDocument();
    // The sale stays in the draft for a retry.
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('1');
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
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    expect(await screen.findByText('Could not save: offline')).toBeInTheDocument();

    // The dismissible error channel closes on its own button...
    const alert = screen.getByRole('alert');
    await user.click(within(alert).getByRole('button'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    // ...and the draft survives for the retry, which lands.
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('1');
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    // The success that clears the draft settles after the request was
    // captured, so the cleared cell must be waited for.
    await waitFor(() => {
      expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
    });
  });

  test('fixing an invalid cell clears the validation alert with no latched batch error', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: 'abc' } });
    expect(
      screen.getByText('Quantity for Cookie must be a whole number from 0 to 1,000,000.'),
    ).toBeInTheDocument();

    // Save with the invalid cell: the live refusal re-renders, never latches
    // into the dismissible batch-error channel.
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    expect(
      screen.getByText('Quantity for Cookie must be a whole number from 0 to 1,000,000.'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Could not save/)).not.toBeInTheDocument();

    // Fixing the cell clears the alert with no further Save click.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('the empty-batch hint shows on Save and clears on edit or mode switch', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    // Nothing entered: Save refuses the empty sale with the hint.
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    expect(
      await screen.findByText('Enter a quantity of at least 1 for at least one product.'),
    ).toBeInTheDocument();

    // Any edit clears it...
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    expect(
      screen.queryByText('Enter a quantity of at least 1 for at least one product.'),
    ).not.toBeInTheDocument();

    // ...and so does a mode switch: the empty tallied draft refuses again.
    await selectMode(user, 'Record Tallied Totals');
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    expect(
      await screen.findByText('Enter a quantity of at least 1 for at least one product.'),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    expect(
      screen.queryByText('Enter a quantity of at least 1 for at least one product.'),
    ).not.toBeInTheDocument();
  });

  test('a pending save disables the mode cards, the panel save, and the section write buttons', async () => {
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const onChanged = vi.fn(() => refreshGate);
    renderSection(
      { allocations: OPEN_ALLOCATIONS, sales: [makeSale()] },
      [capturingCreateSaleMock()],
      onChanged,
    );
    await selectMode(userEvent.setup(), 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });

    // Clicking Save latches the busy gate synchronously, before the first
    // mutation resolves: the panel's own Save and mode cards are shut.
    fireEvent.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Record Tallied Totals' })).toBeDisabled();

    // The save's mutation lands and the panel holds the gate through its
    // pending async refresh; the section's writes are gated by the panel's
    // busy flag (batchBusy via onBusyChange).
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeDisabled();
      expect(screen.getByRole('button', { name: 'Record Individual Sales' })).toBeDisabled();
      expect(screen.getByRole('button', { name: /^Correct$/ })).toBeDisabled();
      expect(screen.getByRole('button', { name: /^Void$/ })).toBeDisabled();
    });

    // Releasing the refresh clears the gate everywhere.
    await act(async () => {
      releaseRefresh?.();
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeEnabled();
      expect(screen.getByRole('button', { name: 'Record Tallied Totals' })).toBeEnabled();
      expect(screen.getByRole('button', { name: /^Correct$/ })).toBeEnabled();
      expect(screen.getByRole('button', { name: /^Void$/ })).toBeEnabled();
    });
  });

  test('a Save click while the panel is busy is swallowed without a second save', async () => {
    const user = userEvent.setup();
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const onChanged = vi.fn(() => refreshGate);
    renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()], onChanged);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    // The save is busy through its pending refresh; the Save button is shut.
    await waitFor(() => {
      expect(onChanged).toHaveBeenCalledTimes(1);
      expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeDisabled();
    });

    // A click attempted while busy must not start a second save. (The
    // disabled attribute already blocks delivery - React never routes
    // synthetic clicks to a disabled button - so handleSubmit's busy gate is
    // defense-in-depth for states the DOM cannot express.)
    fireEvent.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    await act(async () => {
      releaseRefresh?.();
    });
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeEnabled();
    });
    expect(capturedCreateInputs).toHaveLength(1);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('switching the event under a mounted section remounts the panel and resets the desk', async () => {
    const user = userEvent.setup();
    const base = renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()]);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '2' } });

    // The pathless layout route swaps :showAndSellId under the mounted
    // section; the per-event panel key forces a clean remount: the fresh
    // panel lands on the unselected mode choice with no draft behind it.
    base.rerender(sectionElement(makeEvent({ showAndSellId: 'ss-2', version: 9 }), { allocations: OPEN_ALLOCATIONS }));
    expect(
      screen.getByText('Pick Record Tallied Totals or Record Individual Sales above to open the entry form.'),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Qty for Cookie')).not.toBeInTheDocument();

    // The fresh panel targets the new event at its own version.
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(1);
    });
    expect(capturedCreateInputs[0]).toMatchObject({
      showAndSellId: 'ss-2',
      expectedEventVersion: 9,
      idempotencyKey: 'test-idempotency-key-1',
    });
  });

  test('unmounting mid-save still refreshes the parent once the committed sale lands', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(75), capturingCreateSaleMock()],
    );
    await selectMode(userEvent.setup(), 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    // The mutation is in flight when the panel unmounts.
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    // The committed sale still refreshes the parent exactly once.
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(capturedCreateInputs).toHaveLength(1);
  });

  test('unmounting after the last mutation lands refreshes the parent for the committed sale', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(75)],
    );
    await selectMode(userEvent.setup(), 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  test('unmounting on a failed save leaves the parent dataset alone', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [saleErrorMock(CREATE_SHOW_AND_SELL_SALE, 'offline', 75)],
    );
    await selectMode(userEvent.setup(), 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    // Nothing committed: the unmounted panel must not ask for a refresh.
    expect(onChanged).not.toHaveBeenCalled();
  });

  test('unmounting while the post-save refresh is pending leaves no panel state behind', async () => {
    let releaseRefresh: (() => void) | undefined;
    const refreshGate = new Promise<void>((resolve) => {
      releaseRefresh = resolve;
    });
    const onChanged = vi.fn(() => refreshGate);
    const { unmount } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock()],
      onChanged,
    );
    await selectMode(userEvent.setup(), 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    // The save committed and the refresh is in flight; unmount before it settles.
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

    // The individual sale fails ambiguously: its (key-1, v3) record is
    // preserved for an exact replay.
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    });

    // A clean tallied commit resets ONLY the tallied draft and the 'tallied'
    // attempt record - the individual record must survive.
    await selectMode(user, 'Record Tallied Totals');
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

    // Back in Individual mode the failed sale survived; the event version has
    // moved on, but the unchanged retry still replays the frozen (key-1, v3)
    // pair - never the refetched version.
    await selectMode(user, 'Record Individual Sales');
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('1');
    base.rerender(sectionElement(makeEvent({ version: 9 }), { allocations: OPEN_ALLOCATIONS }, base.onChanged));
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
    // The replayed commit resolves after the request was captured, so the
    // cleared draft must be waited for.
    await waitFor(() => {
      expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
    });
  });

  test('both modes preserve their own frozen pairs: a clean commit of one leaves the other replayable', async () => {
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

    // A tallied save fails ambiguously first: its 'tallied' record is
    // preserved.
    await selectMode(user, 'Record Tallied Totals');
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '5' } });
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    });

    // An individual sale then fails ambiguously too: its record is preserved.
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '2' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    });

    // The tallied record survived the individual attempt: switching back and
    // saving replays its frozen (key-1, v3).
    await selectMode(user, 'Record Tallied Totals');
    expect(screen.getByLabelText('Qty sold for Cookie')).toHaveValue('1');
    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(3);
    });
    expect(capturedCreateInputs[2]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });

    // And the individual record survived the tallied cleanup: its own retry
    // replays its frozen (key-2, v3).
    await selectMode(user, 'Record Individual Sales');
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('2');
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(4);
    });
    expect(capturedCreateInputs[3]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-2',
    });
  });

  test('a rejecting onChanged surfaces a user-facing error instead of an unhandled rejection', async () => {
    const user = userEvent.setup();
    const onChanged = vi.fn(() => Promise.reject(new Error('refresh exploded')));
    renderSection({ allocations: OPEN_ALLOCATIONS }, [capturingCreateSaleMock()], onChanged);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));

    // The sale committed; the refresh rejected. The panel turns the rejection
    // into the dismissible batch error instead of letting it escape as an
    // unhandled promise rejection.
    expect(
      await screen.findByText(
        'Saved, but refreshing the event failed. Refresh before retrying: refresh exploded',
      ),
    ).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: /^Save Sale$/ })).toBeEnabled();
    // The clean save still reset the draft.
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');
  });

  test('an unmounted panel swallows a rejecting refresh without an unhandled rejection', async () => {
    const { unmount, onChanged } = renderSection(
      { allocations: OPEN_ALLOCATIONS },
      [capturingCreateSaleMock(75)],
      vi.fn(() => Promise.reject(new Error('refresh exploded'))),
    );
    await selectMode(userEvent.setup(), 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    fireEvent.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    unmount();
    await new Promise((resolve) => setTimeout(resolve, 250));

    // The committed sale still notified the parent exactly once; the
    // rejection was swallowed by the unmounted branch's catch.
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(capturedCreateInputs).toHaveLength(1);
  });
});

/** The allocation gate: a mode refuses live when a product's entered units
 * exceed its OPEN allocation, blocks Save, and skips the gate entirely on
 * finalized-event reopens (where the Left column's premise no longer holds). */
describe('EventSalesSection quick entry — allocation gate', () => {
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
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '4' } });

    expect(
      screen.getByText('Cookie: entered 4 units but only 3 remain in the open allocation.'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    expect(capturedCreateInputs).toHaveLength(0);
  });

  test('tallied mode refuses over-allocation live and blocks Save', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: [makeAllocation({ allocatedQty: 3, remainingQty: 3 })] }, []);
    await selectMode(user, 'Record Tallied Totals');

    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '4' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '20.00' } });

    expect(
      screen.getByText('Cookie: entered 4 units but only 3 remain in the open allocation.'),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^Save Tallied Totals$/ }));
    expect(capturedCreateInputs).toHaveLength(0);
  });

  test("a finalized-event reopen shows the em-dash Left column and skips the allocation gate", async () => {
    const user = userEvent.setup();
    const { onChanged } = renderSection(
      {
        event: makeEvent({ status: 'REOPENED', effectiveStatus: 'REOPENED', latestFinalizationId: 'fin-1' }),
        allocations: [makeAllocation({ status: 'OPEN', remainingQty: 0 })],
      },
      [capturingCreateSaleMock()],
    );
    await selectMode(user, 'Record Individual Sales');

    // The stale allocation no longer gates entry post-finalization, and the
    // Left column shows em dashes instead of remaining counts.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '9' } });
    expect(screen.queryByText(/remain in the open allocation/)).not.toBeInTheDocument();
    expect(within(productTable('individual')).getAllByText('—')).toHaveLength(2);

    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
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

  test('the panel hides for an event with no catalog products', () => {
    renderSection({ catalogProducts: [] });
    expect(screen.queryByRole('button', { name: 'Record Individual Sales' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Record Tallied Totals' })).not.toBeInTheDocument();
    expect(screen.getByText('No sales recorded yet.')).toBeInTheDocument();
  });
});

/** Regression coverage for the `ocr review` findings fixed on this branch:
 * the focus-aware 0 / 0.00 placeholder (Backspace never snaps the placeholder
 * back in front of the cursor), the unused-option + Add Payment gate, the
 * $0-remaining Fill disable, the hidden-allocation-filter stranding guard,
 * Clear dropping the preserved individual attempt slot, and the exact-replay
 * bypass of the allocation overflow gate after a refreshed drain. */
describe('EventSalesSection quick entry — review regressions', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    idempotencyKeyState.count = 0;
    capturedCreateInputs = [];
    deskMutation.active = false;
    deskMutation.run = undefined;
  });

  test('Backspace in a focused qty cell never snaps back to the 0 placeholder', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    const input = screen.getByLabelText('Qty for Cookie') as HTMLInputElement;
    expect(input).toHaveValue('0');

    // Focus yields the placeholder: the focused cell shows its raw '' value.
    await user.click(input);
    expect(input).toHaveValue('');

    // Typing from empty never prepends the placeholder: "25", not "250"/"025".
    await user.keyboard('25');
    expect(input).toHaveValue('25');

    // Clearing with Backspace stays empty - no snap-back to "0" mid-edit.
    await user.keyboard('{Backspace}{Backspace}');
    expect(input).toHaveValue('');

    // Blurring the empty cell restores the muted 0 placeholder.
    await user.tab();
    expect(input).toHaveValue('0');
  });

  test('Backspace in a focused split-leg amount never snaps back to 0.00', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '9' } });
    await user.click(screen.getByRole('button', { name: 'Split payment' }));

    const amount = screen.getByLabelText('Payment 1 Amount') as HTMLInputElement;
    expect(amount).toHaveValue('0.00');

    await user.click(amount);
    expect(amount).toHaveValue('');
    await user.keyboard('15.00');
    expect(amount).toHaveValue('15.00');

    await user.keyboard('{Backspace}{Backspace}{Backspace}{Backspace}{Backspace}');
    expect(amount).toHaveValue('');

    await user.tab();
    expect(amount).toHaveValue('0.00');
  });

  test('Backspace in a focused tallied amount never snaps back to 0.00', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Tallied Totals');

    const amount = screen.getByLabelText('Amount for Cash') as HTMLInputElement;
    expect(amount).toHaveValue('0.00');

    await user.click(amount);
    expect(amount).toHaveValue('');
    await user.keyboard('15.00');
    expect(amount).toHaveValue('15.00');

    await user.keyboard('{Backspace}{Backspace}{Backspace}{Backspace}{Backspace}');
    expect(amount).toHaveValue('');

    await user.tab();
    expect(amount).toHaveValue('0.00');
  });

  test('+ Add Payment stays available when a duplicate method frees an unused option', async () => {
    const user = userEvent.setup();
    renderSection({ unitPaymentMethods: BUILT_IN_ONLY_METHODS, allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');

    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '9' } });
    await user.click(screen.getByRole('button', { name: 'Split payment' }));
    // [Cash, Check]; Add Payment grows the third leg onto Other - every option used.
    await user.click(screen.getByRole('button', { name: 'Add payment' }));
    expect(screen.queryByRole('button', { name: 'Add payment' })).not.toBeInTheDocument();

    // Changing leg 2 (Check) to Cash frees the Check option again.
    await selectPaymentIn(user, document.body, 'Payment 2 Method', 'Cash');
    expect(screen.getByRole('button', { name: 'Add payment' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Add payment' }));
    expect(screen.getByRole('combobox', { name: 'Payment 4 Method' })).toHaveTextContent('Check');
  });

  test('the tallied Fill button is disabled at $0 remaining and never overwrites an amount', async () => {
    const user = userEvent.setup();
    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Tallied Totals');

    // Empty tally: $0 remains, so Fill is disabled.
    expect(screen.getByRole('button', { name: 'Fill remaining for Cash' })).toBeDisabled();

    // A $10.00 sale covered by $10.00 Cash is balanced: $0 remains, Fill disabled.
    fireEvent.change(screen.getByLabelText('Qty sold for Cookie'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '10.00' } });
    expect(screen.getByText('Balanced')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fill remaining for Cash' })).toBeDisabled();

    // Over-allocated ($12.00 against $10.00): still nothing left to fill.
    fireEvent.change(screen.getByLabelText('Amount for Cash'), { target: { value: '12.00' } });
    expect(screen.getByText('Over by $2.00')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fill remaining for Cash' })).toBeDisabled();

    // A click on the disabled Fill cannot overwrite the entered amount.
    fireEvent.click(screen.getByRole('button', { name: 'Fill remaining for Cash' }));
    expect(screen.getByLabelText('Amount for Cash')).toHaveValue('12.00');
  });

  test('a hidden At Booth filter cannot strand products when the allocation drains to 0', async () => {
    const user = userEvent.setup();
    const boothEvent = makeEvent({ productIds: PECATONICA_PRODUCTS.map((product) => product.productId) });
    const base = renderSection(
      { allocations: PECATONICA_ALLOCATIONS, catalogProducts: PECATONICA_PRODUCTS, event: boothEvent },
      [capturingCreateSaleMock()],
    );
    await selectMode(user, 'Record Individual Sales');

    // Partial allocation: the chips render and At Booth narrows to the 12 allocated.
    await user.click(screen.getByRole('button', { name: /At Booth/ }));
    expect(within(productTable('individual')).getAllByRole('row')).toHaveLength(13);

    // A refresh drains every allocation to 0: the chips hide (no longer partial),
    // but the stale At Booth selection must not strand the products.
    const drained = PECATONICA_PRODUCTS.map((product) =>
      makeAllocation({
        productId: product.productId,
        productName: product.productName,
        status: 'OPEN',
        allocatedQty: 12,
        soldQty: 12,
        releasedQty: 0,
        remainingQty: 0,
      }),
    );
    base.rerender(sectionElement(boothEvent, { allocations: drained, catalogProducts: PECATONICA_PRODUCTS }));

    expect(screen.queryByRole('button', { name: /At Booth/ })).not.toBeInTheDocument();
    expect(within(productTable('individual')).getAllByRole('row')).toHaveLength(25);
  });

  test('Clear deletes the preserved individual attempt slot so a re-entered identical sale mints a fresh key', async () => {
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

    renderSection({ allocations: OPEN_ALLOCATIONS }, []);
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    });
    expect(capturedCreateInputs[0].idempotencyKey).toBe('test-idempotency-key-1');

    // Clear abandons the timed-out draft AND its preserved attempt slot.
    await user.click(screen.getByRole('button', { name: /^Clear$/ }));
    expect(screen.getByLabelText('Qty for Cookie')).toHaveValue('0');

    // Re-entering the identical sale mints a FRESH key, never a replay of key-1.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '1' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1].idempotencyKey).toBe('test-idempotency-key-2');
  });

  test('an exact replay passes a refreshed over-allocation; an edit re-engages the gate', async () => {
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

    // The booth holds exactly 2 Cookies; the 2-unit sale times out ambiguously.
    const twoRemaining = [makeAllocation({ productId: 'prod-1', productName: 'Cookie', allocatedQty: 2, remainingQty: 2 })];
    const base = renderSection({ allocations: twoRemaining }, []);
    await selectMode(user, 'Record Individual Sales');
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '2' } });
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(screen.getByText('Could not save: ambiguous timeout')).toBeInTheDocument();
    });

    // The refresh drains the allocation to 0 and bumps the event version.
    const drained = [makeAllocation({ productId: 'prod-1', productName: 'Cookie', allocatedQty: 2, remainingQty: 0 })];
    base.rerender(sectionElement(makeEvent({ version: 5 }), { allocations: drained }));

    // Editing to 3 units is NOT an exact replay: the overflow gate re-engages.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '3' } });
    expect(screen.getByText('Cookie: entered 3 units but only 0 remain in the open allocation.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    expect(capturedCreateInputs).toHaveLength(1); // blocked: no second mutation

    // Restoring the exact 2-unit draft IS the preserved replay: the frozen
    // (key-1, v3) pair commits past the drained allocation.
    fireEvent.change(screen.getByLabelText('Qty for Cookie'), { target: { value: '2' } });
    expect(screen.queryByText(/remain in the open allocation/)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Save Sale$/ }));
    await waitFor(() => {
      expect(capturedCreateInputs).toHaveLength(2);
    });
    expect(capturedCreateInputs[1]).toMatchObject({
      expectedEventVersion: 3,
      idempotencyKey: 'test-idempotency-key-1',
    });
  });
});
