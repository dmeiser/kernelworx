import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './ids.js';

export function stashCampaignForOrder(ctx, campaign) {
    if (campaign.isActive == null) {
        campaign.isActive = true;
    }

    if (!campaign.catalogId) {
        util.error('Campaign has no catalog assigned', 'INVALID_INPUT');
    }

    ctx.stash.campaign = campaign;
    ctx.stash.catalogId = normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#');

    return campaign;
}
