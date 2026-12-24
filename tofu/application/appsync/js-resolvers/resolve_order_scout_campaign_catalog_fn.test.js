import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './resolve_order_scout_campaign_catalog_fn.js';

describe('resolve_order_scout_campaign_catalog_fn request', () => {
    it('returns a no-op GetItem and sets the skip flag when the join already resolved a catalogId', () => {
        const ctx = {
            source: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
            stash: { catalogId: 'CATALOG#originating-cat' },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'GetItem');
        assert.deepStrictEqual(result.key, { profileId: 'NOOP', campaignId: 'NOOP' });
        assert.strictEqual(result.consistentRead, undefined);
        assert.strictEqual(ctx.stash.scoutCatalogSkipped, true);
    });

    it('reads the Scout Campaign base row strongly consistently for an independent order', () => {
        const ctx = {
            source: { profileId: 'p1', campaignId: 'c1' },
            stash: {},
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'GetItem');
        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' });
    });

    it('does not double-prefix a profileId or campaignId that already carries its prefix', () => {
        const ctx = {
            source: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
            stash: {},
        };

        assert.deepStrictEqual(request(ctx).key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' });
    });

    it('throws INVALID_INPUT when the order is missing its profile or campaign identity', () => {
        for (const profileId of [undefined, null, '', '   ']) {
            const ctx = {
                source: { profileId, campaignId: 'CAMPAIGN#c1' },
                stash: {},
            };

            assert.throws(() => request(ctx), /INVALID_INPUT: Order is missing its profile or campaign identity/);
        }
        for (const campaignId of [undefined, null, '', '   ']) {
            const ctx = {
                source: { profileId: 'PROFILE#p1', campaignId },
                stash: {},
            };

            assert.throws(() => request(ctx), /INVALID_INPUT: Order is missing its profile or campaign identity/);
        }
    });
});

describe('resolve_order_scout_campaign_catalog_fn response', () => {
    it('returns null without touching catalogId when the join already resolved it', () => {
        const ctx = {
            source: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
            stash: { catalogId: 'CATALOG#originating-cat', scoutCatalogSkipped: true },
            result: null,
        };

        assert.strictEqual(response(ctx), null);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#originating-cat');
    });

    it('stashes the Scout Campaign catalogId and returns null for an independent order', () => {
        const campaign = {
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#c1',
            catalogId: 'CATALOG#scout-cat',
        };
        const ctx = {
            source: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
            stash: {},
            result: campaign,
        };

        const result = response(ctx);

        assert.strictEqual(result, null);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#scout-cat');
    });

    it('feeds fetch_order_catalog the Scout Campaign catalog for an independent order', () => {
        const ctx = {
            source: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
            stash: {},
        };
        const campaign = { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#scout-cat' };

        assert.strictEqual(response({ ...ctx, result: campaign }), null);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#scout-cat');
    });

    it('throws NOT_FOUND when the Scout Campaign row is missing', () => {
        const ctx = {
            source: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
            stash: {},
            result: null,
        };

        assert.throws(() => response(ctx), /NOT_FOUND: Scout Campaign not found for the order/);
    });

    it('throws INVALID_INPUT when the Scout Campaign has no catalogId', () => {
        const ctx = {
            source: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
            stash: {},
            result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
        };

        assert.throws(() => response(ctx), /INVALID_INPUT: Scout Campaign does not have a catalog assigned/);
    });

    it('propagates ctx.error', () => {
        const ctx = {
            source: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
            stash: {},
            error: { message: 'DynamoDB failure', type: 'INTERNAL_ERROR' },
        };

        assert.throws(() => response(ctx), /INTERNAL_ERROR: DynamoDB failure/);
    });
});
