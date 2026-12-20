import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const located = (ctx.stash || {}).campaign;
    if (!located || !located.profileId || !located.campaignId) {
        util.error('Campaign not found', 'NOT_FOUND');
    }
    return {
        operation: 'GetItem',
        // `+ ''` instead of String(): APPSYNC_JS rejects String() (ADR-0007).
        key: util.dynamodb.toMapValues({
            profileId: located.profileId + '',
            campaignId: located.campaignId + ''
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    if (!ctx.result) {
        util.error('Campaign not found', 'NOT_FOUND');
    }
    const campaign = ctx.result;
    if (campaign.isActive == null) {
        campaign.isActive = true;
    }
    if (!campaign.catalogId) {
        util.error('Campaign has no catalog assigned', 'INVALID_INPUT');
    }
    ctx.stash.campaign = campaign;
    ctx.stash.catalogId = normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#');
    ctx.stash.campaignId = campaign.campaignId + '';
    return campaign;
}
