import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './get_campaign_strong_for_order_fn.js';

describe('get_campaign_strong_for_order_fn request', () => {
    it('gets the campaign by its base-table key, strongly, which only the locator could supply', () => {
        const result = request({ stash: { campaign: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' } } });
        assert.strictEqual(result.operation, 'GetItem');
        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.key, { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' });
    });

    it('refuses when the locator found nothing to address', () => {
        assert.throws(() => request({ stash: {} }), /NOT_FOUND: Campaign not found/);
        assert.throws(() => request({ stash: { campaign: { campaignId: 'CAMPAIGN#c1' } } }), /NOT_FOUND: Campaign not found/);
    });
});

describe('get_campaign_strong_for_order_fn response', () => {
    it('replaces the projection with the base-table item downstream steps trust', () => {
        const stash = { campaign: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#old', isActive: true } };
        const campaign = response({
            stash,
            result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'raw-catalog', isActive: false }
        });
        assert.strictEqual(stash.campaign.catalogId, 'raw-catalog');
        assert.strictEqual(stash.catalogId, 'CATALOG#raw-catalog');
        assert.strictEqual(stash.campaignId, 'CAMPAIGN#c1');
        assert.strictEqual(campaign.isActive, false);
    });

    it('treats a projection the base table no longer holds as a deleted campaign', () => {
        assert.throws(() => response({ stash: {}, result: null }), /NOT_FOUND: Campaign not found/);
    });

    it('rejects a campaign with deletionPending set (boolean or claim token) before stashing it', () => {
        for (const claim of [true, 'tok-123']) {
            const stash = {};
            assert.throws(
                () =>
                    response({
                        args: { input: { profileId: 'PROFILE#p1' } },
                        stash,
                        result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c', deletionPending: claim }
                    }),
                /CONFLICT: Campaign is being deleted/
            );
            assert.strictEqual(stash.campaign, undefined);
            assert.strictEqual(stash.campaignId, undefined);
        }
    });

    it('defaults a missing isActive to true and refuses a campaign with no catalog', () => {
        const stash = {};
        const campaign = response({ stash, result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c' } });
        assert.strictEqual(campaign.isActive, true);
        assert.throws(
            () => response({ stash: {}, result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' } }),
            /INVALID_INPUT: Campaign has no catalog assigned/
        );
    });

    it('accepts a matching profileId with or without the PROFILE# prefix', () => {
        const stash = { profileId: 'p1' };
        const campaign = response({
            args: { input: { profileId: 'p1', fulfillmentMode: 'CONSUME_SCOUT_CUSTODY' } },
            stash,
            result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c' }
        });
        assert.strictEqual(campaign.profileId, 'PROFILE#p1');
        assert.strictEqual(stash.campaignId, 'CAMPAIGN#c1');
    });

    it('rejects a custody sale whose input.profileId does not match the strongly read campaign', () => {
        // SEC-2: must fail here, before get_membership_guard_for_order or
        // validate_payment_method_appsync can read the unrelated profile's
        // custody rows or probe its owner's payment methods.
        const stash = { profileId: 'PROFILE#unrelated', profileOwner: 'ACCOUNT#unrelated-owner' };
        assert.throws(
            () => response({
                args: {
                    input: {
                        profileId: 'unrelated',
                        campaignId: 'c1',
                        fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
                        paymentMethod: 'Venmo'
                    }
                },
                stash,
                result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c' }
            }),
            /FORBIDDEN: Campaign does not belong to the specified profile/
        );
        assert.strictEqual(stash.campaignId, undefined);
    });

    it('rejects a mismatched stash.profileId when input.profileId is absent', () => {
        const stash = { profileId: 'PROFILE#unrelated' };
        assert.throws(
            () => response({
                stash,
                result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c' }
            }),
            /FORBIDDEN: Campaign does not belong to the specified profile/
        );
    });

    it('rejects a campaign missing profileId when a requested profileId is present', () => {
        const stash = { profileId: 'PROFILE#p1' };
        assert.throws(
            () => response({
                stash,
                result: { campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c' }
            }),
            /INVALID_INPUT: Campaign profile association missing/
        );
    });

    it('checks profile ownership before catalog assignment so a mismatch leaks nothing', () => {
        assert.throws(
            () => response({
                args: { input: { profileId: 'PROFILE#unrelated' } },
                stash: {},
                result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' }
            }),
            /FORBIDDEN: Campaign does not belong to the specified profile/
        );
    });
});

describe('get_campaign_strong_for_order_fn: normalized denial when profileWriteAuthorized is false (SEC-10)', () => {
    const NORMALIZED_DENIAL =
        'FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit';

    function capturedError(fn) {
        try {
            fn();
        } catch (err) {
            return err.message;
        }
        return null;
    }

    it('returns the exact same FORBIDDEN error across request/response refusal states', () => {
        const cases = [
            ['request missing locator', () => request({ stash: { profileWriteAuthorized: false } })],
            [
                'missing base-table item',
                () => response({ args: { input: { profileId: 'PROFILE#p1' } }, stash: { profileWriteAuthorized: false }, result: null }),
            ],
            [
                'missing campaign.profileId',
                () =>
                    response({
                        args: { input: { profileId: 'PROFILE#p1' } },
                        stash: { profileWriteAuthorized: false },
                        result: { campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c' },
                    }),
            ],
            [
                'mismatched campaign.profileId',
                () =>
                    response({
                        args: { input: { profileId: 'PROFILE#unrelated' } },
                        stash: { profileWriteAuthorized: false },
                        result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c' },
                    }),
            ],
            [
                'deletionPending campaign',
                () =>
                    response({
                        args: { input: { profileId: 'PROFILE#p1' } },
                        stash: { profileWriteAuthorized: false },
                        result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c', deletionPending: true },
                    }),
            ],
            [
                'missing catalogId',
                () =>
                    response({
                        args: { input: { profileId: 'PROFILE#p1' } },
                        stash: { profileWriteAuthorized: false },
                        result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1' },
                    }),
            ],
        ];

        for (const [label, fn] of cases) {
            assert.strictEqual(capturedError(fn), NORMALIZED_DENIAL, label);
        }
    });

    it('still allows a matching active campaign with a catalog through for Unit Admin authorization', () => {
        const stash = { profileWriteAuthorized: false, profileId: 'PROFILE#p1' };
        const campaign = response({
            args: { input: { profileId: 'PROFILE#p1' } },
            stash,
            result: { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', catalogId: 'CATALOG#c', unitId: 'u-1' },
        });
        assert.strictEqual(campaign.campaignId, 'CAMPAIGN#c1');
        assert.strictEqual(stash.catalogId, 'CATALOG#c');
        assert.strictEqual(stash.campaignId, 'CAMPAIGN#c1');
    });
});
