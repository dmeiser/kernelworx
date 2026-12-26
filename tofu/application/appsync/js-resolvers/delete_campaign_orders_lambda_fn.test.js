import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './delete_campaign_orders_lambda_fn.js';

describe('delete_campaign_orders_lambda_fn request', () => {
  it('invokes the Lambda with the campaignId and caller identity', () => {
    const ctx = {
      stash: {
        campaign: {
          campaignId: 'CAMPAIGN#c1',
        },
      },
      identity: {
        sub: 'user-123',
      },
    };

    const result = request(ctx);

    assert.strictEqual(result.operation, 'Invoke');
    assert.strictEqual(result.payload.arguments.campaignId, 'CAMPAIGN#c1');
    assert.strictEqual(result.payload.identity.sub, 'user-123');
  });

  it('early-returns when campaign is missing', () => {
    const ctx = {
      stash: {
        campaign: null,
      },
    };

    const result = request(ctx);

    assert.deepStrictEqual(result, { deletedCount: 0 });
  });
});

describe('delete_campaign_orders_lambda_fn response', () => {
  it('aborts the pipeline when the handler returns a structured error', () => {
    const ctx = {
      stash: {},
      result: { __isError: true, errorCode: 'RESOURCE_BUSY', message: 'orders still processing' },
      error: null,
    };

    assert.throws(
      () => response(ctx),
      (err) => {
        assert.strictEqual(err.message, 'RESOURCE_BUSY: orders still processing');
        assert.deepStrictEqual(err.errorInfo, { errorCode: 'RESOURCE_BUSY' });
        return true;
      }
    );
    assert.strictEqual(ctx.stash.deletedOrdersCount, undefined);
  });

  it('aborts the pipeline with CONFLICT when Unit Campaign dependencies block deletion', () => {
    const ctx = {
      stash: {},
      result: {
        __isError: true,
        errorCode: 'CONFLICT',
        message: 'Cannot delete this Campaign: Scout Campaign is joined to Unit Campaign uc-1.',
      },
      error: null,
    };

    assert.throws(
      () => response(ctx),
      (err) => {
        assert.strictEqual(err.message, 'CONFLICT: Cannot delete this Campaign: Scout Campaign is joined to Unit Campaign uc-1.');
        assert.deepStrictEqual(err.errorInfo, { errorCode: 'CONFLICT' });
        return true;
      }
    );
    assert.strictEqual(ctx.stash.deletedOrdersCount, undefined);
  });

  it('forwards only authorized OPERATION_TOO_LARGE details on the delete path', () => {
    const ctx = {
      stash: {},
      result: {
        __isError: true,
        errorCode: 'CONFLICT',
        message: 'order history too large to delete',
        details: {
          subcode: 'OPERATION_TOO_LARGE',
          maxActions: 90,
          reduction: 'Split the operation',
          internalHint: 'secret-table',
        },
      },
      error: null,
    };

    assert.throws(
      () => response(ctx),
      (err) => {
        assert.strictEqual(err.message, 'CONFLICT: order history too large to delete');
        assert.deepStrictEqual(err.errorInfo, {
          errorCode: 'CONFLICT',
          details: { subcode: 'OPERATION_TOO_LARGE', maxActions: 90, reduction: 'Split the operation' },
        });
        return true;
      },
    );
  });

  it('returns the Lambda result and stashes the deleted count and claim token', () => {
    const ctx = {
      stash: {},
      result: { deletedCount: 42, claimToken: 'tok-xyz' },
      error: null,
    };

    const result = response(ctx);

    assert.deepStrictEqual(result, { deletedCount: 42, claimToken: 'tok-xyz' });
    assert.strictEqual(ctx.stash.deletedOrdersCount, 42);
    assert.strictEqual(ctx.stash.claimToken, 'tok-xyz');
  });
});
