import { util, runtime } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const FIELD_NAME = 'Order.fulfillments';
const MAX_PAGE_LIMIT = 100;
const DEFAULT_PAGE_LIMIT = 50;
const CURSOR_MAX_LENGTH = 512;
const CURSOR_OFFSET_MAX_DIGITS = 15;

const HIDDEN_ADMIN_FIELDS = ['actorAccountId', 'inventoryMovementId', 'pk', 'sk', 'entityType'];

export function request(ctx) {
    const pk = normalizeIdOrPrefix(ctx.source.orderId, 'ORDER#');
    const page = ctx.args && ctx.args.page ? ctx.args.page : null;
    // Validates page.limit and page.cursor before the data source read; the Query is
    // intentionally unbounded and pagination windows in response(), so the returned values are unused here.
    pageLimit(page);
    pageOffset(pk, page);

    const hasCursor = page !== null && page.cursor !== null && page.cursor !== undefined;
    if (!hasCursor && hasNoFulfillments(ctx.source)) {
        return runtime.earlyReturn({
            items: [],
            pageInfo: {
                endCursor: null,
                hasNextPage: false,
            },
        });
    }

    const queryRequest = {
        operation: 'Query',
        index: null,
        consistentRead: true,
        scanIndexForward: true,
        query: {
            expression: 'pk = :pk',
            expressionValues: util.dynamodb.toMapValues({ ':pk': pk }),
        },
    };
    return queryRequest;
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const sourceId = ctx.source ? ctx.source.orderId : null;
    const pk = normalizeIdOrPrefix(sourceId, 'ORDER#');
    const page = ctx.args && ctx.args.page ? ctx.args.page : null;
    const limit = pageLimit(page);
    const offset = pageOffset(pk, page);

    const result = ctx.result || {};
    // AppSync does not auto-paginate the DynamoDB source; a returned nextToken means the
    // partition exceeded one 1MB Query and this in-memory sort would silently drop later
    // rows, so fail loudly (like query_my_shares_fn.js) with canonical ErrorCode INTERNAL_ERROR.
    if (result.nextToken) {
        util.error('order fulfillment history is too large to resolve in a single query', 'INTERNAL_ERROR');
    }
    const items = Array.isArray(result.items) ? result.items : [];
    const rows = chronological(items).map(toParticipantRow);

    // Offset cursor matches paginate_page in inventory_operations.py but is not stable
    // under concurrent writes: rows appended before the offset shift the window across pages.
    const window = rows.slice(offset, offset + limit);
    const hasNextPage = offset + window.length < rows.length;
    const endCursor = hasNextPage ? encodeCursor(pk, offset + window.length) : null;

    return {
        items: window,
        pageInfo: {
            endCursor,
            hasNextPage,
        },
    };
}

function pageLimit(page) {
    if (page === null || page === undefined) {
        return DEFAULT_PAGE_LIMIT;
    }
    const raw = page.limit;
    if (raw === null || raw === undefined) {
        return DEFAULT_PAGE_LIMIT;
    }
    if (typeof raw !== 'number' || !Number.isFinite(raw) || raw !== Math.floor(raw)) {
        util.error('page.limit must be an integer', 'INVALID_INPUT');
    }
    if (raw < 1 || raw > MAX_PAGE_LIMIT) {
        util.error('page.limit must be between 1 and ' + MAX_PAGE_LIMIT, 'INVALID_INPUT');
    }
    return raw;
}

function pageOffset(pk, page) {
    if (page === null || page === undefined) {
        return 0;
    }
    const raw = page.cursor;
    if (raw === null || raw === undefined) {
        return 0;
    }
    if (typeof raw !== 'string' || raw === '' || raw.length > CURSOR_MAX_LENGTH) {
        util.error('page.cursor is not a valid cursor', 'INVALID_INPUT');
    }
    // A trailing '#' separator disambiguates the scope from order IDs that share a prefix,
    // so a foreign cursor can't pass startsWith and parse a mangled offset.
    const scope = cursorScope(pk) + '#';
    if (!raw.startsWith(scope)) {
        util.error('page.cursor was issued for a different request', 'INVALID_INPUT');
    }
    const digits = raw.substring(scope.length);
    if (digits === '' || digits.length > CURSOR_OFFSET_MAX_DIGITS) {
        util.error('page.cursor is not a valid cursor', 'INVALID_INPUT');
    }
    let offset = 0;
    for (const ch of digits) {
        const digit = '0123456789'.indexOf(ch);
        if (digit < 0) {
            util.error('page.cursor is not a valid cursor', 'INVALID_INPUT');
        }
        offset = offset * 10 + digit;
    }
    return offset;
}

function cursorScope(pk) {
    return FIELD_NAME + '#' + pk;
}

function encodeCursor(pk, offset) {
    return cursorScope(pk) + '#' + offset;
}

// Composite string key avoids .sort() comparator rejected by APPSYNC_JS (ADR-0007).
function chronological(items) {
    const keyed = [];
    const byKey = {};
    for (const item of items) {
        const createdAt = item.createdAt === null || item.createdAt === undefined ? '' : item.createdAt + '';
        const fulfillmentId = item.fulfillmentId === null || item.fulfillmentId === undefined ? '' : item.fulfillmentId + '';
        const key = createdAt + '|' + fulfillmentId;
        keyed.push(key);
        if (byKey[key] === undefined) {
            byKey[key] = [];
        }
        byKey[key].push(item);
    }
    keyed.sort();
    const ordered = [];
    let lastKey = null;
    for (const key of keyed) {
        if (key !== lastKey) {
            lastKey = key;
            for (const item of byKey[key]) {
                ordered.push(item);
            }
        }
    }
    return ordered;
}

function hasNoFulfillments(source) {
    if (!source || source.fulfillmentVersion !== 0) {
        return false;
    }
    const lines = source.lineItems;
    if (!Array.isArray(lines)) {
        return false;
    }
    for (const line of lines) {
        if (!line || line.fulfilledQuantity !== 0) {
            return false;
        }
    }
    return true;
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
