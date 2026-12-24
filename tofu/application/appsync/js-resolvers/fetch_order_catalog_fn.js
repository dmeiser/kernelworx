import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

// FUNC-6 read projection (ADR-0008 §3): the final step of the `Order.catalog`
// pipeline. The previous step stashed the originating catalogId (Unit Campaign
// catalog for a joined Order, Scout Campaign catalog for an independent one).
// This step fetches the catalog row by that id, strongly consistently, and
// returns it as the field value. A missing catalog surfaces NOT_FOUND so the
// Order read fails loudly rather than silently pricing against nothing.

export function request(ctx) {
    const rawCatalogId = ctx.stash && ctx.stash.catalogId;
    // normalizeIdOrPrefix falls back to the bare prefix for whitespace-only
    // strings, so guard on the raw input before normalizing.
    if (typeof rawCatalogId !== 'string' || rawCatalogId.trim() === '') {
        util.error('Origin catalog ID not found in stash', 'INVALID_INPUT');
    }
    const catalogId = normalizeIdOrPrefix(rawCatalogId, 'CATALOG#');
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ catalogId: catalogId }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    if (!ctx.result) {
        util.error('Origin catalog not found for id: ' + ctx.stash.catalogId, 'NOT_FOUND');
    }

    return ctx.result;
}
