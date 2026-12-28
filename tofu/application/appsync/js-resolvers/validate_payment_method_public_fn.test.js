import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './validate_payment_method_public_fn.js';

// The source is templatefile()'d at deploy time; in tests the placeholders
// stay literal, which also pins the real-name injection (a BatchGetItem
// tables key must be the LITERAL AWS table name at runtime, exactly like the
// create_public_order TransactWriteItems items).
const UNITS_TABLE = '${units_table_name}';
const ACCOUNTS_TABLE = '${accounts_table_name}';

const GUARD_READ = {
    keys: [{ pk: 'CAMPAIGN_JOIN#CAMPAIGN#camp-1', sk: 'GUARD' }],
    consistentRead: true,
};

describe('validate_payment_method_public request', () => {
    it('refuses a missing or empty mapped payment method without naming it', () => {
        assert.throws(() => request({ stash: {} }), /INVALID_INPUT: Payment method is not available for this seller/);
        assert.throws(() => request({ stash: { publicOrder: { paymentMethod: '' } } }), /INVALID_INPUT: Payment method is not available for this seller/);
    });

    it('issues one BatchGetItem with only the guard read for the global pseudo-methods (cash/check)', () => {
        for (const method of ['Cash', 'check']) {
            const stash = { publicOrder: { paymentMethod: method }, campaignId: 'camp-1' };
            const req = request({ stash });
            assert.strictEqual(stash.skipPaymentMethodValidation, true);
            // The accounts table MUST be absent for the pseudo-methods: the
            // whole point of the skip is that no owner-account read runs.
            assert.deepStrictEqual(req, {
                operation: 'BatchGetItem',
                tables: {
                    [UNITS_TABLE]: GUARD_READ,
                },
            });
        }
    });

    it('keys the guard read off the normalized campaign id, without double prefixing', () => {
        const req = request({ stash: { publicOrder: { paymentMethod: 'Cash' }, campaignId: 'CAMPAIGN#camp-1' } });
        assert.deepStrictEqual(req.tables[UNITS_TABLE], GUARD_READ);
    });

    it('refuses a blank or prefix-only campaign id as a wiring fault', () => {
        // Step 2 stashes the normalized campaignId; reading the guard under
        // the bare 'CAMPAIGN#' placeholder would silently miss the real row.
        assert.throws(
            () => request({ stash: { publicOrder: { paymentMethod: 'Cash' } } }),
            /INTERNAL_ERROR: Order could not be placed/
        );
        assert.throws(
            () => request({ stash: { publicOrder: { paymentMethod: 'Cash' }, campaignId: '' } }),
            /INTERNAL_ERROR: Order could not be placed/
        );
        assert.throws(
            () => request({ stash: { publicOrder: { paymentMethod: 'Cash' }, campaignId: 'CAMPAIGN#' } }),
            /INTERNAL_ERROR: Order could not be placed/
        );
    });

    it('refuses a custom method when the owner account is missing', () => {
        assert.throws(
            () => request({ stash: { publicOrder: { paymentMethod: 'Venmo' }, campaignId: 'camp-1' } }),
            /INVALID_INPUT: Payment method is not available for this seller/
        );
    });

    it('reads the guard AND the owner account in one BatchGetItem for a custom method', () => {
        const req = request({ stash: { publicOrder: { paymentMethod: 'Venmo' }, campaignId: 'camp-1', ownerAccountId: 'o1' } });
        assert.deepStrictEqual(req, {
            operation: 'BatchGetItem',
            tables: {
                [UNITS_TABLE]: GUARD_READ,
                [ACCOUNTS_TABLE]: {
                    keys: [{ accountId: 'ACCOUNT#o1' }],
                    consistentRead: true,
                },
            },
        });
    });

    // Cap-burn guard: a caller-input rejection must abort this step (before
    // step 6's atomic ADD) so a rejected order never consumes the campaign's
    // order cap. These all fire before the guard read is even built.
    it('rejects a soft-deleted catalog before any datastore call', () => {
        const stash = {
            catalog: { isDeleted: true, products: [{ productId: 'P1', priceCents: 125 }] },
            publicOrder: { paymentMethod: 'Cash', lineItems: [{ productId: 'P1', quantity: 1 }] },
        };
        assert.throws(() => request({ stash }), /INVALID_INPUT: Catalog is not available for this campaign/);
    });

    it('rejects an unknown productId before any datastore call, even for a global pseudo-method', () => {
        const stash = {
            catalog: { products: [{ productId: 'P1', priceCents: 125 }] },
            publicOrder: { paymentMethod: 'Cash', lineItems: [{ productId: 'P2', quantity: 1 }] },
        };
        assert.throws(() => request({ stash }), /INVALID_INPUT: Product P2 not found in catalog/);
    });

    it('rejects a product whose priceCents is not a whole non-negative number', () => {
        const stashFor = (product) => ({
            stash: {
                catalog: { products: [product] },
                publicOrder: { paymentMethod: 'Cash', lineItems: [{ productId: 'P1', quantity: 1 }] },
            },
        });
        assert.throws(
            () => request(stashFor({ productId: 'P1', priceCents: 1.25 })),
            /INVALID_INPUT: Product P1 has no valid price/
        );
        assert.throws(
            () => request(stashFor({ productId: 'P1', priceCents: -5 })),
            /INVALID_INPUT: Product P1 has no valid price/
        );
        assert.throws(
            () => request(stashFor({ productId: 'P1' })),
            /INVALID_INPUT: Product P1 has no valid price/
        );
    });

    it('passes a catalog-backed valid order through to the normal flow', () => {
        const stash = {
            catalog: { products: [{ productId: 'P1', priceCents: 125 }] },
            publicOrder: { paymentMethod: 'Cash', lineItems: [{ productId: 'P1', quantity: 2 }] },
            campaignId: 'camp-1',
        };
        const req = request({ stash });
        assert.strictEqual(stash.skipPaymentMethodValidation, true);
        assert.deepStrictEqual(req, {
            operation: 'BatchGetItem',
            tables: {
                [UNITS_TABLE]: GUARD_READ,
            },
        });
    });
});

describe('validate_payment_method_public response', () => {
    it('fails closed on a datastore error even when validation was skipped', () => {
        // The guard read is part of every order's stamp decision: a failed
        // read must never let a Cash/Check order proceed unstamped.
        assert.throws(
            () => response({ stash: { skipPaymentMethodValidation: true }, error: { message: 'boom', type: 'DynamoDB:InternalServerError' } }),
            /DynamoDB:InternalServerError: boom/
        );
        assert.throws(
            () => response({ error: { message: 'boom', type: 'DynamoDB:InternalServerError' } }),
            /DynamoDB:InternalServerError: boom/
        );
    });

    it('fails closed on unprocessed guard keys', () => {
        assert.throws(
            () => response({
                stash: { publicOrder: { paymentMethod: 'Cash' }, skipPaymentMethodValidation: true },
                result: { unprocessedKeys: { [UNITS_TABLE]: [{ pk: 'CAMPAIGN_JOIN#CAMPAIGN#camp-1', sk: 'GUARD' }] } },
                prev: { result: { ok: 1 } },
            }),
            /RESOURCE_BUSY: Please retry submitting your order/
        );
    });

    it('fails closed on unprocessed account keys', () => {
        assert.throws(
            () => response({
                stash: { publicOrder: { paymentMethod: 'Venmo' } },
                result: { unprocessedKeys: { [ACCOUNTS_TABLE]: [{ accountId: 'ACCOUNT#o1' }] } },
            }),
            /RESOURCE_BUSY: Please retry submitting your order/
        );
    });

    it('proceeds when unprocessedKeys is present but empty', () => {
        const ctx = {
            stash: { publicOrder: { paymentMethod: 'Venmo' } },
            result: {
                unprocessedKeys: { [UNITS_TABLE]: [], [ACCOUNTS_TABLE]: [] },
                data: {
                    [UNITS_TABLE]: [],
                    [ACCOUNTS_TABLE]: [{ preferences: { paymentMethods: [{ name: 'Venmo' }] } }],
                },
            },
            prev: { result: { ok: 3 } },
        };
        assert.deepStrictEqual(response(ctx), { ok: 3 });
    });

    it('stashes the trimmed activeUnitCampaignId from the guard row', () => {
        const stash = { publicOrder: { paymentMethod: 'Cash' }, skipPaymentMethodValidation: true };
        response({
            stash,
            result: { data: { [UNITS_TABLE]: [{ activeUnitCampaignId: '  UC#u1#row-1  ' }] } },
            prev: { result: { ok: 1 } },
        });
        assert.strictEqual(stash.activeUnitCampaignId, 'UC#u1#row-1');
    });

    it('stashes null when the guard row is missing, empty, or non-string', () => {
        const runWith = (rows) => {
            const stash = { publicOrder: { paymentMethod: 'Cash' }, skipPaymentMethodValidation: true };
            response({ stash, result: { data: { [UNITS_TABLE]: rows } } });
            return stash.activeUnitCampaignId;
        };
        assert.strictEqual(runWith([]), null);
        assert.strictEqual(runWith([{ activeUnitCampaignId: '' }]), null);
        assert.strictEqual(runWith([{ activeUnitCampaignId: '   ' }]), null);
        assert.strictEqual(runWith([{ activeUnitCampaignId: 42 }]), null);
        assert.strictEqual(runWith([{}]), null);
        // No data at all (defensive shape): still null, never undefined.
        assert.strictEqual(runWith(undefined), null);
    });

    it('passes prev.result through when validation was skipped', () => {
        const ctx = { stash: { skipPaymentMethodValidation: true }, prev: { result: { ok: 1 } } };
        assert.deepStrictEqual(response(ctx), { ok: 1 });
        assert.strictEqual(response({ stash: { skipPaymentMethodValidation: true } }), null);
    });

    it('passes prev.result through when the method is on the account (case-insensitive)', () => {
        const ctx = {
            stash: { publicOrder: { paymentMethod: 'Venmo' } },
            result: {
                data: {
                    [UNITS_TABLE]: [],
                    [ACCOUNTS_TABLE]: [{ preferences: { paymentMethods: [{ name: 'venmo' }] } }],
                },
            },
            prev: { result: { ok: 2 } },
        };
        assert.deepStrictEqual(response(ctx), { ok: 2 });
    });

    it('refuses a gone account or an absent method with the enumeration-safe message', () => {
        const base = { stash: { publicOrder: { paymentMethod: 'Venmo' } } };
        assert.throws(() => response({ ...base, result: null }), /INVALID_INPUT: Payment method is not available for this seller/);
        assert.throws(
            () => response({ ...base, result: { data: { [UNITS_TABLE]: [], [ACCOUNTS_TABLE]: [] } } }),
            /INVALID_INPUT: Payment method is not available for this seller/
        );
        assert.throws(
            () => response({ ...base, result: { data: { [UNITS_TABLE]: [], [ACCOUNTS_TABLE]: [{ preferences: { paymentMethods: [{ name: 'PayPal' }] } }] } } }),
            /INVALID_INPUT: Payment method is not available for this seller/
        );
    });
});
