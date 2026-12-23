import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import {
    PUBLIC_METHOD_UNAVAILABLE,
    PUBLIC_ORDER_CAP,
    PUBLIC_ORDER_UNAVAILABLE,
    validateAndMapPublicOrderInput
} from './lib/public_order.js';
import { campaignIsActive } from './lib/public_settings.js';

// APPSYNC_JS has no hmac.compare_digest.
export function request(ctx) {
    const profileId = ctx.stash ? ctx.stash.profileId : null;
    const campaignId = ctx.stash ? ctx.stash.campaignId : null;

    if (!profileId || !campaignId) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ profileId: profileId, campaignId: campaignId }),
        consistentRead: true
    };
}

function tokenMatches(blob, submittedToken) {
    if (!blob || blob.enabled !== true) {
        return false;
    }
    const stored = blob.token;
    return typeof stored === 'string' && stored !== '' && typeof submittedToken === 'string'
        && submittedToken !== '' && submittedToken === stored;
}

function allowlistCovers(blob, paymentMethod) {
    const allowed = blob && Array.isArray(blob.allowedPaymentMethods) ? blob.allowedPaymentMethods : [];
    const target = paymentMethod.toLowerCase();
    for (const name of allowed) {
        if (typeof name === 'string' && name.trim().toLowerCase() === target) {
            return true;
        }
    }
    return false;
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }

    const campaign = ctx.result;
    if (!campaign) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    const blob = campaign.publicOrders ? campaign.publicOrders : null;
    const input = ctx.args ? ctx.args.input : null;

    if (!tokenMatches(blob, input ? input.token : null)) {
        console.error('PUBLIC_ORDER_TOKEN_MISMATCH');
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    if (campaign.deletionPending != null && campaign.deletionPending !== false) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    const active = campaignIsActive(campaign);
    if (!active) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    const served = typeof campaign.publicOrderCount === 'number' ? campaign.publicOrderCount : 0;
    if (served >= PUBLIC_ORDER_CAP) {
        util.error('This campaign has reached its public order limit', 'PUBLIC_ORDER_LIMIT_EXCEEDED');
        return null;
    }

    if (!campaign.catalogId) {
        util.error('Campaign has no catalog assigned', 'INVALID_INPUT');
        return null;
    }

    if (input.acknowledgementsAccepted !== true) {
        util.error('The public order terms must be accepted', 'INVALID_INPUT');
        return null;
    }

    const mapped = validateAndMapPublicOrderInput(input);
    if (mapped === null) {
        return null;
    }

    if (!allowlistCovers(blob, mapped.paymentMethod)) {
        util.error(PUBLIC_METHOD_UNAVAILABLE, 'INVALID_INPUT');
        return null;
    }

    ctx.stash.campaign = campaign;
    ctx.stash.publicOrderToken = typeof blob.token === 'string' ? blob.token : '';
    ctx.stash.catalogId = normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#');
    ctx.stash.publicOrder = mapped;

    return { authorized: true };
}
