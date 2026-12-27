import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';

const mockNavigate = vi.fn();
vi.mock('react-router-dom', () => ({
  useNavigate: () => mockNavigate,
  useLocation: () => ({ state: null }),
}));

const mockApolloClient = { __mockClient: true };
const mockUseApolloClient = vi.fn(() => mockApolloClient);
vi.mock('@apollo/client/react', () => ({
  useApolloClient: () => mockUseApolloClient(),
}));

const mockFetchAllMyProfiles = vi.fn();
vi.mock('../../src/lib/myProfiles', () => ({
  fetchAllMyProfiles: (...args: unknown[]) => mockFetchAllMyProfiles(...args),
}));

const mockProfiles = [{ profileId: 'prof-1', sellerName: 'Scout 1', isOwner: true }];

const mockCatalogsData = {
  filteredPublicCatalogs: [],
  filteredMyCatalogs: [],
  catalogsLoading: false,
};
const mockUseCatalogsData = vi.fn(() => mockCatalogsData);
vi.mock('../../src/hooks/useCatalogsData', () => ({
  useCatalogsData: () => mockUseCatalogsData(),
}));

const mockUseProfileEffects = vi.fn();
vi.mock('../../src/hooks/useProfileEffects', () => ({
  useProfileEffects: (...args: unknown[]) => mockUseProfileEffects(...args),
}));

const mockUseProfileRefetch = vi.fn();
vi.mock('../../src/hooks/useProfileRefetch', () => ({
  useProfileRefetch: (fn: () => void) => mockUseProfileRefetch(fn),
}));

const mockHandleSubmit = vi.fn();
const mockUseCreateCampaignSubmitHandler = vi.fn((_formState: unknown) => ({
  handleSubmit: mockHandleSubmit,
  isFormValid: true,
}));
vi.mock('../../src/hooks/useCreateCampaignSubmitHandler', () => ({
  useCreateCampaignSubmitHandler: (formState: unknown) => mockUseCreateCampaignSubmitHandler(formState),
}));

import { useCreateCampaignPageSetup } from '../../src/hooks/useCreateCampaignPageSetup';

describe('useCreateCampaignPageSetup', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockFetchAllMyProfiles.mockResolvedValue(mockProfiles);
  });

  it('loads profiles through fetchAllMyProfiles and exposes them', async () => {
    const { result } = renderHook(() => useCreateCampaignPageSetup());

    await waitFor(() => expect(result.current.profiles).toBe(mockProfiles));
    expect(result.current.profilesLoading).toBe(false);
    expect(mockFetchAllMyProfiles).toHaveBeenCalledWith(mockApolloClient);
  });

  it('keeps the prior profile list when loading profiles fails', async () => {
    mockFetchAllMyProfiles.mockRejectedValue(new Error('network boom'));

    const { result } = renderHook(() => useCreateCampaignPageSetup());

    await waitFor(() => expect(result.current.profilesLoading).toBe(false));
    expect(result.current.profiles).toEqual([]);
  });

  it('delegates catalog queries to useCatalogsData without arguments', () => {
    const { result } = renderHook(() => useCreateCampaignPageSetup());

    // Every call must be argument-free: the hook owns its queries now.
    expect(mockUseCatalogsData).toHaveBeenCalledWith();
    expect(mockUseCatalogsData.mock.calls.every((call) => call.length === 0)).toBe(true);
    expect(result.current.filteredPublicCatalogs).toBe(mockCatalogsData.filteredPublicCatalogs);
    expect(result.current.filteredMyCatalogs).toBe(mockCatalogsData.filteredMyCatalogs);
    expect(result.current.catalogsLoading).toBe(false);
  });

  it('passes the profile list and loading state to useProfileEffects', async () => {
    const { result } = renderHook(() => useCreateCampaignPageSetup());

    await waitFor(() => expect(result.current.profilesLoading).toBe(false));

    const lastCall = mockUseProfileEffects.mock.calls.at(-1);
    expect(lastCall).toBeDefined();
    expect(lastCall![0]).toBe('');
    expect(typeof lastCall![1]).toBe('function');
    expect(lastCall![2]).toBe(mockProfiles);
    expect(lastCall![3]).toBe(false);
  });

  it('wires the profile refetch callback to reload profiles', async () => {
    const { result } = renderHook(() => useCreateCampaignPageSetup());

    await waitFor(() => expect(result.current.profilesLoading).toBe(false));
    // The hook re-renders while profiles load, so assert on the latest wiring
    // rather than an exact call count.
    expect(mockUseProfileRefetch).toHaveBeenCalled();

    const refetchCallback = mockUseProfileRefetch.mock.calls.at(-1)?.[0] as () => void;
    mockFetchAllMyProfiles.mockClear();

    await act(async () => {
      refetchCallback();
    });

    expect(mockFetchAllMyProfiles).toHaveBeenCalledTimes(1);
  });

  it('exposes the submit handler and validity from useCreateCampaignSubmitHandler', () => {
    const { result } = renderHook(() => useCreateCampaignPageSetup());

    expect(mockUseCreateCampaignSubmitHandler).toHaveBeenCalledWith(
      expect.objectContaining({ profileId: '' }),
    );
    expect(result.current.handleSubmit).toBe(mockHandleSubmit);
    expect(result.current.isFormValid).toBe(true);
  });

  it('preserves formState reference stability across rerenders when form values do not change', () => {
    const { result, rerender } = renderHook(() => useCreateCampaignPageSetup());
    const initialFormState = result.current.formState;

    rerender();

    expect(result.current.formState).toBe(initialFormState);
  });

  it('keeps the profile refetch callback reference stable across rerenders', async () => {
    const { result, rerender } = renderHook(() => useCreateCampaignPageSetup());
    await waitFor(() => expect(result.current.profilesLoading).toBe(false));

    const firstCallback = mockUseProfileRefetch.mock.calls.at(-1)?.[0];
    rerender();
    rerender();

    const lastCallback = mockUseProfileRefetch.mock.calls.at(-1)?.[0];
    expect(lastCallback).toBe(firstCallback);
  });
});
