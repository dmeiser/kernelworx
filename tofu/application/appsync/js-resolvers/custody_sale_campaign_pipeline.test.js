import { describe, it } from 'node:test';
import assert from 'node:assert';
import * as step4 from './get_campaign_for_order_fn.js';
import * as step5 from './get_campaign_strong_for_order_fn.js';
import * as step6 from './get_membership_guard_for_order_fn.js';

const ACCOUNT = '11111111-1111-4111-8111-111111111111';
const UNIT_CAMPAIGNS_TABLE = '${unit_campaigns_table_name}';
const UNITS_TABLE = '${units_table_name}';
const NORMALIZED_DENIAL =
    'FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit';

function runSteps4to6(input, fixtures, options) {
    const opts = options || {};
    const identity = opts.identity === undefined ? { sub: ACCOUNT, claims: { sub: ACCOUNT } } : opts.identity;
    const ctx = {
        args: { input },
        identity,
        stash: {
            profileId: input.profileId,
            profileWriteAuthorized: opts.profileWriteAuthorized === true,
        },
    };

    step4.request(ctx);
    step4.response({ ...ctx, result: { items: fixtures.gsiItems || [] } });

    step5.request(ctx);
    step5.response({ ...ctx, result: fixtures.strongCampaign === undefined ? null : fixtures.strongCampaign });

    const step6Req = step6.request(ctx);
    return step6.response({
        ...ctx,
        result: { data: fixtures.batchDataFor ? fixtures.batchDataFor(step6Req) : {} },
    });
}

function captureError(fn) {
    try {
        fn();
    } catch (err) {
        return err;
    }
    return null;
}

function products(count) {
    const items = [];
    for (let i = 0; i < count; i++) {
        items.push({ productId: 'PROD#' + i, quantity: 1 });
    }
    return items;
}

const EXISTING_CAMPAIGN = {
    campaignId: 'CAMPAIGN#c-existing',
    profileId: 'PROFILE#p-target',
    catalogId: 'CATALOG#cat-1',
    unitId: 'pack-3149',
    unitCampaignId: 'uc-pack-3149-fall-2026',
};

const GUARD_ROW = {
    pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c-existing',
    sk: 'MEMBERSHIP_GUARD',
    activeUnitCampaignId: 'uc-pack-3149-fall-2026',
    unitId: 'pack-3149',
};

describe('createOrder custody-sale pipeline steps 4-6 (SEC-10)', () => {
    it('returns the exact same INVALID_INPUT error for omitted idempotencyKey against existing and non-existent campaigns', () => {
        const input = {
            profileId: 'PROFILE#p-target',
            campaignId: 'CAMPAIGN#c-probe',
            fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
            lineItems: [],
        };

        const missingErr = captureError(() => runSteps4to6(input, { gsiItems: [] }));
        const existingErr = captureError(() =>
            runSteps4to6(input, {
                gsiItems: [EXISTING_CAMPAIGN],
                strongCampaign: EXISTING_CAMPAIGN,
                batchDataFor: () => ({ [UNIT_CAMPAIGNS_TABLE]: [GUARD_ROW] }),
            })
        );

        assert.ok(missingErr && existingErr);
        assert.match(missingErr.message, /^INVALID_INPUT: A request key is required when consuming stock with the Scout/);
        assert.strictEqual(existingErr.message, missingErr.message);
    });

    it('returns the exact same UNAUTHORIZED error when claims.sub is missing for existing and non-existent campaigns', () => {
        const input = {
            profileId: 'PROFILE#p-target',
            campaignId: 'CAMPAIGN#c-probe',
            fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
            idempotencyKey: 'probe-1',
            lineItems: [],
        };

        const missingErr = captureError(() => runSteps4to6(input, { gsiItems: [] }, { identity: { sub: ACCOUNT } }));
        const existingErr = captureError(() =>
            runSteps4to6(input, { gsiItems: [EXISTING_CAMPAIGN], strongCampaign: EXISTING_CAMPAIGN }, { identity: { sub: ACCOUNT } })
        );

        assert.ok(missingErr && existingErr);
        assert.match(missingErr.message, /^UNAUTHORIZED: A signed-in account is required to place a custody sale/);
        assert.strictEqual(existingErr.message, missingErr.message);
    });

    it('returns the exact same FORBIDDEN error for unauthorized callers probing missing, mismatched, deleting, catalog-less, unlinked, and joined campaigns', () => {
        const input = {
            profileId: 'PROFILE#p-target',
            campaignId: 'CAMPAIGN#c-probe',
            fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
            idempotencyKey: 'probe-1',
            lineItems: [{ productId: 'PROD#1', quantity: 1 }],
        };

        const scenarios = [
            ['non-existent', { gsiItems: [] }],
            [
                'wrong profile',
                {
                    gsiItems: [{ ...EXISTING_CAMPAIGN, profileId: 'PROFILE#p-other' }],
                    strongCampaign: { ...EXISTING_CAMPAIGN, profileId: 'PROFILE#p-other' },
                },
            ],
            [
                'deletionPending',
                {
                    gsiItems: [EXISTING_CAMPAIGN],
                    strongCampaign: { ...EXISTING_CAMPAIGN, deletionPending: true },
                },
            ],
            [
                'missing catalogId',
                {
                    gsiItems: [{ ...EXISTING_CAMPAIGN, catalogId: null }],
                    strongCampaign: { ...EXISTING_CAMPAIGN, catalogId: null },
                },
            ],
            [
                'unlinked campaign',
                {
                    gsiItems: [{ campaignId: 'CAMPAIGN#c-existing', profileId: 'PROFILE#p-target', catalogId: 'CATALOG#cat-1' }],
                    strongCampaign: { campaignId: 'CAMPAIGN#c-existing', profileId: 'PROFILE#p-target', catalogId: 'CATALOG#cat-1' },
                    batchDataFor: () => ({}),
                },
            ],
            [
                'joined campaign without grant',
                {
                    gsiItems: [EXISTING_CAMPAIGN],
                    strongCampaign: EXISTING_CAMPAIGN,
                    batchDataFor: () => ({ [UNIT_CAMPAIGNS_TABLE]: [GUARD_ROW] }),
                },
            ],
        ];

        for (const [label, fixtures] of scenarios) {
            const err = captureError(() => runSteps4to6(input, fixtures));
            assert.ok(err, label + ' must fail');
            assert.strictEqual(err.message, NORMALIZED_DENIAL, label);
        }
    });

    it('does not leak campaign existence via OPERATION_TOO_LARGE when 98+ distinct products are sent', () => {
        const input = {
            profileId: 'PROFILE#p-target',
            campaignId: 'CAMPAIGN#c-probe',
            fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
            idempotencyKey: 'probe-100',
            lineItems: products(98),
        };

        const missingErr = captureError(() => runSteps4to6(input, { gsiItems: [] }));
        const existingErr = captureError(() =>
            runSteps4to6(input, {
                gsiItems: [EXISTING_CAMPAIGN],
                strongCampaign: EXISTING_CAMPAIGN,
                batchDataFor: (req) => {
                    assert.deepStrictEqual(Object.keys(req.tables), [UNIT_CAMPAIGNS_TABLE, UNITS_TABLE]);
                    return { [UNIT_CAMPAIGNS_TABLE]: [GUARD_ROW] };
                },
            })
        );

        assert.strictEqual(missingErr.message, NORMALIZED_DENIAL);
        assert.strictEqual(existingErr.message, NORMALIZED_DENIAL);

        const adminErr = captureError(() =>
            runSteps4to6(input, {
                gsiItems: [EXISTING_CAMPAIGN],
                strongCampaign: EXISTING_CAMPAIGN,
                batchDataFor: () => ({
                    [UNIT_CAMPAIGNS_TABLE]: [GUARD_ROW],
                    [UNITS_TABLE]: [{ pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT, role: 'UNIT_ADMIN' }],
                }),
            })
        );
        assert.ok(adminErr);
        assert.match(adminErr.message, /^CONFLICT: /);
        assert.strictEqual(adminErr.errorInfo.details.subcode, 'OPERATION_TOO_LARGE');
        assert.strictEqual(adminErr.errorInfo.details.plannedActions, 101);
    });

    it('still admits a legitimate Unit Admin across steps 4-6', () => {
        const input = {
            profileId: 'PROFILE#p-target',
            campaignId: 'CAMPAIGN#c-existing',
            fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
            idempotencyKey: 'admin-sale-1',
            lineItems: [{ productId: 'PROD#1', quantity: 1 }],
        };

        const unitCampaignId = runSteps4to6(input, {
            gsiItems: [EXISTING_CAMPAIGN],
            strongCampaign: EXISTING_CAMPAIGN,
            batchDataFor: () => ({
                [UNIT_CAMPAIGNS_TABLE]: [GUARD_ROW],
                [UNITS_TABLE]: [{ pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT, role: 'UNIT_ADMIN' }],
            }),
        });

        assert.strictEqual(unitCampaignId, 'uc-pack-3149-fall-2026');
    });
});
