import { util } from '@aws-appsync/utils';

export function request(ctx) {
    return {
        operation: 'Invoke',
        payload: {
            arguments: ctx.arguments,
            identity: ctx.identity,
            info: ctx.info,
            stash: ctx.stash,
            requestId: ctx.request?.headers?.['x-amzn-requestid'],
        }
    };
}

const AUTHORIZED_ERROR_DETAILS = {
    CONFLICT: {
        OPERATION_TOO_LARGE: ['subcode', 'plannedActions', 'maxActions', 'reduction'],
        DUPLICATE_PAYMENT_METHOD_NAME: ['subcode'],
        PAYMENT_METHOD_LIMIT_REACHED: ['subcode'],
    },
    INVALID_INPUT: {
        DUPLICATE_UNIT_METADATA: ['subcode'],
    },
};

function buildErrorInfo(result) {
    const errorInfo = { errorCode: result.errorCode };
    const details = result.details;
    if (!details || typeof details !== 'object') {
        return errorInfo;
    }
    const byCode = AUTHORIZED_ERROR_DETAILS[result.errorCode];
    const allowedKeys = byCode && typeof details.subcode === 'string' ? byCode[details.subcode] : null;
    if (!allowedKeys) {
        return errorInfo;
    }
    const safeDetails = {};
    for (const key of allowedKeys) {
        if (details[key] !== undefined && details[key] !== null) {
            safeDetails[key] = details[key];
        }
    }
    errorInfo.details = safeDetails;
    return errorInfo;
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
