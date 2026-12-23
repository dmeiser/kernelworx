import type { ApolloClient } from '@apollo/client';
import { abortContext, mapBounded, ReportLoadError } from './reportLoader';
import { LIST_CAMPAIGNS_BY_PROFILE, LIST_MY_PROFILES } from './graphql';
import type { ScoutAccess } from './scoutReport';
import type {
  GqlCampaign,
  GqlListCampaignsByProfileQuery,
  GqlListMyProfilesQuery,
  GqlListMySharesQuery,
} from '../types/graphql-generated';

export const SCOUT_IDENTITY_PAGE_SIZE = 100;

export interface ScoutScope {
  campaignId: string;
  campaignName: string | null;
  profileId: string;
  scoutName: string;
  access: ScoutAccess;
  unitCampaignId: string | null;
}

export interface ScoutIdentity {
  profileId: string;
  scoutName: string;
  access: ScoutAccess;
  latestCampaignId: string | null;
}

export type ShareData = Pick<GqlListMySharesQuery, 'listMyShares'>;

export type OwnProfile = GqlListMyProfilesQuery['listMyProfiles']['profiles'][number];

const ACCESS_RANK: Record<ScoutAccess, number> = { READ: 0, WRITE: 1, OWNER: 2, UNIT_ADMIN: 3 };

export function scoutIdentities(ownProfiles: readonly OwnProfile[], shareData: ShareData | undefined): ScoutIdentity[] {
  const byProfile = new Map<string, ScoutIdentity>();
  for (const identity of [...ownIdentities(ownProfiles), ...sharedIdentities(shareData)]) {
    const held = byProfile.get(identity.profileId);
    byProfile.set(identity.profileId, held === undefined ? identity : mergedIdentity(held, identity));
  }
  return [...byProfile.values()];
}

function mergedIdentity(held: ScoutIdentity, arrived: ScoutIdentity): ScoutIdentity {
  const stronger = ACCESS_RANK[arrived.access] > ACCESS_RANK[held.access] ? arrived : held;
  return {
    ...stronger,
    latestCampaignId: stronger.latestCampaignId ?? held.latestCampaignId ?? arrived.latestCampaignId,
  };
}

function ownIdentities(ownProfiles: readonly OwnProfile[]): ScoutIdentity[] {
  return ownProfiles.map((profile) => ({
    profileId: profile.profileId,
    scoutName: profile.sellerName,
    access: profile.isOwner ? ('OWNER' as ScoutAccess) : shareAccess(profile.permissions),
    latestCampaignId: profile.latestCampaign?.campaignId ?? null,
  }));
}

function sharedIdentities(shareData: ShareData | undefined): ScoutIdentity[] {
  return (shareData?.listMyShares ?? []).map((share) => ({
    profileId: share.profileId,
    scoutName: share.sellerName,
    access: shareAccess(share.permissions),
    latestCampaignId: share.latestCampaign?.campaignId ?? null,
  }));
}

function shareAccess(permissions: readonly string[] | null | undefined): ScoutAccess {
  return (permissions ?? []).includes('WRITE') ? 'WRITE' : 'READ';
}

export async function readOwnProfiles(
  client: ApolloClient,
  firstPage: GqlListMyProfilesQuery | undefined,
  signal?: AbortSignal,
): Promise<readonly OwnProfile[]> {
  return drainByToken(
    'Scout profile',
    profilesPageOf(firstPage),
    async (cursor) => {
      const answer = await client.query({
        query: LIST_MY_PROFILES,
        variables: { limit: SCOUT_IDENTITY_PAGE_SIZE, nextToken: cursor },
        fetchPolicy: 'no-cache',
        context: abortContext(signal),
      });
      if (answer.error) throw answer.error;
      return profilesPageOf(answer.data);
    },
    signal,
  );
}

function profilesPageOf(data: unknown): TokenPage<OwnProfile> | null {
  const connection = (data as GqlListMyProfilesQuery | undefined)?.listMyProfiles;
  if (connection === undefined) return null;
  return { rows: connection.profiles, nextToken: connection.nextToken ?? null };
}

export async function readProfileCampaigns(
  client: ApolloClient,
  profileId: string,
  signal?: AbortSignal,
): Promise<Pick<GqlCampaign, 'campaignId' | 'campaignName' | 'unitCampaignId'>[]> {
  const variables = { profileId, limit: SCOUT_IDENTITY_PAGE_SIZE, nextToken: null };
  return drainByToken(
    'Scout Campaign',
    firstFetchedPage('Scout Campaign', campaignsPageOf(await campaignPage(client, variables, signal))),
    async (cursor) => campaignsPageOf(await campaignPage(client, { ...variables, nextToken: cursor }, signal)),
    signal,
  );
}

async function campaignPage(
  client: ApolloClient,
  variables: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<unknown> {
  const { data, error } = await client.query({
    query: LIST_CAMPAIGNS_BY_PROFILE,
    variables,
    fetchPolicy: 'no-cache',
    context: abortContext(signal),
  });
  if (error) throw error;
  return data;
}

function firstFetchedPage<T>(label: string, page: TokenPage<T> | null): TokenPage<T> {
  if (page !== null) return page;
  throw new ReportLoadError(
    'malformed-page',
    `A ${label} read answered no connection, so the list cannot be proven complete.`,
    {
      pages: 0,
      rows: [],
      cursor: null,
    },
  );
}

function campaignsPageOf(
  data: unknown,
): TokenPage<Pick<GqlCampaign, 'campaignId' | 'campaignName' | 'unitCampaignId'>> | null {
  const connection = (data as GqlListCampaignsByProfileQuery | undefined)?.listCampaignsByProfile;
  if (connection === undefined) return null;
  return {
    rows: connection.campaigns.map((campaign) => ({
      campaignId: campaign.campaignId,
      campaignName: campaign.campaignName,
      unitCampaignId: campaign.unitCampaignId ?? null,
    })),
    nextToken: connection.nextToken ?? null,
  };
}

interface TokenPage<T> {
  rows: readonly T[];
  nextToken: string | null;
}

async function drainByToken<T>(
  label: string,
  first: TokenPage<T> | null,
  fetchPage: (cursor: string) => Promise<TokenPage<T> | null>,
  signal?: AbortSignal,
): Promise<T[]> {
  const rows = [...(first?.rows ?? [])];
  const seen = new Set<string>();
  let cursor = nextTokenOf(first);
  while (cursor !== null) cursor = await takeScopePage(label, rows, seen, cursor, fetchPage, signal);
  return rows;
}

function nextTokenOf<T>(first: TokenPage<T> | null): string | null {
  return first?.nextToken ?? null;
}

async function takeScopePage<T>(
  label: string,
  rows: T[],
  seen: Set<string>,
  cursor: string,
  fetchPage: (cursor: string) => Promise<TokenPage<T> | null>,
  signal?: AbortSignal,
): Promise<string | null> {
  if (signal?.aborted)
    throw new ReportLoadError('aborted', `The ${label} scope read was cancelled.`, { pages: seen.size, rows, cursor });
  if (seen.has(cursor)) {
    throw new ReportLoadError(
      'stalled-cursor',
      `A ${label} read answered the same page cursor twice, so it would never reach the end of the list.`,
      {
        pages: seen.size,
        rows,
        cursor,
      },
    );
  }
  seen.add(cursor);
  const page = await fetchPage(cursor);
  if (page === null) {
    throw new ReportLoadError(
      'malformed-page',
      `A ${label} scope page answered no connection, so the list cannot be proven complete.`,
      {
        pages: seen.size,
        rows,
        cursor,
      },
    );
  }
  rows.push(...page.rows);
  return page.nextToken;
}

export async function scopesForIdentity(
  client: ApolloClient,
  identity: ScoutIdentity,
  signal?: AbortSignal,
): Promise<ScoutScope[]> {
  const campaigns = await readProfileCampaigns(client, identity.profileId, signal);
  if (campaigns.length > 0) {
    return campaigns.map((campaign) => ({
      campaignId: campaign.campaignId,
      campaignName: campaign.campaignName,
      unitCampaignId: campaign.unitCampaignId ?? null,
      ...identity,
    }));
  }
  return identity.latestCampaignId === null
    ? []
    : [{ campaignId: identity.latestCampaignId, campaignName: null, unitCampaignId: null, ...identity }];
}

export function dedupeScopes(scopes: readonly ScoutScope[]): ScoutScope[] {
  const byIdentity = new Map<string, ScoutScope>();
  for (const scope of scopes) {
    const key = `${scope.profileId}:${scope.campaignId}`;
    const held = byIdentity.get(key);
    if (held === undefined || ACCESS_RANK[scope.access] > ACCESS_RANK[held.access]) byIdentity.set(key, scope);
  }
  return [...byIdentity.values()];
}

export async function discoverScopes(
  client: ApolloClient,
  profileData: GqlListMyProfilesQuery | undefined,
  shareData: ShareData | undefined,
  signal?: AbortSignal,
): Promise<ScoutScope[]> {
  const own = await readOwnProfiles(client, profileData, signal);
  const identities = scoutIdentities(own, shareData);
  const perIdentity = await mapBounded(identities, (identity) => scopesForIdentity(client, identity, signal), {
    signal,
  });
  return dedupeScopes(perIdentity);
}
