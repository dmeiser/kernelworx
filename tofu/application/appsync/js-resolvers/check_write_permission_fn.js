import { util } from '@aws-appsync/utils';
import { normalizeId, normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    if (ctx.stash.isOwner || ctx.stash.skipGetItem) {
        return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ profileId: 'NOOP', targetAccountId: 'NOOP' })
        };
    }
    
    const stashProfileId = ctx.stash.profileId;
    const profileId = normalizeId(stashProfileId, 'PROFILE#');
    if (!profileId || profileId !== stashProfileId) {
        ctx.stash.hasWritePermission = false;
        return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ profileId: 'NOOP', targetAccountId: 'NOOP' })
        };
    }
    
    const targetAccountId = normalizeIdOrPrefix(ctx.identity && ctx.identity.sub, 'ACCOUNT#');
    
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ 
        profileId: profileId, 
        targetAccountId: targetAccountId 
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.stash.isOwner) {
        ctx.stash.hasWritePermission = true;
        return { authorized: true };
    }
    
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const share = ctx.result;
    
    if (!share || !share.profileId) {
        ctx.stash.hasWritePermission = false;
        return { authorized: false };
    }
    
    const profileOwner = ctx.stash.profileOwner;
    if (share.ownerAccountId && profileOwner && share.ownerAccountId !== profileOwner) {
        ctx.stash.hasWritePermission = false;
        return { authorized: false };
    }

    if (share.permissions && Array.isArray(share.permissions) && share.permissions.includes('WRITE')) {
        ctx.stash.hasWritePermission = true;
        return { authorized: true };
    }
    
    ctx.stash.hasWritePermission = false;
    return { authorized: false };
}
