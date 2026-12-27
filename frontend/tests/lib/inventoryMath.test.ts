import { describe, it, expect } from 'vitest';
import type { FulfillmentRecord, ScoutCustodyRow } from '../../src/lib/inventoryMath';
import {
  getCouncilNeedsSummary,
  getLineRemainingQty,
  isFulfillmentReversed,
  groupCustodyByScout,
  buildReturnStockItems,
  formatMovementDelta,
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
