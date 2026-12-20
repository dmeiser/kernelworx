import { util } from '@aws-appsync/utils';

export function request(ctx) {
    return {};
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    if (ctx.stash.campaignNotFound) {
        return null;
    }
    
    if (!ctx.stash.authorized) {
        return null;
    }
    
    const campaign = ctx.stash.campaign;
    return campaign;
}
