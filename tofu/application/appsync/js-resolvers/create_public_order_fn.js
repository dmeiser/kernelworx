import { util } from '@aws-appsync/utils';
import { enrichLineItems } from './lib/line_items.js';
import { buildOrderKey } from './lib/order_keys.js';
import { buildOrderSortKey } from './lib/order_sort_key.js';
import { composePublicOrderReceipt, PUBLIC_ORDER_CAP, isConditionFailure } from './lib/public_order.js';
import { orderOrigin, membershipGuardCurrencyCheck, cancelledTransactIndexes, isRetryableTransactError } from './lib/order_origin.js';

const ordersTableName = '${orders_table_name}';
const campaignsTableName = '${campaigns_table_name}';
const unitCampaignsTableName = '${unit_campaigns_table_name}';

// publicCreateOrder is at AppSync's 10-function cap; totals update rides in this transaction (ADR-0008).
export function request(ctx) {
    const stash = ctx.stash || {};
    const campaign = stash.campaign;
    const catalog = stash.catalog;
    const mapped = stash.publicOrder;
    const profileId = stash.profileId;
    const campaignId = stash.campaignId;

    if (!campaign || !catalog || !mapped || !profileId || !campaignId) {
        util.error('Order could not be written', 'INTERNAL_ERROR');
        return null;
    }

    if (catalog.isDeleted === true) {
        util.error('Catalog is not available for this campaign', 'INVALID_INPUT');
        return null;
    }

    const enriched = enrichLineItems(mapped.lineItems, catalog);

    const orderId = buildOrderKey(campaignId, util.autoId());
    const now = util.time.nowISO8601();

    const orderItem = {
        orderId: orderId,
        profileId: profileId,
        campaignId: campaignId,
        customerName: mapped.customerName,
        customerFirstName: mapped.customerFirstName,
        customerLastName: mapped.customerLastName,
        sellerName: typeof stash.sellerName === 'string' ? stash.sellerName : '',
        orderDate: mapped.orderDate,
        paymentMethod: mapped.paymentMethod,
        lineItems: enriched.enrichedLineItems,
        totalAmount: enriched.totalAmountCents / 100,
        orderSource: 'PUBLIC',
        status: 'NEW',
        receiptToken: util.autoId(),
        createdAt: now,
        updatedAt: now
    };

    const origin = orderOrigin(stash.membershipGuard);
    if (origin.unitCampaignId !== null && origin.unitCampaignId !== '') {
        orderItem.unitId = origin.unitId;
        orderItem.unitCampaignId = origin.unitCampaignId;
        orderItem.orderSortKey = buildOrderSortKey(orderItem.orderDate, now, orderId);
    }

    if (mapped.customerEmail) {
        orderItem.customerEmail = mapped.customerEmail;
    }
    if (mapped.customerPhone) {
        orderItem.customerPhone = mapped.customerPhone;
    }
    if (mapped.customerAddress) {
        orderItem.customerAddress = mapped.customerAddress;
    }
    if (mapped.notes) {
        orderItem.notes = mapped.notes;
    }

    for (const lineItem of enriched.enrichedLineItems) {
        if (typeof lineItem.productName !== 'string') {
            lineItem.productName = null;
        }
    }

    if (ctx.stash) {
        ctx.stash.orderItem = orderItem;
    }

    const transactItems = [
        {
            operation: 'UpdateItem',
            table: campaignsTableName,
            key: util.dynamodb.toMapValues({ profileId: profileId, campaignId: campaignId }),
            update: {
                expression: 'ADD #publicOrderCount :one, #totalOrders :one, #totalRevenue :amount',
                expressionNames: { '#publicOrderCount': 'publicOrderCount', '#totalOrders': 'totalOrders', '#totalRevenue': 'totalRevenue' },
                expressionValues: util.dynamodb.toMapValues({ ':one': 1, ':amount': orderItem.totalAmount })
            },
            condition: {
                expression: 'attribute_exists(campaignId) AND attribute_not_exists(#deletionPending) AND (attribute_not_exists(#publicOrderCount) OR #publicOrderCount < :cap)',
                expressionNames: { '#publicOrderCount': 'publicOrderCount', '#deletionPending': 'deletionPending' },
                expressionValues: util.dynamodb.toMapValues({ ':cap': PUBLIC_ORDER_CAP })
            }
        },
        {
            operation: 'PutItem',
            table: ordersTableName,
            key: util.dynamodb.toMapValues({ campaignId: campaignId, orderId: orderId }),
            attributeValues: util.dynamodb.toMapValues(orderItem)
        }
    ];
    const guardPin = membershipGuardCurrencyCheck(unitCampaignsTableName, campaignId, stash.membershipGuard);
    transactItems.push(guardPin);
    return {
        operation: 'TransactWriteItems',
        transactItems: transactItems
    };
}

export function response(ctx) {
    if (ctx.error) {
        if (isRetryableTransactError(ctx.error)) {
            util.error('Temporarily unable to place order. Please retry', 'RESOURCE_BUSY');
            return null;
        }
        if (ctx.error.type === 'DynamoDB:TransactionCanceledException') {
            const failed = cancelledTransactIndexes(ctx.error);
            if (failed.indexOf(2) !== -1) {
                util.error('The campaign changed while this order was being placed; try again', 'CONFLICT');
                return null;
            }
            console.error('PUBLIC_ORDER_CAP_REJECTED');
            util.error('This campaign has reached its public order limit', 'PUBLIC_ORDER_LIMIT_EXCEEDED');
            return null;
        }
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }

    const orderResult = ctx.stash && ctx.stash.orderItem;
    if (!orderResult) {
        util.error('Order could not be written', 'INTERNAL_ERROR');
        return null;
    }

    return composePublicOrderReceipt(orderResult);
}
