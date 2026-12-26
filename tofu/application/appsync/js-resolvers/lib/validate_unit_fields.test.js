import { describe, it } from 'node:test';
import assert from 'node:assert';
import { buildUnitCampaignKey, validateCampaignUnitFields, validateUnitFields } from './validate_unit_fields.js';

describe('validateUnitFields', () => {
    it('returns an empty object when neither field is provided', () => {
        assert.deepStrictEqual(validateUnitFields({}), {});
        assert.deepStrictEqual(validateUnitFields({ unitType: undefined, unitNumber: undefined }), {});
    });

    it('skips explicit nulls instead of rejecting them', () => {
        assert.deepStrictEqual(validateUnitFields({ unitType: null, unitNumber: null }), {});
    });

    it('accepts every valid unit type', () => {
        for (const unitType of ['Pack', 'Troop', 'Crew', 'Ship', 'Post', 'Club']) {
            assert.deepStrictEqual(validateUnitFields({ unitType }), { unitType });
        }
    });

    it('rejects a unit type outside the whitelist', () => {
        assert.throws(
            () => validateUnitFields({ unitType: 'Den' }),
            /INVALID_INPUT: unitType must be one of: Club, Crew, Pack, Post, Ship, Troop/
        );
    });

    it('rejects a unit type that differs only by case or whitespace', () => {
        assert.throws(() => validateUnitFields({ unitType: 'troop' }), /INVALID_INPUT/);
        assert.throws(() => validateUnitFields({ unitType: ' Troop ' }), /INVALID_INPUT/);
    });

    it('rejects an empty-string unit type instead of storing it', () => {
        assert.throws(() => validateUnitFields({ unitType: '' }), /INVALID_INPUT/);
    });

    it('accepts a positive integer unit number', () => {
        assert.deepStrictEqual(validateUnitFields({ unitNumber: 1 }), { unitNumber: 1 });
        assert.deepStrictEqual(validateUnitFields({ unitNumber: 100 }), { unitNumber: 100 });
    });

    it('rejects a non-number unit number', () => {
        assert.throws(() => validateUnitFields({ unitNumber: '42' }), /INVALID_INPUT: unitNumber must be a positive integer/);
    });

    it('rejects zero, negative, fractional, and non-finite unit numbers', () => {
        for (const unitNumber of [0, -3, 1.5, NaN, Infinity]) {
            assert.throws(() => validateUnitFields({ unitNumber }), /INVALID_INPUT: unitNumber must be a positive integer/);
        }
    });

    it('validates both fields in one call', () => {
        assert.deepStrictEqual(
            validateUnitFields({ unitType: 'Ship', unitNumber: 7 }),
            { unitType: 'Ship', unitNumber: 7 }
        );
        assert.throws(
            () => validateUnitFields({ unitType: 'Ship', unitNumber: 0 }),
            /INVALID_INPUT: unitNumber must be a positive integer/
        );
    });
});

describe('validateCampaignUnitFields', () => {
    it('allows empty or null unit fields when none are present', () => {
        assert.doesNotThrow(() => validateCampaignUnitFields({}));
        assert.doesNotThrow(() => validateCampaignUnitFields({
            unitType: null,
            unitNumber: null,
            city: null,
            state: null,
        }));
    });

    it('accepts a complete valid unit specification', () => {
        assert.doesNotThrow(() => validateCampaignUnitFields({
            unitType: 'Pack',
            unitNumber: 42,
            city: 'Springfield',
            state: 'IL',
        }));
    });

    it('accepts Club to match the UI unit-type options', () => {
        assert.doesNotThrow(() => validateCampaignUnitFields({
            unitType: 'Club',
            unitNumber: 3,
            city: 'Springfield',
            state: 'IL',
        }));
    });

    it('rejects invalid unitType values including case, whitespace, and empty string', () => {
        for (const unitType of ['Den', 'troop', ' Troop ', '']) {
            assert.throws(
                () => validateCampaignUnitFields({ unitType, unitNumber: 1, city: 'Springfield', state: 'IL' }),
                /INVALID_INPUT: unitType must be one of: Club, Crew, Pack, Post, Ship, Troop/
            );
        }
    });

    it('rejects missing, non-number, non-finite, non-integer, or non-positive unitNumber', () => {
        assert.throws(
            () => validateCampaignUnitFields({ unitType: 'Pack', city: 'Springfield', state: 'IL' }),
            /INVALID_INPUT: unitNumber is required when unitType is provided/
        );
        for (const unitNumber of ['42', 0, -1, 1.5, NaN, Infinity]) {
            assert.throws(
                () => validateCampaignUnitFields({ unitType: 'Pack', unitNumber, city: 'Springfield', state: 'IL' }),
                /INVALID_INPUT: unitNumber must be a positive integer/
            );
        }
    });

    it('rejects missing or whitespace-only city and state', () => {
        assert.throws(
            () => validateCampaignUnitFields({ unitType: 'Pack', unitNumber: 10, city: '   ', state: 'IL' }),
            /INVALID_INPUT: city is required when unitType is provided/
        );
        assert.throws(
            () => validateCampaignUnitFields({ unitType: 'Pack', unitNumber: 10, city: 'Springfield', state: '  ' }),
            /INVALID_INPUT: state is required when unitType is provided/
        );
    });

    it('rejects unit fields when unitType is missing', () => {
        assert.throws(
            () => validateCampaignUnitFields({ unitNumber: 10, city: 'Springfield', state: 'IL' }),
            /INVALID_INPUT: unitType is required when unit fields are present/
        );
    });

    it('rejects whitespace-only unit fields when unitType is missing', () => {
        for (const input of [{ city: '   ' }, { state: '  ' }, { unitNumber: '  ' }]) {
            assert.throws(
                () => validateCampaignUnitFields(input),
                /INVALID_INPUT: unitType is required when unit fields are present/
            );
        }
    });
});

describe('buildUnitCampaignKey', () => {
    it('joins unit and campaign fields with # separators', () => {
        assert.strictEqual(
            buildUnitCampaignKey('Pack', 42, 'Springfield', 'IL', 'Popcorn Sale', 2025),
            'Pack#42#Springfield#IL#Popcorn Sale#2025'
        );
    });

    it('uses empty string fallbacks when city or state are nullish', () => {
        assert.strictEqual(
            buildUnitCampaignKey('Troop', 7, null, undefined, 'Fall', 2026),
            'Troop#7###Fall#2026'
        );
    });
});
