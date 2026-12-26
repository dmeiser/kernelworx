import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './resolve_order_unit_campaign_catalog_fn.js';

describe('resolve_order_unit_campaign_catalog_fn request', () => {
    it('returns a no-op GetItem when the order carries no unitCampaignId', () => {
        for (const unitCampaignId of [undefined, null, '', '   ']) {
            const ctx = {
                source: { campaignId: 'CAMPAIGN#c1', unitCampaignId },
            };

            const result = request(ctx);

            assert.strictEqual(result.operation, 'GetItem');
            assert.deepStrictEqual(result.key, { pk: 'UNIT_CAMPAIGN#NOOP', sk: 'METADATA' });
            assert.strictEqual(result.consistentRead, undefined);
        }
    });

    it('reads the originating Unit Campaign metadata row strongly consistently', () => {
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitId: 'UNIT#u1', unitCampaignId: 'uc-1' },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'GetItem');
        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.key, { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' });
    });

    it('reads the originating Unit Campaign even when the order carries no unitId', () => {
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-legacy-1' },
        };

        const result = request(ctx);

        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.key, { pk: 'UNIT_CAMPAIGN#uc-legacy-1', sk: 'METADATA' });
    });

    it('does not double-prefix a unitCampaignId that already carries UNIT_CAMPAIGN#', () => {
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'UNIT_CAMPAIGN#uc-1' },
        };

        assert.deepStrictEqual(request(ctx).key, { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' });
    });

    it('reads from ctx.source, not from a stashed order', () => {
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' },
            stash: { order: { campaignId: 'CAMPAIGN#other', unitCampaignId: 'uc-other' } },
        };

        assert.deepStrictEqual(request(ctx).key, { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' });
    });
});

describe('resolve_order_unit_campaign_catalog_fn response', () => {
    it('returns null without touching catalogId when the order is independent', () => {
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1' },
            stash: {},
            result: null,
        };

        assert.strictEqual(response(ctx), null);
        assert.strictEqual(ctx.stash.catalogId, undefined);
    });

    it('stashes the originating Unit Campaign catalogId and returns null', () => {
        const unitCampaign = {
            pk: 'UNIT_CAMPAIGN#uc-1',
            sk: 'METADATA',
            unitCampaignId: 'uc-1',
            catalogId: 'CATALOG#originating-cat',
        };
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' },
            stash: {},
            result: unitCampaign,
        };

        const result = response(ctx);

        assert.strictEqual(result, null);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#originating-cat');
    });

    it('feeds fetch_order_catalog the originating catalog after a removal and catalog change', () => {
        // Sale happened under uc-1 (catalog CATALOG#originating-cat). The Scout left,
        // switched its own catalog to CATALOG#scout-new-cat, and an edit now arrives.
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' },
            stash: {},
        };
        const unitCampaign = { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA', catalogId: 'CATALOG#originating-cat' };

        assert.strictEqual(response({ ...ctx, result: unitCampaign }), null);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#originating-cat');
    });

    it('throws NOT_FOUND when the originating Unit Campaign row is missing', () => {
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-gone' },
            stash: {},
            result: null,
        };

        assert.throws(() => response(ctx), /NOT_FOUND: Originating Unit Campaign not found: UNIT_CAMPAIGN#uc-gone/);
    });

    it('throws INVALID_INPUT when the originating Unit Campaign has no catalogId', () => {
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' },
            stash: {},
            result: { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' },
        };

        assert.throws(() => response(ctx), /INVALID_INPUT: Originating Unit Campaign does not have a catalog assigned/);
    });

    it('propagates ctx.error', () => {
        const ctx = {
            source: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' },
            stash: {},
            error: { message: 'DynamoDB failure', type: 'INTERNAL_ERROR' },
        };

        assert.throws(() => response(ctx), /INTERNAL_ERROR: DynamoDB failure/);
    });
});
