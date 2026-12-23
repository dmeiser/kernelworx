import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './create_order_fn.js';
import { parseOrderKey } from './lib/order_keys.js';
import { requestFingerprint } from './lib/custody_sale.js';

describe('create_order_fn request', () => {
  const baseCtx = {
    args: {
      input: {
        profileId: 'PROFILE#p1',
        campaignId: 'CAMPAIGN#c1',
        customerName: 'Alice',
        orderDate: '2024-01-01T00:00:00Z',
        lineItems: [
          { productId: 'PROD#1', quantity: 3 },
        ],
      },
    },
    stash: {
      campaign: { profileId: 'PROFILE#p1' },
      catalog: {
        products: [
          { productId: 'PROD#1', productName: 'Popcorn', price: 1.99 },
          { productId: 'PROD#2', productName: 'Caramel', price: 0.10 },
          { productId: 'PROD#3', productName: 'Cheese', price: 0.20 },
        ],
      },
    },
  };

  it('calculates line item subtotal and totalAmount using integer cents without float drift', () => {
    const result = request(baseCtx);
    assert.strictEqual(result.operation, 'TransactWriteItems');
    const order = result.transactItems[0].attributeValues;
    assert.strictEqual(order.lineItems[0].subtotal, 5.97);
    assert.strictEqual(order.totalAmount, 5.97);
  });

  it('mints an order id the shared parser reads back as the same campaign (#534)', () => {
    const result = request(baseCtx);
    const orderWrite = result.transactItems[0];
    assert.deepStrictEqual(parseOrderKey(orderWrite.key.orderId), {
      campaignId: 'CAMPAIGN#c1',
      suffix: 'auto-generated-id',
    });
    assert.strictEqual(orderWrite.attributeValues.orderId, orderWrite.key.orderId);
  });

  it('accurately sums multiple items without float drift (e.g. 0.10 + 0.20 = 0.30)', () => {
    const ctx = {
      ...baseCtx,
      args: {
        input: {
          ...baseCtx.args.input,
          lineItems: [
            { productId: 'PROD#2', quantity: 1 },
            { productId: 'PROD#3', quantity: 1 },
          ],
        },
      },
    };
    const result = request(ctx);
    const order = result.transactItems[0].attributeValues;
    assert.strictEqual(order.lineItems[0].subtotal, 0.1);
    assert.strictEqual(order.lineItems[1].subtotal, 0.2);
    assert.strictEqual(order.totalAmount, 0.3);
  });

  it('rejects an empty lineItems array', () => {
    const ctx = {
      ...baseCtx,
      args: {
        input: {
          ...baseCtx.args.input,
          lineItems: [],
        },
      },
    };
    assert.throws(
      () => request(ctx),
      /INVALID_INPUT: Order must have at least one line item/
    );
  });

  it('rejects lineItems exceeding MAX_ORDER_LINE_ITEMS before building a write plan', () => {
    const tooMany = Array.from({ length: 101 }, () => ({ productId: 'PROD#1', quantity: 1 }));
    const ctx = {
      ...baseCtx,
      args: {
        input: {
          ...baseCtx.args.input,
          lineItems: tooMany,
        },
      },
    };
    assert.throws(
      () => request(ctx),
      /INVALID_INPUT: Order must have at most 100 line items/
    );
  });

  it('rejects quantity less than 1', () => {
    const ctx = {
      ...baseCtx,
      args: {
        input: {
          ...baseCtx.args.input,
          lineItems: [{ productId: 'PROD#1', quantity: 0 }],
        },
      },
    };
    assert.throws(
      () => request(ctx),
      /INVALID_INPUT: Quantity must be at least 1/
    );
  });

  it('rejects unknown product in catalog', () => {
    const ctx = {
      ...baseCtx,
      args: {
        input: {
          ...baseCtx.args.input,
          lineItems: [{ productId: 'PROD#UNKNOWN', quantity: 1 }],
        },
      },
    };
    assert.throws(
      () => request(ctx),
      /INVALID_INPUT: Product PROD#UNKNOWN not found in catalog/
    );
  });

  it('updates denormalized campaign totals inside the transaction with no trailing delta (#746)', () => {
    const stash = { ...baseCtx.stash };
    const result = request({ ...baseCtx, stash });
    assert.strictEqual(stash.totalsDelta, undefined);
    const counter = result.transactItems.find((item) => item.table === '${campaigns_table_name}');
    assert.strictEqual(counter.operation, 'UpdateItem');
    assert.deepStrictEqual(counter.update.expressionValues, { ':count': 1, ':revenue': 5.97 });
  });

  const JOINED_STASH = {
    membershipGuard: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026', unitId: 'UNIT#pack-3149' },
  };

  function writtenRow(ctx) {
    const req = request(ctx);
    return req.transactItems[0].attributeValues;
  }

  it('captures the joined scope on the order row from the join guard (API-FIX-05)', () => {
    const ctx = { ...baseCtx, stash: { ...baseCtx.stash, ...JOINED_STASH } };
    const order = writtenRow(ctx);
    assert.strictEqual(order.unitId, 'UNIT#pack-3149');
    assert.strictEqual(order.unitCampaignId, 'uc-pack-3149-fall-2026');
  });

  it('leaves an order written after removal attributed to no Unit', () => {
    const ctx = {
      ...baseCtx,
      stash: {
        ...baseCtx.stash,
        campaign: { profileId: 'PROFILE#p1', unitId: 'UNIT#pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
      },
    };
    const order = writtenRow(ctx);
    assert.strictEqual(order.unitId, undefined);
    assert.strictEqual(order.unitCampaignId, undefined);
  });

  it('attributes an order to the Unit the Scout moved to, not the one the campaign row still shows', () => {
    const ctx = {
      ...baseCtx,
      stash: {
        ...baseCtx.stash,
        campaign: { profileId: 'PROFILE#p1', unitId: 'UNIT#pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
        membershipGuard: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-crew-529-spring-2027', unitId: 'UNIT#crew-529' },
      },
    };
    const order = writtenRow(ctx);
    assert.strictEqual(order.unitId, 'UNIT#crew-529');
    assert.strictEqual(order.unitCampaignId, 'uc-crew-529-spring-2027');
  });

  it('names the Unit Campaign a guard points at even when its metadata row is gone', () => {
    const ctx = {
      ...baseCtx,
      stash: {
        ...baseCtx.stash,
        membershipGuard: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026' },
      },
    };
    const order = writtenRow(ctx);
    assert.strictEqual(order.unitCampaignId, 'uc-pack-3149-fall-2026');
    assert.strictEqual(order.unitId, null);
  });

  it('records an independent campaign as an omitted origin, never a NULL GSI key (ORD-API-01-02)', () => {
    const order = request(baseCtx).transactItems[0].attributeValues;
    assert.strictEqual(Object.hasOwn(order, 'unitId'), false);
    assert.strictEqual(Object.hasOwn(order, 'unitCampaignId'), false);
    assert.strictEqual(Object.hasOwn(order, 'orderSortKey'), false);
  });

  it('stamps createdByAccountId when claims.sub is present and omits it when absent (WORK-772)', () => {
    const withCaller = request({ ...baseCtx, identity: { claims: { sub: 'acct-123' } } });
    assert.strictEqual(withCaller.transactItems[0].attributeValues.createdByAccountId, 'acct-123');

    const withoutCaller = request(baseCtx);
    assert.strictEqual(Object.hasOwn(withoutCaller.transactItems[0].attributeValues, 'createdByAccountId'), false);
  });

  it('pins the campaign against deletion in the same transaction as the order PutItem', () => {
    const result = request(baseCtx);
    const campaignPin = result.transactItems.find(
      (item) => item.table === '${campaigns_table_name}'
    );
    assert.strictEqual(campaignPin.operation, 'UpdateItem');
    assert.deepStrictEqual(campaignPin.key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' });
    assert.strictEqual(
      campaignPin.condition.expression,
      'attribute_exists(campaignId) AND attribute_not_exists(#deletionPending)'
    );
    assert.deepStrictEqual(campaignPin.condition.expressionNames, {
      '#deletionPending': 'deletionPending',
    });
    assert.ok(result.transactItems.indexOf(campaignPin) > 0);
  });

  it('pins an absent guard row in a transaction when no guard row was read (ARCH-5)', () => {
    const result = request(baseCtx);
    assert.strictEqual(result.operation, 'TransactWriteItems');
    assert.strictEqual(result.transactItems.length, 3);
    assert.strictEqual(result.transactItems[0].operation, 'PutItem');
    const pin = result.transactItems[1];
    assert.strictEqual(pin.operation, 'ConditionCheck');
    assert.strictEqual(pin.table, '${unit_campaigns_table_name}');
    assert.deepStrictEqual(pin.key, { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' });
    assert.strictEqual(pin.condition.expression, 'attribute_not_exists(#pk)');
    assert.deepStrictEqual(pin.condition.expressionNames, { '#pk': 'pk' });
  });

  it('pins the guard in a transaction when a live join was read (FUNC-3)', () => {
    const stash = { ...baseCtx.stash, ...JOINED_STASH };
    const result = request({ ...baseCtx, stash });
    assert.strictEqual(result.operation, 'TransactWriteItems');
    assert.strictEqual(result.transactItems[0].operation, 'PutItem');
    assert.strictEqual(result.transactItems[0].table, '${orders_table_name}');
    const pin = result.transactItems[1];
    assert.strictEqual(pin.operation, 'ConditionCheck');
    assert.strictEqual(pin.table, '${unit_campaigns_table_name}');
    assert.deepStrictEqual(pin.key, { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' });
    assert.strictEqual(pin.condition.expression, 'activeUnitCampaignId = :joinedTo');
    assert.deepStrictEqual(pin.condition.expressionValues, { ':joinedTo': 'uc-pack-3149-fall-2026' });
    assert.deepStrictEqual(stash.orderItem.orderId, result.transactItems[0].key.orderId);
  });

  it('pins "still no live join" when the guard row exists without one (FUNC-3)', () => {
    const ctx = {
      ...baseCtx,
      stash: {
        ...baseCtx.stash,
        membershipGuard: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' },
      },
    };
    const pin = request(ctx).transactItems[1];
    assert.strictEqual(pin.condition.expression, 'attribute_not_exists(activeUnitCampaignId)');
    assert.strictEqual(pin.condition.expressionValues, undefined);
  });
});

describe('create_order_fn response', () => {
  it('returns the order result', () => {
    const order = { orderId: 'ORDER#1', campaignId: 'CAMPAIGN#1' };
    const result = response({ result: order });
    assert.deepStrictEqual(result, order);
  });

  it('replays the stashed row for a transaction write', () => {
    const order = { orderId: 'ORDER#1', campaignId: 'CAMPAIGN#c1' };
    const result = response({ stash: { orderItem: order }, result: { keys: [{ campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#1' }] } });
    assert.deepStrictEqual(result, order);
  });

  it('maps a transaction cancellation to CONFLICT (FUNC-3: the join moved mid-flight)', () => {
    assert.throws(
      () => response({ error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled' } }),
      /CONFLICT: The campaign changed while this order was being placed/
    );
  });

  it('maps a first-join cancellation on the absent-guard pin to CONFLICT with nothing committed (ARCH-5)', () => {
    const ctx = {
      args: {
        input: {
          profileId: 'PROFILE#p1',
          campaignId: 'CAMPAIGN#c1',
          customerName: 'Alice',
          orderDate: '2024-01-01T00:00:00Z',
          lineItems: [{ productId: 'PROD#1', quantity: 1 }],
        },
      },
      stash: {
        campaign: { profileId: 'PROFILE#p1' },
        catalog: { products: [{ productId: 'PROD#1', productName: 'Popcorn', price: 1.99 }] },
      },
    };
    const written = request(ctx);
    assert.strictEqual(written.operation, 'TransactWriteItems');
    assert.throws(
      () =>
        response({
          stash: ctx.stash,
          error: {
            type: 'DynamoDB:TransactionCanceledException',
            message: 'Transaction cancelled, reasons [None, ConditionalCheckFailedException]',
          },
        }),
      /CONFLICT: The campaign changed while this order was being placed/
    );
  });

  it('throws on AppSync error', () => {
    assert.throws(
      () => response({ error: { message: 'Failed', type: 'DynamoDB' } }),
      /DynamoDB: Failed/
    );
  });

  it('maps a retryable TransactionConflict cancellation to RESOURCE_BUSY instead of a business refusal (FUNC-6)', () => {
    assert.throws(
      () => response({ error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled, reasons [None, TransactionConflict]' } }),
      /RESOURCE_BUSY: Order temporarily unavailable/
    );
  });

  it('maps a retryable throttling cancellation to RESOURCE_BUSY instead of CONFLICT (FUNC-6)', () => {
    assert.throws(
      () => response({ error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled, reasons [None, ThrottlingError]' } }),
      /RESOURCE_BUSY: Order temporarily unavailable/
    );
  });
});

describe('create_order_fn request: CONSUME_SCOUT_CUSTODY (ORD-API-02)', () => {
    const INVENTORY_TABLE = '${inventory_table_name}';
    const FULFILLMENT_TABLE = '${order_fulfillments_table_name}';
    const ORDERS_TABLE = '${orders_table_name}';
    const ACCOUNT = '11111111-1111-4111-8111-111111111111';
    const NOW_MOMENT = '2024-01-01T00:00:00+00:00';
    const JOINED = {
        campaign: { profileId: 'PROFILE#p1', unitId: 'UNIT#pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
        membershipGuard: {
            pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1',
            sk: 'MEMBERSHIP_GUARD',
            activeUnitCampaignId: 'uc-pack-3149-fall-2026',
            unitId: 'UNIT#pack-3149'
        }
    };

    function saleCtx(options) {
        const opts = options || {};
        const input = Object.assign(
            {
                profileId: 'PROFILE#p1',
                campaignId: 'CAMPAIGN#c1',
                customerName: 'Alice',
                orderDate: '2024-01-01T00:00:00Z',
                paymentMethod: 'Cash',
                fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
                idempotencyKey: 'sale-1',
                lineItems: [{ productId: 'PROD#1', quantity: 5 }]
            },
            opts.input || {}
        );
        const stash = Object.assign({}, JOINED, {
            catalog: {
                products: [
                    { productId: 'PROD#1', productName: 'Popcorn', price: 1.99 },
                    { productId: 'PROD#2', productName: 'Caramel', price: 0.1 }
                ]
            },
            custodySaleRead: { unitCampaignId: 'uc-pack-3149-fall-2026', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1' },
            profileWriteAuthorized: true,
            custodyRows: opts.custodyRows || [],
            idempotencyMarker: opts.marker === undefined ? null : opts.marker
        });
        return { args: { input }, identity: { claims: { sub: ACCOUNT } }, stash };
    }

    function itemsByTable(result, table) {
        return result.transactItems.filter(function (item) {
            return item.table === table;
        });
    }

    function orderRow(result) {
        return itemsByTable(result, ORDERS_TABLE)[0].attributeValues;
    }

    function fingerprintOf(ctx) {
        return requestFingerprint({
            mode: 'CONSUME_SCOUT_CUSTODY',
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#c1',
            customerName: ctx.args.input.customerName,
            customerPhone: ctx.args.input.customerPhone,
            customerAddress: ctx.args.input.customerAddress,
            orderDate: ctx.args.input.orderDate,
            paymentMethod: ctx.args.input.paymentMethod,
            notes: ctx.args.input.notes,
            lineItems: ctx.args.input.lineItems.map(function (line) {
                return { productId: line.productId, quantity: line.quantity };
            })
        });
    }

    it('requires a key, because this is the one order mode that moves stock', () => {
        const ctx = saleCtx({ input: { idempotencyKey: null }, custodyRows: [{ productId: 'PROD#1', withScoutQty: 9, version: 1 }] });
        assert.throws(() => request(ctx), /INVALID_INPUT: A request key is required when consuming stock with the Scout/);
    });

    it('refuses a custody sale with no session, because the marker is keyed by the caller', () => {
        const ctx = saleCtx({ custodyRows: [{ productId: 'PROD#1', withScoutQty: 9, version: 1 }] });
        delete ctx.identity;
        assert.throws(() => request(ctx), /UNAUTHORIZED: A signed-in account is required to place a custody sale/);
    });

    it('consumes available custody and writes Order + decrement + fulfillment + movement + marker as one transaction (ORD-API-02-01)', () => {
        const ctx = saleCtx({ custodyRows: [{ productId: 'PROD#1', withScoutQty: 7, version: 4, profileId: 'PROFILE#p1' }] });
        const result = request(ctx);
        assert.strictEqual(result.operation, 'TransactWriteItems');

        const order = orderRow(result);
        assert.strictEqual(order.lineItems[0].fulfilledQuantity, 5);
        assert.strictEqual(order.fulfillmentVersion, 0);

        const custody = itemsByTable(result, INVENTORY_TABLE).filter(function (item) {
            return item.operation === 'UpdateItem';
        });
        assert.strictEqual(custody.length, 1);
        assert.deepStrictEqual(custody[0].key, { pk: 'UNIT_CAMPAIGN#uc-pack-3149-fall-2026', sk: 'PRODUCT#PROD#1#CUSTODY#PROFILE#p1' });
        assert.strictEqual(custody[0].condition.expression, '#version = :expectedVersion AND #withScoutQty >= :scoutFloor');
        assert.strictEqual(custody[0].condition.expressionValues[':expectedVersion'], 4);
        assert.strictEqual(custody[0].condition.expressionValues[':scoutFloor'], 5);
        assert.strictEqual(custody[0].update.expressionValues[':scoutDelta'], -5);

        const fulfillments = itemsByTable(result, FULFILLMENT_TABLE).filter(function (item) {
            return item.attributeValues && item.attributeValues.entityType === 'OrderFulfillment';
        });
        assert.strictEqual(fulfillments.length, 1);
        const record = fulfillments[0].attributeValues;
        assert.deepStrictEqual(fulfillments[0].key, { pk: order.orderId, sk: 'FULFILLMENT#' + NOW_MOMENT + '#auto-generated-id' });
        assert.strictEqual(record.source, 'SCOUT_CUSTODY');
        assert.strictEqual(record.recordType, 'FULFILL');
        assert.strictEqual(record.quantity, 5);
        assert.strictEqual(record.lineItemId, fulfillments[0].attributeValues.lineItemId);
        assert.strictEqual(record.actorAccountId, ACCOUNT);
        assert.strictEqual(record.unitId, 'UNIT#pack-3149');
        assert.strictEqual(record.unitCampaignId, 'uc-pack-3149-fall-2026');
        assert.strictEqual(record.inventoryMovementId, 'auto-generated-id');

        const movements = itemsByTable(result, INVENTORY_TABLE).filter(function (item) {
            return item.attributeValues && item.attributeValues.entityType === 'InventoryMovement';
        });
        assert.strictEqual(movements.length, 1);
        const movement = movements[0].attributeValues;
        assert.strictEqual(movement.movementType, 'SCOUT_SALE_CONSUME');
        assert.strictEqual(movement.withScoutDelta, -5);
        assert.strictEqual(movement.kernelPhysicalDelta, 0);
        assert.strictEqual(movement.profileId, 'PROFILE#p1');
        assert.strictEqual(movement.orderId, order.orderId);
        assert.strictEqual(movement.fulfillmentId, record.fulfillmentId);
        assert.strictEqual(movement.saleId, undefined);
        assert.strictEqual(movement.idempotencyKey, 'sale-1');

        const markers = itemsByTable(result, FULFILLMENT_TABLE).filter(function (item) {
            return item.attributeValues && item.attributeValues.status === 'COMPLETED';
        });
        assert.strictEqual(markers.length, 1);
        assert.strictEqual(markers[0].attributeValues.resultId, order.orderId);
        assert.strictEqual(JSON.parse(markers[0].attributeValues.resultPayload).lineItems[0].fulfilledQuantity, 5);
        assert.strictEqual(ctx.stash.orderItem.lineItems[0].fulfilledQuantity, 5);
        assert.strictEqual(markers[0].condition.expression, 'attribute_not_exists(#pk) AND attribute_not_exists(#sk)');

        const balanceWrites = itemsByTable(result, INVENTORY_TABLE).filter(function (item) {
            return item.key && item.key.sk === 'PRODUCT#PROD#1#BALANCE';
        });
        assert.deepStrictEqual(balanceWrites, []);
        const counter = itemsByTable(result, CAMPAIGNS_TABLE);
        assert.strictEqual(counter.length, 1);
        assert.deepStrictEqual(counter[0].update.expressionValues[':revenue'], 9.95);
        assert.strictEqual(ctx.stash.totalsDelta, undefined);
    });

    it('consumes only what the Scout holds and leaves the remainder unfulfilled (ORD-API-02-02)', () => {
        const ctx = saleCtx({ custodyRows: [{ productId: 'PROD#1', withScoutQty: 3, version: 2 }] });
        const result = request(ctx);
        const order = orderRow(result);
        assert.strictEqual(order.lineItems[0].fulfilledQuantity, 3);
        assert.strictEqual(order.lineItems[0].quantity, 5);
        const custody = itemsByTable(result, INVENTORY_TABLE).filter(function (item) {
            return item.operation === 'UpdateItem';
        });
        assert.strictEqual(custody[0].update.expressionValues[':scoutDelta'], -3);
        assert.strictEqual(custody[0].condition.expressionValues[':scoutFloor'], 3);
    });

    it('never blocks on insufficient custody, and writes nothing stock-shaped when there is none', () => {
        const ctx = saleCtx({ custodyRows: [] });
        const result = request(ctx);
        assert.strictEqual(result.operation, 'TransactWriteItems');
        assert.strictEqual(result.transactItems.length, 4);
        assert.deepStrictEqual(itemsByTable(result, INVENTORY_TABLE), []);
        assert.strictEqual(orderRow(result).lineItems[0].fulfilledQuantity, 0);
        assert.strictEqual(itemsByTable(result, FULFILLMENT_TABLE).length, 1);
    });

    it('refuses a door-to-door sale for a REMOVED roster member, because no active membership means no custody (ARCH-2)', () => {
        const ctx = saleCtx({ custodyRows: [{ productId: 'PROD#1', withScoutQty: 9, version: 1 }] });
        delete ctx.stash.membershipGuard;
        assert.throws(() => request(ctx), /CONFLICT: Active Unit Campaign membership required/);
    });

    it('refuses rather than guesses when the joined scope moved between the two strong reads', () => {
        const ctx = saleCtx({ custodyRows: [{ productId: 'PROD#1', withScoutQty: 9, version: 1 }] });
        ctx.stash.custodySaleRead.unitCampaignId = 'uc-crew-529-spring-2027';
        assert.throws(() => request(ctx), /CONFLICT: The campaign changed scope while this order was being placed; try again/);
    });

    it('answers a retry from the completed marker even after the product is removed from the catalog (WORK-608)', () => {
        const stored = { orderId: 'ORDER#c1#old', fulfillmentVersion: 0, lineItems: [{ productId: 'PROD#1', quantity: 5, pricePerUnit: 1.99, subtotal: 9.95 }] };
        const ctx = saleCtx({ custodyRows: [] });
        ctx.stash.catalog = { products: [{ productId: 'PROD#2', productName: 'Caramel', price: 0.1 }] };
        ctx.stash.idempotencyMarker = {
            pk: 'IDEM#' + ACCOUNT + '#createOrder#CAMPAIGN%23c1',
            sk: 'IDEM#sale-1',
            status: 'COMPLETED',
            fingerprint: fingerprintOf(ctx),
            resultPayload: JSON.stringify(stored)
        };
        const answered = request(ctx);
        assert.deepStrictEqual(answered, stored);
        assert.strictEqual(ctx.stash.totalsDelta, undefined);
        assert.strictEqual(ctx.stash.orderItem, undefined);
    });

    it('answers a retry from the completed marker even when the catalog is absent or the product price is invalid (WORK-608)', () => {
        const stored = { orderId: 'ORDER#c1#old', fulfillmentVersion: 0, lineItems: [{ productId: 'PROD#1', quantity: 5, pricePerUnit: 1.99, subtotal: 9.95 }] };
        for (const catalog of [null, { products: [{ productId: 'PROD#1', productName: 'Popcorn', price: -1 }] }]) {
            const ctx = saleCtx({ custodyRows: [] });
            ctx.stash.catalog = catalog;
            ctx.stash.idempotencyMarker = {
                pk: 'IDEM#' + ACCOUNT + '#createOrder#CAMPAIGN%23c1',
                sk: 'IDEM#sale-1',
                status: 'COMPLETED',
                fingerprint: fingerprintOf(ctx),
                resultPayload: JSON.stringify(stored)
            };
            const answered = request(ctx);
            assert.deepStrictEqual(answered, stored);
        }
    });

    it('answers a retry from the completed marker after the product is repriced, and still rejects a changed payload (WORK-608)', () => {
        const stored = { orderId: 'ORDER#c1#old', fulfillmentVersion: 0, lineItems: [{ productId: 'PROD#1', quantity: 5, pricePerUnit: 1.99, subtotal: 9.95 }] };
        const ctx = saleCtx({ custodyRows: [] });
        ctx.stash.catalog = { products: [{ productId: 'PROD#1', productName: 'Popcorn', price: 9.99 }] };
        ctx.stash.idempotencyMarker = {
            pk: 'IDEM#' + ACCOUNT + '#createOrder#CAMPAIGN%23c1',
            sk: 'IDEM#sale-1',
            status: 'COMPLETED',
            fingerprint: fingerprintOf(ctx),
            resultPayload: JSON.stringify(stored)
        };
        assert.deepStrictEqual(request(ctx), stored);

        const changed = saleCtx({ input: { lineItems: [{ productId: 'PROD#1', quantity: 6 }] }, custodyRows: [] });
        changed.stash.catalog = { products: [{ productId: 'PROD#2', productName: 'Caramel', price: 0.1 }] };
        changed.stash.idempotencyMarker = ctx.stash.idempotencyMarker;
        assert.throws(() => request(changed), /INVALID_INPUT: That request key was already used for a different order/);
    });

    it('answers a retry from the completed marker and writes nothing (ORD-API-02-03)', () => {
        const stored = { orderId: 'ORDER#c1#old', fulfillmentVersion: 0, lineItems: [] };
        const ctx = saleCtx({ custodyRows: [{ productId: 'PROD#1', withScoutQty: 9, version: 1 }] });
        ctx.stash.idempotencyMarker = {
            pk: 'IDEM#' + ACCOUNT + '#createOrder#CAMPAIGN%23c1',
            sk: 'IDEM#sale-1',
            status: 'COMPLETED',
            fingerprint: fingerprintOf(ctx),
            resultPayload: JSON.stringify(stored)
        };
        const answered = request(ctx);
        assert.deepStrictEqual(answered, stored);
        assert.strictEqual(ctx.stash.totalsDelta, undefined);
        assert.strictEqual(ctx.stash.orderItem, undefined);
    });

    it('follows the Campaign into a new Unit Campaign without moving the sale that came before (ORD-API-02-04)', () => {
        const REJOINED_SCOPE = 'uc-pack-3149-spring-2025';
        const ORIGINAL_KEY = 'UNIT_CAMPAIGN#uc-pack-3149-fall-2026';
        const REJOINED_KEY = `UNIT_CAMPAIGN#${REJOINED_SCOPE}`;

        const first = request(saleCtx({ custodyRows: [{ productId: 'PROD#1', withScoutQty: 5, version: 2 }] }));
        const firstOrder = orderRow(first);
        assert.strictEqual(firstOrder.unitCampaignId, 'uc-pack-3149-fall-2026');

        const rejoined = saleCtx({
            input: { customerName: 'Second Buyer' },
            custodyRows: [{ productId: 'PROD#1', withScoutQty: 5, version: 2 }]
        });
        rejoined.stash.membershipGuard = Object.assign({}, rejoined.stash.membershipGuard, {
            activeUnitCampaignId: REJOINED_SCOPE
        });
        rejoined.stash.campaign = Object.assign({}, rejoined.stash.campaign, { unitCampaignId: REJOINED_SCOPE });
        rejoined.stash.custodySaleRead.unitCampaignId = REJOINED_SCOPE;
        const second = request(rejoined);

        const secondOrder = orderRow(second);
        assert.strictEqual(secondOrder.customerName, 'Second Buyer');
        assert.strictEqual(secondOrder.unitCampaignId, REJOINED_SCOPE, 'the new sale follows the current link');
        assert.strictEqual(secondOrder.unitId, 'UNIT#pack-3149');

        const secondFulfillments = itemsByTable(second, FULFILLMENT_TABLE).filter(function (item) {
            return item.attributeValues && item.attributeValues.entityType === 'OrderFulfillment';
        });
        assert.strictEqual(secondFulfillments.length, 1);
        assert.strictEqual(secondFulfillments[0].attributeValues.unitCampaignId, REJOINED_SCOPE);

        const custodyKeys = itemsByTable(second, INVENTORY_TABLE)
            .filter(function (item) {
                return item.operation === 'UpdateItem';
            })
            .map(function (item) {
                return item.key.pk;
            });
        assert.deepStrictEqual(custodyKeys, [REJOINED_KEY], 'custody is consumed where it is held, not where it was sold');

        const orderWrites = itemsByTable(second, ORDERS_TABLE);
        assert.strictEqual(orderWrites.length, 1);
        assert.strictEqual(orderWrites[0].operation, 'PutItem');
        assert.strictEqual(JSON.stringify(second.transactItems).indexOf(ORIGINAL_KEY), -1, 'the new sale wrote into the campaign the Scout left');
    });

    it('treats a marker still in flight as a race rather than a second sale', () => {
        const ctx = saleCtx({ marker: { status: 'IN_FLIGHT', fingerprint: 'fp' } });
        assert.throws(() => request(ctx), /RESOURCE_BUSY: This sale is still being processed for that request key/);
    });

    it('refuses the same key carrying a different order', () => {
        const ctx = saleCtx({ marker: { status: 'COMPLETED', fingerprint: 'some-other-order', resultPayload: '{}' } });
        assert.throws(() => request(ctx), /INVALID_INPUT: That request key was already used for a different order/);
    });

    it('calls a completed marker whose payload cannot be read an internal fault, not a caller error', () => {
        const ctx = saleCtx();
        ctx.stash.idempotencyMarker = { status: 'COMPLETED', fingerprint: fingerprintOf(ctx) };
        assert.throws(() => request(ctx), /INTERNAL_ERROR: The recorded result of this sale could not be read back/);
    });

    it('keeps a NONE-mode order on one PutItem with the campaign and guard pins and no stock write', () => {
        const ctx = saleCtx({ input: { fulfillmentMode: null, idempotencyKey: null }, custodyRows: [{ productId: 'PROD#1', withScoutQty: 9, version: 1 }] });
        const result = request(ctx);
        assert.strictEqual(result.operation, 'TransactWriteItems');
        assert.deepStrictEqual(itemsByTable(result, INVENTORY_TABLE), []);
        assert.strictEqual(result.transactItems.length, 3);
        assert.strictEqual(result.transactItems[0].attributeValues.lineItems[0].fulfilledQuantity, 0);
    });

    it('refuses a plan larger than the write budget before writing anything (§8.10)', () => {
        const many = [];
        const products = [];
        const rows = [];
        for (let i = 0; i < 60; i++) {
            many.push({ productId: 'PROD#' + i, quantity: 1 });
            products.push({ productId: 'PROD#' + i, productName: 'P' + i, price: 1 });
            rows.push({ productId: 'PROD#' + i, withScoutQty: 2, version: 1 });
        }
        const ctx = saleCtx({ input: { lineItems: many }, custodyRows: rows });
        ctx.stash.catalog = { products };
        assert.throws(() => request(ctx), /CONFLICT: This order needs 184 conditional writes; the limit is 90/);
    });
});

describe('create_order_fn response: which conditional write cancelled', () => {
    function cancelled(reasons, indexes) {
        const stash = { orderItem: { orderId: 'ORDER#c1#o1' }, orderWriteIndexes: indexes };
        return () =>
            response({
                stash,
                error: { type: 'DynamoDB:TransactionCanceledException', message: 'Transaction cancelled, please refer cancellation reasons for specific reasons ' + reasons }
            });
    }

    it('maps a cancelled marker insert to a retryable race', () => {
        assert.throws(cancelled('[None, None, ConditionalCheckFailedException, None]', { marker: 2, custody: [3] }), /RESOURCE_BUSY: This sale is already being processed for that request key/);
    });

    it('maps a cancelled custody decrement to a retryable conflict that says what moved', () => {
        assert.throws(cancelled('[None, None, None, ConditionalCheckFailedException, None]', { marker: 2, custody: [3, 4] }), /CONFLICT: Scout custody changed while this order was being placed; try again/);
    });

    it('maps a cancelled campaign counter ADD to a retryable conflict naming the campaign', () => {
        assert.throws(
            cancelled('[None, None, None, ConditionalCheckFailedException, None]', { marker: 2, custody: [4, 5], totals: 3 }),
            /CONFLICT: The campaign was removed while this order was being placed; try again/
        );
    });

    it('falls back to the membership-pin message when only the guard condition failed', () => {
        assert.throws(cancelled('[None, ConditionalCheckFailedException, None]', { marker: 2, custody: [3] }), /CONFLICT: The campaign changed while this order was being placed; try again/);
    });

    it('maps a cancelled non-custody campaign pin to a retryable campaign conflict', () => {
        assert.throws(
            cancelled('[None, None, ConditionalCheckFailedException]', { marker: -1, custody: [], totals: 2 }),
            /CONFLICT: The campaign was removed while this order was being placed; try again/
        );
    });
});

const CAMPAIGNS_TABLE = '${campaigns_table_name}';

function itemsOnTable(result, table) {
    return result.transactItems.filter(function (item) {
        return item.table === table;
    });
}

describe('create_order_fn request: the campaign counter rides the sale transaction (ARCH-2)', () => {
    function saleCtx(custodyRows) {
        return {
            args: {
                input: {
                    profileId: 'PROFILE#p1',
                    campaignId: 'CAMPAIGN#c1',
                    customerName: 'Alice',
                    orderDate: '2024-01-01T00:00:00Z',
                    paymentMethod: 'Cash',
                    fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
                    idempotencyKey: 'sale-1',
                    lineItems: [{ productId: 'PROD#1', quantity: 2 }]
                }
            },
            identity: { claims: { sub: '11111111-1111-4111-8111-111111111111' } },
            stash: {
                campaign: { profileId: 'PROFILE#p1', unitCampaignId: 'uc-1' },
                membershipGuard: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-1', unitId: 'UNIT#u1' },
                catalog: { products: [{ productId: 'PROD#1', productName: 'Popcorn', price: 1 }] },
                custodySaleRead: { unitCampaignId: 'uc-1', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1' },
                profileWriteAuthorized: true,
                custodyRows: custodyRows || []
            }
        };
    }

    it('adds the campaign ADD to the same transaction, and leaves nothing for the totals step', () => {
        const ctx = saleCtx([{ productId: 'PROD#1', withScoutQty: 5, version: 1 }]);
        const result = request(ctx);
        const counter = itemsOnTable(result, CAMPAIGNS_TABLE);
        assert.strictEqual(counter.length, 1);
        assert.strictEqual(counter[0].operation, 'UpdateItem');
        assert.deepStrictEqual(counter[0].key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' });
        assert.strictEqual(counter[0].update.expression, 'ADD #totalOrders :count, #totalRevenue :revenue');
        assert.deepStrictEqual(counter[0].update.expressionValues[':count'], 1);
        assert.deepStrictEqual(counter[0].update.expressionValues[':revenue'], 2);
        assert.strictEqual(counter[0].condition.expression, 'attribute_exists(campaignId) AND attribute_not_exists(#deletionPending)');
        assert.deepStrictEqual(counter[0].condition.expressionNames, { '#deletionPending': 'deletionPending' });
        assert.strictEqual(ctx.stash.totalsDelta, undefined);
        assert.ok(ctx.stash.orderWriteIndexes.totals >= 0);
    });

    it('pins the campaign against deletion inside an ordinary order transaction while keeping the trailing totals step', () => {
        const ctx = saleCtx();
        ctx.args.input.fulfillmentMode = null;
        ctx.args.input.idempotencyKey = null;
        const result = request(ctx);
        const campaignChecks = itemsOnTable(result, CAMPAIGNS_TABLE);
        assert.strictEqual(campaignChecks.length, 1);
        assert.strictEqual(campaignChecks[0].operation, 'UpdateItem');
        assert.deepStrictEqual(campaignChecks[0].key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' });
        assert.strictEqual(campaignChecks[0].condition.expression, 'attribute_exists(campaignId) AND attribute_not_exists(#deletionPending)');
        assert.deepStrictEqual(campaignChecks[0].condition.expressionNames, { '#deletionPending': 'deletionPending' });
        assert.strictEqual(ctx.stash.totalsDelta, undefined);
        assert.strictEqual(ctx.stash.orderWriteIndexes.totals, result.transactItems.indexOf(campaignChecks[0]));
    });
});

describe('create_order_fn request: the fingerprint covers every field the Order writes (FUNC-5)', () => {
    const base = {
        mode: 'CONSUME_SCOUT_CUSTODY',
        profileId: 'PROFILE#p1',
        campaignId: 'CAMPAIGN#c1',
        customerName: 'Alice',
        customerPhone: null,
        customerAddress: null,
        orderDate: '2024-01-01T00:00:00Z',
        paymentMethod: 'Cash',
        notes: null,
        lineItems: [{ productId: 'PROD#1', quantity: 2 }]
    };
    const original = requestFingerprint(base);

    it('refuses a key reused with a different payment method, date, contact, address or note', () => {
        for (const change of [
            { paymentMethod: 'Card' },
            { orderDate: '2024-01-02T00:00:00Z' },
            { customerPhone: '555-0100' },
            { notes: 'leave at door' },
            { customerAddress: { street: '1 Main', city: 'Springfield', state: 'IL', zipCode: '62701' } }
        ]) {
            assert.notStrictEqual(requestFingerprint({ ...base, ...change }), original, JSON.stringify(change) + ' must fingerprint differently');
        }
    });

    it('is stable across padding, and across an omitted versus an explicit null address', () => {
        assert.strictEqual(requestFingerprint({ ...base, customerName: '  Alice ' }), original);
        assert.strictEqual(requestFingerprint({ ...base, customerAddress: undefined }), original);
    });

    it('treats the same address written twice as one request', () => {
        assert.strictEqual(
            requestFingerprint({ ...base, customerAddress: { street: '1 Main', city: 'Springfield', state: 'IL', zipCode: '62701' } }),
            requestFingerprint({ ...base, customerAddress: { street: '1 Main', city: 'Springfield', state: 'IL', zipCode: '62701' } })
        );
    });
});

describe('create_order_fn request: a sale is authorized by Profile WRITE or the Unit Admin', () => {
    const INVENTORY_TABLE = '${inventory_table_name}';
    const ORDERS_TABLE = '${orders_table_name}';
    const ADMIN = '22222222-2222-4222-8222-222222222222';
    const UNIT = 'pack-3149';

    function adminCtx(options) {
        const opts = options || {};
        const custodyRows = opts.custodyRows === undefined ? [{ productId: 'PROD#1', withScoutQty: 5, version: 1 }] : opts.custodyRows;
        return {
            args: {
                input: {
                    profileId: 'PROFILE#p1',
                    campaignId: 'CAMPAIGN#c1',
                    customerName: 'Alice',
                    orderDate: '2024-01-01T00:00:00Z',
                    paymentMethod: 'Cash',
                    fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
                    idempotencyKey: 'sale-1',
                    lineItems: [{ productId: 'PROD#1', quantity: 2 }]
                }
            },
            identity: { claims: { sub: ADMIN } },
            stash: {
                campaign: { profileId: 'PROFILE#p1', unitId: opts.unitId === null ? undefined : UNIT, unitCampaignId: 'uc-pack-3149-fall-2026' },
                membershipGuard: opts.guard === null
                    ? null
                    : { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026', unitId: UNIT },
                catalog: { products: [{ productId: 'PROD#1', productName: 'Popcorn', price: 1 }] },
                custodySaleRead: { unitCampaignId: 'uc-pack-3149-fall-2026', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1' },
                profileWriteAuthorized: opts.profileWrite === true,
                unitAdminGrant: opts.grant === undefined ? null : opts.grant,
                custodyRows,
                idempotencyMarker: opts.marker === undefined ? null : opts.marker
            }
        };
    }

    function grantFor(unitId, accountId) {
        return { pk: 'UNIT#' + unitId, sk: 'GRANT#' + accountId, role: 'UNIT_ADMIN' };
    }

    it('records the sale for an admin of the Unit whose custody it consumes', () => {
        const ctx = adminCtx({ grant: grantFor(UNIT, ADMIN) });

        const result = request(ctx);

        const custody = itemsOnTable(result, INVENTORY_TABLE).filter(function (item) {
            return item.operation === 'UpdateItem';
        });
        assert.strictEqual(custody.length, 1);
        assert.strictEqual(custody[0].table, INVENTORY_TABLE);
        assert.strictEqual(itemsOnTable(result, ORDERS_TABLE).length, 1);
    });

    it('stamps createdByAccountId on orderItem when a Unit Admin records a zero-custody sale (WORK-772)', () => {
        const ctx = adminCtx({ profileWrite: false, grant: grantFor(UNIT, ADMIN), custodyRows: [] });

        const result = request(ctx);

        assert.deepStrictEqual(itemsOnTable(result, INVENTORY_TABLE), []);
        const fulfillments = result.transactItems.filter(function (item) {
            return item.attributeValues && item.attributeValues.entityType === 'OrderFulfillment';
        });
        assert.deepStrictEqual(fulfillments, []);
        const order = itemsOnTable(result, ORDERS_TABLE)[0].attributeValues;
        assert.strictEqual(order.createdByAccountId, ADMIN);
        assert.strictEqual(order.lineItems[0].fulfilledQuantity, 0);
        assert.strictEqual(ctx.stash.orderItem.createdByAccountId, ADMIN);
        const marker = result.transactItems.find(function (item) {
            return item.attributeValues && item.attributeValues.status === 'COMPLETED';
        });
        assert.strictEqual(JSON.parse(marker.attributeValues.resultPayload).createdByAccountId, ADMIN);
    });

    it('refuses a grant on a different Unit, because the guard names whose custody this is', () => {
        const ctx = adminCtx({ grant: grantFor('other-unit', ADMIN) });

        assert.throws(() => request(ctx), /FORBIDDEN: Forbidden: a custody sale needs the profile owner/);
    });

    it('refuses a grant belonging to another account, including a row planted at a guessable key', () => {
        const ctx = adminCtx({ grant: grantFor(UNIT, 'someone-else') });

        assert.throws(() => request(ctx), /FORBIDDEN/);
    });

    it('refuses a revoked admin: the grant row is deleted, and absence is the whole answer', () => {
        const ctx = adminCtx({ grant: null });

        assert.throws(() => request(ctx), /FORBIDDEN/);
    });

    it('refuses the READ-only share case with no grant, which is the denial the Profile path always gave', () => {
        const ctx = adminCtx({ profileWrite: false, grant: null });

        assert.throws(() => request(ctx), /FORBIDDEN/);
    });

    it('refuses an independent sale whose Profile half failed: no Unit means no Unit Admin to ask', () => {
        const ctx = adminCtx({ guard: null, unitId: null, custodyRows: [] });

        assert.throws(() => request(ctx), /FORBIDDEN/);
    });

    it('denies before replaying a completed marker, so a stored Order is not handed to a caller with no claim on it', () => {
        const ctx = adminCtx({ grant: null, marker: { status: 'COMPLETED', fingerprint: 'anything', resultPayload: { orderId: 'ORDER#x' } } });

        assert.throws(() => request(ctx), /FORBIDDEN/);
    });

    it('takes the Profile path without looking at the grant at all', () => {
        const ctx = adminCtx({ profileWrite: true, grant: null });

        const result = request(ctx);

        assert.strictEqual(itemsOnTable(result, ORDERS_TABLE).length, 1);
    });

    it('returns FORBIDDEN (not UNAUTHORIZED) on campaign-profile mismatch when profileWriteAuthorized is true (SEC-10)', () => {
        const ctx = adminCtx({ profileWrite: true, grant: null });
        ctx.stash.campaign.profileId = 'PROFILE#other';

        assert.throws(() => request(ctx), /FORBIDDEN: Campaign does not belong to the specified profile/);
    });

    it('returns the normalized custody-sale FORBIDDEN error for missing or mismatched campaign.profileId when profileWriteAuthorized is false (SEC-10)', () => {
        const expected =
            'FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit';
        const mismatched = adminCtx({ profileWrite: false, grant: null });
        mismatched.stash.campaign.profileId = 'PROFILE#other';
        const missing = adminCtx({ profileWrite: false, grant: null });
        delete missing.stash.campaign.profileId;

        for (const ctx of [mismatched, missing]) {
            assert.throws(
                () => request(ctx),
                (err) => {
                    assert.strictEqual(err.message, expected);
                    return true;
                }
            );
        }
    });
});
