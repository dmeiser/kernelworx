import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './update_catalog_pipeline_resolver.js';

describe('update_catalog_pipeline_resolver request', () => {
    it('is an empty request: the pipeline does the work', () => {
        assert.deepStrictEqual(request({}), {});
    });
});

describe('update_catalog_pipeline_resolver response', () => {
    it('passes the write step result through unchanged', () => {
        const result = { catalogId: 'CATALOG#cat-1', catalogName: 'Fall Sale Catalog' };
        assert.strictEqual(response({ prev: { result } }), result);
    });

    it('propagates a datastore error from a step', () => {
        assert.throws(
            () => response({ error: { message: 'boom', type: 'DynamoDB:InternalServerError' } }),
            /DynamoDB:InternalServerError: boom/
        );
    });
});
