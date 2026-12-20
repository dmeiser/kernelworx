import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './delete_campaign_fn.js';

describe('delete_campaign_fn request', () => {
  it('conditions DeleteItem on deletionPending being true', () => {
    const ctx = {
      stash: {
        campaign: {
          profileId: 'PROFILE#p1',
          campaignId: 'CAMPAIGN#c1',
        },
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
        ':deletionPending': true,
      },
    });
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
});
