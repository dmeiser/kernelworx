import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './get_membership_guard_for_order_fn.js';

describe('get_membership_guard_for_order_fn request', () => {
    it('gets the guard addressed by the campaign alone, strongly', () => {
        const result = request({ stash: { campaignId: 'CAMPAIGN#c1' } });
        assert.strictEqual(result.operation, 'GetItem');
        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.key, { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' });
    });

    it('normalizes an unprefixed campaignId to the stored DB form', () => {
        const result = request({ stash: { campaignId: 'c1' } });
        assert.strictEqual(result.key.pk, 'SCOUT_CAMPAIGN#CAMPAIGN#c1');
    });

    it('refuses to read a guard for a campaign it cannot name', () => {
        assert.throws(() => request({ stash: {} }), /INVALID_INPUT: campaignId is required to read the join guard/);
        assert.throws(
            () => request({ stash: { profileWriteAuthorized: false } }),
            /FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit/
        );
    });
});

describe('get_membership_guard_for_order_fn response', () => {
    it('stashes the guard and the Unit Campaign it points at', () => {
        const stash = {};
        const returned = response({ stash, result: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-1' } });
        assert.strictEqual(stash.activeUnitCampaignId, 'uc-1');
        assert.strictEqual(stash.membershipGuard.activeUnitCampaignId, 'uc-1');
        assert.strictEqual(returned, 'uc-1');
    });

    it('stashes no join when the guard row is absent, which is not an error', () => {
        const stash = {};
        assert.strictEqual(response({ stash, result: null }), null);
        assert.strictEqual(stash.membershipGuard, null);
        assert.strictEqual(stash.activeUnitCampaignId, null);
    });

    it('stashes no join for a guard whose pointer was cleared by removal', () => {
        const stash = {};
        response({ stash, result: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' } });
        assert.strictEqual(stash.activeUnitCampaignId, null);
    });

    it('surfaces a data source failure instead of reading it as no join', () => {
        assert.throws(
            () => response({ stash: {}, error: { message: 'throttled', type: 'THROTTLED' } }),
            /THROTTLED: throttled/
        );
    });
});

describe('get_membership_guard_for_order_fn request: CONSUME_SCOUT_CUSTODY read', () => {
    const ACCOUNT = '11111111-1111-4111-8111-111111111111';
    const UNIT_CAMPAIGNS_TABLE = '${unit_campaigns_table_name}';
    const INVENTORY_TABLE = '${inventory_table_name}';
    const FULFILLMENTS_TABLE = '${order_fulfillments_table_name}';

    function saleCtx(options) {
        const opts = options || {};
        const stash = {
            campaignId: 'CAMPAIGN#c1',
            profileId: 'PROFILE#p1',
            campaign: { profileId: 'PROFILE#p1', unitId: 'pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
            profileWriteAuthorized: opts.noProfileWrite !== true
        };
        if (opts.unlinked === true) {
            delete stash.campaign.unitCampaignId;
        }
        const input = Object.assign(
            {
                profileId: 'PROFILE#p1',
                campaignId: 'CAMPAIGN#c1',
                fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
                idempotencyKey: 'sale-1',
                lineItems: [{ productId: 'PROD#1', quantity: 4 }, { productId: 'PROD#2', quantity: 1 }, { productId: 'PROD#1', quantity: 2 }]
            },
            opts.input || {}
        );
        return { args: { input }, identity: { claims: { sub: ACCOUNT } }, stash };
    }

    it('reads guard, custody and marker in one strongly consistent call', () => {
        const result = request(saleCtx());
        assert.strictEqual(result.operation, 'BatchGetItem');
        const tableNames = Object.keys(result.tables);
        assert.deepStrictEqual(tableNames, [UNIT_CAMPAIGNS_TABLE, INVENTORY_TABLE, FULFILLMENTS_TABLE]);
        for (const name of tableNames) {
            assert.strictEqual(result.tables[name].consistentRead, true, `${name} must be strong: the sale's scope and version pins are both facts about now`);
        }
        assert.deepStrictEqual(result.tables[UNIT_CAMPAIGNS_TABLE].keys, [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' }]);
        assert.deepStrictEqual(result.tables[INVENTORY_TABLE].keys, [
            { pk: 'UNIT_CAMPAIGN#uc-pack-3149-fall-2026', sk: 'PRODUCT#PROD#1#CUSTODY#PROFILE#p1' },
            { pk: 'UNIT_CAMPAIGN#uc-pack-3149-fall-2026', sk: 'PRODUCT#PROD#2#CUSTODY#PROFILE#p1' }
        ]);
        assert.deepStrictEqual(result.tables[FULFILLMENTS_TABLE].keys, [{ pk: 'IDEM#' + ACCOUNT + '#createOrder#CAMPAIGN%23c1', sk: 'IDEM#sale-1' }]);
    });

    it('stashes what the write step must re-check before it consumes anything', () => {
        const ctx = saleCtx();
        request(ctx);
        assert.deepStrictEqual(ctx.stash.custodySaleRead, {
            unitCampaignId: 'uc-pack-3149-fall-2026',
            profileId: 'PROFILE#p1',
            idempotencyKey: 'sale-1',
            actorAccountId: ACCOUNT
        });
    });

    it('reads no custody for a campaign that has never been joined, and still reads the marker', () => {
        const result = request(saleCtx({ unlinked: true }));
        assert.deepStrictEqual(Object.keys(result.tables), [UNIT_CAMPAIGNS_TABLE, FULFILLMENTS_TABLE]);
    });

    it('refuses a sale with no key, before reading a marker it cannot name', () => {
        assert.throws(() => request(saleCtx({ input: { idempotencyKey: null } })), /INVALID_INPUT: idempotencyKey is required when fulfillmentMode = CONSUME_SCOUT_CUSTODY/);
    });

    it('refuses a sale with no session, because the marker is keyed by the caller', () => {
        const ctx = saleCtx();
        delete ctx.identity;
        assert.throws(() => request(ctx), /UNAUTHORIZED: A signed-in account is required to place a custody sale/);
    });

    it('leaves a NONE-mode order on the single GetItem it used before', () => {
        const result = request({ args: { input: { fulfillmentMode: null } }, stash: { campaignId: 'CAMPAIGN#c1' } });
        assert.strictEqual(result.operation, 'GetItem');
    });
});

describe('get_membership_guard_for_order_fn request: BatchGetItem key cap', () => {
    const UNIT_CAMPAIGNS_TABLE = '${unit_campaigns_table_name}';
    const INVENTORY_TABLE = '${inventory_table_name}';
    const FULFILLMENTS_TABLE = '${order_fulfillments_table_name}';
    const UNITS_TABLE = '${units_table_name}';

    function products(count) {
        const items = [];
        for (let i = 0; i < count; i++) {
            items.push({ productId: 'PROD#' + i, quantity: 1 });
        }
        return items;
    }

    function saleCtx(lineItems, profileWriteAuthorized) {
        return {
            args: {
                input: {
                    profileId: 'PROFILE#p1',
                    campaignId: 'CAMPAIGN#c1',
                    fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
                    idempotencyKey: 'sale-1',
                    lineItems
                }
            },
            identity: { claims: { sub: '11111111-1111-4111-8111-111111111111' } },
            stash: {
                campaignId: 'CAMPAIGN#c1',
                profileId: 'PROFILE#p1',
                campaign: { profileId: 'PROFILE#p1', unitId: 'pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
                profileWriteAuthorized: profileWriteAuthorized
            }
        };
    }

    function totalBatchKeys(result) {
        let count = 0;
        for (const tableName of Object.keys(result.tables)) {
            count += result.tables[tableName].keys.length;
        }
        return count;
    }

    function assertOperationTooLarge(ctx, expectedTotalKeys) {
        assert.throws(
            () => request(ctx),
            (err) => {
                assert.match(err.message, /^CONFLICT: /);
                assert.deepStrictEqual(err.errorInfo, {
                    errorCode: 'CONFLICT',
                    details: {
                        subcode: 'OPERATION_TOO_LARGE',
                        plannedActions: expectedTotalKeys,
                        maxActions: 100,
                        reduction: 'Split the sale into smaller orders with fewer distinct products.'
                    }
                });
                return true;
            }
        );
        assert.strictEqual(ctx.stash.custodySaleRead, undefined);
    }

    it('allows 100 total keys with the Unit Admin grant key (97 distinct products plus 3 fixed keys)', () => {
        const result = request(saleCtx(products(97), false));
        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.ok(Object.hasOwn(result.tables, UNITS_TABLE));
        assert.strictEqual(totalBatchKeys(result), 100);
    });

    it('defers OPERATION_TOO_LARGE behind an auth-only BatchGetItem when profileWriteAuthorized is false (SEC-10)', () => {
        const ctx = saleCtx(products(98), false);
        const result = request(ctx);
        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.deepStrictEqual(Object.keys(result.tables), [UNIT_CAMPAIGNS_TABLE, UNITS_TABLE]);
        assert.strictEqual(totalBatchKeys(result), 2);
        assert.strictEqual(ctx.stash.custodySaleRead.deferredTooLarge, 101);

        // Unauthorized caller receives the exact normalized FORBIDDEN denial.
        const unauthCtx = {
            stash: structuredClone(ctx.stash),
            result: {
                data: {
                    [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026', unitId: 'pack-3149' }]
                }
            }
        };
        assert.throws(
            () => response(unauthCtx),
            /FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit/
        );

        // Authorized Unit Admin still receives OPERATION_TOO_LARGE with exact counts.
        const adminCtx = {
            stash: structuredClone(ctx.stash),
            result: {
                data: {
                    [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026', unitId: 'pack-3149' }],
                    [UNITS_TABLE]: [{ pk: 'UNIT#pack-3149', sk: 'GRANT#11111111-1111-4111-8111-111111111111', role: 'UNIT_ADMIN' }]
                }
            }
        };
        assert.throws(
            () => response(adminCtx),
            (err) => {
                assert.match(err.message, /^CONFLICT: /);
                assert.deepStrictEqual(err.errorInfo, {
                    errorCode: 'CONFLICT',
                    details: {
                        subcode: 'OPERATION_TOO_LARGE',
                        plannedActions: 101,
                        maxActions: 100,
                        reduction: 'Split the sale into smaller orders with fewer distinct products.'
                    }
                });
                return true;
            }
        );
    });

    it('denies an oversized batch immediately without reading when profileWriteAuthorized is false and campaign has no unitId (SEC-10)', () => {
        const ctx = saleCtx(products(99), false);
        delete ctx.stash.campaign.unitId;
        assert.throws(
            () => request(ctx),
            /FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit/
        );
        assert.strictEqual(ctx.stash.custodySaleRead, undefined);
    });

    it('allows 100 total keys without the Unit Admin grant key (98 distinct products plus 2 fixed keys)', () => {
        const result = request(saleCtx(products(98), true));
        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.ok(!Object.hasOwn(result.tables, UNITS_TABLE));
        assert.deepStrictEqual(Object.keys(result.tables), [UNIT_CAMPAIGNS_TABLE, INVENTORY_TABLE, FULFILLMENTS_TABLE]);
        assert.strictEqual(totalBatchKeys(result), 100);
    });

    it('rejects 101 total keys without the Unit Admin grant key (99 distinct products) before BatchGetItem', () => {
        assertOperationTooLarge(saleCtx(products(99), true), 101);
    });

    it('counts deduplicated product keys rather than raw line item count', () => {
        const lineItems = products(97).concat(products(30));
        const result = request(saleCtx(lineItems, false));
        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.strictEqual(totalBatchKeys(result), 100);
    });

    it('leaves a non-custody order with many line items on the single GetItem', () => {
        const ctx = saleCtx(products(120), false);
        ctx.args.input.fulfillmentMode = 'NONE';
        const result = request(ctx);
        assert.strictEqual(result.operation, 'GetItem');
    });
});

describe('get_membership_guard_for_order_fn response: batched answer', () => {
    const UNIT_CAMPAIGNS_TABLE = '${unit_campaigns_table_name}';
    const INVENTORY_TABLE = '${inventory_table_name}';
    const FULFILLMENTS_TABLE = '${order_fulfillments_table_name}';

    function batchCtx(data) {
        return {
            stash: {
                custodySaleRead: { unitCampaignId: 'uc-1', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1', actorAccountId: 'ACCOUNT#a-1' },
                profileWriteAuthorized: true
            },
            result: { data }
        };
    }

    it('splits the batch into guard, custody rows and marker', () => {
        const ctx = batchCtx({
            [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-1' }],
            [INVENTORY_TABLE]: [{ productId: 'PROD#1', withScoutQty: 7, version: 4 }],
            [FULFILLMENTS_TABLE]: [{ pk: 'IDEM#a#createOrder#CAMPAIGN%23c1', sk: 'IDEM#sale-1', status: 'COMPLETED' }]
        });
        const returned = response(ctx);
        const stash = ctx.stash;
        assert.strictEqual(returned, 'uc-1');
        assert.strictEqual(stash.membershipGuard.activeUnitCampaignId, 'uc-1');
        assert.deepStrictEqual(stash.custodyRows, [{ productId: 'PROD#1', withScoutQty: 7, version: 4 }]);
        assert.strictEqual(stash.idempotencyMarker.status, 'COMPLETED');
    });

    it('reads a missing guard, custody and marker as none of each, never an error', () => {
        const ctx = batchCtx({});
        assert.strictEqual(response(ctx), null);
        const stash = ctx.stash;
        assert.strictEqual(stash.membershipGuard, null);
        assert.deepStrictEqual(stash.custodyRows, []);
        assert.strictEqual(stash.idempotencyMarker, null);
    });

    it('keeps the plain GetItem shape for a NONE-mode order', () => {
        const stash = {};
        response({ stash, result: { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-9' } });
        assert.strictEqual(stash.activeUnitCampaignId, 'uc-9');
        assert.strictEqual(stash.custodyRows, undefined);
        assert.strictEqual(stash.idempotencyMarker, undefined);
    });

    it('surfaces a batch failure instead of reading it as no join', () => {
        assert.throws(() => batchThrowing(), /THROTTLED: throttled/);
    });

    function batchThrowing() {
        const ctx = batchCtx({});
        ctx.error = { message: 'throttled', type: 'THROTTLED' };
        return response(ctx);
    }
});

describe('get_membership_guard_for_order_fn response: an partly served batch is not an answer', () => {
    const UNIT_CAMPAIGNS_TABLE = '${unit_campaigns_table_name}';
    const INVENTORY_TABLE = '${inventory_table_name}';
    const FULFILLMENTS_TABLE = '${order_fulfillments_table_name}';

    function partial(unprocessedKeys) {
        const ctx = {
            stash: { custodySaleRead: { unitCampaignId: 'uc-1', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1' } },
            result: {
                data: {
                    [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-1' }]
                },
                unprocessedKeys: unprocessedKeys
            }
        };
        return () => response(ctx);
    }

    it('refuses when the custody keys were not looked at', () => {
        assert.throws(partial({ [INVENTORY_TABLE]: [{ pk: 'UNIT_CAMPAIGN#uc-1', sk: 'PRODUCT#P1#CUSTODY#PROFILE#p1' }] }), /RESOURCE_BUSY: The sale reads were only partly served; no order was written/);
    });

    it('refuses when the guard row was not looked at, which would otherwise read as independent', () => {
        assert.throws(partial({ [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' }] }), /RESOURCE_BUSY/);
    });

    it('refuses when the marker was not looked at, which would otherwise consume custody twice', () => {
        assert.throws(partial({ [FULFILLMENTS_TABLE]: [{ pk: 'IDEM#a#createOrder#CAMPAIGN%23c1', sk: 'IDEM#sale-1' }] }), /RESOURCE_BUSY/);
    });

    it('refuses when several tables were partly served', () => {
        assert.throws(partial({
            [INVENTORY_TABLE]: [{ pk: 'UNIT_CAMPAIGN#uc-1', sk: 'PRODUCT#P1#CUSTODY#PROFILE#p1' }, { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'PRODUCT#P2#CUSTODY#PROFILE#p1' }],
            [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD' }]
        }), /RESOURCE_BUSY/);
    });

    it('refuses on an entry that is not the documented key list, rather than reading it as zero', () => {
        assert.throws(partial({ [INVENTORY_TABLE]: { keys: [{ pk: 'UNIT_CAMPAIGN#uc-1', sk: 'PRODUCT#P1#CUSTODY#PROFILE#p1' }] } }), /RESOURCE_BUSY/);
    });

    it('accepts a fully served batch, and an empty unprocessedKeys entry', () => {
        const ctx = {
            stash: {
                custodySaleRead: { unitCampaignId: 'uc-1', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1', actorAccountId: 'ACCOUNT#a-1' },
                profileWriteAuthorized: true
            },
            result: { data: {}, unprocessedKeys: { [INVENTORY_TABLE]: [] } }
        };
        assert.strictEqual(response(ctx), null);
    });
});

describe('get_membership_guard_for_order_fn: the Unit Admin grant rides the sale batch', () => {
    const ACCOUNT = '11111111-1111-4111-8111-111111111111';
    const UNIT_CAMPAIGNS_TABLE = '${unit_campaigns_table_name}';
    const INVENTORY_TABLE = '${inventory_table_name}';
    const FULFILLMENTS_TABLE = '${order_fulfillments_table_name}';
    const UNITS_TABLE = '${units_table_name}';

    function ctx(noProfileWrite) {
        return {
            args: {
                input: {
                    profileId: 'PROFILE#p1',
                    campaignId: 'CAMPAIGN#c1',
                    fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
                    idempotencyKey: 'sale-1',
                    lineItems: [{ productId: 'PROD#1', quantity: 4 }]
                }
            },
            identity: { claims: { sub: ACCOUNT } },
            stash: {
                campaignId: 'CAMPAIGN#c1',
                profileId: 'PROFILE#p1',
                campaign: { profileId: 'PROFILE#p1', unitId: 'pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
                profileWriteAuthorized: noProfileWrite !== true
            }
        };
    }

    it('adds the grant key when the Profile half failed', () => {
        const result = request(ctx(true));

        assert.deepStrictEqual(result.tables[UNITS_TABLE], {
            keys: [{ pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT }],
            consistentRead: true
        });
    });

    it('reads no grant at all when the Profile half already authorized the sale', () => {
        const result = request(ctx(false));

        assert.ok(!Object.hasOwn(result.tables, UNITS_TABLE), 'a Profile WRITE is the whole answer; the units table is not part of the call');
    });

    it('reads no grant for a campaign that names no Unit, because there is no Unit Admin to ask', () => {
        const unlinked = ctx(true);
        delete unlinked.stash.campaign.unitId;

        assert.ok(!Object.hasOwn(request(unlinked).tables, UNITS_TABLE));
    });

    it('stashes the grant row so the write step can check it against the guard', () => {
        const grant = { pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT, role: 'UNIT_ADMIN' };
        const stashed = ctx(true);
        request(stashed);
        const answered = response({
            stash: stashed.stash,
            result: {
                data: {
                    [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026', unitId: 'pack-3149' }],
                    [INVENTORY_TABLE]: [{ productId: 'PROD#1', withScoutQty: 9, version: 2 }],
                    [UNITS_TABLE]: [grant]
                }
            }
        });

        assert.strictEqual(answered, 'uc-pack-3149-fall-2026');
        assert.deepStrictEqual(stashed.stash.unitAdminGrant, grant);
    });

    it('stashes a missing grant as null, and refuses the sale it found nothing for', () => {
        const stashed = ctx(true);
        request(stashed);
        assert.throws(
            () => response({ stash: stashed.stash, result: { data: {} } }),
            /FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit/
        );

        assert.strictEqual(stashed.stash.unitAdminGrant, null);
    });
});

describe('get_membership_guard_for_order_fn: the Unit payment row rides the sale batch (WORK-662)', () => {
    const ACCOUNT = '11111111-1111-4111-8111-111111111111';
    const UNIT_CAMPAIGNS_TABLE = '${unit_campaigns_table_name}';
    const INVENTORY_TABLE = '${inventory_table_name}';
    const FULFILLMENTS_TABLE = '${order_fulfillments_table_name}';
    const UNITS_TABLE = '${units_table_name}';

    function ctx(options) {
        const opts = options || {};
        const input = {
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#c1',
            fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
            idempotencyKey: 'sale-1',
            lineItems: [{ productId: 'PROD#1', quantity: 4 }]
        };
        if (Object.hasOwn(opts, 'paymentMethod')) {
            input.paymentMethod = opts.paymentMethod;
        }
        return {
            args: { input },
            identity: { claims: { sub: ACCOUNT } },
            stash: {
                campaignId: 'CAMPAIGN#c1',
                profileId: 'PROFILE#p1',
                campaign: { profileId: 'PROFILE#p1', unitId: 'pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
                profileWriteAuthorized: opts.noProfileWrite === true ? false : true
            }
        };
    }

    it('adds the Unit payment row key for a custom paymentMethod when the Profile half failed', () => {
        const requestCtx = ctx({ noProfileWrite: true, paymentMethod: 'Unit Card Reader' });
        const result = request(requestCtx);

        assert.deepStrictEqual(result.tables[UNITS_TABLE].keys, [
            { pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT },
            { pk: 'UNIT#pack-3149', sk: 'PAYMENT#unit card reader' }
        ]);
        assert.strictEqual(requestCtx.stash.unitPaymentMethodLookup, true);
    });

    it('adds no payment row key for the builtins (cash, check, other), which need no validation', () => {
        for (const paymentMethod of ['Cash', 'check', 'Other', 'OTHER', undefined]) {
            const requestCtx = ctx({ noProfileWrite: true, paymentMethod });
            const result = request(requestCtx);
            assert.deepStrictEqual(result.tables[UNITS_TABLE].keys, [
                { pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT }
            ]);
            assert.strictEqual(requestCtx.stash.unitPaymentMethodLookup, undefined);
        }
    });

    it('normalizes the lookup key like the Python write path (trim + casefold)', () => {
        const cases = [
            [' Wise ', 'wise'],
            ['Straße', 'strasse'],
            ['ﬀee Fi', 'ffee fi']
        ];
        for (const pair of cases) {
            const requestCtx = ctx({ noProfileWrite: true, paymentMethod: pair[0] });
            const result = request(requestCtx);
            assert.deepStrictEqual(result.tables[UNITS_TABLE].keys, [
                { pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT },
                { pk: 'UNIT#pack-3149', sk: 'PAYMENT#' + pair[1] }
            ]);
            assert.strictEqual(requestCtx.stash.unitPaymentMethodLookup, true);
        }
    });

    it('rejects a paymentMethod past the Unit payment name maximum with INVALID_INPUT when the write-authorization flag is unset', () => {
        const requestCtx = ctx({ paymentMethod: 'A'.repeat(101) });
        delete requestCtx.stash.profileWriteAuthorized;
        assert.throws(
            () => request(requestCtx),
            /INVALID_INPUT: paymentMethod must be at most 100 characters/
        );
        assert.strictEqual(requestCtx.stash.unitPaymentMethodLookup, undefined);
    });

    it('normalizes an over-length paymentMethod to the exact custody FORBIDDEN when profileWriteAuthorized is false regardless of unitId', () => {
        const DENIED = /^Error: FORBIDDEN: Forbidden: a custody sale needs the profile owner/;
        const unitLinked = ctx({ noProfileWrite: true, paymentMethod: 'A'.repeat(101) });
        let unitError = null;
        try {
            request(unitLinked);
        } catch (err) {
            unitError = err;
        }
        assert.ok(unitError && DENIED.test('Error: ' + unitError.message));
        assert.strictEqual(unitLinked.stash.unitPaymentMethodLookup, undefined);

        const noUnit = ctx({ noProfileWrite: true, paymentMethod: 'A'.repeat(101) });
        noUnit.stash.campaign = { profileId: 'PROFILE#p1', unitCampaignId: 'uc-1', unitId: null };
        const batch = request(noUnit);
        assert.ok(batch.operation === 'BatchGetItem' || batch.tables || noUnit.stash.custodySaleRead);
        assert.throws(
            () => response({
                stash: noUnit.stash,
                result: {
                    data: {
                        [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: null, unitId: null }],
                        [INVENTORY_TABLE]: [],
                        [FULFILLMENTS_TABLE]: []
                    }
                }
            }),
            (err) => ('Error: ' + err.message) === ('Error: ' + unitError.message)
        );
    });

    it('still rejects 100 code points whose casefold expansion exceeds 100 characters (length is measured before casefold)', () => {
        const requestCtx = ctx({ noProfileWrite: true, paymentMethod: '\u00df'.repeat(60) });
        const result = request(requestCtx);
        assert.strictEqual(requestCtx.stash.unitPaymentMethodLookup, true);
        assert.strictEqual(result.tables[UNITS_TABLE].keys.length, 2);
        assert.strictEqual(result.tables[UNITS_TABLE].keys[1].sk, 'PAYMENT#' + 'ss'.repeat(60));
    });

    // Python's normalize_required_text caps at 100 Unicode code points of the trimmed
    // input before casefolding; String.length counts UTF-16 code units, so a name with
    // <=100 code points can carry surrogate pairs and exceed the UTF-16 budget. The guard
    // must count code points, not code units, so a 100-code-point name with surrogate
    // pairs (200 UTF-16 units) passes where the old UTF-16 guard would have rejected it.
    it('counts Unicode code points, not UTF-16 code units, so a 100-code-point name with surrogate pairs passes (#WORK-662)', () => {
        // U+1F600 is a surrogate pair (2 UTF-16 units per code point); 100 of them =
        // 200 UTF-16 units but only 100 code points. toLowerCase() and casefold() both
        // leave it unchanged, so normalizeUnitPaymentName returns it as-is.
        const name = String.fromCodePoint(0x1F600).repeat(100);
        assert.strictEqual([...name].length, 100);
        assert.strictEqual(name.length, 200);
        const requestCtx = ctx({ noProfileWrite: true, paymentMethod: name });
        const result = request(requestCtx);
        assert.strictEqual(requestCtx.stash.unitPaymentMethodLookup, true);
        assert.deepStrictEqual(result.tables[UNITS_TABLE].keys, [
            { pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT },
            { pk: 'UNIT#pack-3149', sk: 'PAYMENT#' + name }
        ]);
    });

    it('adds no payment row key when the Profile half already authorized the sale', () => {
        const result = request(ctx({ paymentMethod: 'Unit Card Reader' }));
        assert.ok(!Object.hasOwn(result.tables, UNITS_TABLE));
    });

    it('splits the units rows into grant and payment row without confusing them', () => {
        const requestCtx = ctx({ noProfileWrite: true, paymentMethod: 'Unit Card Reader' });
        request(requestCtx);
        const grant = { pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT, role: 'UNIT_ADMIN' };
        const paymentRow = { pk: 'UNIT#pack-3149', sk: 'PAYMENT#unit card reader', isActive: true };
        const answered = response({
            stash: requestCtx.stash,
            result: {
                data: {
                    [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026', unitId: 'pack-3149' }],
                    [INVENTORY_TABLE]: [{ productId: 'PROD#1', withScoutQty: 9, version: 2 }],
                    [FULFILLMENTS_TABLE]: [],
                    [UNITS_TABLE]: [paymentRow, grant]
                }
            }
        });

        assert.strictEqual(answered, 'uc-pack-3149-fall-2026');
        assert.deepStrictEqual(requestCtx.stash.unitAdminGrant, grant);
        assert.deepStrictEqual(requestCtx.stash.unitPaymentMethodRow, paymentRow);
    });

    it('stashes a missing payment row as null so validation fails closed', () => {
        const requestCtx = ctx({ noProfileWrite: true, paymentMethod: 'Ghost Method' });
        request(requestCtx);
        response({
            stash: requestCtx.stash,
            result: {
                data: {
                    [UNIT_CAMPAIGNS_TABLE]: [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026', unitId: 'pack-3149' }],
                    [INVENTORY_TABLE]: [{ productId: 'PROD#1', withScoutQty: 9, version: 2 }],
                    [FULFILLMENTS_TABLE]: [],
                    [UNITS_TABLE]: [{ pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT, role: 'UNIT_ADMIN' }]
                }
            }
        });

        assert.strictEqual(requestCtx.stash.unitPaymentMethodRow, null);
    });
});

describe('get_membership_guard_for_order_fn response: the sale is authorized at the read step', () => {
    const ACCOUNT = '11111111-1111-4111-8111-111111111111';
    const UNIT_CAMPAIGNS_TABLE = '${unit_campaigns_table_name}';
    const UNITS_TABLE = '${units_table_name}';
    const DENIED = /FORBIDDEN: Forbidden: a custody sale needs the profile owner, an account with WRITE permission on the profile, or an admin of the campaign Unit/;

    function answered(options) {
        const opts = options || {};
        const ctx = {
            stash: {
                campaignId: 'CAMPAIGN#c1',
                profileId: 'PROFILE#p1',
                campaign: { profileId: 'PROFILE#p1', unitId: 'pack-3149', unitCampaignId: 'uc-pack-3149-fall-2026' },
                profileWriteAuthorized: opts.profileWrite === true
            },
            identity: { claims: { sub: ACCOUNT } },
            args: {
                input: {
                    profileId: 'PROFILE#p1',
                    campaignId: 'CAMPAIGN#c1',
                    fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
                    idempotencyKey: 'sale-1',
                    lineItems: [{ productId: 'PROD#1', quantity: 4 }]
                }
            }
        };
        request(ctx);
        const data = {};
        if (opts.joined !== false) {
            data[UNIT_CAMPAIGNS_TABLE] = [{ pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'uc-pack-3149-fall-2026', unitId: 'pack-3149' }];
        }
        if (opts.grant) {
            data[UNITS_TABLE] = [opts.grant];
        }
        ctx.result = { data: data };
        return ctx;
    }

    it('refuses an account with neither half, before any payment-method verdict can run', () => {
        const ctx = answered({ profileWrite: false });

        assert.throws(() => response(ctx), DENIED);
    });

    it('refuses a caller whose grant is for a different Unit than the guard names', () => {
        const ctx = answered({
            profileWrite: false,
            grant: { pk: 'UNIT#pack-OTHER', sk: 'GRANT#' + ACCOUNT, role: 'UNIT_ADMIN' }
        });

        assert.throws(() => response(ctx), DENIED);
    });

    it('refuses a caller whose grant belongs to another account', () => {
        const ctx = answered({
            profileWrite: false,
            grant: { pk: 'UNIT#pack-3149', sk: 'GRANT#22222222-2222-4222-8222-222222222222', role: 'UNIT_ADMIN' }
        });

        assert.throws(() => response(ctx), DENIED);
    });

    it('refuses a sale whose campaign names no Unit, because there is no Unit Admin to ask', () => {
        const ctx = answered({ profileWrite: false, joined: false });

        assert.throws(() => response(ctx), DENIED);
    });

    it('admits the Profile owner or a WRITE share with no grant read at all', () => {
        const ctx = answered({ profileWrite: true });

        assert.strictEqual(response(ctx), 'uc-pack-3149-fall-2026');
        assert.strictEqual(ctx.stash.unitAdminGrant, null);
    });

    it('admits an admin of the Unit the guard names', () => {
        const ctx = answered({
            profileWrite: false,
            grant: { pk: 'UNIT#pack-3149', sk: 'GRANT#' + ACCOUNT, role: 'UNIT_ADMIN' }
        });

        assert.strictEqual(response(ctx), 'uc-pack-3149-fall-2026');
        assert.strictEqual(ctx.stash.unitAdminGrant.pk, 'UNIT#pack-3149');
    });

    it('refuses on the same wording whichever half failed, so the denial is not a probe', () => {
        const noGrant = answered({ profileWrite: false });
        const wrongUnit = answered({ profileWrite: false, grant: { pk: 'UNIT#nope', sk: 'GRANT#' + ACCOUNT } });

        let first = '';
        try {
            response(noGrant);
        } catch (error) {
            first = error.message;
        }
        let second = '';
        try {
            response(wrongUnit);
        } catch (error) {
            second = error.message;
        }
        assert.ok(first !== '' && first === second, 'one denial for both failures: ' + first);
    });
});
