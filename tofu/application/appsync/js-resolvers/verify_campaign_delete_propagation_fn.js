import { util } from '@aws-appsync/utils';

const NOOP_PROFILE_ID = 'NOOP';
const NOOP_CAMPAIGN_ID = 'NOOP';

export function request(ctx) {
    const campaign = ctx.stash.campaign;

    if (!campaign) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ profileId: NOOP_PROFILE_ID, campaignId: NOOP_CAMPAIGN_ID }),
            consistentRead: true
        };
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ profileId: campaign.profileId, campaignId: campaign.campaignId }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (!ctx.stash.campaign) {
        return true;
    }

    if (ctx.result) {
        util.error('Campaign deletion could not be confirmed; please retry', 'ConflictException');
    }

    return true;
}
