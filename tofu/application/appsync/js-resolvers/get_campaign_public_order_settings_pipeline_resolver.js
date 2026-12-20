import { util } from '@aws-appsync/utils';
import { composePublicOrderSettings, settingsCampaign, storedPublicOrders } from './lib/public_settings.js';

export function request(ctx) {
    return {};
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return;
    }

    return composePublicOrderSettings(settingsCampaign(ctx), storedPublicOrders(ctx));
}
