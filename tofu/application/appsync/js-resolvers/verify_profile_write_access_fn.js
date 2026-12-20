import { util } from '@aws-appsync/utils';
import { normalizeId, normalizeIdOrPrefix } from './lib/ids.js';

function denyUnresolvedProfileId(ctx) {
    ctx.stash.isOwner = false;
    ctx.stash.hasWritePermission = false;
    ctx.stash.skipGetItem = true;
}

function isIdempotentDeleteSkip(ctx) {
    const fieldName = ctx.info && ctx.info.fieldName;
    const isDeletingOrder = fieldName === 'deleteOrder';
    const isDeletingCampaign = fieldName === 'deleteCampaign';
    if (!isDeletingOrder && !isDeletingCampaign) {
        return false;
    }
    return (isDeletingOrder && ctx.stash && ctx.stash.order === null) ||
        (isDeletingCampaign && ctx.stash && ctx.stash.campaign === null);
}

function resolveDbProfileId(ctx) {
    let profileId = null;

    if (ctx.args && ctx.args.input && ctx.args.input.profileId) {
        profileId = ctx.args.input.profileId;
    } else if (ctx.args && ctx.args.profileId) {
        profileId = ctx.args.profileId;
    } else if (ctx.stash && ctx.stash.order && ctx.stash.order.profileId) {
        profileId = ctx.stash.order.profileId;
    } else if (ctx.stash && ctx.stash.campaign && ctx.stash.campaign.profileId) {
        profileId = ctx.stash.campaign.profileId;
    }

    if (typeof profileId !== 'string' || !profileId) {
        return null;
    }

    return normalizeId(profileId, 'PROFILE#');
}

export function request(ctx) {
    if ((ctx.stash && ctx.stash.skipAuth) || isIdempotentDeleteSkip(ctx)) {
        if (ctx.stash) {
            ctx.stash.skipAuth = true;
        }
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ ownerAccountId: 'NOOP', profileId: 'NOOP' })
        };
    }

    if (ctx.stash && ctx.stash.isOwner === true) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ ownerAccountId: 'NOOP', profileId: 'NOOP' })
        };
    }

    if (ctx.stash && ctx.stash.isOwner === false) {
        if (ctx.stash.skipGetItem) {
            return {
                operation: 'GetItem',
                key: util.dynamodb.toMapValues({ ownerAccountId: 'NOOP', profileId: 'NOOP' })
            };
        }
        const dbProfileId = resolveDbProfileId(ctx);
        return {
            operation: 'Query',
            index: 'profileId-index',
            query: {
                expression: 'profileId = :profileId',
                expressionValues: util.dynamodb.toMapValues({ ':profileId': dbProfileId })
            }
        };
    }

    const dbProfileId = resolveDbProfileId(ctx);
    if (!dbProfileId) {
        const isQueryParent = ctx.info && ctx.info.parentTypeName === 'Query';
        if (isQueryParent) {
            denyUnresolvedProfileId(ctx);
            return {
                operation: 'GetItem',
                key: util.dynamodb.toMapValues({ ownerAccountId: 'NOOP', profileId: 'NOOP' })
            };
        }
        console.error(
            'Profile ID not found in request or stash: ' +
                JSON.stringify({
                    hasInput: !!(ctx.args && ctx.args.input),
                    hasOrder: !!(ctx.stash && ctx.stash.order),
                    hasCampaign: !!(ctx.stash && ctx.stash.campaign),
                    orderKeys: ctx.stash && ctx.stash.order ? Object.keys(ctx.stash.order) : [],
                })
        );
        util.error('Profile ID is required', 'INVALID_INPUT');
    }

    if (ctx.stash) {
        ctx.stash.profileId = dbProfileId;
    }

    const callerAccountId = normalizeIdOrPrefix(ctx.identity && ctx.identity.sub, 'ACCOUNT#');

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
    if (ctx.stash && ctx.stash.skipAuth) {
        return { authorized: true };
    }

    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (ctx.stash && ctx.stash.isOwner === undefined) {
        const ownerProfile = ctx.result;
        if (ownerProfile) {
            ctx.stash.isOwner = true;
            ctx.stash.profile = ownerProfile;
            ctx.stash.profileOwner = ownerProfile.ownerAccountId;
            return ownerProfile;
        }
        ctx.stash.isOwner = false;
        return null;
    }

    if (ctx.stash && ctx.stash.isOwner === true) {
        return ctx.stash.profile;
    }

    const profile = ctx.result && ctx.result.items && ctx.result.items[0];
    if (!profile) {
        if (ctx.stash.skipGetItem || (ctx.info && ctx.info.parentTypeName === 'Query')) {
            denyUnresolvedProfileId(ctx);
            return null;
        }
        util.error('Profile not found', 'NOT_FOUND');
    }

    if (ctx.stash) {
        ctx.stash.isOwner = false;
        ctx.stash.profile = profile;
        ctx.stash.profileOwner = profile.ownerAccountId;
    }
    return profile;
}
