import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const campaignId = normalizeIdOrPrefix(ctx.args.input.campaignId, 'CAMPAIGN#');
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
        util.error('Campaign not found', 'NOT_FOUND');
    }
    
    const campaign = items[0];
    
    if (campaign.isActive == null) {
        campaign.isActive = true;
    }
    
    if (!campaign.catalogId) {
        util.error('Campaign has no catalog assigned', 'INVALID_INPUT');
    }

    const rawCatalogId = campaign.catalogId;
    const normalizedCatalogId = normalizeIdOrPrefix(rawCatalogId, 'CATALOG#');

    ctx.stash.campaign = campaign;
    ctx.stash.catalogId = normalizedCatalogId;

    return campaign;
}
