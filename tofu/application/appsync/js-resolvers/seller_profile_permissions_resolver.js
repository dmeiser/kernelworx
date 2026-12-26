import { util, runtime } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    if (ctx.source && ctx.source.permissions) {
        return runtime.earlyReturn(ctx.source.permissions);
    }

    const callerAccountId = ctx.identity && ctx.identity.sub;
    const ownerAccountId = ctx.source && ctx.source.ownerAccountId;
    const profileId = ctx.source && ctx.source.profileId;
    
    const expectedOwnerPrefixed = normalizeIdOrPrefix(callerAccountId, 'ACCOUNT#');
    if (expectedOwnerPrefixed === ownerAccountId || callerAccountId === ownerAccountId) {
        if (ctx.stash) {
            ctx.stash.isOwner = true;
        }
        return runtime.earlyReturn(['READ', 'WRITE']);
    }

    if (ctx.stash) {
        ctx.stash.ownerAccountId = ownerAccountId;
    }
    
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');
    const dbTargetAccountId = normalizeIdOrPrefix(callerAccountId, 'ACCOUNT#');
    
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ 
            profileId: dbProfileId, 
            targetAccountId: dbTargetAccountId 
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.stash && ctx.stash.isOwner) {
        return ['READ', 'WRITE'];
    }
    
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const share = ctx.result;
    
    if (!share || !share.profileId) {
        return null;
    }

    const ownerAccountId = (ctx.source && ctx.source.ownerAccountId) || (ctx.stash && ctx.stash.ownerAccountId);
    if (share.ownerAccountId && ownerAccountId) {
        const shareOwner = normalizeIdOrPrefix(share.ownerAccountId, 'ACCOUNT#');
        const currentOwner = normalizeIdOrPrefix(ownerAccountId, 'ACCOUNT#');
        if (shareOwner !== currentOwner) {
            return [];
        }
    }
    
    if (share.permissions && Array.isArray(share.permissions)) {
        return share.permissions;
    }
    
    return null;
}
