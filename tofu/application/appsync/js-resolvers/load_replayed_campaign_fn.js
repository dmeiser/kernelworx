/**
 * Replay reader for keyed createCampaign calls.
 *
 * create_campaign_fn PutItems the deterministic campaignId and flags
 * ctx.stash.campaignReplayed on a ConditionalCheckFailedException. This step
 * reads the persisted campaign strongly consistently, rejects a same-key reuse
 * whose body differs from the committed campaign, and replaces the synthesized
 * stash item with the stored one so downstream steps (latestCampaignId stamp,
 * share grant, mutation response) see the original write.
 */

import { util } from '@aws-appsync/utils';

const REPLAYED_FIELDS = [
    'campaignName',
    'campaignYear',
    'catalogId',
    'unitType',
    'unitNumber',
    'city',
    'state',
    'startDate',
    'endDate',
    'sharedCampaignCode',
];

export function request(ctx) {
    if (!ctx.stash || !ctx.stash.campaignReplayed) {
        ctx.stash.skipReplayLoad = true;
        return {
            operation: 'GetItem',
            key: util.dynamodb.toMapValues({
                profileId: 'NOOP',
                campaignId: 'NOOP',
            }),
        };
    }
    const requested = ctx.stash.createdCampaign;
    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({
            profileId: requested.profileId,
            campaignId: requested.campaignId,
        }),
        consistentRead: true,
    };
}

export function response(ctx) {
    if (!ctx.stash.campaignReplayed) {
        return ctx.prev.result;
    }
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }
    const persisted = ctx.result;
    if (!persisted) {
        util.error('Idempotent create replay could not load the committed campaign', 'INTERNAL_ERROR');
    }
    const requested = ctx.stash.createdCampaign;
    for (const field of REPLAYED_FIELDS) {
        const before = persisted[field] === undefined ? null : persisted[field];
        const after = requested[field] === undefined ? null : requested[field];
        if (before !== after) {
            util.error('idempotencyKey was already used with different campaign content', 'INVALID_INPUT');
        }
    }
    ctx.stash.createdCampaign = persisted;
    return persisted;
}
