import { describe, it, expect } from 'vitest';
import type { FulfillmentRecord, ScoutCustodyRow } from '../../src/lib/inventoryMath';
import {
  getCouncilNeedsSummary,
  getLineRemainingQty,
  isFulfillmentReversed,
  groupCustodyByScout,
  buildReturnStockItems,
  buildReceiptBatchItems,
  buildIssueBatchItems,
  formatMovementDelta,
  MAX_RECEIPT_QTY,
  MAX_RECEIPT_PRODUCTS,
  MAX_ISSUE_PRODUCTS,
} from '../../src/lib/inventoryMath';

describe('lib/inventoryMath', () => {
  describe('getCouncilNeedsSummary', () => {
    const position = { physicalStockCouncilNeed: 12, afterAssignmentsCouncilNeed: 8 };

    it('highlights the physical-stock reading first on the PHYSICAL_STOCK basis', () => {
      expect(getCouncilNeedsSummary(position, 'PHYSICAL_STOCK')).toEqual({
        primaryLabel: 'Physical Stock',
        primaryQty: 12,
        secondaryLabel: 'After Assignments',
        secondaryQty: 8,
      });
    });

    it('highlights the after-assignments reading first on the AFTER_ASSIGNMENTS basis', () => {
      expect(getCouncilNeedsSummary(position, 'AFTER_ASSIGNMENTS')).toEqual({
        primaryLabel: 'After Assignments',
        primaryQty: 8,
        secondaryLabel: 'Physical Stock',
        secondaryQty: 12,
      });
    });

    it('carries zero-need readings through unchanged', () => {
      const zeroPosition = { physicalStockCouncilNeed: 0, afterAssignmentsCouncilNeed: 0 };
      expect(getCouncilNeedsSummary(zeroPosition, 'PHYSICAL_STOCK')).toEqual({
        primaryLabel: 'Physical Stock',
        primaryQty: 0,
        secondaryLabel: 'After Assignments',
        secondaryQty: 0,
      });
    });
  });

  describe('getLineRemainingQty', () => {
    it('subtracts the fulfilled quantity from the ordered quantity', () => {
      expect(getLineRemainingQty({ quantity: 10, fulfilledQuantity: 4 })).toBe(6);
    });

    it('treats a missing fulfilledQuantity as zero', () => {
      expect(getLineRemainingQty({ quantity: 7 })).toBe(7);
    });

    it('treats a null fulfilledQuantity as zero', () => {
      expect(getLineRemainingQty({ quantity: 7, fulfilledQuantity: null })).toBe(7);
    });

    it('counts a zero fulfilledQuantity as present, not missing', () => {
      expect(getLineRemainingQty({ quantity: 3, fulfilledQuantity: 0 })).toBe(3);
    });

    it('clamps an over-fulfilled line to zero', () => {
      expect(getLineRemainingQty({ quantity: 2, fulfilledQuantity: 5 })).toBe(0);
    });

    it('renders a fully fulfilled line as zero remaining', () => {
      expect(getLineRemainingQty({ quantity: 5, fulfilledQuantity: 5 })).toBe(0);
    });
  });

  describe('isFulfillmentReversed', () => {
    const fulfillment: FulfillmentRecord = { fulfillmentId: 'f1', recordType: 'FULFILLMENT', reversalOfFulfillmentId: null };
    const reversal: FulfillmentRecord = { fulfillmentId: 'f2', recordType: 'REVERSAL', reversalOfFulfillmentId: 'f1' };

    it('is true when a REVERSAL record reverses the fulfillment', () => {
      expect(isFulfillmentReversed('f1', [fulfillment, reversal])).toBe(true);
    });

    it('is false when the fulfillment record list is empty', () => {
      expect(isFulfillmentReversed('f1', [])).toBe(false);
    });

    it('is false when only a FULFILLMENT record exists', () => {
      expect(isFulfillmentReversed('f1', [fulfillment])).toBe(false);
    });

    it('is false for a REVERSAL record that targets another fulfillment', () => {
      const otherReversal: FulfillmentRecord = { fulfillmentId: 'f2', recordType: 'REVERSAL', reversalOfFulfillmentId: 'other' };
      expect(isFulfillmentReversed('f1', [otherReversal])).toBe(false);
    });

    it('is false for a REVERSAL record with no reversal target', () => {
      const untethered: FulfillmentRecord = { fulfillmentId: 'f2', recordType: 'REVERSAL', reversalOfFulfillmentId: null };
      expect(isFulfillmentReversed('f1', [untethered])).toBe(false);
    });

    it('ignores a FULFILLMENT record even when it carries the reversal id', () => {
      const misTyped: FulfillmentRecord = { fulfillmentId: 'f9', recordType: 'FULFILLMENT', reversalOfFulfillmentId: 'f1' };
      expect(isFulfillmentReversed('f1', [misTyped])).toBe(false);
    });
  });

  describe('groupCustodyByScout', () => {
    const row = (profileId: string, productId: string, withScoutQty: number): ScoutCustodyRow => ({
      profileId,
      sellerName: `Scout ${profileId}`,
      campaignId: 'camp-1',
      productId,
      productName: `Product ${productId}`,
      withScoutQty,
      version: 1,
    });

    it('returns no groups for no balances', () => {
      expect(groupCustodyByScout([])).toEqual([]);
    });

    it('groups a single balance into a single group', () => {
      const groups = groupCustodyByScout([row('p1', 'prod-a', 4)]);
      expect(groups).toHaveLength(1);
      expect(groups[0]).toEqual({
        profileId: 'p1',
        sellerName: 'Scout p1',
        campaignId: 'camp-1',
        totalQty: 4,
        items: [row('p1', 'prod-a', 4)],
      });
    });

    it('sums custody quantities and collects every item per scout', () => {
      const groups = groupCustodyByScout([row('p1', 'prod-a', 4), row('p1', 'prod-b', 2)]);
      expect(groups).toHaveLength(1);
      expect(groups[0].totalQty).toBe(6);
      expect(groups[0].items).toHaveLength(2);
    });

    it('keeps scouts in first-seen order', () => {
      const groups = groupCustodyByScout([row('p2', 'prod-a', 1), row('p1', 'prod-b', 2), row('p2', 'prod-c', 3)]);
      expect(groups.map((group) => group.profileId)).toEqual(['p2', 'p1']);
      expect(groups[0].totalQty).toBe(4);
      expect(groups[1].totalQty).toBe(2);
    });

    it('carries a null sellerName through', () => {
      const anonymous = { ...row('p1', 'prod-a', 4), sellerName: null };
      const groups = groupCustodyByScout([anonymous]);
      expect(groups[0].sellerName).toBeNull();
    });
  });

  describe('buildReturnStockItems', () => {
    const balances = [
      {
        profileId: 'p1',
        sellerName: 'Scout p1',
        campaignId: 'camp-1',
        productId: 'prod-a',
        productName: 'Product A',
        withScoutQty: 5,
        version: 3,
      },
      {
        profileId: 'p1',
        sellerName: 'Scout p1',
        campaignId: 'camp-1',
        productId: 'prod-b',
        productName: 'Product B',
        withScoutQty: 2,
        version: 7,
      },
    ];

    it('builds an empty batch from an empty draft', () => {
      expect(buildReturnStockItems({}, balances)).toEqual({ items: [], error: null });
    });

    it('drops untouched draft fields while keeping the typed ones', () => {
      const result = buildReturnStockItems({ 'prod-a': '', 'prod-b': '2' }, balances);
      expect(result.items).toEqual([{ productId: 'prod-b', quantity: 2, expectedCustodyVersion: 7 }]);
      expect(result.error).toBeNull();
    });

    it('drops whitespace-only draft fields', () => {
      const result = buildReturnStockItems({ 'prod-a': '   ', 'prod-b': '1' }, balances);
      expect(result.items).toEqual([{ productId: 'prod-b', quantity: 1, expectedCustodyVersion: 7 }]);
      expect(result.error).toBeNull();
    });

    it('converts valid entries with their custody versions', () => {
      expect(buildReturnStockItems({ 'prod-a': '3', 'prod-b': '2' }, balances)).toEqual({
        items: [
          { productId: 'prod-a', quantity: 3, expectedCustodyVersion: 3 },
          { productId: 'prod-b', quantity: 2, expectedCustodyVersion: 7 },
        ],
        error: null,
      });
    });

    it('accepts a quantity exactly equal to the custody balance', () => {
      const result = buildReturnStockItems({ 'prod-b': '2' }, balances);
      expect(result.error).toBeNull();
      expect(result.items).toEqual([{ productId: 'prod-b', quantity: 2, expectedCustodyVersion: 7 }]);
    });

    it('trims surrounding whitespace from typed quantities', () => {
      const result = buildReturnStockItems({ 'prod-a': ' 4 ' }, balances);
      expect(result.items).toEqual([{ productId: 'prod-a', quantity: 4, expectedCustodyVersion: 3 }]);
    });

    it('rejects non-integer quantities', () => {
      expect(buildReturnStockItems({ 'prod-a': '2.5' }, balances)).toEqual({
        items: [],
        error: 'Enter a positive whole number for product prod-a.',
      });
    });

    it('rejects negative quantities', () => {
      expect(buildReturnStockItems({ 'prod-a': '-1' }, balances).error).toBe(
        'Enter a positive whole number for product prod-a.',
      );
    });

    it('rejects zero quantities', () => {
      expect(buildReturnStockItems({ 'prod-a': '0' }, balances).error).toBe(
        'Enter a positive whole number for product prod-a.',
      );
    });

    it('rejects non-numeric quantities', () => {
      expect(buildReturnStockItems({ 'prod-a': 'abc' }, balances).error).toBe(
        'Enter a positive whole number for product prod-a.',
      );
    });

    it('rejects quantities over the scout custody', () => {
      expect(buildReturnStockItems({ 'prod-a': '6' }, balances)).toEqual({
        items: [],
        error: 'Cannot return 6 of product prod-a: only 5 in custody.',
      });
    });

    it('rejects products with no custody balance', () => {
      expect(buildReturnStockItems({ 'prod-z': '1' }, balances)).toEqual({
        items: [],
        error: 'No custody balance found for product prod-z.',
      });
    });

    it('rejects the whole batch on the first invalid entry', () => {
      expect(buildReturnStockItems({ 'prod-a': '3', 'prod-b': 'x', 'prod-z': '1' }, balances)).toEqual({
        items: [],
        error: 'Enter a positive whole number for product prod-b.',
      });
    });

    it('accepts a batch of exactly 29 products and rejects 30', () => {
      const manyBalances = Array.from({ length: 30 }, (_, index) => ({
        ...balances[0],
        productId: `prod-${index}`,
      }));
      const draft = (count: number) =>
        Object.fromEntries(Array.from({ length: count }, (_, index) => [`prod-${index}`, '1']));

      const ok = buildReturnStockItems(draft(29), manyBalances);
      expect(ok.error).toBeNull();
      expect(ok.items).toHaveLength(29);

      expect(buildReturnStockItems(draft(30), manyBalances)).toEqual({
        items: [],
        error: 'A return batch is limited to 29 products.',
      });
    });
  });

  describe('buildReceiptBatchItems', () => {
    const products = [
      { productId: 'prod-a', productName: 'Product A' },
      { productId: 'prod-b', productName: 'Product B' },
      { productId: 'prod-c', productName: 'Product C' },
    ];

    it('builds an empty batch from an empty draft', () => {
      expect(buildReceiptBatchItems({}, products)).toEqual({ items: [], totalUnits: 0, error: null });
    });

    it('builds lines for every typed product, summing totalUnits', () => {
      const result = buildReceiptBatchItems({ 'prod-a': '3', 'prod-b': '2', 'prod-c': '1' }, products);
      expect(result).toEqual({
        items: [
          { productId: 'prod-a', quantity: 3 },
          { productId: 'prod-b', quantity: 2 },
          { productId: 'prod-c', quantity: 1 },
        ],
        totalUnits: 6,
        error: null,
      });
    });

    it('emits items in product-table order, not draft-map key order', () => {
      const reordered = [
        { productId: 'prod-c', productName: 'Product C' },
        { productId: 'prod-a', productName: 'Product A' },
      ];
      const draft = { 'prod-a': '1', 'prod-c': '3' };
      const result = buildReceiptBatchItems(draft, reordered);
      expect(result.items).toEqual([
        { productId: 'prod-c', quantity: 3 },
        { productId: 'prod-a', quantity: 1 },
      ]);
      expect(result.totalUnits).toBe(4);
    });

    it('skips blank, whitespace-only, and exact-zero entries', () => {
      const result = buildReceiptBatchItems(
        { 'prod-a': '', 'prod-b': '   ', 'prod-c': '0' },
        products,
      );
      expect(result).toEqual({ items: [], totalUnits: 0, error: null });
    });

    it('skips a zero-typed row while keeping the other typed rows', () => {
      const result = buildReceiptBatchItems(
        { 'prod-a': ' 0 ', 'prod-b': '2', 'prod-c': '' },
        products,
      );
      expect(result).toEqual({
        items: [{ productId: 'prod-b', quantity: 2 }],
        totalUnits: 2,
        error: null,
      });
    });

    it('trims surrounding whitespace from typed quantities', () => {
      const result = buildReceiptBatchItems({ 'prod-a': ' 4 ' }, products);
      expect(result.items).toEqual([{ productId: 'prod-a', quantity: 4 }]);
      expect(result.totalUnits).toBe(4);
      expect(result.error).toBeNull();
    });

    it('rejects negative quantities with the product name', () => {
      expect(buildReceiptBatchItems({ 'prod-b': '-1' }, products)).toEqual({
        items: [],
        totalUnits: 0,
        error: 'Enter a whole number for Product B.',
      });
    });

    it('rejects decimal quantities with the product name', () => {
      expect(buildReceiptBatchItems({ 'prod-b': '2.5' }, products).error).toBe(
        'Enter a whole number for Product B.',
      );
    });

    it('rejects non-numeric quantities with the product name', () => {
      expect(buildReceiptBatchItems({ 'prod-b': 'abc' }, products).error).toBe(
        'Enter a whole number for Product B.',
      );
    });

    it('rejects the whole batch on the first invalid row, naming that product', () => {
      expect(buildReceiptBatchItems({ 'prod-a': '3', 'prod-b': 'x', 'prod-c': '1' }, products)).toEqual({
        items: [],
        totalUnits: 0,
        error: 'Enter a whole number for Product B.',
      });
    });

    it('rejects a quantity above the per-product receipt cap', () => {
      expect(buildReceiptBatchItems({ 'prod-a': String(MAX_RECEIPT_QTY + 1) }, products)).toEqual({
        items: [],
        totalUnits: 0,
        error: 'Quantity for Product A cannot exceed 100,000.',
      });
    });

    it('accepts a quantity exactly at the per-product receipt cap', () => {
      const result = buildReceiptBatchItems({ 'prod-a': String(MAX_RECEIPT_QTY) }, products);
      expect(result.error).toBeNull();
      expect(result.items).toEqual([{ productId: 'prod-a', quantity: MAX_RECEIPT_QTY }]);
      expect(result.totalUnits).toBe(MAX_RECEIPT_QTY);
    });

    it('accepts a batch of exactly the product cap and rejects one product over', () => {
      const manyProducts = Array.from({ length: MAX_RECEIPT_PRODUCTS + 1 }, (_, index) => ({
        productId: `prod-${index}`,
        productName: `Product ${index}`,
      }));
      const draft = (count: number) =>
        Object.fromEntries(Array.from({ length: count }, (_, index) => [`prod-${index}`, '1']));

      const ok = buildReceiptBatchItems(draft(MAX_RECEIPT_PRODUCTS), manyProducts);
      expect(ok.error).toBeNull();
      expect(ok.items).toHaveLength(MAX_RECEIPT_PRODUCTS);

      expect(buildReceiptBatchItems(draft(MAX_RECEIPT_PRODUCTS + 1), manyProducts)).toEqual({
        items: [],
        totalUnits: 0,
        error: 'A receipt batch is limited to 45 products.',
      });
    });

    it('ignores draft entries whose product is not on the table', () => {
      const result = buildReceiptBatchItems({ 'prod-a': '2', 'prod-zzz': '9' }, [products[0]]);
      expect(result).toEqual({ items: [{ productId: 'prod-a', quantity: 2 }], totalUnits: 2, error: null });
    });

    it('returns an empty error-free batch when every row is blank or zero', () => {
      const result = buildReceiptBatchItems(
        { 'prod-a': '', 'prod-b': ' 0 ', 'prod-c': '   ' },
        products,
      );
      expect(result).toEqual({ items: [], totalUnits: 0, error: null });
    });
  });

  describe('buildIssueBatchItems', () => {
    const products = [
      { productId: 'prod-a', productName: 'Product A', availableQty: 5 },
      { productId: 'prod-b', productName: 'Product B', availableQty: 2 },
      { productId: 'prod-c', productName: 'Product C' },
    ];

    it('builds an empty batch from an empty draft', () => {
      expect(buildIssueBatchItems({}, products)).toEqual({ items: [], totalUnits: 0, error: null });
    });

    it('builds lines for every typed product, summing totalUnits', () => {
      const result = buildIssueBatchItems({ 'prod-a': '3', 'prod-b': '1', 'prod-c': '4' }, products);
      expect(result).toEqual({
        items: [
          { productId: 'prod-a', quantity: 3 },
          { productId: 'prod-b', quantity: 1 },
          { productId: 'prod-c', quantity: 4 },
        ],
        totalUnits: 8,
        error: null,
      });
    });

    it('emits items in product-table order, not draft-map key order', () => {
      const reordered = [
        { productId: 'prod-c', productName: 'Product C' },
        { productId: 'prod-a', productName: 'Product A', availableQty: 5 },
      ];
      const result = buildIssueBatchItems({ 'prod-a': '1', 'prod-c': '3' }, reordered);
      expect(result.items).toEqual([
        { productId: 'prod-c', quantity: 3 },
        { productId: 'prod-a', quantity: 1 },
      ]);
      expect(result.totalUnits).toBe(4);
    });

    it('skips blank, whitespace-only, and exact-zero entries', () => {
      const result = buildIssueBatchItems(
        { 'prod-a': '', 'prod-b': '   ', 'prod-c': '0' },
        products,
      );
      expect(result).toEqual({ items: [], totalUnits: 0, error: null });
    });

    it('skips a zero-typed row while keeping the other typed rows', () => {
      const result = buildIssueBatchItems({ 'prod-a': ' 2 ', 'prod-b': '0', 'prod-c': '' }, products);
      expect(result).toEqual({
        items: [{ productId: 'prod-a', quantity: 2 }],
        totalUnits: 2,
        error: null,
      });
    });

    it('accepts a quantity exactly equal to the available kernel stock', () => {
      const result = buildIssueBatchItems({ 'prod-b': '2' }, products);
      expect(result.error).toBeNull();
      expect(result.items).toEqual([{ productId: 'prod-b', quantity: 2 }]);
    });

    it('rejects invalid input with the product name', () => {
      expect(buildIssueBatchItems({ 'prod-a': 'abc' }, products).error).toBe(
        'Enter a whole number for Product A.',
      );
      expect(buildIssueBatchItems({ 'prod-a': '-1' }, products).error).toBe(
        'Enter a whole number for Product A.',
      );
      expect(buildIssueBatchItems({ 'prod-a': '1.5' }, products).error).toBe(
        'Enter a whole number for Product A.',
      );
    });

    it('rejects a quantity over the available kernel stock, naming the product and the count', () => {
      expect(buildIssueBatchItems({ 'prod-b': '3' }, products)).toEqual({
        items: [],
        totalUnits: 0,
        error: 'Cannot issue 3 of Product B: only 2 available.',
      });
    });

    it('rejects any positive quantity when the available stock is zero', () => {
      const zeroStock = [{ productId: 'prod-z', productName: 'Product Z', availableQty: 0 }];
      expect(buildIssueBatchItems({ 'prod-z': '1' }, zeroStock)).toEqual({
        items: [],
        totalUnits: 0,
        error: 'Cannot issue 1 of Product Z: only 0 available.',
      });
    });

    it('allows any positive quantity when availableQty is omitted', () => {
      const result = buildIssueBatchItems({ 'prod-c': '999999' }, products);
      expect(result.error).toBeNull();
      expect(result.items).toEqual([{ productId: 'prod-c', quantity: 999999 }]);
      expect(result.totalUnits).toBe(999999);
    });

    it('rejects the whole batch on the first invalid row', () => {
      expect(buildIssueBatchItems({ 'prod-a': '3', 'prod-b': 'x', 'prod-c': '1' }, products)).toEqual({
        items: [],
        totalUnits: 0,
        error: 'Enter a whole number for Product B.',
      });
    });

    it('accepts a batch of exactly the product cap and rejects one product over', () => {
      const manyProducts = Array.from({ length: MAX_ISSUE_PRODUCTS + 1 }, (_, index) => ({
        productId: `prod-${index}`,
        productName: `Product ${index}`,
      }));
      const draft = (count: number) =>
        Object.fromEntries(Array.from({ length: count }, (_, index) => [`prod-${index}`, '1']));

      const ok = buildIssueBatchItems(draft(MAX_ISSUE_PRODUCTS), manyProducts);
      expect(ok.error).toBeNull();
      expect(ok.items).toHaveLength(MAX_ISSUE_PRODUCTS);

      expect(buildIssueBatchItems(draft(MAX_ISSUE_PRODUCTS + 1), manyProducts)).toEqual({
        items: [],
        totalUnits: 0,
        error: 'An issue batch is limited to 29 products.',
      });
    });

    it('returns an empty error-free batch when every row is blank or zero', () => {
      const result = buildIssueBatchItems(
        { 'prod-a': '  ', 'prod-b': '00', 'prod-c': '' },
        products,
      );
      expect(result).toEqual({ items: [], totalUnits: 0, error: null });
    });
  });

  describe('formatMovementDelta', () => {
    it('summarizes the non-zero deltas with their signs', () => {
      expect(
        formatMovementDelta({ physicalDelta: 4, soldInPossessionDelta: 0, councilOnOrderDelta: -1, custodyDelta: 2 }),
      ).toBe('Physical +4, On Order -1, Custody +2');
    });

    it('includes the in-possession delta when it changed', () => {
      expect(formatMovementDelta({ physicalDelta: 0, soldInPossessionDelta: -2, councilOnOrderDelta: 0, custodyDelta: 0 })).toBe(
        'In Possession -2',
      );
    });

    it('lists every changed delta in ledger order', () => {
      expect(
        formatMovementDelta({ physicalDelta: 1, soldInPossessionDelta: -1, councilOnOrderDelta: 2, custodyDelta: -3 }),
      ).toBe('Physical +1, In Possession -1, On Order +2, Custody -3');
    });

    it('summarizes an all-zero movement', () => {
      expect(formatMovementDelta({ physicalDelta: 0, soldInPossessionDelta: 0, councilOnOrderDelta: 0, custodyDelta: 0 })).toBe(
        'No stock changes',
      );
    });
  });
});
