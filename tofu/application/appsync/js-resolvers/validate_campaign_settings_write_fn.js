import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import {
    campaignIsActive,
    getCampaignPublicSettings,
    settingsWriteIsEnforcing
} from './lib/public_settings.js';

// Separate step because APPSYNC_JS allows one datastore call per function.
export function request(ctx) {
    return getCampaignPublicSettings(ctx);
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return;
    }

    const campaign = ctx.result;
    if (!campaign) {
        util.error('Campaign not found', 'NOT_FOUND');
        return;
    }

    if (ctx.stash) {
        ctx.stash.publicSettingsCampaign = campaign;
    }

    if (campaignIsActive(campaign)) {
        if (!settingsWriteIsEnforcing(ctx)) {
            return campaign;
        }
        if (!campaign.catalogId) {
            util.error('Campaign has no catalog assigned', 'INVALID_INPUT');
            return;
        }
        if (ctx.stash) {
            ctx.stash.publicSettingsCatalogId = normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#');
        }
        return campaign;
    }

    if (settingsWriteIsEnforcing(ctx)) {
        util.error('Public orders can only be enabled on an active campaign', 'INVALID_INPUT');
        return;
    }

    return campaign;
}
