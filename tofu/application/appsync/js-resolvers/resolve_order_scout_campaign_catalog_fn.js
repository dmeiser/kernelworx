import { util } from '@aws-appsync/utils';
import { normalizeId } from './lib/ids.js';

// FUNC-6 read projection (ADR-0008 §3): for an independent Order (no
// `unitCampaignId`) the originating catalog is the Scout Campaign's current
// catalog, carried on the Scout Campaign row. The previous step (unit-campaign
// catalog) only stashes a catalogId when the Order was sold while joined; this
// step fills the independent case and skips when the join already resolved it.
//
// The Scout Campaign base row is keyed `{profileId, campaignId}` and carries
// `catalogId` directly. Read it strongly consistently (base-table GetItem) so
// the projection cannot stale after a catalog switch (ADR-0006), rather than
// going through the eventually-consistent `campaignId-index` GSI.

const NOOP_PROFILE_ID = 'NOOP';
const NOOP_CAMPAIGN_ID = 'NOOP';

function scoutCampaignKey(ctx) {
    const source = ctx.source;
    const profileRaw = source && source.profileId;
    const campaignRaw = source && source.campaignId;
    // normalizeId treats whitespace-only strings as truthy and prefixes them,
    // so guard on the raw input before normalizing.
    if (typeof profileRaw !== 'string' || profileRaw.trim() === '' ||
        typeof campaignRaw !== 'string' || campaignRaw.trim() === '') {
        util.error('Order is missing its profile or campaign identity', 'INVALID_INPUT');
    }
    const profileId = normalizeId(profileRaw, 'PROFILE#');
    const campaignId = normalizeId(campaignRaw, 'CAMPAIGN#');
    return util.dynamodb.toMapValues({ profileId: profileId, campaignId: campaignId });
}

export function request(ctx) {
    if (ctx.stash && ctx.stash.catalogId) {
        ctx.stash.scoutCatalogSkipped = true;
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ profileId: NOOP_PROFILE_ID, campaignId: NOOP_CAMPAIGN_ID })
        };
    }

    return {
        operation: 'GetItem',
        key: scoutCampaignKey(ctx),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (ctx.stash && ctx.stash.scoutCatalogSkipped) {
        return null;
    }

    const campaign = ctx.result;
    if (!campaign) {
        util.error('Scout Campaign not found for the order', 'NOT_FOUND');
    }
    if (!campaign.catalogId) {
        util.error('Scout Campaign does not have a catalog assigned', 'INVALID_INPUT');
    }

    ctx.stash.catalogId = campaign.catalogId;
    return null;
}
