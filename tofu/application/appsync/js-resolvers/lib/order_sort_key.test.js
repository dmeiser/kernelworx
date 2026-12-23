import { describe, it } from 'node:test';
import assert from 'node:assert';
import { readFileSync } from 'node:fs';
import { buildOrderSortKey, normalizeOrderInstantIso, MIN_ORDER_INSTANT_ISO } from './order_sort_key.js';
import { util } from '@aws-appsync/utils';
import { request as createOrder } from '../create_order_fn.js';
import { request as createPublicOrder } from '../create_public_order_fn.js';
import { request as updateOrder } from '../update_order_fn.js';

describe('normalizeOrderInstantIso', () => {
    it('normalizes Z, +00:00, non-UTC offsets, and naive timestamps to one UTC spelling', () => {
        const expected = '2026-12-09T13:30:00.000000Z';
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T13:30:00Z'), expected);
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T13:30:00+00:00'), expected);
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T08:30:00-05:00'), expected);
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T13:30:00'), expected);
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T13:30:00.000Z'), expected);
    });

    it('treats a date-only value as UTC midnight', () => {
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09'), '2026-12-09T00:00:00.000000Z');
    });

    it('preserves microseconds across offsets and truncates beyond six digits like Python', () => {
        const expected = '2026-12-09T13:30:00.123456Z';
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T13:30:00.123456Z'), expected);
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T08:30:00.123456-05:00'), expected);
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T13:30:00.123456789Z'), expected);
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T13:30:00.1Z'), '2026-12-09T13:30:00.100000Z');
        assert.strictEqual(normalizeOrderInstantIso('2026-12-09T13:30:00.12+00:00'), '2026-12-09T13:30:00.120000Z');
    });

    it('keeps pre-1970 and four-digit boundary years in chronological order', () => {
        assert.strictEqual(normalizeOrderInstantIso('1969-12-31T23:59:59.999999Z'), '1969-12-31T23:59:59.999999Z');
        assert.strictEqual(normalizeOrderInstantIso('0001-01-01T00:00:00Z'), MIN_ORDER_INSTANT_ISO);
        assert.strictEqual(normalizeOrderInstantIso('0001-01-01T00:00:00.000500Z'), '0001-01-01T00:00:00.000500Z');
        assert.strictEqual(normalizeOrderInstantIso('9999-12-31T23:59:59.999999Z'), '9999-12-31T23:59:59.999999Z');
    });

    it('places unparseable or out-of-range values at datetime.min UTC', () => {
        for (const bad of [undefined, null, '', 'not-a-date', ' 2026-12-09T00:00:00Z ', '0000-01-01T00:00:00Z', '+010000-01-01T00:00:00Z', '2026-13-01T00:00:00Z']) {
            assert.strictEqual(normalizeOrderInstantIso(bad), MIN_ORDER_INSTANT_ISO);
        }
    });

    it('rejects non-digit or out-of-width offset seconds rather than coercing them', () => {
        for (const bad of ['2026-12-09T13:30:00+05:30:ab', '2026-12-09T13:30:00+05:30:1a', '2026-12-09T13:30:00+05:30: 1', '2026-12-09T13:30:00-05:30:1']) {
            assert.strictEqual(normalizeOrderInstantIso(bad), MIN_ORDER_INSTANT_ISO);
        }
    });

    it('emits dotted six-digit fractional seconds for whole-second timestamps without .000', () => {
        assert.strictEqual(normalizeOrderInstantIso('2026-12-21T10:00:00Z'), '2026-12-21T10:00:00.000000Z');
        assert.strictEqual(normalizeOrderInstantIso('2026-12-21T10:00:00.000Z'), '2026-12-21T10:00:00.000000Z');
        assert.strictEqual(normalizeOrderInstantIso('2026-12-21T10:00:00.000500Z'), '2026-12-21T10:00:00.000500Z');

        const keys = [
            normalizeOrderInstantIso('2026-12-21T10:00:00.000Z'),
            normalizeOrderInstantIso('2026-12-21T10:00:00.001Z'),
            normalizeOrderInstantIso('2026-12-21T10:00:00.100Z'),
            normalizeOrderInstantIso('2026-12-21T10:00:00.120Z'),
            normalizeOrderInstantIso('2026-12-21T10:00:00.500Z'),
        ];
        assert.deepStrictEqual(keys.slice().sort().reverse(), [
            '2026-12-21T10:00:00.500000Z',
            '2026-12-21T10:00:00.120000Z',
            '2026-12-21T10:00:00.100000Z',
            '2026-12-21T10:00:00.001000Z',
            '2026-12-21T10:00:00.000000Z',
        ]);
    });

    it('pads short fractional milliseconds from epochMilliSecondsToISO8601 to three digits', () => {
        const original = util.time.epochMilliSecondsToISO8601;
        try {
            util.time.epochMilliSecondsToISO8601 = () => '2026-12-21T10:00:00.1Z';
            assert.strictEqual(normalizeOrderInstantIso('2026-12-21T10:00:00.100456Z'), '2026-12-21T10:00:00.100456Z');
            util.time.epochMilliSecondsToISO8601 = () => '2026-12-21T10:00:00.12Z';
            assert.strictEqual(normalizeOrderInstantIso('2026-12-21T10:00:00.120789Z'), '2026-12-21T10:00:00.120789Z');
        } finally {
            util.time.epochMilliSecondsToISO8601 = original;
        }
    });
});

describe('buildOrderSortKey', () => {
    it('combines the normalized instant with the orderId tie-breaker', () => {
        assert.strictEqual(
            buildOrderSortKey('2026-12-09T08:30:00-05:00', '2026-01-01T00:00:00Z', 'ORDER#c1#b'),
            '2026-12-09T13:30:00.000000Z#ORDER#c1#b'
        );
    });

    it('falls back to createdAt when orderDate is missing or empty', () => {
        assert.strictEqual(
            buildOrderSortKey('', '2026-01-01T00:00:00+00:00', 'ORDER#c1#a'),
            '2026-01-01T00:00:00.000000Z#ORDER#c1#a'
        );
        assert.strictEqual(
            buildOrderSortKey(undefined, '2026-01-01T00:00:00Z', 'ORDER#c1#a'),
            '2026-01-01T00:00:00.000000Z#ORDER#c1#a'
        );
    });

    it('places an unparseable orderDate at the oldest instant with its createdAt fallback ignored', () => {
        assert.strictEqual(
            buildOrderSortKey('roughly tuesday', '2026-01-01T00:00:00Z', 'ORDER#c1#a'),
            '0001-01-01T00:00:00.000000Z#ORDER#c1#a'
        );
    });

    it('clamps offsets beyond the year bounds to the oldest instant like Python', () => {
        for (const value of ['0001-01-01T00:00:00+01:00', '9999-12-31T23:59:59-01:00']) {
            assert.strictEqual(
                buildOrderSortKey(value, '2026-01-01T00:00:00Z', 'ORDER#c1#edge'),
                '0001-01-01T00:00:00.000000Z#ORDER#c1#edge',
                value
            );
        }
    });
});

describe('shared Python/JS sort-key vectors', () => {
    const vectors = JSON.parse(
        readFileSync(new URL('../../../../../tests/unit/fixtures/order_sort_key_vectors.json', import.meta.url), 'utf8')
    );
    const catalog = { products: [{ productId: 'PROD#1', productName: 'Popcorn', price: 2.5 }] };
    const guard = { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'UC#1', unitId: 'UNIT#1' };

    it('the JS normalizer matches every Python-generated vector exactly', () => {
        for (const vector of vectors) {
            assert.strictEqual(
                buildOrderSortKey(vector.orderDate, vector.createdAt, vector.orderId),
                vector.expectedOrderSortKey,
                `orderDate=${vector.orderDate}`
            );
        }
    });

    it('every real Order writer emits the Python comparator order over the same rows', () => {
        const emitted = [];
        for (const vector of vectors) {
            const orderId = vector.orderId;
            const input = {
                profileId: 'PROFILE#p1',
                campaignId: 'CAMPAIGN#c1',
                customerName: 'A',
                orderDate: vector.orderDate || 'not-a-date',
                lineItems: [{ productId: 'PROD#1', quantity: 1 }],
            };
            const expectedInstant = vector.expectedOrderSortKey.split('#ORDER#')[0];
            const hasDate = typeof vector.orderDate === 'string' && vector.orderDate !== '';
            const orderIdMinted = 'ORDER#c1#auto-generated-id';
            const mintedKey = `${expectedInstant}#${orderIdMinted}`;
            if (hasDate) {
                const created = createOrder({ args: { input }, stash: { campaign: { profileId: 'PROFILE#p1' }, catalog, membershipGuard: guard } });
                const row = created.transactItems[0].attributeValues;
                assert.strictEqual(row.orderSortKey, mintedKey, `create_order_fn ${orderId}`);
                assert.strictEqual(row.orderDate, input.orderDate);

                const publicStash = {
                    campaign: { campaignId: 'CAMPAIGN#c1' },
                    catalog: { catalogId: 'CATALOG#cat1', products: [{ productId: 'PROD#1', productName: 'Popcorn', price: 2.5 }] },
                    publicOrder: { customerName: 'B', orderDate: input.orderDate, lineItems: [{ productId: 'PROD#1', quantity: 1 }] },
                    profileId: 'PROFILE#p1',
                    campaignId: 'CAMPAIGN#c1',
                    membershipGuard: guard,
                };
                const published = createPublicOrder({ stash: publicStash });
                assert.strictEqual(published.transactItems[1].attributeValues.orderSortKey, mintedKey, `create_public_order_fn ${orderId}`);
            }

            const updated = updateOrder({
                args: { input: hasDate ? { orderDate: vector.orderDate } : { customerName: 'Edited' } },
                stash: { order: { campaignId: 'CAMPAIGN#c1', orderId: orderIdMinted, unitCampaignId: 'UC#1', orderDate: vector.orderDate, createdAt: vector.createdAt } },
            });
            assert.strictEqual(updated.update.expressionValues[':orderSortKey'], mintedKey, `update_order_fn ${orderId}`);
            emitted.push([expectedInstant, orderId]);
        }
        const expected = vectors.map((v) => [v.expectedOrderSortKey.split('#ORDER#')[0], v.orderId]).sort().reverse();
        assert.deepStrictEqual(emitted.sort().reverse(), expected);
    });
});

describe('order writers maintain orderSortKey', () => {
    const catalog = { products: [{ productId: 'PROD#1', productName: 'Popcorn', price: 2.5 }] };
    const guard = { pk: 'SCOUT_CAMPAIGN#CAMPAIGN#c1', sk: 'MEMBERSHIP_GUARD', activeUnitCampaignId: 'UC#1', unitId: 'UNIT#1' };

    it('create_order_fn writes the key only for Unit Campaign orders', () => {
        const input = { profileId: 'PROFILE#p1', campaignId: 'CAMPAIGN#c1', customerName: 'A', orderDate: '2026-12-09T08:30:00-05:00', lineItems: [{ productId: 'PROD#1', quantity: 1 }] };
        const joined = createOrder({ args: { input }, stash: { campaign: { profileId: 'PROFILE#p1' }, catalog, membershipGuard: guard } });
        const row = joined.transactItems[0].attributeValues;
        assert.strictEqual(row.orderDate, '2026-12-09T08:30:00-05:00');
        assert.strictEqual(row.orderSortKey, `2026-12-09T13:30:00.000000Z#${row.orderId}`);

        const independent = createOrder({ args: { input }, stash: { campaign: { profileId: 'PROFILE#p1' }, catalog } });
        assert.strictEqual(independent.transactItems[0].attributeValues.orderSortKey, undefined);
    });

    it('create_public_order_fn writes the key only for Unit Campaign orders', () => {
        const stash = {
            campaign: { campaignId: 'CAMPAIGN#c1' },
            catalog: { catalogId: 'CATALOG#cat1', products: [{ productId: 'PROD#1', productName: 'Popcorn', price: 2.5 }] },
            publicOrder: { customerName: 'B', orderDate: '2026-12-09T13:30:00+00:00', lineItems: [{ productId: 'PROD#1', quantity: 1 }] },
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#c1',
            membershipGuard: guard,
        };
        const joined = createPublicOrder({ stash });
        const row = joined.transactItems[1].attributeValues;
        assert.strictEqual(row.orderDate, '2026-12-09T13:30:00+00:00');
        assert.strictEqual(row.orderSortKey, `2026-12-09T13:30:00.000000Z#${row.orderId}`);

        const independent = createPublicOrder({ stash: { ...stash, membershipGuard: undefined } });
        assert.strictEqual(independent.transactItems[1].attributeValues.orderSortKey, undefined);
    });

    it('update_order_fn updates orderSortKey when orderDate changes or is missing on a joined order', () => {
        const order = { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1', unitCampaignId: 'UC#1', orderDate: '2026-12-09T13:30:00Z' };
        const changed = updateOrder({ args: { input: { orderDate: '2026-12-09T08:30:00-05:00' } }, stash: { order } });
        assert.match(changed.update.expression, /orderSortKey = :orderSortKey/);
        assert.strictEqual(changed.update.expressionValues[':orderSortKey'], '2026-12-09T13:30:00.000000Z#ORDER#c1#o1');

        const backfilled = updateOrder({ args: { input: { customerName: 'New' } }, stash: { order } });
        assert.strictEqual(backfilled.update.expressionValues[':orderSortKey'], '2026-12-09T13:30:00.000000Z#ORDER#c1#o1');

        const independent = updateOrder({ args: { input: { orderDate: '2026-12-09T08:30:00-05:00' } }, stash: { order: { campaignId: 'CAMPAIGN#c1', orderId: 'ORDER#c1#o1' } } });
        assert.doesNotMatch(independent.update.expression, /orderSortKey/);
    });
});
