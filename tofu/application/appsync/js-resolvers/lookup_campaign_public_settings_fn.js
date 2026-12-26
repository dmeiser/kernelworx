import { util } from '@aws-appsync/utils';
import { getCampaignPublicSettings } from './lib/public_settings.js';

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
    return campaign;
}
