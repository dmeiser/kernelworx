import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix, stripIdPrefix } from './lib/ids.js';

export function request(ctx) {
    const createdBy = normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#');
    return {
        operation: 'Query',
        index: 'GSI1',
        query: {
            expression: 'createdBy = :createdBy',
            expressionValues: util.dynamodb.toMapValues({ ':createdBy': createdBy })
        },
        scanIndexForward: false
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    const items = ctx.result.items || [];
    const activeItems = [];
    for (const item of items) {
        if (item.isActive == null) {
            item.isActive = true;
        }
        
        if (item.isActive !== false) {
            if (item && item.createdBy) {
                item.createdBy = stripIdPrefix(item.createdBy, 'ACCOUNT#');
            }
            activeItems.push(item);
        }
    }
    return activeItems;
}
