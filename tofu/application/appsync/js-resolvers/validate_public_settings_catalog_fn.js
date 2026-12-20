import { util, runtime } from '@aws-appsync/utils';

export function request(ctx) {
    const catalogId = ctx.stash ? ctx.stash.publicSettingsCatalogId : null;
    if (!catalogId) {
        return runtime.earlyReturn(null);
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ catalogId: catalogId }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
        return;
    }

    const catalog = ctx.result;
    if (!catalog) {
        util.error(
            'The campaign catalog no longer exists; pick a campaign with a catalog',
            'INVALID_INPUT'
        );
        return;
    }
    if (catalog.isDeleted === true) {
        util.error(
            'The campaign catalog has been deleted; pick a campaign with a catalog',
            'INVALID_INPUT'
        );
        return;
    }

    if (ctx.stash) {
        ctx.stash.publicSettingsCatalog = catalog;
    }
    return catalog;
}
