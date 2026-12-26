import { util } from '@aws-appsync/utils';

export function request(ctx) {
    const ownerAccountId = ctx.stash.ownerAccountId;
    
    if (!ownerAccountId) {
        util.error('Owner account ID not found', 'INTERNAL_ERROR');
    }
    
    const key = { accountId: ownerAccountId };
    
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
    ctx.stash.customPaymentMethods = (account.preferences && account.preferences.paymentMethods) || [];
    
    return ctx.stash.customPaymentMethods;
}
