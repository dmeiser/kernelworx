import { describe, it } from 'node:test';
import assert from 'node:assert';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const RESOLVERS_DIR = new URL('.', import.meta.url).pathname;

function readResolver(relPath) {
    return readFileSync(join(RESOLVERS_DIR, relPath), 'utf8');
}

describe('shared AppSync JS resolver helpers (DRY-21)', () => {
    it('shares membershipGuardKey from lib/order_origin.js across guard callers', () => {
        const orderOrigin = readResolver('lib/order_origin.js');
        assert.match(orderOrigin, /export function membershipGuardKey\(/);
        assert.strictEqual(
            (orderOrigin.match(/SCOUT_CAMPAIGN#/g) || []).length,
            1,
            'SCOUT_CAMPAIGN# key construction should exist once in lib/order_origin.js'
        );

        for (const file of [
            'get_membership_guard_for_order_fn.js',
            'check_joined_campaign_catalog_fn.js',
            'update_campaign_fn.js'
        ]) {
            const src = readResolver(file);
            assert.match(src, /import\s+\{[^}]*\bmembershipGuardKey\b[^}]*\}\s+from\s+'\.\/lib\/order_origin\.js'/);
            assert.doesNotMatch(src, /SCOUT_CAMPAIGN#/);
            assert.doesNotMatch(src, /MEMBERSHIP_GUARD/);
        }
    });

    it('shares validateOrderDate from lib/validation.js across order writers', () => {
        const validation = readResolver('lib/validation.js');
        assert.match(validation, /export function validateOrderDate\(/);

        for (const file of ['create_order_fn.js', 'update_order_fn.js']) {
            const src = readResolver(file);
            assert.match(src, /import\s+\{[^}]*\bvalidateOrderDate\b[^}]*\}\s+from\s+'\.\/lib\/validation\.js'/);
            assert.doesNotMatch(src, /function validateOrderDate\(/);
            assert.doesNotMatch(src, /Order date is required/);
        }
    });

    it('shares stashCampaignForOrder from lib/order_campaign.js across order campaign fetchers', () => {
        const orderCampaign = readResolver('lib/order_campaign.js');
        assert.match(orderCampaign, /export function stashCampaignForOrder\(/);

        for (const file of ['get_campaign_for_order_fn.js', 'get_campaign_strong_for_order_fn.js']) {
            const src = readResolver(file);
            assert.match(src, /import\s+\{[^}]*\bstashCampaignForOrder\b[^}]*\}\s+from\s+'\.\/lib\/order_campaign\.js'/);
            assert.doesNotMatch(src, /Campaign has no catalog assigned/);
            assert.doesNotMatch(src, /campaign\.isActive == null/);
        }
    });
});
