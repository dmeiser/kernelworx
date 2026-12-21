import { util, runtime } from '@aws-appsync/utils';
import { stripIdPrefix } from './lib/ids.js';
import { buildErrorInfo } from './lib/error_details.js';

function extractS3Key(qrCodeUrl) {
    if (!qrCodeUrl.startsWith('http')) {
        return qrCodeUrl;
    }
    const pathStart = qrCodeUrl.indexOf('/', 8);
    if (pathStart > 0) {
        return qrCodeUrl.substring(pathStart + 1);
    }
    return qrCodeUrl;
}

function toMethodList(prev) {
    if (prev == null) {
        return [];
    }
    return Array.isArray(prev) ? prev : [prev];
}

export function request(ctx) {
    const prev = ctx.prev.result;
    const single = prev != null && !Array.isArray(prev);
    const methods = toMethodList(prev);

    const s3Keys = [];
    for (const method of methods) {
        if (method && method.qrCodeUrl) {
            s3Keys.push(extractS3Key(method.qrCodeUrl));
        }
    }

    if (s3Keys.length === 0) {
        return runtime.earlyReturn(single ? methods[0] : methods);
    }

    let ownerAccountId = ctx.stash.ownerAccountId || ctx.identity.sub;
    ownerAccountId = stripIdPrefix(ownerAccountId, 'ACCOUNT#');

    return {
        operation: 'Invoke',
        payload: {
            s3Keys: s3Keys,
            ownerAccountId: ownerAccountId,
            profileId: ctx.stash.profileId || null,
            identity: ctx.identity,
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

    const prev = ctx.prev.result;
    const single = prev != null && !Array.isArray(prev);
    const methods = toMethodList(prev);
    const urlMap = ctx.result || {};

    const mapped = methods.map(method => {
        if (!method || !method.qrCodeUrl) {
            return method;
        }
        const s3Key = extractS3Key(method.qrCodeUrl);
        return { ...method, qrCodeUrl: urlMap[s3Key] || null };
    });

    return single ? mapped[0] : mapped;
}
