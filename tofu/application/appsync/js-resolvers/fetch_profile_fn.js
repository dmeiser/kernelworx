import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const profileId = (ctx.args && ctx.args.profileId) ? ctx.args.profileId : (ctx.stash && ctx.stash.profileId);

    if (!profileId) {
        util.error('profileId is required', 'INVALID_INPUT');
    }

    if (ctx.stash) {
        ctx.stash.profileId = profileId;
    }

    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');

    if (ctx.stash && ctx.stash.isOwner === true) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ ownerAccountId: 'NOOP', profileId: 'NOOP' })
        };
    }

    if (ctx.stash && ctx.stash.isOwner === false) {
        return {
            operation: 'Query',
            index: 'profileId-index',
            query: {
                expression: 'profileId = :profileId',
                expressionValues: util.dynamodb.toMapValues({ ':profileId': dbProfileId })
            }
        };
    }

    const callerId = ctx.identity && ctx.identity.sub ? ctx.identity.sub : '';
    const callerAccountId = normalizeIdOrPrefix(callerId, 'ACCOUNT#');

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            ownerAccountId: callerAccountId,
            profileId: dbProfileId
        }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (ctx.stash && ctx.stash.isOwner === undefined) {
        const ownerProfile = ctx.result;
        if (ownerProfile) {
            ctx.stash.isOwner = true;
            ctx.stash.profile = ownerProfile;
            ctx.stash.profileOwner = ownerProfile.ownerAccountId;
            ctx.stash.ownerAccountId = ownerProfile.ownerAccountId;
            return ownerProfile;
        }
        ctx.stash.isOwner = false;
        return null;
    }

    if (ctx.stash && ctx.stash.isOwner === true) {
        return ctx.stash.profile;
    }

    const items = ctx.result && ctx.result.items;
    if (!items || items.length === 0) {
        util.error('Profile not found', 'NOT_FOUND');
    }

    const profile = items[0];
    if (ctx.stash) {
        ctx.stash.isOwner = false;
        ctx.stash.profile = profile;
        ctx.stash.profileOwner = profile.ownerAccountId;
        ctx.stash.ownerAccountId = profile.ownerAccountId;
    }
    return profile;
}
