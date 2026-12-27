import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

// Step 1 of the updateCatalog pipeline (VTL -> APPSYNC_JS migration): read
// the catalog the mutation will update and decide authorization BEFORE any
// write. The old update_catalog_request.vtl folded both into one UpdateItem
// condition; the split makes the two failure modes distinguishable to the
// client (NOT_FOUND vs UNAUTHORIZED) and keeps step 2 a single validated
// UPDATE.
//
// The authorization contract is the one update_catalog_request.vtl enforced:
// the item's ownerAccountId must equal 'ACCOUNT#' + the caller's sub. The VTL
// built "ACCOUNT#$ctx.identity.sub" with no normalization and keyed the write
// off the raw ctx.args.catalogId; this step matches both byte-for-byte so a
// previously-working caller observes nothing change.
//
// Soft-deleted catalogs are NOT_FOUND here. The VTL had no isDeleted check at
// all (a deleted catalog fell through to the owner condition), so this is the
// migration's one behavior addition - and step 2 re-checks it at write time
// (attribute_not_exists(isDeleted) OR isDeleted = false), so a delete between
// the two steps cannot slip through.
export function request(ctx) {
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ catalogId: ctx.args.catalogId }),
        // Strongly consistent: the authorization read must not observe a stale
        // snapshot of a catalog a concurrent writer already changed.
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        // Fail closed: an outage must surface as the datastore error, never
        // read as "not authorized" or "not found".
        util.error(ctx.error.message, ctx.error.type);
        return null;
    }

    const item = ctx.result;
    if (!item || item.isDeleted === true) {
        util.error('Catalog not found', 'NOT_FOUND');
        return null;
    }

    if (item.ownerAccountId !== normalizeIdOrPrefix(ctx.identity.sub, 'ACCOUNT#')) {
        util.error('You do not have permission to update this catalog', 'UNAUTHORIZED');
        return null;
    }

    ctx.stash.existingCatalog = item;
    return item;
}
