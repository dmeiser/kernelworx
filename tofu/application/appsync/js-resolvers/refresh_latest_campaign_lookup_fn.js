import { util, runtime } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const campaign = ctx.stash && ctx.stash.campaign;
    const fieldName = ctx.info && ctx.info.fieldName;

    let shouldRefresh = false;
    if (fieldName === 'deleteCampaign') {
        shouldRefresh = !!campaign;
    } else if (fieldName === 'updateCampaign') {
        const input = (ctx.args && ctx.args.input) || {};
        shouldRefresh = !!campaign && input.isActive !== undefined;
    }

    if (!shouldRefresh) {
        return runtime.earlyReturn(ctx.prev.result);
    }

    const rawProfileId = campaign.profileId;
    const dbProfileId = normalizeIdOrPrefix(rawProfileId, 'PROFILE#');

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

    const items = (ctx.result && ctx.result.items) || [];
    const campaign = ctx.stash.campaign;
    const fieldName = ctx.info && ctx.info.fieldName;
    const input = (ctx.args && ctx.args.input) || {};
    const targetCampaignId = (campaign && campaign.campaignId) || null;

    let liveItems = items;
    if (targetCampaignId && fieldName !== 'updateCampaign') {
        liveItems = liveItems.filter(item => item && item.campaignId !== targetCampaignId);
    } else if (targetCampaignId && input.isActive === false) {
        liveItems = liveItems.filter(item => item && item.campaignId !== targetCampaignId);
    } else if (targetCampaignId && input.isActive === true) {
        const present = liveItems.some(item => item && item.campaignId === targetCampaignId);
        if (!present) {
            liveItems = liveItems.concat([{ ...campaign, isActive: true }]);
        }
    }

    let newest = null;
    for (const item of liveItems) {
        if (item && (!newest || (item.createdAt || '') > (newest.createdAt || ''))) {
            newest = item;
        }
    }
    ctx.stash.latestActiveCampaignId = newest ? newest.campaignId : null;
    ctx.stash.latestActiveCampaignResolved = true;

    return ctx.prev.result;
}
