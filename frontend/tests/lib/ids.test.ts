import { describe, it, expect } from 'vitest';
import {
  ensurePrefixed,
  stripPrefix,
  ensureProfileId,
  ensureCampaignId,
  ensureCatalogId,
  ensureOrderId,
  toUrlId,
  toUnitCampaignUrlId,
  ensureUnitCampaignId,
} from '../../src/lib/ids';

describe('lib/ids', () => {
  describe('ensurePrefixed', () => {
    it('adds prefix if not present', () => {
      expect(ensurePrefixed('PROFILE', 'abc-123')).toBe('PROFILE#abc-123');
    });

    it('returns ID unchanged if prefix already present', () => {
      expect(ensurePrefixed('PROFILE', 'PROFILE#abc-123')).toBe('PROFILE#abc-123');
    });

    it('returns null for null input', () => {
      expect(ensurePrefixed('PROFILE', null)).toBeNull();
    });

    it('returns null for undefined input', () => {
      expect(ensurePrefixed('PROFILE', undefined)).toBeNull();
    });

    it('returns null for empty string', () => {
      expect(ensurePrefixed('PROFILE', '')).toBeNull();
    });
  });

  describe('stripPrefix', () => {
    it('removes prefix from ID', () => {
      expect(stripPrefix('PROFILE#abc-123')).toBe('abc-123');
    });

    it('returns ID unchanged if no hash present', () => {
      expect(stripPrefix('abc-123')).toBe('abc-123');
    });

    it('returns empty string for null input', () => {
      expect(stripPrefix(null)).toBe('');
    });

    it('returns empty string for undefined input', () => {
      expect(stripPrefix(undefined)).toBe('');
    });

    it('returns empty string for empty string input', () => {
      expect(stripPrefix('')).toBe('');
    });

    it('handles multiple hashes by using first one', () => {
      expect(stripPrefix('PREFIX#abc#def')).toBe('abc#def');
    });
  });

  describe('ensureProfileId', () => {
    it('adds PROFILE# prefix', () => {
      expect(ensureProfileId('abc-123')).toBe('PROFILE#abc-123');
    });
  });

  describe('ensureCampaignId', () => {
    it('adds CAMPAIGN# prefix', () => {
      expect(ensureCampaignId('abc-123')).toBe('CAMPAIGN#abc-123');
    });
  });

  describe('ensureCatalogId', () => {
    it('adds CATALOG# prefix', () => {
      expect(ensureCatalogId('abc-123')).toBe('CATALOG#abc-123');
    });
  });

  describe('ensureOrderId', () => {
    it('adds ORDER# prefix', () => {
      expect(ensureOrderId('abc-123')).toBe('ORDER#abc-123');
    });
  });

  describe('toUrlId', () => {
    it('extracts UUID from prefixed ID', () => {
      expect(toUrlId('PROFILE#abc-123')).toBe('abc-123');
    });

    it('returns unchanged if no prefix', () => {
      expect(toUrlId('abc-123')).toBe('abc-123');
    });

    it('strips only up to the first hash, leaving embedded hashes intact', () => {
      // Order IDs can embed the campaign ID: ORDER#<campaign>#<order>.
      // toUrlId must not be used for those IDs in URL path segments because
      // the remaining # would be interpreted as a fragment.
      expect(toUrlId('ORDER#campaign-uuid#order-uuid')).toBe('campaign-uuid#order-uuid');
    });
  });

  describe('toUnitCampaignUrlId', () => {
    it('extracts the bare campaign UUID from a composite UC# id', () => {
      // The database form is UC#<unitId>#<campaignUuid>; clean URLs carry only
      // the last segment, so no internal prefix or # ever reaches the URL.
      expect(toUnitCampaignUrlId('UC#unit-1#camp-2')).toBe('camp-2');
      expect(toUnitCampaignUrlId('UC#unit-1#0d9e8c7a-1234-4abc-9def-0123456789ab')).toBe(
        '0d9e8c7a-1234-4abc-9def-0123456789ab',
      );
    });

    it('returns a bare id unchanged', () => {
      expect(toUnitCampaignUrlId('camp-2')).toBe('camp-2');
    });

    it('returns empty string for null, undefined, and empty input', () => {
      expect(toUnitCampaignUrlId(null)).toBe('');
      expect(toUnitCampaignUrlId(undefined)).toBe('');
      expect(toUnitCampaignUrlId('')).toBe('');
    });
  });

  describe('ensureUnitCampaignId', () => {
    it('rebuilds the composite UC# id from the unit and campaign path segments', () => {
      expect(ensureUnitCampaignId('unit-1', 'camp-2')).toBe('UC#unit-1#camp-2');
    });

    it('passes an already-prefixed id through untouched (legacy tolerance)', () => {
      expect(ensureUnitCampaignId('unit-1', 'UC#unit-1#camp-2')).toBe('UC#unit-1#camp-2');
      // Even a mismatched prefix is passed through verbatim: the caller asked
      // for the id as-is, and re-prefixing would corrupt it.
      expect(ensureUnitCampaignId('unit-9', 'UC#unit-1#camp-2')).toBe('UC#unit-1#camp-2');
    });

    it('returns the raw id when no unit id is available', () => {
      expect(ensureUnitCampaignId(null, 'camp-2')).toBe('camp-2');
      expect(ensureUnitCampaignId('', 'camp-2')).toBe('camp-2');
    });

    it('returns empty string for empty or missing raw ids', () => {
      expect(ensureUnitCampaignId('unit-1', '')).toBe('');
      expect(ensureUnitCampaignId('unit-1', null)).toBe('');
      expect(ensureUnitCampaignId('unit-1', undefined)).toBe('');
    });

    it('round-trips with toUnitCampaignUrlId', () => {
      const composite = 'UC#unit-1#camp-2';
      expect(ensureUnitCampaignId('unit-1', toUnitCampaignUrlId(composite))).toBe(composite);
    });
  });
});
