import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const MAX_PAGE_LIMIT = 100;

export function request(ctx) {
    if (ctx.stash.campaignNotFound || !ctx.stash.authorized) {
        return {
        operation: 'Query',
        query: {
            expression: 'campaignId = :campaignId',
            expressionValues: util.dynamodb.toMapValues({ 
                ':campaignId': 'NONEXISTENT'
            })
        }
        };
    }
    
    const campaignId = normalizeIdOrPrefix(ctx.args.campaignId, 'CAMPAIGN#');
    const request = {
        operation: 'Query',
        query: {
        expression: 'campaignId = :campaignId',
        expressionValues: util.dynamodb.toMapValues({ 
            ':campaignId': campaignId
        })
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
    
    const orders = ctx.result.items || [];
    return {
        orders,
        nextToken: ctx.result.nextToken || null
    };
}
