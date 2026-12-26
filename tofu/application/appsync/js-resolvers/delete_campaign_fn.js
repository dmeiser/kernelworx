import { util } from '@aws-appsync/utils';

export function request(ctx) {
    const campaign = ctx.stash.campaign;
    
    if (!campaign) {
        ctx.stash.skipDelete = true;
        return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ profileId: 'NOOP', campaignId: 'NOOP' })
        };
    }
    
    const claimToken = ctx.stash.claimToken;
    if (!claimToken) {
        util.error('Campaign deletion claim is missing; retry deleteCampaign', 'CONFLICT');
        return null;
    }

    return {
        operation: 'DeleteItem',
        key: util.dynamodb.toMapValues({ profileId: campaign.profileId, campaignId: campaign.campaignId }),
        condition: {
            expression: '#deletionPending = :deletionPending',
            expressionNames: {
                '#deletionPending': 'deletionPending'
            },
            expressionValues: util.dynamodb.toMapValues({ ':deletionPending': claimToken })
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:ConditionalCheckFailedException') {
            util.error('Campaign deletion claim is missing; retry deleteCampaign', 'CONFLICT');
            return null;
        }
        util.error(ctx.error.message, ctx.error.type);
    }
    return true;
}
