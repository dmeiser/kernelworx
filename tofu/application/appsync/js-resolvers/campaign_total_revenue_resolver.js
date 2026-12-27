import { util, runtime } from '@aws-appsync/utils';

// Campaign total-revenue field resolver (#746).
//
// Two read paths, same semantics as the VTL resolver this replaced:
//   1. Migrated campaigns carry the denormalized totalRevenueCents counter on
//      the item, served directly - every writer sends whole numbers of cents
//      and the stored DynamoDB decimal is exact, so no rounding is needed on
//      this path (there is no float anywhere to round).
//   2. Campaigns that predate the counters fall back to projecting
//      totalAmountCents from the orders table and summing. The sum is integer
//      addition, exact up to 2^53 cents - VTL has no rounding helper
//      ($util.math only offers random*), which is one reason this resolver is
//      APPSYNC_JS and not a mapping template.
export function request(ctx) {
    if (ctx.source.totalRevenueCents !== undefined && ctx.source.totalRevenueCents !== null) {
        return runtime.earlyReturn(ctx.source.totalRevenueCents);
    }

    return {
        operation: 'Query',
        query: {
            expression: 'campaignId = :campaignId',
            expressionValues: util.dynamodb.toMapValues({ ':campaignId': ctx.source.campaignId })
        },
        projection: {
            expression: 'totalAmountCents'
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    let total = 0;
    for (const order of ctx.result.items) {
        if (typeof order.totalAmountCents === 'number' && Number.isFinite(order.totalAmountCents)) {
            total += order.totalAmountCents;
        }
    }
    return total;
}
