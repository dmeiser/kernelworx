import { util, runtime } from '@aws-appsync/utils';
import { normalizeId } from './lib/ids.js';
import { currentUnitCampaignId } from './lib/order_origin.js';

export function request(ctx) {
    const rawCampaignId = ctx.source ? ctx.source.campaignId : null;
    const campaignId = normalizeId(rawCampaignId, 'CAMPAIGN#');
    if (campaignId === null) {
        return runtime.earlyReturn(null);
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            pk: 'SCOUT_CAMPAIGN#' + campaignId,
            sk: 'MEMBERSHIP_GUARD'
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    return currentUnitCampaignId(ctx.result);
}
