import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

/**
 * deleteCatalog pipeline gate (Show & Sell slice 2): a catalog a unit campaign
 * sells from cannot be soft-deleted while any unit campaign still references
 * it. Mirrors check_catalog_usage_fn.js (the seller-campaign side): a
 * catalogId-index Query on the units table with limit 5 (a handful of rows
 * confirms usage), failing closed on a DynamoDB error rather than passing the
 * delete through, and passing the previous step's catalog through when unused.
 */
export function request(ctx) {
    const catalogId = normalizeIdOrPrefix(ctx.args.catalogId, 'CATALOG#');
    // Use GSI query instead of Scan for efficiency and consistency
    return {
        operation: 'Query',
        index: 'catalogId-index',
        query: {
            expression: 'catalogId = :catalogId',
            expressionValues: util.dynamodb.toMapValues({
                ':catalogId': catalogId
            })
        },
        limit: 5  // Only need a few to confirm usage
    };
}

export function response(ctx) {
    if (ctx.error) {
        // Fail closed: a failed usage lookup must never let the delete through.
        util.error(ctx.error.message, ctx.error.type);
    }

    const unitCampaigns = ctx.result.items || [];

    if (unitCampaigns.length > 0) {
        // Catalog is in use by unit campaigns - reject the delete
        const message = 'Cannot delete catalog: ' + unitCampaigns.length + ' unit campaign(s) are using it. Please update or deactivate those unit campaigns first.';
        util.error(message, 'CatalogInUse');
    }

    return ctx.prev.result;  // Pass through catalog from previous step
}
