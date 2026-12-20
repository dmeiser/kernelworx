import { util, runtime } from '@aws-appsync/utils';

export function request(ctx) {
    const prevResult = ctx.prev ? ctx.prev.result : undefined;
    if (prevResult !== undefined && prevResult !== null) {
        return runtime.earlyReturn(prevResult);
    }
    if (!ctx.source || !ctx.source.catalogId) {
        return runtime.earlyReturn(null);
    }
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ catalogId: ctx.source.catalogId })
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    if (!ctx.result || ctx.result.isDeleted == true) {
        return null;
    }
    return ctx.result;
}
