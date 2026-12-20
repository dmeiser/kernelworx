import { util } from '@aws-appsync/utils';
import { normalizeId, normalizeIdOrPrefix, stripIdPrefix } from './lib/ids.js';

export function request(ctx) {
    const input = ctx.args && ctx.args.input ? ctx.args.input : {};
    const profileId = (ctx.stash && ctx.stash.profile && ctx.stash.profile.profileId) || input.profileId || (ctx.stash && ctx.stash.invite ? ctx.stash.invite.profileId : undefined);
    const targetAccountId = ctx.stash ? ctx.stash.targetAccountId : undefined;
    
    const dbTargetAccountId = targetAccountId ? normalizeId(targetAccountId, 'ACCOUNT#') : targetAccountId;
    
    const cleanTargetAccountId = stripIdPrefix(targetAccountId, 'ACCOUNT#');
    if (ctx.stash) {
        ctx.stash.cleanTargetAccountId = cleanTargetAccountId;
    }
    
    const dbProfileId = profileId ? normalizeId(profileId, 'PROFILE#') : profileId;

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            profileId: dbProfileId,
            targetAccountId: dbTargetAccountId,
        }),
        consistentRead: true,
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    
    if (ctx.result && ctx.result.profileId && ctx.stash) {
        ctx.stash.existingShare = ctx.result;
    }
    
    return ctx.result;
}
