import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './campaign_total_revenue_resolver.js';

describe('campaign_total_revenue_resolver request', () => {
    it('serves the integer-cents counter with no datastore call when present (#746)', () => {
        const result = request({ source: { campaignId: 'CAMPAIGN#c1', totalRevenueCents: 5997 } });
        assert.strictEqual(result, 5997);
    });

    it('serves a zero counter instead of falling back (#746)', () => {
        const result = request({ source: { campaignId: 'CAMPAIGN#c1', totalRevenueCents: 0 } });
        assert.strictEqual(result, 0);
    });

    it('falls back to a SUM Query projecting totalAmountCents for campaigns without the counter', () => {
        const result = request({ source: { campaignId: 'CAMPAIGN#c1' } });
        assert.strictEqual(result.operation, 'Query');
        assert.deepStrictEqual(result.projection, { expression: 'totalAmountCents' });
        assert.strictEqual(result.query.expression, 'campaignId = :campaignId');
        assert.deepStrictEqual(result.query.expressionValues, { ':campaignId': 'CAMPAIGN#c1' });
    });

    it('falls back when the counter attribute is explicitly null', () => {
        const result = request({ source: { campaignId: 'CAMPAIGN#c1', totalRevenueCents: null } });
        assert.strictEqual(result.operation, 'Query');
    });
});

describe('campaign_total_revenue_resolver response', () => {
    it('sums whole cents exactly (10 + 20 = 30, the dollars-era float tail cannot occur)', () => {
        // In dollar floats 0.1 + 0.2 accumulates to 0.30000000000000004; in
        // cents the same values are 10 + 20 = 30 with no drift to round away.
        const result = response({
            result: { items: [{ totalAmountCents: 10 }, { totalAmountCents: 20 }] },
        });
        assert.strictEqual(result, 30);
    });

    it('keeps an exact sum intact', () => {
        assert.strictEqual(
            response({ result: { items: [{ totalAmountCents: 1000 }, { totalAmountCents: 997 }] } }),
            1997
        );
    });

    it('zero orders yields 0', () => {
        assert.strictEqual(response({ result: { items: [] } }), 0);
    });

    it('skips an order whose projected totalAmountCents is missing', () => {
        // The projection asks only for totalAmountCents; a legacy order row
        // without it yields undefined, which must not poison the sum into NaN.
        const result = response({
            result: { items: [{ totalAmountCents: 10 }, {}, { totalAmountCents: 20 }] },
        });
        assert.strictEqual(result, 30);
    });

    it('skips a non-finite totalAmountCents instead of returning NaN', () => {
        const result = response({
            result: { items: [{ totalAmountCents: 10 }, { totalAmountCents: Number.NaN }, { totalAmountCents: Infinity }] },
        });
        assert.strictEqual(result, 10);
    });

    it('propagates a data source error', () => {
        assert.throws(
            () => response({ error: { message: 'boom', type: 'DynamoDB:ValidationException' } }),
            /DynamoDB:ValidationException: boom/
        );
    });
});
