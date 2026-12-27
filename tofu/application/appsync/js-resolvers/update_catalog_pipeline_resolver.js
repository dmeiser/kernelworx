import { util } from '@aws-appsync/utils';

// Pipeline root for the updateCatalog mutation (migrated from the VTL
// request/response pair). The two steps own all of the behavior:
// get_catalog_for_update (read + authorization) then update_catalog_fn
// (validate + write). This root passes the write step's result through.
export function request(ctx) {
    return {};
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    return ctx.prev.result;
}
