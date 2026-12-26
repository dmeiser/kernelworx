import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './delete_campaign_fn.js';

describe('delete_campaign_fn request', () => {
  it('conditions DeleteItem on deletionPending matching the claim token', () => {
    const ctx = {
      stash: {
        campaign: {
          profileId: 'PROFILE#p1',
          campaignId: 'CAMPAIGN#c1',
        },
        claimToken: 'tok-abc123',
      },
    };

    const result = request(ctx);

    assert.strictEqual(result.operation, 'DeleteItem');
    assert.deepStrictEqual(result.condition, {
      expression: '#deletionPending = :deletionPending',
      expressionNames: {
        '#deletionPending': 'deletionPending',
      },
      expressionValues: {
        ':deletionPending': 'tok-abc123',
      },
    });
  });

  it('throws CONFLICT when claimToken is missing from stash', () => {
    const ctx = {
      stash: {
        campaign: {
          profileId: 'PROFILE#p1',
          campaignId: 'CAMPAIGN#c1',
        },
      },
    };

    assert.throws(
      () => request(ctx),
      (err) => {
        assert.strictEqual(err.message, 'CONFLICT: Campaign deletion claim is missing; retry deleteCampaign');
        return true;
      }
    );
  });

  it('returns a no-op GetItem when campaign is missing', () => {
    const ctx = {
      stash: {
        campaign: null,
      },
    };

    const result = request(ctx);

    assert.strictEqual(result.operation, 'GetItem');
    assert.strictEqual(ctx.stash.skipDelete, true);
  });
});

describe('delete_campaign_fn response', () => {
  it('returns true on success', () => {
    assert.strictEqual(response({ error: null }), true);
  });

  it('maps ConditionalCheckFailedException to CONFLICT', () => {
    assert.throws(
      () =>
        response({
          error: {
            type: 'DynamoDB:ConditionalCheckFailedException',
            message: 'The conditional request failed',
          },
        }),
      (err) => {
        assert.strictEqual(err.message, 'CONFLICT: Campaign deletion claim is missing; retry deleteCampaign');
        return true;
      }
    );
  });
});
