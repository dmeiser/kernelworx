import { util } from '@aws-appsync/utils';

const NOOP_CAMPAIGN_ID = 'NOOP';
const NOOP_ORDER_ID = 'NOOP';

export function request(ctx) {
    const order = ctx.stash.order;

    if (!order) {
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ campaignId: NOOP_CAMPAIGN_ID, orderId: NOOP_ORDER_ID }),
            consistentRead: true
        };
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ campaignId: order.campaignId, orderId: order.orderId }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (!ctx.stash.order) {
        return true;
    }

    if (ctx.result) {
        util.error('Order deletion could not be confirmed; please retry', 'ConflictException');
    }

    return true;
}
