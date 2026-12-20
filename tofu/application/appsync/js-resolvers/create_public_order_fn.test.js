import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './create_public_order_fn.js';

function makeStash(overrides = {}) {
    return Object.assign(
        {
            campaign: { campaignId: 'CAMPAIGN#c1' },
            catalog: { catalogId: 'CATALOG#cat1', isDeleted: false, products: [{ productId: 'p1', productName: 'P1', price: 10 }] },
            publicOrder: {
                customerName: 'Jane Doe',
                customerFirstName: 'Jane',
                customerLastName: 'Doe',
                paymentMethod: 'Venmo',
                orderDate: '2024-01-01T00:00:00Z',
                lineItems: [{ productId: 'p1', quantity: 1 }],
            },
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#c1',
            sellerName: 'My Shop',
        },
        overrides
    );
}

describe('create_public_order request', () => {
    it('refuses a partially-populated stash (wiring fault)', () => {
        assert.throws(() => request({ stash: {} }), /INTERNAL_ERROR: Order could not be written/);
        assert.throws(() => request({ stash: makeStash({ catalog: null }) }), /INTERNAL_ERROR: Order could not be written/);
    });

    it('refuses a soft-deleted catalog', () => {
        assert.throws(
            () => request({ stash: makeStash({ catalog: { isDeleted: true, products: [] } }) }),
            /INVALID_INPUT: Catalog is not available for this campaign/
        );
    });

    it('rejects a line item whose product is not in the catalog', () => {
        const stash = makeStash({ publicOrder: { customerName: 'J D', lineItems: [{ productId: 'missing', quantity: 1 }], paymentMethod: 'Venmo', orderDate: 'd' } });
        assert.throws(() => request({ stash }), /INVALID_INPUT: Product missing not found in catalog/);
    });

    it('uses TransactWriteItems with the folded cap+totals UpdateItem and the order PutItem', () => {
        const stash = makeStash();
        const req = request({ stash });
        assert.strictEqual(req.operation, 'TransactWriteItems');
        assert.strictEqual(req.transactItems.length, 3);

        // ARCH-1: each transact item MUST carry its own operation field -
        // AppSync rejects a TransactWriteItems item without one.
        // First item: UpdateItem on the campaigns table carrying BOTH the cap
        // ADD (folded in from the old increment_public_order_count step so the
        // resolver fits the 10-function cap) and the #746
        // totalOrders/totalRevenue counters. Its condition is the cap bound
        // plus row existence; DynamoDB forbids two operations on one item in a
        // transaction, so the two ADDs ride one expression. The cap counter
        // drifts up by one on a cancelled transaction (accepted overcount);
        // the totals apply only on commit.
        // The source is templatefile()'d at deploy time; in tests the
        // placeholder stays literal, which also pins the real-name injection:
        // a hardcoded logical name here is what broke the deployed pipeline.
        const totalsUpdate = req.transactItems[0];
        assert.strictEqual(totalsUpdate.operation, 'UpdateItem');
        assert.strictEqual(totalsUpdate.table, '${campaigns_table_name}');
        assert.deepStrictEqual(totalsUpdate.key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' });
        assert.strictEqual(totalsUpdate.update.expression, 'ADD #publicOrderCount :one, #totalOrders :one, #totalRevenue :amount');
        assert.deepStrictEqual(totalsUpdate.update.expressionNames, {
            '#publicOrderCount': 'publicOrderCount',
            '#totalOrders': 'totalOrders',
            '#totalRevenue': 'totalRevenue',
        });
        assert.deepStrictEqual(totalsUpdate.update.expressionValues, { ':one': 1, ':amount': 10 });
        assert.deepStrictEqual(totalsUpdate.condition.expressionValues, { ':cap': 500 });
        assert.strictEqual(
            totalsUpdate.condition.expression,
            'attribute_exists(campaignId) AND (attribute_not_exists(#publicOrderCount) OR #publicOrderCount < :cap)'
        );

        // Second item: PutItem on the orders table (placeholder stays literal
        // in tests; see the ConditionCheck item above).
        const putItem = req.transactItems[1];
        assert.strictEqual(putItem.operation, 'PutItem');
        assert.strictEqual(putItem.table, '${orders_table_name}');
        assert.strictEqual(putItem.key.orderId, 'ORDER#c1#auto-generated-id');
        assert.strictEqual(putItem.key.campaignId, 'CAMPAIGN#c1');

        // The exact row written is stashed for response()/the email step,
        // because a TransactWriteItems result carries only item keys.
        assert.strictEqual(stash.orderItem.orderId, 'ORDER#c1#auto-generated-id');
        assert.strictEqual(stash.orderItem.receiptToken, 'auto-generated-id');
        const item = putItem.attributeValues;
        assert.strictEqual(item.orderId, 'ORDER#c1#auto-generated-id');
        assert.strictEqual(item.campaignId, 'CAMPAIGN#c1');
        assert.strictEqual(item.orderSource, 'PUBLIC');
        assert.strictEqual(item.status, 'NEW');
        assert.strictEqual(item.sellerName, 'My Shop');
        assert.strictEqual(item.totalAmount, 10);
        assert.strictEqual(item.receiptToken, 'auto-generated-id');
        // §5.19 line identity lands on public lines too: createOrder and
        // publicCreateOrder share one money/identity owner (lib/line_items.js,
        // #535), and a public line with an absent identity is a line nothing
        // can later name. The buyer-facing receipt projection is untouched --
        // it maps named fields, so an extra stored attribute cannot surface.
        assert.deepStrictEqual(item.lineItems, [
            {
                productId: 'p1',
                productName: 'P1',
                quantity: 1,
                pricePerUnit: 10,
                subtotal: 10,
                lineItemId: 'auto-generated-id',
                fulfilledQuantity: 0,
            },
        ]);

    });

    it('only writes the optional buyer fields that were provided', () => {
        const req = request({ stash: makeStash() });
        const item = req.transactItems[1].attributeValues;
        assert.ok(!('customerEmail' in item));
        assert.ok(!('customerPhone' in item));
        assert.ok(!('notes' in item));
    });
});

describe('create_public_order response', () => {
    it('maps the campaigns-item cancellation to the limit error, cap and vanished row alike (ARCH-1 union)', () => {
        // The cap bound and row existence ride ONE condition on the campaigns
        // UpdateItem, so a first-item failure cannot tell them apart -- and the
        // retired increment step answered that same union as the limit error.
        // The CloudWatch marker is kept: the public-cap-rejected filter counts
        // it, and cap answers stay invisible to the 4XX alarm.
        assert.throws(
            () =>
                response({
                    error: {
                        type: 'DynamoDB:TransactionCanceledException',
                        message: 'Transaction cancelled, reasons [ConditionalCheckFailed, None]',
                    },
                }),
            /PUBLIC_ORDER_LIMIT_EXCEEDED: This campaign has reached its public order limit/
        );
    });

    it('maps a guard-pin cancellation to CONFLICT (FUNC-3: the join moved mid-flight)', () => {
        // Reason index 2 is the guard ConditionCheck: removal, a move, or a
        // rejoin between the strong read and the commit. Nothing was written;
        // the retry re-reads the guard.
        assert.throws(
            () =>
                response({
                    error: {
                        type: 'DynamoDB:TransactionCanceledException',
                        message: 'Transaction cancelled, reasons [None, None, ConditionalCheckFailed]',
                    },
                }),
            /CONFLICT: The campaign changed while this order was being placed/
        );
    });

    it('falls back to the limit error when the message carries no reason list', () => {
        assert.throws(
            () => response({ error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' } }),
            /PUBLIC_ORDER_LIMIT_EXCEEDED: This campaign has reached its public order limit/
        );
    });

    it('propagates any other datastore error', () => {
        assert.throws(() => response({ error: { message: 'boom', type: 'DynamoDB:InternalServerError' } }), /DynamoDB:InternalServerError: boom/);
    });

    it('composes the receipt from the stashed written row (TransactWriteItems result carries only keys)', () => {
        // A successful TransactWriteItems returns {keys: [...], cancellationReasons: null} -
        // written attributes are NOT returned, so response() reuses the row
        // request() stashed (atomicity makes the local copy exactly what stored).
        const ctx = {
            result: { keys: [{ profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' }, { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#auto-generated-id' }], cancellationReasons: null },
            stash: {
                orderItem: {
                    orderId: 'ORDER#c1#auto-generated-id',
                    receiptToken: 'auto-generated-id',
                    campaignId: 'CAMPAIGN#c1',
                    totalAmount: 0.1,
                },
            },
        };
        assert.deepStrictEqual(response(ctx), {
            orderId: 'ORDER#c1#auto-generated-id',
            receiptUrl: '/r/c1/auto-generated-id/auto-generated-id',
            totalAmount: 0.1,
            buyerEmailProvided: false,
            confirmationEmailSent: false,
        });
    });

    it('returns INTERNAL_ERROR when the stash carries no written order row', () => {
        assert.throws(() => response({ result: { keys: [] }, stash: {} }), /INTERNAL_ERROR: Order could not be written/);
    });

    const written = (req) => req.transactItems.find((item) => item.operation === 'PutItem').attributeValues;

    it('captures the joined scope at creation, and null for an independent campaign (§1.4.3)', () => {
        // Unfulfilled public orders count toward the Unit they were sold in, so
        // the scope is stamped at sale time -- from the membership guard, which is
        // the current answer, and not from the campaign's latest-link pair that
        // removal retains.
        const joined = request({
            stash: makeStash({
                membershipGuard: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-crew-529-spring-2027', unitId: 'UNIT#crew-529' },
            }),
        });
        const order = request({ stash: makeStash() });
        assert.strictEqual(written(joined).unitId, 'UNIT#crew-529');
        assert.strictEqual(written(joined).unitCampaignId, 'uc-crew-529-spring-2027');
        assert.strictEqual(written(order).unitId, undefined);
        assert.strictEqual(written(order).unitCampaignId, undefined);
    });

    it('does not credit an old Unit after the Scout left the campaign', () => {
        // A stale campaign row -- retained link, or a campaignId-index projection
        // that has not caught up -- must not attribute this sale to a Unit the
        // Scout no longer belongs to. The guard says "no join", and that is what
        // the order records.
        const stale = request({
            stash: makeStash({
                campaign: { campaignId: 'CAMPAIGN#c1', unitId: 'UNIT#crew-529', unitCampaignId: 'uc-crew-529-spring-2027' },
            }),
        });
        assert.strictEqual(written(stale).unitId, undefined);
        assert.strictEqual(written(stale).unitCampaignId, undefined);
    });

    it('follows a move to the Unit named by the guard, not the campaign row it left', () => {
        const moved = request({
            stash: makeStash({
                campaign: { campaignId: 'CAMPAIGN#c1', unitId: 'UNIT#pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
                membershipGuard: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-crew-529-spring-2027', unitId: 'UNIT#crew-529' },
            }),
        });
        assert.strictEqual(written(moved).unitId, 'UNIT#crew-529');
        assert.strictEqual(written(moved).unitCampaignId, 'uc-crew-529-spring-2027');
    });

    it('pins the guard as the LAST transact item when a join scope was read (FUNC-3)', () => {
        const req = request({
            stash: makeStash({
                membershipGuard: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-crew-529-spring-2027', unitId: 'UNIT#crew-529' },
            }),
        });
        assert.strictEqual(req.transactItems.length, 3);
        const pin = req.transactItems[2];
        assert.strictEqual(pin.operation, 'ConditionCheck');
        assert.strictEqual(pin.table, '${unit_campaigns_table_name}');
        assert.deepStrictEqual(pin.key, { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' });
        assert.strictEqual(pin.condition.expression, 'activeUnitCampaignId = :joinedTo');
        assert.deepStrictEqual(pin.condition.expressionValues, { ':joinedTo': 'uc-crew-529-spring-2027' });
    });

    it('pins an absent guard row as the LAST transact item for an independent campaign (ARCH-5)', () => {
        const req = request({ stash: makeStash() });
        assert.strictEqual(req.transactItems.length, 3);
        const pin = req.transactItems[2];
        assert.strictEqual(pin.operation, 'ConditionCheck');
        assert.strictEqual(pin.table, '${unit_campaigns_table_name}');
        assert.deepStrictEqual(pin.key, { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' });
        assert.strictEqual(pin.condition.expression, 'attribute_not_exists(#pk)');
        assert.deepStrictEqual(pin.condition.expressionNames, { '#pk': 'pk' });
    });

    it('refuses an order whose absent-guard pin lost to a concurrent first join (ARCH-5)', () => {
        // The pin at index 2 fails when a first join commits between the strong
        // guard read and this transaction; response() answers CONFLICT so the
        // retry re-reads the guard and stamps the live Unit Campaign.
        assert.throws(
            () =>
                response({
                    error: {
                        type: 'DynamoDB:TransactionCanceledException',
                        message: 'Transaction cancelled, reasons [None, None, ConditionalCheckFailedException]',
                    },
                }),
            /CONFLICT: The campaign changed while this order was being placed/
        );
    });
});
