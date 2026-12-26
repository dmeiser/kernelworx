import { describe, it } from 'node:test';
import assert from 'node:assert';
import { readFileSync } from 'node:fs';
import {
    checkLineItemCount,
    enrichLineItems,
    MAX_MONEY_CENTS,
    MAX_ORDER_LINE_ITEMS,
    MAX_ORDER_QUANTITY,
    unitPriceCents,
} from './line_items.js';

const CATALOG = {
    products: [
        { productId: 'PROD#1', productName: 'Popcorn', price: 1.99 },
        { productId: 'PROD#2', productName: 'Caramel', price: 0.1 },
        { productId: 'PROD#3', productName: 'Cheese', price: 0.2 },
    ],
};

describe('enrichLineItems', () => {
    it('computes per-unit price, subtotal and total in integer cents', () => {
        const { enrichedLineItems, totalAmountCents } = enrichLineItems(
            [{ productId: 'PROD#1', quantity: 3 }],
            CATALOG
        );

        assert.deepStrictEqual(enrichedLineItems, [
            {
                productId: 'PROD#1',
                productName: 'Popcorn',
                quantity: 3,
                pricePerUnit: 1.99,
                subtotal: 5.97,
                lineItemId: 'auto-generated-id',
                fulfilledQuantity: 0,
            },
        ]);
        assert.strictEqual(totalAmountCents, 597);
    });

    it('sums totals in cents so 0.10 + 0.20 does not drift to 0.30000000000000004', () => {
        const { enrichedLineItems, totalAmountCents } = enrichLineItems(
            [
                { productId: 'PROD#2', quantity: 1 },
                { productId: 'PROD#3', quantity: 1 },
            ],
            CATALOG
        );

        assert.strictEqual(enrichedLineItems[0].subtotal, 0.1);
        assert.strictEqual(enrichedLineItems[1].subtotal, 0.2);
        assert.strictEqual(totalAmountCents, 30);
        assert.strictEqual(totalAmountCents / 100, 0.3);
    });

    it('rounds a fractional cent price to the nearest cent (round, never floor)', () => {
        const half = enrichLineItems(
            [{ productId: 'PROD#4', quantity: 1 }],
            { products: [{ productId: 'PROD#4', productName: 'Odd', price: 0.125 }] }
        );
        assert.strictEqual(half.enrichedLineItems[0].pricePerUnit, 0.13);
        assert.strictEqual(half.totalAmountCents, 13);

        const up = enrichLineItems(
            [{ productId: 'PROD#4', quantity: 1 }],
            { products: [{ productId: 'PROD#4', productName: 'Odd', price: 1.995 }] }
        );
        assert.strictEqual(up.enrichedLineItems[0].pricePerUnit, 2);
        assert.strictEqual(up.totalAmountCents, 200);
    });

    it('multiplies quantity against the rounded per-unit cents, not the dollar price', () => {
        const { totalAmountCents } = enrichLineItems(
            [{ productId: 'PROD#5', quantity: 3 }],
            { products: [{ productId: 'PROD#5', productName: 'Nuts', price: 0.07 }] }
        );

        assert.strictEqual(totalAmountCents, 21);
    });

    it('rejects a quantity below 1 with INVALID_INPUT', () => {
        assert.throws(
            () => enrichLineItems([{ productId: 'PROD#1', quantity: 0 }], CATALOG),
            /INVALID_INPUT: Quantity must be at least 1 \(got 0\)/
        );
    });

    it('rejects fractional quantities and quantities above MAX_ORDER_QUANTITY even for $0 items', () => {
        assert.throws(
            () => enrichLineItems([{ productId: 'PROD#1', quantity: 1.5 }], CATALOG),
            /INVALID_INPUT: Quantity must be an integer between 1 and 1000000 \(got 1\.5\)/
        );
        assert.throws(
            () => enrichLineItems(
                [{ productId: 'PROD#FREE', quantity: MAX_ORDER_QUANTITY + 1 }],
                { products: [{ productId: 'PROD#FREE', productName: 'Free', price: 0 }] }
            ),
            /INVALID_INPUT: Quantity must be an integer between 1 and 1000000 \(got 1000001\)/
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

    it('mints a distinct identity per line on the create path, with nothing fulfilled', () => {
        const { enrichedLineItems } = enrichLineItems(
            [{ productId: 'PROD#1', quantity: 2 }, { productId: 'PROD#2', quantity: 1 }],
            CATALOG,
            []
        );

        assert.strictEqual(enrichedLineItems.length, 2);
        for (const line of enrichedLineItems) {
            assert.strictEqual(typeof line.lineItemId, 'string');
            assert.ok(line.lineItemId.length > 0);
            assert.strictEqual(line.fulfilledQuantity, 0);
        }
    });

    it('inherits identity and the fulfilled count from the stored lines on an edit', () => {
        const stored = [
            { productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 2, quantity: 3 },
            { productId: 'PROD#1', lineItemId: 'LINE#B', fulfilledQuantity: 0, quantity: 1 },
        ];
        const { enrichedLineItems } = enrichLineItems(
            [
                { productId: 'PROD#1', quantity: 4, lineItemId: 'LINE#A' },
                { productId: 'PROD#1', quantity: 1, lineItemId: 'LINE#B' },
            ],
            CATALOG,
            stored
        );

        assert.strictEqual(enrichedLineItems[0].lineItemId, 'LINE#A');
        assert.strictEqual(enrichedLineItems[0].fulfilledQuantity, 2);
        assert.strictEqual(enrichedLineItems[1].lineItemId, 'LINE#B');
        assert.strictEqual(enrichedLineItems[1].fulfilledQuantity, 0);
    });

    it('still matches by product when neither side has more than one line for it', () => {
        const stored = [{ productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 0, quantity: 3 }];

        const { enrichedLineItems } = enrichLineItems([{ productId: 'PROD#1', quantity: 4 }], CATALOG, stored);

        assert.strictEqual(enrichedLineItems[0].lineItemId, 'LINE#A');
    });

    it('refuses an ambiguous product mapping when one of the lines already has history', () => {
        const stored = [
            { productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 2, quantity: 3 },
            { productId: 'PROD#1', lineItemId: 'LINE#B', fulfilledQuantity: 0, quantity: 1 },
        ];

        assert.throws(
            () => enrichLineItems(
                [{ productId: 'PROD#1', quantity: 4 }, { productId: 'PROD#1', quantity: 1 }],
                CATALOG,
                stored
            ),
            /INVALID_INPUT: lineItemId is required to change product PROD#1/
        );
    });

    it('refuses a line that keeps a fulfilled identity but changes product', () => {
        const stored = [{ productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 1 }];

        assert.throws(
            () => enrichLineItems([{ productId: 'PROD#2', quantity: 2, lineItemId: 'LINE#A' }], CATALOG, stored),
            /INVALID_INPUT: lineItemId LINE#A has already been fulfilled and cannot change product/
        );
    });

    it('refuses dropping a line that has fulfillment history, because its history would outlive it', () => {
        const stored = [
            { productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 2, quantity: 3 },
            { productId: 'PROD#2', lineItemId: 'LINE#B', fulfilledQuantity: 0, quantity: 1 },
        ];

        assert.throws(
            () => enrichLineItems([{ productId: 'PROD#2', quantity: 1 }], CATALOG, stored),
            /INVALID_INPUT: lineItemId LINE#A has 2 fulfilled item\(s\) and cannot be removed/
        );
    });

    it('lets a line with no history be dropped, which is the edit contract before Wave 3', () => {
        const stored = [
            { productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 0, quantity: 3 },
            { productId: 'PROD#2', lineItemId: 'LINE#B', fulfilledQuantity: 0, quantity: 1 },
        ];

        const { enrichedLineItems } = enrichLineItems([{ productId: 'PROD#2', quantity: 1 }], CATALOG, stored);

        assert.strictEqual(enrichedLineItems.length, 1);
        assert.strictEqual(enrichedLineItems[0].lineItemId, 'LINE#B');
    });

    it('keeps a caller-named lineItemId when it names a stored line', () => {
        const stored = [{ productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 1 }];
        const { enrichedLineItems } = enrichLineItems(
            [{ productId: 'PROD#1', quantity: 5, lineItemId: 'LINE#A' }],
            CATALOG,
            stored
        );

        assert.strictEqual(enrichedLineItems[0].lineItemId, 'LINE#A');
        assert.strictEqual(enrichedLineItems[0].fulfilledQuantity, 1);
    });

    it('refuses a lineItemId that names no line on this order', () => {
        assert.throws(
            () =>
                enrichLineItems(
                    [{ productId: 'PROD#1', quantity: 1, lineItemId: 'LINE#GHOST' }],
                    CATALOG,
                    [{ productId: 'PROD#1', lineItemId: 'LINE#A' }]
                ),
            /INVALID_INPUT: Unknown lineItemId LINE#GHOST for this order/
        );
    });

    it('rejects unknown and duplicate "__proto__" lineItemIds instead of silently minting a new line', () => {
        assert.throws(
            () =>
                enrichLineItems(
                    [{ productId: 'PROD#1', quantity: 1, lineItemId: '__proto__' }],
                    CATALOG,
                    [{ productId: 'PROD#1', lineItemId: 'LINE#A' }]
                ),
            /INVALID_INPUT: Unknown lineItemId __proto__ for this order/
        );
        assert.throws(
            () =>
                enrichLineItems(
                    [
                        { productId: 'PROD#1', quantity: 1, lineItemId: '__proto__' },
                        { productId: 'PROD#2', quantity: 1, lineItemId: '__proto__' },
                    ],
                    CATALOG,
                    [{ productId: 'PROD#1', lineItemId: 'LINE#A' }]
                ),
            /INVALID_INPUT: lineItemId __proto__ appears more than once/
        );
        const { enrichedLineItems } = enrichLineItems(
            [{ productId: 'PROD#1', quantity: 3, lineItemId: '__proto__' }],
            CATALOG,
            [{ productId: 'PROD#1', lineItemId: '__proto__', fulfilledQuantity: 2, quantity: 3 }]
        );
        assert.strictEqual(enrichedLineItems[0].lineItemId, '__proto__');
        assert.strictEqual(enrichedLineItems[0].fulfilledQuantity, 2);
    });

    it('refuses to edit a line below the quantity already fulfilled', () => {
        assert.throws(
            () =>
                enrichLineItems(
                    [{ productId: 'PROD#1', quantity: 1 }],
                    CATALOG,
                    [{ productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 2, quantity: 3 }]
                ),
            /INVALID_INPUT: Quantity of 1 is below the line's already-fulfilled amount of 2/
        );
    });

    it('refuses two rows that name the same stored line, when that line has history', () => {
        assert.throws(
            () =>
                enrichLineItems(
                    [
                        { productId: 'PROD#1', quantity: 2, lineItemId: 'LINE#A' },
                        { productId: 'PROD#1', quantity: 1, lineItemId: 'LINE#A' },
                    ],
                    CATALOG,
                    [{ productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 2, quantity: 3 }]
                ),
            /INVALID_INPUT: lineItemId LINE#A appears more than once in this update; one row replaces one stored line/
        );
    });

    it('refuses a repeated id on a line with no history too, because the second row would re-key the first', () => {
        assert.throws(
            () =>
                enrichLineItems(
                    [
                        { productId: 'PROD#1', quantity: 2, lineItemId: 'LINE#A' },
                        { productId: 'PROD#1', quantity: 1, lineItemId: 'LINE#A' },
                    ],
                    CATALOG,
                    [{ productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 0, quantity: 3 }]
                ),
            /INVALID_INPUT: lineItemId LINE#A appears more than once/
        );
    });

    it('refuses a repeated id even when the order has no stored lines to name', () => {
        assert.throws(
            () =>
                enrichLineItems(
                    [
                        { productId: 'PROD#1', quantity: 1, lineItemId: 'LINE#A' },
                        { productId: 'PROD#2', quantity: 1, lineItemId: 'LINE#A' },
                    ],
                    CATALOG
                ),
            /INVALID_INPUT: lineItemId LINE#A appears more than once/
        );
    });

    it('accepts MAX_ORDER_LINE_ITEMS and rejects one more in checkLineItemCount and enrichLineItems', () => {
        const atLimit = [];
        for (let i = 0; i < MAX_ORDER_LINE_ITEMS; i += 1) {
            atLimit.push({ productId: 'PROD#1', quantity: 1 });
        }
        assert.strictEqual(checkLineItemCount(atLimit), true);
        const { enrichedLineItems } = enrichLineItems(atLimit, CATALOG);
        assert.strictEqual(enrichedLineItems.length, MAX_ORDER_LINE_ITEMS);

        const overLimit = atLimit.concat([{ productId: 'PROD#1', quantity: 1 }]);
        assert.throws(
            () => checkLineItemCount(overLimit),
            /INVALID_INPUT: Order must have at most 100 line items/
        );
        assert.throws(
            () => enrichLineItems(overLimit, CATALOG),
            /INVALID_INPUT: Order must have at most 100 line items/
        );
    });

    it('pre-indexes existing lines so unnamed rows never steal an explicitly named lineItemId', () => {
        const stored = [
            { productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 2, quantity: 3 },
            { productId: 'PROD#1', lineItemId: 'LINE#B', fulfilledQuantity: 0, quantity: 1 },
        ];
        const { enrichedLineItems } = enrichLineItems(
            [
                { productId: 'PROD#1', quantity: 1 },
                { productId: 'PROD#1', quantity: 3, lineItemId: 'LINE#A' },
            ],
            CATALOG,
            stored
        );
        assert.deepStrictEqual(
            enrichedLineItems.map(function (line) { return [line.lineItemId, line.fulfilledQuantity, line.quantity]; }),
            [['LINE#B', 0, 1], ['LINE#A', 2, 3]]
        );
    });

    it('matches a full MAX_ORDER_LINE_ITEMS edit cleanly across indexed maps', () => {
        const products = [];
        const stored = [];
        const input = [];
        for (let i = 0; i < MAX_ORDER_LINE_ITEMS; i += 1) {
            const pid = 'PROD#' + i;
            products.push({ productId: pid, productName: 'Item ' + i, price: 1 });
            stored.push({ productId: pid, lineItemId: 'LINE#' + i, fulfilledQuantity: i % 2, quantity: 2 });
            input.push(
                i % 2 === 0
                    ? { productId: pid, quantity: 2, lineItemId: 'LINE#' + i }
                    : { productId: pid, quantity: 2 }
            );
        }
        const { enrichedLineItems, totalAmountCents } = enrichLineItems(input, { products }, stored);
        assert.strictEqual(enrichedLineItems.length, MAX_ORDER_LINE_ITEMS);
        assert.strictEqual(totalAmountCents, MAX_ORDER_LINE_ITEMS * 200);
        for (let i = 0; i < MAX_ORDER_LINE_ITEMS; i += 1) {
            assert.strictEqual(enrichedLineItems[i].lineItemId, 'LINE#' + i);
            assert.strictEqual(enrichedLineItems[i].fulfilledQuantity, i % 2);
        }
    });

    it('binds each named identity to exactly one row when the ids differ', () => {
        const { enrichedLineItems } = enrichLineItems(
            [
                { productId: 'PROD#1', quantity: 2, lineItemId: 'LINE#A' },
                { productId: 'PROD#1', quantity: 1, lineItemId: 'LINE#B' },
            ],
            CATALOG,
            [
                { productId: 'PROD#1', lineItemId: 'LINE#A', fulfilledQuantity: 2, quantity: 3 },
                { productId: 'PROD#1', lineItemId: 'LINE#B', fulfilledQuantity: 1, quantity: 2 },
            ]
        );
        assert.deepStrictEqual(
            enrichedLineItems.map(function (line) { return [line.lineItemId, line.fulfilledQuantity, line.quantity]; }),
            [['LINE#A', 2, 2], ['LINE#B', 1, 1]]
        );
    });
});

describe('shared Python/JS price-to-cents vectors', () => {
    const vectors = JSON.parse(
        readFileSync(new URL('../../../../../tests/unit/fixtures/price_to_cents_vectors.json', import.meta.url), 'utf8')
    );

    it('enrichLineItems matches every shared ROUND_HALF_UP vector (including 1.005 -> 101)', () => {
        for (const vector of vectors) {
            const { enrichedLineItems, totalAmountCents } = enrichLineItems(
                [{ productId: 'PROD#V', quantity: 1 }],
                { products: [{ productId: 'PROD#V', productName: 'Vector', price: vector.price }] }
            );
            assert.strictEqual(
                totalAmountCents,
                vector.expectedCents,
                'enrichLineItems price=' + vector.price + ' (' + vector.note + ')'
            );
            assert.strictEqual(
                enrichedLineItems[0].pricePerUnit,
                vector.expectedCents / 100,
                'pricePerUnit price=' + vector.price + ' (' + vector.note + ')'
            );
        }
    });

    it('unitPriceCents matches every shared ROUND_HALF_UP vector', () => {
        for (const vector of vectors) {
            assert.strictEqual(
                unitPriceCents(vector.price),
                vector.expectedCents,
                'unitPriceCents price=' + vector.price + ' (' + vector.note + ')'
            );
        }
    });

    it('unitPriceCents rejects non-numeric, non-finite, negative, and over-bound prices', () => {
        for (const bad of [null, undefined, '1.00', NaN, Infinity, -Infinity, -0.004, -0.01, 1000000.005, 1000000.01, 1e21, 1e308]) {
            assert.throws(
                () => unitPriceCents(bad),
                /INVALID_INPUT/
            );
        }
    });

    it('unitPriceCents accepts boundary prices rounding to MAX_MONEY_CENTS', () => {
        assert.strictEqual(unitPriceCents(999999.995), MAX_MONEY_CENTS);
        assert.strictEqual(unitPriceCents(1000000.004), MAX_MONEY_CENTS);
    });

    it('enrichLineItems rejects line subtotals and order totals exceeding MAX_MONEY_CENTS', () => {
        assert.throws(
            () => enrichLineItems(
                [{ productId: 'PROD#BIG', quantity: 200001 }],
                { products: [{ productId: 'PROD#BIG', productName: 'Big', price: 5 }] }
            ),
            /INVALID_INPUT: Line subtotal exceeds maximum allowed amount/
        );
        assert.throws(
            () => enrichLineItems(
                [
                    { productId: 'PROD#A', quantity: 100000 },
                    { productId: 'PROD#B', quantity: 100001 },
                ],
                {
                    products: [
                        { productId: 'PROD#A', productName: 'A', price: 5 },
                        { productId: 'PROD#B', productName: 'B', price: 5 },
                    ],
                }
            ),
            /INVALID_INPUT: Order total exceeds maximum allowed amount/
        );
    });
});
