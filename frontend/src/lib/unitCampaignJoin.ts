/**
 * Pure helpers for the unit-campaign join workflow.
 *
 * The join workflow is shared by `/join` (JoinUnitCampaignPage) and the
 * Accept Invite page's Unit Campaign Invite mode (AcceptInvitePage), so every
 * decision rule lives here as a small pure function instead of inside either
 * page: profile joinability (owner or WRITE share), lookup-outcome mapping,
 * and the join-eligibility gates. The join itself is ONE action — the server
 * provisions or selects the profile's seller campaign deterministically
 * (`joinUnitCampaign` without a campaignId), so the client never picks,
 * creates, or manages a seller campaign; the server re-validates everything
 * (`require_profile_access` WRITE, active check, catalog match, membership
 * binding, idempotency replay) — these helpers only shape the UI around those
 * invariants, never bypass them.
 *
 * `buildJoinInviteUrl` mints the canonical invite URL encoded into the join QR
 * code shown to unit admins, so the QR, the visible code, and the copied link
 * all describe the same `/join/<code>` destination — a clean slash-based path
 * with no query string. Legacy `/join?code=...` links (printed QRs minted
 * before the clean-URL rollout) keep working: the join page redirects them
 * into the canonical path.
 */

// cspell:ignore joinability

import type { ApolloClient } from '@apollo/client';
import { isNotFoundError } from './api-utils';
import { LIST_MY_SHARES } from './graphql';
import { fetchAllMyProfiles, type MyProfile } from './myProfiles';
import type { GqlListMySharesQuery, GqlUnitCampaignJoinInfoQuery } from '../types/graphql-generated';

export type JoinInfo = NonNullable<GqlUnitCampaignJoinInfoQuery['unitCampaignJoinInfo']>;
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
export const INACTIVE_MESSAGE = 'This unit campaign is no longer active and cannot be joined.';
export const NO_PROFILES_MESSAGE = "You don't have any Scout profiles with write access yet.";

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

/** Joining needs an active campaign plus one selected profile. The server
 * provisions or selects the profile's seller campaign, so no campaign choice
 * is part of the client's gate. */
export const isSelectionReady = (info: JoinInfo | null, profileId: string): boolean =>
  hasActiveCampaign(info) && profileId !== '';

/** The join submit is gated on in-flight work and on a complete selection. */
export const isJoinDisabled = (joining: boolean, lookupLoading: boolean, selectionReady: boolean): boolean =>
  joining || lookupLoading || !selectionReady;

/** The lookup button waits for idle state and a non-empty code. */
export const isLookupDisabled = (lookupLoading: boolean, code: string): boolean => lookupLoading || isCodeEmpty(code);

/**
 * The full join-ready gate: an active campaign, a selected profile, and a
 * verified (looked-up) code. Mirrors what the server re-checks before
 * accepting the join.
 */
export const isJoinSelectionReady = (
  joinInfo: JoinInfo | null,
  selectedProfileId: string,
  verifiedCode: string,
): boolean => isSelectionReady(joinInfo, selectedProfileId) && verifiedCode !== '';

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

/** Success copy names the joined campaign when the server echoed it back. */
export const buildJoinSuccessMessage = (campaignName?: string | null): string =>
  campaignName ? `Successfully joined ${campaignName}!` : 'Successfully joined the unit campaign!';

// ---------------------------------------------------------------------------
// Canonical invite URL (QR payload)
// ---------------------------------------------------------------------------

/**
 * The canonical join invite URL for a join code: the site's own origin plus
 * the `/join/<code>` route with the code as a clean path segment — zero query
 * strings, so the URL stays canonical and scannable. The QR code encodes
 * exactly this URL, so scanning it lands on the join workflow with the code
 * already looked up. Trailing slashes on the origin are collapsed so the URL
 * never doubles.
 */
export const buildJoinInviteUrl = (origin: string, joinCode: string): string => {
  const trimmedOrigin = origin.trim().replace(/\/+$/, '');
  const trimmedCode = trimCode(joinCode);
  return `${trimmedOrigin}/join/${encodeURIComponent(trimmedCode)}`;
};
