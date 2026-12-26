import { util } from '@aws-appsync/utils';
import { normalizeId } from './ids.js';

// APPSYNC_JS sends omitted nullable inputs as null (indistinguishable from explicit null).

export const ACK_VERSION = 1;

export function requestCampaignId(ctx) {
    const args = ctx.args || {};
    if (args.input && args.input.campaignId) {
        return normalizeId(args.input.campaignId, 'CAMPAIGN#');
    }
    if (args.campaignId) {
        return normalizeId(args.campaignId, 'CAMPAIGN#');
    }
    return null;
}

export function settingsCampaign(ctx) {
    const stash = ctx.stash || {};
    if (stash.publicSettingsCampaign && typeof stash.publicSettingsCampaign === 'object') {
        return stash.publicSettingsCampaign;
    }
    if (stash.campaign && typeof stash.campaign === 'object') {
        return stash.campaign;
    }
    return null;
}

export function storedPublicOrders(ctx) {
    const campaign = settingsCampaign(ctx);
    const blob = campaign ? campaign.publicOrders : null;
    return blob && typeof blob === 'object' ? blob : null;
}

export function stashedProfileId(ctx) {
    const stash = ctx.stash || {};
    if (typeof stash.profileId === 'string' && stash.profileId) {
        return stash.profileId;
    }
    const campaign = settingsCampaign(ctx);
    return campaign && typeof campaign.profileId === 'string' ? campaign.profileId : null;
}

export function stashedCampaignId(ctx) {
    const fromRequest = requestCampaignId(ctx);
    if (fromRequest) {
        return fromRequest;
    }
    const campaign = settingsCampaign(ctx);
    return campaign && typeof campaign.campaignId === 'string'
        ? normalizeId(campaign.campaignId, 'CAMPAIGN#')
        : null;
}

// Capped to keep the campaign item under DynamoDB's 400KB limit.
export const MAX_ALLOWED_PAYMENT_METHODS = 25;
export const MAX_PAYMENT_METHOD_NAME_LENGTH = 100;

export function resolveAllowedPaymentMethods(ctx) {
    const input = (ctx.args && ctx.args.input) || {};
    let list;
    if (Object.hasOwn(input, 'allowedPaymentMethods')) {
        const value = input.allowedPaymentMethods;
        if (!Array.isArray(value)) {
            util.error(
                'allowedPaymentMethods cannot be null; omit the field to keep the current list',
                'INVALID_INPUT'
            );
            return null;
        }
        list = value;
    } else {
        const stored = storedPublicOrders(ctx);
        list = stored && Array.isArray(stored.allowedPaymentMethods)
            ? stored.allowedPaymentMethods
            : null;
    }

    if (list === null) {
        return null;
    }
    if (list.length > MAX_ALLOWED_PAYMENT_METHODS) {
        util.error('allowedPaymentMethods must contain at most ' + MAX_ALLOWED_PAYMENT_METHODS + ' methods', 'INVALID_INPUT');
        return null;
    }
    for (const name of list) {
        if (typeof name !== 'string' || name.trim() === '' || name.trim().length > MAX_PAYMENT_METHOD_NAME_LENGTH) {
            util.error('allowedPaymentMethods must be a list of non-empty names of at most ' + MAX_PAYMENT_METHOD_NAME_LENGTH + ' characters', 'INVALID_INPUT');
            return null;
        }
    }
    return list;
}

export function settingsWriteIsEnforcing(ctx) {
    const input = (ctx.args && ctx.args.input) || {};
    const stored = storedPublicOrders(ctx);
    return input.enabled === true && !(stored && stored.enabled === true);
}

export function acknowledgementIsBehind(ctx) {
    const stored = storedPublicOrders(ctx);
    const version = stored ? stored.ackVersion : null;
    return typeof version !== 'number' || version < ACK_VERSION;
}

export function campaignIsActive(campaign) {
    if (!campaign) {
        return false;
    }
    return campaign.isActive == null ? true : campaign.isActive === true;
}

export function composePublicOrderSettings(campaign, blob) {
    const settings = blob && typeof blob === 'object' ? blob : null;
    return {
        enabled: settings ? settings.enabled === true : false,
        campaignId: campaign ? campaign.campaignId : null,
        campaignName: campaign ? campaign.campaignName : null,
        campaignState: campaignIsActive(campaign) ? 'OK' : 'INACTIVE',
        allowedPaymentMethods:
            settings && Array.isArray(settings.allowedPaymentMethods)
                ? settings.allowedPaymentMethods
                : [],
        shareToken: settings && settings.token ? settings.token : null,
        publicOrderCount:
            campaign && typeof campaign.publicOrderCount === 'number'
                ? campaign.publicOrderCount
                : 0,
        acknowledgedAt: settings && settings.acknowledgedAt ? settings.acknowledgedAt : null,
        ackVersion: typeof (settings && settings.ackVersion) === 'number' ? settings.ackVersion : null
    };
}

export function getCampaignPublicSettings(ctx) {
    const profileId = stashedProfileId(ctx);
    const campaignId = stashedCampaignId(ctx);

    if (!profileId || !campaignId) {
        util.error('Campaign not found', 'NOT_FOUND');
        return;
    }

    return {
        operation: 'GetItem',
        key: util.dynamodb.toMapValues({ profileId: profileId, campaignId: campaignId }),
        consistentRead: true
    };
}

export const getPublicSettings = getCampaignPublicSettings;
