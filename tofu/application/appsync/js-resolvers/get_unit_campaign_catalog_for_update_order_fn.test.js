import { describe, it } from 'node:test';
import assert from 'node:assert';
import { runtime } from '@aws-appsync/utils';
import { request, response } from './get_unit_campaign_catalog_for_update_order_fn.js';
import { request as fetchCatalogRequest, response as fetchCatalogResponse } from './fetch_catalog_for_update_fn.js';

describe('get_unit_campaign_catalog_for_update_order_fn request', () => {
    it('early-returns ctx.prev.result without a GetItem when skipCatalog is true', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const ctx = {
            stash: { skipCatalog: true, order: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' } },
            prev: { result: null },
        };

        const result = request(ctx);

        assert.strictEqual(earlyReturnSpy.mock.callCount(), 1);
        assert.strictEqual(result, null);
    });

    it('early-returns ctx.prev.result without a GetItem for an independent order with no unitCampaignId', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const campaign = { campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#scout-cat' };
        for (const unitCampaignId of [undefined, null, '', '   ']) {
            const ctx = {
                stash: {
                    catalogId: 'CATALOG#scout-cat',
                    order: { campaignId: 'CAMPAIGN#c1', unitCampaignId },
                },
                prev: { result: campaign },
            };

            const result = request(ctx);

            assert.strictEqual(result.operation, undefined);
            assert.deepStrictEqual(result, campaign);

            // Next step in updateOrder pipeline reads ctx.stash.catalogId directly.
            const fetchReq = fetchCatalogRequest(ctx);
            assert.deepStrictEqual(fetchReq.key, { catalogId: 'CATALOG#scout-cat' });
        }
        assert.strictEqual(earlyReturnSpy.mock.callCount(), 4);
    });

    it('early-returns null without a GetItem when skipped and ctx.prev is absent', (t) => {
        const earlyReturnSpy = t.mock.method(runtime, 'earlyReturn');
        const ctx = {
            stash: { order: { campaignId: 'CAMPAIGN#c1' } },
        };

        const result = request(ctx);

        assert.strictEqual(earlyReturnSpy.mock.callCount(), 1);
        assert.strictEqual(result, null);
    });

    it('reads the originating Unit Campaign metadata row strongly consistently', () => {
        const ctx = {
            stash: {
                catalogId: 'CATALOG#scout-new-cat',
                order: { campaignId: 'CAMPAIGN#c1', unitId: 'UNIT#u1', unitCampaignId: 'uc-1' },
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'GetItem');
        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.key, { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' });
    });

    it('reads the originating Unit Campaign even when the order carries no unitId', () => {
        const ctx = {
            stash: {
                catalogId: 'CATALOG#scout-new-cat',
                order: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-legacy-1' },
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.key, { pk: 'UNIT_CAMPAIGN#uc-legacy-1', sk: 'METADATA' });
    });

    it('does not double-prefix a unitCampaignId that already carries UNIT_CAMPAIGN#', () => {
        const ctx = {
            stash: { order: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'UNIT_CAMPAIGN#uc-1' } },
        };

        assert.deepStrictEqual(request(ctx).key, { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' });
    });
});

describe('get_unit_campaign_catalog_for_update_order_fn response', () => {
    it('returns null without touching catalogId when skipCatalog is true', () => {
        const ctx = {
            stash: { skipCatalog: true, catalogId: 'CATALOG#scout-cat' },
            result: null,
        };

        assert.strictEqual(response(ctx), null);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#scout-cat');
    });

    it('keeps the Scout Campaign catalogId for an independent order', () => {
        const ctx = {
            stash: { catalogId: 'CATALOG#scout-cat', order: { campaignId: 'CAMPAIGN#c1' } },
            result: null,
        };

        assert.strictEqual(response(ctx), null);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#scout-cat');
    });

    it('overrides the Scout Campaign catalogId with the originating Unit Campaign catalogId', () => {
        const unitCampaign = {
            pk: 'UNIT_CAMPAIGN#uc-1',
            sk: 'METADATA',
            unitCampaignId: 'uc-1',
            catalogId: 'CATALOG#originating-cat',
        };
        const ctx = {
            stash: { catalogId: 'CATALOG#scout-new-cat', order: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' } },
            result: unitCampaign,
        };

        const result = response(ctx);

        assert.deepStrictEqual(result, unitCampaign);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#originating-cat');
    });

    it('feeds fetch_catalog_for_update the originating catalog after a removal and catalog change', () => {
        // Sale happened under uc-1 (catalog CATALOG#originating-cat). The Scout left,
        // switched its own catalog to CATALOG#scout-new-cat, and an edit now arrives.
        const ctx = {
            stash: { catalogId: 'CATALOG#scout-new-cat', order: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' } },
        };
        const unitCampaign = { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA', catalogId: 'CATALOG#originating-cat' };

        const originating = response({ ...ctx, result: unitCampaign });
        assert.deepStrictEqual(originating, unitCampaign);

        const fetchReq = fetchCatalogRequest(ctx);
        assert.deepStrictEqual(fetchReq.key, { catalogId: 'CATALOG#originating-cat' });
        assert.strictEqual(fetchReq.consistentRead, true);

        const catalog = { catalogId: 'CATALOG#originating-cat', products: [{ productId: 'PROD#orig', price: 12 }] };
        assert.deepStrictEqual(fetchCatalogResponse({ ...ctx, result: catalog }), catalog);
        assert.deepStrictEqual(ctx.stash.catalog, catalog);
    });

    it('throws NOT_FOUND when the originating Unit Campaign row is missing', () => {
        const ctx = {
            stash: { catalogId: 'CATALOG#scout-new-cat', order: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-gone' } },
            result: null,
        };

        assert.throws(() => response(ctx), /NOT_FOUND: Originating Unit Campaign not found: UNIT_CAMPAIGN#uc-gone/);
    });

    it('throws INVALID_INPUT when the originating Unit Campaign has no catalogId', () => {
        const ctx = {
            stash: { order: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' } },
            result: { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' },
        };

        assert.throws(() => response(ctx), /INVALID_INPUT: Originating Unit Campaign does not have a catalog assigned/);
    });

    it('propagates ctx.error', () => {
        const ctx = {
            stash: { order: { campaignId: 'CAMPAIGN#c1', unitCampaignId: 'uc-1' } },
            error: { message: 'DynamoDB failure', type: 'INTERNAL_ERROR' },
        };

        assert.throws(() => response(ctx), /INTERNAL_ERROR: DynamoDB failure/);
    });
});
