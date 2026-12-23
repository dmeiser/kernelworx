import { util } from '@aws-appsync/utils';
import { normalizeId, normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const located = (ctx.stash || {}).campaign;
    if (!located || !located.profileId || !located.campaignId) {
        util.error('Campaign not found', 'NOT_FOUND');
    }
    return {
        operation: 'GetItem',
        // `+ ''` instead of String(): APPSYNC_JS rejects String() (ADR-0007).
        key: util.dynamodb.toMapValues({
            profileId: located.profileId + '',
            campaignId: located.campaignId + ''
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    if (!ctx.result) {
        util.error('Campaign not found', 'NOT_FOUND');
    }
    const campaign = ctx.result;
    // SEC-2: verify the strongly read campaign belongs to the requested profile
    // before downstream steps run. In a custody sale, check_share_permissions
    // defers its denial and validate_payment_method reads ctx.stash.profileOwner
    // (derived from input.profileId); rejecting a profile mismatch here ensures
    // neither custody reads nor payment-method validation run for an unrelated
    // profile.
    const requestedProfileIdRaw =
        (ctx.args && ctx.args.input && ctx.args.input.profileId) ||
        (ctx.stash && ctx.stash.profileId);
    const requestedProfileId = normalizeId(requestedProfileIdRaw, 'PROFILE#');
    if (requestedProfileId) {
        if (!campaign.profileId) {
            util.error('Campaign profile association missing', 'INVALID_INPUT');
        }
        if (normalizeId(campaign.profileId, 'PROFILE#') !== requestedProfileId) {
            util.error('Campaign does not belong to the specified profile', 'UNAUTHORIZED');
        }
    }
    if (campaign.deletionPending != null && campaign.deletionPending !== false) {
        util.error('Campaign is being deleted', 'CONFLICT');
    }
    if (campaign.isActive == null) {
        campaign.isActive = true;
    }
    if (!campaign.catalogId) {
        util.error('Campaign has no catalog assigned', 'INVALID_INPUT');
    }
    ctx.stash.campaign = campaign;
    ctx.stash.catalogId = normalizeIdOrPrefix(campaign.catalogId, 'CATALOG#');
    ctx.stash.campaignId = campaign.campaignId + '';
    return campaign;
}
