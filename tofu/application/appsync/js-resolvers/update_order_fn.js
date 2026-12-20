import { util } from '@aws-appsync/utils';
import { validatePhone, validateAddress } from './lib/validation.js';
import { enrichLineItems } from './lib/line_items.js';
import { fulfillmentVersionGuard, currentFulfillmentVersion, nextFulfillmentVersion } from './lib/fulfillment_version.js';
import { normalizeIdOrPrefix } from './lib/ids.js';
import { buildOrderSortKey } from './lib/order_sort_key.js';

function applyStatusUpdate(input, order, updates, exprValues, exprNames, ctx) {
    // Check key presence: APPSYNC_JS may deliver omitted nullable fields as null.
    if (!Object.hasOwn(input, 'status')) {
        return true;
    }
    if (input.status === null) {
        util.error('status cannot be null; omit the field to leave the status unchanged', 'INVALID_INPUT');
        return false;
    }
    if (input.status !== 'CONFIRMED') {
        util.error('Only CONFIRMED can be set on an order status', 'INVALID_INPUT');
        return false;
    }
    if (!order || order.orderSource !== 'PUBLIC') {
        util.error('status can only be set on public orders', 'INVALID_INPUT');
        return false;
    }
    if (order.status === 'CONFIRMED') {
        util.error('Order is already confirmed; there is no path back from CONFIRMED', 'INVALID_INPUT');
        return false;
    }
    updates.push('#status = :status');
    exprValues[':status'] = input.status;
    exprNames['#status'] = 'status';
    
    const callerSub = ctx.identity && ctx.identity.sub ? ctx.identity.sub : '';
    const confirmedBy = normalizeIdOrPrefix(callerSub, 'ACCOUNT#');
    updates.push('#confirmedBy = :confirmedBy');
    exprValues[':confirmedBy'] = confirmedBy;
    exprNames['#confirmedBy'] = 'confirmedBy';
    
    updates.push('#confirmedAt = :confirmedAt');
    exprValues[':confirmedAt'] = util.time.nowISO8601();
    exprNames['#confirmedAt'] = 'confirmedAt';
    
    return true;
}

function validateOrderDate(orderDate) {
    if (!orderDate || typeof orderDate !== 'string' || !orderDate.trim()) {
        util.error('Order date is required', 'INVALID_INPUT');
        return false;
    }
    return true;
}

export function request(ctx) {
    const order = ctx.stash.order;
    const input = ctx.args.input || ctx.args;
    const catalog = ctx.stash.catalog;

    const updates = [];
    const removes = [];
    const exprValues = {};
    const exprNames = {};

    if (input.customerName !== undefined) {
        if (typeof input.customerName !== 'string' || !input.customerName.trim()) {
            util.error('Customer name cannot be empty', 'INVALID_INPUT');
            return;
        }
        updates.push('customerName = :customerName');
        exprValues[':customerName'] = input.customerName;
    }
    if (input.customerPhone !== undefined) {
        const phoneValue = input.customerPhone != null ? `${input.customerPhone}`.trim() : '';
        if (phoneValue === '') {
            updates.push('customerPhone = :customerPhone');
            exprValues[':customerPhone'] = null;
        } else {
            const phoneResult = validatePhone(phoneValue);
            if (!phoneResult.valid) {
                util.error(phoneResult.error, 'INVALID_INPUT');
                return;
            }
            updates.push('customerPhone = :customerPhone');
            exprValues[':customerPhone'] = phoneResult.value;
        }
    }
    if (input.customerAddress !== undefined && input.customerAddress !== null) {
        const addressResult = validateAddress(input.customerAddress);
        if (!addressResult.valid) {
            util.error(addressResult.error, 'INVALID_INPUT');
            return;
        }
        updates.push('customerAddress = :customerAddress');
        exprValues[':customerAddress'] = input.customerAddress;
    }
    if (input && Object.hasOwn(input, 'paymentMethod')) {
        if (input.paymentMethod === null) {
            util.error('paymentMethod cannot be null; omit the field to keep the current value', 'INVALID_INPUT');
            return;
        }
        updates.push('paymentMethod = :paymentMethod');
        exprValues[':paymentMethod'] = input.paymentMethod;
    }
    if (input.orderDate !== undefined) {
        if (!validateOrderDate(input.orderDate)) {
            return;
        }
        updates.push('orderDate = :orderDate');
        exprValues[':orderDate'] = input.orderDate;
    }

    if (input.totalAmount !== undefined && input.lineItems === undefined) {
        util.error('totalAmount cannot be set directly without lineItems', 'INVALID_INPUT');
    }

    if (input.lineItems !== undefined) {
        if (!Array.isArray(input.lineItems) || input.lineItems.length === 0) {
            util.error('Order must have at least one line item', 'INVALID_INPUT');
        }

        if (!catalog) {
            util.error('Catalog not loaded for lineItems update', 'INTERNAL_ERROR');
        }

        const { enrichedLineItems, totalAmountCents } = enrichLineItems(
            input.lineItems,
            catalog,
            order && Array.isArray(order.lineItems) ? order.lineItems : []
        );

        updates.push('lineItems = :lineItems');
        exprValues[':lineItems'] = enrichedLineItems;

        const newTotal = totalAmountCents / 100;
        updates.push('totalAmount = :totalAmount');
        exprValues[':totalAmount'] = newTotal;

        const oldTotal = order && typeof order.totalAmount === 'number' ? order.totalAmount : 0;
        const revenueDelta = Math.round((newTotal - oldTotal) * 100) / 100;
        if (revenueDelta !== 0) {
            ctx.stash.totalsDelta = {
                profileId: order.profileId,
                campaignId: order.campaignId,
                count: 0,
                revenue: revenueDelta
            };
        }
    }

    if (input.notes !== undefined) {
        updates.push('notes = :notes');
        exprValues[':notes'] = input.notes;
    }

    if (!applyStatusUpdate(input, order, updates, exprValues, exprNames, ctx)) {
        return;
    }

    if (order && typeof order.unitCampaignId === 'string' && order.unitCampaignId !== '') {
        const effectiveOrderDate = input.orderDate !== undefined ? input.orderDate : (order.orderDate || order.createdAt);
        updates.push('orderSortKey = :orderSortKey');
        exprValues[':orderSortKey'] = buildOrderSortKey(effectiveOrderDate, order.createdAt, order.orderId);
    } else if (order && Object.hasOwn(order, 'unitCampaignId') && order.unitCampaignId === null) {
        removes.push('unitCampaignId');
    }

    updates.push('updatedAt = :updatedAt');
    exprValues[':updatedAt'] = util.time.nowISO8601();

    if (updates.length === 0 && removes.length === 0) {
        return order;
    }

    const observedVersion = currentFulfillmentVersion(order);
    updates.push('fulfillmentVersion = :nextFulfillmentVersion');
    exprValues[':nextFulfillmentVersion'] = nextFulfillmentVersion(observedVersion);
    const versionGuard = fulfillmentVersionGuard(observedVersion);

    const updateExpression =
        'SET ' + updates.join(', ') + (removes.length > 0 ? ' REMOVE ' + removes.join(', ') : '');

    const update = {
        expression: updateExpression,
        expressionValues: util.dynamodb.toMapValues(exprValues)
    };
    if (Object.keys(exprNames).length > 0) {
        update.expressionNames = exprNames;
    }

    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({ campaignId: order.campaignId, orderId: order.orderId }),
        update: update,
        condition: {
            expression: versionGuard.expression,
            expressionNames: versionGuard.expressionNames,
            expressionValues: util.dynamodb.toMapValues(versionGuard.expressionValues)
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (ctx.error.type === 'DynamoDB:ConditionalCheckFailedException') {
            util.error(
                'This order changed while the edit was being saved; re-read it and try again',
                'CONFLICT'
            );
            return null;
        }
        util.error(ctx.error.message, ctx.error.type);
    }
    const order = ctx.result;
    return order;
}
