import { util } from '@aws-appsync/utils';

// At AppSync's 10-function cap (ADR-0008).
export function request(ctx) {
    return {};
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }

    const receipt = ctx.prev ? ctx.prev.result : null;
    if (!receipt || typeof receipt.orderId !== 'string') {
        util.error('Order could not be placed', 'INTERNAL_ERROR');
        return null;
    }

    return receipt;
}
