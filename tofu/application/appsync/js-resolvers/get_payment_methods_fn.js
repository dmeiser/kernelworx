import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const accountId = ctx.identity.sub;
    
    if (!accountId) {
        util.error('Authentication required', 'UNAUTHORIZED');
    }
    
    const key = {
        accountId: normalizeIdOrPrefix(accountId, 'ACCOUNT#')
    };
    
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
    const prefs = account.preferences || {};
    const paymentMethods = prefs.paymentMethods || [];
    
    ctx.stash.customPaymentMethods = paymentMethods;
    
    return paymentMethods;
}
