import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

const MAX_PAGE_LIMIT = 100;
const DEFAULT_PAGE_LIMIT = 50;
const CURSOR_MAX_LENGTH = 512;

const HIDDEN_ADMIN_FIELDS = ['actorAccountId', 'inventoryMovementId', 'pk', 'sk', 'entityType'];

export function request(ctx) {
    const pk = normalizeIdOrPrefix(ctx.source.orderId, 'ORDER#');
    const page = ctx.args && ctx.args.page ? ctx.args.page : null;
    pageLimit(page);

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
    const items = Array.isArray(result.items) ? result.items : [];
    const rows = chronological(items).map(toParticipantRow);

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
    if (page == null) {
        return DEFAULT_PAGE_LIMIT;
    }
    const raw = page.limit;
    if (raw == null) {
        return DEFAULT_PAGE_LIMIT;
    }
    if (typeof raw !== 'number' || !isFinite(raw) || raw !== Math.floor(raw)) {
        util.error('page.limit must be an integer', 'INVALID_INPUT');
    }
    if (raw < 1 || raw > MAX_PAGE_LIMIT) {
        util.error('page.limit must be between 1 and ' + MAX_PAGE_LIMIT, 'INVALID_INPUT');
    }
    return raw;
}

function pageOffset(pk, page) {
    if (page == null) {
        return 0;
    }
    const raw = page.cursor;
    if (raw == null) {
        return 0;
    }
    if (typeof raw !== 'string' || raw === '' || raw.length > CURSOR_MAX_LENGTH) {
        util.error('page.cursor is not a valid cursor', 'INVALID_INPUT');
    }
    const scope = cursorScope(pk);
    if (!raw.startsWith(scope)) {
        util.error('page.cursor was issued for a different request', 'INVALID_INPUT');
    }
    const digits = raw.substring(scope.length);
    if (digits === '') {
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
    return 'Order.fulfillments#' + pk;
}

function encodeCursor(pk, offset) {
    return cursorScope(pk) + offset + '';
}

// Composite string key avoids .sort() comparator rejected by APPSYNC_JS (ADR-0007).
function chronological(items) {
    const keyed = [];
    const byKey = {};
    for (const item of items) {
        const key = (item.createdAt == null ? '' : item.createdAt + '') + '|' + (item.fulfillmentId == null ? '' : item.fulfillmentId + '');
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

function toParticipantRow(item) {
    const row = {};
    for (const key of Object.keys(item)) {
        if (HIDDEN_ADMIN_FIELDS.indexOf(key) === -1) {
            row[key] = item[key];
        }
    }
    return row;
}
