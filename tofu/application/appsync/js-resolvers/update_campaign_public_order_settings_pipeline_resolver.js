import { util } from '@aws-appsync/utils';
import { composePublicOrderSettings, settingsCampaign } from './lib/public_settings.js';

export function request(ctx) {
    return {};
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return;
    }

    const written = ctx.prev ? ctx.prev.result : null;
    const campaign = written && typeof written === 'object' ? written : settingsCampaign(ctx);

    return composePublicOrderSettings(campaign, campaign ? campaign.publicOrders : null);
}
