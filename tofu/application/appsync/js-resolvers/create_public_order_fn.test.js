import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './create_public_order_fn.js';

function makeStash(overrides = {}) {
    return Object.assign(
        {
            campaign: { campaignId: 'CAMPAIGN#c1' },
            catalog: { catalogId: 'CATALOG#cat1', isDeleted: false, products: [{ productId: 'p1', productName: 'P1', priceCents: 1000 }] },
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

    it('uses TransactWriteItems with the campaign guard, the order PutItem, and the unit-link ConditionCheck', () => {
        const stash = makeStash();
        const req = request({ stash });
        assert.strictEqual(req.operation, 'TransactWriteItems');
        assert.strictEqual(req.transactItems.length, 3);

        // ARCH-1: each transact item MUST carry its own operation field -
        // AppSync rejects a TransactWriteItems item without one.
        // First item: UpdateItem on the campaigns table (#746) - maintains
        // the denormalized totalOrders/totalRevenueCents counters (integer
        // cents) and, through its condition, guards campaign existence
        // (ARCH-1). DynamoDB forbids two operations on one item in a
        // transaction, so the guard is a condition on this UpdateItem, not a
        // separate ConditionCheck.
        // The source is templatefile()'d at deploy time; in tests the
        // placeholder stays literal, which also pins the real-name injection:
        // a hardcoded logical name here is what broke the deployed pipeline.
        const totalsUpdate = req.transactItems[0];
        assert.strictEqual(totalsUpdate.operation, 'UpdateItem');
        assert.strictEqual(totalsUpdate.table, '${campaigns_table_name}');
        assert.deepStrictEqual(totalsUpdate.key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' });
        assert.strictEqual(totalsUpdate.update.expression, 'ADD #totalOrders :one, #totalRevenueCents :amount');
        assert.deepStrictEqual(totalsUpdate.update.expressionNames, {
            '#totalOrders': 'totalOrders',
            '#totalRevenueCents': 'totalRevenueCents',
        });
        assert.deepStrictEqual(totalsUpdate.update.expressionValues, { ':one': 1, ':amount': 1000 });
        assert.strictEqual(totalsUpdate.condition.expression, 'attribute_exists(campaignId)');

        // Second item: PutItem on the orders table (placeholder stays literal
        // in tests; see the ConditionCheck item above).
        const putItem = req.transactItems[1];
        assert.strictEqual(putItem.operation, 'PutItem');
        assert.strictEqual(putItem.table, '${orders_table_name}');
        assert.strictEqual(putItem.key.orderId, 'ORDER#c1#auto-generated-id');
        assert.strictEqual(putItem.key.campaignId, 'CAMPAIGN#c1');

        // Third item (SHOULD-4): the unit-link race guard. With no membership
        // stashed the condition requires the join guard row to still be
        // empty ('' - the released state, the same condition the join write
        // carries) or absent, so a membership joined between step 5's read
        // and this write cannot leave an unstamped order behind.
        const guardCheck = req.transactItems[2];
        assert.strictEqual(guardCheck.operation, 'ConditionCheck');
        assert.strictEqual(guardCheck.table, '${units_table_name}');
        assert.deepStrictEqual(guardCheck.key, { pk: 'CAMPAIGN_JOIN#CAMPAIGN#c1', sk: 'GUARD' });
        assert.strictEqual(guardCheck.condition.expression, 'attribute_not_exists(pk) OR activeUnitCampaignId = :empty');
        assert.deepStrictEqual(guardCheck.condition.expressionValues, { ':empty': '' });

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
        assert.strictEqual(item.totalAmountCents, 1000);
        assert.strictEqual(item.receiptToken, 'auto-generated-id');
        // Slice 3A: the written row carries well-formed fulfillment state -
        // version 0 and an empty list - so the UnitOrder read (which declares
        // both non-null) never sees an unstamped public order.
        assert.strictEqual(item.fulfillmentVersion, 0);
        assert.deepStrictEqual(item.fulfillments, []);
        // SHOULD-4: an unjoined order carries NO unit-link attributes.
        assert.strictEqual(item.unitId, undefined);
        assert.strictEqual(item.unitCampaignId, undefined);
        assert.strictEqual(item.orderSortKey, undefined);
        assert.deepStrictEqual(item.lineItems, [
            {
                lineItemId: 'auto-generated-id',
                productId: 'p1',
                productName: 'P1',
                quantity: 1,
                fulfilledQuantity: 0,
                pricePerUnitCents: 1000,
                subtotalCents: 1000,
            },
        ]);

    });

    it('stamps the unit link and pins the guard when a membership is active', () => {
        const stash = makeStash({ activeUnitCampaignId: 'UC#unit-1#uc-row-1' });
        const req = request({ stash });
        assert.strictEqual(req.transactItems.length, 3);

        const item = req.transactItems[1].attributeValues;
        // The same shape the authenticated write stamps
        // (order_operations.py _stamp_unit_link): unitId from the
        // UC#<unitId>#<suffix> grammar, the full unitCampaignId, and the
        // canonical-UTC orderSortKey.
        assert.strictEqual(item.unitId, 'unit-1');
        assert.strictEqual(item.unitCampaignId, 'UC#unit-1#uc-row-1');
        assert.strictEqual(item.orderSortKey, '2024-01-01T00:00:00.000000Z#ORDER#c1#auto-generated-id');
        // The stashed row carries the stamp too (the receipt/email steps read it).
        assert.strictEqual(stash.orderItem.unitId, 'unit-1');

        // The guard ConditionCheck pins the SAME membership step 5 saw, so a
        // membership removed or re-pointed between the read and the write
        // cancels the transaction instead of orphaning the stamp.
        const guardCheck = req.transactItems[2];
        assert.strictEqual(guardCheck.operation, 'ConditionCheck');
        assert.strictEqual(guardCheck.table, '${units_table_name}');
        assert.deepStrictEqual(guardCheck.key, { pk: 'CAMPAIGN_JOIN#CAMPAIGN#c1', sk: 'GUARD' });
        assert.strictEqual(guardCheck.condition.expression, 'activeUnitCampaignId = :ucId');
        assert.deepStrictEqual(guardCheck.condition.expressionValues, { ':ucId': 'UC#unit-1#uc-row-1' });
    });

    it('trims a padded activeUnitCampaignId before stamping and pinning', () => {
        const stash = makeStash({ activeUnitCampaignId: '  UC#unit-1#uc-row-1  ' });
        const req = request({ stash });
        assert.strictEqual(req.transactItems[1].attributeValues.unitId, 'unit-1');
        assert.deepStrictEqual(req.transactItems[2].condition.expressionValues, { ':ucId': 'UC#unit-1#uc-row-1' });
    });

    it('treats a non-string activeUnitCampaignId as unjoined', () => {
        const stash = makeStash({ activeUnitCampaignId: 42 });
        const req = request({ stash });
        const item = req.transactItems[1].attributeValues;
        assert.strictEqual(item.unitId, undefined);
        assert.strictEqual(item.unitCampaignId, undefined);
        assert.strictEqual(item.orderSortKey, undefined);
        assert.strictEqual(req.transactItems[2].condition.expression, 'attribute_not_exists(pk) OR activeUnitCampaignId = :empty');
    });

    it('fails closed on a malformed activeUnitCampaignId', () => {
        // The guard row points at anything other than the
        // UC#<unitId>#<suffix> grammar: a data fault, never a half-formed
        // unit link on a committed order.
        assert.throws(
            () => request({ stash: makeStash({ activeUnitCampaignId: 'UC#short' }) }),
            /INTERNAL_ERROR: Order could not be written/
        );
        assert.throws(
            () => request({ stash: makeStash({ activeUnitCampaignId: 'UC##row-1' }) }),
            /INTERNAL_ERROR: Order could not be written/
        );
        assert.throws(
            () => request({ stash: makeStash({ activeUnitCampaignId: 'UNITCAMPAIGN#uc1' }) }),
            /INTERNAL_ERROR: Order could not be written/
        );
    });

    it('canonicalizes the orderSortKey fraction to exactly six digits', () => {
        const sortKeyFor = (orderDate) =>
            request({ stash: makeStash({ activeUnitCampaignId: 'UC#unit-1#uc-row-1', publicOrder: Object.assign(makeStash().publicOrder, { orderDate }) }) })
                .transactItems[1].attributeValues.orderSortKey;
        // util.time.nowISO8601() and the mapped date can carry different
        // fractional precisions; the ledger GSI compares these lexically.
        assert.strictEqual(sortKeyFor('2024-01-01T00:00:00Z'), '2024-01-01T00:00:00.000000Z#ORDER#c1#auto-generated-id');
        assert.strictEqual(sortKeyFor('2024-01-01T00:00:00.5Z'), '2024-01-01T00:00:00.500000Z#ORDER#c1#auto-generated-id');
        assert.strictEqual(sortKeyFor('2024-01-01T00:00:00.123456Z'), '2024-01-01T00:00:00.123456Z#ORDER#c1#auto-generated-id');
        assert.strictEqual(sortKeyFor('2024-01-01T00:00:00.1234567Z'), '2024-01-01T00:00:00.123456Z#ORDER#c1#auto-generated-id');
        assert.strictEqual(sortKeyFor('2024-01-01T00:00:00+00:00'), '2024-01-01T00:00:00.000000Z#ORDER#c1#auto-generated-id');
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
    it('maps TransactionCanceledException to NOT_FOUND (campaign deleted between increment and write)', () => {
        // ARCH-1: a cancellation with no cancellationReasons (or reasons not
        // pointing at the unit-link guard) means the campaign guard found no
        // campaign row - the deleteCampaign raced in after step 6. No order
        // row was written, and the cap is enforced only by step 6, so this
        // is NOT_FOUND, not a limit error.
        assert.throws(
            () => response({ error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' } }),
            /NOT_FOUND: Campaign is no longer available/
        );
    });

    it('maps a unit-link ConditionCheck cancellation to CONFLICT (membership moved mid-flight)', () => {
        // SHOULD-4: cancellationReasons maps 1:1 onto transactItems
        // ([0] campaign totals UpdateItem, [1] order PutItem, [2] unit-link
        // ConditionCheck). A ConditionalCheckFailed at [2] with [0] clean
        // means the join guard moved between step 5's read and this write:
        // the membership was removed or re-pointed, which is retryable.
        assert.throws(
            () => response({
                error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' },
                result: {
                    cancellationReasons: [
                        { type: 'None' },
                        null,
                        { type: 'ConditionalCheckFailed', message: 'The conditional request failed' },
                    ],
                },
            }),
            /CONFLICT: Campaign unit membership changed; please retry your order/
        );
    });

    it('maps a missing first cancellation reason to CONFLICT when the guard is the failure', () => {
        assert.throws(
            () => response({
                error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' },
                result: {
                    cancellationReasons: [null, null, { type: 'ConditionalCheckFailed' }],
                },
            }),
            /CONFLICT: Campaign unit membership changed; please retry your order/
        );
    });

    it('keeps NOT_FOUND when the campaign guard itself failed', () => {
        // A ConditionalCheckFailed at [0] means the campaign row is gone -
        // the historical ARCH-1 mapping, even if the unit guard also failed.
        assert.throws(
            () => response({
                error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' },
                result: {
                    cancellationReasons: [
                        { type: 'ConditionalCheckFailed' },
                        null,
                        { type: 'ConditionalCheckFailed' },
                    ],
                },
            }),
            /NOT_FOUND: Campaign is no longer available/
        );
    });

    it('keeps NOT_FOUND when the cancellation reasons are too short to identify the guard', () => {
        assert.throws(
            () => response({
                error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' },
                result: { cancellationReasons: [{ type: 'ConditionalCheckFailed' }] },
            }),
            /NOT_FOUND: Campaign is no longer available/
        );
        assert.throws(
            () => response({
                error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' },
                result: { cancellationReasons: null },
            }),
            /NOT_FOUND: Campaign is no longer available/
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
                    totalAmountCents: 10,
                },
            },
        };
        assert.deepStrictEqual(response(ctx), {
            orderId: 'ORDER#c1#auto-generated-id',
            receiptUrl: '/r/c1/auto-generated-id/auto-generated-id',
            totalAmountCents: 10,
            buyerEmailProvided: false,
            confirmationEmailSent: false,
        });
    });

    it('returns INTERNAL_ERROR when the stash carries no written order row', () => {
        assert.throws(() => response({ result: { keys: [] }, stash: {} }), /INTERNAL_ERROR: Order could not be written/);
    });
});
