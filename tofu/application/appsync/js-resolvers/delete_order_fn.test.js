import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './delete_order_fn.js';

const ORDERS_TABLE = '${orders_table_name}';
const FULFILLMENTS_TABLE = '${order_fulfillments_table_name}';

const ORDER = { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1', profileId: 'PROFILE#p1', totalAmount: 5.97, fulfillmentVersion: 2 };

function ctxFor(stash) {
    return { stash: stash };
}

describe('delete_order_fn request', () => {
    it('deletes an existing order with composite key, pinned to the version it read', () => {
        const ctx = ctxFor({ order: ORDER, fulfillmentKeys: [] });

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
        const ctx = ctxFor({ order: { campaignId: 'CAMP#1', orderId: 'ORDER#1', profileId: 'PROFILE#p1' }, fulfillmentKeys: [] });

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
        return request(ctxFor({ order: order, fulfillmentKeys: [] })).condition;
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
            () => response({ stash: { sweepBatchOnly: false }, error: { message: 'The conditional check failed.', type: 'DynamoDB:ConditionalCheckFailedException' } }),
            /CONFLICT: This order changed while the delete was in flight; no order was deleted, re-read it and try again/
        );
    });

    it('passes any other datasource error through unchanged', () => {
        assert.throws(
            () => response({ stash: {}, error: { message: 'Throttling', type: 'DynamoDB:ProvisionedThroughputExceededException' } }),
            /DynamoDB:ProvisionedThroughputExceededException: Throttling/
        );
    });
});

describe('delete_order_fn request: the fulfillment children ride the delete', () => {
    function childKeys(count) {
        const keys = [];
        for (let i = 0; i < count; i = i + 1) {
            keys.push({ pk: 'ORDER#c1#o1', sk: 'FULFILLMENT#2026-11-0' + (i % 9) + 'T10:00:00+00:00#f' + i });
        }
        return keys;
    }

    it('names the fulfillment table on every child action and the orders table on the Order action', () => {
        const ctx = ctxFor({
            order: ORDER,
            fulfillmentKeys: [
                { pk: 'ORDER#c1#o1', sk: 'FULFILLMENT#2026-11-01T10:00:00+00:00#f1' },
                { pk: 'ORDER#c1#o1', sk: 'REVERSAL#f1' }
            ]
        });

        const result = request(ctx);

        assert.strictEqual(result.operation, 'TransactWriteItems');
        assert.strictEqual(result.transactItems.length, 3);
        for (const item of result.transactItems) {
            assert.strictEqual(item.operation, 'DeleteItem', 'the transaction operation is DeleteItem');
            assert.ok(item.table === FULFILLMENTS_TABLE || item.table === ORDERS_TABLE, 'every action names its table');
        }
        assert.deepStrictEqual(
            result.transactItems.filter(function (item) { return item.table === FULFILLMENTS_TABLE; })
                .map(function (item) { return item.key.sk; }),
            ['FULFILLMENT#2026-11-01T10:00:00+00:00#f1', 'REVERSAL#f1']
        );
        const orderAction = result.transactItems[result.transactItems.length - 1];
        assert.strictEqual(orderAction.table, ORDERS_TABLE);
        assert.deepStrictEqual(orderAction.key, { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1' });
        assert.strictEqual(orderAction.condition.expressionValues[':expectedFulfillmentVersion'], 2);
    });

    it('keeps the single DeleteItem for an Order with no history', () => {
        const result = request(ctxFor({ order: ORDER, fulfillmentKeys: [] }));

        assert.strictEqual(result.operation, 'DeleteItem');
        assert.deepStrictEqual(result.key, { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1' });
    });

    it('takes the exact window in one transaction: 98 children plus the Order is 99 actions', () => {
        const result = request(ctxFor({ order: ORDER, fulfillmentKeys: childKeys(98), fulfillmentSweepIncomplete: false }));

        assert.strictEqual(result.operation, 'TransactWriteItems');
        assert.strictEqual(result.transactItems.length, 99, 'TransactWriteItems caps at 100 item operations');
        assert.strictEqual(result.transactItems.filter(function (i) { return i.table === ORDERS_TABLE; }).length, 1);
        assert.strictEqual(result.transactItems[98].operation, 'DeleteItem');
    });

    it('sweeps a window and keeps the Order when the history continues past the window', () => {
        const ctx = ctxFor({ order: ORDER, fulfillmentKeys: childKeys(98), fulfillmentSweepIncomplete: true });

        const result = request(ctx);

        assert.strictEqual(result.operation, 'TransactWriteItems');
        assert.strictEqual(result.transactItems.length, 99, 'the window plus the version pin, and no Order delete');
        assert.strictEqual(result.transactItems[0].table, ORDERS_TABLE);
        assert.strictEqual(result.transactItems[0].operation, 'ConditionCheck');
        assert.strictEqual(result.transactItems[0].condition.expressionValues[':expectedFulfillmentVersion'], 2);
        assert.strictEqual(
            result.transactItems.filter(function (i) { return i.table === ORDERS_TABLE; }).length,
            1,
            'a batch pass must not remove the Order it has not finished sweeping'
        );
        assert.strictEqual(ctx.stash.totalsDelta, undefined, 'the Order is still present, so the campaign counters do not move');
        assert.strictEqual(ctx.stash.sweepBatchOnly, true);
        assert.strictEqual(ctx.stash.sweptRecords, 98);
    });

    it('reports a swept-but-unfinished delete as a retryable RESOURCE_BUSY, not as success', () => {
        assert.throws(
            () => response({ stash: { sweepBatchOnly: true, sweptRecords: 98 } }),
            /RESOURCE_BUSY: This order has more fulfillment history than one delete can remove; 98 record\(s\) were just removed and the order is still present\. Delete the order again to remove the rest/
        );
    });

    it('answers true once the Order is gone', () => {
        assert.strictEqual(response({ stash: { sweepBatchOnly: false } }), true);
    });
});
