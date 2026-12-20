import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const name = (ctx.args.name || '').trim();
    const accountId = ctx.identity.sub;
    
    if (!accountId) {
        util.error('Authentication required', 'UNAUTHORIZED');
    }
    
    if (!name) {
        util.error('Payment method name is required', 'INVALID_INPUT');
    }
    
    if (name.length > 50) {
        util.error('Payment method name must be 50 characters or less', 'INVALID_INPUT');
    }
    
    const nameLower = name.toLowerCase();
    if (nameLower === 'cash' || nameLower === 'check') {
        util.error(`Cannot create payment method: "${name}" is a reserved name`, 'INVALID_INPUT');
    }
    
    ctx.stash.paymentMethodName = name;
    ctx.stash.paymentMethodNameLower = nameLower;
    ctx.stash.accountId = accountId;
    
    const key = { accountId: normalizeIdOrPrefix(accountId, 'ACCOUNT#') };
    
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues(key),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const account = ctx.result || {};
    const existingMethods = (account.preferences && account.preferences.paymentMethods) || [];
    const nameLower = ctx.stash.paymentMethodNameLower;
    
    const duplicate = existingMethods.find(m => 
        m.name && m.name.toLowerCase() === nameLower
    );
    
    if (duplicate) {
        util.error(`Payment method "${ctx.stash.paymentMethodName}" already exists`, 'INVALID_INPUT');
    }
    
    ctx.stash.existingPaymentMethods = existingMethods;

    const readPreferences = account.preferences;
    ctx.stash.readPreferencesExisted = readPreferences !== undefined;
    if (ctx.stash.readPreferencesExisted) {
        ctx.stash.readPreferences = readPreferences;
    }

    return {};
}
