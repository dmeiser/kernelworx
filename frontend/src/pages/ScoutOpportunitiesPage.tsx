/**
 * ScoutOpportunitiesPage - the multi-kid parent Show & Sells hub.
 *
 * Mounted at BOTH `/show-sells` (list view) and `/show-sells/:showAndSellId`
 * (drill-in detail view). It aggregates Show & Sell events across every
 * profile the caller can access — owned profiles (fetchAllMyProfiles) plus
 * READ/WRITE shared profiles (LIST_MY_SHARES) — and every seller campaign on
 * those profiles, deduplicating events by showAndSellId and ordering them
 * chronologically. Each aggregated event carries its eligible scouts (sorted
 * by seller name) with their own signups, so the detail view can render one
 * signup/cancel/.ics row per kid per slot.
 *
 * The list view renders compact event summary cards (available-slot summary
 * chip + per-kid signup chips) that drill into the detail view; the detail
 * view renders every slot with per-kid actions. Sign-ups and cancellations
 * only open inside the backend's self-service window — a SCHEDULED or ACTIVE
 * event whose slot has not started yet — and every mutation carries an
 * idempotency key and refreshes the aggregated list. A direct detail link
 * always fetches with includePast: true so an ended event never 404s,
 * while drilling in from the list refetches nothing when the event is already
 * in the loaded snapshot. Every query failure (GraphQL or transport) surfaces
 * as a retryable error alert — never as the empty state; the only tolerated
 * failure is a revoked/vanished share on a NON-owned profile, which blanks
 * just that profile.
 *
 * The landscape booth sales sheet (PDF) downloads from three surfaces: a
 * compact button on every list card, a prominent button in the detail
 * header, and the /show-sells/:showAndSellId/booth-sheet deep-link view —
 * the clean-slash route the calendar invite's URL points at, which mounts
 * this same page (pathless layout route), renders a highlighted banner card,
 * and auto-downloads once on arrival. Every .ics invite carries the same
 * deep link. The QR sign embeds offline-safe data URLs resolved per active
 * QR payment method through the participant-scoped pre-signed URL query; a
 * dead QR degrades the sheet instead of blocking it.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams, useNavigate, useMatch } from 'react-router-dom';
import { useApolloClient, useMutation } from '@apollo/client/react';
import type { ApolloClient, ErrorLike } from '@apollo/client';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  FormControlLabel,
  Paper,
  Stack,
  Switch,
  Typography,
} from '@mui/material';
import { PictureAsPdf } from '@mui/icons-material';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { PageHeader } from '../components/PageHeader';
import { NavBreadcrumbs } from '../components/NavBreadcrumbs';
import { isForbiddenError, isNotFoundError } from '../lib/api-utils';
import { LIST_CAMPAIGNS_BY_PROFILE, LIST_MY_SHARES } from '../lib/graphql';
import { fetchAllMyProfiles, type MyProfile } from '../lib/myProfiles';
import { STATUS_LABELS } from '../lib/showAndSellStatus';
import {
  SCOUT_CAMPAIGN_OPPORTUNITIES,
  SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
  CANCEL_SHOW_AND_SELL_SIGNUP,
} from '../lib/showAndSellGraphql';
import { createIdempotencyKey } from '../lib/idempotency';
import { formatWindowInTimezone } from '../lib/zoneTime';
import { buildBoothSheetUrl, downloadSignupIcs } from '../lib/buildSignupIcs';
import type { SignupIcsInput } from '../lib/buildSignupIcs';
import { downloadBoothSheetPdf } from '../lib/boothSheetPdf';
import { resolvePaymentQrDataUrls } from '../lib/printSheets';
import type { PaymentQrMethod } from '../lib/printSheets';
import { PARTICIPANT_PAYMENT_METHOD_QR_DOWNLOAD_URL } from '../lib/unitGraphql';
import type {
  GqlListCampaignsByProfileQuery,
  GqlListMySharesQuery,
  GqlParticipantPaymentMethodQrDownloadUrlQuery,
  GqlParticipantSignup,
  GqlShowAndSellOpportunity,
  GqlShowAndSellSlot,
  GqlShowAndSellStatus,
  GqlUnitPaymentMethodSummary,
} from '../types';

const SHOW_SELLS_PATH = '/show-sells';
const NO_OPPORTUNITIES_MESSAGE = 'No Show & Sell opportunities available right now.';
const NO_OPPORTUNITIES_HINT =
  'Show & Sell events appear here once you join a unit campaign and your unit schedules one.';
const NOT_FOUND_MESSAGE =
  'We could not find that Show & Sell event. It may have been removed, or it may belong to a campaign you no longer have access to.';
const NO_SLOTS_MESSAGE = 'No slots configured yet.';
/** The calendar-invite deep-link route pattern: the .ics URL points straight at it. */
const BOOTH_SHEET_ROUTE = '/show-sells/:showAndSellId/booth-sheet';
const BOOTH_SHEET_BANNER_HEADING = 'Booth Sales Sheet (Landscape PDF)';
const BOOTH_SHEET_BANNER_COPY =
  'Print or save this landscape sheet before your shift — includes the sales ledger with payment checkboxes, inventory tally sheet, and payment QR sign.';
const BOOTH_PDF_ERROR_FALLBACK = 'Failed to generate the booth PDF.';

// --- Pure helpers ---

/** A profile the caller may view Show & Sell events for (owned or READ/WRITE shared). */
interface AccessibleProfile {
  profileId: string;
  sellerName: string;
  isOwner?: boolean | null;
  permissions?: ReadonlyArray<string> | null;
}

/** One scout eligible for an aggregated event, with the caller's signups for it. */
interface EligibleScout {
  profileId: string;
  sellerName: string;
  campaignId: string;
  canWrite: boolean;
  mySignups: GqlParticipantSignup[];
}

/** One Show & Sell event deduplicated across profiles/campaigns, with its eligible scouts. */
interface AggregatedOpportunity {
  opportunity: GqlShowAndSellOpportunity;
  eligibleScouts: EligibleScout[];
}

/** One (opportunity, scout-profile, campaign) discovery record before deduplication. */
interface OpportunityRecord {
  opportunity: GqlShowAndSellOpportunity;
  profileId: string;
  sellerName: string;
  campaignId: string;
  canWrite: boolean;
}

/** The caller's own ACTIVE signup for one slot, if any. */
function findActiveSignup(signups: GqlParticipantSignup[], slotId: string): GqlParticipantSignup | undefined {
  return signups.find((signup) => signup.slotId === slotId && signup.status === 'ACTIVE');
}

function isSlotFull(slot: GqlShowAndSellSlot): boolean {
  return slot.activeCount >= slot.capacity;
}

/** The effective statuses that admit a scout's own signup/cancel writes. */
function isSelfServiceStatus(status: GqlShowAndSellStatus): boolean {
  return status === 'SCHEDULED' || status === 'ACTIVE';
}

/** True when the slot's start is still ahead of the given epoch millis. */
function isSlotUpcoming(slot: GqlShowAndSellSlot, nowMs: number): boolean {
  return new Date(slot.startAt).getTime() > nowMs;
}

/** The current epoch millis for the render-time self-service gate. */
function gateNowMs(): number {
  return Date.now();
}

/**
 * The backend's self-service window: the event is SCHEDULED or ACTIVE and
 * the slot has not started yet. Sign-up and cancel share this one predicate,
 * mirroring the handler's single gate, so a scout who could sign up can
 * always cancel while the slot is still ahead.
 */
function canSelfServe(opportunity: GqlShowAndSellOpportunity, slot: GqlShowAndSellSlot, nowMs: number): boolean {
  return isSelfServiceStatus(opportunity.effectiveStatus) && isSlotUpcoming(slot, nowMs);
}

/** Sign-ups open for an upcoming slot with room left, and never mid-mutation. */
function canSignUp(
  opportunity: GqlShowAndSellOpportunity,
  slot: GqlShowAndSellSlot,
  busy: boolean,
  nowMs: number,
): boolean {
  return canSelfServe(opportunity, slot, nowMs) && !isSlotFull(slot) && !busy;
}

/** A profile is writable when the caller owns it or holds WRITE on a share of it. */
function profileCanWrite(profile: AccessibleProfile): boolean {
  return profile.isOwner === true || (profile.permissions ?? []).includes('WRITE');
}

/** A shared profile as returned by LIST_MY_SHARES. */
type ShareProfile = GqlListMySharesQuery['listMyShares'][number];

/** A shared profile is accessible when it grants READ or WRITE. */
function isReadableShare(share: ShareProfile): boolean {
  const perms = share.permissions ?? [];
  return perms.includes('READ') || perms.includes('WRITE');
}

/** Merges owned profiles and READ/WRITE shared profiles by profileId (owned wins on overlap). */
function mergeAccessibleProfiles(owned: MyProfile[], shared: ShareProfile[]): AccessibleProfile[] {
  const byId = new Map<string, AccessibleProfile>();
  for (const profile of owned) {
    byId.set(profile.profileId, profile);
  }
  for (const share of shared.filter(isReadableShare)) {
    if (!byId.has(share.profileId)) {
      byId.set(share.profileId, { ...share, isOwner: false });
    }
  }
  return Array.from(byId.values());
}

/** Inactive campaigns add noise to the list; includePast widens the window to every campaign. */
function isVisibleCampaign(campaign: { isActive: boolean }, includePast: boolean): boolean {
  return includePast || campaign.isActive !== false;
}

function pluralizeSlotCount(count: number): string {
  return `${count} ${count === 1 ? 'slot' : 'slots'}`;
}

/** Open upcoming slots with room left — the count the list view's summary chip reports. */
function openSlotCount(opportunity: GqlShowAndSellOpportunity, nowMs: number): number {
  return opportunity.slots.filter((slot) => canSelfServe(opportunity, slot, nowMs) && !isSlotFull(slot)).length;
}

interface SlotSummaryChip {
  label: string;
  color: 'default' | 'success' | 'warning';
  variant: 'filled' | 'outlined';
}

/** The list view's scannable available-slots summary for one event. */
function slotSummaryChip(opportunity: GqlShowAndSellOpportunity, nowMs: number): SlotSummaryChip {
  if (opportunity.slots.length === 0) {
    return { label: 'No slots yet', color: 'default', variant: 'filled' };
  }
  const open = openSlotCount(opportunity, nowMs);
  if (open > 0) {
    return { label: `${pluralizeSlotCount(open)} open`, color: 'success', variant: 'outlined' };
  }
  if (isSelfServiceStatus(opportunity.effectiveStatus)) {
    return { label: 'Full', color: 'warning', variant: 'filled' };
  }
  return { label: pluralizeSlotCount(opportunity.slots.length), color: 'default', variant: 'filled' };
}

/** "Alex: 2 slots" for a scout with ACTIVE signups on the event; null when none. */
function kidSignupChipLabel(scout: EligibleScout): string | null {
  const activeCount = scout.mySignups.filter((signup) => signup.status === 'ACTIVE').length;
  return activeCount > 0 ? `${scout.sellerName}: ${pluralizeSlotCount(activeCount)}` : null;
}

/** Groups discovery records by event id, preserving first-seen order within each group. */
function groupRecordsByEvent(records: OpportunityRecord[]): OpportunityRecord[][] {
  const groups = new Map<string, OpportunityRecord[]>();
  for (const record of records) {
    const key = record.opportunity.showAndSellId;
    const existing = groups.get(key);
    if (existing) {
      existing.push(record);
    } else {
      groups.set(key, [record]);
    }
  }
  return Array.from(groups.values());
}

/**
 * The caller's signups for one event, scoped to one scout profile. Each
 * discovery record carries the backend's profile-scoped `mySignups` (the
 * handler filters signups by the queried campaign's profile), so a scout's
 * signups must come from their OWN record's copy of the event — never from
 * another profile's copy, which would not contain them.
 */
function scoutSignups(opportunity: GqlShowAndSellOpportunity, profileId: string): GqlParticipantSignup[] {
  return opportunity.mySignups.filter((signup) => signup.profileId === profileId);
}

function buildScout(record: OpportunityRecord): EligibleScout {
  return {
    profileId: record.profileId,
    sellerName: record.sellerName,
    campaignId: record.campaignId,
    canWrite: record.canWrite,
    mySignups: scoutSignups(record.opportunity, record.profileId),
  };
}

/** One scout row per profile (first discovery wins), sorted by seller name. */
function buildEligibleScouts(records: OpportunityRecord[]): EligibleScout[] {
  const byProfile = new Map<string, EligibleScout>();
  for (const record of records) {
    if (!byProfile.has(record.profileId)) {
      byProfile.set(record.profileId, buildScout(record));
    }
  }
  return Array.from(byProfile.values()).sort((a, b) => a.sellerName.localeCompare(b.sellerName));
}

/** Deduplicates events by showAndSellId and sorts them chronologically by startAt. */
function aggregateOpportunities(records: OpportunityRecord[]): AggregatedOpportunity[] {
  const aggregated: AggregatedOpportunity[] = [];
  for (const eventRecords of groupRecordsByEvent(records)) {
    // Event metadata (slots, window, unit, status) is identical across every
    // copy of the same event; only the profile-scoped mySignups differ.
    aggregated.push({
      opportunity: eventRecords[0].opportunity,
      eligibleScouts: buildEligibleScouts(eventRecords),
    });
  }
  return aggregated.sort(
    (a, b) => new Date(a.opportunity.startAt).getTime() - new Date(b.opportunity.startAt).getTime(),
  );
}

/** The detail view's subtitle: window, unit + timezone, and the optional address. */
function detailSubtitle(opportunity: GqlShowAndSellOpportunity): string {
  const parts = [
    formatWindowInTimezone(opportunity.startAt, opportunity.endAt, opportunity.unitTimezone),
    `${opportunity.unitDisplayName} · ${opportunity.unitTimezone}`,
  ];
  if (opportunity.address) {
    parts.push(opportunity.address);
  }
  return parts.join(' · ');
}

/** The drill-in path for one event, with the id URL-encoded. */
function showSellDetailPath(showAndSellId: string): string {
  return `${SHOW_SELLS_PATH}/${encodeURIComponent(showAndSellId)}`;
}

/**
 * Assemble the .ics payload for one signed-up slot. The booth-sheet deep
 * link rides in both the URL: and the DESCRIPTION lines, so the invite taps
 * straight into the event's landscape PDF page.
 */
function buildIcsInput(
  opportunity: GqlShowAndSellOpportunity,
  slot: GqlShowAndSellSlot,
  signup: GqlParticipantSignup,
): SignupIcsInput {
  return {
    showAndSellId: opportunity.showAndSellId,
    slotId: slot.slotId,
    profileId: signup.profileId,
    locationName: opportunity.locationName,
    address: opportunity.address,
    unitDisplayName: opportunity.unitDisplayName,
    campaignName: opportunity.campaignName,
    unitTimezone: opportunity.unitTimezone,
    slotLabel: slot.label,
    startAt: slot.startAt,
    endAt: slot.endAt,
    boothSheetUrl: buildBoothSheetUrl(window.location.origin, opportunity.showAndSellId),
  };
}

// --- Data fetching ---

/** Fetches owned profiles (paginated) and READ/WRITE shared profiles, deduplicated by profileId. */
async function fetchAccessibleProfiles(client: ApolloClient): Promise<AccessibleProfile[]> {
  const [owned, sharesResult] = await Promise.all([
    fetchAllMyProfiles(client),
    client.query<GqlListMySharesQuery>({
      query: LIST_MY_SHARES,
      fetchPolicy: 'network-only',
      errorPolicy: 'all',
    }),
  ]);
  if (sharesResult.error) {
    throw sharesResult.error;
  }
  return mergeAccessibleProfiles(owned, sharesResult.data?.listMyShares ?? []);
}

async function fetchCampaignPage(client: ApolloClient, profileId: string, nextToken: string | undefined) {
  const result = await client.query<GqlListCampaignsByProfileQuery>({
    query: LIST_CAMPAIGNS_BY_PROFILE,
    variables: { profileId, nextToken },
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  // Under errorPolicy 'all', Apollo Client v4 RESOLVES a failed query as
  // { data: undefined, error } instead of throwing — ignoring result.error
  // would silently degrade the page to its empty state.
  if (result.error) {
    throw result.error;
  }
  return result.data?.listCampaignsByProfile ?? { campaigns: [], nextToken: null };
}

/** Walks the profile's campaign pages, keeping active campaigns unless includePast widens the set. */
async function fetchProfileCampaignIds(
  client: ApolloClient,
  profileId: string,
  includePast: boolean,
): Promise<string[]> {
  const campaignIds: string[] = [];
  let nextToken: string | undefined;
  do {
    const page = await fetchCampaignPage(client, profileId, nextToken);
    const visible = page.campaigns.filter((campaign) => isVisibleCampaign(campaign, includePast));
    campaignIds.push(...visible.map((campaign) => campaign.campaignId));
    nextToken = page.nextToken ?? undefined;
  } while (nextToken);
  return campaignIds;
}

/**
 * One campaign's opportunities. As in fetchCampaignPage, result.error is
 * checked and rethrown: under errorPolicy 'all' a failed query resolves with
 * the error attached instead of throwing, and swallowing it would render a
 * failed campaign as an empty one.
 */
async function fetchCampaignOpportunities(
  client: ApolloClient,
  campaignId: string,
  includePast: boolean,
): Promise<GqlShowAndSellOpportunity[]> {
  const result = await client.query<{ scoutCampaignOpportunities: GqlShowAndSellOpportunity[] }>({
    query: SCOUT_CAMPAIGN_OPPORTUNITIES,
    variables: { campaignId, includePast },
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  if (result.error) {
    throw result.error;
  }
  return result.data?.scoutCampaignOpportunities ?? [];
}

/** The only errors a NON-owned shared profile tolerates as empty: a share revoked or a campaign deleted mid-session. */
function isShareAccessError(error: unknown): boolean {
  return isForbiddenError(error) || isNotFoundError(error);
}

/** Every opportunity this profile's campaigns can see, stamped with the scout's identity. */
async function fetchRecordsForProfile(
  client: ApolloClient,
  profile: AccessibleProfile,
  includePast: boolean,
): Promise<OpportunityRecord[]> {
  const canWrite = profileCanWrite(profile);
  try {
    const campaignIds = await fetchProfileCampaignIds(client, profile.profileId, includePast);
    const perCampaign = await Promise.all(
      campaignIds.map(async (campaignId) => {
        const opportunities = await fetchCampaignOpportunities(client, campaignId, includePast);
        return opportunities.map(
          (opportunity): OpportunityRecord => ({
            opportunity,
            profileId: profile.profileId,
            sellerName: profile.sellerName,
            campaignId,
            canWrite,
          }),
        );
      }),
    );
    return perCampaign.flat();
  } catch (error) {
    // A revoked share blanks only this profile; every other error — including
    // ALL errors on owned profiles and every transport/server error anywhere
    // — surfaces as a page-level failure instead of a silently empty list.
    if (profile.isOwner !== true && isShareAccessError(error)) {
      return [];
    }
    throw error;
  }
}

/** Fetches every accessible profile's campaigns and their Show & Sell opportunities. */
async function fetchAllOpportunityRecords(client: ApolloClient, includePast: boolean): Promise<OpportunityRecord[]> {
  const profiles = await fetchAccessibleProfiles(client);
  const perProfile = await Promise.all(
    profiles.map((profile) => fetchRecordsForProfile(client, profile, includePast)),
  );
  return perProfile.flat();
}

// --- Data hook ---

interface ParentShowAndSellsSnapshot {
  records: OpportunityRecord[];
  loading: boolean;
  loaded: boolean;
  /** The includePast window this snapshot was fetched with (stale mid-refetch). */
  includePast: boolean;
  error: ErrorLike | undefined;
}

const INITIAL_SNAPSHOT: ParentShowAndSellsSnapshot = {
  records: [],
  loading: true,
  loaded: false,
  includePast: false,
  error: undefined,
};

interface ParentShowAndSellsState {
  opportunities: AggregatedOpportunity[];
  loading: boolean;
  loaded: boolean;
  /** The window the current snapshot was fetched with. */
  includePast: boolean;
  error: ErrorLike | undefined;
  refresh: () => void;
}

/**
 * The includePast window the aggregation fetches. The list view fetches
 * exactly the toggle's window. The detail view needs the event itself, so:
 * an un-loaded snapshot fetches the widened past window (a direct link to an
 * ended event never 404s); a snapshot that already contains the event keeps
 * the window it was fetched with, so drilling in from the list — and back —
 * refetches nothing; and a snapshot that lacks the event widens, unless it
 * already had the past window, in which case the widened window stays pinned
 * so the Not Found state is conclusive and the window cannot oscillate.
 */
function resolveEffectiveIncludePast(
  showAndSellId: string | undefined,
  toggleIncludePast: boolean,
  loaded: boolean,
  eventInSnapshot: boolean,
  snapshotIncludePast: boolean,
): boolean {
  if (!showAndSellId) {
    return toggleIncludePast;
  }
  if (loaded && eventInSnapshot) {
    return snapshotIncludePast;
  }
  return true;
}

/**
 * Aggregates Show & Sell events across every accessible profile and campaign.
 * `refresh()` re-fetches cleanly after any signup/cancel mutation; toggling
 * `includePast` re-runs the fetch with the widened window. `showAndSellId`
 * (the detail route's param) lets the snapshot window follow
 * resolveEffectiveIncludePast instead of the toggle alone.
 */
function useParentShowAndSells(toggleIncludePast: boolean, showAndSellId: string | undefined): ParentShowAndSellsState {
  const client = useApolloClient();
  const [snapshot, setSnapshot] = useState<ParentShowAndSellsSnapshot>(INITIAL_SNAPSHOT);
  const [reloadToken, setReloadToken] = useState(0);

  const eventInSnapshot =
    showAndSellId !== undefined &&
    snapshot.records.some((record) => record.opportunity.showAndSellId === showAndSellId);
  const effectiveIncludePast = resolveEffectiveIncludePast(
    showAndSellId,
    toggleIncludePast,
    snapshot.loaded,
    eventInSnapshot,
    snapshot.includePast,
  );

  useEffect(() => {
    let active = true;
    setSnapshot((prev) => ({ ...prev, loading: true, error: undefined }));
    fetchAllOpportunityRecords(client, effectiveIncludePast)
      .then((records) => {
        if (active) {
          setSnapshot({
            records,
            loading: false,
            loaded: true,
            includePast: effectiveIncludePast,
            error: undefined,
          });
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setSnapshot({ records: [], loading: false, loaded: false, includePast: false, error: error as ErrorLike });
        }
      });
    return () => {
      active = false;
    };
  }, [client, effectiveIncludePast, reloadToken]);

  const opportunities = useMemo(() => aggregateOpportunities(snapshot.records), [snapshot.records]);
  const refresh = useCallback(() => setReloadToken((token) => token + 1), []);
  return {
    opportunities,
    loading: snapshot.loading,
    loaded: snapshot.loaded,
    includePast: snapshot.includePast,
    error: snapshot.error,
    refresh,
  };
}

// --- Mutation actions ---

interface SignupActions {
  signUpForSlot: (
    opportunity: GqlShowAndSellOpportunity,
    slot: GqlShowAndSellSlot,
    scout: EligibleScout,
  ) => Promise<void>;
  cancelSignupForSlot: (opportunity: GqlShowAndSellOpportunity, signup: GqlParticipantSignup) => Promise<void>;
  busy: boolean;
  mutationError: string | null;
  dismissMutationError: () => void;
}

/** Signup/cancel mutations with a dismissible error message, a shared busy flag, and a refresh. */
function useSignupActions(refresh: () => void, resetKey: string | undefined): SignupActions {
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [signupSlot, { loading: signupBusy }] = useMutation(SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT, {
    onError: (error) => setMutationError(error.message),
    onCompleted: () => setMutationError(null),
  });
  const [cancelSignup, { loading: cancelBusy }] = useMutation(CANCEL_SHOW_AND_SELL_SIGNUP, {
    onError: (error) => setMutationError(error.message),
    onCompleted: () => setMutationError(null),
  });

  // The page stays mounted across /show-sells <-> /show-sells/:id, so a
  // mutation error from one event must not stay pinned on the next one.
  useEffect(() => {
    setMutationError(null);
  }, [resetKey]);

  const signUpForSlot = async (
    opportunity: GqlShowAndSellOpportunity,
    slot: GqlShowAndSellSlot,
    scout: EligibleScout,
  ) => {
    setMutationError(null);
    try {
      await signupSlot({
        variables: {
          input: {
            showAndSellId: opportunity.showAndSellId,
            slotId: slot.slotId,
            campaignId: scout.campaignId,
            profileId: scout.profileId,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
      refresh();
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the click handler.
    }
  };

  const cancelSignupForSlot = async (opportunity: GqlShowAndSellOpportunity, signup: GqlParticipantSignup) => {
    setMutationError(null);
    try {
      await cancelSignup({
        variables: {
          input: {
            showAndSellId: opportunity.showAndSellId,
            slotId: signup.slotId,
            profileId: signup.profileId,
            expectedVersion: signup.version,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
      refresh();
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the click handler.
    }
  };

  return {
    signUpForSlot,
    cancelSignupForSlot,
    busy: signupBusy || cancelBusy,
    mutationError,
    dismissMutationError: () => setMutationError(null),
  };
}

// --- Booth PDF download ---

/** The booth PDF download actions shared by the list cards, detail header, and /booth-sheet banner. */
interface BoothPdfActions {
  /** The event whose PDF is currently generating, or null when idle. */
  downloadingEventId: string | null;
  /** The latest generation failure, or null; cleared on event change and on dismiss. */
  pdfError: string | null;
  dismissPdfError: () => void;
  downloadBoothPdf: (entry: AggregatedOpportunity) => Promise<void>;
}

/** The active payment methods carrying a QR upload — the booth sheet's QR sign candidates. */
function activeQrPaymentMethods(methods: GqlUnitPaymentMethodSummary[]): PaymentQrMethod[] {
  return methods
    .filter((method) => method.isActive && method.hasQrCode)
    .map((method) => ({ paymentMethodId: method.paymentMethodId, hasQrCode: true }));
}

/** The QR URL a resolved query result carries: null when it errored or has no data. */
function participantQrUrlOrNone(
  error: unknown,
  data: { participantPaymentMethodQrDownloadUrl?: string | null } | undefined,
): string | null {
  if (error) {
    return null;
  }
  return data?.participantPaymentMethodQrDownloadUrl ?? null;
}

/**
 * One participant-scoped pre-signed QR URL. Every eligible scout of the event
 * is joined to the hosting unit campaign, so any one of their campaignIds
 * authorizes the download; a missing campaign, a GraphQL error, or a transport
 * failure all yield null, so one dead QR degrades the PDF instead of blocking
 * it.
 */
async function fetchParticipantQrUrl(
  client: ApolloClient,
  campaignId: string | undefined,
  paymentMethodId: string,
): Promise<string | null> {
  if (campaignId === undefined) {
    return null;
  }
  try {
    const result = await client.query<GqlParticipantPaymentMethodQrDownloadUrlQuery>({
      query: PARTICIPANT_PAYMENT_METHOD_QR_DOWNLOAD_URL,
      variables: { campaignId, paymentMethodId },
      fetchPolicy: 'network-only',
      errorPolicy: 'all',
    });
    return participantQrUrlOrNone(result.error, result.data);
  } catch {
    return null;
  }
}

/** Generate + download one event's booth PDF: offline-safe QR data URLs first, then the workbook. */
async function generateBoothSheetPdf(client: ApolloClient, entry: AggregatedOpportunity): Promise<void> {
  const { opportunity } = entry;
  const campaignId = entry.eligibleScouts[0]?.campaignId;
  const qrDataUrls = await resolvePaymentQrDataUrls(
    activeQrPaymentMethods(opportunity.unitPaymentMethods),
    (paymentMethodId) => fetchParticipantQrUrl(client, campaignId, paymentMethodId),
  );
  await downloadBoothSheetPdf({
    unitDisplayName: opportunity.unitDisplayName,
    campaignName: opportunity.campaignName,
    locationName: opportunity.locationName,
    address: opportunity.address,
    startAt: opportunity.startAt,
    endAt: opportunity.endAt,
    unitTimezone: opportunity.unitTimezone,
    weOweEnabled: opportunity.weOweEnabled,
    catalogProducts: opportunity.catalogProducts,
    paymentMethods: opportunity.unitPaymentMethods,
    qrDataUrls,
  });
}

/** The dismissible alert message for a generation failure, defaulting when the error carries none. */
function boothPdfErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return BOOTH_PDF_ERROR_FALLBACK;
}

/**
 * The booth PDF download action: one event generates at a time, a failure
 * surfaces as a dismissible message, and navigating to a different event
 * clears a stale error (the same reset semantics as the signup mutation's
 * error — the page stays mounted across /show-sells <-> /show-sells/:id).
 */
function useBoothPdfDownload(resetKey: string | undefined): BoothPdfActions {
  const client = useApolloClient();
  const [downloadingEventId, setDownloadingEventId] = useState<string | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const inFlightRef = useRef(false);

  useEffect(() => {
    setPdfError(null);
  }, [resetKey]);

  const downloadBoothPdf = useCallback(
    async (entry: AggregatedOpportunity) => {
      if (inFlightRef.current) {
        return;
      }
      inFlightRef.current = true;
      setPdfError(null);
      setDownloadingEventId(entry.opportunity.showAndSellId);
      try {
        await generateBoothSheetPdf(client, entry);
      } catch (error) {
        setPdfError(boothPdfErrorMessage(error));
      } finally {
        inFlightRef.current = false;
        setDownloadingEventId(null);
      }
    },
    [client],
  );

  return {
    downloadingEventId,
    pdfError,
    dismissPdfError: () => setPdfError(null),
    downloadBoothPdf,
  };
}

// --- Sub-components ---

/** A dismissible error alert (signup mutation or booth PDF), shared by the list and detail views. */
const DismissibleErrorAlert: React.FC<{ message: string; onDismiss: () => void }> = ({ message, onDismiss }) => (
  <Alert severity="error" onClose={onDismiss} sx={{ mb: 2 }}>
    {message}
  </Alert>
);

/** The Booth PDF button's idle label: the compact list card says "Booth PDF". */
function boothPdfIdleLabel(compact: boolean): string {
  return compact ? 'Booth PDF' : 'Download Booth PDF';
}

/** The dismissible booth PDF error alert (list view above the cards; detail view under the header). */
const PdfErrorAlert: React.FC<{ pdf: BoothPdfActions }> = ({ pdf }) =>
  pdf.pdfError ? <DismissibleErrorAlert message={pdf.pdfError} onDismiss={pdf.dismissPdfError} /> : null;

interface BoothPdfButtonProps {
  entry: AggregatedOpportunity;
  pdf: BoothPdfActions;
  variant: 'contained' | 'outlined';
  /** The compact list-card label; the detail surfaces use the default. */
  compact?: boolean;
  size?: 'small' | 'medium';
  /** The list card navigates on click, so its button must stop the event propagating. */
  stopNavigation?: boolean;
}

/** The shared Booth PDF download button: label + disabled state follow the per-event download. */
const BoothPdfButton: React.FC<BoothPdfButtonProps> = ({
  entry,
  pdf,
  variant,
  compact = false,
  size = 'medium',
  stopNavigation = false,
}) => {
  const downloading = pdf.downloadingEventId === entry.opportunity.showAndSellId;
  const anyDownloading = pdf.downloadingEventId !== null;
  const handleClick = (event: React.MouseEvent<HTMLElement>) => {
    if (stopNavigation) {
      event.stopPropagation();
    }
    if (anyDownloading) {
      return;
    }
    void pdf.downloadBoothPdf(entry);
  };
  return (
    <Button
      variant={variant}
      size={size}
      startIcon={<PictureAsPdf />}
      disabled={anyDownloading}
      onClick={handleClick}
    >
      {downloading ? 'Preparing PDF...' : boothPdfIdleLabel(compact)}
    </Button>
  );
};

interface BoothSheetBannerProps {
  entry: AggregatedOpportunity;
  pdf: BoothPdfActions;
}

/**
 * The /show-sells/:showAndSellId/booth-sheet deep-link view: the highlighted
 * card the calendar invite's URL points at. It hosts the route's single
 * prominent "Download Booth PDF" button (the detail header suppresses its
 * own copy here, so a role-based query can never hit two) and fires the
 * one-shot automatic download the first time this event's banner mounts — a
 * browser that blocks the automatic download still has the button right here.
 */
const BoothSheetBanner: React.FC<BoothSheetBannerProps> = ({ entry, pdf }) => {
  const autoDownloadedIdRef = useRef<string | null>(null);
  const { showAndSellId } = entry.opportunity;
  const { downloadBoothPdf } = pdf;

  useEffect(() => {
    if (autoDownloadedIdRef.current === showAndSellId) {
      return;
    }
    autoDownloadedIdRef.current = showAndSellId;
    void downloadBoothPdf(entry);
  }, [downloadBoothPdf, entry, showAndSellId]);

  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 2 }} data-testid="booth-sheet-banner">
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        {BOOTH_SHEET_BANNER_HEADING}
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
        {BOOTH_SHEET_BANNER_COPY}
      </Typography>
      <BoothPdfButton entry={entry} pdf={pdf} variant="contained" />
    </Paper>
  );
};

const SlotTimeRow: React.FC<{ slot: GqlShowAndSellSlot; timeZone: string }> = ({ slot, timeZone }) => (
  <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
    {slot.label && <Typography variant="subtitle2" sx={{ fontWeight: 600 }}>{slot.label}</Typography>}
    <Typography color="text.secondary">{formatWindowInTimezone(slot.startAt, slot.endAt, timeZone)}</Typography>
    <Chip label={`${slot.activeCount} / ${slot.capacity}`} size="small" variant="outlined" />
    {isSlotFull(slot) && <Chip label="Full" size="small" color="warning" />}
  </Stack>
);

/** The per-kid "Alex: 2 slots" summary chips for one event's eligible scouts. */
function kidSignupChips(entry: AggregatedOpportunity) {
  return entry.eligibleScouts.map((scout) => {
    const label = kidSignupChipLabel(scout);
    return label ? <Chip key={scout.profileId} label={label} size="small" variant="outlined" /> : null;
  });
}

/** The list view's compact event summary card — no slot rows, just scannable chips. */
const EventSummaryCard: React.FC<{ entry: AggregatedOpportunity; pdf: BoothPdfActions }> = ({ entry, pdf }) => {
  const navigate = useNavigate();
  const { opportunity } = entry;
  const summary = slotSummaryChip(opportunity, gateNowMs());
  const openDetail = () => void navigate(showSellDetailPath(opportunity.showAndSellId));
  return (
    <Card variant="outlined" onClick={openDetail} sx={{ cursor: 'pointer' }}>
      <CardContent>
        <Stack spacing={1}>
          <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
            <Typography variant="h6">{opportunity.locationName}</Typography>
            <Chip label={STATUS_LABELS[opportunity.effectiveStatus]} size="small" />
            <Chip label={summary.label} size="small" color={summary.color} variant={summary.variant} />
          </Stack>
          {opportunity.address && <Typography color="text.secondary">{opportunity.address}</Typography>}
          <Typography color="text.secondary">{`${opportunity.unitDisplayName} · ${opportunity.unitTimezone}`}</Typography>
          <Typography color="text.secondary">
            {formatWindowInTimezone(opportunity.startAt, opportunity.endAt, opportunity.unitTimezone)}
          </Typography>
          {kidSignupChips(entry)}
          <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
            <Button
              size="small"
              variant="outlined"
              onClick={(event) => {
                event.stopPropagation();
                openDetail();
              }}
            >
              View Slots
            </Button>
            <BoothPdfButton entry={entry} pdf={pdf} variant="outlined" size="small" compact stopNavigation />
          </Stack>
        </Stack>
      </CardContent>
    </Card>
  );
};

const IncludePastControl: React.FC<{ includePast: boolean; onToggle: (value: boolean) => void }> = ({
  includePast,
  onToggle,
}) => (
  <FormControlLabel
    control={<Switch checked={includePast} onChange={(event) => onToggle(event.target.checked)} />}
    label="Include past Show & Sells"
  />
);

const NoOpportunitiesState: React.FC = () => (
  <Stack spacing={1.5} alignItems="center">
    <EmptyState message={NO_OPPORTUNITIES_MESSAGE} />
    <Typography color="text.secondary" align="center">
      {NO_OPPORTUNITIES_HINT}
    </Typography>
  </Stack>
);

const ShowSellNotFoundState: React.FC = () => {
  const navigate = useNavigate();
  return (
    <EmptyState
      title="Show & Sell Not Found"
      message={NOT_FOUND_MESSAGE}
      actionLabel="Back to Show & Sells"
      onAction={() => void navigate(SHOW_SELLS_PATH)}
    />
  );
};

/** A failed aggregation: the error alert plus a Retry button that restarts the load. */
const LoadErrorState: React.FC<{ message: string; onRetry: () => void }> = ({ message, onRetry }) => (
  <Box>
    <ErrorAlert message={message} sx={{ mb: 2 }} />
    <Button variant="outlined" onClick={onRetry}>
      Retry
    </Button>
  </Box>
);

/** The "Confirmed: X min" chip, rendered only for a signup with logged minutes. */
function confirmedMinutesChip(signup: GqlParticipantSignup): React.ReactNode {
  return signup.actualMinutes > 0 ? <Chip label={`Confirmed: ${signup.actualMinutes} min`} size="small" /> : null;
}

/** One kid's action row within a slot: signed-up actions, or the Sign Up button. */
const ScoutSlotRow: React.FC<{
  scout: EligibleScout;
  slot: GqlShowAndSellSlot;
  opportunity: GqlShowAndSellOpportunity;
  busy: boolean;
  actions: SignupActions;
  nowMs: number;
}> = ({ scout, slot, opportunity, busy, actions, nowMs }) => {
  const signup = findActiveSignup(scout.mySignups, slot.slotId);
  const canManage = canSelfServe(opportunity, slot, nowMs) && scout.canWrite;
  const signUpEnabled = canSignUp(opportunity, slot, busy, nowMs) && scout.canWrite;
  return (
    <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
      <Typography sx={{ fontWeight: 600, minWidth: 96 }}>{scout.sellerName}</Typography>
      {signup ? (
        <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
          <Chip label="Signed Up" size="small" color="success" />
          {confirmedMinutesChip(signup)}
          <Button size="small" onClick={() => downloadSignupIcs(buildIcsInput(opportunity, slot, signup))}>
            Download Calendar (.ics)
          </Button>
          {canManage && (
            <Button size="small" disabled={busy} onClick={() => void actions.cancelSignupForSlot(opportunity, signup)}>
              Cancel Signup
            </Button>
          )}
        </Stack>
      ) : (
        <Button
          variant="outlined"
          size="small"
          disabled={!signUpEnabled}
          onClick={() => void actions.signUpForSlot(opportunity, slot, scout)}
        >
          Sign Up
        </Button>
      )}
    </Stack>
  );
};

/** One slot card on the detail view: its window/capacity row plus a row per eligible scout. */
const DetailSlotCard: React.FC<{
  slot: GqlShowAndSellSlot;
  opportunity: GqlShowAndSellOpportunity;
  eligibleScouts: EligibleScout[];
  busy: boolean;
  actions: SignupActions;
}> = ({ slot, opportunity, eligibleScouts, busy, actions }) => {
  const nowMs = gateNowMs();
  return (
    <Card variant="outlined">
      <CardContent>
        <Stack spacing={1.5}>
          <SlotTimeRow slot={slot} timeZone={opportunity.unitTimezone} />
          {eligibleScouts.map((scout) => (
            <ScoutSlotRow
              key={scout.profileId}
              scout={scout}
              slot={slot}
              opportunity={opportunity}
              busy={busy}
              actions={actions}
              nowMs={nowMs}
            />
          ))}
        </Stack>
      </CardContent>
    </Card>
  );
};

/**
 * The detail header's action slot: the status chip everywhere; off the
 * /booth-sheet route it also carries the prominent Download Booth PDF button
 * (on that route the banner card hosts the route's single copy).
 */
const DetailHeaderAction: React.FC<{ entry: AggregatedOpportunity; pdf: BoothPdfActions; isBoothSheetRoute: boolean }> = ({
  entry,
  pdf,
  isBoothSheetRoute,
}) => {
  const { opportunity } = entry;
  const statusChip = <Chip label={STATUS_LABELS[opportunity.effectiveStatus]} size="small" />;
  if (isBoothSheetRoute) {
    return statusChip;
  }
  return (
    <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
      {statusChip}
      <BoothPdfButton entry={entry} pdf={pdf} variant="outlined" />
    </Stack>
  );
};

/** The detail view's happy path: breadcrumbs, header, booth-sheet banner, alerts, and every slot. */
interface ShowSellsDetailBodyProps {
  entry: AggregatedOpportunity;
  actions: SignupActions;
  pdf: BoothPdfActions;
}

const ShowSellsDetailBody: React.FC<ShowSellsDetailBodyProps> = ({ entry, actions, pdf }) => {
  const navigate = useNavigate();
  // The calendar-invite deep link renders the same detail view plus the
  // highlighted booth-sheet banner; the header drops its own Download Booth
  // PDF button there so the route ever shows exactly one.
  const isBoothSheetRoute = useMatch(BOOTH_SHEET_ROUTE) !== null;
  const { opportunity } = entry;
  const backToSells = () => void navigate(SHOW_SELLS_PATH);
  return (
    <Box>
      <NavBreadcrumbs
        items={[
          { label: 'Show & Sells', onClick: backToSells },
          { label: opportunity.locationName },
        ]}
      />
      <PageHeader
        title={opportunity.locationName}
        subtitle={detailSubtitle(opportunity)}
        backButton={{ onClick: backToSells, 'aria-label': 'Back to Show & Sells' }}
        action={<DetailHeaderAction entry={entry} pdf={pdf} isBoothSheetRoute={isBoothSheetRoute} />}
      />
      {isBoothSheetRoute && <BoothSheetBanner entry={entry} pdf={pdf} />}
      {actions.mutationError && (
        <DismissibleErrorAlert message={actions.mutationError} onDismiss={actions.dismissMutationError} />
      )}
      <PdfErrorAlert pdf={pdf} />
      <Stack spacing={2}>
        {opportunity.slots.length === 0 ? (
          <EmptyState message={NO_SLOTS_MESSAGE} />
        ) : (
          opportunity.slots.map((slot) => (
            <DetailSlotCard
              key={slot.slotId}
              slot={slot}
              opportunity={opportunity}
              eligibleScouts={entry.eligibleScouts}
              busy={actions.busy}
              actions={actions}
            />
          ))
        )}
      </Stack>
    </Box>
  );
};

interface ShowSellsDetailViewProps {
  showAndSellId: string;
  state: ParentShowAndSellsState;
  actions: SignupActions;
  pdf: BoothPdfActions;
}

/**
 * True while the snapshot cannot answer the detail view: nothing has loaded,
 * or the event is missing from a snapshot that has not been widened to the
 * past window yet (the widening fetch is in flight — keep the spinner up so
 * the Not Found state only ever renders for a conclusive past-window miss).
 */
function detailNeedsLoading(state: ParentShowAndSellsState, entry: AggregatedOpportunity | undefined): boolean {
  return !state.loaded || (!entry && !state.includePast);
}

/** The detail view's gates: load error, initial/widening spinner, and the not-found state. */
const ShowSellsDetailView: React.FC<ShowSellsDetailViewProps> = ({ showAndSellId, state, actions, pdf }) => {
  if (state.error) {
    return (
      <LoadErrorState
        message={`Failed to load Show & Sell opportunities: ${state.error.message}`}
        onRetry={state.refresh}
      />
    );
  }
  const entry = state.opportunities.find((item) => item.opportunity.showAndSellId === showAndSellId);
  if (detailNeedsLoading(state, entry)) {
    return <LoadingState />;
  }
  if (!entry) {
    return <ShowSellNotFoundState />;
  }
  return <ShowSellsDetailBody entry={entry} actions={actions} pdf={pdf} />;
};

/** The list view's body: one compact card per event, or the empty state. */
const OpportunityList: React.FC<{ opportunities: AggregatedOpportunity[]; pdf: BoothPdfActions }> = ({
  opportunities,
  pdf,
}) =>
  opportunities.length === 0 ? (
    <NoOpportunitiesState />
  ) : (
    <Stack spacing={2}>
      {opportunities.map((entry) => (
        <EventSummaryCard key={entry.opportunity.showAndSellId} entry={entry} pdf={pdf} />
      ))}
    </Stack>
  );

interface ShowSellsListViewProps {
  includePast: boolean;
  onToggleIncludePast: (value: boolean) => void;
  state: ParentShowAndSellsState;
  pdf: BoothPdfActions;
}

/** The list view: header + Include past toggle + compact event summary cards. */
const ShowSellsListView: React.FC<ShowSellsListViewProps> = ({ includePast, onToggleIncludePast, state, pdf }) => {
  if (state.error) {
    return (
      <LoadErrorState
        message={`Failed to load Show & Sell opportunities: ${state.error.message}`}
        onRetry={state.refresh}
      />
    );
  }
  // Spinner while nothing is loaded, or while the refetch's snapshot window
  // does not match the toggle: a stale past-window snapshot must never flash
  // ended events on /show-sells while the includePast: false fetch is in flight.
  if (!state.loaded || state.includePast !== includePast) {
    return <LoadingState />;
  }
  return (
    <Box>
      <PageHeader
        title="Show & Sells"
        subtitle="Browse upcoming Show & Sell events and sign up your scouts."
        action={<IncludePastControl includePast={includePast} onToggle={onToggleIncludePast} />}
      />
      <PdfErrorAlert pdf={pdf} />
      <OpportunityList opportunities={state.opportunities} pdf={pdf} />
    </Box>
  );
};

// --- Main component ---

export const ScoutOpportunitiesPage: React.FC = () => {
  const { showAndSellId: encodedShowAndSellId } = useParams<{ showAndSellId?: string }>();
  const showAndSellId = encodedShowAndSellId ? decodeURIComponent(encodedShowAndSellId) : undefined;
  const [includePast, setIncludePast] = useState(false);

  // The fetch window is resolved inside the hook from the CURRENT snapshot
  // (see resolveEffectiveIncludePast): a direct detail link still always sees
  // past events, but drilling into an event the list already loaded — and
  // going back — refetches nothing.
  const state = useParentShowAndSells(includePast, showAndSellId);
  const actions = useSignupActions(state.refresh, showAndSellId);
  const pdf = useBoothPdfDownload(showAndSellId);

  if (showAndSellId) {
    return <ShowSellsDetailView showAndSellId={showAndSellId} state={state} actions={actions} pdf={pdf} />;
  }
  return <ShowSellsListView includePast={includePast} onToggleIncludePast={setIncludePast} state={state} pdf={pdf} />;
};
