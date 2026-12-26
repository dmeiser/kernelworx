import { util, runtime } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const MAX_BATCH_KEYS = 100;
const tableName = '${table_name}';

export function request(ctx) {
    const sharesByProfile = (ctx.stash && ctx.stash.sharesByProfile) || {};
    const sharedProfileIds = (ctx.stash && ctx.stash.sharedProfileIds) || [];

    const keys = [];
    for (const profileId of sharedProfileIds) {
        const share = sharesByProfile[profileId];
        if (share) {
            keys.push(util.dynamodb.toMapValues({
                ownerAccountId: share.ownerAccountId,
                profileId: share.profileId
            }));
        }
    }

    if (keys.length > MAX_BATCH_KEYS) {
        util.error('listMyShares supports at most ' + MAX_BATCH_KEYS + ' distinct shared profiles per account; found ' + keys.length);
    }

    if (keys.length === 0) {
        return runtime.earlyReturn([]);
    }

    return {
        operation: 'BatchGetItem',
        tables: {
            [tableName]: {
                keys: keys,
                consistentRead: true
            }
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const callerAccountId = normalizeIdOrPrefix(ctx.identity && ctx.identity.sub, 'ACCOUNT#');
    const sharesByProfile = (ctx.stash && ctx.stash.sharesByProfile) || {};
    const sharedProfileIds = (ctx.stash && ctx.stash.sharedProfileIds) || [];
    const profiles = (ctx.result && ctx.result.data && ctx.result.data[tableName]) || [];

    const profilesById = {};
    for (const profile of profiles) {
        if (profile && typeof profile.profileId === 'string') {
            profilesById[profile.profileId] = profile;
        }
    }

    const result = [];
    for (const profileId of sharedProfileIds) {
        const profile = profilesById[profileId];
        const share = sharesByProfile[profileId];
        const hasRequiredFields = profile && share
            && typeof profile.profileId === 'string'
            && profile.sellerName && profile.createdAt && profile.updatedAt;
        if (hasRequiredFields) {
            result.push({
                profileId: profile.profileId,
                ownerAccountId: normalizeIdOrPrefix(profile.ownerAccountId, 'ACCOUNT#'),
                sellerName: profile.sellerName,
                unitType: profile.unitType != null ? profile.unitType : null,
                unitNumber: profile.unitNumber != null ? profile.unitNumber : null,
                createdAt: profile.createdAt,
                updatedAt: profile.updatedAt,
                isOwner: profile.ownerAccountId === callerAccountId,
                permissions: share.permissions,
                latestCampaignId: profile.latestCampaignId != null ? profile.latestCampaignId : null
            });
        }
    }
    return result;
}
