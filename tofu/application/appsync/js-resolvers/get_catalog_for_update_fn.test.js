import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './get_catalog_for_update_fn.js';

const CATALOG = {
    catalogId: 'CATALOG#cat-1',
    catalogName: 'Fall Sale',
    ownerAccountId: 'ACCOUNT#user-123',
    products: [{ productId: 'PRODUCT#p1', productName: 'Popcorn', priceCents: 199, sortOrder: 1 }],
};

describe('get_catalog_for_update_fn request', () => {
    it('reads the catalog by the raw catalogId argument with a strongly consistent read', () => {
        const result = request({ args: { catalogId: 'CATALOG#cat-1' } });
        assert.strictEqual(result.operation, 'GetItem');
        assert.deepStrictEqual(result.key, { catalogId: 'CATALOG#cat-1' });
        assert.strictEqual(result.consistentRead, true);
    });
});

describe('get_catalog_for_update_fn response', () => {
    it('fails closed on a datastore error', () => {
        assert.throws(
            () => response({ error: { message: 'DynamoDB failure', type: 'DynamoDBException' }, stash: {}, identity: { sub: 'user-123' } }),
            /DynamoDBException: DynamoDB failure/
        );
    });

    it('reports a missing catalog as NOT_FOUND', () => {
        assert.throws(
            () => response({ result: null, stash: {}, identity: { sub: 'user-123' } }),
            /NOT_FOUND: Catalog not found/
        );
    });

    it('reports a soft-deleted catalog as NOT_FOUND', () => {
        assert.throws(
            () => response({ result: { ...CATALOG, isDeleted: true }, stash: {}, identity: { sub: 'user-123' } }),
            /NOT_FOUND: Catalog not found/
        );
    });

    it('reports a foreign owner as UNAUTHORIZED', () => {
        assert.throws(
            () => response({ result: CATALOG, stash: {}, identity: { sub: 'user-456' } }),
            /UNAUTHORIZED: You do not have permission to update this catalog/
        );
    });

    it('requires the stored ownerAccountId to carry the ACCOUNT# prefix', () => {
        // The VTL condition compared ownerAccountId = "ACCOUNT#$ctx.identity.sub"
        // byte-for-byte, so an unprefixed stored value never matched an owner.
        assert.throws(
            () => response({ result: { ...CATALOG, ownerAccountId: 'user-123' }, stash: {}, identity: { sub: 'user-123' } }),
            /UNAUTHORIZED: You do not have permission to update this catalog/
        );
    });

    it('stashes the catalog for the write step and returns it', () => {
        const stash = {};
        const result = response({ result: CATALOG, stash, identity: { sub: 'user-123' } });
        assert.strictEqual(stash.existingCatalog, CATALOG);
        assert.strictEqual(result, CATALOG);
    });
});
