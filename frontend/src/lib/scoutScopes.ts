import type { ApolloClient } from '@apollo/client';
import { drainTokenConnection } from './tokenConnection';
import { mapBounded } from './reportLoader';
import { LIST_CAMPAIGNS_BY_PROFILE, LIST_MY_PROFILES } from './graphql';
import type { ScoutAccess } from './scoutReport';
import type { GqlCampaign, GqlListMyProfilesQuery, GqlListMySharesQuery } from '../types/graphql-generated';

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
  const connection = firstPage?.listMyProfiles;
  if (connection === undefined) return [];
  return drainTokenConnection<OwnProfile>(
    {
      client,
      query: LIST_MY_PROFILES,
      rootField: 'listMyProfiles',
      rowsField: 'profiles',
      signal,
    },
    {
      limit: SCOUT_IDENTITY_PAGE_SIZE,
      initialPage: { rows: connection.profiles, nextToken: connection.nextToken ?? null },
    },
  );
}

export async function readProfileCampaigns(
  client: ApolloClient,
  profileId: string,
  signal?: AbortSignal,
): Promise<Pick<GqlCampaign, 'campaignId' | 'campaignName' | 'unitCampaignId'>[]> {
  const rows = await drainTokenConnection<Pick<GqlCampaign, 'campaignId' | 'campaignName' | 'unitCampaignId'>>(
    {
      client,
      query: LIST_CAMPAIGNS_BY_PROFILE,
      rootField: 'listCampaignsByProfile',
      rowsField: 'campaigns',
      variables: { profileId },
      signal,
    },
    { limit: SCOUT_IDENTITY_PAGE_SIZE, includeInitialNullToken: true },
  );
  return rows.map((campaign) => ({
    campaignId: campaign.campaignId,
    campaignName: campaign.campaignName,
    unitCampaignId: campaign.unitCampaignId ?? null,
  }));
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
