import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

// FUNC-6 read projection (ADR-0008 §3): an Order sold while its Scout Campaign was
// joined to a Unit Campaign carries the immutable originating `unitCampaignId`
// stamped at sale time. That Unit Campaign's `catalogId` never changes after
// creation, whereas a Scout Campaign can leave the roster, change its catalog,
// and rejoin elsewhere. `Order.catalog` must therefore read the originating
// Unit Campaign's catalog for a joined Order, never the Scout Campaign's current
// one. Independent Orders (no `unitCampaignId`) fall through to the Scout
// Campaign step below, which keeps the Scout Campaign's catalog.
//
// The Unit Campaign metadata row is keyed `UNIT_CAMPAIGN#<unitCampaignId>` /
// `METADATA` and carries `catalogId` directly, read strongly consistently so the
// projection cannot stale after a removal or rejoin (ADR-0006).

function originatingUnitCampaignId(ctx) {
    const source = (ctx.source && ctx.source.unitCampaignId) || null;
    if (typeof source !== 'string' || source.trim() === '') {
        return null;
    }
    return normalizeIdOrPrefix(source, 'UNIT_CAMPAIGN#');
}

export function request(ctx) {
    const unitCampaignId = originatingUnitCampaignId(ctx);
    if (unitCampaignId === null) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ pk: 'UNIT_CAMPAIGN#NOOP', sk: 'METADATA' })
        };
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            pk: unitCampaignId,
            sk: 'METADATA'
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (originatingUnitCampaignId(ctx) === null) {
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
    return null;
}
