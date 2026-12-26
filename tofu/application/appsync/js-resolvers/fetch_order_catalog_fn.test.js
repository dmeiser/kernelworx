import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './fetch_order_catalog_fn.js';

describe('fetch_order_catalog_fn request', () => {
    it('reads the stashed originating catalogId strongly consistently', () => {
        const ctx = {
            stash: { catalogId: 'CATALOG#originating-cat' },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'GetItem');
        assert.strictEqual(result.consistentRead, true);
        assert.deepStrictEqual(result.key, { catalogId: 'CATALOG#originating-cat' });
    });

    it('does not double-prefix a catalogId that already carries CATALOG#', () => {
        const ctx = {
            stash: { catalogId: 'CATALOG#originating-cat' },
        };

        assert.deepStrictEqual(request(ctx).key, { catalogId: 'CATALOG#originating-cat' });
    });

    it('throws INVALID_INPUT when no catalogId is in the stash', () => {
        for (const catalogId of [undefined, null, '', '   ']) {
            const ctx = {
                stash: { catalogId },
            };

            assert.throws(() => request(ctx), /INVALID_INPUT: Origin catalog ID not found in stash/);
        }
    });
});

describe('fetch_order_catalog_fn response', () => {
    it('returns the fetched catalog as the field value', () => {
        const catalog = {
            catalogId: 'CATALOG#originating-cat',
            catalogName: 'Origin Catalog',
            products: [{ productId: 'PROD#orig', price: 12 }],
        };
        const ctx = {
            stash: { catalogId: 'CATALOG#originating-cat' },
            result: catalog,
        };

        assert.deepStrictEqual(response(ctx), catalog);
    });

    it('throws NOT_FOUND when the origin catalog row is missing', () => {
        const ctx = {
            stash: { catalogId: 'CATALOG#missing-cat' },
            result: null,
        };

        assert.throws(() => response(ctx), /NOT_FOUND: Origin catalog not found for id: CATALOG#missing-cat/);
    });

    it('propagates ctx.error', () => {
        const ctx = {
            stash: { catalogId: 'CATALOG#originating-cat' },
            error: { message: 'DynamoDB failure', type: 'INTERNAL_ERROR' },
        };

        assert.throws(() => response(ctx), /INTERNAL_ERROR: DynamoDB failure/);
    });
});
