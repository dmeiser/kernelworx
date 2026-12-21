import { util } from '@aws-appsync/utils';
import { buildErrorInfo } from './lib/error_details.js';

export function request(ctx) {
    return {
        operation: 'Invoke',
        payload: {
            arguments: ctx.args,
            identity: ctx.identity,
            stash: ctx.stash,
        },
    };
}

export function response(ctx) {
    if (ctx.result && ctx.result.__isError) {
        util.error(ctx.result.message, ctx.result.errorCode, null, buildErrorInfo(ctx.result));
    }
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    return ctx.result;
}
