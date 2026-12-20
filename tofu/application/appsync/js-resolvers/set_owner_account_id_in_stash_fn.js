export function request(ctx) {
    ctx.stash.ownerAccountId = ctx.identity.sub;
    
    return {};
}

export function response(ctx) {
    return ctx.prev.result;
}
