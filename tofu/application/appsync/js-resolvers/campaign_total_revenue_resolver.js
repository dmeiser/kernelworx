import { util, runtime } from '@aws-appsync/utils';

// Round to cents to avoid IEEE-754 drift; APPSYNC_JS used because VTL lacks rounding (ADR-0008).
export function request(ctx) {
    if (ctx.source.totalRevenue !== undefined && ctx.source.totalRevenue !== null) {
        return runtime.earlyReturn(roundToCents(ctx.source.totalRevenue));
    }

    return {
        operation: 'Query',
        query: {
            expression: 'campaignId = :campaignId',
            expressionValues: util.dynamodb.toMapValues({ ':campaignId': ctx.source.campaignId })
        },
        projection: {
            expression: 'totalAmount'
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    let total = 0;
    for (const order of ctx.result.items) {
        total += order.totalAmount;
    }
    return roundToCents(total);
}

function roundToCents(value) {
    return Math.round(value * 100) / 100;
}
