import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './delete_order_fn.js';

const ORDER = { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1', profileId: 'PROFILE#p1', totalAmount: 5.97, fulfillmentVersion: 2 };

function ctxFor(stash) {
    return { stash: stash };
}

describe('delete_order_fn request', () => {
    it('deletes an existing order with composite key, pinned to the version it read', () => {
        const ctx = ctxFor({ order: ORDER, fulfillmentKeys: [], fulfillmentSweepIncomplete: false });

        const result = request(ctx);

        assert.strictEqual(result.operation, 'DeleteItem');
        assert.deepStrictEqual(result.key, { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1' });
        assert.deepStrictEqual(ctx.stash.totalsDelta, {
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#c1',
            count: -1,
            revenue: -5.97,
        });
    });

    it('stashes a count-only delta when the order has no totalAmount', () => {
        const ctx = ctxFor({ order: { campaignId: 'CAMP#1', orderId: 'ORDER#1', profileId: 'PROFILE#p1' }, fulfillmentKeys: [], fulfillmentSweepIncomplete: false });

        request(ctx);

        assert.deepStrictEqual(ctx.stash.totalsDelta, {
            profileId: 'PROFILE#p1',
            campaignId: 'CAMP#1',
            count: -1,
            revenue: 0,
        });
    });

    it('issues no read and no write when the order is already gone', () => {
        const ctx = ctxFor({ order: null, fulfillmentKeys: null, fulfillmentSweepIncomplete: false });

        assert.strictEqual(request(ctx), true);
        assert.strictEqual(ctx.stash.totalsDelta, undefined);
    });
});

describe('delete_order_fn version pin: no fulfillment slips into the gap', () => {
    function pinned(order) {
        return request(ctxFor({ order: order, fulfillmentKeys: [], fulfillmentSweepIncomplete: false })).condition;
    }

    it('pins the fulfillmentVersion the pipeline read, and requires the row', () => {
        const condition = pinned(ORDER);

        assert.strictEqual(condition.expression, '#fulfillmentVersion = :expectedFulfillmentVersion AND attribute_exists(#orderId)');
        assert.deepStrictEqual(condition.expressionNames, { '#fulfillmentVersion': 'fulfillmentVersion', '#orderId': 'orderId' });
        assert.deepStrictEqual(condition.expressionValues, { ':expectedFulfillmentVersion': 2 });
    });

    it('accepts a pre-Wave-3 row that carries no version, but still requires the row', () => {
        const condition = pinned({ campaignId: 'CAMP#1', orderId: 'ORDER#1' });

        assert.strictEqual(
            condition.expression,
            '(attribute_not_exists(#fulfillmentVersion) OR #fulfillmentVersion = :expectedFulfillmentVersion) AND attribute_exists(#orderId)'
        );
        assert.strictEqual(condition.expressionValues[':expectedFulfillmentVersion'], 0);
    });

    it('answers a failed pin as a retryable CONFLICT, with nothing deleted', () => {
        assert.throws(
            () => response({ stash: {}, error: { message: 'The conditional check failed.', type: 'DynamoDB:ConditionalCheckFailedException' } }),
            /CONFLICT: This order changed while the delete was in flight; no order was deleted, re-read it and try again/
        );
    });

    it('answers a TransactionCanceledException carrying ConditionalCheckFailed as CONFLICT', () => {
        assert.throws(
            () => response({ stash: {}, error: { message: 'Transaction cancelled, please refer cancellation reasons [None, ConditionalCheckFailed].', type: 'DynamoDB:TransactionCanceledException' } }),
            /CONFLICT: This order changed while the delete was in flight; no order was deleted, re-read it and try again/
        );
    });

    it('maps retryable transaction contention and throttling to RESOURCE_BUSY', () => {
        for (const err of [
            { message: 'Transaction cancelled, please refer cancellation reasons [TransactionConflict].', type: 'DynamoDB:TransactionCanceledException' },
            { message: 'Transaction cancelled, please refer cancellation reasons [ThrottlingError].', type: 'DynamoDB:TransactionCanceledException' },
            { message: 'Transaction conflict.', type: 'DynamoDB:TransactionConflictException' },
            { message: 'Transaction in progress.', type: 'DynamoDB:TransactionInProgressException' },
            { message: 'Provisioned throughput exceeded.', type: 'DynamoDB:ProvisionedThroughputExceededException' },
            { message: 'Rate exceeded.', type: 'DynamoDB:ThrottlingException' },
            { message: 'Too many requests.', type: 'DynamoDB:TooManyRequestsException' },
            { message: 'Request limit exceeded.', type: 'DynamoDB:RequestLimitExceeded' }
        ]) {
            assert.throws(
                () => response({ stash: {}, error: err }),
                /RESOURCE_BUSY: Temporarily unable to delete order\. Please retry/
            );
        }
    });

    it('passes any other datasource error through unchanged', () => {
        assert.throws(
            () => response({ stash: {}, error: { message: 'Boom', type: 'DynamoDB:InternalServerError' } }),
            /DynamoDB:InternalServerError: Boom/
        );
    });
});

describe('delete_order_fn request: refuses Unit-linked and fulfilled orders', () => {
    function childKeys(count) {
        const keys = [];
        for (let i = 0; i < count; i = i + 1) {
            keys.push({ pk: 'ORDER#c1#o1', sk: 'FULFILLMENT#2026-11-0' + (i % 9) + 'T10:00:00+00:00#f' + i });
        }
        return keys;
    }

    it('refuses with CONFLICT when order.unitId is set, without setting totalsDelta or issuing a write', () => {
        for (const unitId of ['UNIT#pack-3149', true]) {
            const ctx = ctxFor({
                order: Object.assign({}, ORDER, { unitId }),
                fulfillmentKeys: [],
                fulfillmentSweepIncomplete: false
            });
            assert.throws(
                () => request(ctx),
                /CONFLICT: Orders linked to a Unit or Unit Campaign cannot be hard-deleted; nothing was deleted/
            );
            assert.strictEqual(ctx.stash.totalsDelta, undefined);
        }
    });

    it('refuses with CONFLICT when order.unitCampaignId is set, without setting totalsDelta or issuing a write', () => {
        const ctx = ctxFor({
            order: Object.assign({}, ORDER, { unitCampaignId: 'uc-pack-3149-fall-2026' }),
            fulfillmentKeys: [],
            fulfillmentSweepIncomplete: false
        });
        assert.throws(
            () => request(ctx),
            /CONFLICT: Orders linked to a Unit or Unit Campaign cannot be hard-deleted; nothing was deleted/
        );
        assert.strictEqual(ctx.stash.totalsDelta, undefined);
    });

    it('allows deletion when unitId and unitCampaignId are null, empty, or whitespace-only', () => {
        for (const blank of [null, '', '   ']) {
            const ctx = ctxFor({
                order: Object.assign({}, ORDER, { unitId: blank, unitCampaignId: blank }),
                fulfillmentKeys: [],
                fulfillmentSweepIncomplete: false
            });
            const result = request(ctx);
            assert.strictEqual(result.operation, 'DeleteItem');
        }
    });

    it('refuses with CONFLICT when any line item has positive, non-finite, or malformed fulfilledQuantity', () => {
        for (const qty of [
            1,
            Infinity,
            -Infinity,
            NaN,
            '2',
            '0.5',
            '+1',
            '.5',
            '5.',
            '1e2',
            '1E2',
            '1e+2',
            '1e-2',
            '+0.5E-10',
            '1e99999',
            'Infinity',
            '-Infinity',
            'NaN',
            'abc',
            '1.2.3',
            'e2',
            '.e2',
            '1e',
            '1e+',
            '1e-',
            '1ea',
            '1e2.3',
            '.',
            '+',
            '-',
        ]) {
            const ctx = ctxFor({
                order: Object.assign({}, ORDER, {
                    lineItems: [{ productId: 'PROD#1', quantity: 2, fulfilledQuantity: qty }]
                }),
                fulfillmentKeys: [],
                fulfillmentSweepIncomplete: false
            });
            assert.throws(
                () => request(ctx),
                /CONFLICT: Orders with fulfilled line items cannot be hard-deleted; nothing was deleted/,
                `expected CONFLICT for fulfilledQuantity=${String(qty)}`
            );
            assert.strictEqual(ctx.stash.totalsDelta, undefined);
        }
    });

    it('allows deletion when line items are malformed or have blank/non-positive numeric fulfilledQuantity', () => {
        const ctx = ctxFor({
            order: Object.assign({}, ORDER, {
                lineItems: [
                    null,
                    { productId: 'PROD#1', quantity: 2, fulfilledQuantity: 0 },
                    { productId: 'PROD#2', quantity: 1 },
                    { productId: 'PROD#3', quantity: 1, fulfilledQuantity: '' },
                    { productId: 'PROD#4', quantity: 1, fulfilledQuantity: '   ' },
                    { productId: 'PROD#5', quantity: 1, fulfilledQuantity: '0' },
                    { productId: 'PROD#6', quantity: 1, fulfilledQuantity: '0.0' },
                    { productId: 'PROD#7', quantity: 1, fulfilledQuantity: '-0' },
                    { productId: 'PROD#8', quantity: 1, fulfilledQuantity: '.0' },
                    { productId: 'PROD#9', quantity: 1, fulfilledQuantity: '0.' },
                    { productId: 'PROD#10', quantity: 1, fulfilledQuantity: '0e5' },
                    { productId: 'PROD#11', quantity: 1, fulfilledQuantity: '0E-3' },
                    { productId: 'PROD#12', quantity: 1, fulfilledQuantity: '-1' },
                    { productId: 'PROD#13', quantity: 1, fulfilledQuantity: '-1e2' },
                    { productId: 'PROD#14', quantity: 1, fulfilledQuantity: -1 }
                ]
            }),
            fulfillmentKeys: [],
            fulfillmentSweepIncomplete: false
        });
        const result = request(ctx);
        assert.strictEqual(result.operation, 'DeleteItem');
    });

    it('refuses with CONFLICT when any child OrderFulfillment rows exist', () => {
        for (const keys of [
            [{ pk: 'ORDER#c1#o1', sk: 'FULFILLMENT#2026-11-01T10:00:00+00:00#f1' }],
            [
                { pk: 'ORDER#c1#o1', sk: 'FULFILLMENT#2026-11-01T10:00:00+00:00#f1' },
                { pk: 'ORDER#c1#o1', sk: 'REVERSAL#f1' }
            ],
            childKeys(99),
            childKeys(100)
        ]) {
            const ctx = ctxFor({ order: ORDER, fulfillmentKeys: keys, fulfillmentSweepIncomplete: false });
            assert.throws(
                () => request(ctx),
                /CONFLICT: Orders with fulfillment history cannot be hard-deleted; nothing was deleted/
            );
            assert.strictEqual(ctx.stash.totalsDelta, undefined);
        }
    });

    it('refuses with CONFLICT when fulfillmentSweepIncomplete is true', () => {
        const ctx = ctxFor({ order: ORDER, fulfillmentKeys: [], fulfillmentSweepIncomplete: true });
        assert.throws(
            () => request(ctx),
            /CONFLICT: Orders with fulfillment history cannot be hard-deleted; nothing was deleted/
        );
        assert.strictEqual(ctx.stash.totalsDelta, undefined);
    });

    it('keeps the single DeleteItem for an unfulfilled non-Unit Order with no history', () => {
        const result = request(ctxFor({ order: ORDER, fulfillmentKeys: [], fulfillmentSweepIncomplete: false }));

        assert.strictEqual(result.operation, 'DeleteItem');
        assert.deepStrictEqual(result.key, { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1' });
    });

    it('fails closed without writing when fulfillment read stash state is missing', () => {
        for (const stash of [
            { order: ORDER, fulfillmentKeys: null, fulfillmentSweepIncomplete: false },
            { order: ORDER, fulfillmentKeys: [] }
        ]) {
            const ctx = ctxFor(stash);
            assert.throws(
                () => request(ctx),
                /INTERNAL_ERROR: The fulfillment history for this order could not be verified; nothing was deleted/
            );
            assert.strictEqual(ctx.stash.totalsDelta, undefined);
        }
    });

    it('answers true once the Order is gone', () => {
        assert.strictEqual(response({ stash: {} }), true);
    });
});
