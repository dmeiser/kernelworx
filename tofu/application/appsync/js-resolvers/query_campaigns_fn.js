import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const MAX_PAGE_LIMIT = 100;

export function request(ctx) {
    if (!ctx.stash.authorized || ctx.stash.profileNotFound) {
        return {
        operation: 'Query',
        query: {
            expression: 'profileId = :profileId AND campaignId = :campaignId',
            expressionValues: util.dynamodb.toMapValues({ ':profileId': 'NOOP', ':campaignId': 'NOOP' })
        },
        limit: 1
        };
    }
    
    const profileId = ctx.args.profileId;
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');
    const request = {
        operation: 'Query',
        query: {
            expression: 'profileId = :profileId',
            expressionValues: util.dynamodb.toMapValues({ ':profileId': dbProfileId })
        }
    };

    const limit = ctx.args.limit;
    if (typeof limit === 'number' && limit > 0) {
        request.limit = Math.min(limit, MAX_PAGE_LIMIT);
    }
    if (ctx.args.nextToken) {
        request.nextToken = ctx.args.nextToken;
    }

    return request;
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    if (!ctx.stash.authorized || ctx.stash.profileNotFound) {
        return { campaigns: [], nextToken: null };
    }

    const items = ctx.result.items || [];
    for (const item of items) {
        if (item.isActive == null) {
            item.isActive = true;
        }
    }

    return {
        campaigns: items,
        nextToken: ctx.result.nextToken || null
    };
}
