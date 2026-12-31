/**
 * Tests for lib/salesDeskMath (Show & Sell Sales Desk quick entry).
 *
 * The spreadsheet row draft field is named `qtys` (per the Sales Desk UX
 * spec) and the inactive custom fixture is `pm-oldpay`; neither is a
 * dictionary word.
 * cspell:ignore qtys oldpay
 *
 * Covers the payment-option ordering (Cash, Check, active customs, Other
 * last), the raw quantity parser (blank/zero skipping, whole-number and
 * cap validation), and both plan builders: happy paths, blank/"0" cell
 * skipping, live per-product/per-method/grand totals, invalid whole
 * numbers, missing and oversized Other details (the 500-char backend
 * MAX_REASON_LEN cap), the 50-line backend MAX_SALE_LINES cap, aggregate
 * allocation overflow across multiple columns/rows, the post-finalized
 * bypass, and empty submissions.
 */

import { describe, it, expect } from 'vitest';
import {
  buildSpreadsheetSalesPlan,
  buildTalliedSalesPlan,
  DESK_SALE_LINES_EXCEEDED_MESSAGE,
  EMPTY_DESK_BATCH_MESSAGE,
  MAX_DESK_SALE_LINES,
  MAX_OTHER_DETAILS_LENGTH,
  orderSalesPaymentOptions,
  parseDeskQuantity,
} from '../../src/lib/salesDeskMath';
import type {
  DeskPaymentMethod,
  DeskProduct,
  DeskQuantityGrid,
  DeskSpreadsheetRowDraft,
} from '../../src/lib/salesDeskMath';

/** The test catalog: Caramel Corn at $5.00 and Kettle Corn at $3.00. */
const PRODUCTS: DeskProduct[] = [
  { productId: 'prod-corn', productName: 'Caramel Corn', priceCents: 500 },
  { productId: 'prod-kettle', productName: 'Kettle Corn', priceCents: 300 },
];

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

/** One spreadsheet row draft; overrides replace individual fields. */
const makeRow = (overrides: Partial<DeskSpreadsheetRowDraft> = {}): DeskSpreadsheetRowDraft => ({
  rowId: 'row-1',
  paymentCode: 'CASH',
  otherDetails: '',
  qtys: {},
  ...overrides,
});

describe('lib/salesDeskMath', () => {
  describe('orderSalesPaymentOptions', () => {
    it('orders Cash, Check, active customs, and Other last', () => {
      expect(OPTIONS).toEqual([
        { code: 'CASH', label: 'Cash' },
        { code: 'CHECK', label: 'Check' },
        { code: 'pm-venmo', label: 'Venmo' },
        { code: 'OTHER', label: 'Other' },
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

  describe('buildTalliedSalesPlan', () => {
    it('plans one sale per payment column with live totals', () => {
      const grid: DeskQuantityGrid = {
        CASH: { 'prod-corn': '2', 'prod-kettle': '1' },
        'pm-venmo': { 'prod-corn': '1' },
      };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '', PLENTY, true);

      expect(plan.error).toBeNull();
      expect(plan.sales).toEqual([
        {
          groupKey: 'CASH',
          paymentCode: 'CASH',
          otherDetails: null,
          lineItems: [
            { productId: 'prod-corn', immediateQty: 2, weOweQty: 0 },
            { productId: 'prod-kettle', immediateQty: 1, weOweQty: 0 },
          ],
        },
        {
          groupKey: 'pm-venmo',
          paymentCode: 'pm-venmo',
          otherDetails: null,
          lineItems: [{ productId: 'prod-corn', immediateQty: 1, weOweQty: 0 }],
        },
      ]);
      // Cash: 2*500 + 1*300 = 1300; Venmo: 1*500 = 500; grand 1800; 4 units.
      expect(plan.totalsByProduct).toEqual({ 'prod-corn': 3, 'prod-kettle': 1 });
      expect(plan.totalsByMethod).toEqual({ CASH: 1300, 'pm-venmo': 500 });
      expect(plan.grandTotalCents).toBe(1800);
      expect(plan.totalUnits).toBe(4);
    });

    it('skips blank and zero cells without planning a sale for them', () => {
      const grid: DeskQuantityGrid = {
        CASH: { 'prod-corn': '0', 'prod-kettle': '' },
        CHECK: { 'prod-corn': '   ' },
      };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '', PLENTY, true);

      expect(plan.sales).toEqual([]);
      expect(plan.totalsByProduct).toEqual({});
      expect(plan.totalsByMethod).toEqual({});
      expect(plan.grandTotalCents).toBe(0);
      expect(plan.totalUnits).toBe(0);
      expect(plan.error).toBe(EMPTY_DESK_BATCH_MESSAGE);
    });

    it('refuses a batch with no sale of at least one unit', () => {
      const plan = buildTalliedSalesPlan({}, PRODUCTS, OPTIONS, '', PLENTY, true);
      expect(plan.sales).toEqual([]);
      expect(plan.error).toBe(EMPTY_DESK_BATCH_MESSAGE);
    });

    it('refuses invalid quantities by product name', () => {
      const grid: DeskQuantityGrid = { CASH: { 'prod-kettle': 'abc' } };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '', PLENTY, true);
      expect(plan.error).toBe('Quantity for Kettle Corn must be a whole number from 0 to 1,000,000.');

      const overCap: DeskQuantityGrid = { CASH: { 'prod-corn': '1000001' } };
      expect(buildTalliedSalesPlan(overCap, PRODUCTS, OPTIONS, '', PLENTY, true).error).toBe(
        'Quantity for Caramel Corn must be a whole number from 0 to 1,000,000.',
      );
    });

    it('requires non-blank Other details when the Other column carries units', () => {
      const grid: DeskQuantityGrid = { OTHER: { 'prod-corn': '1' } };
      const blank = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '', PLENTY, true);
      expect(blank.error).toBe('Other Payment Details must be non-blank text.');

      const whitespace = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '   ', PLENTY, true);
      expect(whitespace.error).toBe('Other Payment Details must be non-blank text.');
    });

    it('caps Other details at 500 characters (backend MAX_REASON_LEN)', () => {
      expect(MAX_OTHER_DETAILS_LENGTH).toBe(500);
      const grid: DeskQuantityGrid = { OTHER: { 'prod-corn': '1' } };

      // 400 characters fit under the cap.
      const accepted = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, 'a'.repeat(400), PLENTY, true);
      expect(accepted.error).toBeNull();
      expect(accepted.sales[0].otherDetails).toBe('a'.repeat(400));

      // 501 characters is refused with the cap named.
      const refused = buildTalliedSalesPlan(
        grid,
        PRODUCTS,
        OPTIONS,
        'a'.repeat(MAX_OTHER_DETAILS_LENGTH + 1),
        PLENTY,
        true,
      );
      expect(refused.error).toBe('Other Payment Details must be at most 500 characters.');
    });

    it('submits trimmed Other details only on the Other sale', () => {
      const grid: DeskQuantityGrid = {
        CASH: { 'prod-corn': '1' },
        OTHER: { 'prod-kettle': '2' },
      };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '  check #1234  ', PLENTY, true);
      expect(plan.error).toBeNull();
      expect(plan.sales.map((entry) => entry.otherDetails)).toEqual([null, 'check #1234']);
    });

    it('ignores the Other details text when the Other column is empty', () => {
      const grid: DeskQuantityGrid = { CASH: { 'prod-corn': '1' } };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, 'leftover', PLENTY, true);
      expect(plan.error).toBeNull();
      expect(plan.sales).toHaveLength(1);
    });

    it('refuses an aggregate overflow across payment columns before any sale', () => {
      // Cash 2 + Venmo 2 = 4 units against an open allocation of 3.
      const grid: DeskQuantityGrid = {
        CASH: { 'prod-corn': '2' },
        'pm-venmo': { 'prod-corn': '2' },
      };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '', { 'prod-corn': 3 }, true);
      expect(plan.error).toBe('Caramel Corn: entered 4 units but only 3 remain in the open allocation.');
    });

    it('treats a product with no open allocation entry as zero remaining', () => {
      const grid: DeskQuantityGrid = { CASH: { 'prod-kettle': '1' } };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '', { 'prod-corn': 5 }, true);
      expect(plan.error).toBe('Kettle Corn: entered 1 unit but only 0 remain in the open allocation.');
    });

    it('accepts a batch that exactly fits the allocation', () => {
      const grid: DeskQuantityGrid = { CASH: { 'prod-corn': '2' }, 'pm-venmo': { 'prod-corn': '1' } };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '', { 'prod-corn': 3 }, true);
      expect(plan.error).toBeNull();
      expect(plan.sales).toHaveLength(2);
    });

    it('bypasses the allocation check once the event is finalized', () => {
      const grid: DeskQuantityGrid = { CASH: { 'prod-corn': '9' } };
      const plan = buildTalliedSalesPlan(grid, PRODUCTS, OPTIONS, '', { 'prod-corn': 0 }, false);
      expect(plan.error).toBeNull();
      expect(plan.sales[0].lineItems).toEqual([{ productId: 'prod-corn', immediateQty: 9, weOweQty: 0 }]);
    });
  });

  describe('buildSpreadsheetSalesPlan', () => {
    it('plans one sale per non-empty row in row order with live totals', () => {
      const rows: DeskSpreadsheetRowDraft[] = [
        makeRow({ rowId: 'row-1', qtys: { 'prod-corn': '2' } }),
        makeRow({ rowId: 'row-2', paymentCode: 'pm-venmo', qtys: { 'prod-kettle': '1' } }),
        makeRow({ rowId: 'row-3' }),
      ];
      const plan = buildSpreadsheetSalesPlan(rows, PRODUCTS, PLENTY, true);

      expect(plan.error).toBeNull();
      expect(plan.sales.map((entry) => entry.groupKey)).toEqual(['row-1', 'row-2']);
      expect(plan.sales[0]).toMatchObject({ paymentCode: 'CASH', otherDetails: null });
      expect(plan.sales[1]).toMatchObject({
        paymentCode: 'pm-venmo',
        lineItems: [{ productId: 'prod-kettle', immediateQty: 1, weOweQty: 0 }],
      });
      expect(plan.totalsByProduct).toEqual({ 'prod-corn': 2, 'prod-kettle': 1 });
      expect(plan.totalsByMethod).toEqual({ CASH: 1000, 'pm-venmo': 300 });
      expect(plan.grandTotalCents).toBe(1300);
      expect(plan.totalUnits).toBe(3);
    });

    it('keeps two rows on the same payment method as separate sales', () => {
      const rows: DeskSpreadsheetRowDraft[] = [
        makeRow({ rowId: 'row-1', qtys: { 'prod-corn': '1' } }),
        makeRow({ rowId: 'row-2', qtys: { 'prod-corn': '2' } }),
      ];
      const plan = buildSpreadsheetSalesPlan(rows, PRODUCTS, PLENTY, true);
      expect(plan.sales.map((entry) => entry.groupKey)).toEqual(['row-1', 'row-2']);
      // The method totals merge the two rows' cents into one Cash figure.
      expect(plan.totalsByMethod).toEqual({ CASH: 1500 });
    });

    it('refuses invalid quantities by product name', () => {
      const rows: DeskSpreadsheetRowDraft[] = [makeRow({ qtys: { 'prod-corn': '2.5' } })];
      const plan = buildSpreadsheetSalesPlan(rows, PRODUCTS, PLENTY, true);
      expect(plan.error).toBe('Quantity for Caramel Corn must be a whole number from 0 to 1,000,000.');
    });

    it('validates each Other row\'s details independently', () => {
      const rows: DeskSpreadsheetRowDraft[] = [
        makeRow({ rowId: 'row-1', paymentCode: 'OTHER', qtys: { 'prod-corn': '1' } }),
        makeRow({ rowId: 'row-2', paymentCode: 'OTHER', otherDetails: 'Venmo $5', qtys: { 'prod-corn': '1' } }),
      ];
      const plan = buildSpreadsheetSalesPlan(rows, PRODUCTS, PLENTY, true);
      expect(plan.error).toBe('Other Payment Details must be non-blank text.');

      const fixed: DeskSpreadsheetRowDraft[] = [
        makeRow({ rowId: 'row-1', paymentCode: 'OTHER', otherDetails: '  split tender  ', qtys: { 'prod-corn': '1' } }),
        makeRow({ rowId: 'row-2', paymentCode: 'OTHER', otherDetails: 'Venmo $5', qtys: { 'prod-corn': '1' } }),
      ];
      const ok = buildSpreadsheetSalesPlan(fixed, PRODUCTS, PLENTY, true);
      expect(ok.error).toBeNull();
      expect(ok.sales.map((entry) => entry.otherDetails)).toEqual(['split tender', 'Venmo $5']);
    });

    it('ignores Other details on rows paid another way', () => {
      const rows: DeskSpreadsheetRowDraft[] = [
        makeRow({ rowId: 'row-1', qtys: { 'prod-corn': '1' }, otherDetails: 'stray text' }),
      ];
      const plan = buildSpreadsheetSalesPlan(rows, PRODUCTS, PLENTY, true);
      expect(plan.error).toBeNull();
      expect(plan.sales[0].otherDetails).toBeNull();
    });

    it('refuses an aggregate overflow across rows', () => {
      // Row 1 Cash 2 + row 2 Cash 2 = 4 units against an open allocation of 3.
      const rows: DeskSpreadsheetRowDraft[] = [
        makeRow({ rowId: 'row-1', qtys: { 'prod-corn': '2' } }),
        makeRow({ rowId: 'row-2', qtys: { 'prod-corn': '2' } }),
      ];
      const plan = buildSpreadsheetSalesPlan(rows, PRODUCTS, { 'prod-corn': 3 }, true);
      expect(plan.error).toBe('Caramel Corn: entered 4 units but only 3 remain in the open allocation.');
    });

    it('bypasses the allocation check once the event is finalized', () => {
      const rows: DeskSpreadsheetRowDraft[] = [makeRow({ qtys: { 'prod-corn': '50' } })];
      const plan = buildSpreadsheetSalesPlan(rows, PRODUCTS, { 'prod-corn': 1 }, false);
      expect(plan.error).toBeNull();
      expect(plan.sales).toHaveLength(1);
    });

    it('refuses a batch of only blank rows', () => {
      const rows: DeskSpreadsheetRowDraft[] = [makeRow({ rowId: 'row-1' }), makeRow({ rowId: 'row-2', qtys: { 'prod-corn': '0' } })];
      const plan = buildSpreadsheetSalesPlan(rows, PRODUCTS, PLENTY, true);
      expect(plan.sales).toEqual([]);
      expect(plan.error).toBe(EMPTY_DESK_BATCH_MESSAGE);
    });
  });

  describe('sale line cap (backend MAX_SALE_LINES)', () => {
    /** A catalog of `count` products, each at $1.00. */
    const manyProducts = (count: number): DeskProduct[] =>
      Array.from({ length: count }, (_, index) => ({
        productId: `prod-${index}`,
        productName: `Product ${index}`,
        priceCents: 100,
      }));

    /** One tally cell per product in a single Cash column. */
    const oneUnitPerProduct = (products: DeskProduct[]): DeskQuantityGrid => ({
      CASH: Object.fromEntries(products.map((product) => [product.productId, '1'])),
    });

    it('caps a sale at 50 lines', () => {
      expect(MAX_DESK_SALE_LINES).toBe(50);
    });

    it('plans a tallied sale of exactly 50 lines', () => {
      const products = manyProducts(MAX_DESK_SALE_LINES);
      const plan = buildTalliedSalesPlan(oneUnitPerProduct(products), products, OPTIONS, '', {}, false);
      expect(plan.error).toBeNull();
      expect(plan.sales[0].lineItems).toHaveLength(MAX_DESK_SALE_LINES);
    });

    it('refuses a 51-line tallied sale upfront with the backend message', () => {
      const products = manyProducts(MAX_DESK_SALE_LINES + 1);
      const plan = buildTalliedSalesPlan(oneUnitPerProduct(products), products, OPTIONS, '', {}, false);
      expect(plan.error).toBe(DESK_SALE_LINES_EXCEEDED_MESSAGE);
      expect(plan.error).toBe('A sale is limited to 50 lines.');
    });

    it('refuses a 51-line spreadsheet row upfront too', () => {
      const products = manyProducts(MAX_DESK_SALE_LINES + 1);
      const qtys = Object.fromEntries(products.map((product) => [product.productId, '1']));
      const rows: DeskSpreadsheetRowDraft[] = [makeRow({ qtys })];
      const plan = buildSpreadsheetSalesPlan(rows, products, {}, false);
      expect(plan.error).toBe(DESK_SALE_LINES_EXCEEDED_MESSAGE);
    });
  });
});
