import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

function resolveProfileId(ctx) {
    if (ctx.args && ctx.args.profileId) {
        return ctx.args.profileId;
    }
    if (ctx.stash && ctx.stash.campaign && ctx.stash.campaign.profileId) {
        return ctx.stash.campaign.profileId;
    }
    if (ctx.stash && ctx.stash.profileId) {
        return ctx.stash.profileId;
    }
    return null;
}

function noOpRead() {
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ ownerAccountId: 'NOOP', profileId: 'NOOP' })
    };
}

export function request(ctx) {
    if (ctx.stash.campaignNotFound) {
        return noOpRead();
    }

    if (ctx.stash.orderNotFound) {
        return noOpRead();
    }

    const profileId = resolveProfileId(ctx);

    if (!profileId) {
        util.error('Profile ID not found in request', 'INVALID_INPUT');
    }

    ctx.stash.profileId = profileId;

    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');

    if (ctx.stash.isOwner === true) {
        return noOpRead();
    }

    if (ctx.stash.isOwner === false) {
        return {
            operation: 'Query',
            index: 'profileId-index',
            query: {
                expression: 'profileId = :profileId',
                expressionValues: util.dynamodb.toMapValues({ ':profileId': dbProfileId })
            }
        };
    }

    const sub = ctx.identity && ctx.identity.sub ? ctx.identity.sub : '';
    const callerAccountId = normalizeIdOrPrefix(sub, 'ACCOUNT#');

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
    if (ctx.stash.campaignNotFound) {
        ctx.stash.authorized = false;
        return { authorized: false };
    }

    if (ctx.stash.orderNotFound) {
        ctx.stash.authorized = false;
        return { authorized: false };
    }

    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (ctx.stash.isOwner === true) {
        return ctx.stash.profile;
    }

    if (ctx.stash.isOwner === undefined) {
        const ownerProfile = ctx.result;
        if (ownerProfile) {
            ctx.stash.isOwner = true;
            ctx.stash.authorized = true;
            ctx.stash.profile = ownerProfile;
            ctx.stash.profileId = ownerProfile.profileId;
            return { authorized: true };
        }
        ctx.stash.isOwner = false;
        return null;
    }

    const profile = ctx.result && ctx.result.items && ctx.result.items[0];

    if (!profile) {
        ctx.stash.profileNotFound = true;
        ctx.stash.authorized = false;
        return { authorized: false };
    }

    ctx.stash.isOwner = false;
    ctx.stash.profile = profile;
    ctx.stash.profileId = profile.profileId;
    return profile;
}