import { util, runtime } from '@aws-appsync/utils';

export function request(ctx) {
    if (ctx.source.totalOrders !== undefined && ctx.source.totalOrders !== null) {
        return runtime.earlyReturn(ctx.source.totalOrders);
    }

    return {
        operation: 'Query',
        query: {
            expression: 'campaignId = :campaignId',
            expressionValues: util.dynamodb.toMapValues({ ':campaignId': ctx.source.campaignId })
        },
        select: 'COUNT'
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    return ctx.result.scannedCount;
}
