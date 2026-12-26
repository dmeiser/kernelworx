import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './get_order_fulfillments_for_delete_fn.js';

const ORDER = { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1', fulfillmentVersion: 3 };

function ctxFor(order) {
    return { stash: { order: order } };
}

describe('get_order_fulfillments_for_delete_fn request', () => {
    it('reads the Order partition from the base table, strongly consistently', () => {
        const result = request(ctxFor(ORDER));

        assert.strictEqual(result.operation, 'Query');
        assert.strictEqual(result.index, null);
        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.query, {
            expression: 'pk = :pk',
            expressionValues: { ':pk': 'ORDER#c1#o1' }
        });
    });

    it('reads one past the 99-child window so an exact 99-row order does not report a continuation', () => {
        assert.strictEqual(request(ctxFor(ORDER)).limit, 100);
    });

    it('issues no datastore call at all when the Order is already gone', () => {
        const ctx = ctxFor(null);
        const result = request(ctx);

        assert.strictEqual(result, null);
        assert.strictEqual(ctx.stash.fulfillmentKeys, null);
        assert.strictEqual(ctx.stash.fulfillmentSweepIncomplete, false);
        assert.ok(!Object.hasOwn(result || {}, 'operation'), 'an absent Order must not issue a Query');
    });
});

describe('get_order_fulfillments_for_delete_fn response', () => {
    function resultFor(items, nextToken) {
        const result = { items: items };
        if (nextToken !== undefined) {
            result.nextToken = nextToken;
        }
        return { stash: { order: ORDER }, result: result };
    }

    it('stashes every child key pair for the delete', () => {
        const ctx = resultFor([
            { pk: 'ORDER#c1#o1', sk: 'FULFILLMENT#2026-11-01T10:00:00+00:00#f1', quantity: 2 },
            { pk: 'ORDER#c1#o1', sk: 'REVERSAL#f1', quantity: 1 }
        ]);

        assert.deepStrictEqual(response(ctx), [
            { pk: 'ORDER#c1#o1', sk: 'FULFILLMENT#2026-11-01T10:00:00+00:00#f1' },
            { pk: 'ORDER#c1#o1', sk: 'REVERSAL#f1' }
        ]);
        assert.deepStrictEqual(ctx.stash.fulfillmentKeys.map(function (k) { return k.sk; }), [
            'FULFILLMENT#2026-11-01T10:00:00+00:00#f1',
            'REVERSAL#f1'
        ]);
        assert.strictEqual(ctx.stash.fulfillmentSweepIncomplete, false);
        assert.strictEqual(ctx.stash.fulfillmentContinuation, null);
    });

    it('reads continuation from the AppSync nextToken field, not the raw lastEvaluatedKey', () => {
        const truncated = resultFor([{ pk: 'ORDER#p', sk: 'FULFILLMENT#a' }], { pk: 'ORDER#p', sk: 'FULFILLMENT#z' });
        response(truncated);
        assert.strictEqual(truncated.stash.fulfillmentSweepIncomplete, true);
        assert.deepStrictEqual(truncated.stash.fulfillmentContinuation, { pk: 'ORDER#p', sk: 'FULFILLMENT#z' });

        const complete = resultFor([{ pk: 'ORDER#p', sk: 'FULFILLMENT#a' }]);
        response(complete);
        assert.strictEqual(complete.stash.fulfillmentSweepIncomplete, false);

        const staleKeyOnly = {
            stash: { order: ORDER },
            result: { items: [{ pk: 'ORDER#p', sk: 'FULFILLMENT#a' }], lastEvaluatedKey: { pk: 'ORDER#p' } }
        };
        response(staleKeyOnly);
        assert.strictEqual(staleKeyOnly.stash.fulfillmentSweepIncomplete, false);
    });

    it('answers an empty history as a complete window, so the delete needs no transaction', () => {
        const ctx = resultFor([]);
        assert.deepStrictEqual(response(ctx), []);
        assert.strictEqual(ctx.stash.fulfillmentSweepIncomplete, false);
    });

    it('fails closed when a returned row cannot be addressed', () => {
        for (const bad of [{ pk: 'ORDER#p' }, null, { sk: 'x' }]) {
            const ctx = resultFor([{ pk: 'ORDER#p', sk: 'FULFILLMENT#a' }, bad]);
            assert.throws(
                () => response(ctx),
                /INTERNAL_ERROR: The fulfillment history for this order could not be verified; nothing was deleted/
            );
        }
    });

    it('propagates a datasource error instead of answering an empty sweep', () => {
        assert.throws(
            () => response({ stash: { order: ORDER }, error: { message: 'Throttling', type: 'DynamoDB:ThrottlingException' } }),
            /DynamoDB:ThrottlingException: Throttling/
        );
    });
});
