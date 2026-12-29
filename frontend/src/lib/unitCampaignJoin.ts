/**
 * Pure helpers for the unit-campaign join workflow.
 *
 * The join workflow is shared by `/join` (JoinUnitCampaignPage) and the
 * Accept Invite page's Unit Campaign Invite mode (AcceptInvitePage), so every
 * decision rule lives here as a small pure function instead of inside either
 * page: profile joinability (owner or WRITE share), catalog matching against
 * the unit campaign's catalog, lookup-outcome mapping, and the join-eligibility
 * gates. The server re-validates all of it (`require_profile_access` WRITE,
 * active check, catalog match, membership binding, idempotency replay) — these
 * helpers only shape the UI around those invariants, never bypass them.
 *
 * `buildJoinInviteUrl` mints the canonical invite URL encoded into the join QR
 * code shown to unit admins, so the QR, the visible code, and the copied link
 * all describe the same `/join?code=...` destination.
 */

// cspell:ignore joinability

import type { ApolloClient } from '@apollo/client';
import { isNotFoundError } from './api-utils';
import { LIST_CAMPAIGNS_BY_PROFILE, LIST_MY_SHARES } from './graphql';
import { ensureCatalogId } from './ids';
import { fetchAllMyProfiles, type MyProfile } from './myProfiles';
import type {
  GqlListCampaignsByProfileQuery,
  GqlListMySharesQuery,
  GqlUnitCampaignJoinInfoQuery,
} from '../types/graphql-generated';
import { CAMPAIGN_YEAR_MAX, CAMPAIGN_YEAR_MIN, isCampaignYearInRange } from '../constants/campaign';

export type JoinInfo = NonNullable<GqlUnitCampaignJoinInfoQuery['unitCampaignJoinInfo']>;
export type CampaignOption = GqlListCampaignsByProfileQuery['listCampaignsByProfile']['campaigns'][number];
export interface JoinableProfile {
  profileId: string;
  sellerName: string;
  isOwner?: boolean | null;
  permissions?: ReadonlyArray<string> | null;
}

export const NOT_FOUND_MESSAGE = "We couldn't find a unit campaign for that join code. Check the code and try again.";
export const LOOKUP_FALLBACK_MESSAGE = 'Failed to look up the join code. Please try again.';
export const JOIN_FALLBACK_MESSAGE = 'Failed to join the unit campaign. Please try again.';
export const PROFILES_FALLBACK_MESSAGE = 'Failed to load your Scout profiles.';
export const CAMPAIGNS_FALLBACK_MESSAGE = 'Failed to load campaigns for this profile.';
export const INACTIVE_MESSAGE = 'This unit campaign is no longer active and cannot be joined.';
export const NO_PROFILES_MESSAGE = "You don't have any Scout profiles with write access yet.";
export const NO_CAMPAIGNS_MESSAGE = 'This profile has no campaigns yet.';
export const CREATE_CAMPAIGN_REQUIRED_MESSAGE =
  'Create a campaign for this profile from the unit campaign catalog, then join with it.';
// Neutral copy shown while no profile is selected yet: claiming "this profile has
// no campaigns" before a profile exists is misleading (there is no profile).
export const SELECT_PROFILE_FIRST_MESSAGE = 'Select a Scout profile to see its campaigns.';

// ---------------------------------------------------------------------------
// Code and error helpers
// ---------------------------------------------------------------------------

/** Trims whitespace so a pasted code with stray spaces still resolves. */
export const trimCode = (code: string): string => code.trim();

/** A code is empty when nothing remains after trimming. */
export const isCodeEmpty = (code: string): boolean => trimCode(code) === '';

/** Extracts a display message from any thrown value, with a fallback. */
export const getErrorMessage = (err: unknown, fallback: string): string => {
  if (!(err instanceof Error)) {
    return fallback;
  }
  return err.message || fallback;
};

// ---------------------------------------------------------------------------
// Profile joinability
// ---------------------------------------------------------------------------

/**
 * A profile is joinable when the caller owns it or was shared WRITE access —
 * read-only shares cannot be linked to a unit campaign.
 */
export const canJoinWithProfile = (profile: JoinableProfile): boolean =>
  profile.isOwner === true || (profile.permissions ?? []).includes('WRITE');

/** Keeps only the profiles the caller may join a campaign with. */
export const accessibleProfiles = (profiles: JoinableProfile[]): JoinableProfile[] =>
  profiles.filter(canJoinWithProfile);

/** Merges owned profiles and shared profiles by profileId (owned wins on overlap). */
export const mergeProfiles = (
  owned: MyProfile[],
  shared: GqlListMySharesQuery['listMyShares'],
): JoinableProfile[] => {
  const byId = new Map<string, JoinableProfile>();
  for (const profile of owned) {
    byId.set(profile.profileId, profile);
  }
  for (const share of shared) {
    if (!byId.has(share.profileId)) {
      byId.set(share.profileId, { ...share, isOwner: false });
    }
  }
  return Array.from(byId.values());
};

/** Fetches owned profiles and shared profiles together, then returns joinable ones. */
export async function fetchAllJoinableProfiles(client: ApolloClient): Promise<JoinableProfile[]> {
  const [owned, sharesResult] = await Promise.all([
    fetchAllMyProfiles(client),
    client.query<GqlListMySharesQuery>({ query: LIST_MY_SHARES, fetchPolicy: 'network-only' }),
  ]);
  if (sharesResult.error) {
    throw sharesResult.error;
  }
  return accessibleProfiles(mergeProfiles(owned, sharesResult.data?.listMyShares ?? []));
}

// ---------------------------------------------------------------------------
// Lookup outcome
// ---------------------------------------------------------------------------

export interface LookupOutcome {
  info: JoinInfo | null;
  message: string;
}

/** Loads campaigns for a profile and throws on GraphQL error. */
export async function fetchCampaignsForProfile(client: ApolloClient, profileId: string): Promise<CampaignOption[]> {
  const { data, error } = await client.query<GqlListCampaignsByProfileQuery>({
    query: LIST_CAMPAIGNS_BY_PROFILE,
    variables: { profileId },
    fetchPolicy: 'network-only',
  });
  if (error) {
    throw error;
  }
  return extractCampaigns(data);
}

/**
 * Maps a lookup error onto a user-facing message, handling NOT_FOUND distinctly.
 */
const resolveLookupError = (error: unknown): string =>
  isNotFoundError(error) ? NOT_FOUND_MESSAGE : getErrorMessage(error, LOOKUP_FALLBACK_MESSAGE);

/**
 * Maps a finished lookup (data, error, or neither) onto what the page shows:
 * the campaign details, or a clear not-found/error message.
 */
export const resolveLookupOutcome = (
  data: GqlUnitCampaignJoinInfoQuery | undefined,
  error: unknown,
): LookupOutcome => {
  if (error) {
    return { info: null, message: resolveLookupError(error) };
  }
  const info = data?.unitCampaignJoinInfo ?? null;
  return info === null ? { info: null, message: NOT_FOUND_MESSAGE } : { info, message: '' };
};

// ---------------------------------------------------------------------------
// Join eligibility gates
// ---------------------------------------------------------------------------

/** The join button only makes sense against an active campaign. */
export const hasActiveCampaign = (info: JoinInfo | null): boolean => info !== null && info.isActive;

/** Joining needs an active campaign plus one selected profile and campaign. */
export const isSelectionReady = (info: JoinInfo | null, profileId: string, campaignId: string): boolean =>
  hasActiveCampaign(info) && profileId !== '' && campaignId !== '';

/** The join submit is gated on in-flight work and on a complete selection. */
export const isJoinDisabled = (joining: boolean, lookupLoading: boolean, selectionReady: boolean): boolean =>
  joining || lookupLoading || !selectionReady;

/** The lookup button waits for idle state and a non-empty code. */
export const isLookupDisabled = (lookupLoading: boolean, code: string): boolean => lookupLoading || isCodeEmpty(code);

// ---------------------------------------------------------------------------
// Descriptive copy
// ---------------------------------------------------------------------------

/** "Pack 124 · Springfield, IL" — the unit's type, number, city, and state. */
export const describeUnitLine = (info: JoinInfo): string => `${info.unitType} ${info.unitNumber} · ${info.city}, ${info.state}`;

/** Campaign name, year, and catalog (the catalog is optional on the server). */
export const describeCampaignLine = (info: JoinInfo): string => {
  const name = `${info.campaignName} (${info.campaignYear})`;
  return info.catalogName ? `${name} · ${info.catalogName}` : name;
};

/** Active-status line for the info panel. */
export const describeStatusLine = (info: JoinInfo): string => (info.isActive ? 'Status: Active' : 'Status: Inactive');

/** Profile option label, flagged with the caller's relationship to it. */
export const describeProfileOption = (profile: JoinableProfile): string =>
  `${profile.sellerName}${profile.isOwner === true ? ' (Owner)' : ' (Shared)'}`;

/** Campaign option label: name, year, and mismatch suffix when catalogs differ. */
export const describeCampaignOption = (campaign: CampaignOption, matchesCatalog = true): string => {
  const label = `${campaign.campaignName} (${campaign.campaignYear})`;
  return matchesCatalog ? label : `${label} (different catalog)`;
};

/** Success copy names the joined campaign when the server echoed it back. */
export const buildJoinSuccessMessage = (campaignName?: string | null): string =>
  campaignName ? `Successfully joined ${campaignName}!` : 'Successfully joined the unit campaign!';

// ---------------------------------------------------------------------------
// Catalog matching
// ---------------------------------------------------------------------------

/** Pulls the campaign list out of a listCampaignsByProfile response. */
export const extractCampaigns = (data: GqlListCampaignsByProfileQuery | null | undefined): CampaignOption[] =>
  data?.listCampaignsByProfile.campaigns ?? [];

/** Normalizes a catalog ID to canonical `CATALOG#...` form for comparison. */
export const normalizeCatalogId = (catalogId: string | null | undefined): string =>
  ensureCatalogId(catalogId?.trim()) ?? '';

/** True when a seller campaign matches the unit campaign's catalog (or none is set). */
export const isCampaignCatalogMatch = (campaign: CampaignOption, joinInfo: JoinInfo | null): boolean => {
  const targetCatalog = normalizeCatalogId(joinInfo?.catalogId);
  if (targetCatalog === '') {
    return true;
  }
  return normalizeCatalogId(campaign.catalogId) === targetCatalog;
};

/** True when the profile has campaigns, but none match the unit campaign's catalog. */
export const hasNoMatchingCampaigns = (campaigns: CampaignOption[], joinInfo: JoinInfo | null): boolean =>
  campaigns.length > 0 && campaigns.every((campaign) => !isCampaignCatalogMatch(campaign, joinInfo));

/** Informational alert copy when no campaign on the profile uses the required catalog. */
export const noMatchingCatalogMessage = (joinInfo: JoinInfo | null): string =>
  `No campaigns on this profile use the required catalog (${joinInfo?.catalogName ?? joinInfo?.catalogId ?? ''}).`;

/** True when the selected campaign exists and matches the unit campaign's catalog. */
export const selectedCampaignMatchesCatalog = (
  campaigns: CampaignOption[],
  selectedCampaignId: string,
  joinInfo: JoinInfo | null,
): boolean => {
  const selected = campaigns.find((campaign) => campaign.campaignId === selectedCampaignId);
  return selected !== undefined && isCampaignCatalogMatch(selected, joinInfo);
};

/**
 * The full join-ready gate: an active campaign, both selections set, a verified
 * (looked-up) code, and a selected campaign that matches the unit campaign's
 * catalog. Mirrors what the server re-checks before accepting the join.
 */
export const isJoinSelectionReady = (
  joinInfo: JoinInfo | null,
  selectedProfileId: string,
  selectedCampaignId: string,
  verifiedCode: string,
  campaigns: CampaignOption[],
): boolean =>
  isSelectionReady(joinInfo, selectedProfileId, selectedCampaignId) &&
  verifiedCode !== '' &&
  selectedCampaignMatchesCatalog(campaigns, selectedCampaignId, joinInfo);

// ---------------------------------------------------------------------------
// Create-seller-campaign dialog defaults (the no-compatible-campaign path)
// ---------------------------------------------------------------------------

/** True when the selected profile needs a campaign created before it can join. */
export const needsCampaignCreation = (campaigns: CampaignOption[], joinInfo: JoinInfo | null): boolean =>
  campaigns.length === 0 || hasNoMatchingCampaigns(campaigns, joinInfo);

/** Which create-campaign affordance the campaign section shows:
 * - `primary`: the contained prompt in the campaign section, shown only when
 *   creation is genuinely needed (the profile has no campaign, or none on the
 *   unit campaign's catalog);
 * - `secondary`: an outlined action below the campaign select, shown when a
 *   matching campaign already exists — it preserves the create-after-bound
 *   option, because such a campaign may already be bound to another unit
 *   campaign and refuse the join;
 * - `none`: no profile selected, or the unit campaign is inactive. */
export type CampaignCreationOffer = 'none' | 'primary' | 'secondary';

/** Picks the create-campaign affordance for the current selection. */
export const campaignCreationOffer = (
  profileSelected: boolean,
  campaigns: CampaignOption[],
  joinInfo: JoinInfo | null,
): CampaignCreationOffer => {
  if (!profileSelected || !hasActiveCampaign(joinInfo)) {
    return 'none';
  }
  return needsCampaignCreation(campaigns, joinInfo) ? 'primary' : 'secondary';
};

/**
 * Unions session-created campaigns into a freshly fetched campaign list. The
 * fetched rows are authoritative and win on overlap (they are fresher); a
 * created campaign the fetch has not projected yet — listCampaignsByProfile
 * can lag the write — is appended exactly once; nothing else is resurrected,
 * so a deliberate list change can never revive stale rows.
 */
export const mergeCreatedCampaigns = (
  campaigns: CampaignOption[],
  created: CampaignOption[],
): CampaignOption[] => {
  const missing = created.filter(
    (campaign) => !campaigns.some((existing) => existing.campaignId === campaign.campaignId),
  );
  return missing.length === 0 ? campaigns : [...campaigns, ...missing];
};

/** The new campaign defaults to the unit campaign's name; the user can rename it. */
export const defaultCreateCampaignName = (joinInfo: JoinInfo | null): string => joinInfo?.campaignName ?? '';

/** The new campaign defaults to the unit campaign's year when that year is valid. */
export const defaultCreateCampaignYear = (joinInfo: JoinInfo | null, fallbackYear: number): number => {
  const year = joinInfo?.campaignYear;
  return typeof year === 'number' && isCampaignYearInRange(year) ? year : fallbackYear;
};

/** Validates the create-campaign form; returns an error message or null. */
export const validateCreateCampaignForm = (campaignName: string, campaignYear: number): string | null => {
  if (!campaignName.trim()) {
    return 'Campaign name is required';
  }
  if (!isCampaignYearInRange(campaignYear)) {
    return `Campaign year must be between ${CAMPAIGN_YEAR_MIN} and ${CAMPAIGN_YEAR_MAX}`;
  }
  return null;
};

// ---------------------------------------------------------------------------
// Canonical invite URL (QR payload)
// ---------------------------------------------------------------------------

/**
 * The canonical join invite URL for a join code: the site's own origin plus
 * the `/join` route with the code pre-filled. The QR code encodes exactly this
 * URL, so scanning it lands on the join workflow with the code already looked
 * up. Trailing slashes on the origin are collapsed so the URL never doubles.
 */
export const buildJoinInviteUrl = (origin: string, joinCode: string): string => {
  const trimmedOrigin = origin.trim().replace(/\/+$/, '');
  const trimmedCode = trimCode(joinCode);
  return `${trimmedOrigin}/join?code=${encodeURIComponent(trimmedCode)}`;
};
