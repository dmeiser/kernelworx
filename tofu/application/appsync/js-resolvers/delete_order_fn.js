import { util, runtime } from '@aws-appsync/utils';
import { fulfillmentVersionGuard, currentFulfillmentVersion } from './lib/fulfillment_version.js';

const ordersTableName = '${orders_table_name}';
const orderFulfillmentsTableName = '${order_fulfillments_table_name}';

export function request(ctx) {
    const order = ctx.stash.order;
    if (!order) {
        return runtime.earlyReturn(true);
    }

    const revenue = typeof order.totalAmount === 'number' ? -order.totalAmount : 0;
    const sweepBatchOnly = ctx.stash.fulfillmentSweepIncomplete === true;
    if (!sweepBatchOnly) {
        ctx.stash.totalsDelta = {
            profileId: order.profileId,
            campaignId: order.campaignId,
            count: -1,
            revenue: revenue
        };
    }
    ctx.stash.sweepBatchOnly = sweepBatchOnly;

    const children = Array.isArray(ctx.stash.fulfillmentKeys) ? ctx.stash.fulfillmentKeys : [];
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

    if (sweepBatchOnly) {
        ctx.stash.sweptRecords = childDeletes.length;
        const transactItems = [{
            table: ordersTableName,
            operation: 'ConditionCheck',
            key: orderKey,
            condition: guard
        }];
        for (const item of childDeletes) {
            transactItems.push(item);
        }
        return {
            operation: 'TransactWriteItems',
            transactItems: transactItems
        };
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
    if (ctx.stash && ctx.stash.sweepBatchOnly) {
        // Avoids unproven APPSYNC_JS refusal seen in deploy run 44263282600 (ADR-0007).
        util.error(
            'This order has more fulfillment history than one delete can remove; ' +
                (ctx.stash.sweptRecords || 0) + ' record(s) were just removed and the order is still present. Delete the order again to remove the rest',
            'RESOURCE_BUSY'
        );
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
