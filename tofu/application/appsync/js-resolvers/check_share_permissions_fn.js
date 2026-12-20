import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';
import { parseFulfillmentMode, MODE_CONSUME_SCOUT_CUSTODY } from './lib/custody_sale.js';

function isCustodySaleCreateOrder(ctx) {
    return !!(ctx.info && ctx.info.fieldName === 'createOrder') &&
        parseFulfillmentMode(ctx.args && ctx.args.input) === MODE_CONSUME_SCOUT_CUSTODY;
}

export function request(ctx) {
    if (ctx.stash.isOwner || ctx.stash.skipAuth) {
        return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ profileId: 'NOOP', targetAccountId: 'NOOP' })
        };
    }
    
    let profileId = null;
    
    if (ctx.args.input && ctx.args.input.profileId) {
        profileId = ctx.args.input.profileId;
    } else if (ctx.stash && ctx.stash.order) {
        profileId = ctx.stash.order.profileId;
    } else if (ctx.stash && ctx.stash.campaign && ctx.stash.campaign.profileId) {
        profileId = ctx.stash.campaign.profileId;
    }
    
    if (!profileId) {
        util.error('Profile ID not found for share check', 'INVALID_INPUT');
    }
    
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');
    const targetAccountId = normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#');

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ 
        profileId: dbProfileId, 
        targetAccountId: targetAccountId 
        }),
        consistentRead: true
    };
}

function denyOrDefer(ctx, message) {
    if (isCustodySaleCreateOrder(ctx)) {
        ctx.stash.profileWriteAuthorized = false;
        return { authorized: false };
    }
    util.error(message, 'FORBIDDEN');
}

export function response(ctx) {
    if (ctx.stash.isOwner || ctx.stash.skipAuth) {
        ctx.stash.profileWriteAuthorized = true;
        return { authorized: true };
    }
    
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const share = ctx.result;
    
    if (!share || !share.profileId) {
        return denyOrDefer(ctx, 'Forbidden: Only profile owner or users with WRITE permission can perform this action (no share found)');
    }
    
    if (!share.permissions || !Array.isArray(share.permissions)) {
        return denyOrDefer(ctx, 'Forbidden: Share exists but permissions are invalid');
    }
    
    if (share.permissions.includes('WRITE')) {
        const profile = ctx.stash.profile;
        const currentOwner = profile && profile.ownerAccountId;
        if (share.ownerAccountId && currentOwner && share.ownerAccountId !== currentOwner) {
            return denyOrDefer(ctx, 'Forbidden: Only profile owner or users with WRITE permission can perform this action (share is no longer valid)');
        }
        ctx.stash.share = share;
        ctx.stash.profileWriteAuthorized = true;
        return { authorized: true };
    }
    
    console.error(
        'Share permission check failed (READ only): ' +
            JSON.stringify({ profileId: share.profileId, permissions: share.permissions })
    );
    return denyOrDefer(ctx, 'Forbidden: Only profile owner or users with WRITE permission can perform this action (share has READ only)');
}
