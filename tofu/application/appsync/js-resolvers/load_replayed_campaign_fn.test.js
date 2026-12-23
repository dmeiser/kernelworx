import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { request, response } from './load_replayed_campaign_fn.js';

const committed = {
    profileId: 'PROFILE#p1',
    campaignId: 'CAMPAIGN#IDEM#p1#key-1',
    campaignName: 'Popcorn',
    campaignYear: 2026,
    catalogId: 'CATALOG#c1',
    unitType: 'Pack',
    unitNumber: 3149,
    city: 'Aurora',
    state: 'CO',
    isActive: false,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
};

const retryStash = () => ({
    campaignReplayed: true,
    createdCampaign: {
        profileId: 'PROFILE#p1',
        campaignId: 'CAMPAIGN#IDEM#p1#key-1',
        campaignName: 'Popcorn',
        campaignYear: 2026,
        catalogId: 'CATALOG#c1',
        unitType: 'Pack',
        unitNumber: 3149,
        city: 'Aurora',
        state: 'CO',
        isActive: true,
        createdAt: '2026-01-02T00:00:00Z',
        updatedAt: '2026-01-02T00:00:00Z',
    },
});

describe('load_replayed_campaign_fn', () => {
    it('passes through on a fresh create without a read', () => {
        const ctx = { stash: { campaignReplayed: false }, prev: { result: { campaignId: 'CAMPAIGN#new' } } };
        request(ctx);
        assert.strictEqual(ctx.stash.skipReplayLoad, true);
        assert.deepStrictEqual(response(ctx), { campaignId: 'CAMPAIGN#new' });
    });

    it('reads the persisted campaign consistently and replaces the retry stash', () => {
        const ctx = { stash: retryStash() };
        const op = request(ctx);
        assert.strictEqual(op.operation, 'GetItem');
        assert.strictEqual(op.consistentRead, true);
        assert.deepStrictEqual(op.key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#IDEM#p1#key-1' });
        ctx.result = committed;
        assert.deepStrictEqual(response(ctx), committed);
        assert.deepStrictEqual(ctx.stash.createdCampaign, committed);
    });

    it('rejects key reuse with different campaign content', () => {
        const ctx = { stash: retryStash() };
        request(ctx);
        ctx.result = { ...committed, campaignName: 'Different' };
        assert.throws(() => response(ctx), /INVALID_INPUT: idempotencyKey was already used with different campaign content/);
    });

    it('emits INTERNAL_ERROR when the replayed campaign cannot be loaded', () => {
        const ctx = { stash: retryStash() };
        request(ctx);
        ctx.result = null;
        assert.throws(
            () => response(ctx),
            /^Error: INTERNAL_ERROR: Idempotent create replay could not load the committed campaign$/
        );
    });
});
