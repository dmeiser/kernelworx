import { util } from '@aws-appsync/utils';
import { requestCampaignId } from './lib/public_settings.js';

export function request(ctx) {
    const campaignId = requestCampaignId(ctx);
    if (!campaignId) {
        util.error('campaignId is required', 'INVALID_INPUT');
        return;
    }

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
        return;
    }

    const items = ctx.result && ctx.result.items ? ctx.result.items : [];
    if (items.length === 0) {
        util.error('Campaign not found', 'NOT_FOUND');
        return;
    }

    const campaign = items[0];
    if (!campaign.profileId) {
        util.error('Campaign not found', 'NOT_FOUND');
        return;
    }

    if (ctx.stash) {
        ctx.stash.campaign = campaign;
    }
    return campaign;
}
