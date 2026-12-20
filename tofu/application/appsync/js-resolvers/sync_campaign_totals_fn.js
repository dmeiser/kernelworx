import { util, runtime } from '@aws-appsync/utils';
import { isConditionFailure } from './lib/public_order.js';

// Runs after order write; APPSYNC_JS allows one datastore call per function (ADR-0008).
export function request(ctx) {
    const delta = ctx.stash ? ctx.stash.totalsDelta : null;

    if (!delta || (delta.count === 0 && delta.revenue === 0)) {
        return runtime.earlyReturn(ctx.prev.result);
    }

    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({ profileId: delta.profileId, campaignId: delta.campaignId }),
        update: {
            expression: 'ADD #totalOrders :count, #totalRevenue :revenue',
            expressionNames: { '#totalOrders': 'totalOrders', '#totalRevenue': 'totalRevenue' },
            expressionValues: util.dynamodb.toMapValues({
                ':count': delta.count,
                ':revenue': roundToCents(delta.revenue)
            })
        },
        condition: {
            expression: 'attribute_exists(campaignId)'
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (isConditionFailure(ctx.error)) {
            return ctx.prev.result;
        }
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }
    return ctx.prev.result;
}

function roundToCents(value) {
    return Math.round(value * 100) / 100;
}
