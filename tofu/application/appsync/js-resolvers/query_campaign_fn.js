import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const campaignId = normalizeIdOrPrefix(ctx.args.campaignId, 'CAMPAIGN#');
    return {
        operation: 'Query',
        index: 'campaignId-index',
        query: {
        expression: 'campaignId = :campaignId',
        expressionValues: util.dynamodb.toMapValues({ ':campaignId': campaignId })
        },
        limit: 1
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    if (!ctx.result || !ctx.result.items || ctx.result.items.length === 0) {
        ctx.stash.campaignNotFound = true;
        return null;
    }
    
    const campaign = ctx.result.items[0];
    ctx.stash.campaign = campaign;
    
    return campaign;
}
