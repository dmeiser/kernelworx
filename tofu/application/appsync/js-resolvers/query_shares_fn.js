import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix, stripIdPrefix } from './lib/ids.js';

export function request(ctx) {
    if (!ctx.stash.isOwner && !ctx.stash.hasWritePermission) {
        return {
        operation: 'Query',
        query: {
            expression: 'profileId = :profileId',
            expressionValues: util.dynamodb.toMapValues({ 
                ':profileId': 'NONEXISTENT'
            })
        }
        };
    }
    
    const profileId = ctx.args.profileId;
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');
    return {
        operation: 'Query',
        query: {
        expression: 'profileId = :profileId',
        expressionValues: util.dynamodb.toMapValues({ 
            ':profileId': dbProfileId
        })
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    const items = ctx.result.items || [];
    return items.map(item => ({
        ...item,
        targetAccountId: stripIdPrefix(item.targetAccountId, 'ACCOUNT#')
    }));
}
