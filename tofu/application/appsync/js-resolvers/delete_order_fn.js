import { util, runtime } from '@aws-appsync/utils';
import { fulfillmentVersionGuard, currentFulfillmentVersion } from './lib/fulfillment_version.js';

const ordersTableName = '${orders_table_name}';
const orderFulfillmentsTableName = '${order_fulfillments_table_name}';
// DynamoDB TransactWriteItems caps at 100 actions; 1 slot is reserved for the Order DeleteItem.
const MAX_CHILDREN_PER_DELETE = 99;

export function request(ctx) {
    const order = ctx.stash.order;
    if (!order) {
        return runtime.earlyReturn(true);
    }

    const children = Array.isArray(ctx.stash.fulfillmentKeys) ? ctx.stash.fulfillmentKeys : [];
    if (ctx.stash.fulfillmentSweepIncomplete === true || children.length > MAX_CHILDREN_PER_DELETE) {
        util.error(
            'This order has more than 99 fulfillment records and cannot be deleted in one atomic write; nothing was deleted',
            'CONFLICT',
            null,
            {
                subcode: 'OPERATION_TOO_LARGE',
                maxChildren: MAX_CHILDREN_PER_DELETE,
                maxActions: MAX_CHILDREN_PER_DELETE + 1
            }
        );
        return null;
    }

    const revenue = typeof order.totalAmount === 'number' ? -order.totalAmount : 0;
    ctx.stash.totalsDelta = {
        profileId: order.profileId,
        campaignId: order.campaignId,
        count: -1,
        revenue: revenue
    };

    const orderKey = util.dynamodb.toMapValues({ campaignId: order.campaignId, orderId: order.orderId });
    const guard = versionCondition(currentFulfillmentVersion(order));

    const childDeletes = [];
    for (const child of children) {
        childDeletes.push({
            table: orderFulfillmentsTableName,
            operation: 'DeleteItem',
            key: util.dynamodb.toMapValues({ pk: child.pk, sk: child.sk })
        });
    }

    if (childDeletes.length === 0) {
        return {
            operation: 'DeleteItem',
            key: orderKey,
            condition: guard
        };
    }

    childDeletes.push({
        table: ordersTableName,
        operation: 'DeleteItem',
        key: orderKey,
        condition: guard
    });
    return {
        operation: 'TransactWriteItems',
        transactItems: childDeletes
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (isConditionFailure(ctx.error)) {
            util.error(
                'This order changed while the delete was in flight; no order was deleted, re-read it and try again',
                'CONFLICT'
            );
            return null;
        }
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }
    return true;
}

function versionCondition(observedVersion) {
    const guard = fulfillmentVersionGuard(observedVersion);
    return {
        expression: guard.expression,
        expressionNames: guard.expressionNames,
        expressionValues: util.dynamodb.toMapValues(guard.expressionValues)
    };
}

function isConditionFailure(error) {
    const type = error && error.type !== undefined ? error.type : '';
    const message = error && typeof error.message === 'string' ? error.message : '';
    return type === 'DynamoDB:ConditionalCheckFailedException'
        || type === 'ConditionalCheckFailedException'
        || message.indexOf('ConditionalCheckFailed') !== -1;
}
