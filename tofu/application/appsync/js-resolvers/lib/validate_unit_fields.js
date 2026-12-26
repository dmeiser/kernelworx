import { util } from '@aws-appsync/utils';

const VALID_UNIT_TYPES = ['Pack', 'Troop', 'Crew', 'Ship', 'Post', 'Club'];

export function validateUnitFields(input) {
    const source = input || {};
    const validated = {};

    if (source.unitType !== undefined && source.unitType !== null) {
        if (!VALID_UNIT_TYPES.includes(source.unitType)) {
            util.error('unitType must be one of: Club, Crew, Pack, Post, Ship, Troop', 'INVALID_INPUT');
        }
        validated.unitType = source.unitType;
    }

    if (source.unitNumber !== undefined && source.unitNumber !== null) {
        if (
            typeof source.unitNumber !== 'number' ||
            !Number.isFinite(source.unitNumber) ||
            Math.floor(source.unitNumber) !== source.unitNumber ||
            source.unitNumber < 1
        ) {
            util.error('unitNumber must be a positive integer', 'INVALID_INPUT');
        }
        validated.unitNumber = source.unitNumber;
    }

    return validated;
}

function isNonEmptyUnitField(value) {
    return isUnitFieldProvided(value) && (typeof value !== 'string' || value.trim() !== '');
}

function isUnitFieldProvided(value) {
    return value !== undefined && value !== null && value !== '';
}

export function validateCampaignUnitFields(input) {
    const source = input || {};
    const unitType = source.unitType;
    const unitNumber = source.unitNumber;
    const city = source.city;
    const state = source.state;

    if (unitType !== undefined && unitType !== null) {
        validateUnitFields({ unitType });
        if (!isNonEmptyUnitField(unitNumber)) {
            util.error('unitNumber is required when unitType is provided', 'INVALID_INPUT');
        }
        validateUnitFields({ unitNumber });
        if (!isNonEmptyUnitField(city)) {
            util.error('city is required when unitType is provided', 'INVALID_INPUT');
        }
        if (!isNonEmptyUnitField(state)) {
            util.error('state is required when unitType is provided', 'INVALID_INPUT');
        }
    } else if (
        isUnitFieldProvided(unitNumber) ||
        isUnitFieldProvided(city) ||
        isUnitFieldProvided(state)
    ) {
        util.error('unitType is required when unit fields are present', 'INVALID_INPUT');
    }
}

export function buildUnitCampaignKey(unitType, unitNumber, city, state, campaignName, campaignYear) {
    return (
        unitType +
        '#' +
        ('' + unitNumber) +
        '#' +
        (city || '') +
        '#' +
        (state || '') +
        '#' +
        campaignName +
        '#' +
        ('' + campaignYear)
    );
}
