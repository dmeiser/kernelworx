import { util, runtime } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const MAX_CHILDREN_PER_DELETE = 99;

export function request(ctx) {
    const order = ctx.stash.order;
    if (!order) {
        ctx.stash.fulfillmentKeys = null;
        ctx.stash.fulfillmentSweepIncomplete = false;
        return runtime.earlyReturn(null);
    }

    const pk = normalizeIdOrPrefix(order.orderId, 'ORDER#');
    return {
        operation: 'Query',
        index: null,
        consistentRead: true,
        // Probe one past the 99-child cap so an exact 99-row partition that fits in one
        // Query page finishes with a null continuation. A 1 MB page cut short also yields a
        // continuation token and refuses fail-safe, even at 99 rows or fewer.
        limit: MAX_CHILDREN_PER_DELETE + 1,
        query: {
            expression: 'pk = :pk',
            expressionValues: util.dynamodb.toMapValues({ ':pk': pk })
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    const result = ctx.result || {};
    const items = Array.isArray(result.items) ? result.items : [];
    const continuation = result.nextToken ? result.nextToken : null;

    const keys = [];
    for (const item of items) {
        if (!item || typeof item.pk !== 'string' || typeof item.sk !== 'string') {
            util.error('The fulfillment history for this order could not be verified; nothing was deleted', 'INTERNAL_ERROR');
            return null;
        }
        keys.push({ pk: item.pk, sk: item.sk });
    }
    ctx.stash.fulfillmentKeys = keys;
    ctx.stash.fulfillmentSweepIncomplete = continuation !== null;
    ctx.stash.fulfillmentContinuation = continuation;
    return keys;
}
