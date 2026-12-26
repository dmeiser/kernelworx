import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './check_joined_campaign_catalog_fn.js';

const CAMPAIGN = {
    profileId: 'PROFILE#prof-1',
    campaignId: 'CAMPAIGN#camp-1',
    catalogId: 'CATALOG#cat-1'
};

describe('check_joined_campaign_catalog_fn request', () => {
    it('strongly reads the membership guard when catalogId changes', () => {
        const ctx = {
            stash: { campaign: CAMPAIGN },
            args: { input: { catalogId: 'cat-2' } }
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'GetItem');
        assert.deepStrictEqual(result.key, {
            pk: 'SCOUT_CAMPAIGN#CAMPAIGN#camp-1',
            sk: 'MEMBERSHIP_GUARD'
        });
        assert.strictEqual(result.consistentRead, true);
    });

    it('prefixes an unprefixed stored catalogId before comparing', () => {
        const ctx = {
            stash: { campaign: { ...CAMPAIGN, catalogId: 'cat-1' } },
            args: { input: { catalogId: 'CATALOG#cat-2' } }
        };

        const result = request(ctx);
        assert.strictEqual(result.key.pk, 'SCOUT_CAMPAIGN#CAMPAIGN#camp-1');
    });

    it('skips the guard read when catalogId is omitted', () => {
        const ctx = {
            stash: { campaign: CAMPAIGN },
            args: { input: { campaignName: 'Spring' } }
        };

        const result = request(ctx);
        assert.deepStrictEqual(result.key, { pk: 'NOOP', sk: 'NOOP' });
    });

    it('skips the guard read when catalogId is an explicit null', () => {
        const ctx = {
            stash: { campaign: CAMPAIGN },
            args: { input: { catalogId: null } }
        };

        const result = request(ctx);
        assert.deepStrictEqual(result.key, { pk: 'NOOP', sk: 'NOOP' });
    });

    it('skips the guard read when the requested catalog matches the stored one', () => {
        const ctx = {
            stash: { campaign: CAMPAIGN },
            args: { input: { catalogId: 'cat-1' } }
        };

        const result = request(ctx);
        assert.deepStrictEqual(result.key, { pk: 'NOOP', sk: 'NOOP' });
    });
});

describe('check_joined_campaign_catalog_fn response', () => {
    it('refuses to change the catalog of a currently joined campaign', () => {
        const ctx = {
            stash: { campaign: CAMPAIGN },
            args: { input: { catalogId: 'CATALOG#cat-2' } },
            result: {
                pk: 'SCOUT_CAMPAIGN#CAMPAIGN#camp-1',
                sk: 'MEMBERSHIP_GUARD',
                activeUnitCampaignId: 'uc-pack-3149-fall-2026',
                unitId: 'unit-pack-3149'
            },
            error: null
        };

        assert.throws(
            () => response(ctx),
            /INVALID_INPUT: A joined Scout Campaign cannot change its catalog/
        );
    });

    it('allows the change after the campaign has left the roster (activeUnitCampaignId cleared)', () => {
        const ctx = {
            stash: { campaign: CAMPAIGN },
            args: { input: { catalogId: 'CATALOG#cat-2' } },
            result: {
                pk: 'SCOUT_CAMPAIGN#CAMPAIGN#camp-1',
                sk: 'MEMBERSHIP_GUARD',
                membershipVersion: 2
            },
            error: null
        };

        const guard = response(ctx);
        assert.strictEqual(guard.membershipVersion, 2);
    });

    it('allows the change for an independent campaign with no guard row', () => {
        const ctx = {
            stash: { campaign: CAMPAIGN },
            args: { input: { catalogId: 'CATALOG#cat-2' } },
            result: null,
            error: null
        };

        assert.strictEqual(response(ctx), null);
    });

    it('ignores a retained unitCampaignId link on an independent campaign', () => {
        const ctx = {
            stash: { campaign: { ...CAMPAIGN, unitCampaignId: 'uc-pack-3149-fall-2026' } },
            args: { input: { catalogId: 'CATALOG#cat-2' } },
            result: null,
            error: null
        };

        assert.strictEqual(response(ctx), null);
    });

    it('propagates a DynamoDB read error', () => {
        const ctx = {
            stash: { campaign: CAMPAIGN },
            args: { input: { catalogId: 'CATALOG#cat-2' } },
            result: null,
            error: { message: 'DynamoDB timeout', type: 'INTERNAL_ERROR' }
        };

        assert.throws(() => response(ctx), /INTERNAL_ERROR: DynamoDB timeout/);
    });
});
