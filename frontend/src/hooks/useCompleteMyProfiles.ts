import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { readOwnProfiles, type OwnProfile } from '../lib/scoutScopes';
import type { GqlListMyProfilesQuery } from '../types/graphql-generated';

const EMPTY_PROFILES: readonly OwnProfile[] = [];
const EMPTY_IDS: ReadonlySet<string> = new Set();

// Consistency invariant: profiles holds page-1 + continuation rows; firstIds marks the rows belonging to source's page 1.
type RestState = {
  source: GqlListMyProfilesQuery | undefined;
  attempt: number;
  profiles: readonly OwnProfile[];
  firstIds: ReadonlySet<string>;
  hasDrained: boolean;
  loading: boolean;
  failed: boolean;
};

const INITIAL_REST: RestState = {
  source: undefined,
  attempt: 0,
  profiles: EMPTY_PROFILES,
  firstIds: EMPTY_IDS,
  hasDrained: false,
  loading: false,
  failed: false,
};

export interface CompleteMyProfilesResult {
  profiles: readonly OwnProfile[];
  loadingRest: boolean;
  failedRest: boolean;
  hasCompletePages: boolean;
  retry: () => void;
  refresh: (refetchFirstPage: () => Promise<unknown>) => Promise<void>;
}

function firstPageProfilesOf(firstPage: GqlListMyProfilesQuery | undefined): readonly OwnProfile[] {
  return firstPage?.listMyProfiles?.profiles ?? EMPTY_PROFILES;
}

function profileIdSet(profiles: readonly OwnProfile[]): ReadonlySet<string> {
  return new Set(profiles.map((profile) => profile.profileId));
}

// Re-draining keeps current page 1 plus prior continuation rows; source === firstPage means rest.profiles already matches.
function mergeFallbackProfiles(firstPage: GqlListMyProfilesQuery | undefined, rest: RestState): readonly OwnProfile[] {
  const currentFirst = firstPageProfilesOf(firstPage);
  if (!rest.hasDrained) return currentFirst;
  if (rest.source === firstPage) return rest.profiles;
  const currentIds = profileIdSet(currentFirst);
  const continuation = rest.profiles.filter(
    (profile) => !rest.firstIds.has(profile.profileId) && !currentIds.has(profile.profileId),
  );
  return [...currentFirst, ...continuation];
}

function isFresh(firstPage: GqlListMyProfilesQuery | undefined, attempt: number, rest: RestState): boolean {
  return rest.source === firstPage && rest.attempt === attempt;
}

function resolvedProfilesFor(
  firstPage: GqlListMyProfilesQuery | undefined,
  rest: RestState,
  loadingRest: boolean,
  failedRest: boolean,
): readonly OwnProfile[] {
  return loadingRest || failedRest ? mergeFallbackProfiles(firstPage, rest) : rest.profiles;
}

function resolveResult(
  firstPage: GqlListMyProfilesQuery | undefined,
  nextToken: string | null,
  attempt: number,
  rest: RestState,
  actions: Pick<CompleteMyProfilesResult, 'retry' | 'refresh'>,
): CompleteMyProfilesResult {
  if (nextToken === null) {
    return {
      profiles: firstPageProfilesOf(firstPage),
      loadingRest: false,
      failedRest: false,
      hasCompletePages: firstPage !== undefined,
      ...actions,
    };
  }
  const fresh = isFresh(firstPage, attempt, rest);
  const loadingRest = !fresh || rest.loading;
  const failedRest = fresh && rest.failed;
  return {
    profiles: resolvedProfilesFor(firstPage, rest, loadingRest, failedRest),
    loadingRest,
    failedRest,
    hasCompletePages: rest.hasDrained,
    ...actions,
  };
}

function nextRestState(
  prev: RestState,
  source: GqlListMyProfilesQuery,
  attempt: number,
  status: Pick<RestState, 'loading' | 'failed'>,
): RestState {
  const merged = mergeFallbackProfiles(source, prev);
  return {
    source,
    attempt,
    profiles: prev.hasDrained ? merged : EMPTY_PROFILES,
    firstIds: profileIdSet(firstPageProfilesOf(source)),
    hasDrained: prev.hasDrained,
    ...status,
  };
}

function nextPendingState(prev: RestState, source: GqlListMyProfilesQuery, attempt: number): RestState {
  return nextRestState(prev, source, attempt, { loading: true, failed: false });
}

function nextFailedState(prev: RestState, source: GqlListMyProfilesQuery, attempt: number): RestState {
  return nextRestState(prev, source, attempt, { loading: false, failed: true });
}

export function useCompleteMyProfiles(firstPage: GqlListMyProfilesQuery | undefined): CompleteMyProfilesResult {
  const client = useApolloClient();
  const [attempt, setAttempt] = useState(0);
  const [rest, setRest] = useState<RestState>(INITIAL_REST);
  const nextToken = firstPage?.listMyProfiles?.nextToken ?? null;
  const latestFirstPage = useRef(firstPage);
  useLayoutEffect(() => {
    latestFirstPage.current = firstPage;
  }, [firstPage]);
  const retry = useCallback(() => setAttempt((previous) => previous + 1), []);
  const refresh = useCallback(async (refetchFirstPage: () => Promise<unknown>) => {
    const sourceBefore = latestFirstPage.current;
    try {
      await refetchFirstPage();
    } finally {
      if (latestFirstPage.current === sourceBefore) {
        setAttempt((previous) => previous + 1);
      }
    }
  }, []);

  useEffect(() => {
    if (!firstPage || nextToken === null) {
      setRest(INITIAL_REST);
      return;
    }
    const controller = new AbortController();
    setRest((prev) => nextPendingState(prev, firstPage, attempt));
    void readOwnProfiles(client, firstPage, controller.signal)
      .then((profiles) => {
        if (!controller.signal.aborted) {
          setRest({
            source: firstPage,
            attempt,
            profiles,
            firstIds: profileIdSet(firstPageProfilesOf(firstPage)),
            hasDrained: true,
            loading: false,
            failed: false,
          });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setRest((prev) => nextFailedState(prev, firstPage, attempt));
        }
      });
    return () => {
      controller.abort();
    };
  }, [client, firstPage, nextToken, attempt]);

  return resolveResult(firstPage, nextToken, attempt, rest, { retry, refresh });
}
