import { util } from '@aws-appsync/utils';

/**
 * Pipeline resolver for updateCatalog.
 * Orchestrates: GetCatalogForUpdate -> UpdateCatalog (write validates IDs).
 */
export function request(ctx) {
    return {};
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    return ctx.prev.result;
}
