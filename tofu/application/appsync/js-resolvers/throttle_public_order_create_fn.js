import { util } from '@aws-appsync/utils';
import { PUBLIC_ORDER_UNAVAILABLE } from './lib/public_order.js';

const WINDOW_SECONDS = 60;
const MAX_CREATES_PER_WINDOW = 5;
const ITEM_TTL_PADDING_SECONDS = 120;

export function request(ctx) {
    const stash = ctx.stash || {};
    const token = stash.publicOrderToken;

    if (!token) {
        util.error(PUBLIC_ORDER_UNAVAILABLE, 'NOT_FOUND');
        return null;
    }

    const now = Math.floor(util.time.nowEpochSeconds());
    const windowStart = Math.floor(now / WINDOW_SECONDS) * WINDOW_SECONDS;

    return {
        operation: 'UpdateItem',
        key: util.dynamodb.toMapValues({ key: token + '#' + windowStart }),
        update: {
            expression: 'ADD #n :one SET #expiresAt = :expiresAt',
            expressionNames: { '#n': 'n', '#expiresAt': 'expiresAt' },
            expressionValues: util.dynamodb.toMapValues({
                ':one': 1,
                ':expiresAt': windowStart + ITEM_TTL_PADDING_SECONDS
            })
        },
        condition: {
            expression: 'attribute_not_exists(#n) OR #n < :limit',
            expressionValues: util.dynamodb.toMapValues({ ':limit': MAX_CREATES_PER_WINDOW })
        }
    };
}

export function response(ctx) {
    if (ctx.error) {
        console.error('PUBLIC_ORDER_CAP_REJECTED');
        util.error('This campaign has reached its public order limit', 'PUBLIC_ORDER_LIMIT_EXCEEDED');
        return null;
    }

    return { allowed: true };
}
