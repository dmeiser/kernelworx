import { useEffect, useMemo, useState } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { LIST_SCOUT_CAMPAIGN_JOINS } from '../lib/graphql';
import { tokenConnectionFetcher } from '../lib/tokenConnection';
import { loadReportDataset } from '../lib/reportLoader';
import type { GqlListScoutCampaignJoinsQuery } from '../types/graphql-generated';

export type ScoutCampaignJoin = GqlListScoutCampaignJoinsQuery['listCampaignsByProfile']['campaigns'][number];

type JoinRestState = {
  profileId: string;
  nextToken: string | null;
  campaigns: ScoutCampaignJoin[];
  loading: boolean;
  failed: boolean;
};

export interface CompleteScoutCampaignJoinsState {
  campaigns: readonly ScoutCampaignJoin[];
  loadingRest: boolean;
  failedRest: boolean;
}

function drainScoutCampaignJoins(
  client: ReturnType<typeof useApolloClient>,
  profileId: string,
  firstCampaigns: readonly ScoutCampaignJoin[],
  nextToken: string,
  limit: number,
  signal: AbortSignal,
): Promise<ScoutCampaignJoin[]> {
  const fetchPage = tokenConnectionFetcher<ScoutCampaignJoin>({
    client,
    query: LIST_SCOUT_CAMPAIGN_JOINS,
    rootField: 'listCampaignsByProfile',
    rowsField: 'campaigns',
    variables: { profileId },
    signal,
  });
  return loadReportDataset(fetchPage, {
    limit,
    signal,
    identity: (row) => row.campaignId,
    // Single attempt per page to match drainConnection and avoid silent hangs on failed continuations.
    retry: { attempts: 1 },
    resume: { cursor: nextToken, pages: 1, rows: [...firstCampaigns] },
  }).then((dataset) => dataset.rows);
}

function idleRestState(profileId: string): JoinRestState {
  return { profileId, nextToken: null, campaigns: [], loading: false, failed: false };
}

function isIdleForProfile(state: JoinRestState, profileId: string): boolean {
  return (
    state.profileId === profileId &&
    state.nextToken === null &&
    state.campaigns.length === 0 &&
    !state.loading &&
    !state.failed
  );
}

export function useCompleteScoutCampaignJoins(
  firstPage: GqlListScoutCampaignJoinsQuery['listCampaignsByProfile'] | undefined,
  profileId: string,
  limit: number,
): CompleteScoutCampaignJoinsState {
  const client = useApolloClient();
  const [rest, setRest] = useState<JoinRestState>(() => idleRestState(profileId));
  const firstCampaigns = useMemo(() => firstPage?.campaigns ?? [], [firstPage]);
  const activeCursor = profileId ? (firstPage?.nextToken ?? null) : null;

  useEffect(() => {
    if (!activeCursor) {
      setRest((prev) => (isIdleForProfile(prev, profileId) ? prev : idleRestState(profileId)));
      return;
    }
    const controller = new AbortController();
    let active = true;
    setRest({ profileId, nextToken: activeCursor, campaigns: [], loading: true, failed: false });
    void drainScoutCampaignJoins(client, profileId, firstCampaigns, activeCursor, limit, controller.signal)
      .then((campaigns) => {
        if (active) setRest({ profileId, nextToken: activeCursor, campaigns, loading: false, failed: false });
      })
      .catch(() => {
        if (active) setRest({ profileId, nextToken: activeCursor, campaigns: [], loading: false, failed: true });
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [client, firstCampaigns, activeCursor, profileId, limit]);

  return useMemo(() => {
    if (!activeCursor) return { campaigns: firstCampaigns, loadingRest: false, failedRest: false };
    if (rest.profileId !== profileId || rest.nextToken !== activeCursor) {
      return { campaigns: firstCampaigns, loadingRest: true, failedRest: false };
    }
    return {
      campaigns: rest.campaigns.length > 0 ? rest.campaigns : firstCampaigns,
      loadingRest: rest.loading,
      failedRest: rest.failed,
    };
  }, [firstCampaigns, activeCursor, profileId, rest]);
}
