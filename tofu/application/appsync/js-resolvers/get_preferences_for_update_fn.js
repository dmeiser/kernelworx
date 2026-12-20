import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const accountId = normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#');

    return {
        operation: 'GetItem',
        consistentRead: true,
        key: util.dynamodb.toMapValues({ accountId })
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const account = ctx.result || {};
    const readPreferences = account.preferences;
    ctx.stash.readPreferencesExisted = readPreferences !== undefined;
    if (ctx.stash.readPreferencesExisted) {
        ctx.stash.readPreferences = readPreferences;
    }

    return ctx.result;
}
