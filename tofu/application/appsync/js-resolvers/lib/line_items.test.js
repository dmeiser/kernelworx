import { describe, it } from 'node:test';
import assert from 'node:assert';
import { enrichLineItems } from './line_items.js';

const CATALOG = {
    products: [
        { productId: 'PROD#1', productName: 'Popcorn', priceCents: 199 },
        { productId: 'PROD#2', productName: 'Caramel', priceCents: 10 },
        { productId: 'PROD#3', productName: 'Cheese', priceCents: 20 },
    ],
};

describe('enrichLineItems', () => {
    it('computes per-unit cents, subtotalCents and totalAmountCents exactly', () => {
        const { enrichedLineItems, totalAmountCents } = enrichLineItems(
            [{ productId: 'PROD#1', quantity: 3 }],
            CATALOG
        );

        assert.deepStrictEqual(enrichedLineItems, [
            {
                lineItemId: 'auto-generated-id',
                productId: 'PROD#1',
                productName: 'Popcorn',
                quantity: 3,
                fulfilledQuantity: 0,
                pricePerUnitCents: 199,
                subtotalCents: 597,
            },
        ]);
        assert.strictEqual(totalAmountCents, 597);
    });

    it('stamps a generated lineItemId and fulfilledQuantity 0 on every line (slice 3A)', () => {
        // The fulfillment surface addresses lines by lineItemId (minted per
        // line) and tracks consumption through fulfilledQuantity (zero until
        // a fulfillment record consumes it). Both must be present on every
        // enriched line, including multi-line orders.
        const { enrichedLineItems } = enrichLineItems(
            [
                { productId: 'PROD#2', quantity: 1 },
                { productId: 'PROD#3', quantity: 2 },
            ],
            CATALOG
        );

        assert.strictEqual(enrichedLineItems.length, 2);
        for (const line of enrichedLineItems) {
            assert.strictEqual(typeof line.lineItemId, 'string');
            assert.ok(line.lineItemId.length > 0);
            assert.strictEqual(line.fulfilledQuantity, 0);
        }
    });

    it('sums totals in whole cents so 10 + 20 is exactly 30, never a float tail', () => {
        const { enrichedLineItems, totalAmountCents } = enrichLineItems(
            [
                { productId: 'PROD#2', quantity: 1 },
                { productId: 'PROD#3', quantity: 1 },
            ],
            CATALOG
        );

        assert.strictEqual(enrichedLineItems[0].subtotalCents, 10);
        assert.strictEqual(enrichedLineItems[1].subtotalCents, 20);
        assert.strictEqual(totalAmountCents, 30);
    });

    it('multiplies quantity against the integer per-unit cents', () => {
        const { totalAmountCents } = enrichLineItems(
            [{ productId: 'PROD#5', quantity: 3 }],
            { products: [{ productId: 'PROD#5', productName: 'Nuts', priceCents: 7 }] }
        );

        assert.strictEqual(totalAmountCents, 21);
    });

    it('rejects a priceCents that is not a whole number of cents', () => {
        // The dollar-float era rounded 0.125 to 13 cents; cents are exact now,
        // so a fractional priceCents is invalid input, never rounded.
        assert.throws(
            () => enrichLineItems(
                [{ productId: 'PROD#4', quantity: 1 }],
                { products: [{ productId: 'PROD#4', productName: 'Odd', priceCents: 0.125 }] }
            ),
            /INVALID_INPUT: Product PROD#4 has no valid price/
        );
    });

    it('rejects a negative, non-finite, or missing priceCents', () => {
        assert.throws(
            () => enrichLineItems(
                [{ productId: 'PROD#4', quantity: 1 }],
                { products: [{ productId: 'PROD#4', productName: 'Odd', priceCents: -5 }] }
            ),
            /INVALID_INPUT: Product PROD#4 has no valid price/
        );
        assert.throws(
            () => enrichLineItems(
                [{ productId: 'PROD#4', quantity: 1 }],
                { products: [{ productId: 'PROD#4', productName: 'Odd', priceCents: Infinity }] }
            ),
            /INVALID_INPUT: Product PROD#4 has no valid price/
        );
        assert.throws(
            () => enrichLineItems(
                [{ productId: 'PROD#4', quantity: 1 }],
                { products: [{ productId: 'PROD#4', productName: 'Odd' }] }
            ),
            /INVALID_INPUT: Product PROD#4 has no valid price/
        );
    });

    it('rejects a quantity below 1 with INVALID_INPUT', () => {
        assert.throws(
            () => enrichLineItems([{ productId: 'PROD#1', quantity: 0 }], CATALOG),
            /INVALID_INPUT: Quantity must be at least 1 \(got 0\)/
        );
    });

    it('rejects a productId missing from the catalog with INVALID_INPUT', () => {
        assert.throws(
            () => enrichLineItems([{ productId: 'PROD#NOPE', quantity: 1 }], CATALOG),
            /INVALID_INPUT: Product PROD#NOPE not found in catalog/
        );
    });

    it('rejects a line item against an empty catalog', () => {
        assert.throws(
            () => enrichLineItems([{ productId: 'PROD#1', quantity: 1 }], { products: [] }),
            /INVALID_INPUT: Product PROD#1 not found in catalog/
        );
    });
});
