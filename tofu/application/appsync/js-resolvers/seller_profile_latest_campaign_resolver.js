import { util, runtime } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    if (ctx.source.latestCampaign) {
        return runtime.earlyReturn(ctx.source.latestCampaign);
    }

    const profileId = ctx.source.profileId;
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');

    const latestCampaignId = ctx.source.latestCampaignId;
    if (latestCampaignId) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({
                profileId: dbProfileId,
                campaignId: latestCampaignId,
            }),
        };
    }

    return {
        operation: 'Query',
        index: 'profileId-createdAt-index',
        query: {
            expression: 'profileId = :profileId',
            expressionValues: util.dynamodb.toMapValues({ ':profileId': dbProfileId })
        },
        filter: {
            expression: 'isActive = :isActive OR attribute_not_exists(isActive)',
            expressionValues: util.dynamodb.toMapValues({ ':isActive': true })
        },
        scanIndexForward: false
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (ctx.source.latestCampaignId) {
        const campaign = ctx.result;
        if (!campaign || campaign.isActive === false) {
            return null;
        }
        if (campaign.isActive == null) {
            campaign.isActive = true;
        }
        return campaign;
    }

    const items = ctx.result.items || [];
    if (items.length === 0) {
        return null;
    }

    const campaign = items[0];

    if (campaign.isActive == null) {
        campaign.isActive = true;
    }

    return campaign;
}
