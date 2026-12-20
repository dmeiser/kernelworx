import { util } from '@aws-appsync/utils';
import { PUBLIC_ORDER_UNAVAILABLE } from './lib/public_order.js';

export function request(ctx) {
    const stash = ctx.stash || {};
    const profileId = stash.profileId;
    const ownerAccountId = stash.ownerAccountId;

    if (!profileId || !ownerAccountId) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ ownerAccountId: ownerAccountId, profileId: profileId }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }

    const profile = ctx.result;
    const stash = ctx.stash || {};
    if (
        !profile ||
        profile.ownerAccountId !== stash.ownerAccountId ||
        profile.profileId !== stash.profileId
    ) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    ctx.stash.sellerName = typeof profile.sellerName === 'string' ? profile.sellerName : '';

    return { confirmed: true };
}
