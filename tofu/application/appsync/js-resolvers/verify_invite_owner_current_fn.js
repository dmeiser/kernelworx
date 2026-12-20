import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

export function request(ctx) {
    const invite = ctx.stash.invite;
    const profileId = normalizeIdOrPrefix(invite.profileId, 'PROFILE#');
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ ownerAccountId: invite.ownerAccountId, profileId: profileId }),
        consistentRead: true
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    if (!ctx.result) {
        util.error('Invite is no longer valid: profile ownership has changed', 'ConflictException');
    }
    ctx.stash.profile = ctx.result;
    return ctx.result;
}
