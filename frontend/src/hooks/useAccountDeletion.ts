import { useState, useCallback, useRef } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { DELETE_SELLER_PROFILE, DELETE_MY_ACCOUNT, MY_UNITS } from '../lib/graphql';
import { fetchAllMyProfiles } from '../lib/myProfiles';
import { claimNextCursor } from '../lib/paginationCursor';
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
 * Best-effort client preflight for sole-admin Units before deleting profiles.
 *
 * This only stops the common case early: MY_UNITS discovery is GSI-backed and
 * can lag a just-committed grant, and admin status can change after the
 * check. The authoritative refusal is server-side in DELETE_MY_ACCOUNT
 * (strongly consistent final-admin assert before any account-cascade delete).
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

function nextUnitsCursor(page: UnitsPage, current: string | null, visited: Set<string>): string | undefined {
  const info = page.pageInfo;
  if (!info) {
    throw new Error('connection myUnits returned no pageInfo');
  }
  if (!info.hasNextPage) {
    return undefined;
  }
  const result = claimNextCursor(info.endCursor, current, visited);
  if (!result.ok) {
    throw new Error(
      result.reason === 'no-cursor'
        ? 'connection myUnits reports a next page with no cursor'
        : 'connection myUnits cursor did not advance',
    );
  }
  return result.cursor;
}

function isSoleAdminUnit(unit: GqlUnit): boolean {
  if (typeof unit.adminCount !== 'number' || !Number.isFinite(unit.adminCount)) {
    throw new Error('connection myUnits returned a Unit without adminCount');
  }
  return unit.adminCount <= 1;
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
    cursor = nextUnitsCursor(page, cursor ?? null, visited);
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

  const checkNoSoleAdminUnits = useCallback(async (): Promise<boolean> => {
    try {
      const soleAdminUnits = await fetchSoleAdminUnits(client);
      if (soleAdminUnits.length === 0) {
        return true;
      }
      setError(soleAdminError(soleAdminUnits).message);
    } catch (err) {
      const cause = err instanceof Error ? err.message : 'unknown error';
      setError(`Failed to check Unit admin status: ${cause}`);
    }
    setStep('error');
    return false;
  }, [client]);

  const deleteProfilesAfterPreflight = useCallback(
    async (targetProfiles: ProfileDeletionItem[]) => {
      setStep('deleting-profiles');
      if (await checkNoSoleAdminUnits()) {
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
    try {
      setError(null);
      let current = profiles;

      if (!isDiscovered) {
        const discovered = await discoverProfiles();
        if (discovered === null) {
          return;
        }
        current = discovered;
      }

      await deleteProfilesAfterPreflight(current);
    } finally {
      inFlightRef.current = false;
    }
  }, [deleteProfilesAfterPreflight, discoverProfiles, isDiscovered, profiles]);

  const resumeWithProfiles = useCallback(
    async (targetProfiles: ProfileDeletionItem[]) => {
      if (targetProfiles.some((p) => p.status !== 'completed')) {
        await deleteProfilesAfterPreflight(targetProfiles);
        return;
      }
      setStep('deleting-profiles');
      if (await checkNoSoleAdminUnits()) {
        await finalizeAccountDeletion();
      }
    },
    [checkNoSoleAdminUnits, deleteProfilesAfterPreflight, finalizeAccountDeletion],
  );

  const resumeFromCurrent = useCallback(async () => {
    if (isDiscovered) {
      await resumeWithProfiles(profiles);
      return;
    }
    const discovered = await discoverProfiles();
    if (discovered !== null) {
      await deleteProfilesAfterPreflight(discovered);
    }
  }, [deleteProfilesAfterPreflight, discoverProfiles, isDiscovered, profiles, resumeWithProfiles]);

  const resumeDeletion = useCallback(async () => {
    if (inFlightRef.current) {
      return;
    }
    inFlightRef.current = true;
    try {
      setError(null);
      await resumeFromCurrent();
    } finally {
      inFlightRef.current = false;
    }
  }, [resumeFromCurrent]);

  const reset = useCallback(() => {
    if (inFlightRef.current) {
      return;
    }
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
