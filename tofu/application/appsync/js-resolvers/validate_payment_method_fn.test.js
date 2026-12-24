import { describe, it } from 'node:test';
import assert from 'node:assert';
import { request, response } from './validate_payment_method_fn.js';

describe('validate_payment_method_fn request', () => {
  it('rejects an explicit null paymentMethod (#506)', () => {
    const ctx = {
      args: { input: { paymentMethod: null } },
      stash: {}
    };
    assert.throws(
      () => request(ctx),
      /INVALID_INPUT: paymentMethod cannot be null; omit the field to keep the current value/
    );
  });

  it('skips validation when paymentMethod is undefined', () => {
    const ctx = {
      args: { input: {} },
      stash: {}
    };
    const req = request(ctx);
    assert.strictEqual(ctx.stash.skipPaymentMethodValidation, true);
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'NOOP' }
    });
  });

  it('skips validation when input object is missing', () => {
    const ctx = {
      args: {},
      stash: {}
    };
    const req = request(ctx);
    assert.strictEqual(ctx.stash.skipPaymentMethodValidation, true);
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'NOOP' }
    });
  });

  it('throws INVALID_INPUT when paymentMethod is empty string', () => {
    const ctx = {
      args: { input: { paymentMethod: '' } },
      stash: {}
    };
    assert.throws(
      () => request(ctx),
      /INVALID_INPUT: Payment method is required/
    );
  });

  it('skips DynamoDB query when paymentMethod is Cash (case-insensitive)', () => {
    for (const val of ['Cash', 'cash', 'CASH', 'CaSh']) {
      const ctx = {
        args: { input: { paymentMethod: val } },
        stash: {}
      };
      const req = request(ctx);
      assert.strictEqual(ctx.stash.skipPaymentMethodValidation, true);
      assert.deepStrictEqual(req, {
        operation: 'GetItem',
        key: { accountId: 'NOOP' }
      });
    }
  });

  it('skips DynamoDB query when paymentMethod is Check (case-insensitive)', () => {
    for (const val of ['Check', 'check', 'CHECK', 'cHeCk']) {
      const ctx = {
        args: { input: { paymentMethod: val } },
        stash: {}
      };
      const req = request(ctx);
      assert.strictEqual(ctx.stash.skipPaymentMethodValidation, true);
      assert.deepStrictEqual(req, {
        operation: 'GetItem',
        key: { accountId: 'NOOP' }
      });
    }
  });

  it('does not skip account validation for Other on a non-custody order, because other is a Unit builtin, not an account builtin (#WORK-662)', () => {
    // accounts may legitimately carry a custom method named 'Other'; RESERVED_NAMES
    // in src/utils/payment_methods.py is only {cash, check}, so 'Other' must not
    // skip the account lookup on non-custody callers.
    for (const val of ['Other', 'other', 'OTHER', 'oThEr']) {
      const ctx = {
        args: { input: { paymentMethod: val } },
        stash: { profileOwner: 'user-123' }
      };
      const req = request(ctx);
      assert.strictEqual(ctx.stash.skipPaymentMethodValidation, undefined);
      assert.strictEqual(ctx.stash.paymentMethodToValidate, val);
      assert.deepStrictEqual(req, {
        operation: 'GetItem',
        key: { accountId: 'ACCOUNT#user-123' },
        consistentRead: true
      });
    }
    // with no owner in the stash it fails closed instead of silently skipping
    const ctx = {
      args: { input: { paymentMethod: 'Other' } },
      stash: {}
    };
    assert.throws(
      () => request(ctx),
      /INVALID_INPUT: Owner account ID not found in pipeline context/
    );
    assert.strictEqual(ctx.stash.skipPaymentMethodValidation, undefined);
  });

  it('generates DynamoDB GetItem request with ACCOUNT# prefix for custom payment method using profileOwner', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Venmo' } },
      stash: { profileOwner: 'user-123' }
    };
    const req = request(ctx);
    assert.strictEqual(ctx.stash.paymentMethodToValidate, 'Venmo');
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'ACCOUNT#user-123' },
      consistentRead: true
    });
  });

  it('preserves existing ACCOUNT# prefix on profileOwner', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Venmo' } },
      stash: { profileOwner: 'ACCOUNT#user-123' }
    };
    const req = request(ctx);
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'ACCOUNT#user-123' },
      consistentRead: true
    });
  });

  it('extracts owner from profile.ownerAccountId in stash', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Venmo' } },
      stash: { profile: { ownerAccountId: 'user-456' } }
    };
    const req = request(ctx);
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'ACCOUNT#user-456' },
      consistentRead: true
    });
  });

  it('extracts owner from ownerAccountId directly in stash', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Venmo' } },
      stash: { ownerAccountId: 'user-789' }
    };
    const req = request(ctx);
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'ACCOUNT#user-789' },
      consistentRead: true
    });
  });

  it('throws INVALID_INPUT when owner account ID is missing from stash', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Venmo' } },
      stash: {}
    };
    assert.throws(
      () => request(ctx),
      /INVALID_INPUT: Owner account ID not found in pipeline context/
    );
  });

  it('custody sale without profile WRITE never reads the Scout parent account, even when stash names it (#WORK-662)', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Unit Card Reader' } },
      stash: {
        profileOwner: 'parent-account-999',
        custodySaleRead: { unitCampaignId: 'uc-1', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1' },
        profileWriteAuthorized: false,
        unitPaymentMethodLookup: true
      }
    };
    const req = request(ctx);
    assert.strictEqual(ctx.stash.unitPaymentMethodToValidate, 'Unit Card Reader');
    assert.strictEqual(ctx.stash.paymentMethodToValidate, undefined);
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'NOOP' }
    });
  });

  it('custody sale fails closed with FORBIDDEN when the guard never ran the Unit lookup (#WORK-662)', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Venmo' } },
      stash: {
        profileOwner: 'parent-account-999',
        custodySaleRead: { unitCampaignId: 'uc-1', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1' },
        profileWriteAuthorized: false
      }
    };
    assert.throws(
      () => request(ctx),
      /FORBIDDEN: Custody-sale payment validation requires the Unit payment-method lookup from the membership guard/
    );
    assert.strictEqual(ctx.stash.unitPaymentMethodToValidate, undefined);
    assert.strictEqual(ctx.stash.paymentMethodToValidate, undefined);
  });

  it('custody sale with profile WRITE still reads the owner account (#WORK-662)', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Venmo' } },
      stash: {
        profileOwner: 'user-123',
        custodySaleRead: { unitCampaignId: 'uc-1', profileId: 'PROFILE#p1', idempotencyKey: 'sale-1' },
        profileWriteAuthorized: true
      }
    };
    const req = request(ctx);
    assert.strictEqual(ctx.stash.unitPaymentMethodToValidate, undefined);
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'ACCOUNT#user-123' },
      consistentRead: true
    });
  });

  it('non-custody order without stash profile WRITE falls through to the owner-account read (#WORK-662)', () => {
    const ctx = {
      args: { input: { paymentMethod: 'Venmo' } },
      stash: { profileOwner: 'user-123' }
    };
    const req = request(ctx);
    assert.deepStrictEqual(req, {
      operation: 'GetItem',
      key: { accountId: 'ACCOUNT#user-123' },
      consistentRead: true
    });
  });
});

describe('validate_payment_method_fn response', () => {
  it('returns prev.result when validation was skipped', () => {
    const ctx = {
      stash: { skipPaymentMethodValidation: true },
      prev: { result: { orderId: 'ord-123', status: 'CONFIRMED' } }
    };
    const res = response(ctx);
    assert.deepStrictEqual(res, { orderId: 'ord-123', status: 'CONFIRMED' });
  });

  it('throws error when ctx.error is present', () => {
    const ctx = {
      error: { message: 'Internal error', type: 'DynamoDB:InternalServerError' }
    };
    assert.throws(
      () => response(ctx),
      /DynamoDB:InternalServerError: Internal error/
    );
  });

  it('throws NOT_FOUND when owner account is not found in DynamoDB', () => {
    const ctx = {
      stash: { paymentMethodToValidate: 'Venmo' },
      result: null
    };
    assert.throws(
      () => response(ctx),
      /NOT_FOUND: Owner account not found/
    );
  });

  it('returns prev.result when custom payment method exists in preferences (case-insensitive match)', () => {
    const ctx = {
      stash: { paymentMethodToValidate: 'Venmo' },
      result: {
        preferences: {
          paymentMethods: [
            { name: 'paypal' },
            { name: 'VENMO' },
            { name: 'zelle' }
          ]
        }
      },
      prev: { result: { orderId: 'ord-456' } }
    };
    const res = response(ctx);
    assert.deepStrictEqual(res, { orderId: 'ord-456' });
  });

  it('throws INVALID_INPUT when custom payment method does not exist in preferences', () => {
    const ctx = {
      stash: { paymentMethodToValidate: 'ApplePay' },
      result: {
        preferences: {
          paymentMethods: [
            { name: 'Venmo' }
          ]
        }
      },
      prev: { result: { orderId: 'ord-456' } }
    };
    assert.throws(
      () => response(ctx),
      /INVALID_INPUT: Payment method 'ApplePay' does not exist for this account/
    );
  });

  it('throws INVALID_INPUT when preferences has no paymentMethods array', () => {
    const ctx = {
      stash: { paymentMethodToValidate: 'Venmo' },
      result: {
        preferences: {}
      }
    };
    assert.throws(
      () => response(ctx),
      /INVALID_INPUT: Payment method 'Venmo' does not exist for this account/
    );
  });

  it('throws INVALID_INPUT when account has no preferences object', () => {
    const ctx = {
      stash: { paymentMethodToValidate: 'Venmo' },
      result: {}
    };
    assert.throws(
      () => response(ctx),
      /INVALID_INPUT: Payment method 'Venmo' does not exist for this account/
    );
  });

  it('custody sale accepts an active Unit payment method without consulting the parent account (#WORK-662)', () => {
    const ctx = {
      stash: {
        unitPaymentMethodToValidate: 'Unit Card Reader',
        unitPaymentMethodRow: { pk: 'UNIT#pack-1', sk: 'PAYMENT#unit card reader', isActive: true }
      },
      result: null,
      prev: { result: { orderId: 'ord-662' } }
    };
    const res = response(ctx);
    assert.deepStrictEqual(res, { orderId: 'ord-662' });
  });

  it('custody sale rejects a name the Unit has no payment row for, with no parent-account wording (#WORK-662)', () => {
    const ctx = {
      stash: {
        unitPaymentMethodToValidate: 'Parents Private Method',
        unitPaymentMethodRow: null
      },
      result: null,
      prev: { result: { orderId: 'ord-662' } }
    };
    assert.throws(
      () => response(ctx),
      /INVALID_INPUT: Payment method 'Parents Private Method' is not an available payment method for this Unit/
    );
  });

  it('custody sale fails closed when the guard stashed no payment row at all (#WORK-662)', () => {
    const ctx = {
      stash: { unitPaymentMethodToValidate: 'Venmo' },
      result: null,
      prev: { result: { orderId: 'ord-662' } }
    };
    assert.throws(
      () => response(ctx),
      /INVALID_INPUT: Payment method 'Venmo' is not an available payment method for this Unit/
    );
  });

  it('custody sale rejects a deactivated Unit payment method (#WORK-662)', () => {
    const ctx = {
      stash: {
        unitPaymentMethodToValidate: 'Old Method',
        unitPaymentMethodRow: { pk: 'UNIT#pack-1', sk: 'PAYMENT#old method', isActive: false }
      },
      result: null,
      prev: { result: { orderId: 'ord-662' } }
    };
    assert.throws(
      () => response(ctx),
      /INVALID_INPUT: Payment method 'Old Method' is not an available payment method for this Unit/
    );
  });
});
