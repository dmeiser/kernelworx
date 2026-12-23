import { util, runtime } from '@aws-appsync/utils';
import { fulfillmentVersionGuard, currentFulfillmentVersion } from './lib/fulfillment_version.js';

function isNonEmptyValue(value) {
    if (value === null || value === undefined) {
        return false;
    }
    if (typeof value === 'string') {
        return value.trim().length > 0;
    }
    return value ? true : false;
}

function isPositiveStringNumber(raw) {
    const trimmed = raw.trim();
    if (trimmed.length === 0 || trimmed.startsWith('-')) {
        return false;
    }
    const start = trimmed.startsWith('+') ? 1 : 0;
    const digits = '0123456789';
    let seenDot = false;
    let seenNonZero = false;
    for (const ch of trimmed.substring(start)) {
        if (ch === '.' && !seenDot) {
            seenDot = true;
        } else {
            const d = digits.indexOf(ch);
            if (d === -1) {
                return false;
            }
            if (d > 0) {
                seenNonZero = true;
            }
        }
    }
    return seenNonZero;
}

function hasFulfilledLineItems(order) {
    if (!Array.isArray(order.lineItems)) {
        return false;
    }
    for (const line of order.lineItems) {
        if (line && typeof line === 'object') {
            const qty = line.fulfilledQuantity;
            if (typeof qty === 'number' && qty > 0) {
                return true;
            }
            if (typeof qty === 'string' && isPositiveStringNumber(qty)) {
                return true;
            }
        }
    }
    return false;
}

export function request(ctx) {
    const order = ctx.stash.order;
    if (!order) {
        return runtime.earlyReturn(true);
    }

    if (isNonEmptyValue(order.unitId) || isNonEmptyValue(order.unitCampaignId)) {
        util.error(
            'Orders linked to a Unit or Unit Campaign cannot be hard-deleted; nothing was deleted',
            'CONFLICT'
        );
        return null;
    }

    if (hasFulfilledLineItems(order)) {
        util.error(
            'Orders with fulfilled line items cannot be hard-deleted; nothing was deleted',
            'CONFLICT'
        );
        return null;
    }

    const children = ctx.stash.fulfillmentKeys;
    if (
        !Array.isArray(children)
        || (ctx.stash.fulfillmentSweepIncomplete !== false && ctx.stash.fulfillmentSweepIncomplete !== true)
    ) {
        util.error('The fulfillment history for this order could not be verified; nothing was deleted', 'INTERNAL_ERROR');
        return null;
    }
    if (ctx.stash.fulfillmentSweepIncomplete === true || children.length > 0) {
        util.error(
            'Orders with fulfillment history cannot be hard-deleted; nothing was deleted',
            'CONFLICT'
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

    return {
        operation: 'DeleteItem',
        key: util.dynamodb.toMapValues({ campaignId: order.campaignId, orderId: order.orderId }),
        condition: versionCondition(currentFulfillmentVersion(order))
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (isRetryableTransactionError(ctx.error)) {
            util.error('Temporarily unable to delete order. Please retry', 'RESOURCE_BUSY');
            return null;
        }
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

function isRetryableTransactionError(error) {
    const type = error && error.type !== undefined ? error.type : '';
    const message = error && typeof error.message === 'string' ? error.message : '';
    return type === 'DynamoDB:TransactionConflictException'
        || type === 'TransactionConflictException'
        || type === 'DynamoDB:TransactionInProgressException'
        || type === 'TransactionInProgressException'
        || type === 'DynamoDB:ThrottlingException'
        || type === 'ThrottlingException'
        || type === 'DynamoDB:ProvisionedThroughputExceededException'
        || type === 'ProvisionedThroughputExceededException'
        || type === 'DynamoDB:TooManyRequestsException'
        || type === 'TooManyRequestsException'
        || type === 'DynamoDB:RequestLimitExceeded'
        || type === 'RequestLimitExceeded'
        || message.indexOf('TransactionConflict') !== -1
        || message.indexOf('ThrottlingError') !== -1
        || message.indexOf('ProvisionedThroughputExceeded') !== -1
        || message.indexOf('RequestLimitExceeded') !== -1;
}

function isConditionFailure(error) {
    const type = error && error.type !== undefined ? error.type : '';
    const message = error && typeof error.message === 'string' ? error.message : '';
    return type === 'DynamoDB:ConditionalCheckFailedException'
        || type === 'ConditionalCheckFailedException'
        || message.indexOf('ConditionalCheckFailed') !== -1;
}
