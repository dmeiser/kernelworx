import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

// FUNC-6 (§1.4.3, data model §5.5): an Order sold while its Scout Campaign was
// joined to a Unit Campaign carries the immutable originating `unitCampaignId`
// stamped at sale time. That Unit Campaign's `catalogId` never changes after
// creation, whereas a Scout Campaign can leave the roster, change its catalog,
// and rejoin elsewhere. Pricing and validating an edit of a joined Order must
// come from the originating Unit Campaign's catalog, never the Scout Campaign's
// current one. Independent Orders (no `unitCampaignId`) keep the Scout
// Campaign's catalog resolved by the step before this one.
//
// The Unit Campaign metadata row is keyed `UNIT_CAMPAIGN#<unitCampaignId>` /
// `METADATA` and carries `catalogId` directly, so an Order that carries
// `unitCampaignId` without `unitId` (written before the guard denormalized the
// parent Unit) resolves identically -- neither half is invented.

function originatingUnitCampaignId(ctx) {
    const order = (ctx.stash && ctx.stash.order) || {};
    const unitCampaignId = order.unitCampaignId;
    if (typeof unitCampaignId !== 'string' || unitCampaignId.trim() === '') {
        return null;
    }
    return normalizeIdOrPrefix(unitCampaignId, 'UNIT_CAMPAIGN#');
}

export function request(ctx) {
    if (ctx.stash.skipCatalog || originatingUnitCampaignId(ctx) === null) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ pk: 'UNIT_CAMPAIGN#NOOP', sk: 'METADATA' })
        };
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            pk: originatingUnitCampaignId(ctx),
            sk: 'METADATA'
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (ctx.stash.skipCatalog || originatingUnitCampaignId(ctx) === null) {
        return null;
    }

    const unitCampaign = ctx.result;
    if (!unitCampaign) {
        util.error('Originating Unit Campaign not found: ' + originatingUnitCampaignId(ctx), 'NOT_FOUND');
    }
    if (!unitCampaign.catalogId) {
        util.error('Originating Unit Campaign does not have a catalog assigned', 'INVALID_INPUT');
    }

    ctx.stash.catalogId = unitCampaign.catalogId;
    return unitCampaign;
}
