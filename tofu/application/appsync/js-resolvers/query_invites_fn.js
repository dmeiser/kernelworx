import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    if (!ctx.stash.isOwner) {
        return {
            operation: 'Query',
            index: 'profileId-index',
            query: {
                expression: 'profileId = :profileId',
                expressionValues: util.dynamodb.toMapValues({ ':profileId': 'NOOP' })
            }
        };
    }
    
    const profileId = ctx.args.profileId;
    const dbProfileId = normalizeIdOrPrefix(profileId, 'PROFILE#');
    
    return {
        operation: 'Query',
        index: 'profileId-index',
        query: {
            expression: 'profileId = :profileId',
            expressionValues: util.dynamodb.toMapValues({
                ':profileId': dbProfileId
            })
        },
        scanIndexForward: false
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    if (!ctx.stash.isOwner) {
        return [];
    }
    
    const items = ctx.result.items || [];
    const nowEpochSeconds = Math.floor(util.time.nowEpochSeconds());
    
    const validItems = items.filter((item) => {
        if (item.expiresAt && item.expiresAt < nowEpochSeconds) {
            return false;
        }
        
        if (item.used === true || item.usedAt) {
            return false;
        }
        
        return true;
    });
    
    const transformedItems = validItems.map((item) => {
        return {
            inviteCode: item.inviteCode,
            profileId: item.profileId,
            permissions: item.permissions,
            expiresAt: util.time.epochMilliSecondsToISO8601(item.expiresAt * 1000),
            createdAt: item.createdAt,
            createdByAccountId: item.createdBy
        };
    });
    
    return transformedItems;
}
