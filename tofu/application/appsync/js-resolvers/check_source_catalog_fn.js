export function request(ctx) {
    return {};
}

export function response(ctx) {
    if (ctx.source && ctx.source.catalog !== undefined) {
        return ctx.source.catalog;
    }
    return undefined;
}
