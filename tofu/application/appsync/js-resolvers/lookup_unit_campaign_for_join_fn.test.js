import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './lookup_unit_campaign_for_join_fn.js';

const TARGET = {
    pk: 'UNIT_CAMPAIGN#uc-1',
    sk: 'METADATA',
    unitCampaignId: 'uc-1',
    catalogId: 'CATALOG#cat-private',
    joinCode: 'JOIN1234CODE5678',
    isActive: true,
    createdByAccountId: 'ACCOUNT#creator-1',
};

function ctxWithInput(input, result) {
    return {
        stash: {},
        args: { input },
        result: result === undefined ? TARGET : result,
    };
}

describe('lookup_unit_campaign_for_join_fn request', () => {
    it('runs a NOOP GetItem and marks skipped when neither join field is set', () => {
        const ctx = ctxWithInput({ catalogId: 'CATALOG#cat-1' }, null);
        const result = request(ctx);

        assert.strictEqual(result.operation, 'GetItem');
        assert.deepStrictEqual(result.key, { pk: 'UNIT_CAMPAIGN#NOOP', sk: 'METADATA' });
        assert.strictEqual(ctx.stash.unitCampaignJoinLookupSkipped, true);
        assert.strictEqual(response(ctx), null);
    });

    it('skips when sharedCampaignCode is present so shared campaign creation is unaffected', () => {
        const ctx = ctxWithInput(
            {
                sharedCampaignCode: 'SHARE-1',
                unitCampaignJoinId: 'uc-1',
                unitCampaignJoinCode: 'JOIN1234CODE5678',
            },
            null
        );
        request(ctx);

        assert.strictEqual(ctx.stash.unitCampaignJoinLookupSkipped, true);
        assert.strictEqual(response(ctx), null);
    });

    it('reads the Unit Campaign METADATA row consistently by normalized join id', () => {
        const ctx = ctxWithInput({
            unitCampaignJoinId: 'uc-1',
            unitCampaignJoinCode: 'JOIN1234CODE5678',
        });
        const result = request(ctx);

        assert.strictEqual(result.operation, 'GetItem');
        assert.deepStrictEqual(result.key, { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' });
        assert.strictEqual(result.consistentRead, true);
    });

    it('keeps prefixed unitCampaignJoinId as-is', () => {
        const ctx = ctxWithInput({
            unitCampaignJoinId: 'UNIT_CAMPAIGN#uc-1',
            unitCampaignJoinCode: 'JOIN1234CODE5678',
        });
        assert.deepStrictEqual(request(ctx).key, { pk: 'UNIT_CAMPAIGN#uc-1', sk: 'METADATA' });
    });
});

describe('lookup_unit_campaign_for_join_fn response', () => {
    it('stashes and returns the Unit Campaign when joinCode matches', () => {
        const ctx = ctxWithInput({
            unitCampaignJoinId: 'uc-1',
            unitCampaignJoinCode: 'JOIN1234CODE5678',
        });
        request(ctx);

        assert.deepStrictEqual(response(ctx), TARGET);
        assert.deepStrictEqual(ctx.stash.unitCampaignJoinTarget, TARGET);
    });

    it('rejects NOT_FOUND when the Unit Campaign row does not exist', () => {
        const ctx = ctxWithInput(
            { unitCampaignJoinId: 'uc-1', unitCampaignJoinCode: 'JOIN1234CODE5678' },
            null
        );
        request(ctx);

        assert.throws(() => response(ctx), /NOT_FOUND: Join code not found or no longer active/);
    });

    it('rejects NOT_FOUND when the Unit Campaign is inactive', () => {
        const ctx = ctxWithInput(
            { unitCampaignJoinId: 'uc-1', unitCampaignJoinCode: 'JOIN1234CODE5678' },
            { ...TARGET, isActive: false }
        );
        request(ctx);

        assert.throws(() => response(ctx), /NOT_FOUND: Join code not found or no longer active/);
    });

    it('rejects NOT_FOUND when isActive is missing (fail-closed)', () => {
        const { isActive, ...withoutActive } = TARGET;
        const ctx = ctxWithInput(
            { unitCampaignJoinId: 'uc-1', unitCampaignJoinCode: 'JOIN1234CODE5678' },
            withoutActive
        );
        request(ctx);

        assert.throws(() => response(ctx), /NOT_FOUND: Join code not found or no longer active/);
    });

    it('rejects NOT_FOUND when the supplied joinCode does not match the Unit Campaign', () => {
        const ctx = ctxWithInput({
            unitCampaignJoinId: 'uc-1',
            unitCampaignJoinCode: 'JOIN1234WRONG123',
        });
        request(ctx);

        assert.throws(() => response(ctx), /NOT_FOUND: Join code not found or no longer active/);
    });

    it('rejects NOT_FOUND when unitCampaignJoinId is missing alongside joinCode', () => {
        const ctx = ctxWithInput(
            { unitCampaignJoinCode: 'JOIN1234CODE5678' },
            TARGET
        );
        request(ctx);

        assert.throws(() => response(ctx), /NOT_FOUND: Join code not found or no longer active/);
    });

    it('rejects NOT_FOUND when the Unit Campaign has no catalogId', () => {
        const ctx = ctxWithInput(
            { unitCampaignJoinId: 'uc-1', unitCampaignJoinCode: 'JOIN1234CODE5678' },
            { ...TARGET, catalogId: '' }
        );
        request(ctx);

        assert.throws(() => response(ctx), /NOT_FOUND: Join code not found or no longer active/);
    });

    it('propagates ctx.error', () => {
        const ctx = ctxWithInput({ unitCampaignJoinId: 'uc-1', unitCampaignJoinCode: 'JOIN1234CODE5678' });
        request(ctx);
        ctx.error = { message: 'DynamoDB timeout', type: 'INTERNAL_ERROR' };

        assert.throws(() => response(ctx), /INTERNAL_ERROR: DynamoDB timeout/);
    });
});
