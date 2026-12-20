import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const DEFAULT_PAGE_LIMIT = 50;
const MAX_PAGE_LIMIT = 100;

function effectiveLimit(requestedLimit) {
    if (typeof requestedLimit === 'number' && Number.isFinite(requestedLimit) && requestedLimit > 0) {
        return Math.min(requestedLimit, MAX_PAGE_LIMIT);
    }
    return DEFAULT_PAGE_LIMIT;
}

export function request(ctx) {
    const accountId = normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#');

    const request = {
        operation: 'Query',
        index: null,
        query: {
            expression: 'ownerAccountId = :accountId',
            expressionValues: {
                ':accountId': { S: accountId }
            }
        },
        limit: effectiveLimit(ctx.args.limit)
    };
    if (ctx.args.nextToken) {
        request.nextToken = ctx.args.nextToken;
    }

    return request;
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const items = ctx.result.items || [];

    const validItems = items.filter(item => item.createdAt);

    return {
        profiles: validItems.map(item => ({
            ...item,
            isOwner: true,
            permissions: ["READ", "WRITE"]
        })),
        nextToken: ctx.result.nextToken || null
    };
}
