import { util } from '@aws-appsync/utils';
import { normalizeId } from './lib/ids.js';
import { PUBLIC_ORDER_UNAVAILABLE } from './lib/public_order.js';

export function request(ctx) {
    const input = ctx.args ? ctx.args.input : null;
    const rawCampaignId = input ? input.campaignId : null;
    const campaignId = normalizeId(rawCampaignId, 'CAMPAIGN#');

    if (!campaignId) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    ctx.stash.campaignId = campaignId;

    return {
        operation: 'Query',
        index: 'campaignId-index',
        query: {
            expression: 'campaignId = :campaignId',
            expressionValues: util.dynamodb.toMapValues({ ':campaignId': campaignId })
        },
        limit: 2
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }

    const items = (ctx.result && ctx.result.items) || [];
    if (items.length !== 1) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    const profileId = items[0].profileId;
    if (typeof profileId !== 'string' || profileId === '') {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    ctx.stash.profileId = profileId;

    return { located: true };
}
