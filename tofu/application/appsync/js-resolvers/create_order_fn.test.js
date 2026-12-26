import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './create_order_fn.js';
import { parseOrderKey } from './lib/order_keys.js';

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
          { productId: 'PROD#1', productName: 'Popcorn', priceCents: 199 },
          { productId: 'PROD#2', productName: 'Caramel', priceCents: 10 },
          { productId: 'PROD#3', productName: 'Cheese', priceCents: 20 },
        ],
      },
    },
  };

  it('calculates per-unit cents, subtotalCents and totalAmountCents without float drift', () => {
    const result = request(baseCtx);
    assert.strictEqual(result.operation, 'PutItem');
    const order = result.attributeValues;
    assert.strictEqual(order.lineItems[0].subtotalCents, 597);
    assert.strictEqual(order.totalAmountCents, 597);
  });

  it('mints an order id the shared parser reads back as the same campaign (#534)', () => {
    // The minter and the reader now share one grammar owner in
    // lib/order_keys.js, so the key this resolver writes must parse back.
    const result = request(baseCtx);
    assert.deepStrictEqual(parseOrderKey(result.key.orderId), {
      campaignId: 'CAMPAIGN#c1',
      suffix: 'auto-generated-id',
    });
    assert.strictEqual(result.attributeValues.orderId, result.key.orderId);
  });

  it('accurately sums multiple items in whole cents (10 + 20 = 30, no float tail)', () => {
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
    const order = result.attributeValues;
    assert.strictEqual(order.lineItems[0].subtotalCents, 10);
    assert.strictEqual(order.lineItems[1].subtotalCents, 20);
    assert.strictEqual(order.totalAmountCents, 30);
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

  it('stashes the denormalized-totals delta for sync_campaign_totals_fn (#746)', () => {
    const stash = { ...baseCtx.stash };
    request({ ...baseCtx, stash });
    assert.deepStrictEqual(stash.totalsDelta, {
      profileId: 'PROFILE#p1',
      campaignId: 'CAMPAIGN#c1',
      count: 1,
      revenueCents: 597,
    });
  });
});

describe('create_order_fn response', () => {
  it('returns the order result', () => {
    const order = { orderId: 'ORDER#1', campaignId: 'CAMPAIGN#1' };
    const result = response({ result: order });
    assert.deepStrictEqual(result, order);
  });

  it('throws on AppSync error', () => {
    assert.throws(
      () => response({ error: { message: 'Failed', type: 'DynamoDB' } }),
      /DynamoDB: Failed/
    );
  });
});
