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
    
    const items = ctx.result.items || [];
    if (items.length === 0) {
        ctx.stash.campaignNotFound = true;
        ctx.stash.authorized = false;
        return null;
    }
    
    const campaign = items[0];
    ctx.stash.campaign = campaign;
    ctx.stash.profileId = campaign.profileId;
    
    return campaign;
}
