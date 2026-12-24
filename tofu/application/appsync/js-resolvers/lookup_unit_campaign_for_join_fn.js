import { util } from '@aws-appsync/utils';
import { normalizeIdOrPrefix } from './lib/ids.js';

function joinInput(ctx) {
    const input = (ctx.args && ctx.args.input) || {};
    const sharedCode = typeof input.sharedCampaignCode === 'string' ? input.sharedCampaignCode.trim() : '';
    const rawJoinId = typeof input.unitCampaignJoinId === 'string' ? input.unitCampaignJoinId.trim() : '';
    const rawJoinCode = typeof input.unitCampaignJoinCode === 'string' ? input.unitCampaignJoinCode.trim() : '';
    return { sharedCode, rawJoinId, rawJoinCode };
}

export function request(ctx) {
    const state = joinInput(ctx);
    if (state.sharedCode !== '' || (state.rawJoinId === '' && state.rawJoinCode === '')) {
        ctx.stash.unitCampaignJoinLookupSkipped = true;
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({ pk: 'UNIT_CAMPAIGN#NOOP', sk: 'METADATA' }),
        };
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            pk: state.rawJoinId === '' ? 'UNIT_CAMPAIGN#NOOP' : normalizeIdOrPrefix(state.rawJoinId, 'UNIT_CAMPAIGN#'),
            sk: 'METADATA',
        }),
        consistentRead: true,
    };
}

export function response(ctx) {
    if (ctx.stash && ctx.stash.unitCampaignJoinLookupSkipped) {
        return null;
    }

    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const unitCampaign = ctx.result;
    const state = joinInput(ctx);
    if (
        !unitCampaign
        || unitCampaign.isActive !== true
        || !unitCampaign.catalogId
        || state.rawJoinId === ''
        || state.rawJoinCode === ''
        || unitCampaign.joinCode !== state.rawJoinCode
    ) {
        util.error('Join code not found or no longer active', 'NOT_FOUND');
    }

    ctx.stash.unitCampaignJoinTarget = unitCampaign;
    return unitCampaign;
}
