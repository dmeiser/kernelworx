import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const profileId = ctx.args.input.profileId;
    const targetAccountId = ctx.args.input.targetAccountId;
    
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');
    
    const dbTargetAccountId = normalizeIdOrPrefix(targetAccountId, 'ACCOUNT#');

    const callerAccountId = normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#');

    return {
        operation: 'DeleteItem',
        key: util.dynamodb.toMapValues({ 
            profileId: dbProfileId, 
            targetAccountId: dbTargetAccountId 
        }),
        condition: {
            expression: 'attribute_not_exists(ownerAccountId) OR ownerAccountId = :caller',
            expressionValues: util.dynamodb.toMapValues({ ':caller': callerAccountId })
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:ConditionalCheckFailedException') {
            util.error('Not authorized to revoke this share or share not found', 'FORBIDDEN');
        }
        util.error(ctx.error.message, ctx.error.type);
    }
    return true;
}
