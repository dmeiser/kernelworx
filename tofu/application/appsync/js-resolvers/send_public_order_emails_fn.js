import { util, runtime } from '@aws-appsync/utils';

export const SEND_ORDER_EMAILS_OPERATION = 'send_order_emails';

export function request(ctx) {
    const stash = ctx.stash || {};
    const receipt = ctx.prev && ctx.prev.result ? ctx.prev.result : null;
    const orderItem = stash.orderItem;
    const campaign = stash.campaign || {};

    if (!receipt || typeof receipt.orderId !== 'string' || !orderItem) {
        if (receipt) {
            receipt.confirmationEmailSent = false;
        }
        return runtime.earlyReturn(receipt);
    }

    return {
        operation: 'Invoke',
        payload: {
            operation: SEND_ORDER_EMAILS_OPERATION,
            order: orderItem,
            ownerAccountId: typeof stash.ownerAccountId === 'string' ? stash.ownerAccountId : '',
            campaignName: typeof campaign.campaignName === 'string' ? campaign.campaignName : '',
            receiptUrl: typeof receipt.receiptUrl === 'string' ? receipt.receiptUrl : null,
        },
    };
}

export function response(ctx) {
    const receipt = ctx.prev && ctx.prev.result ? ctx.prev.result : null;
    if (!receipt || typeof receipt.orderId !== 'string') {
        util.error('Order could not be placed', 'INTERNAL_ERROR');
        return null;
    }

    if (ctx.error) {
        receipt.confirmationEmailSent = false;
        return receipt;
    }

    const result = ctx.result || {};
    if (result.__isError) {
        receipt.confirmationEmailSent = false;
        return receipt;
    }

    receipt.confirmationEmailSent = result.confirmationEmailSent === true;
    return receipt;
}
