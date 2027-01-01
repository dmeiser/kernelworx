/**
 * Pure math helpers for the Show & Sell Sales Desk (PR 2: first-class split
 * payments and the rebuilt Sales Desk).
 *
 * The row draft field is named `qtys` (per the Sales Desk UX spec); it is
 * not a dictionary word.
 * cspell:ignore qtys
 *
 * Zero React/Apollo dependencies: every function takes plain data shaped
 * like the `Gql*` dataset fragments and returns plain data, so
 * `tests/lib/salesDeskMath.test.ts` can cover the arithmetic and the
 * pre-validation without a GraphQL runtime. The input interfaces are
 * structural subsets of the schema types, so the generated dataset types
 * (`GqlShowAndSellSaleLineInput` and `GqlSalePaymentInput`) assign to them
 * without casts.
 *
 * Two entry modes feed one planned-sale shape (`DeskSaleEntry`):
 * - Record Individual Sales: one ledger row per customer sale. A row with
 *   a single payment leg auto-covers 100% of the row total; a split row's
 *   positive legs must sum to the row total exactly.
 * - Record Tallied Totals: Products Sold quantities plus Payments
 *   Collected dollar amounts, saved as one walk-up sale.
 *
 * Both builders answer on TWO error channels so the panel never flashes
 * missing-details complaints on a keystroke:
 * - `liveError`: only immediate impossible-input errors (invalid quantity
 *   or dollar text, a duplicate payment method on one sale, a zero-total
 *   sale, Other details over the 500-char cap, the 50-line / 10-payment
 *   backend caps, and - while the event is pre-finalized - aggregate
 *   allocation overflow).
 * - `submitError`: everything checked when Save is clicked, `liveError`
 *   first, then missing Other Payment Details, then split-payment balance
 *   mismatches (individual mode), then the empty-batch refusal.
 * `error` mirrors `submitError`, so `plan.error === null` still means the
 * batch is 100% ready to submit.
 *
 * `sales` always lists the entries the valid draft produces (even when an
 * error is non-null, so the panel can still show live totals); a non-null
 * `submitError` means the batch must not be submitted regardless.
 */

import { formatCents } from './money';

/** The largest quantity a quick-entry cell accepts (mirrors the backend MAX_SALE_QTY). */
export const MAX_DESK_SALE_QTY = 1_000_000;

/** The longest Other Payment Details text a quick-entry sale accepts (mirrors the backend MAX_REASON_LEN). */
export const MAX_OTHER_DETAILS_LENGTH = 500;

/** The most line items one quick-entry sale may carry (mirrors the backend MAX_SALE_LINES). */
export const MAX_DESK_SALE_LINES = 50;

/** The most payment legs one quick-entry sale may carry (mirrors the backend MAX_SALE_PAYMENTS). */
export const MAX_DESK_SALE_PAYMENTS = 10;

/** The refusal for a planned sale carrying more lines than the backend accepts per sale. */
export const DESK_SALE_LINES_EXCEEDED_MESSAGE = `A sale is limited to ${MAX_DESK_SALE_LINES} lines.`;

/** The refusal for a planned sale carrying more payment legs than the backend accepts per sale. */
export const DESK_SALE_PAYMENTS_EXCEEDED_MESSAGE = `A sale is limited to ${MAX_DESK_SALE_PAYMENTS} payments.`;

/** The payment code of the free-text "Other" built-in method; always the last option/column. */
export const OTHER_PAYMENT_CODE = 'OTHER';

/** The refusal for a batch that holds no sale with at least one unit. */
export const EMPTY_DESK_BATCH_MESSAGE = 'Enter a quantity of at least 1 for at least one product.';

/** The refusal for a sale that carries units but totals $0.00 (every product priced at zero). */
export const ZERO_TOTAL_SALE_MESSAGE = 'A sale with units must have a total greater than $0.00.';

/** The Other-details refusal shared by both modes and the correction dialog. */
const OTHER_DETAILS_BLANK_MESSAGE = 'Other Payment Details must be non-blank text.';

/** A whole-number quantity cell: digits only, no sign, no fraction, no junk. */
const QUANTITY_PATTERN = /^\d+$/;

/**
 * The accepted dollar-amount shape: an optional leading `$`, then either a
 * whole number with an optional 1-2 digit fraction, or a bare fraction.
 * Anchored: no sign, no commas, no junk, no bare trailing dot.
 */
const DOLLAR_PATTERN = /^\$?(?:\d+(?:\.\d{1,2})?|\.\d{1,2})$/;

/** One catalog product as the Sales Desk sees it (structural subset of `Product`). */
export interface DeskProduct {
  productId: string;
  productName: string;
  priceCents: number;
}

/** One of the unit's payment methods as the dataset summarizes it (structural subset). */
export interface DeskPaymentMethod {
  paymentMethodId: string;
  displayName: string;
  isBuiltIn: boolean;
  isActive: boolean;
}

/** One selectable payment option: the submitted `paymentMethodCode` and its grid label. */
export interface DeskPaymentOption {
  code: string;
  label: string;
}

/** One product line of a planned sale (structural subset of `GqlShowAndSellSaleLineInput`). */
export interface DeskSaleLineInput {
  productId: string;
  immediateQty: number;
}

/** One payment leg of a planned sale (structural subset of `GqlSalePaymentInput`). */
export interface DeskSalePaymentInput {
  paymentMethodCode: string;
  amountCents: number;
  otherDetails: string | null;
}

/** One planned walk-up sale: a ledger row (individual) or the tally grid (tallied). */
export interface DeskSaleEntry {
  /** Draft group key: `'tallied'` for Record Tallied Totals, or `row.rowId` for Record Individual Sales. */
  groupKey: string;
  lineItems: DeskSaleLineInput[];
  payments: DeskSalePaymentInput[];
  totalCents: number;
}

/** The live per-product and per-method sums of a draft, in units and cents. */
export interface DeskTotals {
  /** Units entered per productId across the whole draft. */
  totalsByProduct: Record<string, number>;
  /** Cents per payment code across the whole draft. */
  totalsByMethod: Record<string, number>;
  /** The cents sum of every entered unit at its product's price. */
  grandTotalCents: number;
  /** The unit sum of every product. */
  totalUnits: number;
}

/** What a plan builder returns: the planned sales, the live totals, and the two error channels. */
export interface DeskSalesPlan extends DeskTotals {
  sales: DeskSaleEntry[];
  /** Immediate impossible-input refusals (shown while the user types). */
  liveError: string | null;
  /** Every refusal checked when Save is clicked. */
  submitError: string | null;
  /** Alias of `submitError`: `null` means the batch is 100% ready to submit. */
  error: string | null;
}

/** One payment leg's raw draft as the user typed it. */
export interface DeskPaymentLegDraft {
  legId: string;
  paymentCode: string;
  /** Raw dollar text used when the row has 2+ legs (split mode). Ignored in 1-leg mode where the single leg auto-covers 100% of rowTotalCents. */
  amountRaw: string;
  otherDetails: string;
}

/** One Record Individual Sales ledger row's raw draft. */
export interface DeskIndividualRowDraft {
  rowId: string;
  qtys: Record<string, string>;
  payments: DeskPaymentLegDraft[];
}

/** The Record Tallied Totals draft: product quantities, payment dollar amounts, and Other details. */
export interface DeskTalliedDraft {
  /** Product id -> raw quantity text. */
  productQtys: Record<string, string>;
  /** Payment code -> raw dollar amount text. */
  paymentAmounts: Record<string, string>;
  /** Free-text details when the OTHER payment method has a positive amount. */
  otherDetails: string;
}

/** The Record Tallied Totals plan: the desk plan plus the payment-balance figures. */
export interface DeskTalliedPlan extends DeskSalesPlan {
  /** Sum of valid entered payment amounts, in cents. */
  paymentsTotalCents: number;
  /** grandTotalCents - paymentsTotalCents (0 when balanced, >0 remaining to allocate, <0 over-allocated). */
  remainingPaymentCents: number;
  /** True when the OTHER payment method has a positive dollar amount. */
  hasOtherPayment: boolean;
}

/** One recorded sale's payment leg as the display layers (cards, printable sheets) see it. */
export interface SalePaymentDisplay {
  methodCode: string;
  displayName: string;
  otherDetails?: string | null;
  amountCents: number;
}

/**
 * The payment options in Booth-Sheet order: Cash, Check, the unit's active
 * custom methods in dataset order, and Other LAST. Inactive custom methods
 * are not selectable for new sales.
 */
export const orderSalesPaymentOptions = (methods: DeskPaymentMethod[]): DeskPaymentOption[] => {
  const customs = methods
    .filter((method) => !method.isBuiltIn && method.isActive)
    .map((method) => ({ code: method.paymentMethodId, label: method.displayName }));
  return [
    { code: 'CASH', label: 'Cash' },
    { code: 'CHECK', label: 'Check' },
    ...customs,
    { code: OTHER_PAYMENT_CODE, label: 'Other' },
  ];
};

/**
 * Parses a raw quantity cell: 0 when blank (a blank cell sells nothing),
 * null when the text is not a whole number within 0..MAX_DESK_SALE_QTY,
 * and the number otherwise. "0" itself parses to 0 and sells nothing.
 */
export const parseDeskQuantity = (raw: string): number | null => {
  const text = raw.trim();
  if (text === '') {
    return 0;
  }
  if (!QUANTITY_PATTERN.test(text)) {
    return null;
  }
  const value = Number(text);
  if (!Number.isSafeInteger(value) || value > MAX_DESK_SALE_QTY) {
    return null;
  }
  return value;
};

/** The whole and fraction digit groups of a pattern-matched dollar text, `$` stripped. */
const dollarDigitGroups = (text: string): { whole: number; fraction: string } => {
  const withoutCurrency = text.replace(/^\$/, '');
  const dot = withoutCurrency.indexOf('.');
  const wholeDigits = dot === -1 ? withoutCurrency : withoutCurrency.slice(0, dot);
  const fractionDigits = (dot === -1 ? '' : withoutCurrency.slice(dot + 1)).padEnd(2, '0');
  return { whole: wholeDigits === '' ? 0 : Number(wholeDigits), fraction: fractionDigits };
};

/**
 * Parses a raw dollar-amount cell into integer cents with pure string
 * integer math (never `Math.round(Number(raw) * 100)`): an optional
 * leading `$`, digits with an optional 1-2 digit fraction, or a bare
 * fraction. Blank contributes 0 cents; anything else that is not a
 * non-negative amount is null. There is deliberately no dollar cap -
 * only the safe-integer ceiling refuses - so large totals behave
 * identically across the single-leg, split-leg, Fill-remaining, and
 * backend paths.
 */
export const parseDollarAmountToCents = (raw: string): number | null => {
  const text = raw.trim();
  if (text === '') {
    return 0;
  }
  if (!DOLLAR_PATTERN.test(text)) {
    return null;
  }
  const { whole, fraction } = dollarDigitGroups(text);
  const cents = whole * 100 + Number(fraction);
  if (!Number.isSafeInteger(cents)) {
    return null;
  }
  return cents;
};

/**
 * Formats integer cents for pre-filling a dollar input: `2500` -> `"25.00"`,
 * `50` -> `"0.50"`, and 0 (or any non-finite/non-positive value) -> `""`,
 * so an empty cell stays empty instead of seeding a zero the user must
 * delete.
 */
export const formatCentsForInput = (cents: number): string => {
  if (!Number.isFinite(cents) || cents <= 0) {
    return '';
  }
  const dollars = Math.floor(cents / 100);
  const remainder = cents % 100;
  return `${dollars}.${String(remainder).padStart(2, '0')}`;
};

/**
 * Formats one sale's payment summary for recorded-sale cards and printable
 * sheets: a single leg shows just its method name (the exact existing
 * single-method wording, e.g. `"Cash"`), while 2+ legs list each method
 * with its amount joined by `" + "` (e.g. `"Cash $20.00 + Credit Card $25.00"`).
 * An empty leg list formats as the empty string.
 */
export const formatSalePaymentsSummary = (payments: ReadonlyArray<SalePaymentDisplay>): string => {
  if (payments.length === 0) {
    return '';
  }
  if (payments.length === 1) {
    return payments[0].displayName;
  }
  return payments.map((payment) => `${payment.displayName} ${formatCents(payment.amountCents)}`).join(' + ');
};

/** The trimmed Other details of the OTHER leg when it carries non-blank text, else null. */
export const collectOtherPaymentDetails = (payments: ReadonlyArray<SalePaymentDisplay>): string | null => {
  const other = payments.find((payment) => payment.methodCode === OTHER_PAYMENT_CODE);
  return other === undefined ? null : trimOrNull(other.otherDetails ?? '');
};

/** The trimmed text to submit, or null when blank. */
const trimOrNull = (raw: string): string | null => {
  const trimmed = raw.trim();
  return trimmed === '' ? null : trimmed;
};

/** One catalog product's quantity cell: its raw text parsed, or null when invalid. */
interface DeskQuantityCell {
  product: DeskProduct;
  qty: number | null;
}

/** The catalog's products with their parsed quantity cells, in catalog order. */
const quantityCells = (qtys: Record<string, string>, products: DeskProduct[]): DeskQuantityCell[] =>
  products.map((product) => ({ product, qty: parseDeskQuantity(qtys[product.productId] ?? '') }));

/** The quantity refusal naming the first invalid cell's product, or null when every cell parses. */
const invalidQuantityError = (cells: DeskQuantityCell[], prefix: string): string | null => {
  const invalid = cells.find((cell) => cell.qty === null);
  if (invalid === undefined) {
    return null;
  }
  return `${prefix}Quantity for ${invalid.product.productName} must be a whole number from 0 to ${MAX_DESK_SALE_QTY.toLocaleString('en-US')}.`;
};

/** A quantity cell that carries units, with the quantity narrowed to a number. */
interface DeskPositiveQuantity {
  product: DeskProduct;
  qty: number;
}

/** The cells that carry units, in catalog order. */
const positiveQuantities = (cells: DeskQuantityCell[]): DeskPositiveQuantity[] =>
  cells.flatMap((cell) => (cell.qty !== null && cell.qty > 0 ? [{ product: cell.product, qty: cell.qty }] : []));

/** The units state one draft (a ledger row or the tallied grid) resolves to. */
interface DeskQuantities {
  /** Sale line items, in catalog product order. */
  lineItems: DeskSaleLineInput[];
  /** Units entered per productId. */
  byProduct: Record<string, number>;
  /** The cents sum of every entered unit at its product's price. */
  totalCents: number;
  /** The unit sum of every entered cell. */
  totalUnits: number;
}

/** Rolls positive cells into line items, per-product units, cents, and units. */
const quantitiesFrom = (positive: DeskPositiveQuantity[]): DeskQuantities => {
  const byProduct: Record<string, number> = {};
  const lineItems: DeskSaleLineInput[] = [];
  let totalCents = 0;
  let totalUnits = 0;
  for (const cell of positive) {
    byProduct[cell.product.productId] = (byProduct[cell.product.productId] ?? 0) + cell.qty;
    lineItems.push({ productId: cell.product.productId, immediateQty: cell.qty });
    totalCents += cell.qty * cell.product.priceCents;
    totalUnits += cell.qty;
  }
  return { lineItems, byProduct, totalCents, totalUnits };
};

/** The Other-details refusal for one raw details text over the 500-char cap. */
const otherDetailsTooLong = (raw: string): string | null =>
  raw.trim().length > MAX_OTHER_DETAILS_LENGTH
    ? `Other Payment Details must be at most ${MAX_OTHER_DETAILS_LENGTH} characters.`
    : null;

/** The zero-total refusal: a sale's total must be strictly positive, or the sale is refused. */
const zeroTotalRefusal = (totalCents: number): string | null =>
  totalCents > 0 ? null : ZERO_TOTAL_SALE_MESSAGE;

/** One payment option's parsed dollar amount: null when the raw text is invalid. */
interface DeskPaymentCell {
  option: DeskPaymentOption;
  cents: number | null;
}

/** Parses every option's raw amount text, in option order. */
const paymentCells = (draft: DeskTalliedDraft, options: DeskPaymentOption[]): DeskPaymentCell[] =>
  options.map((option) => ({ option, cents: parseDollarAmountToCents(draft.paymentAmounts[option.code] ?? '') }));

/** The first option whose raw dollar text is invalid, named in the refusal. */
const invalidDollarError = (cells: DeskPaymentCell[]): string | null => {
  const invalid = cells.find((cell) => cell.cents === null);
  return invalid === undefined ? null : `Enter a valid dollar amount for ${invalid.option.label}.`;
};

/** The positive-amount options as payment legs, OTHER carrying the trimmed details. */
const positivePaymentLegs = (cells: DeskPaymentCell[], otherDetails: string): DeskSalePaymentInput[] =>
  cells.flatMap((cell) => {
    const cents = cell.cents;
    if (cents === null || cents <= 0) {
      return [];
    }
    return [
      {
        paymentMethodCode: cell.option.code,
        amountCents: cents,
        otherDetails: cell.option.code === OTHER_PAYMENT_CODE ? trimOrNull(otherDetails) : null,
      },
    ];
  });

/** The entered cents per payment code across the positive legs. */
const methodTotalsFor = (payments: DeskSalePaymentInput[]): Record<string, number> => {
  const totals: Record<string, number> = {};
  for (const payment of payments) {
    totals[payment.paymentMethodCode] = (totals[payment.paymentMethodCode] ?? 0) + payment.amountCents;
  }
  return totals;
};

/** The cents sum of the payment legs. */
const sumPayments = (payments: DeskSalePaymentInput[]): number =>
  payments.reduce((sum, payment) => sum + payment.amountCents, 0);

/** The tallied Other-details refusal: OTHER with a positive amount needs non-blank details. */
const talliedOtherDetailsError = (hasOtherPayment: boolean, otherDetails: string): string | null =>
  hasOtherPayment && trimOrNull(otherDetails) === null ? OTHER_DETAILS_BLANK_MESSAGE : null;

/** The tallied balance refusal: entered payments must equal the sales total. */
const talliedBalanceError = (paymentsTotalCents: number, grandTotalCents: number): string | null =>
  paymentsTotalCents === grandTotalCents
    ? null
    : `Payments (${formatCents(paymentsTotalCents)}) must equal Sales Total (${formatCents(grandTotalCents)}).`;

/** The tallied zero-total refusal: entered units whose sales total is $0.00 (a live error, not a save error). */
const talliedZeroTotalError = (quantities: DeskQuantities): string | null =>
  quantities.totalUnits > 0 ? zeroTotalRefusal(quantities.totalCents) : null;

/** The tallied sale entries: one walk-up sale, unless no unit was entered or the total refuses as zero. */
const talliedSales = (quantities: DeskQuantities, payments: DeskSalePaymentInput[]): DeskSaleEntry[] => {
  if (quantities.lineItems.length === 0 || talliedZeroTotalError(quantities) !== null) {
    return [];
  }
  return [{ groupKey: 'tallied', lineItems: quantities.lineItems, payments, totalCents: quantities.totalCents }];
};

/** The backend per-sale caps: 50 line items and 10 payment legs. */
const saleLimitRefusal = (entry: DeskSaleEntry): string | null => {
  if (entry.lineItems.length > MAX_DESK_SALE_LINES) {
    return DESK_SALE_LINES_EXCEEDED_MESSAGE;
  }
  if (entry.payments.length > MAX_DESK_SALE_PAYMENTS) {
    return DESK_SALE_PAYMENTS_EXCEEDED_MESSAGE;
  }
  return null;
};

/** One product's open-allocation remainingQty; a product with no entry has 0 remaining. */
const remainingFor = (remainingByProduct: Record<string, number>, productId: string): number => {
  const remaining = remainingByProduct[productId];
  return remaining === undefined ? 0 : remaining;
};

/** The aggregate-overflow refusal: the product, the units entered, and the allocation left. */
const allocationOverflowMessage = (productName: string, entered: number, remaining: number): string =>
  `${productName}: entered ${entered} ${entered === 1 ? 'unit' : 'units'} but only ${remaining} remain in the open allocation.`;

/** The first product whose batch-wide aggregate quantity exceeds its open allocation. */
const allocationOverflow = (
  totalsByProduct: Record<string, number>,
  remainingByProduct: Record<string, number>,
  products: DeskProduct[],
): string | null => {
  for (const product of products) {
    const entered = totalsByProduct[product.productId] ?? 0;
    const remaining = remainingFor(remainingByProduct, product.productId);
    if (entered > remaining) {
      return allocationOverflowMessage(product.productName, entered, remaining);
    }
  }
  return null;
};

/** The allocation refusal while the event is pre-finalized; post-finalized events bypass it. */
const allocationRefusal = (
  totalsByProduct: Record<string, number>,
  products: DeskProduct[],
  remainingByProduct: Record<string, number>,
  checkAllocations: boolean,
): string | null =>
  checkAllocations ? allocationOverflow(totalsByProduct, remainingByProduct, products) : null;

/** The first non-null refusal, or null when the batch passes every gate. */
const firstRefusal = (refusals: (string | null)[]): string | null =>
  refusals.find((refusal) => refusal !== null) ?? null;

/** The first non-null value `pick` produces across the items, or null. */
const firstMessage = <T>(items: ReadonlyArray<T>, pick: (item: T) => string | null): string | null => {
  for (const item of items) {
    const message = pick(item);
    if (message !== null) {
      return message;
    }
  }
  return null;
};

/** The parsed cents of every leg, or null when any leg's raw text is invalid. */
const parseLegsToCents = (legs: ReadonlyArray<DeskPaymentLegDraft>): number[] | null => {
  const cents: number[] = [];
  for (const leg of legs) {
    const parsed = parseDollarAmountToCents(leg.amountRaw);
    if (parsed === null) {
      return null;
    }
    cents.push(parsed);
  }
  return cents;
};

/** True when the legs reuse one payment code (the backend takes each method once per sale). */
const hasDuplicateLegCode = (legs: ReadonlyArray<DeskPaymentLegDraft>): boolean => {
  const seen = new Set<string>();
  for (const leg of legs) {
    if (seen.has(leg.paymentCode)) {
      return true;
    }
    seen.add(leg.paymentCode);
  }
  return false;
};

/** True when the leg's raw dollar text parses to a positive amount (invalid text counts as no money). */
const legCarriesMoney = (leg: DeskPaymentLegDraft): boolean => {
  const parsed = parseDollarAmountToCents(leg.amountRaw);
  return parsed !== null && parsed > 0;
};

/**
 * The first OTHER leg whose raw details text exceeds the 500-char cap.
 * In split mode only money-carrying OTHER legs are checked (a zero-amount
 * OTHER leg's details are not in play); in single-leg mode the leg's raw
 * amount is ignored (it auto-covers the row total), so every OTHER leg is
 * checked.
 */
const oversizedOtherDetailsError = (legs: ReadonlyArray<DeskPaymentLegDraft>, prefix: string): string | null => {
  const singleLeg = legs.length <= 1;
  const oversized = legs.find(
    (leg) =>
      leg.paymentCode === OTHER_PAYMENT_CODE &&
      (singleLeg || legCarriesMoney(leg)) &&
      leg.otherDetails.trim().length > MAX_OTHER_DETAILS_LENGTH,
  );
  return oversized === undefined
    ? null
    : `${prefix}Other Payment Details must be at most ${MAX_OTHER_DETAILS_LENGTH} characters.`;
};

/** One leg as a payment input: OTHER carries its trimmed details, every other method null. */
const legToPaymentInput = (leg: DeskPaymentLegDraft, amountCents: number): DeskSalePaymentInput => ({
  paymentMethodCode: leg.paymentCode,
  amountCents,
  otherDetails: leg.paymentCode === OTHER_PAYMENT_CODE ? trimOrNull(leg.otherDetails) : null,
});

/** The invalid-dollar refusal, which only applies once a sale splits into 2+ legs. */
const splitLegLiveError = (legs: ReadonlyArray<DeskPaymentLegDraft>, prefix: string): string | null => {
  if (legs.length <= 1) {
    return null;
  }
  return parseLegsToCents(legs) === null ? `${prefix}enter a valid dollar amount.` : null;
};

/**
 * The legs the duplicate-method and payments-cap checks see. In split mode
 * only the money-carrying (active) legs count: an inert blank or $0 leg is
 * never submitted, so its method code and its slot against the cap are not
 * in play (a split row of Cash $45.00 plus an idle blank Cash leg is one
 * Cash payment, not a duplicate, and one slot, not two). In single-leg mode
 * every leg counts, because the one leg auto-covers the row total whatever
 * its raw text says.
 */
const checkedLegs = (legs: ReadonlyArray<DeskPaymentLegDraft>): ReadonlyArray<DeskPaymentLegDraft> =>
  legs.length <= 1 ? legs : legs.filter(legCarriesMoney);

/** The tail refusals of one sale's legs: oversized OTHER details on every leg, then the payments cap on the checked legs. */
const legDetailsOrCapError = (
  legs: ReadonlyArray<DeskPaymentLegDraft>,
  checked: ReadonlyArray<DeskPaymentLegDraft>,
  prefix: string,
): string | null => {
  const detailsError = oversizedOtherDetailsError(legs, prefix);
  if (detailsError !== null) {
    return detailsError;
  }
  return checked.length > MAX_DESK_SALE_PAYMENTS ? DESK_SALE_PAYMENTS_EXCEEDED_MESSAGE : null;
};

/** The immediate-input refusals of one sale's legs, in check order. */
const legLiveError = (legs: ReadonlyArray<DeskPaymentLegDraft>, prefix: string): string | null => {
  const splitError = splitLegLiveError(legs, prefix);
  if (splitError !== null) {
    return splitError;
  }
  const checked = checkedLegs(legs);
  if (hasDuplicateLegCode(checked)) {
    return `${prefix}choose each payment method at most once.`;
  }
  return legDetailsOrCapError(legs, checked, prefix);
};

/** One leg paired with its parsed cents, for the positive-leg bookkeeping. */
interface DeskPositiveLeg {
  leg: DeskPaymentLegDraft;
  cents: number;
}

/** The blank-details refusal for a positive OTHER leg in a balanced split sale. */
const blankOtherLegError = (positive: DeskPositiveLeg[], prefix: string): string | null => {
  const blank = positive.find(
    (entry) => entry.leg.paymentCode === OTHER_PAYMENT_CODE && trimOrNull(entry.leg.otherDetails) === null,
  );
  return blank === undefined ? null : `${prefix}${OTHER_DETAILS_BLANK_MESSAGE}`;
};

/** The outcome of validating one sale's payment legs against its total. */
interface DeskLegsOutcome {
  /** The balanced payment legs to submit: empty unless the legs balance exactly. */
  payments: DeskSalePaymentInput[];
  /** True when the legs (with no duplicates and no invalid text) balance the total. */
  balanced: boolean;
  /** The immediate-input refusal: invalid text, duplicate method, oversized details, cap. */
  liveError: string | null;
  /** The save-time refusal: blank Other details or the balance mismatch. */
  submitError: string | null;
}

/** The balance refusal: the legs' sum must equal the sale's total exactly. */
const mismatchMessage = (sumCents: number, totalCents: number, prefix: string, totalLabel: string): string =>
  `${prefix}payments (${formatCents(sumCents)}) must match the ${totalLabel} (${formatCents(totalCents)}).`;

/** The single-leg outcome: the one method auto-covers 100% of the sale's total. */
const singleLegOutcome = (leg: DeskPaymentLegDraft, totalCents: number, prefix: string): DeskLegsOutcome => {
  const zeroTotal = zeroTotalRefusal(totalCents);
  if (zeroTotal !== null) {
    return { payments: [], balanced: false, liveError: zeroTotal, submitError: null };
  }
  const blankDetails = leg.paymentCode === OTHER_PAYMENT_CODE && trimOrNull(leg.otherDetails) === null;
  return {
    payments: [legToPaymentInput(leg, totalCents)],
    balanced: true,
    liveError: null,
    submitError: blankDetails ? `${prefix}${OTHER_DETAILS_BLANK_MESSAGE}` : null,
  };
};

/** The split (2+ leg) outcome: positive legs must sum to the total exactly. */
const splitLegOutcome = (
  legs: ReadonlyArray<DeskPaymentLegDraft>,
  totalCents: number,
  prefix: string,
  totalLabel: string,
): DeskLegsOutcome => {
  const zeroTotal = zeroTotalRefusal(totalCents);
  if (zeroTotal !== null) {
    return { payments: [], balanced: false, liveError: zeroTotal, submitError: null };
  }
  const cents = parseLegsToCents(legs) ?? [];
  const positive = legs
    .map((leg, index) => ({ leg, cents: cents[index] ?? 0 }))
    .filter((entry) => entry.cents > 0);
  const sumCents = positive.reduce((sum, entry) => sum + entry.cents, 0);
  if (sumCents !== totalCents) {
    return {
      payments: [],
      balanced: false,
      liveError: null,
      submitError: mismatchMessage(sumCents, totalCents, prefix, totalLabel),
    };
  }
  return {
    payments: positive.map((entry) => legToPaymentInput(entry.leg, entry.cents)),
    balanced: true,
    liveError: null,
    submitError: blankOtherLegError(positive, prefix),
  };
};

/**
 * The shared payment-leg validation for one sale: a single leg auto-covers
 * 100% of `totalCents` (its raw amount is ignored), while 2+ legs must be
 * valid, duplicate-free, and sum to `totalCents` exactly. `prefix` labels
 * the sale in the messages (`"Row 3: "` for ledger rows, `""` elsewhere)
 * and `totalLabel` names the total the mismatch message quotes (`"row total"`
 * or `"sale total"`).
 */
const validatePaymentLegs = (
  legs: ReadonlyArray<DeskPaymentLegDraft>,
  totalCents: number,
  prefix: string,
  totalLabel: string,
): DeskLegsOutcome => {
  const liveError = legLiveError(legs, prefix);
  if (liveError !== null) {
    return { payments: [], balanced: false, liveError, submitError: null };
  }
  const [onlyLeg] = legs;
  if (legs.length === 1 && onlyLeg !== undefined) {
    return singleLegOutcome(onlyLeg, totalCents, prefix);
  }
  return splitLegOutcome(legs, totalCents, prefix, totalLabel);
};

/**
 * The correction dialog's payment validation: the same leg rules as the
 * ledger rows, balanced against the sale's fixed total, with the live and
 * submit refusals merged into the one `error` the dialog shows on Save.
 */
export const validateCorrectionPayments = (
  legs: DeskPaymentLegDraft[],
  totalCents: number,
): { payments: DeskSalePaymentInput[]; error: string | null } => {
  const outcome = validatePaymentLegs(legs, totalCents, '', 'sale total');
  return { payments: outcome.payments, error: outcome.liveError ?? outcome.submitError };
};

/**
 * The entered cents per payment code across a split row's legs, each leg
 * parsed independently: an invalid sibling leg's text never wipes out a
 * valid sibling's live method chip (only its own cents are skipped).
 */
const methodCentsForLegs = (legs: ReadonlyArray<DeskPaymentLegDraft>): Map<string, number> => {
  const totals = new Map<string, number>();
  for (const leg of legs) {
    const amount = parseDollarAmountToCents(leg.amountRaw);
    if (amount !== null && amount > 0) {
      totals.set(leg.paymentCode, (totals.get(leg.paymentCode) ?? 0) + amount);
    }
  }
  return totals;
};

/** The row's per-method attribution: a single leg covers the row total; split legs their own amounts. */
const rowMethodCents = (row: DeskIndividualRowDraft, rowTotalCents: number): Map<string, number> => {
  const [onlyLeg] = row.payments;
  if (row.payments.length === 1 && onlyLeg !== undefined) {
    const totals = new Map<string, number>();
    totals.set(onlyLeg.paymentCode, rowTotalCents);
    return totals;
  }
  return methodCentsForLegs(row.payments);
};

/** One ledger row's fully parsed state: its sale (when ready) and its errors. */
interface DeskParsedRow {
  /** The planned sale, or null when the row carries no units or its legs do not balance. */
  entry: DeskSaleEntry | null;
  /** The row's units state (all zeros when no cell carries units). */
  quantities: DeskQuantities;
  /** The row's attributed cents per payment code for the live method chips. */
  methodCents: Map<string, number>;
  /** The immediate-input refusal (invalid text, duplicate method, oversized details). */
  liveError: string | null;
  /** The save-time refusal (missing Other details or the balance mismatch). */
  submitError: string | null;
}

/** Parses one ledger row: quantities, legs, and the row's sale entry when it is ready. */
const parseIndividualRow = (
  row: DeskIndividualRowDraft,
  products: DeskProduct[],
  rowNumber: number,
): DeskParsedRow => {
  const prefix = `Row ${rowNumber}: `;
  const qtyCells = quantityCells(row.qtys, products);
  const liveError = invalidQuantityError(qtyCells, prefix);
  const quantities = quantitiesFrom(positiveQuantities(qtyCells));
  if (quantities.totalUnits === 0) {
    return { entry: null, quantities, methodCents: new Map<string, number>(), liveError, submitError: null };
  }
  const outcome = validatePaymentLegs(row.payments, quantities.totalCents, prefix, 'row total');
  return {
    entry: outcome.balanced
      ? {
          groupKey: row.rowId,
          lineItems: quantities.lineItems,
          payments: outcome.payments,
          totalCents: quantities.totalCents,
        }
      : null,
    quantities,
    methodCents: rowMethodCents(row, quantities.totalCents),
    liveError: liveError ?? outcome.liveError,
    submitError: outcome.submitError,
  };
};

/** Merges one row's per-method cents into the batch totals. */
const mergeMethodCents = (totals: Record<string, number>, rowCents: Map<string, number>): void => {
  for (const [code, cents] of rowCents) {
    totals[code] = (totals[code] ?? 0) + cents;
  }
};

/** The batch totals across every parsed row. */
const aggregateRows = (parsed: DeskParsedRow[]): DeskTotals => {
  const totalsByProduct: Record<string, number> = {};
  const totalsByMethod: Record<string, number> = {};
  let grandTotalCents = 0;
  let totalUnits = 0;
  for (const row of parsed) {
    for (const [productId, qty] of Object.entries(row.quantities.byProduct)) {
      totalsByProduct[productId] = (totalsByProduct[productId] ?? 0) + qty;
    }
    mergeMethodCents(totalsByMethod, row.methodCents);
    grandTotalCents += row.quantities.totalCents;
    totalUnits += row.quantities.totalUnits;
  }
  return { totalsByProduct, totalsByMethod, grandTotalCents, totalUnits };
};

/** The 50-line refusal when ANY parsed row - balanced or not - carries more lines than the backend accepts. */
const parsedLinesExceededError = (parsed: DeskParsedRow[]): string | null =>
  parsed.some((row) => row.quantities.lineItems.length > MAX_DESK_SALE_LINES)
    ? DESK_SALE_LINES_EXCEEDED_MESSAGE
    : null;

/** The live refusals of the individual batch: first row error, then the line cap on every parsed row, then sale caps, then allocation. */
const individualLiveError = (
  parsed: DeskParsedRow[],
  sales: DeskSaleEntry[],
  totals: DeskTotals,
  products: DeskProduct[],
  remainingByProduct: Record<string, number>,
  checkAllocations: boolean,
): string | null =>
  firstMessage(parsed, (row) => row.liveError) ??
  parsedLinesExceededError(parsed) ??
  firstRefusal(sales.map(saleLimitRefusal)) ??
  allocationRefusal(totals.totalsByProduct, products, remainingByProduct, checkAllocations);

/** The save-time refusals of the individual batch: row submit errors, then the empty batch. */
const individualSubmitError = (parsed: DeskParsedRow[], liveError: string | null, totalUnits: number): string | null => {
  if (liveError !== null) {
    return liveError;
  }
  const rowError = firstMessage(parsed, (row) => row.submitError);
  return rowError ?? (totalUnits === 0 ? EMPTY_DESK_BATCH_MESSAGE : null);
};

/**
 * Plans the Record Individual Sales batch: one walk-up sale per ledger row
 * that carries units, with single-leg rows auto-covering their row total
 * and split rows requiring their positive legs to balance. Rows are
 * numbered 1-based in the messages; `totalsByMethod` attributes each
 * single-leg row's total to its method and each split row's valid positive
 * legs to their own methods, even while a row is unbalanced.
 */
export const buildIndividualSalesPlan = (
  rows: DeskIndividualRowDraft[],
  products: DeskProduct[],
  remainingByProduct: Record<string, number>,
  checkAllocations: boolean,
): DeskSalesPlan => {
  const parsed = rows.map((row, index) => parseIndividualRow(row, products, index + 1));
  const sales = parsed.flatMap((row) => (row.entry === null ? [] : [row.entry]));
  const totals = aggregateRows(parsed);
  const liveError = individualLiveError(parsed, sales, totals, products, remainingByProduct, checkAllocations);
  const submitError = individualSubmitError(parsed, liveError, totals.totalUnits);
  return { sales, ...totals, liveError, submitError, error: submitError };
};

/**
 * Plans the Record Tallied Totals batch: Products Sold quantities and
 * Payments Collected dollar amounts save as ONE walk-up sale (`groupKey`
 * `'tallied'`). The positive-amount payment options become the sale's legs
 * and must balance the sales total exactly; the Other method requires
 * non-blank details when it carries a positive amount, and its details
 * length cap is only checked while OTHER carries money. A draft whose
 * entered units total $0.00 (every product priced at zero) is refused in
 * `liveError` and produces no sale entry. `remainingPaymentCents` is
 * `grandTotalCents - paymentsTotalCents`: 0 balanced, positive still to
 * allocate, negative over-allocated.
 */
export const buildTalliedTotalsPlan = (
  draft: DeskTalliedDraft,
  products: DeskProduct[],
  options: DeskPaymentOption[],
  remainingByProduct: Record<string, number>,
  checkAllocations: boolean,
): DeskTalliedPlan => {
  const qtyCells = quantityCells(draft.productQtys, products);
  const quantities = quantitiesFrom(positiveQuantities(qtyCells));
  const cells = paymentCells(draft, options);
  const payments = positivePaymentLegs(cells, draft.otherDetails);
  const paymentsTotalCents = sumPayments(payments);
  const hasOtherPayment = payments.some((payment) => payment.paymentMethodCode === OTHER_PAYMENT_CODE);
  const sales = talliedSales(quantities, payments);
  const liveError = firstRefusal([
    invalidQuantityError(qtyCells, ''),
    invalidDollarError(cells),
    talliedZeroTotalError(quantities),
    hasOtherPayment ? otherDetailsTooLong(draft.otherDetails) : null,
    firstRefusal(sales.map(saleLimitRefusal)),
    allocationRefusal(quantities.byProduct, products, remainingByProduct, checkAllocations),
  ]);
  const submitError =
    liveError ??
    firstRefusal([
      quantities.totalUnits === 0 ? EMPTY_DESK_BATCH_MESSAGE : null,
      talliedOtherDetailsError(hasOtherPayment, draft.otherDetails),
      talliedBalanceError(paymentsTotalCents, quantities.totalCents),
    ]);
  return {
    sales,
    totalsByProduct: quantities.byProduct,
    totalsByMethod: methodTotalsFor(payments),
    grandTotalCents: quantities.totalCents,
    totalUnits: quantities.totalUnits,
    liveError,
    submitError,
    error: submitError,
    paymentsTotalCents,
    remainingPaymentCents: quantities.totalCents - paymentsTotalCents,
    hasOtherPayment,
  };
};