import { util } from '@aws-appsync/utils';
import { buildOrderLookupRequest } from './lib/order_lookup.js';

export function request(ctx) {
    return buildOrderLookupRequest(ctx.args.orderId);
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    let order = null;
    if (ctx.result && Array.isArray(ctx.result.items)) {
        order = ctx.result.items[0] || null;
    } else {
        order = ctx.result || null;
    }
    if (!order) {
        ctx.stash.orderNotFound = true;
        return null;
    }

    ctx.stash.order = order;

    ctx.stash.profileId = order.profileId;

    return order;
}
