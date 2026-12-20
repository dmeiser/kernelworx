import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const profile = ctx.stash.profile;
    const callerId = ctx.identity.sub;
    
    if (!profile) {
        util.error('Profile not found', 'NOT_FOUND');
    }
    
    ctx.stash.ownerAccountId = profile.ownerAccountId;
    
    const callerAccountId = normalizeIdOrPrefix(callerId, 'ACCOUNT#');
    const isOwner = ctx.stash.isOwner !== undefined
        ? ctx.stash.isOwner === true
        : profile.ownerAccountId === callerAccountId;

    if (isOwner) {
        ctx.stash.accessLevel = 'OWNER';
        ctx.stash.canSeeQR = true;
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ profileId: 'NOOP', targetAccountId: 'NOOP' })
        };
    }
    
    const dbProfileId = normalizeIdOrPrefix(profile.profileId, 'PROFILE#');
    
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            profileId: dbProfileId,
            targetAccountId: callerAccountId
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const accessLevel = ctx.stash.accessLevel;
    
    if (accessLevel === 'OWNER') {
        return {};
    }
    
    const share = ctx.result;
    if (!share) {
        util.error('Unauthorized access to profile', 'FORBIDDEN');
    }
    
    const currentOwner = ctx.stash.profile && ctx.stash.profile.ownerAccountId;
    if (share.ownerAccountId && currentOwner && share.ownerAccountId !== currentOwner) {
        util.error('Unauthorized access to profile', 'FORBIDDEN');
    }
    
    const permissions = share.permissions || [];
    
    if (permissions.includes('WRITE')) {
        ctx.stash.accessLevel = 'WRITE';
        ctx.stash.canSeeQR = true;
    } else if (permissions.includes('READ')) {
        ctx.stash.accessLevel = 'READ';
        ctx.stash.canSeeQR = false;
    } else {
        util.error('Insufficient permissions', 'FORBIDDEN');
    }
    
    return {};
}
