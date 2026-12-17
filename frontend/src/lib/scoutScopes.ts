/**
 * The scopes a Scout report can be assembled from (checklist §7.4.2).
 *
 * A Scout report counts one Scout inside the Scout Campaigns that Scout sells in, and
 * the screen cannot know either from the URL: an account may hold several own profiles
 * and several profiles shared to it, each selling in a different set of campaigns. So
 * discovery composes three reads — own profiles (to their last page), shared profiles,
 * and the campaigns of each profile — and hands the report screen the pairs it may ask
 * about.
 *
 * This lives apart from the screen because it is the part with the decisions in it: what
 * a failed identity read means, which of two answers about the same scope wins, and when
 * a campaign list has to be followed to its end rather than read once.
 */

import type { ApolloClient } from '@apollo/client';
import { LIST_CAMPAIGNS_BY_PROFILE, LIST_MY_PROFILES } from './graphql';
import type { ScoutAccess } from './scoutReport';
import type {
  GqlCampaign,
  GqlListCampaignsByProfileQuery,
  GqlListMyProfilesQuery,
  GqlListMySharesQuery,
} from '../types/graphql-generated';

/** How many rows one identity page answers; discovery follows the cursor past it. */
export const SCOUT_IDENTITY_PAGE_SIZE = 100;

/** One (Scout, Scout Campaign) pair this account may report on. */
export interface ScoutScope {
  campaignId: string;
  campaignName: string | null;
  profileId: string;
  scoutName: string;
  access: ScoutAccess;
}

/** One Scout profile as the identity reads answered it. */
export interface ScoutIdentity {
  profileId: string;
  scoutName: string;
  access: ScoutAccess;
  latestCampaignId: string | null;
}

/** One of the account's own Scout profiles, as the identity read answers it. */
export type OwnProfile = GqlListMyProfilesQuery['listMyProfiles']['profiles'][number];

/** The Scout profiles this account holds: its own first, then the profiles shared to it. */
export function scoutIdentities(ownProfiles: readonly OwnProfile[], shareData: ShareData | undefined): ScoutIdentity[] {
  const own = ownProfiles.map((profile) => ({
    profileId: profile.profileId,
    scoutName: profile.sellerName,
    access: profile.isOwner ? ('OWNER' as ScoutAccess) : shareAccess(profile.permissions),
    latestCampaignId: profile.latestCampaign?.campaignId ?? null,
  }));
  const shared = (shareData?.listMyShares ?? []).map((share) => ({
    profileId: share.profileId,
    scoutName: share.sellerName,
    access: shareAccess(share.permissions),
    latestCampaignId: share.latestCampaign?.campaignId ?? null,
  }));
  return [...own, ...shared];
}

function shareAccess(permissions: readonly string[] | null | undefined): ScoutAccess {
  return (permissions ?? []).includes('WRITE') ? 'WRITE' : 'READ';
}

/**
 * The account's own Scout profiles, past the first page.
 *
 * `listMyProfiles` answers a hundred at a time and hands back a cursor. The screen reads
 * the first page to know whether the account is a Scout at all; discovery follows the
 * cursor, because an account holding its 101st profile is not a Scout with 100.
 */
export async function readOwnProfiles(
  client: ApolloClient,
  firstPage: GqlListMyProfilesQuery | undefined,
): Promise<readonly OwnProfile[]> {
  const first = profilesPageOf(firstPage);
  const profiles = [...first.profiles];
  let cursor = first.nextToken;
  while (cursor !== null) {
    const answer: { data?: unknown } = await client.query({
      query: LIST_MY_PROFILES,
      variables: { limit: SCOUT_IDENTITY_PAGE_SIZE, nextToken: cursor },
      fetchPolicy: 'network-only',
    });
    const page = profilesPageOf(answer.data);
    profiles.push(...page.profiles);
    cursor = page.nextToken;
  }
  return profiles;
}

/** One page of own profiles, with no page read as an empty one. */
function profilesPageOf(data: unknown): { profiles: readonly OwnProfile[]; nextToken: string | null } {
  const connection = (data as GqlListMyProfilesQuery | undefined)?.listMyProfiles;
  if (connection === undefined) return { profiles: [], nextToken: null };
  return { profiles: connection.profiles, nextToken: connection.nextToken ?? null };
}

/** Every Scout Campaign one profile sells in, to the end of its pages. */
export async function readProfileCampaigns(
  client: ApolloClient,
  profileId: string,
): Promise<Pick<GqlCampaign, 'campaignId' | 'campaignName'>[]> {
  const campaigns: Pick<GqlCampaign, 'campaignId' | 'campaignName'>[] = [];
  let cursor: string | null = null;
  do {
    const answer: { data?: unknown } = await client.query({
      query: LIST_CAMPAIGNS_BY_PROFILE,
      variables: { profileId, limit: SCOUT_IDENTITY_PAGE_SIZE, nextToken: cursor },
      fetchPolicy: 'network-only',
    });
    const page = campaignsPageOf(answer.data);
    campaigns.push(...page.campaigns);
    cursor = page.nextToken;
  } while (cursor !== null);
  return campaigns;
}

/** One page of a profile's campaigns, with no page read as an empty one. */
function campaignsPageOf(data: unknown): {
  campaigns: Pick<GqlCampaign, 'campaignId' | 'campaignName'>[];
  nextToken: string | null;
} {
  const connection = (data as GqlListCampaignsByProfileQuery | undefined)?.listCampaignsByProfile;
  if (connection === undefined) return { campaigns: [], nextToken: null };
  return {
    campaigns: connection.campaigns.map((campaign) => ({
      campaignId: campaign.campaignId,
      campaignName: campaign.campaignName,
    })),
    nextToken: connection.nextToken ?? null,
  };
}

/** The campaigns one profile sells in; a profile with no campaign list falls back to its newest. */
export async function scopesForIdentity(client: ApolloClient, identity: ScoutIdentity): Promise<ScoutScope[]> {
  const campaigns = await readProfileCampaigns(client, identity.profileId);
  if (campaigns.length > 0) {
    return campaigns.map((campaign) => ({
      campaignId: campaign.campaignId,
      campaignName: campaign.campaignName,
      ...identity,
    }));
  }
  return identity.latestCampaignId === null
    ? []
    : [{ campaignId: identity.latestCampaignId, campaignName: null, ...identity }];
}

/** How much a scope lets its holder report; the same scope reached twice keeps the most. */
const ACCESS_RANK: Record<ScoutAccess, number> = { READ: 0, WRITE: 1, OWNER: 2, UNIT_ADMIN: 3 };

/**
 * One row per (Scout, campaign), keeping the stronger access of the two answers.
 *
 * The same campaign arrives from the own-profile read and the share read, and the share's
 * permissions are the weaker of the two when the account owns the profile. Last-write-wins
 * would report the weaker access, and the grant the assembler checks is what decides
 * whether a row the caller may have is refused.
 */
export function dedupeScopes(scopes: readonly ScoutScope[]): ScoutScope[] {
  const byIdentity = new Map<string, ScoutScope>();
  for (const scope of scopes) {
    const key = `${scope.profileId}:${scope.campaignId}`;
    const held = byIdentity.get(key);
    if (held === undefined || ACCESS_RANK[scope.access] > ACCESS_RANK[held.access]) byIdentity.set(key, scope);
  }
  return [...byIdentity.values()];
}

/**
 * Every (Scout, campaign) pair this account may report on.
 *
 * Three reads, in order: the account's own profiles to their last page, the profiles
 * shared to it, and the campaigns each of those profiles sells in. A pair the reads do
 * not answer is not reportable — which is what makes a revoked share disappear from the
 * scope list the next time the screen is opened, rather than lingering as a remembered
 * grant.
 */
export async function discoverScopes(
  client: ApolloClient,
  profileData: GqlListMyProfilesQuery | undefined,
  shareData: ShareData | undefined,
): Promise<ScoutScope[]> {
  const scopes: ScoutScope[] = [];
  const own = await readOwnProfiles(client, profileData);
  for (const identity of scoutIdentities(own, shareData)) {
    scopes.push(...(await scopesForIdentity(client, identity)));
  }
  return dedupeScopes(scopes);
}

/** The shared-profile read, as the screen hands it over. */
export type ShareData = Pick<GqlListMySharesQuery, 'listMyShares'>;
