import { util, runtime } from '@aws-appsync/utils';

export function request(ctx) {
    if (!ctx.stash || ctx.stash.latestActiveCampaignResolved !== true) {
        return runtime.earlyReturn(ctx.prev.result);
    }

    const profile = ctx.stash.profile || {};
    if (!profile.ownerAccountId || !profile.profileId) {
        util.error('Profile not found in stash for latestCampaignId refresh', 'InternalError');
    }

    const key = util.dynamodb.toMapValues({
        ownerAccountId: profile.ownerAccountId,
        profileId: profile.profileId,
    });

    if (ctx.stash.latestActiveCampaignId) {
        return {
            operation: 'UpdateItem',
            key: key,
            update: {
                expression: 'SET latestCampaignId = :campaignId',
                expressionValues: util.dynamodb.toMapValues({
                    ':campaignId': ctx.stash.latestActiveCampaignId,
                }),
            },
        };
    }

    return {
        operation: 'UpdateItem',
        key: key,
        update: {
            expression: 'REMOVE latestCampaignId',
        },
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    return ctx.prev.result;
}
