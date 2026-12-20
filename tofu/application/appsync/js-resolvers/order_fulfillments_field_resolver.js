import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

// Uses string sort key: APPSYNC_JS rejects .sort() comparators (ADR-0007).
const MAX_PAGE_LIMIT = 100;
const DEFAULT_PAGE_LIMIT = 50;

const HIDDEN_ADMIN_FIELDS = ['actorAccountId', 'inventoryMovementId', 'pk', 'sk', 'entityType'];

export function request(ctx) {
    const pk = normalizeIdOrPrefix(ctx.source.orderId, 'ORDER#');
    const page = ctx.args && ctx.args.page ? ctx.args.page : null;

    const queryRequest = {
        operation: 'Query',
        index: null,
        consistentRead: true,
        scanIndexForward: false,
        limit: pageLimit(page),
        query: {
            expression: 'pk = :pk',
            expressionValues: util.dynamodb.toMapValues({ ':pk': pk }),
        },
    };
    if (page && typeof page.cursor === 'string' && page.cursor !== '') {
        queryRequest.nextToken = page.cursor;
    }
    return queryRequest;
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const result = ctx.result || {};
    const items = Array.isArray(result.items) ? result.items : [];
    const endCursor = result.nextToken ? result.nextToken : null;

    return {
        items: chronological(items).map(toParticipantRow),
        pageInfo: {
            endCursor: endCursor,
            hasNextPage: endCursor !== null,
        },
    };
}

function pageLimit(page) {
    if (page && typeof page.limit === 'number' && page.limit > 0) {
        return Math.min(page.limit, MAX_PAGE_LIMIT);
    }
    return DEFAULT_PAGE_LIMIT;
}

// Composite string key avoids .sort() comparator rejected by APPSYNC_JS (ADR-0007).
function chronological(items) {
    const keyed = [];
    const byKey = {};
    for (const item of items) {
        const key = (item.createdAt == null ? '' : item.createdAt + '') + '|' + (item.fulfillmentId == null ? '' : item.fulfillmentId + '');
        keyed.push(key);
        byKey[key] = item;
    }
    keyed.sort();
    const ordered = [];
    for (const key of keyed) {
        ordered.push(byKey[key]);
    }
    return ordered;
}

function toParticipantRow(item) {
    const row = {};
    for (const key of Object.keys(item)) {
        if (HIDDEN_ADMIN_FIELDS.indexOf(key) === -1) {
            row[key] = item[key];
        }
    }
    return row;
}
