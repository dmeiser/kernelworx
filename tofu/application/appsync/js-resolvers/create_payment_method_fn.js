import { buildPaymentMethodWrite, mapPaymentMethodWriteError } from './lib/prefs_optimistic_lock.js';

export function request(ctx) {
    const accountId = ctx.stash.accountId;
    const methodName = ctx.stash.paymentMethodName;
    const existingMethods = ctx.stash.existingPaymentMethods || [];
    const readPreferencesExisted = ctx.stash.readPreferencesExisted === true;
    const readPreferences = ctx.stash.readPreferences;

    const newMethod = {
        name: methodName,
        qrCodeUrl: null
    };
    const updatedMethods = [...existingMethods, newMethod];

    return buildPaymentMethodWrite(accountId, readPreferencesExisted, readPreferences, updatedMethods);
}

export function response(ctx) {
    mapPaymentMethodWriteError(ctx);

    return {
        name: ctx.stash.paymentMethodName,
        qrCodeUrl: null
    };
}
