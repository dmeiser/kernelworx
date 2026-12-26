import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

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

const DEFAULT_EXPIRY_DAYS = 14;
const MAX_EXPIRY_DAYS = 14;

function resolveExpiryDays(expiresInDays) {
    if (expiresInDays === undefined || expiresInDays === null) {
        return DEFAULT_EXPIRY_DAYS;
    }
    if (typeof expiresInDays !== 'number' || expiresInDays % 1 !== 0 || expiresInDays < 1 || expiresInDays > MAX_EXPIRY_DAYS) {
        util.error(`expiresInDays must be an integer between 1 and ${MAX_EXPIRY_DAYS}`, 'INVALID_INPUT');
    }
    return expiresInDays;
}

export function request(ctx) {
    const input = ctx.args.input;
    const profileId = normalizeIdOrPrefix(input.profileId, 'PROFILE#');
    const permissions = input.permissions;
    const callerAccountId = ctx.identity.sub;

    validatePermissions(permissions);
    
    const ownerAccountId = ctx.stash.profile ? ctx.stash.profile.ownerAccountId : null;
    
    const inviteCode = (
        util.autoId().split('-').join('').substring(0, 12) +
        util.autoId().split('-').join('').substring(0, 4)
    ).toUpperCase();
    
    const daysUntilExpiry = resolveExpiryDays(input.expiresInDays);
    const expirySeconds = daysUntilExpiry * 24 * 60 * 60;
    const expiresAtEpoch = util.time.nowEpochSeconds() + expirySeconds;
    const now = util.time.nowISO8601();
    const expiresAtISO = util.time.epochMilliSecondsToISO8601(expiresAtEpoch * 1000);
    
    const key = {
        inviteCode: inviteCode
    };
    
    const attributes = {
        inviteCode: inviteCode,
        profileId: profileId,
        ownerAccountId: ownerAccountId,
        permissions: permissions,
        createdBy: callerAccountId,
        createdAt: now,
        expiresAt: expiresAtEpoch,
        used: false
    };
    
    ctx.stash.inviteCode = inviteCode;
    ctx.stash.profileId = profileId;
    ctx.stash.permissions = permissions;
    ctx.stash.createdBy = callerAccountId;
    ctx.stash.createdAt = now;
    ctx.stash.expiresAtISO = expiresAtISO;
    
    return {
        operation: 'PutItem',
        key: util.dynamodb.toMapValues(key),
        attributeValues: util.dynamodb.toMapValues(attributes),
        condition: {
            expression: 'attribute_not_exists(inviteCode)'
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:ConditionalCheckFailedException') {
            util.error('Invite code collision, please retry', 'ConflictException');
        }
        util.error(ctx.error.message, ctx.error.type);
    }
    
    return {
        inviteCode: ctx.stash.inviteCode,
        profileId: ctx.stash.profileId,
        permissions: ctx.stash.permissions,
        expiresAt: ctx.stash.expiresAtISO,
        createdByAccountId: ctx.stash.createdBy,
        createdAt: ctx.stash.createdAt
    };
}
