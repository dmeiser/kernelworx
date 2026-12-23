import { util } from '@aws-appsync/utils';

export function request(ctx) {
    const profile = (ctx.stash && ctx.stash.profile) || {};
    const campaign = (ctx.stash && ctx.stash.createdCampaign) || ctx.prev.result || {};

    if (!profile.ownerAccountId || !profile.profileId) {
        util.error('Profile not found in stash for latestCampaignId write', 'InternalError');
    }
    if (!campaign.campaignId) {
        util.error('Created campaign not found for latestCampaignId write', 'InternalError');
    }
    // A replayed or inactive campaign must not overwrite the pointer to a newer ACTIVE campaign.
    if (campaign.isActive === false || (ctx.stash && ctx.stash.campaignReplayed)) {
        ctx.stash.skipLatestStamp = true;
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({
                profileId: 'NOOP',
                ownerAccountId: 'NOOP',
            }),
        };
    }

    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({
            ownerAccountId: profile.ownerAccountId,
            profileId: profile.profileId,
        }),
        update: {
            expression: 'SET latestCampaignId = :campaignId',
            expressionValues: util.dynamodb.toMapValues({
                ':campaignId': campaign.campaignId,
            }),
        },
    };
}

export function response(ctx) {
    if (ctx.stash && ctx.stash.skipLatestStamp) {
        return ctx.prev.result;
    }
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    return ctx.prev.result;
}
