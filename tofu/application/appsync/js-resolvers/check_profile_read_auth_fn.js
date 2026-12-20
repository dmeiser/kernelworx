import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const profile = ctx.stash.profile;
    
    if (!profile) {
        util.error('Profile not found in stash', 'INTERNAL_ERROR');
    }
    
    const expectedOwner = normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#');
    const isOwner = ctx.stash.isOwner !== undefined
        ? ctx.stash.isOwner === true
        : profile.ownerAccountId === expectedOwner;
    if (isOwner) {
        ctx.stash.authorized = true;
        return {
            version: '2017-02-28',
            operation: 'GetItem',
            key: {
                profileId: { S: 'NOOP' },
                targetAccountId: { S: 'NOOP' }
            }
        };
    }
    
    ctx.stash.authorized = false;
    const profileId = profile.profileId;
    const targetAccountId = normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#');
    
    return {
        version: '2017-02-28',
        operation: 'GetItem',
        key: {
            profileId: { S: profileId },
            targetAccountId: { S: targetAccountId }
        },
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.stash.authorized) {
        const profile = ctx.stash.profile;
        profile.isOwner = true;
        profile.permissions = ["READ", "WRITE"];
        return profile;
    }
    
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const share = ctx.result;

    if (!share || !share.profileId) {
        return null;
    }

    if (!share.permissions || !Array.isArray(share.permissions)) {
        return null;
    }
    
    const profile = ctx.stash.profile;
    const currentOwner = profile && profile.ownerAccountId;
    if (share.ownerAccountId && currentOwner && share.ownerAccountId !== currentOwner) {
        return null;
    }
    
    if (share.permissions.includes('READ') || share.permissions.includes('WRITE')) {
        const profile = ctx.stash.profile;
        profile.isOwner = false;
        profile.permissions = share.permissions;
        return profile;
    }
    
    return null;
}
