import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import { membershipGuardKey } from './lib/order_origin.js';

function catalogChangeRequested(ctx) {
    const input = (ctx.args && ctx.args.input) || {};
    if (input.catalogId === undefined || input.catalogId === null) {
        return false;
    }
    const campaign = (ctx.stash && ctx.stash.campaign) || {};
    const current = campaign.catalogId == null ? null : normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#');
    return normalizeIdOrPrefix(input.catalogId, 'CATALOG#') !== current;
}

export function request(ctx) {
    if (!catalogChangeRequested(ctx)) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ pk: 'NOOP', sk: 'NOOP' })
        };
    }
    const campaign = ctx.stash.campaign;
    const campaignId = normalizeIdOrPrefix(campaign.campaignId, 'CAMPAIGN#');
    return {
        operation: 'GetItem',
        key: membershipGuardKey(campaignId),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    if (!catalogChangeRequested(ctx)) {
        return null;
    }
    const guard = ctx.result;
    if (guard && guard.activeUnitCampaignId != null) {
        util.error(
            'A joined Scout Campaign cannot change its catalog. Leave the Unit Campaign roster before changing the catalog.',
            'INVALID_INPUT'
        );
    }
    return guard || null;
}
