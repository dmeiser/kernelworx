import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const MAX_PAGE_LIMIT = 100;

function hasAccessiblePermissions(permissions) {
    if (!Array.isArray(permissions) || permissions.length === 0) {
        return false;
    }
    for (const permission of permissions) {
        if (typeof permission === 'string' && ['READ', 'WRITE'].includes(permission.toUpperCase())) {
            return true;
        }
    }
    return false;
}

export function request(ctx) {
    const targetAccountId = normalizeIdOrPrefix(ctx.identity && ctx.identity.sub, 'ACCOUNT#');
    return {
        operation: 'Query',
        index: 'targetAccountId-index',
        limit: MAX_PAGE_LIMIT,
        query: {
            expression: 'targetAccountId = :targetAccountId',
            expressionValues: util.dynamodb.toMapValues({ ':targetAccountId': targetAccountId })
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (ctx.result && ctx.result.nextToken) {
        util.error('listMyShares share list exceeds one page; accounts with this many shares are not supported');
    }

    const items = (ctx.result && ctx.result.items) || [];
    const sharesByProfile = {};
    const sharedProfileIds = [];
    for (const share of items) {
        const profileId = share.profileId;
        const ownerAccountId = share.ownerAccountId;
        const isValidShare = typeof profileId === 'string' && profileId.length > 0
            && typeof ownerAccountId === 'string' && ownerAccountId.length > 0
            && hasAccessiblePermissions(share.permissions)
            && !Object.hasOwn(sharesByProfile, profileId);
        if (isValidShare) {
            sharesByProfile[profileId] = {
                profileId: profileId,
                ownerAccountId: ownerAccountId,
                permissions: share.permissions
            };
            sharedProfileIds.push(profileId);
        }
    }

    ctx.stash.sharesByProfile = sharesByProfile;
    ctx.stash.sharedProfileIds = sharedProfileIds;
    return { count: sharedProfileIds.length };
}
