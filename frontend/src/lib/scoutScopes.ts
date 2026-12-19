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
import { abortContext, mapBounded, ReportLoadError } from './reportLoader';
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
  /** The Unit Campaign this Scout Campaign is joined to, independent of any sale or credit. */
  unitCampaignId: string | null;
}

/** One Scout profile as the identity reads answered it. */
export interface ScoutIdentity {
  profileId: string;
  scoutName: string;
  access: ScoutAccess;
  latestCampaignId: string | null;
}

/** What the shared-profile read answered (the screen holds it; discovery reads no more). */
export type ShareData = Pick<GqlListMySharesQuery, 'listMyShares'>;

/** One of the account's own Scout profiles, as the identity read answers it. */
export type OwnProfile = GqlListMyProfilesQuery['listMyProfiles']['profiles'][number];

/** How much a scope lets its holder report; the same scope reached twice keeps the most. */
const ACCESS_RANK: Record<ScoutAccess, number> = { READ: 0, WRITE: 1, OWNER: 2, UNIT_ADMIN: 3 };

/**
 * The Scout profiles this account holds: its own, then the profiles shared to it, with
 * one entry per profile.
 *
 * A profile can arrive from both reads — the account owns it and also holds a share of
 * it — and two entries mean the profile's campaign list is read twice over, doubling the
 * paginated requests for it. So the identity is merged here, before any read is opened,
 * keeping the stronger access (the owner grant outranks a share of the same profile) and
 * the newest campaign either answer named.
 */
export function scoutIdentities(ownProfiles: readonly OwnProfile[], shareData: ShareData | undefined): ScoutIdentity[] {
  const byProfile = new Map<string, ScoutIdentity>();
  for (const identity of [...ownIdentities(ownProfiles), ...sharedIdentities(shareData)]) {
    const held = byProfile.get(identity.profileId);
    byProfile.set(identity.profileId, held === undefined ? identity : mergedIdentity(held, identity));
  }
  return [...byProfile.values()];
}

/**
 * One profile as both reads answered it.
 *
 * The grant is taken from whichever answer carries the stronger one, and the newest
 * campaign from whichever named it. Replacing the whole entry on the stronger grant would
 * drop the other answer's campaign, and a profile whose campaign list comes back empty
 * falls back to exactly that campaign — so dropping it silently removes a scope the
 * account can report on.
 */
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
  signal?: AbortSignal,
): Promise<readonly OwnProfile[]> {
  return drainByToken(
    'Scout profile',
    profilesPageOf(firstPage),
    async (cursor) =>
      profilesPageOf(
        (
          await client.query({
            query: LIST_MY_PROFILES,
            variables: { limit: SCOUT_IDENTITY_PAGE_SIZE, nextToken: cursor },
            fetchPolicy: 'no-cache',
            // `fetchOptions` is read off the operation's `context`; spread at the top
            // level of these options it is a property Apollo never looks at, and the
            // request runs to completion after the reader has left the screen.
            context: abortContext(signal),
          })
        ).data,
      ),
    signal,
  );
}

/** One page of own profiles; `null` when the answer carried no connection at all. */
function profilesPageOf(data: unknown): TokenPage<OwnProfile> | null {
  const connection = (data as GqlListMyProfilesQuery | undefined)?.listMyProfiles;
  if (connection === undefined) return null;
  return { rows: connection.profiles, nextToken: connection.nextToken ?? null };
}

/** Every Scout Campaign one profile sells in, to the end of its pages. */
export async function readProfileCampaigns(
  client: ApolloClient,
  profileId: string,
  signal?: AbortSignal,
): Promise<Pick<GqlCampaign, 'campaignId' | 'campaignName' | 'unitCampaignId'>[]> {
  // `nextToken: null` is the first page: the schema takes a nullable cursor, and asking
  // for page one the same way every continuation is asked keeps one call shape here.
  const variables = { profileId, limit: SCOUT_IDENTITY_PAGE_SIZE, nextToken: null };
  return drainByToken(
    'Scout Campaign',
    firstFetchedPage('Scout Campaign', campaignsPageOf(await campaignPage(client, variables, signal))),
    async (cursor) => campaignsPageOf(await campaignPage(client, { ...variables, nextToken: cursor }, signal)),
    signal,
  );
}

/** One page of a profile's campaign list, asked by cursor when one is given. */
async function campaignPage(
  client: ApolloClient,
  variables: Record<string, unknown>,
  signal?: AbortSignal,
): Promise<unknown> {
  const { data } = await client.query({
    query: LIST_CAMPAIGNS_BY_PROFILE,
    variables,
    fetchPolicy: 'no-cache',
    context: abortContext(signal),
  });
  return data;
}

/**
 * The first page of a read this module opened itself.
 *
 * Silence from a page the caller already holds is a question not asked yet; silence from
 * a page this code just fetched is a connection that did not answer. Accepting it as "this
 * profile sells in nothing" narrows the scope list to the profile's newest campaign and
 * builds a report that quietly omits every campaign after that page.
 */
function firstFetchedPage<T>(label: string, page: TokenPage<T> | null): TokenPage<T> {
  if (page !== null) return page;
  throw new ReportLoadError('malformed-page', `A ${label} read answered no connection, so the list cannot be proven complete.`, {
    pages: 0,
    rows: [],
    cursor: null,
  });
}

/** One page of a profile's campaigns; `null` when the answer carried no connection. */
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

/** One page of a `nextToken` connection. */
interface TokenPage<T> {
  rows: readonly T[];
  nextToken: string | null;
}

/**
 * Follow a `nextToken` connection to its end, and refuse the two ways it can lie.
 *
 * The first page's rows are already in hand, so the walk starts at its cursor. A page
 * that hands back a cursor already read is a server stuck on the same page: without the
 * guard the walk issues the same request forever while the screen sits on a spinner. A
 * continuation that answers no connection at all is not the end of the list — ending
 * there would hand back a scope list that is short by every campaign after that page,
 * and the report would read as if it had asked everywhere. Both are named failures, in
 * the same vocabulary the report walk already uses.
 */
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

/** Where the walk starts: the cursor the first page handed back, if any. */
function nextTokenOf<T>(first: TokenPage<T> | null): string | null {
  return first?.nextToken ?? null;
}

/** One page of the walk, and the cursor to ask for next. */
async function takeScopePage<T>(
  label: string,
  rows: T[],
  seen: Set<string>,
  cursor: string,
  fetchPage: (cursor: string) => Promise<TokenPage<T> | null>,
  signal?: AbortSignal,
): Promise<string | null> {
  if (signal?.aborted) throw new ReportLoadError('aborted', `The ${label} scope read was cancelled.`, { pages: seen.size, rows, cursor });
  if (seen.has(cursor)) {
    throw new ReportLoadError('stalled-cursor', `A ${label} read answered the same page cursor twice, so it would never reach the end of the list.`, {
      pages: seen.size,
      rows,
      cursor,
    });
  }
  seen.add(cursor);
  const page = await fetchPage(cursor);
  if (page === null) {
    throw new ReportLoadError('malformed-page', `A ${label} scope page answered no connection, so the list cannot be proven complete.`, {
      pages: seen.size,
      rows,
      cursor,
    });
  }
  rows.push(...page.rows);
  return page.nextToken;
}

/** The campaigns one profile sells in; a profile with no campaign list falls back to its newest. */
export async function scopesForIdentity(client: ApolloClient, identity: ScoutIdentity, signal?: AbortSignal): Promise<ScoutScope[]> {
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
  signal?: AbortSignal,
): Promise<ScoutScope[]> {
  const own = await readOwnProfiles(client, profileData, signal);
  // Each profile's campaign list is its own paginated read, and an account holding
  // several of them should not wait through each in turn; the fan-out is bounded, and
  // the results stay in identity order so the scope list is the same list every time.
  const identities = scoutIdentities(own, shareData);
  const perIdentity = await mapBounded(identities, (identity) => scopesForIdentity(client, identity, signal), { signal });
  return dedupeScopes(perIdentity);
}

/** The shared-profile read, as the screen hands it over. */
