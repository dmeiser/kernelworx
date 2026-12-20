import { util, runtime } from '@aws-appsync/utils';

import { normalizeIdOrPrefix } from './lib/ids.js';

const tableName = '${campaigns_table_name}';

function normalizeProfileId(profileId) {
    return normalizeIdOrPrefix(profileId, 'PROFILE#');
}

export function request(ctx) {
    const connection = ctx.prev.result || { profiles: [] };
    const profiles = connection.profiles || [];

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
        return runtime.earlyReturn(connection);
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

    const connection = ctx.prev.result || { profiles: [] };
    const profiles = connection.profiles || [];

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

    return {
        ...connection,
        profiles: profiles.map(profile => {
            if (!profile || !profile.latestCampaignId) {
                return profile;
            }
            const campaign = campaignsById[profile.latestCampaignId];
            if (!campaign) {
                return profile;
            }
            return { ...profile, latestCampaign: campaign };
        }),
    };
}
