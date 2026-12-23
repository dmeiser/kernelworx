import { describe, it } from 'node:test';
import assert from 'node:assert';
import { stashCampaignForOrder } from './order_campaign.js';

describe('stashCampaignForOrder', () => {
    it('defaults missing or null isActive to true, normalizes catalogId, and stashes campaign', () => {
        for (const isActive of [undefined, null]) {
            const ctx = { stash: {} };
            const campaign = { campaignId: 'CAMPAIGN#c1', catalogId: 'cat-123' };
            if (isActive !== undefined) {
                campaign.isActive = isActive;
            }
            const result = stashCampaignForOrder(ctx, campaign);
            assert.strictEqual(result, campaign);
            assert.strictEqual(campaign.isActive, true);
            assert.strictEqual(ctx.stash.campaign, campaign);
            assert.strictEqual(ctx.stash.catalogId, 'CATALOG#cat-123');
            assert.strictEqual(ctx.stash.campaignId, undefined);
        }
    });

    it('preserves explicit isActive false and already-prefixed catalogId', () => {
        const ctx = { stash: {} };
        const campaign = { campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#cat-456', isActive: false };
        const result = stashCampaignForOrder(ctx, campaign);
        assert.strictEqual(result.isActive, false);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#cat-456');
    });

    it('rejects campaigns without a catalogId before stashing', () => {
        const ctx = { stash: {} };
        assert.throws(
            () => stashCampaignForOrder(ctx, { campaignId: 'CAMPAIGN#c1' }),
            /INVALID_INPUT: Campaign has no catalog assigned/
        );
        assert.strictEqual(ctx.stash.campaign, undefined);
        assert.strictEqual(ctx.stash.catalogId, undefined);
    });
});
