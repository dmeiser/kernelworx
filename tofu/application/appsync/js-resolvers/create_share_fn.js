import { util } from '@aws-appsync/utils';
import { normalizeId, normalizeIdOrPrefix, stripIdPrefix } from './lib/ids.js';

function validatePermissions(permissions) {
    if (!Array.isArray(permissions) || permissions.length === 0) {
        util.error('permissions must contain only supported permissions (READ or WRITE)', 'INVALID_INPUT');
    }
    const allPermissionsValid = permissions.every(permission =>
        typeof permission === 'string' && ['READ', 'WRITE'].includes(permission.toUpperCase())
    );
    if (!allPermissionsValid) {
        util.error('permissions must contain only supported permissions (READ or WRITE)', 'INVALID_INPUT');
    }
}

export function request(ctx) {
    if (ctx.stash && ctx.stash.existingShare) {
        util.error('This profile is already shared with this user.', 'ALREADY_SHARED');
    }

    const input = ctx.args && ctx.args.input ? ctx.args.input : {};
    var targetAccountId = ctx.stash ? ctx.stash.targetAccountId : undefined;
    const profileId = (ctx.stash && ctx.stash.profile && ctx.stash.profile.profileId) || input.profileId || (ctx.stash && ctx.stash.invite ? ctx.stash.invite.profileId : undefined);
    const permissions = input.permissions || (ctx.stash && ctx.stash.invite ? ctx.stash.invite.permissions : undefined);

    validatePermissions(permissions);

    const now = util.time.nowISO8601();

    var ownerAccountId = null;
    if (ctx.stash && ctx.stash.profile && ctx.stash.profile.ownerAccountId) {
        ownerAccountId = ctx.stash.profile.ownerAccountId;
    } else if (ctx.stash && ctx.stash.invite && ctx.stash.invite.ownerAccountId) {
        ownerAccountId = ctx.stash.invite.ownerAccountId;
    }
    
    if (!ownerAccountId) {
        util.error('Failed to determine profile owner', 'INTERNAL_ERROR');
    }
    
    if (targetAccountId) {
        targetAccountId = normalizeId(targetAccountId, 'ACCOUNT#');
    }
    
    const shareId = `SHARE#${targetAccountId}`;
    
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');

    const callerSub = ctx.identity && ctx.identity.sub ? ctx.identity.sub : '';
    const shareItem = {
        profileId: dbProfileId,
        targetAccountId: targetAccountId,
        shareId: shareId,
        permissions: permissions,
        ownerAccountId: ownerAccountId,
        createdByAccountId: normalizeIdOrPrefix(callerSub, 'ACCOUNT#'),
        createdAt: now
    };
    
    if (ctx.stash) {
        ctx.stash.shareItem = shareItem;
    }
    
    return {
        operation: 'PutItem',
        key: util.dynamodb.toMapValues({ profileId: dbProfileId, targetAccountId: targetAccountId }),
        attributeValues: util.dynamodb.toMapValues(shareItem),
        condition: {
            expression: 'attribute_not_exists(profileId) AND attribute_not_exists(targetAccountId)'
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:ConditionalCheckFailedException' || (ctx.error.message && ctx.error.message.includes('ConditionalCheckFailed'))) {
            util.error('This profile is already shared with this user.', 'ALREADY_SHARED');
        }
        util.error(ctx.error.message, ctx.error.type);
    }
    const shareItem = (ctx.stash && ctx.stash.shareItem) ? ctx.stash.shareItem : (ctx.result || {});
    const cleanTargetAccountId = stripIdPrefix(shareItem.targetAccountId, 'ACCOUNT#');
    
    return {
        ...shareItem,
        targetAccountId: cleanTargetAccountId
    };
}
