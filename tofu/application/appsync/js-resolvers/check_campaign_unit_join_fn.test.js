import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './check_campaign_unit_join_fn.js';

const CAMPAIGN = {
    profileId: 'PROFILE#p1',
    campaignId: 'CAMPAIGN#camp-1',
    catalogId: 'CATALOG#cat-1',
};

function changedCtx(catalogId) {
    return {
        args: { input: { catalogId: catalogId } },
        stash: { campaign: CAMPAIGN },
    };
}

describe('check_campaign_unit_join_fn request', () => {
    it('is a NOOP GetItem when catalogId is absent from the input', () => {
        const result = request({ args: { input: {} }, stash: { campaign: CAMPAIGN } });
        assert.strictEqual(result.operation, 'GetItem');
        assert.strictEqual(result.key.pk, 'NOOP');
        assert.strictEqual(result.key.sk, 'NOOP');
        assert.strictEqual(result.consistentRead, undefined);
    });

    it('is a NOOP GetItem when catalogId is null', () => {
        const result = request({ args: { input: { catalogId: null } }, stash: { campaign: CAMPAIGN } });
        assert.strictEqual(result.key.pk, 'NOOP');
    });

    it('is a NOOP when the catalog is unchanged (raw input, stored prefix)', () => {
        const result = request(changedCtx('cat-1'));
        assert.strictEqual(result.key.pk, 'NOOP');
    });

    it('is a NOOP when the catalog is unchanged (prefixed on both sides)', () => {
        const result = request(changedCtx('CATALOG#cat-1'));
        assert.strictEqual(result.key.pk, 'NOOP');
    });

    it('reads the join guard with a consistent read when the catalog changes', () => {
        const result = request(changedCtx('cat-2'));
        assert.strictEqual(result.operation, 'GetItem');
        assert.strictEqual(result.key.pk, 'CAMPAIGN_JOIN#CAMPAIGN#camp-1');
        assert.strictEqual(result.key.sk, 'GUARD');
        assert.strictEqual(result.consistentRead, true);
    });

    it('normalizes a stored campaign id without double prefixing', () => {
        const result = request({
            args: { input: { catalogId: 'cat-2' } },
            stash: { campaign: { campaignId: 'CAMPAIGN#camp-9', catalogId: 'CATALOG#cat-1' } },
        });
        assert.strictEqual(result.key.pk, 'CAMPAIGN_JOIN#CAMPAIGN#camp-9');
    });

    it('falls back to the bare prefix when the stash carries no campaign', () => {
        const result = request({ args: { input: { catalogId: 'cat-2' } } });
        assert.strictEqual(result.key.pk, 'CAMPAIGN_JOIN#CAMPAIGN#');
    });
});

describe('check_campaign_unit_join_fn response', () => {
    it('returns null for an absent catalogId without inspecting the result', () => {
        const result = response({ args: { input: {} }, result: { activeUnitCampaignId: 'UC#u1#row-1' } });
        assert.strictEqual(result, null);
    });

    it('returns null for a null catalogId', () => {
        const result = response({ args: { input: { catalogId: null } }, result: { activeUnitCampaignId: 'UC#u1#row-1' } });
        assert.strictEqual(result, null);
    });

    it('returns null for an unchanged catalog even when the guard row is present', () => {
        const result = response({
            args: { input: { catalogId: 'cat-1' } },
            stash: { campaign: CAMPAIGN },
            result: { activeUnitCampaignId: 'UC#u1#row-1' },
        });
        assert.strictEqual(result, null);
    });

    it('passes when the campaign has no guard row (never joined)', () => {
        const result = response({ ...changedCtx('cat-2'), result: null });
        assert.strictEqual(result, null);
    });

    it('passes when the guard read result is undefined (never joined)', () => {
        const ctx = changedCtx('cat-2');
        const result = response(ctx);
        assert.strictEqual(result, null);
    });

    it('refuses the catalog change with CONFLICT while a membership is active', () => {
        assert.throws(
            () => response({ ...changedCtx('cat-2'), result: { activeUnitCampaignId: 'UC#u1#row-1' } }),
            /CONFLICT: Cannot change catalog after this campaign has joined a Unit Campaign\./
        );
    });

    it('refuses the catalog change when the membership was removed (the guard row persists)', () => {
        // removeUnitCampaignMembership releases the guard by setting
        // activeUnitCampaignId = '' rather than deleting the row: the
        // historical unit-stamped orders must stay consistent with the
        // catalog the membership bound the campaign to, so the row's
        // presence alone blocks the edit.
        assert.throws(
            () => response({ ...changedCtx('cat-2'), result: { activeUnitCampaignId: '' } }),
            /CONFLICT: Cannot change catalog after this campaign has joined a Unit Campaign\./
        );
    });

    it('refuses the catalog change when activeUnitCampaignId is whitespace only', () => {
        assert.throws(
            () => response({ ...changedCtx('cat-2'), result: { activeUnitCampaignId: '   ' } }),
            /CONFLICT: Cannot change catalog after this campaign has joined a Unit Campaign\./
        );
    });

    it('refuses the catalog change for a guard row without a usable activeUnitCampaignId', () => {
        // Non-string, missing, or an empty row: any guard row is the
        // "has joined" signal - the attribute value never re-opens the edit.
        assert.throws(
            () => response({ ...changedCtx('cat-2'), result: { activeUnitCampaignId: 42 } }),
            /CONFLICT: Cannot change catalog after this campaign has joined a Unit Campaign\./
        );
        assert.throws(
            () => response({ ...changedCtx('cat-2'), result: {} }),
            /CONFLICT: Cannot change catalog after this campaign has joined a Unit Campaign\./
        );
    });

    it('fails closed: INTERNAL_ERROR when the guard read failed', () => {
        assert.throws(
            () => response({ ...changedCtx('cat-2'), error: { message: 'DynamoDB failure', type: 'INTERNAL_ERROR' } }),
            /INTERNAL_ERROR: Failed to verify unit campaign membership/
        );
    });
});
