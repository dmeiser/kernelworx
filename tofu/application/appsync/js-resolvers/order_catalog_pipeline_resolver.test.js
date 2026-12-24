import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './order_catalog_pipeline_resolver.js';

describe('order_catalog_pipeline_resolver', () => {
    it('request returns an empty object so the pipeline functions run in sequence', () => {
        const ctx = { source: { orderId: 'ORDER#o1' } };

        assert.deepStrictEqual(request(ctx), {});
    });

    it('response surfaces the last pipeline function result as the field value', () => {
        const catalog = { catalogId: 'CATALOG#originating-cat', products: [{ productId: 'PROD#orig', price: 12 }] };
        const ctx = { prev: { result: catalog } };

        assert.deepStrictEqual(response(ctx), catalog);
    });

    it('response surfaces null when the pipeline resolved no catalog', () => {
        const ctx = { prev: { result: null } };

        assert.strictEqual(response(ctx), null);
    });
});
