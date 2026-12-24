import { util } from '@aws-appsync/utils';
import { normalizeId, normalizeIdOrPrefix } from './lib/ids.js';
import {
    MODE_CONSUME_SCOUT_CUSTODY,
    denyCustodySaleOr,
    idempotencyKeyFor,
    parseFulfillmentMode
} from './lib/custody_sale.js';
import { stashCampaignForOrder } from './lib/order_campaign.js';

export function request(ctx) {
    const input = (ctx.args && ctx.args.input) || {};
    const mode = parseFulfillmentMode(input);
    if (mode === MODE_CONSUME_SCOUT_CUSTODY) {
        idempotencyKeyFor(mode, input);
        const claims = ctx.identity && ctx.identity.claims ? ctx.identity.claims : null;
        const actorId = claims && typeof claims.sub === 'string' && claims.sub !== '' ? claims.sub : null;
        if (actorId === null) {
            util.error('A signed-in account is required to place a custody sale', 'UNAUTHORIZED');
        }
    }
    const campaignId = normalizeIdOrPrefix(input.campaignId, 'CAMPAIGN#');
    return {
        operation: 'Query',
        index: 'campaignId-index',
        query: {
        expression: 'campaignId = :campaignId',
        expressionValues: util.dynamodb.toMapValues({ ':campaignId': campaignId })
        },
        limit: 1
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const items = ctx.result.items || [];
    if (items.length === 0) {
        denyCustodySaleOr(ctx.stash, 'Campaign not found', 'NOT_FOUND');
    }

    const campaign = items[0];

    if (ctx.stash && ctx.stash.profileWriteAuthorized === false) {
        const requestedProfileIdRaw =
            (ctx.args && ctx.args.input && ctx.args.input.profileId) ||
            ctx.stash.profileId;
        const requestedProfileId = normalizeId(requestedProfileIdRaw, 'PROFILE#');
        if (!campaign.campaignId || !campaign.profileId) {
            denyCustodySaleOr(ctx.stash, 'Campaign not found', 'NOT_FOUND');
        }
        if (requestedProfileId && normalizeId(campaign.profileId, 'PROFILE#') !== requestedProfileId) {
            denyCustodySaleOr(ctx.stash, 'Campaign does not belong to the specified profile', 'FORBIDDEN');
        }
    }

    return stashCampaignForOrder(ctx, campaign);
}
