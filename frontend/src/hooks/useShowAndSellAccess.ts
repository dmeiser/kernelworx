/**
 * useShowAndSellAccess - the shared Show & Sells eligibility gate.
 *
 * One query (`MyShowAndSellAccess`), two consumers: the long-lived
 * `<AppLayout>` sidebar (`revalidateOnMount: true` -> `cache-and-network`,
 * then `nextFetchPolicy: 'cache-first'`) and secondary per-route consumers like
 * `<HomePage>` (default `cache-first`). Keeping secondary consumers on
 * `cache-first` ensures navigating back to `/home` right after an in-session
 * grant never fires a redundant network read against a lagging DynamoDB GSI
 * that could overwrite the freshly stamped `true` with a stale `false`.
 * In-session grants stamp the cache directly via
 * `grantShowAndSellAccessInCache`, and revocations/transfers refresh it via
 * `refetchQueries: ['MyShowAndSellAccess']`.
 */

import { useQuery } from '@apollo/client/react';
import type { ApolloCache } from '@apollo/client';
import { MY_SHOW_AND_SELL_ACCESS } from '../lib/unitGraphql';
import type { GqlMyShowAndSellAccessQuery } from '../types';

/**
 * A one-way eligibility grant patch: only `true` can be stamped. Absent keys
 * leave the cached flag untouched, so stamping one grant never clears the
 * other (e.g. a unit admin who joins a campaign keeps `isUnitAdmin`).
 */
export interface ShowAndSellAccessGrantPatch {
  isUnitAdmin?: true;
  hasJoinedScoutCampaign?: true;
}

/** Options controlling whether a consumer revalidates cached access on mount. */
export interface UseShowAndSellAccessOptions {
  /**
   * When true, mounts with `cache-and-network` before switching to
   * `cache-first`. Intended ONLY for the long-lived `<AppLayout>` shell so
   * secondary route mounts (like `<HomePage>`) stay strictly `cache-first` and
   * cannot clobber a freshly stamped in-session grant against a lagging GSI.
   */
  revalidateOnMount?: boolean;
}

/** Merges one grant flag: the granted value wins, then the cached value, else false. */
const mergeGrantFlag = (granted: boolean | undefined, cached: boolean | undefined): boolean =>
  granted ?? cached ?? false;

/** Selects the initial Apollo fetch policy for a gate consumer. */
const resolveFetchPolicy = (
  options?: UseShowAndSellAccessOptions,
): 'cache-and-network' | 'cache-first' =>
  options?.revalidateOnMount ? 'cache-and-network' : 'cache-first';

/**
 * Returns whether the caller may see the Show & Sells surface: a unit admin
 * OR a member of a joined scout campaign. Skipped entirely when `enabled` is
 * false (no account), in which case the answer stays false. `errorPolicy:
 * 'all'` keeps a failed access query a silent "no access" instead of an error
 * state the consumer would have to handle.
 */
export const useShowAndSellAccess = (
  enabled: boolean,
  options?: UseShowAndSellAccessOptions,
): boolean => {
  const { data } = useQuery<GqlMyShowAndSellAccessQuery>(MY_SHOW_AND_SELL_ACCESS, {
    skip: !enabled,
    fetchPolicy: resolveFetchPolicy(options),
    nextFetchPolicy: 'cache-first',
    errorPolicy: 'all',
  });
  // Split into two steps so every optional-chain link has both a defined and
  // an undefined path exercised by the tests.
  const access = data?.myShowAndSellAccess;
  return Boolean(access?.isUnitAdmin || access?.hasJoinedScoutCampaign);
};

/**
 * Stamps an in-session grant straight into the normalized cache, bypassing
 * the network: a refetch would race the DynamoDB GSI behind
 * `myShowAndSellAccess` and could briefly re-read the pre-grant row,
 * overwriting the fresh `true` with a stale `false`. The stamped flags merge
 * over whatever the cache already holds, so stamping one grant never clears
 * the other.
 */
export const grantShowAndSellAccessInCache = (
  cache: ApolloCache,
  patch: ShowAndSellAccessGrantPatch,
): void => {
  cache.updateQuery<GqlMyShowAndSellAccessQuery>({ query: MY_SHOW_AND_SELL_ACCESS }, (existing) => {
    // Hoisted so every optional-chain link has both a defined and an
    // undefined path exercised by the tests (cold cache vs. populated).
    const cached = existing?.myShowAndSellAccess;
    return {
      myShowAndSellAccess: {
        __typename: 'ShowAndSellAccess',
        isUnitAdmin: mergeGrantFlag(patch.isUnitAdmin, cached?.isUnitAdmin),
        hasJoinedScoutCampaign: mergeGrantFlag(
          patch.hasJoinedScoutCampaign,
          cached?.hasJoinedScoutCampaign,
        ),
      },
    };
  });
};
