import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

/**
 * Pipeline step for updateCampaign: a seller campaign that has EVER joined a
 * unit campaign cannot change its catalog. joinUnitCampaign binds the
 * membership to the unit campaign's catalog (a mismatched seller catalog is
 * refused), so re-pointing a joined campaign at another catalog would leave
 * the membership bound to a catalog the campaign no longer sells from.
 *
 * The block covers BOTH membership states: an ACTIVE guard row (a live
 * membership) and a REMOVED one (the guard row persists with
 * activeUnitCampaignId = '' after removeUnitCampaignMembership, so historical
 * unit-stamped orders stay consistent with the catalog the membership bound
 * the campaign to). Only the absence of a guard row - the campaign never
 * joined - lets the catalog change through.
 *
 * The step is a NOOP when the input leaves catalogId absent or unchanged;
 * otherwise it strongly-consistently reads the campaign's join guard row on
 * the units table (pk CAMPAIGN_JOIN#<campaignId>, sk GUARD) and fails closed
 * on a read error.
 */
export function request(ctx) {
    const input = ctx.args.input || ctx.args;
    const rawCatalogId = input.catalogId;
    const campaign = (ctx.stash && ctx.stash.campaign) || {};
    const newCatalogId = normalizeIdOrPrefix(rawCatalogId, 'CATALOG#');
    const currentCatalogId = normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#');
    if (rawCatalogId === undefined || rawCatalogId === null || newCatalogId === currentCatalogId) {
        // Return NOOP GetItem - must have operation for data source
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ pk: 'NOOP', sk: 'NOOP' }),
        };
    }
    const campaignId = normalizeIdOrPrefix(campaign.campaignId, 'CAMPAIGN#');
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ pk: 'CAMPAIGN_JOIN#' + campaignId, sk: 'GUARD' }),
        consistentRead: true,
    };
}

export function response(ctx) {
    const input = ctx.args.input || ctx.args;
    const rawCatalogId = input.catalogId;
    const campaign = (ctx.stash && ctx.stash.campaign) || {};
    if (rawCatalogId === undefined || rawCatalogId === null) {
        return null;
    }
    if (normalizeIdOrPrefix(rawCatalogId, 'CATALOG#') === normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#')) {
        return null;
    }
    if (ctx.error) {
        util.error('Failed to verify unit campaign membership', 'INTERNAL_ERROR');
    }
    // Reject on ANY guard row, active or removed: the row's presence is the
    // "has joined a Unit Campaign" signal (the released state keeps the row
    // with activeUnitCampaignId = ''), and historical unit-stamped orders
    // must stay consistent with the catalog the membership bound the
    // campaign to. Only a missing row (never joined) passes.
    const guard = ctx.result;
    if (guard !== null && guard !== undefined) {
        util.error('Cannot change catalog after this campaign has joined a Unit Campaign.', 'CONFLICT');
    }
    return null;
}
