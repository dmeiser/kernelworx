import { util, runtime } from '@aws-appsync/utils';

export function request(ctx) {
    if (ctx.stash && ctx.stash.isOwner === true) {
        return runtime.earlyReturn({ authorized: true });
    }
    util.error('Only the profile owner can manage public order settings', 'FORBIDDEN');
    return runtime.earlyReturn({ authorized: false });
}

export function response(ctx) {
    // Required by APPSYNC_JS resolver contract.
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    return ctx.prev ? ctx.prev.result : { authorized: true };
}
