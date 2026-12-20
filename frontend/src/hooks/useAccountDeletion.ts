import { useState, useCallback, useRef } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { DELETE_SELLER_PROFILE, DELETE_MY_ACCOUNT, MY_UNITS } from '../lib/graphql';
import { fetchAllMyProfiles } from '../lib/myProfiles';
import { UNIT_PAGE_SIZE, unitDisplayName } from '../lib/units';
import type { GqlMyUnitsQuery, GqlUnit } from '../types/graphql-generated';

export type DeletionStep = 'idle' | 'discovering' | 'deleting-profiles' | 'deleting-account' | 'completed' | 'error';

export interface ProfileDeletionItem {
  profileId: string;
  sellerName: string;
  status: 'pending' | 'in-progress' | 'completed' | 'failed';
  error?: string;
}

export interface UseAccountDeletionOptions {
  onSuccess?: () => Promise<void> | void;
}

export interface UseAccountDeletionReturn {
  step: DeletionStep;
  profiles: ProfileDeletionItem[];
  error: string | null;
  isProcessing: boolean;
  isLoadingProfiles: boolean;
  isDiscovered: boolean;
  loadProfiles: () => Promise<ProfileDeletionItem[]>;
  startDeletion: () => Promise<void>;
  resumeDeletion: () => Promise<void>;
  reset: () => void;
}

function isNotFoundError(err: unknown): boolean {
  if (!err || typeof err !== 'object') {
    return false;
  }
  const message =
    'message' in err && typeof (err as { message: unknown }).message === 'string'
      ? (err as { message: string }).message.toLowerCase()
      : '';
  return message.includes('not found');
}

async function fetchProfiles(client: ReturnType<typeof useApolloClient>): Promise<ProfileDeletionItem[]> {
  const profiles = await fetchAllMyProfiles(client);
  return profiles
    .filter((item) => Boolean(item?.profileId))
    .map((item) => ({
      profileId: item.profileId,
      sellerName: item.sellerName || 'Scout Profile',
      status: 'pending' as const,
    }));
}

async function deleteSingleProfile(client: ReturnType<typeof useApolloClient>, profileId: string): Promise<void> {
  try {
    const result = await client.mutate({
      mutation: DELETE_SELLER_PROFILE,
      variables: { profileId },
    });
    if (result.error) {
      throw result.error;
    }
  } catch (err) {
    if (!isNotFoundError(err)) {
      throw err;
    }
  }
}

async function executeAccountDeletion(client: ReturnType<typeof useApolloClient>): Promise<void> {
  const result = await client.mutate({
    mutation: DELETE_MY_ACCOUNT,
  });
  if (result.error) {
    throw result.error;
  }
}

/**
 * Find any Unit where the caller is the sole admin before deleting a profile.
 *
 * The server refuses final-admin account deletion with CONFLICT; checking here
 * first stops the client cascade before it removes Scout profiles that would
 * have to be rebuilt once another admin is added.
 */
type UnitsPage = NonNullable<GqlMyUnitsQuery['myUnits']>;

async function fetchMyUnitsPage(client: ReturnType<typeof useApolloClient>, cursor?: string): Promise<UnitsPage | null> {
  const { data, error } = await client.query<GqlMyUnitsQuery>({
    query: MY_UNITS,
    variables: { page: cursor ? { limit: UNIT_PAGE_SIZE, cursor } : { limit: UNIT_PAGE_SIZE } },
    fetchPolicy: 'network-only',
  });
  if (error) {
    throw error;
  }
  return data?.myUnits ?? null;
}

function nextUnitsCursor(page: UnitsPage, visited: Set<string>): string | undefined {
  const info = page.pageInfo;
  if (!info) {
    throw new Error('connection myUnits returned no pageInfo');
  }
  if (info.hasNextPage === false) {
    return undefined;
  }
  const next = info.endCursor;
  if (!next) {
    throw new Error('connection myUnits reports a next page with no cursor');
  }
  if (visited.has(next)) {
    throw new Error('connection myUnits cursor did not advance');
  }
  visited.add(next);
  return next;
}

function isSoleAdminUnit(unit: GqlUnit): boolean {
  return (unit.adminCount ?? 0) <= 1;
}

async function fetchSoleAdminUnits(client: ReturnType<typeof useApolloClient>): Promise<GqlUnit[]> {
  const soleAdminUnits: GqlUnit[] = [];
  const visited = new Set<string>();
  let cursor: string | undefined;
  do {
    const page = await fetchMyUnitsPage(client, cursor);
    if (!page) {
      throw new Error('connection query returned no myUnits payload');
    }
    soleAdminUnits.push(...(page.items ?? []).filter(isSoleAdminUnit));
    cursor = nextUnitsCursor(page, visited);
  } while (cursor);
  return soleAdminUnits;
}

const MAX_SHOWN_UNIT_NAMES = 3;

function soleAdminError(units: GqlUnit[]): Error {
  const unique = Array.from(new Map(units.map((u) => [u.unitId, u])).values());
  const shown = unique.slice(0, MAX_SHOWN_UNIT_NAMES).map(unitDisplayName).join(', ');
  const extra = unique.length - MAX_SHOWN_UNIT_NAMES;
  const names = extra > 0 ? `${shown}, and ${extra} more` : shown;
  return new Error(
    `You are the last Unit admin of ${names}. Add another Unit admin before deleting your account; no further profiles were deleted.`,
  );
}

const COMPLETION_BANNER_DELAY_MS = 500;

export function useAccountDeletion(options?: UseAccountDeletionOptions): UseAccountDeletionReturn {
  const client = useApolloClient();
  const [step, setStep] = useState<DeletionStep>('idle');
  const [profiles, setProfiles] = useState<ProfileDeletionItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [isLoadingProfiles, setIsLoadingProfiles] = useState(false);
  const [isDiscovered, setIsDiscovered] = useState(false);
  const inFlightRef = useRef(false);
  const generationRef = useRef(0);

  const updateProfileStatus = useCallback((index: number, patch: Partial<ProfileDeletionItem>) => {
    setProfiles((prev) => {
      const copy = [...prev];
      if (copy[index]) {
        copy[index] = { ...copy[index], ...patch };
      }
      return copy;
    });
  }, []);

  const loadProfiles = useCallback(async () => {
    setIsLoadingProfiles(true);
    setError(null);
    try {
      const discovered = await fetchProfiles(client);
      setProfiles(discovered);
      setIsDiscovered(true);
      setIsLoadingProfiles(false);
      return discovered;
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to load user profiles';
      setError(msg);
      setIsLoadingProfiles(false);
      return [];
    }
  }, [client]);

  const finalizeAccountDeletion = useCallback(async () => {
    setStep('deleting-account');
    try {
      await executeAccountDeletion(client);
      setStep('completed');
      await new Promise((resolve) => setTimeout(resolve, COMPLETION_BANNER_DELAY_MS));
      await options?.onSuccess?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to delete account';
      setError(msg);
      setStep('error');
    }
  }, [client, options]);

  const runProfileDeletionLoop = useCallback(
    async (currentProfiles: ProfileDeletionItem[], startIndex: number) => {
      for (let i = startIndex; i < currentProfiles.length; i++) {
        const item = currentProfiles[i];
        if (item.status === 'completed') {
          continue;
        }

        updateProfileStatus(i, { status: 'in-progress', error: undefined });
        try {
          await deleteSingleProfile(client, item.profileId);
          updateProfileStatus(i, { status: 'completed' });
        } catch (err) {
          const msg = err instanceof Error ? err.message : 'Failed to delete profile';
          updateProfileStatus(i, { status: 'failed', error: msg });
          setError(msg);
          setStep('error');
          return;
        }
      }

      await finalizeAccountDeletion();
    },
    [client, finalizeAccountDeletion, updateProfileStatus],
  );

  const discoverProfiles = useCallback(async () => {
    setStep('discovering');
    try {
      const discovered = await fetchProfiles(client);
      setProfiles(discovered);
      setIsDiscovered(true);
      return discovered;
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to load user profiles';
      setError(msg);
      setStep('error');
      return null;
    }
  }, [client]);

  const checkNoSoleAdminUnits = useCallback(async (gen: number): Promise<boolean> => {
    try {
      const soleAdminUnits = await fetchSoleAdminUnits(client);
      if (gen !== generationRef.current) {
        return false;
      }
      if (soleAdminUnits.length === 0) {
        return true;
      }
      setError(soleAdminError(soleAdminUnits).message);
    } catch {
      if (gen !== generationRef.current) {
        return false;
      }
      setError('Failed to check Unit admin status');
    }
    setStep('error');
    return false;
  }, [client]);

  const deleteProfilesAfterPreflight = useCallback(
    async (targetProfiles: ProfileDeletionItem[], gen: number) => {
      setStep('deleting-profiles');
      if (await checkNoSoleAdminUnits(gen)) {
        await runProfileDeletionLoop(targetProfiles, 0);
      }
    },
    [checkNoSoleAdminUnits, runProfileDeletionLoop],
  );

  const startDeletion = useCallback(async () => {
    if (inFlightRef.current) {
      return;
    }
    inFlightRef.current = true;
    const gen = generationRef.current;
    try {
      setError(null);
      let current = profiles;

      if (!isDiscovered) {
        const discovered = await discoverProfiles();
        if (discovered === null || gen !== generationRef.current) {
          return;
        }
        current = discovered;
      }

      await deleteProfilesAfterPreflight(current, gen);
    } finally {
      inFlightRef.current = false;
    }
  }, [deleteProfilesAfterPreflight, discoverProfiles, isDiscovered, profiles]);

  const resumeWithProfiles = useCallback(
    async (targetProfiles: ProfileDeletionItem[], gen: number) => {
      if (targetProfiles.some((p) => p.status !== 'completed')) {
        await deleteProfilesAfterPreflight(targetProfiles, gen);
        return;
      }
      if (await checkNoSoleAdminUnits(gen)) {
        await finalizeAccountDeletion();
      }
    },
    [checkNoSoleAdminUnits, deleteProfilesAfterPreflight, finalizeAccountDeletion],
  );

  const resumeFromCurrent = useCallback(
    async (gen: number) => {
      if (isDiscovered) {
        await resumeWithProfiles(profiles, gen);
        return;
      }
      const discovered = await discoverProfiles();
      if (discovered !== null && gen === generationRef.current) {
        await deleteProfilesAfterPreflight(discovered, gen);
      }
    },
    [deleteProfilesAfterPreflight, discoverProfiles, isDiscovered, profiles, resumeWithProfiles],
  );

  const resumeDeletion = useCallback(async () => {
    if (inFlightRef.current) {
      return;
    }
    inFlightRef.current = true;
    try {
      setError(null);
      await resumeFromCurrent(generationRef.current);
    } finally {
      inFlightRef.current = false;
    }
  }, [resumeFromCurrent]);

  const reset = useCallback(() => {
    if (inFlightRef.current) {
      return;
    }
    generationRef.current += 1;
    setStep('idle');
    setProfiles([]);
    setError(null);
    setIsLoadingProfiles(false);
    setIsDiscovered(false);
  }, []);

  const isProcessing = step === 'discovering' || step === 'deleting-profiles' || step === 'deleting-account';

  return {
    step,
    profiles,
    error,
    isProcessing,
    isLoadingProfiles,
    isDiscovered,
    loadProfiles,
    startDeletion,
    resumeDeletion,
    reset,
  };
}
