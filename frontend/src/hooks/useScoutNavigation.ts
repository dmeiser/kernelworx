import React from 'react';
import { useLocation } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import {
  isIdentityComplete,
  isIdentitySettled,
  readableProfiles,
  SCOUT_CAMPAIGN_JOINS_CHANGED_EVENT,
  scoutReportPath,
  scoutSignupsPath,
} from '../lib/units';
import { tokenConnectionFetcher } from '../lib/tokenConnection';
import { loadReportDataset, mapBounded } from '../lib/reportLoader';
import { useCompleteMyProfiles, type CompleteMyProfilesResult } from './useCompleteMyProfiles';
import { LIST_MY_PROFILES, LIST_MY_SHARES_SUMMARY, LIST_SCOUT_CAMPAIGN_JOINS } from '../lib/graphql';
import type {
  GqlListMyProfilesQuery,
  GqlListMySharesSummaryQuery,
  GqlListScoutCampaignJoinsQuery,
} from '../types/graphql-generated';

export interface ScoutSignupsNavItem {
  key: string;
  label: string;
  path: string;
  testId: string;
}

export interface ScoutNavigation {
  scoutSignupsItems: readonly ScoutSignupsNavItem[];
  scoutReportPath: string | null;
}

type CampaignJoin = GqlListScoutCampaignJoinsQuery['listCampaignsByProfile']['campaigns'][number];

interface JoinEntry {
  campaigns: readonly CampaignJoin[] | null;
  error: boolean;
}

interface JoinedGroup {
  unitCampaignId: string;
  campaignName: string;
  campaignYear: number;
  profileIds: Set<string>;
}

type ApolloClient = ReturnType<typeof useApolloClient>;

// Fetches and drains all listCampaignsByProfile.nextToken pages for one
// profile. Failures are isolated per profile (unless aborted) because
// mapBounded stops remaining lanes on the first thrown error.
async function fetchProfileJoins(
  client: ApolloClient,
  profileId: string,
  signal: AbortSignal,
): Promise<readonly [string, JoinEntry][]> {
  const fetchPage = tokenConnectionFetcher<CampaignJoin>({
    client,
    query: LIST_SCOUT_CAMPAIGN_JOINS,
    rootField: 'listCampaignsByProfile',
    rowsField: 'campaigns',
    variables: { profileId },
    signal,
  });
  try {
    const dataset = await loadReportDataset(fetchPage, {
      limit: 100,
      signal,
      identity: (row) => row.campaignId,
      retry: { attempts: 1 },
    });
    return [[profileId, { campaigns: dataset.rows, error: false }]];
  } catch (error) {
    if (signal.aborted) throw error;
    return [[profileId, { campaigns: null, error: true }]];
  }
}

function loadAllProfileJoins(
  client: ApolloClient,
  profileIds: readonly string[],
  signal: AbortSignal,
): Promise<Record<string, JoinEntry>> {
  return mapBounded(
    profileIds,
    (profileId) => fetchProfileJoins(client, profileId, signal),
    { signal },
  ).then((entries) => Object.fromEntries(entries));
}

function watchJoinCaches(client: ApolloClient, ids: readonly string[], onChange: () => void): (() => void)[] {
  return ids.map((profileId) =>
    client.cache.watch({
      query: LIST_SCOUT_CAMPAIGN_JOINS,
      variables: { profileId },
      optimistic: false,
      callback: onChange,
    }),
  );
}

function useJoinsRefreshVersion(client: ApolloClient, profileIdsKey: string): number {
  const [refreshVersion, setRefreshVersion] = React.useState(0);
  React.useEffect(() => {
    const ids = JSON.parse(profileIdsKey) as string[];
    if (ids.length === 0) return undefined;
    let active = true;
    let scheduled = false;
    const scheduleRefresh = () => {
      if (scheduled) return;
      scheduled = true;
      queueMicrotask(() => {
        scheduled = false;
        if (active) setRefreshVersion((version) => version + 1);
      });
    };
    const unsubscribes = watchJoinCaches(client, ids, scheduleRefresh);
    window.addEventListener(SCOUT_CAMPAIGN_JOINS_CHANGED_EVENT, scheduleRefresh);
    return () => {
      active = false;
      window.removeEventListener(SCOUT_CAMPAIGN_JOINS_CHANGED_EVENT, scheduleRefresh);
      for (const unsubscribe of unsubscribes) unsubscribe();
    };
  }, [client, profileIdsKey]);
  return refreshVersion;
}

type OwnProfileRow = GqlListMyProfilesQuery['listMyProfiles']['profiles'][number];
type SharedProfileRow = GqlListMySharesSummaryQuery['listMyShares'][number];

const EMPTY_SHARED_PROFILES: readonly SharedProfileRow[] = [];

function sharedProfilesOf(data: GqlListMySharesSummaryQuery | undefined): readonly SharedProfileRow[] {
  return data?.listMyShares ?? EMPTY_SHARED_PROFILES;
}

function allReportableProfileIds(
  ownProfiles: readonly OwnProfileRow[],
  shares: readonly SharedProfileRow[],
): string[] {
  return [...new Set([...ownProfiles.map((p) => p.profileId), ...shares.map((s) => s.profileId)])];
}

// Invariant: JoinedGroup.unitCampaignId is guaranteed non-empty because
// activeJoinsOf filters falsy unitCampaignId values before grouping.
function activeJoinsOf(entry: JoinEntry | undefined): readonly CampaignJoin[] {
  if (!entry || entry.error || !entry.campaigns) return [];
  return entry.campaigns.filter((campaign) => Boolean(campaign.unitCampaignId) && campaign.isActive);
}

function recordJoinedGroup(groups: Map<string, JoinedGroup>, profileId: string, campaign: CampaignJoin): void {
  const unitCampaignId = campaign.unitCampaignId!;
  const existing = groups.get(unitCampaignId);
  if (!existing) {
    groups.set(unitCampaignId, {
      unitCampaignId,
      campaignName: campaign.campaignName || 'Unit Campaign',
      campaignYear: campaign.campaignYear,
      profileIds: new Set([profileId]),
    });
    return;
  }
  existing.profileIds.add(profileId);
  if (campaign.campaignYear > existing.campaignYear) {
    existing.campaignYear = campaign.campaignYear;
    existing.campaignName = campaign.campaignName || existing.campaignName;
  }
}

function collectJoinedGroups(
  profileIds: readonly string[],
  joinsByProfile: Record<string, JoinEntry>,
): JoinedGroup[] {
  const groups = new Map<string, JoinedGroup>();
  for (const profileId of profileIds) {
    for (const campaign of activeJoinsOf(joinsByProfile[profileId])) {
      recordJoinedGroup(groups, profileId, campaign);
    }
  }
  return [...groups.values()].sort(
    (a, b) => b.campaignYear - a.campaignYear || a.unitCampaignId.localeCompare(b.unitCampaignId),
  );
}

function groupProfileArg(group: JoinedGroup): string | undefined {
  return group.profileIds.size === 1 ? [...group.profileIds][0] : undefined;
}

function toSignupsNavItem(group: JoinedGroup, single: boolean): ScoutSignupsNavItem | null {
  const path = scoutSignupsPath({ unitCampaignId: group.unitCampaignId, profileId: groupProfileArg(group) });
  if (!path) return null;
  return {
    key: group.unitCampaignId,
    label: single ? 'Show & Sell signups' : `${group.campaignName} signups`,
    path,
    testId: single ? 'nav-scout-signups' : `nav-scout-signups-${group.unitCampaignId}`,
  };
}

function toSignupsNavItems(groups: readonly JoinedGroup[]): ScoutSignupsNavItem[] {
  const single = groups.length === 1;
  return groups.flatMap((group) => {
    const item = toSignupsNavItem(group, single);
    return item ? [item] : [];
  });
}

// Agrees with activeJoinsOf: a failed joins read falls back to the
// unscoped report for this profile rather than a possibly stale scope.
function needsUnscopedReport(readable: boolean, entry: JoinEntry | undefined): boolean {
  return !readable || Boolean(entry?.error);
}

function singleProfileReportPath(
  profileId: string,
  readable: boolean,
  entry: JoinEntry | undefined,
  unitCampaignId: string | null,
  refreshing: boolean,
): string | null {
  if (needsUnscopedReport(readable, entry)) return scoutReportPath({ profileId });
  if (refreshing || !entry) return null;
  return scoutReportPath({ unitCampaignId, profileId });
}

function resolveScoutReportPath(
  reportProfileIds: readonly string[],
  readableProfileIds: readonly string[],
  joinsByProfile: Record<string, JoinEntry>,
  groups: readonly JoinedGroup[],
  identityComplete: boolean,
  refreshing: boolean,
): string | null {
  if (reportProfileIds.length === 0) return null;
  if (reportProfileIds.length > 1 || !identityComplete) return scoutReportPath();
  const singleProfileId = reportProfileIds[0];
  const unitCampaignId = groups.length > 0 ? groups[0].unitCampaignId : null;
  return singleProfileReportPath(
    singleProfileId,
    readableProfileIds.includes(singleProfileId),
    joinsByProfile[singleProfileId],
    unitCampaignId,
    refreshing,
  );
}

// Best-effort partial navigation is intentional: when one identity source
// fails without cached data, rows from the other source still drive
// navigation (e.g. owned signups survive a shares failure), except the
// single-profile report fast path, which isIdentityComplete gates to the
// generic picker route. Cached rows are kept on revalidation errors.
function usableIdentityRows(
  own: readonly OwnProfileRow[],
  shares: { data?: GqlListMySharesSummaryQuery },
) {
  return {
    own,
    shared: sharedProfilesOf(shares.data),
  };
}

function isCompleteIdentity(
  profiles: { loading: boolean; error?: unknown; data?: unknown },
  shares: { loading: boolean; error?: unknown; data?: unknown },
  allProfiles: Pick<CompleteMyProfilesResult, 'loadingRest' | 'failedRest'>,
): boolean {
  return isIdentityComplete(profiles, shares) && !allProfiles.loadingRest && !allProfiles.failedRest;
}

function isReadyForJoins(
  identitySettled: boolean,
  allProfiles: Pick<CompleteMyProfilesResult, 'loadingRest' | 'hasCompletePages'>,
): boolean {
  return identitySettled && !(allProfiles.loadingRest && !allProfiles.hasCompletePages);
}

function retryProfileRestIfFailed(
  allProfiles: Pick<CompleteMyProfilesResult, 'loadingRest' | 'failedRest' | 'retry'>,
): void {
  if (!allProfiles.loadingRest && allProfiles.failedRest) {
    allProfiles.retry();
  }
}

function hasErroredJoinEntry(profileIds: readonly string[], joinsByProfile: Record<string, JoinEntry>): boolean {
  return profileIds.some((profileId) => Boolean(joinsByProfile[profileId]?.error));
}

function retryIfMissing(query: {
  loading?: boolean;
  error?: Error;
  data?: unknown;
  refetch?: () => Promise<unknown>;
}): void {
  if (!query.loading && query.error && !query.data && query.refetch) {
    void query.refetch().catch(() => {});
  }
}

export function useScoutNavigation(): ScoutNavigation {
  const client = useApolloClient();
  const { pathname } = useLocation();
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, {
    variables: { limit: 100 },
    fetchPolicy: 'cache-first',
  });
  const allProfiles = useCompleteMyProfiles(profiles.data);
  const shares = useQuery<GqlListMySharesSummaryQuery>(LIST_MY_SHARES_SUMMARY, {
    fetchPolicy: 'cache-first',
  });
  const identitySettled = isIdentitySettled(profiles, shares);
  const identityComplete = isCompleteIdentity(profiles, shares, allProfiles);
  const profilesReadyForJoins = isReadyForJoins(identitySettled, allProfiles);
  const { own, shared } = usableIdentityRows(allProfiles.profiles, shares);
  const profileIds = React.useMemo(
    () => (profilesReadyForJoins ? readableProfiles(own, shared).map((p) => p.profileId) : []),
    [profilesReadyForJoins, own, shared],
  );
  const profileIdsKey = JSON.stringify(profileIds);
  const reportProfileIds = React.useMemo(
    () => (profilesReadyForJoins ? allReportableProfileIds(own, shared) : []),
    [profilesReadyForJoins, own, shared],
  );
  const [loadedBatch, setLoadedBatch] = React.useState<{ key: string; joins: Record<string, JoinEntry> }>({
    key: '',
    joins: {},
  });
  const refreshVersion = useJoinsRefreshVersion(client, profileIdsKey);
  const [retryVersion, setRetryVersion] = React.useState(0);
  const batchKey = JSON.stringify([profileIds, refreshVersion, retryVersion]);
  React.useEffect(() => {
    const ids = JSON.parse(profileIdsKey) as string[];
    if (ids.length === 0) {
      setLoadedBatch((prev) => (Object.keys(prev.joins).length === 0 ? prev : { key: batchKey, joins: {} }));
      return undefined;
    }
    const controller = new AbortController();
    let active = true;
    void loadAllProfileJoins(client, ids, controller.signal)
      .then((nextJoins) => {
        if (active) setLoadedBatch({ key: batchKey, joins: nextJoins });
      })
      .catch(() => undefined);
    return () => {
      active = false;
      controller.abort();
    };
  }, [client, profileIdsKey, batchKey]);
  const refreshing = profileIds.length > 0 && loadedBatch.key !== batchKey;
  const joinsByProfile = loadedBatch.joins;
  const prevPathname = React.useRef(pathname);
  React.useEffect(() => {
    if (prevPathname.current === pathname) return;
    prevPathname.current = pathname;
    retryIfMissing(profiles);
    retryIfMissing(shares);
    retryProfileRestIfFailed(allProfiles);
    if (!refreshing && hasErroredJoinEntry(profileIds, joinsByProfile)) {
      setRetryVersion((value) => value + 1);
    }
  }, [pathname, profiles, shares, allProfiles, refreshing, profileIds, joinsByProfile]);
  const groups = React.useMemo(() => collectJoinedGroups(profileIds, joinsByProfile), [profileIds, joinsByProfile]);
  return {
    scoutSignupsItems: identitySettled ? toSignupsNavItems(groups) : [],
    scoutReportPath: identitySettled
      ? resolveScoutReportPath(reportProfileIds, profileIds, joinsByProfile, groups, identityComplete, refreshing)
      : null,
  };
}
