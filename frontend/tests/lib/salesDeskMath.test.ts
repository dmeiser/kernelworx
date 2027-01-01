/**
 * Tests for lib/salesDeskMath (Show & Sell Sales Desk, PR 2 rebuild).
 *
 * The draft field is named `qtys` (per the Sales Desk UX spec), the
 * inactive custom fixture is `pm-oldpay`, and the booth fixture town is
 * `pecatonica`; none is a dictionary word.
 * cspell:ignore qtys oldpay pecatonica
 *
 * Covers the payment-option ordering, the raw quantity parser, the integer-
 * cents dollar parser and its input formatter, the shared payment-summary
 * helpers, both plan builders (single-payment and multi-method split tallies,
 * the single-customer-sale builder with single-leg auto-total and balanced
 * split legs, the live-vs-submit error channel split, duplicate methods,
 * invalid text, Other-details rules, the zero-total sale refusal, the 50-line
 * and 10-payment caps, allocation overflow and its post-finalized bypass,
 * empty drafts), the catalog filtering helpers (search text, the At Booth
 * allocation filter, partial-allocation detection), and the correction-
 * dialog leg validator.
 */

import { describe, it, expect } from 'vitest';
import {
  buildIndividualSalePlan,
  buildTalliedTotalsPlan,
  collectOtherPaymentDetails,
  countAllocatedProducts,
  filterDeskProducts,
  formatCentsForInput,
  formatSalePaymentsSummary,
  hasPartialBoothAllocation,
  orderSalesPaymentOptions,
  parseDeskQuantity,
  parseDollarAmountToCents,
  validateCorrectionPayments,
  DESK_SALE_LINES_EXCEEDED_MESSAGE,
  DESK_SALE_PAYMENTS_EXCEEDED_MESSAGE,
  EMPTY_DESK_BATCH_MESSAGE,
  MAX_DESK_SALE_LINES,
  MAX_DESK_SALE_PAYMENTS,
  MAX_OTHER_DETAILS_LENGTH,
  OTHER_PAYMENT_CODE,
  ZERO_TOTAL_SALE_MESSAGE,
} from '../../src/lib/salesDeskMath';
import type {
  DeskIndividualSaleDraft,
  DeskPaymentLegDraft,
  DeskPaymentMethod,
  DeskProduct,
  DeskTalliedDraft,
  SalePaymentDisplay,
} from '../../src/lib/salesDeskMath';

/** The test catalog: Caramel Corn at $5.00 and Kettle Corn at $3.00. */
const PRODUCTS: DeskProduct[] = [
  { productId: 'prod-corn', productName: 'Caramel Corn', priceCents: 500 },
  { productId: 'prod-kettle', productName: 'Kettle Corn', priceCents: 300 },
];

/** A $0.00-priced product: units of it total $0.00, which every sale mode refuses. */
const FREE_PRODUCT: DeskProduct = { productId: 'prod-free', productName: 'Free Sample', priceCents: 0 };

/** Plenty of allocation for the $0.00 product. */
const FREE_PLENTY: Record<string, number> = { 'prod-free': 10 };

/** The unit's methods: built-ins, an active custom Venmo, and an inactive OldPay. */
const METHODS: DeskPaymentMethod[] = [
  { paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, isActive: true },
  { paymentMethodId: 'BUILTIN#CHECK', displayName: 'Check', isBuiltIn: true, isActive: true },
  { paymentMethodId: 'BUILTIN#OTHER', displayName: 'Other', isBuiltIn: true, isActive: true },
  { paymentMethodId: 'pm-venmo', displayName: 'Venmo', isBuiltIn: false, isActive: true },
  { paymentMethodId: 'pm-oldpay', displayName: 'OldPay', isBuiltIn: false, isActive: false },
];

/** The booth-sheet option order the grids and selectors render. */
const OPTIONS = orderSalesPaymentOptions(METHODS);

/** Plenty of allocation left unless a test narrows it. */
const PLENTY: Record<string, number> = { 'prod-corn': 100, 'prod-kettle': 100 };

/** The 24-product pecatonica booth catalog as [productName, priceCents] pairs in booth order. */
const PECATONICA_ITEMS: Array<[string, number]> = [
  ['Caramel Corn 50ct Bag', 500],
  ['Kettle Corn 1lb Box', 400],
  ['Cheese Corn 8oz Bag', 350],
  ['Caramel Popcorn Tin', 1200],
  ['Cheddar Cheese Corn', 450],
  ['Hot Cheese Corn', 475],
  ['Dill Pickle Corn', 425],
  ['Kettle Corn Gift Box', 1500],
  ['Caramel Corn Family Pack', 900],
  ['Buttered Topping Mix', 300],
  ['Cheese Powder Single', 250],
  ['Cinnamon Sugar Mix', 275],
  ['Cherry Popcorn 8oz', 550],
  ['Chili Lime Corn Mix', 475],
  ['Honey Butter Topping', 325],
  ['Maple Butter Topping', 350],
  ['White Cheddar Cheese', 400],
  ['Nacho Cheese Corn', 450],
  ['Caramel Drizzle Syrup', 600],
  ['Popcorn Salt Shaker', 150],
  ['Booth Tote Bag', 200],
  ['Gift Card Sleeve', 100],
  ['Sticker Pack', 175],
  ['Pecatonica Magnet', 300],
];

/** The realistic 24-product fixture catalog for the sales-desk filtering tests. */
const PECATONICA_PRODUCTS: DeskProduct[] = PECATONICA_ITEMS.map(([productName, priceCents], index) => ({
  productId: `pec-${String(index + 1).padStart(2, '0')}`,
  productName,
  priceCents,
}));

/** The three pecatonica lines left with zero open allocation (the rest keep 12 each). */
const PECATONICA_SOLD_OUT = new Set(['pec-08', 'pec-23', 'pec-24']);

/** Open allocation for the fixture catalog: 12 units everywhere except the sold-out lines. */
const PECATONICA_REMAINING: Record<string, number> = Object.fromEntries(
  PECATONICA_PRODUCTS.map((product) => [product.productId, PECATONICA_SOLD_OUT.has(product.productId) ? 0 : 12]),
);

/** One payment leg draft; overrides replace individual fields. */
const makeLeg = (overrides: Partial<DeskPaymentLegDraft> = {}): DeskPaymentLegDraft => ({
  legId: 'leg-1',
  paymentCode: 'CASH',
  amountRaw: '',
  otherDetails: '',
  ...overrides,
});

/** One Record Individual Sales draft; overrides replace individual fields. */
const makeSale = (overrides: Partial<DeskIndividualSaleDraft> = {}): DeskIndividualSaleDraft => ({
  qtys: {},
  payments: [],
  ...overrides,
});

/** One tallied draft; overrides replace individual fields. */
const makeDraft = (overrides: Partial<DeskTalliedDraft> = {}): DeskTalliedDraft => ({
  productQtys: {},
  paymentAmounts: {},
  otherDetails: '',
  ...overrides,
});

/** One recorded-sale payment leg for the display helpers. */
const makeDisplay = (overrides: Partial<SalePaymentDisplay> = {}): SalePaymentDisplay => ({
  methodCode: 'CASH',
  displayName: 'Cash',
  amountCents: 0,
  ...overrides,
});

describe('lib/salesDeskMath', () => {
  describe('orderSalesPaymentOptions', () => {
    it('orders Cash, Check, active customs, and Other last', () => {
      expect(OPTIONS).toEqual([
        { code: 'CASH', label: 'Cash' },
        { code: 'CHECK', label: 'Check' },
        { code: 'pm-venmo', label: 'Venmo' },
        { code: OTHER_PAYMENT_CODE, label: 'Other' },
      ]);
    });

    it('drops inactive custom methods', () => {
      expect(OPTIONS.some((option) => option.code === 'pm-oldpay')).toBe(false);
    });
  });

  describe('parseDeskQuantity', () => {
    it('reads blank and zero as zero units', () => {
      expect(parseDeskQuantity('')).toBe(0);
      expect(parseDeskQuantity('   ')).toBe(0);
      expect(parseDeskQuantity('0')).toBe(0);
      expect(parseDeskQuantity('00')).toBe(0);
    });

    it('parses whole numbers within the cap', () => {
      expect(parseDeskQuantity('7')).toBe(7);
      expect(parseDeskQuantity(' 12 ')).toBe(12);
      expect(parseDeskQuantity('1000000')).toBe(1_000_000);
    });

    it('refuses non-numeric, negative, fractional, and over-cap text', () => {
      expect(parseDeskQuantity('abc')).toBeNull();
      expect(parseDeskQuantity('-1')).toBeNull();
      expect(parseDeskQuantity('1.5')).toBeNull();
      expect(parseDeskQuantity('1000001')).toBeNull();
      expect(parseDeskQuantity('9007199254740993')).toBeNull();
    });
  });

  describe('parseDollarAmountToCents', () => {
    it('reads blank as zero cents', () => {
      expect(parseDollarAmountToCents('')).toBe(0);
      expect(parseDollarAmountToCents('   ')).toBe(0);
    });

    it('reads every zero spelling as zero cents', () => {
      expect(parseDollarAmountToCents('0')).toBe(0);
      expect(parseDollarAmountToCents('0.0')).toBe(0);
      expect(parseDollarAmountToCents('0.00')).toBe(0);
      expect(parseDollarAmountToCents('$0')).toBe(0);
      expect(parseDollarAmountToCents('$0.00')).toBe(0);
    });

    it('parses whole dollars and 1-2 digit fractions with exact integer math', () => {
      expect(parseDollarAmountToCents('25')).toBe(2500);
      expect(parseDollarAmountToCents('25.5')).toBe(2550);
      expect(parseDollarAmountToCents('25.05')).toBe(2505);
      expect(parseDollarAmountToCents('0.10')).toBe(10);
      expect(parseDollarAmountToCents('$12.34')).toBe(1234);
      expect(parseDollarAmountToCents(' 7 ')).toBe(700);
      // The float trap: 19.99 * 3 accumulates as 59.970000000000006 in IEEE-754.
      expect(parseDollarAmountToCents('19.99')).toBe(1999);
    });

    it('parses bare fractions with or without a leading $', () => {
      expect(parseDollarAmountToCents('.50')).toBe(50);
      expect(parseDollarAmountToCents('.5')).toBe(50);
      expect(parseDollarAmountToCents('.05')).toBe(5);
      expect(parseDollarAmountToCents('$.50')).toBe(50);
    });

    it('refuses negatives, long fractions, junk, signs, commas, and bare trailing dots', () => {
      expect(parseDollarAmountToCents('-5')).toBeNull();
      expect(parseDollarAmountToCents('+5')).toBeNull();
      expect(parseDollarAmountToCents('1.234')).toBeNull();
      expect(parseDollarAmountToCents('0.005')).toBeNull();
      expect(parseDollarAmountToCents('12.')).toBeNull();
      expect(parseDollarAmountToCents('1.2.3')).toBeNull();
      expect(parseDollarAmountToCents('abc')).toBeNull();
      expect(parseDollarAmountToCents('1e5')).toBeNull();
      expect(parseDollarAmountToCents('1,000')).toBeNull();
      expect(parseDollarAmountToCents('$$5')).toBeNull();
      expect(parseDollarAmountToCents('5%')).toBeNull();
    });

    it('accepts amounts far beyond the old $1,000,000.00 cap', () => {
      expect(parseDollarAmountToCents('1000000')).toBe(100_000_000);
      expect(parseDollarAmountToCents('1000000.00')).toBe(100_000_000);
      expect(parseDollarAmountToCents('1500000.00')).toBe(150_000_000);
      expect(parseDollarAmountToCents('1000000.01')).toBe(100_000_001);
      expect(parseDollarAmountToCents('1000001')).toBe(100_000_100);
      expect(parseDollarAmountToCents('999999999999')).toBe(99_999_999_999_900);
    });

    it('refuses only integers past the safe-integer ceiling', () => {
      // 90071992547409.91 dollars is exactly Number.MAX_SAFE_INTEGER cents.
      expect(parseDollarAmountToCents('90071992547409.91')).toBe(Number.MAX_SAFE_INTEGER);
      expect(parseDollarAmountToCents('90071992547409.92')).toBeNull();
      expect(parseDollarAmountToCents('9007199254740993')).toBeNull();
      expect(parseDollarAmountToCents('99999999999999999999')).toBeNull();
    });
  });

  describe('formatCentsForInput', () => {
    it('formats integer cents as a plain dollar input value', () => {
      expect(formatCentsForInput(2500)).toBe('25.00');
      expect(formatCentsForInput(50)).toBe('0.50');
      expect(formatCentsForInput(5)).toBe('0.05');
      expect(formatCentsForInput(1234)).toBe('12.34');
      expect(formatCentsForInput(100_000_000)).toBe('1000000.00');
    });

    it('renders zero, negative, and non-finite values as the empty string', () => {
      expect(formatCentsForInput(0)).toBe('');
      expect(formatCentsForInput(-50)).toBe('');
      expect(formatCentsForInput(Number.NaN)).toBe('');
      expect(formatCentsForInput(Number.POSITIVE_INFINITY)).toBe('');
    });
  });

  describe('formatSalePaymentsSummary', () => {
    it('shows just the method name for a single leg', () => {
      const single = [makeDisplay({ displayName: 'Cash', amountCents: 2000, otherDetails: 'ignored' })];
      expect(formatSalePaymentsSummary(single)).toBe('Cash');
    });

    it('lists every leg with its amount for 2+ legs', () => {
      const split = [
        makeDisplay({ displayName: 'Cash', amountCents: 2000 }),
        makeDisplay({ methodCode: 'CHECK', displayName: 'Credit Card', amountCents: 2500 }),
      ];
      expect(formatSalePaymentsSummary(split)).toBe('Cash $20.00 + Credit Card $25.00');
    });

    it('joins three legs and formats odd amounts exactly', () => {
      const three = [
        makeDisplay({ displayName: 'Cash', amountCents: 100 }),
        makeDisplay({ methodCode: 'CHECK', displayName: 'Check', amountCents: 250 }),
        makeDisplay({ methodCode: OTHER_PAYMENT_CODE, displayName: 'Other', amountCents: 1999 }),
      ];
      expect(formatSalePaymentsSummary(three)).toBe('Cash $1.00 + Check $2.50 + Other $19.99');
    });

    it('formats an empty leg list as the empty string', () => {
      expect(formatSalePaymentsSummary([])).toBe('');
    });
  });

  describe('collectOtherPaymentDetails', () => {
    it('returns null when there is no Other leg', () => {
      expect(collectOtherPaymentDetails([makeDisplay({ amountCents: 2000 })])).toBeNull();
    });

    it('returns null when the Other details are blank, null, or missing', () => {
      expect(collectOtherPaymentDetails([makeDisplay({ methodCode: OTHER_PAYMENT_CODE, otherDetails: '' })])).toBeNull();
      expect(collectOtherPaymentDetails([makeDisplay({ methodCode: OTHER_PAYMENT_CODE, otherDetails: '   ' })])).toBeNull();
      expect(collectOtherPaymentDetails([makeDisplay({ methodCode: OTHER_PAYMENT_CODE, otherDetails: null })])).toBeNull();
      expect(collectOtherPaymentDetails([makeDisplay({ methodCode: OTHER_PAYMENT_CODE })])).toBeNull();
    });

    it('returns the trimmed Other details of the Other leg', () => {
      const legs = [
        makeDisplay({ displayName: 'Cash', amountCents: 2000 }),
        makeDisplay({ methodCode: OTHER_PAYMENT_CODE, displayName: 'Other', amountCents: 2500, otherDetails: '  gift card  ' }),
      ];
      expect(collectOtherPaymentDetails(legs)).toBe('gift card');
    });
  });

  describe('buildTalliedTotalsPlan', () => {
    it('plans one walk-up sale for a single payment with live totals', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '2' }, paymentAmounts: { CASH: '10.00' } }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.liveError).toBeNull();
      expect(plan.sales).toEqual([
        {
          groupKey: 'tallied',
          lineItems: [{ productId: 'prod-corn', immediateQty: 2 }],
          payments: [{ paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null }],
          totalCents: 1000,
        },
      ]);
      expect(plan.totalsByProduct).toEqual({ 'prod-corn': 2 });
      expect(plan.totalsByMethod).toEqual({ CASH: 1000 });
      expect(plan.grandTotalCents).toBe(1000);
      expect(plan.totalUnits).toBe(2);
      expect(plan.paymentsTotalCents).toBe(1000);
      expect(plan.remainingPaymentCents).toBe(0);
      expect(plan.hasOtherPayment).toBe(false);
    });

    it('splits a $25 box into $10 Cash + $15 Check on one sale', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({
          productQtys: { 'prod-corn': '5' },
          paymentAmounts: { CASH: '10', CHECK: '15.00' },
        }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments).toEqual([
        { paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null },
        { paymentMethodCode: 'CHECK', amountCents: 1500, otherDetails: null },
      ]);
      expect(plan.totalsByMethod).toEqual({ CASH: 1000, CHECK: 1500 });
      expect(plan.paymentsTotalCents).toBe(2500);
      expect(plan.remainingPaymentCents).toBe(0);
      expect(plan.grandTotalCents).toBe(2500);
    });

    it('keeps an unbalanced tally in submitError, not liveError, and still lists the entry', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '9' }, paymentAmounts: { CASH: '20.00' } }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBeNull();
      expect(plan.submitError).toBe('Payments ($20.00) must equal Sales Total ($45.00).');
      expect(plan.error).toBe(plan.submitError);
      expect(plan.sales).toHaveLength(1);
      expect(plan.remainingPaymentCents).toBe(2500);
    });

    it('reports over-allocation as a negative remainder with the balance refusal', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '9' }, paymentAmounts: { CASH: '50' } }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.submitError).toBe('Payments ($50.00) must equal Sales Total ($45.00).');
      expect(plan.remainingPaymentCents).toBe(-500);
    });

    it('refuses payments entered with no products, empty batch first', () => {
      const plan = buildTalliedTotalsPlan(makeDraft({ paymentAmounts: { CASH: '10.00' } }), PRODUCTS, OPTIONS, PLENTY, true);
      expect(plan.sales).toEqual([]);
      expect(plan.submitError).toBe(EMPTY_DESK_BATCH_MESSAGE);
      expect(plan.paymentsTotalCents).toBe(1000);
      expect(plan.remainingPaymentCents).toBe(-1000);
    });

    it('refuses a zero-payment tally against entered products', () => {
      const plan = buildTalliedTotalsPlan(makeDraft({ productQtys: { 'prod-corn': '1' } }), PRODUCTS, OPTIONS, PLENTY, true);
      expect(plan.submitError).toBe('Payments ($0.00) must equal Sales Total ($5.00).');
      expect(plan.paymentsTotalCents).toBe(0);
      expect(plan.remainingPaymentCents).toBe(500);
    });

    it('refuses a zero-total tally (units at $0.00 products) in liveError with no sale entry', () => {
      const plan = buildTalliedTotalsPlan(makeDraft({ productQtys: { 'prod-free': '2' } }), [FREE_PRODUCT], OPTIONS, FREE_PLENTY, true);
      expect(plan.liveError).toBe(ZERO_TOTAL_SALE_MESSAGE);
      expect(plan.submitError).toBe(ZERO_TOTAL_SALE_MESSAGE);
      expect(plan.sales).toEqual([]);
      expect(plan.totalUnits).toBe(2);
      expect(plan.grandTotalCents).toBe(0);
    });

    it('requires Other details in submitError but not liveError when Other carries money', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '1' }, paymentAmounts: { OTHER: '5.00' }, otherDetails: '   ' }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBeNull();
      expect(plan.submitError).toBe('Other Payment Details must be non-blank text.');
      expect(plan.hasOtherPayment).toBe(true);
    });

    it('trims Other details into the Other leg and leaves other methods null', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({
          productQtys: { 'prod-corn': '1', 'prod-kettle': '1' },
          paymentAmounts: { CASH: '5.00', OTHER: '3.00' },
          otherDetails: '  gift card  ',
        }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments).toEqual([
        { paymentMethodCode: 'CASH', amountCents: 500, otherDetails: null },
        { paymentMethodCode: OTHER_PAYMENT_CODE, amountCents: 300, otherDetails: 'gift card' },
      ]);
    });

    it('does not require details when the Other amount is zero or blank', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({
          productQtys: { 'prod-corn': '1' },
          paymentAmounts: { OTHER: '0', CASH: '5.00' },
          otherDetails: '',
        }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.hasOtherPayment).toBe(false);
      expect(plan.sales[0].payments).toEqual([{ paymentMethodCode: 'CASH', amountCents: 500, otherDetails: null }]);
    });

    it('does not check Other details length when the OTHER leg carries no money', () => {
      expect(MAX_OTHER_DETAILS_LENGTH).toBe(500);
      const plan = buildTalliedTotalsPlan(
        makeDraft({
          productQtys: { 'prod-corn': '1' },
          paymentAmounts: { CASH: '5.00' },
          otherDetails: 'a'.repeat(MAX_OTHER_DETAILS_LENGTH + 1),
        }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBeNull();
      expect(plan.error).toBeNull();
    });

    it('caps Other details at 500 characters in liveError when OTHER carries money', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({
          productQtys: { 'prod-corn': '1' },
          paymentAmounts: { OTHER: '5.00' },
          otherDetails: 'a'.repeat(MAX_OTHER_DETAILS_LENGTH + 1),
        }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe('Other Payment Details must be at most 500 characters.');
      expect(plan.submitError).toBe(plan.liveError);
    });

    it('accepts exactly 500 characters of Other details', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({
          productQtys: { 'prod-corn': '1' },
          paymentAmounts: { OTHER: '5.00' },
          otherDetails: 'a'.repeat(MAX_OTHER_DETAILS_LENGTH),
        }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments[0].otherDetails).toBe('a'.repeat(MAX_OTHER_DETAILS_LENGTH));
    });

    it('refuses invalid product quantities by product name in liveError', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-kettle': 'abc' }, paymentAmounts: { CASH: '3.00' } }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe('Quantity for Kettle Corn must be a whole number from 0 to 1,000,000.');
      expect(plan.submitError).toBe(plan.liveError);
    });

    it('refuses invalid payment dollar text naming the option label', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '1' }, paymentAmounts: { CASH: 'abc' } }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe('Enter a valid dollar amount for Cash.');
    });

    it('ignores amounts typed for methods that are not selectable options', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '1' }, paymentAmounts: { CASH: '5.00', 'pm-oldpay': '5.00' } }),
        PRODUCTS,
        OPTIONS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.totalsByMethod).toEqual({ CASH: 500 });
      expect(plan.paymentsTotalCents).toBe(500);
    });

    it('refuses an aggregate allocation overflow before any sale', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '4' }, paymentAmounts: { CASH: '20.00' } }),
        PRODUCTS,
        OPTIONS,
        { 'prod-corn': 3 },
        true,
      );
      expect(plan.liveError).toBe('Caramel Corn: entered 4 units but only 3 remain in the open allocation.');
    });

    it('treats a product with no open allocation entry as zero remaining', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-kettle': '1' }, paymentAmounts: { CASH: '3.00' } }),
        PRODUCTS,
        OPTIONS,
        { 'prod-corn': 5 },
        true,
      );
      expect(plan.liveError).toBe('Kettle Corn: entered 1 unit but only 0 remain in the open allocation.');
    });

    it('accepts a tally that exactly fits the allocation', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '3' }, paymentAmounts: { CASH: '15.00' } }),
        PRODUCTS,
        OPTIONS,
        { 'prod-corn': 3 },
        true,
      );
      expect(plan.error).toBeNull();
    });

    it('bypasses the allocation check once the event is finalized', () => {
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '9' }, paymentAmounts: { CASH: '45.00' } }),
        PRODUCTS,
        OPTIONS,
        { 'prod-corn': 0 },
        false,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales[0].lineItems).toEqual([{ productId: 'prod-corn', immediateQty: 9 }]);
    });

    it('refuses a tallied sale of more than 50 lines with the lines cap', () => {
      const products = Array.from({ length: MAX_DESK_SALE_LINES + 1 }, (_, index) => ({
        productId: `prod-${index}`,
        productName: `Product ${index}`,
        priceCents: 100,
      }));
      const qtys = Object.fromEntries(products.map((product) => [product.productId, '1']));
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: qtys, paymentAmounts: { CASH: '51.00' } }),
        products,
        OPTIONS,
        {},
        false,
      );
      expect(plan.liveError).toBe(DESK_SALE_LINES_EXCEEDED_MESSAGE);
      expect(plan.sales).toHaveLength(1);
      expect(plan.sales[0].lineItems).toHaveLength(MAX_DESK_SALE_LINES + 1);
    });

    it('refuses a tallied sale with more than 10 positive payment options with the payments cap', () => {
      const options = [
        { code: 'CASH', label: 'Cash' },
        { code: 'CHECK', label: 'Check' },
        ...Array.from({ length: 9 }, (_, index) => ({ code: `pm-extra-${index}`, label: `Extra ${index}` })),
        { code: OTHER_PAYMENT_CODE, label: 'Other' },
      ];
      const paymentAmounts = Object.fromEntries(options.slice(0, 11).map((option) => [option.code, '1.00']));
      const plan = buildTalliedTotalsPlan(
        makeDraft({ productQtys: { 'prod-corn': '11' }, paymentAmounts }),
        PRODUCTS,
        options,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe(DESK_SALE_PAYMENTS_EXCEEDED_MESSAGE);
      expect(plan.sales[0].payments).toHaveLength(11);
    });

    it('refuses an empty batch with the empty-batch message', () => {
      const plan = buildTalliedTotalsPlan(makeDraft(), PRODUCTS, OPTIONS, PLENTY, true);
      expect(plan.sales).toEqual([]);
      expect(plan.totalsByProduct).toEqual({});
      expect(plan.totalsByMethod).toEqual({});
      expect(plan.grandTotalCents).toBe(0);
      expect(plan.totalUnits).toBe(0);
      expect(plan.submitError).toBe(EMPTY_DESK_BATCH_MESSAGE);
      expect(plan.remainingPaymentCents).toBe(0);
    });
  });

  describe('buildIndividualSalePlan', () => {
    it('auto-covers the sale total with a single Cash leg and ignores its raw amount', () => {
      const plan = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-corn': '2' }, payments: [makeLeg({ amountRaw: 'abc' })] }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.liveError).toBeNull();
      expect(plan.sales).toEqual([
        {
          groupKey: 'individual',
          lineItems: [{ productId: 'prod-corn', immediateQty: 2 }],
          payments: [{ paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null }],
          totalCents: 1000,
        },
      ]);
      expect(plan.totalsByProduct).toEqual({ 'prod-corn': 2 });
      expect(plan.totalsByMethod).toEqual({ CASH: 1000 });
      expect(plan.grandTotalCents).toBe(1000);
      expect(plan.totalUnits).toBe(2);
    });

    it('sells a single Check leg and a single custom-method leg', () => {
      const check = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-kettle': '1' }, payments: [makeLeg({ paymentCode: 'CHECK' })] }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(check.error).toBeNull();
      expect(check.sales[0].payments).toEqual([{ paymentMethodCode: 'CHECK', amountCents: 300, otherDetails: null }]);
      expect(check.totalsByMethod).toEqual({ CHECK: 300 });

      const custom = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-corn': '1', 'prod-kettle': '2' }, payments: [makeLeg({ paymentCode: 'pm-venmo' })] }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(custom.error).toBeNull();
      expect(custom.sales[0].totalCents).toBe(1100);
      expect(custom.totalsByMethod).toEqual({ 'pm-venmo': 1100 });
    });

    it('trims Other details on a single-leg Other sale', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '1' },
          payments: [makeLeg({ paymentCode: OTHER_PAYMENT_CODE, otherDetails: '  split tender  ' })],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments[0].otherDetails).toBe('split tender');
    });

    it('refuses blank Other details in submitError but not liveError on a single-leg Other sale', () => {
      const plan = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-corn': '1' }, payments: [makeLeg({ paymentCode: OTHER_PAYMENT_CODE })] }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBeNull();
      expect(plan.submitError).toBe('Other Payment Details must be non-blank text.');
      expect(plan.error).toBe(plan.submitError);
    });

    it('refuses oversized Other details in liveError on a single-leg Other sale', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '1' },
          payments: [makeLeg({ paymentCode: OTHER_PAYMENT_CODE, otherDetails: 'a'.repeat(MAX_OTHER_DETAILS_LENGTH + 1) })],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe('Other Payment Details must be at most 500 characters.');
      expect(plan.submitError).toBe(plan.liveError);
    });

    it('balances a split sale whose positive legs sum to the total', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [
            makeLeg({ legId: 'leg-1', amountRaw: '20.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '25' }),
          ],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments).toEqual([
        { paymentMethodCode: 'CASH', amountCents: 2000, otherDetails: null },
        { paymentMethodCode: 'CHECK', amountCents: 2500, otherDetails: null },
      ]);
      expect(plan.totalsByMethod).toEqual({ CASH: 2000, CHECK: 2500 });
      expect(plan.grandTotalCents).toBe(4500);
    });

    it('balances a three-leg split and attributes each leg to its method', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [
            makeLeg({ legId: 'leg-1', amountRaw: '10.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '15.00' }),
            makeLeg({ legId: 'leg-3', paymentCode: 'pm-venmo', amountRaw: '20' }),
          ],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments).toHaveLength(3);
      expect(plan.totalsByMethod).toEqual({ CASH: 1000, CHECK: 1500, 'pm-venmo': 2000 });
    });

    it('requires Other details for a positive Other leg in a balanced split sale', () => {
      const blank = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [
            makeLeg({ amountRaw: '20.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: OTHER_PAYMENT_CODE, amountRaw: '25.00' }),
          ],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(blank.liveError).toBeNull();
      expect(blank.submitError).toBe('Other Payment Details must be non-blank text.');
      expect(blank.sales).toHaveLength(1);

      const filled = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [
            makeLeg({ amountRaw: '20.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: OTHER_PAYMENT_CODE, amountRaw: '25.00', otherDetails: '  gift card  ' }),
          ],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(filled.error).toBeNull();
      expect(filled.sales[0].payments[1]).toEqual({
        paymentMethodCode: OTHER_PAYMENT_CODE,
        amountCents: 2500,
        otherDetails: 'gift card',
      });
    });

    it('does not require details for a zero-amount Other leg in a split sale', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [
            makeLeg({ amountRaw: '45.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: OTHER_PAYMENT_CODE, amountRaw: '' }),
          ],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments).toEqual([{ paymentMethodCode: 'CASH', amountCents: 4500, otherDetails: null }]);
    });

    it('does not flag oversized Other details on a zero-amount OTHER leg in a split sale', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [
            makeLeg({ amountRaw: '45.00' }),
            makeLeg({
              legId: 'leg-2',
              paymentCode: OTHER_PAYMENT_CODE,
              amountRaw: '0',
              otherDetails: 'a'.repeat(MAX_OTHER_DETAILS_LENGTH + 1),
            }),
          ],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBeNull();
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments).toEqual([{ paymentMethodCode: 'CASH', amountCents: 4500, otherDetails: null }]);
    });

    it('refuses an unbalanced split sale in submitError while keeping the entered totals live', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [
            makeLeg({ amountRaw: '20.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '' }),
          ],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBeNull();
      expect(plan.submitError).toBe('payments ($20.00) must match the sale total ($45.00).');
      expect(plan.error).toBe(plan.submitError);
      expect(plan.sales).toEqual([]);
      expect(plan.totalsByMethod).toEqual({ CASH: 2000 });
      expect(plan.totalsByProduct).toEqual({ 'prod-corn': 9 });
      expect(plan.grandTotalCents).toBe(4500);
    });

    it('refuses an over-allocated split sale in submitError', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [makeLeg({ amountRaw: '50.00' }), makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '' })],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.submitError).toBe('payments ($50.00) must match the sale total ($45.00).');
    });

    it('refuses a split sale with every leg blank', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [makeLeg({ amountRaw: '' }), makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '' })],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.submitError).toBe('payments ($0.00) must match the sale total ($45.00).');
    });

    it('refuses units entered with no payment legs', () => {
      const plan = buildIndividualSalePlan(makeSale({ qtys: { 'prod-corn': '1' } }), PRODUCTS, PLENTY, true);
      expect(plan.liveError).toBeNull();
      expect(plan.submitError).toBe('payments ($0.00) must match the sale total ($5.00).');
      expect(plan.sales).toEqual([]);
      expect(plan.totalsByMethod).toEqual({});
    });

    it('flags invalid split dollar text immediately', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '1' },
          payments: [makeLeg({ amountRaw: '2.00' }), makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '-5' })],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe('enter a valid dollar amount.');
      expect(plan.submitError).toBe(plan.liveError);
      expect(plan.sales).toEqual([]);
    });

    it('keeps the valid leg\'s method chip live when a sibling leg has invalid text', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [
            makeLeg({ amountRaw: '20.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: 'abc' }),
          ],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe('enter a valid dollar amount.');
      expect(plan.totalsByMethod).toEqual({ CASH: 2000 });
      expect(plan.sales).toEqual([]);
    });

    it('flags a duplicate active payment method immediately', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [makeLeg({ amountRaw: '20.00' }), makeLeg({ legId: 'leg-2', amountRaw: '25.00' })],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe('choose each payment method at most once.');
      expect(plan.submitError).toBe(plan.liveError);
      expect(plan.sales).toEqual([]);
    });

    it('does not flag an inert blank or zero sibling leg as a duplicate method', () => {
      // A split sale of Cash $45.00 plus an idle second Cash leg submits only
      // the positive leg: the inert sibling is neither a duplicate method nor
      // a slot against the payments cap.
      const blank = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [makeLeg({ amountRaw: '45.00' }), makeLeg({ legId: 'leg-2', amountRaw: '' })],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(blank.liveError).toBeNull();
      expect(blank.error).toBeNull();
      expect(blank.sales[0].payments).toEqual([{ paymentMethodCode: 'CASH', amountCents: 4500, otherDetails: null }]);

      const zero = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-corn': '9' },
          payments: [makeLeg({ amountRaw: '45.00' }), makeLeg({ legId: 'leg-2', amountRaw: '0' })],
        }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(zero.error).toBeNull();
      expect(zero.sales[0].payments).toEqual([{ paymentMethodCode: 'CASH', amountCents: 4500, otherDetails: null }]);
    });

    it('refuses more than 10 active payment legs with the payments cap', () => {
      expect(MAX_DESK_SALE_PAYMENTS).toBe(10);
      const legs = Array.from({ length: MAX_DESK_SALE_PAYMENTS + 1 }, (_, index) =>
        makeLeg({ legId: `leg-${index}`, paymentCode: `pm-${index}`, amountRaw: '1.00' }),
      );
      const plan = buildIndividualSalePlan(makeSale({ qtys: { 'prod-corn': '11' }, payments: legs }), PRODUCTS, PLENTY, true);
      expect(plan.liveError).toBe(DESK_SALE_PAYMENTS_EXCEEDED_MESSAGE);
      expect(plan.liveError).toBe('A sale is limited to 10 payments.');
      expect(plan.sales).toEqual([]);
    });

    it('counts only active legs against the payments cap: 11 legs, 2 positive, no cap error', () => {
      const legs = [
        makeLeg({ legId: 'leg-0', paymentCode: 'CASH', amountRaw: '40.00' }),
        makeLeg({ legId: 'leg-1', paymentCode: 'CHECK', amountRaw: '5.00' }),
        ...Array.from({ length: 9 }, (_, index) =>
          makeLeg({ legId: `leg-${index + 2}`, paymentCode: `pm-idle-${index}`, amountRaw: '' }),
        ),
      ];
      const plan = buildIndividualSalePlan(makeSale({ qtys: { 'prod-corn': '9' }, payments: legs }), PRODUCTS, PLENTY, true);
      expect(plan.liveError).toBeNull();
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments).toEqual([
        { paymentMethodCode: 'CASH', amountCents: 4000, otherDetails: null },
        { paymentMethodCode: 'CHECK', amountCents: 500, otherDetails: null },
      ]);
    });

    it('accepts exactly 10 payment legs on a balanced sale', () => {
      const legs = [
        makeLeg({ legId: 'leg-0', paymentCode: 'CASH', amountRaw: '5.00' }),
        ...Array.from({ length: 9 }, (_, index) =>
          makeLeg({ legId: `leg-${index + 1}`, paymentCode: `pm-extra-${index}`, amountRaw: '0' }),
        ),
      ];
      const plan = buildIndividualSalePlan(makeSale({ qtys: { 'prod-corn': '1' }, payments: legs }), PRODUCTS, PLENTY, true);
      expect(plan.error).toBeNull();
      expect(plan.sales[0].payments).toEqual([{ paymentMethodCode: 'CASH', amountCents: 500, otherDetails: null }]);
    });

    it('refuses a zero-total sale in liveError and emits no sale', () => {
      const single = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-free': '2' }, payments: [makeLeg()] }),
        [FREE_PRODUCT],
        FREE_PLENTY,
        true,
      );
      expect(single.liveError).toBe(ZERO_TOTAL_SALE_MESSAGE);
      expect(single.submitError).toBe(ZERO_TOTAL_SALE_MESSAGE);
      expect(single.sales).toEqual([]);
      expect(single.totalUnits).toBe(2);
      expect(single.grandTotalCents).toBe(0);

      const split = buildIndividualSalePlan(
        makeSale({
          qtys: { 'prod-free': '2' },
          payments: [makeLeg({ amountRaw: '0' }), makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '0.00' })],
        }),
        [FREE_PRODUCT],
        FREE_PLENTY,
        true,
      );
      expect(split.liveError).toBe(ZERO_TOTAL_SALE_MESSAGE);
      expect(split.sales).toEqual([]);
    });

    it('refuses an empty draft with the empty-batch message and no live error', () => {
      const plan = buildIndividualSalePlan(makeSale(), PRODUCTS, PLENTY, true);
      expect(plan.sales).toEqual([]);
      expect(plan.totalsByProduct).toEqual({});
      expect(plan.totalsByMethod).toEqual({});
      expect(plan.grandTotalCents).toBe(0);
      expect(plan.totalUnits).toBe(0);
      expect(plan.liveError).toBeNull();
      expect(plan.submitError).toBe(EMPTY_DESK_BATCH_MESSAGE);
      expect(plan.error).toBe(EMPTY_DESK_BATCH_MESSAGE);
    });

    it('refuses an all-zero draft the same way, ignoring any payment legs', () => {
      const plan = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-corn': '0', 'prod-kettle': '00' }, payments: [makeLeg({ amountRaw: 'junk' })] }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBeNull();
      expect(plan.submitError).toBe(EMPTY_DESK_BATCH_MESSAGE);
      expect(plan.sales).toEqual([]);
    });

    it('refuses invalid quantities by product name in liveError without any row prefix', () => {
      for (const bad of ['abc', '-1', '1.5', '1000001']) {
        const plan = buildIndividualSalePlan(
          makeSale({ qtys: { 'prod-kettle': bad }, payments: [makeLeg()] }),
          PRODUCTS,
          PLENTY,
          true,
        );
        expect(plan.liveError).toBe('Quantity for Kettle Corn must be a whole number from 0 to 1,000,000.');
        expect(plan.liveError).not.toContain('Row 1');
        expect(plan.submitError).toBe(plan.liveError);
        expect(plan.sales).toEqual([]);
      }
    });

    it('keeps valid cells live and refuses the invalid one alongside them', () => {
      const plan = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-corn': '1', 'prod-kettle': '2.5' }, payments: [makeLeg()] }),
        PRODUCTS,
        PLENTY,
        true,
      );
      expect(plan.liveError).toBe('Quantity for Kettle Corn must be a whole number from 0 to 1,000,000.');
      expect(plan.submitError).toBe(plan.liveError);
      expect(plan.totalsByProduct).toEqual({ 'prod-corn': 1 });
      expect(plan.totalUnits).toBe(1);
    });

    it('refuses an allocation overflow in liveError and bypasses it post-finalized', () => {
      const overflow = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-corn': '4' }, payments: [makeLeg()] }),
        PRODUCTS,
        { 'prod-corn': 3 },
        true,
      );
      expect(overflow.liveError).toBe('Caramel Corn: entered 4 units but only 3 remain in the open allocation.');
      expect(overflow.submitError).toBe(overflow.liveError);

      const finalized = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-corn': '9' }, payments: [makeLeg()] }),
        PRODUCTS,
        { 'prod-corn': 0 },
        false,
      );
      expect(finalized.error).toBeNull();
      expect(finalized.sales).toHaveLength(1);
    });

    it('treats a product with no open allocation entry as zero remaining', () => {
      const plan = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-kettle': '1' }, payments: [makeLeg()] }),
        PRODUCTS,
        { 'prod-corn': 5 },
        true,
      );
      expect(plan.liveError).toBe('Kettle Corn: entered 1 unit but only 0 remain in the open allocation.');
    });

    it('accepts a sale that exactly fits the allocation', () => {
      const plan = buildIndividualSalePlan(
        makeSale({ qtys: { 'prod-corn': '3' }, payments: [makeLeg()] }),
        PRODUCTS,
        { 'prod-corn': 3 },
        true,
      );
      expect(plan.error).toBeNull();
    });

    it('refuses a 51-line sale upfront with the backend message, balanced or not', () => {
      expect(MAX_DESK_SALE_LINES).toBe(50);
      const products = Array.from({ length: MAX_DESK_SALE_LINES + 1 }, (_, index) => ({
        productId: `prod-${index}`,
        productName: `Product ${index}`,
        priceCents: 100,
      }));
      const qtys = Object.fromEntries(products.map((product) => [product.productId, '1']));

      const balanced = buildIndividualSalePlan(makeSale({ qtys, payments: [makeLeg()] }), products, {}, false);
      expect(balanced.liveError).toBe(DESK_SALE_LINES_EXCEEDED_MESSAGE);
      expect(balanced.liveError).toBe('A sale is limited to 50 lines.');
      expect(balanced.submitError).toBe(DESK_SALE_LINES_EXCEEDED_MESSAGE);

      const unbalanced = buildIndividualSalePlan(
        makeSale({
          qtys,
          payments: [
            makeLeg({ amountRaw: '1.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '2.00' }),
          ],
        }),
        products,
        {},
        false,
      );
      expect(unbalanced.liveError).toBe(DESK_SALE_LINES_EXCEEDED_MESSAGE);
      expect(unbalanced.submitError).toBe(DESK_SALE_LINES_EXCEEDED_MESSAGE);
      expect(unbalanced.sales).toEqual([]);
    });

    it('plans a realistic 24-product split sale against the booth allocation', () => {
      const plan = buildIndividualSalePlan(
        makeSale({
          qtys: { 'pec-01': '3', 'pec-02': '2', 'pec-04': '1', 'pec-10': '5', 'pec-18': '2', 'pec-21': '4' },
          payments: [
            makeLeg({ legId: 'leg-1', amountRaw: '20.00' }),
            makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '30.00' }),
            makeLeg({ legId: 'leg-3', paymentCode: 'pm-venmo', amountRaw: '17.00' }),
          ],
        }),
        PECATONICA_PRODUCTS,
        PECATONICA_REMAINING,
        true,
      );
      expect(plan.error).toBeNull();
      expect(plan.sales).toHaveLength(1);
      expect(plan.sales[0].groupKey).toBe('individual');
      expect(plan.sales[0].lineItems).toEqual([
        { productId: 'pec-01', immediateQty: 3 },
        { productId: 'pec-02', immediateQty: 2 },
        { productId: 'pec-04', immediateQty: 1 },
        { productId: 'pec-10', immediateQty: 5 },
        { productId: 'pec-18', immediateQty: 2 },
        { productId: 'pec-21', immediateQty: 4 },
      ]);
      expect(plan.totalsByProduct).toEqual({ 'pec-01': 3, 'pec-02': 2, 'pec-04': 1, 'pec-10': 5, 'pec-18': 2, 'pec-21': 4 });
      expect(plan.totalsByMethod).toEqual({ CASH: 2000, CHECK: 3000, 'pm-venmo': 1700 });
      expect(plan.grandTotalCents).toBe(6700);
      expect(plan.totalUnits).toBe(17);

      const overflow = buildIndividualSalePlan(
        makeSale({ qtys: { 'pec-01': '13' }, payments: [makeLeg()] }),
        PECATONICA_PRODUCTS,
        PECATONICA_REMAINING,
        true,
      );
      expect(overflow.liveError).toBe('Caramel Corn 50ct Bag: entered 13 units but only 12 remain in the open allocation.');
    });
  });

  describe('hasPartialBoothAllocation', () => {
    it('is true when some products have allocation and others are sold out', () => {
      expect(hasPartialBoothAllocation(PECATONICA_PRODUCTS, PECATONICA_REMAINING)).toBe(true);
    });

    it('is false when every product still has allocation', () => {
      const allAllocated = Object.fromEntries(PECATONICA_PRODUCTS.map((product) => [product.productId, 5]));
      expect(hasPartialBoothAllocation(PECATONICA_PRODUCTS, allAllocated)).toBe(false);
    });

    it('is false when no product has allocation, including missing entries', () => {
      expect(hasPartialBoothAllocation(PECATONICA_PRODUCTS, {})).toBe(false);
      expect(hasPartialBoothAllocation(PECATONICA_PRODUCTS, { 'pec-01': 0 })).toBe(false);
    });

    it('is false for an empty catalog', () => {
      expect(hasPartialBoothAllocation([], {})).toBe(false);
    });
  });

  describe('countAllocatedProducts', () => {
    it('counts the products with positive open allocation', () => {
      expect(countAllocatedProducts(PECATONICA_PRODUCTS, PECATONICA_REMAINING)).toBe(21);
    });

    it('counts zero when nothing is allocated or the catalog is empty', () => {
      expect(countAllocatedProducts(PECATONICA_PRODUCTS, {})).toBe(0);
      expect(countAllocatedProducts([], PECATONICA_REMAINING)).toBe(0);
    });
  });

  describe('filterDeskProducts', () => {
    it('keeps the full catalog in order when no filter is set', () => {
      expect(filterDeskProducts(PECATONICA_PRODUCTS, PECATONICA_REMAINING, '', false)).toEqual(PECATONICA_PRODUCTS);
    });

    it('matches search text case-insensitively and trims it', () => {
      const matches = filterDeskProducts(PECATONICA_PRODUCTS, PECATONICA_REMAINING, '  CARAMEL ', false);
      expect(matches.map((product) => product.productId)).toEqual(['pec-01', 'pec-04', 'pec-09', 'pec-19']);
    });

    it('returns nothing when no product name contains the search text', () => {
      expect(filterDeskProducts(PECATONICA_PRODUCTS, PECATONICA_REMAINING, 'zzz', false)).toEqual([]);
    });

    it('drops sold-out products when onlyAllocated is set', () => {
      const matches = filterDeskProducts(PECATONICA_PRODUCTS, PECATONICA_REMAINING, '', true);
      expect(matches).toHaveLength(21);
      expect(matches.some((product) => PECATONICA_SOLD_OUT.has(product.productId))).toBe(false);
    });

    it('combines the allocation filter with the search text', () => {
      // "corn" is a substring match, so the popcorn tin, cherry popcorn, and
      // salt-shaker lines match as well; only the sold-out Kettle Corn Gift
      // Box drops out of the allocated set.
      const all = filterDeskProducts(PECATONICA_PRODUCTS, PECATONICA_REMAINING, 'corn', false);
      expect(all).toHaveLength(13);
      const allocated = filterDeskProducts(PECATONICA_PRODUCTS, PECATONICA_REMAINING, 'corn', true);
      expect(allocated.map((product) => product.productId)).toEqual([
        'pec-01',
        'pec-02',
        'pec-03',
        'pec-04',
        'pec-05',
        'pec-06',
        'pec-07',
        'pec-09',
        'pec-13',
        'pec-14',
        'pec-18',
        'pec-20',
      ]);
    });
  });
  describe('validateCorrectionPayments', () => {
    it('auto-covers the sale total with a single leg and ignores its raw amount', () => {
      const result = validateCorrectionPayments([makeLeg({ amountRaw: 'ignored' })], 1000);
      expect(result).toEqual({
        payments: [{ paymentMethodCode: 'CASH', amountCents: 1000, otherDetails: null }],
        error: null,
      });
    });

    it('accepts balanced split legs', () => {
      const result = validateCorrectionPayments(
        [makeLeg({ amountRaw: '20.00' }), makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '25.00' })],
        4500,
      );
      expect(result.error).toBeNull();
      expect(result.payments).toEqual([
        { paymentMethodCode: 'CASH', amountCents: 2000, otherDetails: null },
        { paymentMethodCode: 'CHECK', amountCents: 2500, otherDetails: null },
      ]);
    });

    it('refuses unbalanced legs against the fixed sale total', () => {
      const result = validateCorrectionPayments(
        [makeLeg({ amountRaw: '20.00' }), makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '' })],
        4500,
      );
      expect(result.payments).toEqual([]);
      expect(result.error).toBe('payments ($20.00) must match the sale total ($45.00).');
    });

    it('refuses a correction with no legs against a positive total', () => {
      expect(validateCorrectionPayments([], 500).error).toBe('payments ($0.00) must match the sale total ($5.00).');
    });

    it('refuses a zero-total correction sale on every leg shape', () => {
      const none = validateCorrectionPayments([], 0);
      expect(none.error).toBe(ZERO_TOTAL_SALE_MESSAGE);
      expect(none.payments).toEqual([]);

      const single = validateCorrectionPayments([makeLeg()], 0);
      expect(single.error).toBe(ZERO_TOTAL_SALE_MESSAGE);
      expect(single.payments).toEqual([]);

      const split = validateCorrectionPayments(
        [makeLeg({ amountRaw: '0' }), makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: '0' })],
        0,
      );
      expect(split.error).toBe(ZERO_TOTAL_SALE_MESSAGE);
      expect(split.payments).toEqual([]);
    });

    it('does not flag oversized Other details on a zero-amount OTHER leg in a split correction', () => {
      const result = validateCorrectionPayments(
        [
          makeLeg({ amountRaw: '5.00' }),
          makeLeg({
            legId: 'leg-2',
            paymentCode: OTHER_PAYMENT_CODE,
            amountRaw: '0',
            otherDetails: 'a'.repeat(MAX_OTHER_DETAILS_LENGTH + 1),
          }),
        ],
        500,
      );
      expect(result.error).toBeNull();
      expect(result.payments).toEqual([{ paymentMethodCode: 'CASH', amountCents: 500, otherDetails: null }]);
    });

    it('merges the live refusals: duplicates, invalid text, oversized details, and the cap', () => {
      const duplicate = [makeLeg({ amountRaw: '5.00' }), makeLeg({ legId: 'leg-2', amountRaw: '5.00' })];
      expect(validateCorrectionPayments(duplicate, 1000).error).toBe('choose each payment method at most once.');
      expect(
        validateCorrectionPayments(
          [makeLeg({ amountRaw: '1.00' }), makeLeg({ legId: 'leg-2', paymentCode: 'CHECK', amountRaw: 'abc' })],
          200,
        ).error,
      ).toBe('enter a valid dollar amount.');
      expect(
        validateCorrectionPayments(
          [makeLeg({ paymentCode: OTHER_PAYMENT_CODE, otherDetails: 'a'.repeat(MAX_OTHER_DETAILS_LENGTH + 1) })],
          100,
        ).error,
      ).toBe('Other Payment Details must be at most 500 characters.');
      const legs = Array.from({ length: MAX_DESK_SALE_PAYMENTS + 1 }, (_, index) =>
        makeLeg({ legId: `leg-${index}`, paymentCode: `pm-${index}`, amountRaw: '1.00' }),
      );
      expect(validateCorrectionPayments(legs, 1000).error).toBe(DESK_SALE_PAYMENTS_EXCEEDED_MESSAGE);
    });

    it('requires non-blank Other details and trims them into the leg', () => {
      const blank = validateCorrectionPayments([makeLeg({ paymentCode: OTHER_PAYMENT_CODE, amountRaw: '5.00' })], 500);
      expect(blank.error).toBe('Other Payment Details must be non-blank text.');
      expect(blank.payments).toEqual([{ paymentMethodCode: OTHER_PAYMENT_CODE, amountCents: 500, otherDetails: null }]);

      const trimmed = validateCorrectionPayments(
        [makeLeg({ paymentCode: OTHER_PAYMENT_CODE, amountRaw: '5.00', otherDetails: '  gift  ' })],
        500,
      );
      expect(trimmed.error).toBeNull();
      expect(trimmed.payments[0].otherDetails).toBe('gift');
    });
  });
});
