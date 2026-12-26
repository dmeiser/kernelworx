import { describe, it } from 'node:test';
import assert from 'node:assert';
import { runtime } from '@aws-appsync/utils';
import { request, response } from './order_fulfillments_field_resolver.js';

describe('order_fulfillments_field_resolver request', () => {
    it('keys the Query on the already-prefixed orderId with exactly one ORDER# (#10.2)', () => {
        const result = request({ source: { orderId: 'ORDER#camp-1#uuid-1' } });
        assert.strictEqual(result.operation, 'Query');
        assert.strictEqual(result.query.expression, 'pk = :pk');
        assert.deepStrictEqual(result.query.expressionValues, { ':pk': 'ORDER#camp-1#uuid-1' });
    });

    it('adds the ORDER# prefix once for an unprefixed orderId', () => {
        const result = request({ source: { orderId: 'camp-1#uuid-1' } });
        assert.deepStrictEqual(result.query.expressionValues, { ':pk': 'ORDER#camp-1#uuid-1' });
    });

    it('treats a foreign prefix as part of the id instead of re-prefixing twice', () => {
        const result = request({ source: { orderId: 'ORDER#ORDER#c#u' } });
        assert.deepStrictEqual(result.query.expressionValues, { ':pk': 'ORDER#ORDER#c#u' });
    });

    it('keys a missing orderId on the bare placeholder and never on null', () => {
        const result = request({ source: {} });
        assert.deepStrictEqual(result.query.expressionValues, { ':pk': 'ORDER#' });
    });

    it('reads the whole partition in ascending sort-key order, without a DynamoDB page bound', () => {
        const result = request({ source: { orderId: 'ORDER#camp-1#uuid-1' } });
        assert.strictEqual(result.index, null);
        assert.strictEqual(result.consistentRead, true);
        assert.strictEqual(result.scanIndexForward, true);
        assert.strictEqual(result.scanForward, undefined, 'the wrong field name would be ignored by AppSync');
        assert.strictEqual(result.limit, undefined, 'the resolver paginates in JS, not at the data source');
        assert.strictEqual(result.nextToken, undefined);
    });

    it('rejects a page.limit below 1 with INVALID_INPUT before the data source read', () => {
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { limit: 0 } } }),
            /INVALID_INPUT: page\.limit must be between 1 and 100/,
        );
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { limit: -3 } } }),
            /INVALID_INPUT: page\.limit must be between 1 and 100/,
        );
    });

    it('rejects a page.limit above 100 with INVALID_INPUT before the data source read', () => {
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { limit: 5000 } } }),
            /INVALID_INPUT: page\.limit must be between 1 and 100/,
        );
    });

    it('rejects a non-integer page.limit with INVALID_INPUT before the data source read', () => {
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { limit: 2.5 } } }),
            /INVALID_INPUT: page\.limit must be an integer/,
        );
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { limit: 'ten' } } }),
            /INVALID_INPUT: page\.limit must be an integer/,
        );
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { limit: true } } }),
            /INVALID_INPUT: page\.limit must be an integer/,
        );
    });

    it('accepts an absent, null, or empty page input without throwing', () => {
        const result = request({ source: { orderId: 'ORDER#c#u' }, args: { page: {} } });
        assert.strictEqual(result.query.expression, 'pk = :pk');
        assert.doesNotThrow(() => request({ source: { orderId: 'ORDER#c#u' }, args: {} }));
        assert.doesNotThrow(() => request({ source: { orderId: 'ORDER#c#u' } }));
    });

    it('rejects a malformed, oversized, or foreign page.cursor with INVALID_INPUT before the data source read', () => {
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: 'Order.fulfillments#ORDER#other#1' } } }),
            /INVALID_INPUT: page\.cursor was issued for a different request/,
        );
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: 'Order.fulfillments#ORDER#c#u#12x' } } }),
            /INVALID_INPUT: page\.cursor is not a valid cursor/,
        );
        assert.throws(
            () => request({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: 'Order.fulfillments#ORDER#c#u#' + '9'.repeat(16) } } }),
            /INVALID_INPUT: page\.cursor is not a valid cursor/,
        );
    });

    it('uses runtime.earlyReturn with an empty page when fulfillmentVersion is 0 and all fulfilledQuantity are 0', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const result = request({
            source: {
                orderId: 'ORDER#camp-1#uuid-1',
                fulfillmentVersion: 0,
                lineItems: [
                    { lineItemId: 'line-1', productId: 'PROD#1', quantity: 2, fulfilledQuantity: 0 },
                    { lineItemId: 'line-2', productId: 'PROD#2', quantity: 1, fulfilledQuantity: 0 },
                ],
            },
            args: { page: { limit: 10 } },
        });
        assert.strictEqual(earlyReturnSpy.mock.callCount(), 1);
        assert.strictEqual(result.operation, undefined);
        assert.deepStrictEqual(result, {
            items: [],
            pageInfo: { endCursor: null, hasNextPage: false },
        });
    });

    it('still validates page.limit and page.cursor before early-returning a zero-fulfillment order', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const source = {
            orderId: 'ORDER#c#u',
            fulfillmentVersion: 0,
            lineItems: [{ lineItemId: 'line-1', productId: 'PROD#1', quantity: 1, fulfilledQuantity: 0 }],
        };
        assert.throws(
            () => request({ source, args: { page: { limit: 0 } } }),
            /INVALID_INPUT: page\.limit must be between 1 and 100/,
        );
        assert.throws(
            () => request({ source, args: { page: { limit: 101 } } }),
            /INVALID_INPUT: page\.limit must be between 1 and 100/,
        );
        assert.throws(
            () => request({ source, args: { page: { cursor: 'Order.fulfillments#ORDER#other#1' } } }),
            /INVALID_INPUT: page\.cursor was issued for a different request/,
        );
        assert.strictEqual(earlyReturnSpy.mock.callCount(), 0);
    });

    it('queries DynamoDB when a valid page.cursor is supplied on a zero-fulfillment order', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const result = request({
            source: {
                orderId: 'ORDER#c#u',
                fulfillmentVersion: 0,
                lineItems: [{ lineItemId: 'line-1', productId: 'PROD#1', quantity: 1, fulfilledQuantity: 0 }],
            },
            args: { page: { cursor: 'Order.fulfillments#ORDER#c#u#5' } },
        });
        assert.strictEqual(earlyReturnSpy.mock.callCount(), 0);
        assert.strictEqual(result.operation, 'Query');
    });

    it('queries DynamoDB when fulfillmentVersion is positive even if all fulfilledQuantity returned to 0', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const result = request({
            source: {
                orderId: 'ORDER#c#u',
                fulfillmentVersion: 2,
                lineItems: [{ lineItemId: 'line-1', productId: 'PROD#1', quantity: 1, fulfilledQuantity: 0 }],
            },
        });
        assert.strictEqual(earlyReturnSpy.mock.callCount(), 0);
        assert.strictEqual(result.operation, 'Query');
    });

    it('queries DynamoDB when fulfillmentVersion is 0 but a line has fulfilledQuantity > 0 (custody sale)', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const result = request({
            source: {
                orderId: 'ORDER#c#u',
                fulfillmentVersion: 0,
                lineItems: [{ lineItemId: 'line-1', productId: 'PROD#1', quantity: 2, fulfilledQuantity: 1 }],
            },
        });
        assert.strictEqual(earlyReturnSpy.mock.callCount(), 0);
        assert.strictEqual(result.operation, 'Query');
    });

    it('queries DynamoDB when fulfillmentVersion, lineItems, or fulfilledQuantity are absent or not projected', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const cases = [
            { orderId: 'ORDER#c#u', lineItems: [{ lineItemId: 'line-1', fulfilledQuantity: 0 }] },
            { orderId: 'ORDER#c#u', fulfillmentVersion: null, lineItems: [{ lineItemId: 'line-1', fulfilledQuantity: 0 }] },
            { orderId: 'ORDER#c#u', fulfillmentVersion: '0', lineItems: [{ lineItemId: 'line-1', fulfilledQuantity: 0 }] },
            { orderId: 'ORDER#c#u', fulfillmentVersion: 0 },
            { orderId: 'ORDER#c#u', fulfillmentVersion: 0, lineItems: null },
            { orderId: 'ORDER#c#u', fulfillmentVersion: 0, lineItems: [null] },
            { orderId: 'ORDER#c#u', fulfillmentVersion: 0, lineItems: [{ lineItemId: 'line-1' }] },
            { orderId: 'ORDER#c#u', fulfillmentVersion: 0, lineItems: [{ lineItemId: 'line-1', fulfilledQuantity: null }] },
        ];
        for (const source of cases) {
            const result = request({ source });
            assert.strictEqual(result.operation, 'Query');
        }
        assert.strictEqual(earlyReturnSpy.mock.callCount(), 0);
    });
});

describe('order_fulfillments_field_resolver response', () => {
    const adminRow = {
        pk: 'ORDER#camp-1#uuid-1',
        sk: 'FULFILLMENT#2026-11-01T10:00:00Z#fulfill-1',
        entityType: 'OrderFulfillment',
        fulfillmentId: 'fulfill-1',
        orderId: 'ORDER#camp-1#uuid-1',
        campaignId: 'CAMPAIGN#camp-1',
        profileId: 'PROFILE#prof-1',
        unitCampaignId: 'uc-1',
        lineItemId: 'line-1',
        productId: 'PROD#p-1',
        recordType: 'FULFILL',
        quantity: 2,
        source: 'SCOUT_CUSTODY',
        inventoryMovementId: 'MOVEMENT#m-1',
        reversalOfFulfillmentId: null,
        actorAccountId: 'ACCOUNT#admin-1',
        createdAt: '2026-11-01T10:00:00Z',
    };

    it('drops actorAccountId, inventoryMovementId, and the pk/sk/entityType keys (#10.2)', () => {
        const result = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, result: { items: [adminRow] } });
        assert.strictEqual(result.items.length, 1);
        for (const forbidden of ['actorAccountId', 'inventoryMovementId', 'pk', 'sk', 'entityType']) {
            assert.ok(!Object.hasOwn(result.items[0], forbidden), `${forbidden} must not reach the participant type`);
        }
        assert.deepStrictEqual(
            Object.keys(result.items[0]).sort(),
            [
                'campaignId',
                'createdAt',
                'fulfillmentId',
                'lineItemId',
                'orderId',
                'productId',
                'profileId',
                'quantity',
                'recordType',
                'reversalOfFulfillmentId',
                'source',
                'unitCampaignId',
            ],
        );
        assert.strictEqual(result.items[0].quantity, 2);
        assert.strictEqual(result.items[0].source, 'SCOUT_CUSTODY');
        assert.strictEqual(result.items[0].createdAt, '2026-11-01T10:00:00Z');
    });

    it('answers the empty page for an Order with no fulfillment rows', () => {
        assert.deepStrictEqual(response({ source: { orderId: 'ORDER#c#u' }, result: { items: [], scannedCount: 0 } }), {
            items: [],
            pageInfo: { endCursor: null, hasNextPage: false },
        });
        assert.deepStrictEqual(response({}).items, []);
        assert.strictEqual(response({}).pageInfo.endCursor, null);
    });

    it('propagates a data source error', () => {
        assert.throws(
            () => response({ error: { message: 'boom', type: 'DynamoDB:ValidationException' } }),
            /DynamoDB:ValidationException: boom/,
        );
    });

    it('raises instead of silently truncating when the partition exceeds one DynamoDB page (nextToken)', () => {
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, result: { items: [adminRow], nextToken: 'more-pages' } }),
            /INTERNAL_ERROR: order fulfillment history is too large to resolve in a single query/,
        );
    });
});

describe('order_fulfillments_field_resolver response: consistent global (createdAt, fulfillmentId) order', () => {
    function record(fulfillmentId, createdAt, recordType) {
        return { fulfillmentId: fulfillmentId, createdAt: createdAt, recordType: recordType, quantity: 1 };
    }

    it('orders a mixed FULFILLMENT/REVERSAL history by createdAt, not by sort key', () => {
        const fulfillOld = record('ful-1', '2026-11-01T10:00:00+00:00', 'FULFILL');
        const reversal = record('rev-1', '2026-11-01T11:00:00+00:00', 'REVERSAL');
        const fulfillNew = record('ful-2', '2026-11-01T12:00:00+00:00', 'FULFILL');

        const result = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, result: { items: [reversal, fulfillNew, fulfillOld] } });

        assert.deepStrictEqual(result.items.map(function (row) { return row.fulfillmentId; }), ['ful-1', 'rev-1', 'ful-2']);
        assert.strictEqual(result.pageInfo.endCursor, null);
        assert.strictEqual(result.pageInfo.hasNextPage, false);
    });

    it('keeps both rows that share one (createdAt, fulfillmentId) key instead of overwriting', () => {
        const fulfill = record('ful-1', '2026-11-01T10:00:00+00:00', 'FULFILL');
        const reversal = record('ful-1', '2026-11-01T10:00:00+00:00', 'REVERSAL');

        const result = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, result: { items: [reversal, fulfill] } });

        assert.strictEqual(result.items.length, 2);
        assert.deepStrictEqual(result.items.map(function (row) { return row.recordType; }), ['REVERSAL', 'FULFILL']);
    });

    it('breaks a same-moment tie deterministically on fulfillmentId', () => {
        const b = record('ful-b', '2026-11-01T10:00:00+00:00', 'FULFILL');
        const a = record('ful-a', '2026-11-01T10:00:00+00:00', 'FULFILL');

        const result = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, result: { items: [b, a] } });

        assert.deepStrictEqual(result.items.map(function (row) { return row.fulfillmentId; }), ['ful-a', 'ful-b']);
    });

    it('orders moments written with different fractional widths consistently', () => {
        const ms = record('ful-ms', '2026-11-01T10:00:00.5+00:00', 'FULFILL');
        const micros = record('ful-us', '2026-11-01T10:00:00.500001+00:00', 'FULFILL');

        const result = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, result: { items: [micros, ms] } });

        assert.deepStrictEqual(result.items.map(function (row) { return row.fulfillmentId; }), ['ful-ms', 'ful-us']);
    });

    it('paginates the oldest rows first, with a 50-row default for an absent limit', () => {
        const rows = [
            record('ful-1', '2026-11-01T10:00:00+00:00', 'FULFILL'),
            record('ful-2', '2026-11-01T11:00:00+00:00', 'FULFILL'),
            record('ful-3', '2026-11-01T12:00:00+00:00', 'FULFILL'),
        ];

        const result = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, result: { items: rows } });

        assert.strictEqual(result.items.length, 3);
        assert.strictEqual(result.pageInfo.endCursor, null);
        assert.strictEqual(result.pageInfo.hasNextPage, false);
    });

    it('windows a caller-supplied limit over the globally ordered rows', () => {
        const rows = [
            record('ful-1', '2026-11-01T10:00:00+00:00', 'FULFILL'),
            record('ful-2', '2026-11-01T11:00:00+00:00', 'FULFILL'),
            record('ful-3', '2026-11-01T12:00:00+00:00', 'FULFILL'),
        ];

        const result = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, args: { page: { limit: 2 } }, result: { items: rows } });

        assert.deepStrictEqual(result.items.map(function (row) { return row.fulfillmentId; }), ['ful-1', 'ful-2']);
        assert.strictEqual(result.pageInfo.hasNextPage, true);
        assert.strictEqual(result.pageInfo.endCursor !== null, true);
    });

    it('rejects a response-time page.limit outside 1..100 with INVALID_INPUT', () => {
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, args: { page: { limit: 0 } }, result: { items: [] } }),
            /INVALID_INPUT: page\.limit must be between 1 and 100/,
        );
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, args: { page: { limit: 200 } }, result: { items: [] } }),
            /INVALID_INPUT: page\.limit must be between 1 and 100/,
        );
    });

    it('rejects a malformed or foreign cursor with INVALID_INPUT', () => {
        const bad = { pk: 'ORDER#c#u', sk: 'REVERSAL#f9' };
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: bad } }, result: { items: [] } }),
            /INVALID_INPUT: page\.cursor is not a valid cursor/,
        );
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: '' } }, result: { items: [] } }),
            /INVALID_INPUT: page\.cursor is not a valid cursor/,
        );
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: 'not-a-cursor!!' } }, result: { items: [] } }),
            /INVALID_INPUT: page\.cursor was issued for a different request/,
        );
        assert.throws(
            () => response({ source: { orderId: 'ORDER#other#c#u' }, args: { page: { cursor: 'Order.fulfillments#ORDER#c#u#1' } }, result: { items: [] } }),
            /INVALID_INPUT: page\.cursor was issued for a different request/,
        );
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: 'Order.fulfillments#ORDER#c#u#12x' } }, result: { items: [] } }),
            /INVALID_INPUT: page\.cursor is not a valid cursor/,
        );
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: 'Order.fulfillments#ORDER#c#u#' + '9'.repeat(16) } }, result: { items: [] } }),
            /INVALID_INPUT: page\.cursor is not a valid cursor/,
        );
        assert.throws(
            () => response({ source: { orderId: 'ORDER#c#u' }, args: { page: { cursor: 'Order.fulfillments#ORDER#c#u#' + '9'.repeat(400) } }, result: { items: [] } }),
            /INVALID_INPUT: page\.cursor is not a valid cursor/,
        );
    });

    it('round-trips the offset cursor: a second page continues from the first', () => {
        const rows = [
            record('ful-1', '2026-11-01T10:00:00+00:00', 'FULFILL'),
            record('ful-2', '2026-11-01T11:00:00+00:00', 'FULFILL'),
            record('ful-3', '2026-11-01T12:00:00+00:00', 'FULFILL'),
        ];

        const first = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, args: { page: { limit: 2 } }, result: { items: rows } });
        const firstCursor = first.pageInfo.endCursor;
        assert.strictEqual(first.pageInfo.hasNextPage, true);

        const secondRequest = request({ source: { orderId: 'ORDER#camp-1#uuid-1' }, args: { page: { limit: 2, cursor: firstCursor } } });
        assert.strictEqual(secondRequest.operation, 'Query');

        const second = response({ source: { orderId: 'ORDER#camp-1#uuid-1' }, args: { page: { limit: 2, cursor: firstCursor } }, result: { items: rows } });
        assert.deepStrictEqual(second.items.map(function (row) { return row.fulfillmentId; }), ['ful-3']);
        assert.strictEqual(second.pageInfo.hasNextPage, false);
        assert.strictEqual(second.pageInfo.endCursor, null);
    });

    it('rejects a cursor for an order ID that merely extends the current one (prefix collision)', () => {
        assert.throws(
            () => response({
                source: { orderId: 'ORDER#ABC' },
                args: { page: { cursor: 'Order.fulfillments#ORDER#ABC1#5' } },
                result: { items: [] },
            }),
            /INVALID_INPUT: page\.cursor was issued for a different request/,
        );
    });

    it('round-trips a same-order cursor past an order ID that shares its prefix', () => {
        const rows = [];
        for (let i = 0; i < 20; i++) {
            const minute = i < 10 ? '0' + i : '' + i;
            rows.push(record('fulfillment-' + i, '2026-11-01T10:' + minute + ':00+00:00', 'FULFILL'));
        }

        const page = response({
            source: { orderId: 'ORDER#ABC' },
            args: { page: { limit: 5, cursor: 'Order.fulfillments#ORDER#ABC#15' } },
            result: { items: rows },
        });

        assert.deepStrictEqual(page.items.map(function (row) { return row.fulfillmentId; }), [
            'fulfillment-15', 'fulfillment-16', 'fulfillment-17', 'fulfillment-18', 'fulfillment-19',
        ]);
        assert.strictEqual(page.pageInfo.hasNextPage, false);
    });

    it('ignores a raw lastEvaluatedKey, which is not the contract, rather than inventing a cursor', () => {
        const result = response({
            source: { orderId: 'ORDER#c#u' },
            result: { items: [record('ful-1', '2026-11-01T10:00:00+00:00', 'FULFILL')], lastEvaluatedKey: { pk: 'ORDER#c#u' } },
        });
        assert.strictEqual(result.pageInfo.endCursor, null);
        assert.strictEqual(result.pageInfo.hasNextPage, false);
    });
});
