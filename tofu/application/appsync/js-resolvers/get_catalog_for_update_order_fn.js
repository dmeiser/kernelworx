import { util } from '@aws-appsync/utils';

export function request(ctx) {
    if (!ctx.args.input.lineItems) {
        ctx.stash.skipCatalog = true;
        return {
        operation: 'Query',
        index: 'campaignId-index',
        query: {
            expression: 'campaignId = :campaignId',
            expressionValues: util.dynamodb.toMapValues({ ':campaignId': 'NOOP' })
        },
        limit: 1
        };
    }
    
    const order = ctx.stash.order;
    const campaignId = order.campaignId;
    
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
    if (ctx.stash.skipCatalog) {
        return null;
    }
    
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const items = ctx.result.items || [];
    if (items.length === 0) {
        util.error('Campaign not found', 'NOT_FOUND');
    }
    
    const campaign = items[0];
    const catalogId = campaign.catalogId;
    
    if (!catalogId) {
        util.error('Campaign does not have a catalog assigned', 'INVALID_INPUT');
    }
    
    ctx.stash.catalogId = catalogId;
    return campaign;
}
