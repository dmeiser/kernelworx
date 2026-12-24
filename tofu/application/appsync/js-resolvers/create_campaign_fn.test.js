import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './create_campaign_fn.js';
import { buildOrderKey, parseOrderKey } from './lib/order_keys.js';

describe('create_campaign_fn request', () => {
    const baseInput = {
        profileId: '11111111-1111-1111-1111-111111111111',
        campaignName: 'Popcorn Sale',
        campaignYear: 2025,
        catalogId: '22222222-2222-2222-2222-222222222222',
        startDate: '2025-09-01T00:00:00Z',
    };

    const baseCtx = {
        args: { input: baseInput },
        stash: {
            profile: {
                profileId: 'PROFILE#11111111-1111-1111-1111-111111111111',
                ownerAccountId: 'ACCOUNT#owner-1',
            },
        },
        identity: { sub: 'owner-1' },
    };

    it('creates campaign with basic required fields', () => {
        const result = request(baseCtx);

        assert.strictEqual(result.operation, 'PutItem');
        assert.strictEqual(result.key.profileId, 'PROFILE#11111111-1111-1111-1111-111111111111');
        assert.strictEqual(result.key.campaignId, 'CAMPAIGN#auto-generated-id');
        assert.strictEqual(result.attributeValues.campaignName, 'Popcorn Sale');
        assert.strictEqual(result.attributeValues.campaignYear, 2025);
        assert.strictEqual(result.attributeValues.catalogId, 'CATALOG#22222222-2222-2222-2222-222222222222');
        assert.strictEqual(result.attributeValues.startDate, '2025-09-01T00:00:00Z');
        assert.strictEqual(result.attributeValues.isActive, true);
        assert.strictEqual(result.attributeValues.createdAt, '2024-01-01T00:00:00Z');
        assert.strictEqual(result.attributeValues.updatedAt, '2024-01-01T00:00:00Z');
        assert.strictEqual(result.condition.expression, 'attribute_not_exists(campaignId)');
        assert.strictEqual(baseCtx.stash.createdCampaign, result.attributeValues);
    });

    it('does not double prefix profileId or catalogId when already prefixed', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    profileId: 'PROFILE#custom-profile-id',
                    catalogId: 'CATALOG#custom-catalog-id',
                },
            },
            stash: {},
        };

        const result = request(ctx);
        assert.strictEqual(result.key.profileId, 'PROFILE#custom-profile-id');
        assert.strictEqual(result.attributeValues.catalogId, 'CATALOG#custom-catalog-id');
    });

    it('creates unitCampaignKey when unit fields are provided', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitType: 'Pack',
                    unitNumber: 42,
                    city: 'Springfield',
                    state: 'IL',
                },
            },
            stash: {},
        };

        const result = request(ctx);
        assert.strictEqual(result.attributeValues.unitType, 'Pack');
        assert.strictEqual(result.attributeValues.unitNumber, 42);
        assert.strictEqual(result.attributeValues.city, 'Springfield');
        assert.strictEqual(result.attributeValues.state, 'IL');
        assert.strictEqual(result.attributeValues.unitCampaignKey, 'Pack#42#Springfield#IL#Popcorn Sale#2025');
    });

    it('rejects string unitNumber', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitType: 'Troop',
                    unitNumber: '100',
                    city: 'Chicago',
                    state: 'IL',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: unitNumber must be a positive integer/
        );
    });

    it('rejects invalid unitType outside VALID_UNIT_TYPES', () => {
        for (const unitType of ['Den', 'troop', ' Troop ', '']) {
            const ctx = {
                args: {
                    input: {
                        ...baseInput,
                        unitType,
                        unitNumber: 42,
                        city: 'Springfield',
                        state: 'IL',
                    },
                },
                stash: {},
            };

            assert.throws(
                () => request(ctx),
                /INVALID_INPUT: unitType must be one of: Club, Crew, Pack, Post, Ship, Troop/
            );
        }
    });

    it('accepts Club unitType offered by the UI', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitType: 'Club',
                    unitNumber: 3,
                    city: 'Springfield',
                    state: 'IL',
                },
            },
            stash: {},
        };

        const result = request(ctx);
        assert.strictEqual(result.attributeValues.unitType, 'Club');
        assert.strictEqual(result.attributeValues.unitCampaignKey, 'Club#3#Springfield#IL#Popcorn Sale#2025');
    });

    it('rejects whitespace-only unit fields when unitType is missing', () => {
        for (const extra of [{ city: '   ' }, { state: '   ' }, { unitNumber: '   ' }]) {
            const ctx = {
                args: {
                    input: {
                        ...baseInput,
                        ...extra,
                    },
                },
                stash: {},
            };

            assert.throws(
                () => request(ctx),
                /INVALID_INPUT: unitType is required when unit fields are present/
            );
        }
    });

    it('rejects unitNumber when unitType is provided but unitNumber is missing', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitType: 'Pack',
                    city: 'Springfield',
                    state: 'IL',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: unitNumber is required when unitType is provided/
        );
    });

    it('rejects invalid unitNumber format', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitType: 'Pack',
                    unitNumber: 'not-a-number',
                    city: 'Springfield',
                    state: 'IL',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: unitNumber must be a positive integer/
        );
    });

    it('rejects non-positive unitNumber', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitType: 'Pack',
                    unitNumber: 0,
                    city: 'Springfield',
                    state: 'IL',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: unitNumber must be a positive integer/
        );
    });

    it('rejects missing city when unitType is provided', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitType: 'Pack',
                    unitNumber: 10,
                    state: 'IL',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: city is required when unitType is provided/
        );
    });

    it('rejects missing state when unitType is provided', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitType: 'Pack',
                    unitNumber: 10,
                    city: 'Springfield',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: state is required when unitType is provided/
        );
    });

    it('rejects unit fields when unitType is missing', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    unitNumber: 10,
                    city: 'Springfield',
                    state: 'IL',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: unitType is required when unit fields are present/
        );
    });

    it('rejects missing campaignName', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    campaignName: '',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: campaign_name is required/
        );
    });

    it('rejects missing campaignYear', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    campaignYear: null,
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: campaign_year is required/
        );
    });

    it('rejects non-integer campaignYear', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    campaignYear: 'invalid-year',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: campaign_year must be a valid integer/
        );
    });

    it('rejects missing catalogId', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    catalogId: '',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: catalog_id is required/
        );
    });

    it('accepts valid endDate after startDate', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    startDate: '2025-01-01T00:00:00Z',
                    endDate: '2025-12-31T23:59:59Z',
                },
            },
            stash: {},
        };

        const result = request(ctx);
        assert.strictEqual(result.attributeValues.startDate, '2025-01-01T00:00:00Z');
        assert.strictEqual(result.attributeValues.endDate, '2025-12-31T23:59:59Z');
    });

    it('rejects endDate equal to or before startDate', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    startDate: '2025-12-31T00:00:00Z',
                    endDate: '2025-01-01T00:00:00Z',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: endDate must be after startDate/
        );
    });

    it('rejects invalid date format', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    startDate: 'not-a-date',
                    endDate: '2025-01-01T00:00:00Z',
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: Invalid date format for startDate or endDate/
        );
    });

    it('rejects non-string date', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    startDate: 12345,
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: Invalid date format for startDate or endDate/
        );
    });

    it('accepts mixed timezone-aware and naive dates', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    startDate: '2025-01-01T00:00:00',
                    endDate: '2025-12-31T00:00:00Z',
                },
            },
            stash: {},
        };

        const result = request(ctx);
        assert.strictEqual(result.attributeValues.startDate, '2025-01-01T00:00:00');
        assert.strictEqual(result.attributeValues.endDate, '2025-12-31T00:00:00Z');
    });

    it('merges values from shared campaign when present', () => {
        const sharedCampaign = {
            sharedCampaignCode: 'SHARED-123',
            campaignName: 'Shared Fall Fundraiser',
            campaignYear: 2026,
            catalogId: 'CATALOG#shared-cat-1',
            unitType: 'Crew',
            unitNumber: 77,
            city: 'Peoria',
            state: 'IL',
            startDate: '2026-08-01T00:00:00Z',
            endDate: '2026-11-01T00:00:00Z',
        };

        const ctx = {
            args: {
                input: {
                    profileId: 'PROFILE#my-profile',
                    sharedCampaignCode: '  SHARED-123  ',
                    startDate: '2026-08-15T00:00:00Z',
                },
            },
            stash: {
                sharedCampaign,
            },
        };

        const result = request(ctx);

        assert.strictEqual(result.attributeValues.campaignName, 'Shared Fall Fundraiser');
        assert.strictEqual(result.attributeValues.campaignYear, 2026);
        assert.strictEqual(result.attributeValues.catalogId, 'CATALOG#shared-cat-1');
        assert.strictEqual(result.attributeValues.unitType, 'Crew');
        assert.strictEqual(result.attributeValues.unitNumber, 77);
        assert.strictEqual(result.attributeValues.city, 'Peoria');
        assert.strictEqual(result.attributeValues.state, 'IL');
        assert.strictEqual(result.attributeValues.startDate, '2026-08-15T00:00:00Z');
        assert.strictEqual(result.attributeValues.endDate, '2026-11-01T00:00:00Z');
        assert.strictEqual(result.attributeValues.sharedCampaignCode, 'SHARED-123');
        assert.strictEqual(result.attributeValues.unitCampaignKey, 'Crew#77#Peoria#IL#Shared Fall Fundraiser#2026');
    });

    it('normalizes bare AWSDate values from shared campaign to AWSDateTime', () => {
        const sharedCampaign = {
            sharedCampaignCode: 'SHARED-DATE',
            campaignName: 'Fall 2026',
            campaignYear: 2026,
            catalogId: 'CATALOG#shared-cat-1',
            startDate: '2026-01-15',
            endDate: '2026-02-20',
        };

        const ctx = {
            args: {
                input: {
                    profileId: 'PROFILE#my-profile',
                    sharedCampaignCode: 'SHARED-DATE',
                },
            },
            stash: {
                sharedCampaign,
            },
        };

        const result = request(ctx);
        assert.strictEqual(result.attributeValues.startDate, '2026-01-15T00:00:00.000Z');
        assert.strictEqual(result.attributeValues.endDate, '2026-02-20T00:00:00.000Z');
    });

    it('normalizes a bare AWSDate input value to AWSDateTime', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    startDate: '2026-01-15',
                    endDate: '2026-01-15T12:00:00.000Z',
                },
            },
            stash: {},
        };

        const result = request(ctx);
        assert.strictEqual(result.attributeValues.startDate, '2026-01-15T00:00:00.000Z');
        assert.strictEqual(result.attributeValues.endDate, '2026-01-15T12:00:00.000Z');
    });

    it('rejects non-string endDate when startDate is absent', () => {
        const ctx = {
            args: {
                input: {
                    ...baseInput,
                    startDate: '',
                    endDate: 12345,
                },
            },
            stash: {},
        };

        assert.throws(
            () => request(ctx),
            /INVALID_INPUT: Invalid date format for startDate or endDate/
        );
    });
});

describe('create_campaign_fn keyed idempotency', () => {
    const keyedCtx = () => ({
        args: { input: { profileId: 'PROFILE#p1', campaignName: 'Popcorn', campaignYear: 2026, catalogId: 'CATALOG#c1', idempotencyKey: 'join-attempt-1' } },
        stash: { profile: { profileId: 'PROFILE#p1', ownerAccountId: 'ACCOUNT#a1' } },
    });

    it('derives a stable single-segment campaignId from the profile and key, and replays a conditional-check failure', () => {
        const first = request(keyedCtx());
        const second = request(keyedCtx());
        assert.strictEqual(first.operation, 'PutItem');
        assert.strictEqual(first.key.campaignId, 'CAMPAIGN#IDEM-p1-join-attempt-1');
        assert.strictEqual(first.key.campaignId.split('#').length, 2);
        assert.deepStrictEqual(parseOrderKey(buildOrderKey(first.key.campaignId, 's1')), {
            campaignId: first.key.campaignId,
            suffix: 's1',
        });
        assert.strictEqual(second.key.campaignId, first.key.campaignId);

        const ctx = keyedCtx();
        const item = request(ctx).attributeValues;
        ctx.stash.createdCampaign = item;
        const replayCtx = {
            ...ctx,
            stash: { createdCampaign: item, keyedCreate: true },
            error: { message: 'Conditional check failed', type: 'DynamoDB:ConditionalCheckFailedException' },
        };
        const replayed = response(replayCtx);
        assert.strictEqual(replayed, null);
        assert.strictEqual(replayCtx.stash.campaignReplayed, true);
    });

    it('rejects an idempotencyKey outside the 1-128-char safe alphabet', () => {
        const ctx = keyedCtx();
        ctx.args.input.idempotencyKey = 'bad key with spaces!';
        assert.throws(() => request(ctx), /INVALID_INPUT: idempotencyKey must be 1-128 safe characters/);
    });
});

describe('create_campaign_fn response', () => {
    it('returns stashed created campaign item', () => {
        const campaignItem = {
            campaignId: 'CAMPAIGN#123',
            campaignName: 'Test',
        };
        const ctx = {
            stash: { createdCampaign: campaignItem },
        };

        const result = response(ctx);
        assert.deepStrictEqual(result, campaignItem);
    });

    it('throws error when ctx.error is present', () => {
        const ctx = {
            stash: {},
            error: { message: 'PutItem failed', type: 'DynamoDB:InternalServerError' },
        };

        assert.throws(
            () => response(ctx),
            /DynamoDB:InternalServerError: PutItem failed/
        );
    });
});
