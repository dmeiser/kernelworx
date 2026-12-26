import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './check_unit_campaign_catalog_usage_fn.js';

describe('check_unit_campaign_catalog_usage_fn request', () => {
    it('queries the units catalogId-index with the CATALOG# prefix when catalogId is raw', () => {
        const ctx = {
            args: { catalogId: 'cat-123' },
            prev: { result: { catalogId: 'CATALOG#cat-123' } },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'Query');
        assert.strictEqual(result.index, 'catalogId-index');
        assert.strictEqual(result.query.expression, 'catalogId = :catalogId');
        assert.strictEqual(result.query.expressionValues[':catalogId'], 'CATALOG#cat-123');
        assert.strictEqual(result.limit, 5);
    });

    it('queries without double prefixing when catalogId already has CATALOG#', () => {
        const ctx = {
            args: { catalogId: 'CATALOG#cat-456' },
            prev: { result: { catalogId: 'CATALOG#cat-456' } },
        };

        const result = request(ctx);

        assert.strictEqual(result.query.expressionValues[':catalogId'], 'CATALOG#cat-456');
    });

    it('treats a foreign prefix as part of the id, not stripping it', () => {
        const ctx = {
            args: { catalogId: 'PROFILE#cat-1' },
        };

        const result = request(ctx);

        assert.strictEqual(result.query.expressionValues[':catalogId'], 'CATALOG#PROFILE#cat-1');
    });

    it('falls back to the bare prefix for a missing or empty catalogId', () => {
        // normalizeIdOrPrefix keeps a well-formed placeholder: a DynamoDB key
        // attribute may never be null or undefined.
        const missing = request({ args: {} });
        assert.strictEqual(missing.query.expressionValues[':catalogId'], 'CATALOG#');

        const empty = request({ args: { catalogId: '' } });
        assert.strictEqual(empty.query.expressionValues[':catalogId'], 'CATALOG#');
    });
});

describe('check_unit_campaign_catalog_usage_fn response', () => {
    const catalog = { catalogId: 'CATALOG#cat-123', catalogName: 'Spring Popcorn' };

    it('passes through previous result when no unit campaigns reference the catalog', () => {
        const ctx = {
            prev: { result: catalog },
            result: { items: [] },
        };

        const result = response(ctx);

        assert.deepStrictEqual(result, catalog);
    });

    it('passes through previous result when result items is undefined', () => {
        const ctx = {
            prev: { result: catalog },
            result: {},
        };

        const result = response(ctx);

        assert.deepStrictEqual(result, catalog);
    });

    it('throws CatalogInUse error when one unit campaign references the catalog', () => {
        const ctx = {
            prev: { result: catalog },
            result: {
                items: [
                    { unitCampaignId: 'UNITCAMPAIGN#uc1', catalogId: 'CATALOG#cat-123' },
                ],
            },
        };

        assert.throws(
            () => response(ctx),
            /CatalogInUse: Cannot delete catalog: 1 unit campaign\(s\) are using it\. Please update or deactivate those unit campaigns first\./
        );
    });

    it('throws CatalogInUse error with the row count when several unit campaigns reference the catalog', () => {
        const ctx = {
            prev: { result: catalog },
            result: {
                items: [
                    { unitCampaignId: 'UNITCAMPAIGN#uc1', catalogId: 'CATALOG#cat-123' },
                    { unitCampaignId: 'UNITCAMPAIGN#uc2', catalogId: 'CATALOG#cat-123' },
                    { unitCampaignId: 'UNITCAMPAIGN#uc3', catalogId: 'CATALOG#cat-123' },
                ],
            },
        };

        assert.throws(
            () => response(ctx),
            /CatalogInUse: Cannot delete catalog: 3 unit campaign\(s\) are using it\. Please update or deactivate those unit campaigns first\./
        );
    });

    it('fails closed: throws the propagated DynamoDB error when ctx.error is set', () => {
        const ctx = {
            prev: { result: catalog },
            error: { message: 'DynamoDB failure', type: 'INTERNAL_ERROR' },
        };

        assert.throws(
            () => response(ctx),
            /INTERNAL_ERROR: DynamoDB failure/
        );
    });
});
