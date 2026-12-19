import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './delete_catalog_fn.js';

describe('delete_catalog_fn request', () => {
    it('normalizes raw catalogId with CATALOG# prefix and builds UpdateItem', () => {
        const ctx = {
            args: { catalogId: 'cat-123' },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'UpdateItem');
        assert.deepStrictEqual(result.key, { catalogId: 'CATALOG#cat-123' });
        assert.strictEqual(result.update.expression, 'SET isDeleted = :true');
        assert.deepStrictEqual(result.update.expressionValues, { ':true': true });
        assert.ok(result.condition.expression.includes('attribute_not_exists(unitCampaignCount)'));
        assert.ok(result.condition.expression.includes('unitCampaignCount = :zero'));
        assert.deepStrictEqual(result.condition.expressionValues, { ':zero': 0 });
    });

    it('preserves catalogId that already carries CATALOG# prefix', () => {
        const ctx = {
            args: { catalogId: 'CATALOG#cat-456' },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'UpdateItem');
        assert.deepStrictEqual(result.key, { catalogId: 'CATALOG#cat-456' });
        assert.strictEqual(result.update.expression, 'SET isDeleted = :true');
        assert.deepStrictEqual(result.update.expressionValues, { ':true': true });
        assert.deepStrictEqual(result.condition.expressionValues, { ':zero': 0 });
    });
});

describe('delete_catalog_fn response', () => {
    it('returns true on successful deletion', () => {
        const ctx = {
            error: null,
        };

        const result = response(ctx);

        assert.strictEqual(result, true);
    });

    it('maps a failed usage-count condition to CatalogInUse when a concurrent create committed', () => {
        const ctx = {
            error: { message: 'The conditional request failed', type: 'DynamoDB:ConditionalCheckFailedException' },
        };

        assert.throws(
            () => response(ctx),
            /CatalogInUse: Cannot delete catalog: 1 or more Unit Campaign\(s\) are referencing it\./
        );
    });

    it('throws propagated DynamoDB error when ctx.error is set', () => {
        const ctx = {
            error: { message: 'Conditional check failed', type: 'ConditionalCheckFailedException' },
        };

        assert.throws(
            () => response(ctx),
            /ConditionalCheckFailedException: Conditional check failed/
        );
    });
});
