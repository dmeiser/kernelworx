import { util } from '@aws-appsync/utils';
import { isConditionFailure } from './lib/public_order.js';
import {
    ACK_VERSION,
    acknowledgementIsBehind,
    resolveAllowedPaymentMethods,
    stashedCampaignId,
    stashedProfileId,
    storedPublicOrders
} from './lib/public_settings.js';

export function request(ctx) {
    const args = (ctx.args && ctx.args.input) || {};
    const stored = storedPublicOrders(ctx);
    const profileId = stashedProfileId(ctx);
    const campaignId = stashedCampaignId(ctx);

    if (!profileId || !campaignId) {
        util.error('Campaign not found', 'NOT_FOUND');
        return;
    }

    const enabled = args.enabled === true;
    const methods = resolveAllowedPaymentMethods(ctx);

    if (enabled) {
        if (!methods || methods.length === 0) {
            util.error(
                'At least one payment method must be allowed to enable public orders',
                'INVALID_INPUT'
            );
            return;
        }
        if (acknowledgementIsBehind(ctx) && args.acknowledgementsAccepted !== true) {
            util.error(
                'The public order acknowledgements must be accepted to enable public orders',
                'INVALID_INPUT'
            );
            return;
        }
    }

    const hadToken = !!(stored && stored.token);
    let token = hadToken ? stored.token : null;
    let minted = false;
    if (args.rotateToken === true) {
        token = util.autoId();
        minted = !hadToken;
    } else if (enabled && !token) {
        token = util.autoId();
        minted = true;
    }

    const blob = { ...stored };
    blob.enabled = enabled;
    if (methods !== null) {
        blob.allowedPaymentMethods = methods;
    }
    if (token) {
        blob.token = token;
    }
    if (enabled && args.acknowledgementsAccepted === true) {
        blob.acknowledgedAt = util.time.nowISO8601();
        blob.ackVersion = ACK_VERSION;
    }

    const conditions = ['attribute_exists(campaignId)'];
    if (minted) {
        conditions.push('attribute_not_exists(publicOrders.#token)');
    }

    const condition = { expression: conditions.join(' AND ') };
    if (minted) {
        condition.expressionNames = { '#token': 'token' };
    }

    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({ profileId: profileId, campaignId: campaignId }),
        update: {
            expression: 'SET publicOrders = :publicOrders, updatedAt = :updatedAt',
            expressionValues: util.dynamodb.toMapValues({
                ':publicOrders': blob,
                ':updatedAt': util.time.nowISO8601()
            })
        },
        condition
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (
            isConditionFailure(ctx.error)
        ) {
            util.error('Public order settings were already saved; try again', 'CONFLICT');
            return;
        }
        util.error(ctx.error.message, ctx.error.type);
        return;
    }
    return ctx.result;
}
