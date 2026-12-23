import { util, runtime } from '@aws-appsync/utils';

import { normalizeIdOrPrefix } from './lib/ids.js';

const tableName = '${campaigns_table_name}';

function normalizeProfileId(profileId) {
    return normalizeIdOrPrefix(profileId, 'PROFILE#');
}

function wantsLatestCampaign(ctx) {
    const selections = ctx.info && ctx.info.selectionSetList;
    if (!Array.isArray(selections) || selections.length === 0) {
        return true;
    }
    for (const field of selections) {
        if (
            typeof field === 'string'
            && (field === 'latestCampaign'
                || field.startsWith('latestCampaign/')
                || field === 'profiles/latestCampaign'
                || field.startsWith('profiles/latestCampaign/'))
        ) {
            return true;
        }
    }
    // Aliased fields appear under their alias in selectionSetList; check the raw query text as a fallback.
    const raw = ctx.info && ctx.info.selectionSetGraphQL;
    if (typeof raw === 'string' && raw.includes('latestCampaign')) {
        return true;
    }
    return false;
}

export function request(ctx) {
    const isArray = Array.isArray(ctx.prev.result);
    const connection = isArray ? null : (ctx.prev.result || { profiles: [] });
    const profiles = isArray ? ctx.prev.result : (connection.profiles || []);

    if (!wantsLatestCampaign(ctx)) {
        return runtime.earlyReturn(isArray ? profiles : connection);
    }

    const keys = [];
    for (const profile of profiles) {
        if (profile && profile.latestCampaignId) {
            keys.push(util.dynamodb.toMapValues({
                profileId: normalizeProfileId(profile.profileId),
                campaignId: profile.latestCampaignId,
            }));
        }
    }

    // Skip batching above DynamoDB's 100-key BatchGetItem cap (ADR-0008).
    if (keys.length === 0 || keys.length > 100) {
        return runtime.earlyReturn(isArray ? profiles : connection);
    }

    return {
        operation: 'BatchGetItem',
        tables: {
            [tableName]: {
                keys: keys,
            },
        },
    };
}

export function response(ctx) {
    if (ctx.error) {
        util.error(ctx.error.message, ctx.error.type);
    }

    const isArray = Array.isArray(ctx.prev.result);
    const connection = isArray ? null : (ctx.prev.result || { profiles: [] });
    const profiles = isArray ? ctx.prev.result : (connection.profiles || []);

    const tableData = (ctx.result && ctx.result.data && ctx.result.data[tableName]) || [];
    const campaignsById = {};
    for (const campaign of tableData) {
        if (campaign && campaign.campaignId && campaign.isActive !== false) {
            if (campaign.isActive == null) {
                campaign.isActive = true;
            }
            campaignsById[campaign.campaignId] = campaign;
        }
    }

    const hydrated = profiles.map(profile => {
        if (!profile || !profile.latestCampaignId) {
            return profile;
        }
        const campaign = campaignsById[profile.latestCampaignId];
        if (!campaign) {
            return profile;
        }
        return { ...profile, latestCampaign: campaign };
    });

    return isArray ? hydrated : { ...connection, profiles: hydrated };
}
