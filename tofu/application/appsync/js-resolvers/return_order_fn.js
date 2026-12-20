import { util } from '@aws-appsync/utils';

export function request(ctx) {
    return {};
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    if (ctx.stash.orderNotFound) {
        return null;
    }
    
    if (!ctx.stash.authorized) {
        return null;
    }
    
    const order = ctx.stash.order;

    return order;
}
