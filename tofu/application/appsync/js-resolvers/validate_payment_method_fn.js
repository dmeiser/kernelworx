import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import { isBuiltinUnitPaymentName, isAccountReservedPaymentName } from './lib/custody_sale.js';

function noopRequest() {
  return {
    operation: 'GetItem',
    key: util.dynamodb.toMapValues({ accountId: 'NOOP' })
  };
}

export function request(ctx) {
  const input = ctx.args && ctx.args.input;

  // APPSYNC_JS may deliver omitted nullable input fields as null.
  if (input && Object.hasOwn(input, 'paymentMethod') && input.paymentMethod === null) {
    util.error('paymentMethod cannot be null; omit the field to keep the current value', 'INVALID_INPUT');
  }

  const paymentMethod = (input && input.paymentMethod !== undefined)
    ? input.paymentMethod
    : null;

  if (paymentMethod === null) {
    ctx.stash.skipPaymentMethodValidation = true;
    return noopRequest();
  }

  if (paymentMethod === '') {
    util.error('Payment method is required', 'INVALID_INPUT');
  }

  // Account-scope builtins (RESERVED_NAMES in src/utils/payment_methods.py) are
  // only cash and check. 'other' is a Unit builtin, not an account builtin, so
  // it must not skip account validation here — accounts may carry a custom
  // method named 'Other'.
  if (isAccountReservedPaymentName(paymentMethod)) {
    ctx.stash.skipPaymentMethodValidation = true;
    return noopRequest();
  }

  // WORK-662: a custody sale authorized by Unit Admin grant (not profile WRITE) validates
  // against the Unit's payment methods, never the Scout parent's personal account.
  if (ctx.stash.custodySaleRead != null && ctx.stash.profileWriteAuthorized !== true) {
    // 'other' is a Unit builtin (BUILTIN_PAYMENT_METHODS); the guard's lookup
    // returns null for builtins, so skip validation rather than fail closed.
    if (isBuiltinUnitPaymentName(paymentMethod)) {
      ctx.stash.skipPaymentMethodValidation = true;
      return noopRequest();
    }
    // The guard ran the PAYMENT# lookup only when it stashed this flag; without it the
    // Unit row is unknown, and falling through would read the parent's personal account.
    if (ctx.stash.unitPaymentMethodLookup !== true) {
      util.error('Custody-sale payment validation requires the Unit payment-method lookup from the membership guard', 'FORBIDDEN');
    }
    ctx.stash.unitPaymentMethodToValidate = paymentMethod;
    return noopRequest();
  }

  const rawOwner = ctx.stash.profileOwner ||
    (ctx.stash.profile && ctx.stash.profile.ownerAccountId) ||
    ctx.stash.ownerAccountId;

  if (!rawOwner) {
    util.error('Owner account ID not found in pipeline context', 'INVALID_INPUT');
  }

  const accountId = normalizeIdOrPrefix(rawOwner, 'ACCOUNT#');
  ctx.stash.paymentMethodToValidate = paymentMethod;

  return {
    operation: 'GetItem',
    key: util.dynamodb.toMapValues({ accountId: accountId }),
    consistentRead: true
  };
}

export function response(ctx) {
  if (ctx.stash && ctx.stash.skipPaymentMethodValidation) {
    return ctx.prev ? ctx.prev.result : null;
  }

  if (ctx.error) {
    util.error(ctx.error.message, ctx.error.type);
  }

  if (ctx.stash && ctx.stash.unitPaymentMethodToValidate != null) {
    const row = ctx.stash.unitPaymentMethodRow;
    if (!row || row.isActive === false) {
      util.error("Payment method '" + ctx.stash.unitPaymentMethodToValidate + "' is not an available payment method for this Unit", 'INVALID_INPUT');
    }
    return ctx.prev ? ctx.prev.result : null;
  }

  if (!ctx.result) {
    util.error('Owner account not found', 'NOT_FOUND');
  }

  const paymentMethods = (ctx.result.preferences && ctx.result.preferences.paymentMethods) || [];
  const target = ctx.stash.paymentMethodToValidate.toLowerCase();
  const found = paymentMethods.some(m => m.name && m.name.toLowerCase() === target);

  if (!found) {
    util.error("Payment method '" + ctx.stash.paymentMethodToValidate + "' does not exist for this account", 'INVALID_INPUT');
  }

  return ctx.prev ? ctx.prev.result : null;
}
