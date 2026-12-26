import { describe, it, expect } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useCreateCampaignValidation } from '../../src/hooks/useCreateCampaignValidation';

describe('useCreateCampaignValidation', () => {
  describe('validateProfileSelection', () => {
    it('returns invalid when profileId is empty', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('', 'Campaign', 'catalog-1', '', '', '', '', 2026));

      const validation = result.current.validateProfileSelection();
      expect(validation.isValid).toBe(false);
      expect(validation.error).toBe('Please select a profile');
    });

    it('returns valid when profileId is provided', () => {
      const { result } = renderHook(() =>
        useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', '', '', '', '', 2026),
      );

      const validation = result.current.validateProfileSelection();
      expect(validation.isValid).toBe(true);
      expect(validation.error).toBeNull();
    });
  });

  describe('validateUnitFields', () => {
    it('returns valid when no unit type is specified', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', '', '', '', '', 2026));

      const validation = result.current.validateUnitFields();
      expect(validation.isValid).toBe(true);
      expect(validation.error).toBeNull();
    });

    it('returns invalid when unit type is set but other fields are missing', () => {
      const { result } = renderHook(() =>
        useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', 'Pack', '', '', '', 2026),
      );

      const validation = result.current.validateUnitFields();
      expect(validation.isValid).toBe(false);
      expect(validation.error).toBe('When specifying a unit, all fields (unit number, city, state) are required');
    });

    it('returns invalid when unit type is set but city is missing', () => {
      const { result } = renderHook(() =>
        useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', 'Pack', '123', '', 'TX', 2026),
      );

      const validation = result.current.validateUnitFields();
      expect(validation.isValid).toBe(false);
      expect(validation.error).toBe('When specifying a unit, all fields (unit number, city, state) are required');
    });

    it('returns valid when all unit fields are provided', () => {
      const { result } = renderHook(() =>
        useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', 'Pack', '123', 'Austin', 'TX', 2026),
      );

      const validation = result.current.validateUnitFields();
      expect(validation.isValid).toBe(true);
      expect(validation.error).toBeNull();
    });
  });

  describe('isFormValid', () => {
    it('returns true when profileId, campaignName, and catalogId are set', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', '', '', '', '', 2026));

      expect(result.current.isFormValid).toBe(true);
    });

    it('returns false when profileId is empty', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('', 'Campaign', 'catalog-1', '', '', '', '', 2026));

      expect(result.current.isFormValid).toBe(false);
    });

    it('returns false when campaignName is missing', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', '', 'catalog-1', '', '', '', '', 2026));

      expect(result.current.isFormValid).toBe(false);
    });

    it('returns false when catalogId is missing', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', 'Campaign', '', '', '', '', '', 2026));

      expect(result.current.isFormValid).toBe(false);
    });
  });

  describe('validateCampaignYear', () => {
    it('accepts the upper bound of the range', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', '', '', '', '', 2050));

      const validation = result.current.validateCampaignYear();
      expect(validation.isValid).toBe(true);
      expect(validation.error).toBeNull();
    });

    it('rejects a year past the upper bound and names the range', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', '', '', '', '', 2051));

      const validation = result.current.validateCampaignYear();
      expect(validation.isValid).toBe(false);
      expect(validation.error).toBe('Campaign year must be between 2020 and 2050');
    });

    it('rejects a year before the lower bound', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', '', '', '', '', 2019));

      expect(result.current.validateCampaignYear().isValid).toBe(false);
    });

    it('rejects a year that is not a whole number', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', '', '', '', '', Number.NaN));

      expect(result.current.validateCampaignYear().isValid).toBe(false);
    });

    it('reports an out-of-range year through validateCampaignYear rather than isFormValid', () => {
      const { result } = renderHook(() => useCreateCampaignValidation('profile-1', 'Campaign', 'catalog-1', '', '', '', '', 2099));

      expect(result.current.isFormValid).toBe(true);
      expect(result.current.validateCampaignYear().isValid).toBe(false);
    });
  });
});
