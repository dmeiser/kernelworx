import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './update_catalog_fn.js';

const EXISTING = {
    catalogId: 'CATALOG#cat-1',
    ownerAccountId: 'ACCOUNT#user-123',
    products: [
        { productId: 'PRODUCT#p1', productName: 'Popcorn', priceCents: 199, sortOrder: 1 },
        { productId: 'PRODUCT#p2', productName: 'Caramel', priceCents: 100, sortOrder: 2 },
    ],
};

const IDENTITY = { sub: 'user-123' };

function baseInput(overrides = {}) {
    return Object.assign(
        {
            catalogName: 'Fall Sale Catalog',
            isPublic: true,
            products: [{ productName: 'Popcorn', priceCents: 199, sortOrder: 1 }],
        },
        overrides
    );
}

function ctxFor(input, stash = { existingCatalog: EXISTING }) {
    return { args: { catalogId: 'CATALOG#cat-1', input }, identity: IDENTITY, stash };
}

describe('update_catalog_fn request', () => {
    it('rejects a missing or blank catalogName', () => {
        assert.throws(() => request(ctxFor({ ...baseInput(), catalogName: '' })), /INVALID_INPUT: Catalog name is required/);
        assert.throws(() => request(ctxFor({ ...baseInput(), catalogName: '   ' })), /INVALID_INPUT: Catalog name is required/);
        assert.throws(() => request(ctxFor({ ...baseInput(), catalogName: undefined })), /INVALID_INPUT: Catalog name is required/);
    });

    it('rejects a missing or empty products array', () => {
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [] })), /INVALID_INPUT: Products array cannot be empty/);
        assert.throws(() => request(ctxFor({ ...baseInput(), products: undefined })), /INVALID_INPUT: Products array cannot be empty/);
    });

    it('rejects a product with a missing or blank productName', () => {
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [{ priceCents: 199, sortOrder: 1 }] })), /INVALID_INPUT: Product name is required/);
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [{ productName: '  ', priceCents: 199, sortOrder: 1 }] })), /INVALID_INPUT: Product name is required/);
    });

    it('rejects a product whose priceCents is not a whole non-negative number', () => {
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [{ productName: 'P', priceCents: 1.99, sortOrder: 1 }] })), /INVALID_INPUT: Valid product price is required/);
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [{ productName: 'P', priceCents: -5, sortOrder: 1 }] })), /INVALID_INPUT: Valid product price is required/);
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [{ productName: 'P', priceCents: Infinity, sortOrder: 1 }] })), /INVALID_INPUT: Valid product price is required/);
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [{ productName: 'P', sortOrder: 1 }] })), /INVALID_INPUT: Valid product price is required/);
    });

    it('rejects a product whose sortOrder is not an integer', () => {
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [{ productName: 'P', priceCents: 199, sortOrder: 1.5 }] })), /INVALID_INPUT: sortOrder must be a valid integer/);
        assert.throws(() => request(ctxFor({ ...baseInput(), products: [{ productName: 'P', priceCents: 199 }] })), /INVALID_INPUT: sortOrder must be a valid integer/);
    });

    it('mints a PRODUCT# id for a product that does not carry one', () => {
        const result = request(ctxFor(baseInput()));
        const products = result.update.expressionValues[':products'];
        assert.strictEqual(products[0].productId, 'PRODUCT#auto-generated-id');
        assert.strictEqual(products[0].productName, 'Popcorn');
        assert.strictEqual(products[0].priceCents, 199);
        assert.strictEqual(products[0].sortOrder, 1);
        assert.strictEqual(Object.hasOwn(products[0], 'description'), false);
    });

    it('preserves an existing productId', () => {
        const result = request(ctxFor({
            ...baseInput(),
            products: [
                { productId: 'PRODUCT#p1', productName: 'Popcorn', priceCents: 250, sortOrder: 1 },
            ],
        }));
        const products = result.update.expressionValues[':products'];
        assert.strictEqual(products[0].productId, 'PRODUCT#p1');
        assert.strictEqual(products[0].priceCents, 250);
    });

    it('rejects an unknown, duplicated, or non-string productId', () => {
        assert.throws(
            () => request(ctxFor({ ...baseInput(), products: [{ productId: 'PRODUCT#nope', productName: 'P', priceCents: 199, sortOrder: 1 }] })),
            /INVALID_INPUT: Product PRODUCT#nope does not exist in this catalog/
        );
        assert.throws(
            () => request(ctxFor({
                ...baseInput(),
                products: [
                    { productId: 'PRODUCT#p1', productName: 'P', priceCents: 199, sortOrder: 1 },
                    { productId: 'PRODUCT#p1', productName: 'Q', priceCents: 100, sortOrder: 2 },
                ],
            })),
            /INVALID_INPUT: Duplicate product id PRODUCT#p1/
        );
        assert.throws(
            () => request(ctxFor({ ...baseInput(), products: [{ productId: 42, productName: 'P', priceCents: 199, sortOrder: 1 }] })),
            /INVALID_INPUT: Product id must be a string/
        );
    });

    it('treats an empty string productId as absent and mints', () => {
        const result = request(ctxFor({ ...baseInput(), products: [{ productId: '', productName: 'P', priceCents: 199, sortOrder: 1 }] }));
        assert.strictEqual(result.update.expressionValues[':products'][0].productId, 'PRODUCT#auto-generated-id');
    });

    it('handles a stashed catalog with missing or empty products safely', () => {
        // A productId-less product still mints; a carried id is then unknown.
        const bareStash = { existingCatalog: { catalogId: 'CATALOG#cat-1', ownerAccountId: 'ACCOUNT#user-123' } };
        const result = request(ctxFor(baseInput(), bareStash));
        assert.strictEqual(result.update.expressionValues[':products'][0].productId, 'PRODUCT#auto-generated-id');

        assert.throws(
            () => request(ctxFor({ ...baseInput(), products: [{ productId: 'PRODUCT#p1', productName: 'P', priceCents: 199, sortOrder: 1 }] }, { existingCatalog: { products: [] } })),
            /INVALID_INPUT: Product PRODUCT#p1 does not exist in this catalog/
        );
    });

    it('includes description only when present', () => {
        const result = request(ctxFor({
            ...baseInput(),
            products: [
                { productName: 'Popcorn', priceCents: 199, sortOrder: 1, description: 'Kernel-popped' },
                { productName: 'Caramel', priceCents: 100, sortOrder: 2, description: '' },
            ],
        }));
        const products = result.update.expressionValues[':products'];
        assert.strictEqual(products[0].description, 'Kernel-popped');
        assert.strictEqual(Object.hasOwn(products[1], 'description'), false);
    });

    it('issues the UpdateItem with the owner + not-deleted condition', () => {
        const result = request(ctxFor(baseInput()));
        assert.strictEqual(result.operation, 'UpdateItem');
        assert.deepStrictEqual(result.key, { catalogId: 'CATALOG#cat-1' });
        assert.strictEqual(
            result.update.expression,
            'SET catalogName = :catalogName, isPublic = :isPublic, isPublicStr = :isPublicStr, products = :products, updatedAt = :updatedAt'
        );
        assert.strictEqual(result.update.expressionValues[':catalogName'], 'Fall Sale Catalog');
        assert.strictEqual(result.update.expressionValues[':isPublicStr'], 'true');
        assert.strictEqual(result.condition.expression, 'attribute_exists(catalogId) AND ownerAccountId = :owner AND (attribute_not_exists(isDeleted) OR isDeleted = :false)');
        assert.strictEqual(result.condition.expressionValues[':owner'], 'ACCOUNT#user-123');
        assert.strictEqual(result.condition.expressionValues[':false'], false);
    });

    it('maps a falsy isPublic to the false GSI string', () => {
        const result = request(ctxFor({ ...baseInput(), isPublic: false }));
        assert.strictEqual(result.update.expressionValues[':isPublicStr'], 'false');
    });
});

describe('update_catalog_fn response', () => {
    it('returns the UpdateItem result on success', () => {
        const result = response({ result: { catalogId: 'CATALOG#cat-1', catalogName: 'Fall Sale Catalog' } });
        assert.deepStrictEqual(result, { catalogId: 'CATALOG#cat-1', catalogName: 'Fall Sale Catalog' });
    });

    it('maps the write-time condition failure to the VTL FORBIDDEN contract', () => {
        assert.throws(
            () => response({ error: { type: 'DynamoDB:ConditionalCheckFailedException', message: 'The conditional request failed' } }),
            /FORBIDDEN: Catalog not found or access denied/
        );
        assert.throws(
            () => response({ error: { type: 'ConditionalCheckFailedException', message: 'The conditional request failed' } }),
            /FORBIDDEN: Catalog not found or access denied/
        );
    });

    it('fails closed on any other datastore error', () => {
        assert.throws(
            () => response({ error: { message: 'boom', type: 'DynamoDB:InternalServerError' } }),
            /DynamoDB:InternalServerError: boom/
        );
    });
});
