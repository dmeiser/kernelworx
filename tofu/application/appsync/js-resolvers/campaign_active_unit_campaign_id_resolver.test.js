import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './campaign_active_unit_campaign_id_resolver.js';

describe('campaign_active_unit_campaign_id_resolver request', () => {
    it('strongly reads the authoritative MEMBERSHIP_GUARD for a prefixed campaignId', () => {
        const result = request({ source: { campaignId: 'CAMPAIGN#c1' } });
        assert.deepStrictEqual(result, {
            operation: 'GetItem',
            key: {
                pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1',
                sk: 'MEMBERSHIP_GUARD'
            },
            consistentRead: true
        });
    });

    it('normalizes an unprefixed campaignId', () => {
        const result = request({ source: { campaignId: 'c1' } });
        assert.strictEqual(result.key.pk, 'SCOUT_CAMPAIGN#CAMPAIGN#c1');
        assert.strictEqual(result.consistentRead, true);
    });

    it('returns null early when campaignId is missing', () => {
        assert.strictEqual(request({ source: {} }), null);
        assert.strictEqual(request({ source: { campaignId: null } }), null);
        assert.strictEqual(request({}), null);
    });
});

describe('campaign_active_unit_campaign_id_resolver response', () => {
    it('returns activeUnitCampaignId when the campaign is actively joined', () => {
        const result = response({
            result: {
                pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1',
                sk: 'MEMBERSHIP_GUARD',
                activeUnitCampaignId: 'uc-pack-101-fall-2026'
            },
            error: null
        });
        assert.strictEqual(result, 'uc-pack-101-fall-2026');
    });

    it('returns null when the guard row has no activeUnitCampaignId (after roster removal)', () => {
        assert.strictEqual(
            response({
                result: {
                    pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1',
                    sk: 'MEMBERSHIP_GUARD',
                    membershipVersion: 2
                },
                error: null
            }),
            null
        );
        assert.strictEqual(
            response({
                result: {
                    pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1',
                    sk: 'MEMBERSHIP_GUARD',
                    activeUnitCampaignId: null
                },
                error: null
            }),
            null
        );
    });

    it('returns null when no guard row exists (independent campaign)', () => {
        assert.strictEqual(response({ result: null, error: null }), null);
    });

    it('propagates a DynamoDB read error', () => {
        assert.throws(
            () =>
                response({
                    result: null,
                    error: { message: 'DynamoDB timeout', type: 'INTERNAL_ERROR' }
                }),
            /INTERNAL_ERROR: DynamoDB timeout/
        );
    });
});
