import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './ids.js';
import { denyCustodySaleOr } from './custody_sale.js';

export function stashCampaignForOrder(ctx, campaign) {
    if (campaign.isActive == null) {
        campaign.isActive = true;
    }

    if (!campaign.catalogId) {
        denyCustodySaleOr(ctx.stash, 'Campaign has no catalog assigned', 'INVALID_INPUT');
    }

    ctx.stash.campaign = campaign;
    ctx.stash.catalogId = normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#');

    return campaign;
}
