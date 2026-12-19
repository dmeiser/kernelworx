import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

// Whether this update would move the campaign to a different catalog. An
// omitted (or null, rejected downstream) catalogId leaves the stored catalog
// alone, and re-sending the current catalog is a no-op.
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
    // The membership guard (data model §5.6) is the only current record of a
    // live join: the Campaign row's unitCampaignId link survives removal.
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
