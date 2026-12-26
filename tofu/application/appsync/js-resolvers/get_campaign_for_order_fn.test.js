import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './get_campaign_for_order_fn.js';

describe('get_campaign_for_order_fn request', () => {
    it('queries campaignId-index GSI with campaignId from input and limit 1', () => {
        const ctx = {
            args: {
                input: { campaignId: 'CAMPAIGN#c1' },
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'Query');
        assert.strictEqual(result.index, 'campaignId-index');
        assert.strictEqual(result.limit, 1);
        assert.strictEqual(result.query.expression, 'campaignId = :campaignId');
        assert.strictEqual(result.query.expressionValues[':campaignId'], 'CAMPAIGN#c1');
    });

    it('normalizes an unprefixed campaignId to the DB form', () => {
        const result = request({ args: { input: { campaignId: 'c1' } } });

        assert.strictEqual(result.index, 'campaignId-index');
        assert.strictEqual(result.query.expressionValues[':campaignId'], 'CAMPAIGN#c1');
    });
});

describe('get_campaign_for_order_fn response', () => {
    it('throws NOT_FOUND when items is empty or missing', () => {
        assert.throws(
            () => response({ result: { items: [] }, stash: {} }),
            /NOT_FOUND: Campaign not found/
        );

        assert.throws(
            () => response({ result: {}, stash: {} }),
            /NOT_FOUND: Campaign not found/
        );
    });

    it('throws INVALID_INPUT when campaign has no catalogId', () => {
        const ctx = {
            stash: {},
            result: {
                items: [{ campaignId: 'CAMPAIGN#c1', campaignName: 'Fall Popcorn' }],
            },
        };

        assert.throws(
            () => response(ctx),
            /INVALID_INPUT: Campaign has no catalog assigned/
        );
    });

    it('defaults null or undefined isActive to true and normalizes raw catalogId', () => {
        const ctx = {
            stash: {},
            result: {
                items: [
                    {
                        campaignId: 'CAMPAIGN#c1',
                        catalogId: 'cat-123',
                        isActive: null,
                    },
                ],
            },
        };

        const result = response(ctx);

        assert.strictEqual(result.isActive, true);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#cat-123');
        assert.deepStrictEqual(ctx.stash.campaign, result);
    });

    it('preserves catalogId that already carries CATALOG# prefix', () => {
        const ctx = {
            stash: {},
            result: {
                items: [
                    {
                        campaignId: 'CAMPAIGN#c1',
                        catalogId: 'CATALOG#cat-456',
                        isActive: true,
                    },
                ],
            },
        };

        const result = response(ctx);

        assert.strictEqual(result.isActive, true);
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#cat-456');
    });

    it('preserves explicit isActive false on campaign', () => {
        const ctx = {
            stash: {},
            result: {
                items: [
                    {
                        campaignId: 'CAMPAIGN#c1',
                        catalogId: 'CATALOG#cat-456',
                        isActive: false,
                    },
                ],
            },
        };

        const result = response(ctx);

        assert.strictEqual(result.isActive, false);
    });

    it('throws propagated error when ctx.error is present', () => {
        const ctx = {
            stash: {},
            error: { message: 'Query failed', type: 'INTERNAL_ERROR' },
        };

        assert.throws(
            () => response(ctx),
            /INTERNAL_ERROR: Query failed/
        );
    });
});

describe('get_campaign_for_order_fn response: normalized denial when profileWriteAuthorized is false (SEC-10)', () => {
    const NORMALIZED_DENIAL =
        'FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit';

    function capturedError(ctx) {
        try {
            response(ctx);
        } catch (err) {
            return err.message;
        }
        return null;
    }

    it('returns the exact same FORBIDDEN error for missing, profile-mismatched, incomplete, and catalog-less campaigns', () => {
        const baseArgs = { input: { profileId: 'PROFILE#p-target', campaignId: 'CAMPAIGN#c-probe' } };
        const cases = [
            ['empty items', { args: baseArgs, stash: { profileWriteAuthorized: false }, result: { items: [] } }],
            ['missing result items', { args: baseArgs, stash: { profileWriteAuthorized: false }, result: {} }],
            [
                'missing campaignId',
                {
                    args: baseArgs,
                    stash: { profileWriteAuthorized: false },
                    result: { items: [{ profileId: 'PROFILE#p-target', catalogId: 'CATALOG#cat-1' }] },
                },
            ],
            [
                'missing profileId',
                {
                    args: baseArgs,
                    stash: { profileWriteAuthorized: false },
                    result: { items: [{ campaignId: 'CAMPAIGN#c-probe', catalogId: 'CATALOG#cat-1' }] },
                },
            ],
            [
                'different profileId',
                {
                    args: baseArgs,
                    stash: { profileWriteAuthorized: false },
                    result: {
                        items: [{ campaignId: 'CAMPAIGN#c-probe', profileId: 'PROFILE#p-other', catalogId: 'CATALOG#cat-1' }],
                    },
                },
            ],
            [
                'missing catalogId',
                {
                    args: baseArgs,
                    stash: { profileWriteAuthorized: false },
                    result: { items: [{ campaignId: 'CAMPAIGN#c-probe', profileId: 'PROFILE#p-target' }] },
                },
            ],
        ];

        for (const [label, ctx] of cases) {
            assert.strictEqual(capturedError(ctx), NORMALIZED_DENIAL, label);
        }
    });

    it('allows a matching campaign with a catalog to continue to the Unit Admin check', () => {
        const ctx = {
            args: { input: { profileId: 'p-target', campaignId: 'c1' } },
            stash: { profileWriteAuthorized: false },
            result: {
                items: [{ campaignId: 'CAMPAIGN#c1', profileId: 'PROFILE#p-target', catalogId: 'cat-1', unitId: 'u-1' }],
            },
        };

        const result = response(ctx);

        assert.strictEqual(result.campaignId, 'CAMPAIGN#c1');
        assert.strictEqual(ctx.stash.catalogId, 'CATALOG#cat-1');
    });

    it('keeps specific NOT_FOUND and INVALID_INPUT errors when profileWriteAuthorized is true', () => {
        assert.throws(
            () => response({ stash: { profileWriteAuthorized: true }, result: { items: [] } }),
            /NOT_FOUND: Campaign not found/
        );
        assert.throws(
            () =>
                response({
                    stash: { profileWriteAuthorized: true },
                    result: { items: [{ campaignId: 'CAMPAIGN#c1', profileId: 'PROFILE#p1' }] },
                }),
            /INVALID_INPUT: Campaign has no catalog assigned/
        );
    });

    it('still propagates ctx.error instead of masking datasource failures as FORBIDDEN', () => {
        assert.throws(
            () =>
                response({
                    stash: { profileWriteAuthorized: false },
                    error: { message: 'Query failed', type: 'INTERNAL_ERROR' },
                }),
            /INTERNAL_ERROR: Query failed/
        );
    });
});
