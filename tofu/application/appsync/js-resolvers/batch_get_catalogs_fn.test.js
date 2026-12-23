import { describe, it } from 'node:test';
import assert from 'node:assert';
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { request, response } from './batch_get_catalogs_fn.js';

const TABLE = '${table_name}';
const __dirname = dirname(fileURLToPath(import.meta.url));
const GRAPHQL_TS_PATH = resolve(__dirname, '../../../../frontend/src/lib/graphql.ts');

function extractListCampaignsSelection(exportName) {
    const source = readFileSync(GRAPHQL_TS_PATH, 'utf8');
    const pattern = new RegExp(
        `export const ${exportName} = gql\`[\\s\\S]*?listCampaignsByProfile\\([^)]*\\)\\s*(\\{[\\s\\S]*?nextToken\\s*\\})`,
    );
    const match = source.match(pattern);
    assert.ok(match, `could not extract ${exportName} selection set from graphql.ts`);
    return match[1];
}

describe('batch_get_catalogs_fn request', () => {
    it('issues a single BatchGetItem with de-duplicated keys for one page', () => {
        const ctx = {
            prev: {
                result: {
                    campaigns: [
                        { campaignId: 'C1', catalogId: 'CAT-A' },
                        { campaignId: 'C2', catalogId: 'CAT-B' },
                        { campaignId: 'C3', catalogId: 'CAT-A' },
                    ],
                    nextToken: 'token-1',
                },
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.deepStrictEqual(result.tables[TABLE].keys, [
            { catalogId: 'CAT-A' },
            { catalogId: 'CAT-B' },
        ]);
    });

    it('skips the DynamoDB call when catalog is not selected in selectionSetGraphQL', () => {
        const connection = {
            campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
            nextToken: 'token-1',
        };
        const ctx = {
            info: {
                selectionSetGraphQL: '{ campaigns(limit: 10) { campaignId, catalogId # catalog { catalogName }\n } nextToken }',
                selectionSetList: ['campaigns', 'campaigns/campaignId', 'campaigns/catalogId', 'nextToken'],
            },
            prev: { result: connection },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, undefined);
        assert.deepStrictEqual(result, connection);
    });

    it('skips the DynamoDB call when aliased campaigns omit catalog in selectionSetGraphQL', () => {
        const connection = {
            campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
            nextToken: null,
        };
        const ctx = {
            info: {
                selectionSetGraphQL: '{ cs: campaigns { cid: campaignId, catId: catalogId } }',
                selectionSetList: ['cs', 'cs/cid', 'cs/catId'],
            },
            prev: { result: connection },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, undefined);
        assert.deepStrictEqual(result, connection);
    });

    it('issues BatchGetItem when catalog is aliased or inside an aliased campaigns selection', () => {
        const ctx = {
            info: {
                selectionSetGraphQL: '{ cs: campaigns { campaignId catalogInfo: catalog { name: catalogName } } nextToken }',
                selectionSetList: ['cs', 'cs/campaignId', 'cs/catalogInfo', 'cs/catalogInfo/name', 'nextToken'],
            },
            prev: {
                result: {
                    campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
                    nextToken: null,
                },
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.deepStrictEqual(result.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);
    });

    it('issues BatchGetItem when aliased catalog is selected via an inline fragment or wrapped root field', () => {
        const inlineCtx = {
            info: {
                selectionSetGraphQL: '{ campaigns { ... on Campaign { cat: catalog { catalogName } } } }',
            },
            prev: {
                result: {
                    campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
                    nextToken: null,
                },
            },
        };
        const inlineResult = request(inlineCtx);
        assert.strictEqual(inlineResult.operation, 'BatchGetItem');
        assert.deepStrictEqual(inlineResult.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);

        const wrappedCtx = {
            info: {
                fieldName: 'listCampaignsByProfile',
                selectionSetGraphQL: '{ listCampaignsByProfile(profileId: "p1") { cs: campaigns { cat: catalog { catalogName } } } }',
            },
            prev: {
                result: {
                    campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
                    nextToken: null,
                },
            },
        };
        const wrappedResult = request(wrappedCtx);
        assert.strictEqual(wrappedResult.operation, 'BatchGetItem');
        assert.deepStrictEqual(wrappedResult.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);
    });

    it('ignores catalog mentions inside strings, block strings, and comments', () => {
        const connection = {
            campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
            nextToken: null,
        };
        const ctx = {
            info: {
                selectionSetGraphQL: '{ campaigns(note: "catalog { catalogName }", desc: """\\"""catalog""") { campaignId # catalog\n } }',
            },
            prev: { result: connection },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, undefined);
        assert.deepStrictEqual(result, connection);
    });

    it('falls back to BatchGetItem when a named fragment spread could select catalog', () => {
        const ctx = {
            info: {
                selectionSetGraphQL: '{ campaigns { ...CampaignFields } nextToken }',
                selectionSetList: ['campaigns', 'campaigns/campaignId', 'campaigns/myCat'],
            },
            prev: {
                result: {
                    campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
                    nextToken: null,
                },
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.deepStrictEqual(result.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);
    });

    it('falls back to BatchGetItem when selectionSetGraphQL is malformed', () => {
        const ctx = {
            info: {
                selectionSetGraphQL: '{ campaigns { campaignId }',
            },
            prev: {
                result: {
                    campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
                    nextToken: null,
                },
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.deepStrictEqual(result.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);
    });

    it('falls back to BatchGetItem when selectionSetGraphQL is absent even if selectionSetList has aliases', () => {
        const ctx = {
            info: {
                selectionSetList: ['cs/cat'],
            },
            prev: {
                result: {
                    campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
                    nextToken: null,
                },
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.operation, 'BatchGetItem');
        assert.deepStrictEqual(result.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);
    });

    it('preserves sibling top-level fields like __typename when normalizing a wrapped root', () => {
        const withCatalog = request({
            info: {
                fieldName: 'listCampaignsByProfile',
                selectionSetGraphQL:
                    '{ __typename listCampaignsByProfile { campaigns { catalog { catalogName } } } }',
            },
            prev: {
                result: {
                    campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
                    nextToken: null,
                },
            },
        });
        assert.strictEqual(withCatalog.operation, 'BatchGetItem');
        assert.deepStrictEqual(withCatalog.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);

        const connection = {
            campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
            nextToken: null,
        };
        const withoutCatalog = request({
            info: {
                fieldName: 'listCampaignsByProfile',
                selectionSetGraphQL:
                    '{ __typename listCampaignsByProfile { campaigns { campaignId catalogId } } }',
            },
            prev: { result: connection },
        });
        assert.strictEqual(withoutCatalog.operation, undefined);
        assert.deepStrictEqual(withoutCatalog, connection);
    });

    it('fails closed to BatchGetItem when info.fieldName is missing or empty on a wrapped root', () => {
        for (const fieldName of [undefined, '']) {
            const result = request({
                info: {
                    fieldName,
                    selectionSetGraphQL: '{ listCampaignsByProfile { campaigns { catalog { catalogName } } } }',
                },
                prev: {
                    result: {
                        campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
                        nextToken: null,
                    },
                },
            });
            assert.strictEqual(result.operation, 'BatchGetItem');
            assert.deepStrictEqual(result.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);
        }
    });

    it('skips BatchGetItem on real LIST_CAMPAIGNS_BY_PROFILE and LIST_SCOUT_CAMPAIGN_JOINS docs, and batches on LIST_JOIN_CAMPAIGNS_BY_PROFILE', () => {
        const connection = {
            campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }],
            nextToken: null,
        };

        for (const docName of ['LIST_CAMPAIGNS_BY_PROFILE', 'LIST_SCOUT_CAMPAIGN_JOINS']) {
            const selection = extractListCampaignsSelection(docName);
            assert.strictEqual(selection.includes('...'), false, `${docName} must not contain a named fragment spread`);
            const result = request({
                info: {
                    fieldName: 'listCampaignsByProfile',
                    selectionSetGraphQL: selection,
                },
                prev: { result: connection },
            });
            assert.strictEqual(result.operation, undefined, `${docName} must skip BatchGetItem`);
            assert.deepStrictEqual(result, connection);
        }

        const joinSelection = extractListCampaignsSelection('LIST_JOIN_CAMPAIGNS_BY_PROFILE');
        assert.strictEqual(joinSelection.includes('...'), false);
        const joinResult = request({
            info: {
                fieldName: 'listCampaignsByProfile',
                selectionSetGraphQL: joinSelection,
            },
            prev: { result: connection },
        });
        assert.strictEqual(joinResult.operation, 'BatchGetItem');
        assert.deepStrictEqual(joinResult.tables[TABLE].keys, [{ catalogId: 'CAT-A' }]);
    });

    it('skips the DynamoDB call when the page has no catalogIds', () => {
        const connection = { campaigns: [{ campaignId: 'C1' }, { campaignId: 'C2' }], nextToken: null };
        const ctx = { prev: { result: connection } };

        const result = request(ctx);

        assert.strictEqual(result.operation, undefined);
        assert.deepStrictEqual(result, connection);
    });

    it('returns early for an empty connection', () => {
        const ctx = { prev: { result: { campaigns: [], nextToken: null } } };

        const result = request(ctx);

        assert.deepStrictEqual(result, { campaigns: [], nextToken: null });
    });

    it('errors when more than 100 unique catalogs are requested', () => {
        const campaigns = [];
        for (let i = 0; i < 101; i++) {
            campaigns.push({ campaignId: 'C' + i, catalogId: 'CAT-' + i });
        }
        const ctx = { prev: { result: { campaigns: campaigns, nextToken: null } } };

        assert.throws(() => request(ctx), /BadRequest: Too many catalogs to batch fetch \(101\)/);
    });
});

describe('batch_get_catalogs_fn response', () => {
    it('maps each campaign to its catalog and preserves nextToken', () => {
        const ctx = {
            prev: {
                result: {
                    campaigns: [
                        { campaignId: 'C1', catalogId: 'CAT-A' },
                        { campaignId: 'C2', catalogId: 'CAT-B' },
                    ],
                    nextToken: 'token-1',
                },
            },
            result: {
                data: {
                    [TABLE]: [
                        { catalogId: 'CAT-A', catalogName: 'Fall Sale' },
                        { catalogId: 'CAT-B', catalogName: 'Spring Sale' },
                    ],
                },
            },
        };

        assert.deepStrictEqual(response(ctx), {
            campaigns: [
                { campaignId: 'C1', catalogId: 'CAT-A', catalog: { catalogId: 'CAT-A', catalogName: 'Fall Sale' } },
                { campaignId: 'C2', catalogId: 'CAT-B', catalog: { catalogId: 'CAT-B', catalogName: 'Spring Sale' } },
            ],
            nextToken: 'token-1',
        });
    });

    it('maps missing catalogIds to null', () => {
        const ctx = {
            prev: { result: { campaigns: [{ campaignId: 'C1', catalogId: 'CAT-MISSING' }], nextToken: null } },
            result: { data: { [TABLE]: [] } },
        };

        assert.deepStrictEqual(response(ctx), {
            campaigns: [{ campaignId: 'C1', catalogId: 'CAT-MISSING', catalog: null }],
            nextToken: null,
        });
    });

    it('errors on unprocessed keys', () => {
        const ctx = {
            prev: { result: { campaigns: [{ campaignId: 'C1', catalogId: 'CAT-A' }], nextToken: null } },
            result: {
                data: { [TABLE]: [] },
                unprocessedKeys: { [TABLE]: [{ catalogId: 'CAT-A' }] },
            },
        };

        assert.throws(() => response(ctx), /InternalError: Failed to fetch 1 catalog\(s\)/);
    });

    it('propagates resolver errors', () => {
        const ctx = {
            prev: { result: { campaigns: [], nextToken: null } },
            error: { message: 'boom', type: 'DynamoDB:ProvisionedThroughputExceededException' },
        };

        assert.throws(() => response(ctx), /DynamoDB:ProvisionedThroughputExceededException: boom/);
    });
});
