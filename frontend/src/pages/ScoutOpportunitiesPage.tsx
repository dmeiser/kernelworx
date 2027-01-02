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
 *
 * Unit Admins (callers holding an access grant on at least one unit —
 * MY_UNITS) get two additions here, and ONLY they get them: a header
 * "Schedule Show & Sell" action (active administered campaigns become
 * CreateShowAndSellDialog targets; a successful mutation refreshes the hub
 * so the new event appears at once) and a per-event "Manage Event" action
 * linking to the event's page on its administered unit campaign. The
 * administered campaigns visible in the current window have their own
 * events fetched per campaign (UNIT_CAMPAIGN_SHOW_AND_SELLS) and merged
 * with the scout opportunities by showAndSellId: an event the caller also
 * has a scout in keeps its full participant surface plus Manage Event; an
 * inactive hosting campaign is skipped by the per-campaign feed fetch, so
 * such events carry the link through the administered (unitId,
 * unitCampaignId) pair instead. An administered event with no scout
 * presence renders as a manage-only card only inside the includePast
 * window — the same window rules as the backend's participant feed
 * (CANCELLED never surfaces). A failed MY_UNITS
 * lookup fails the whole load through the retryable error alert — admin
 * controls are never hidden by a silent error.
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
import { Add as AddIcon, PictureAsPdf } from '@mui/icons-material';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { getUnitDisplayName } from '../components/units/UnitCard';
import { CreateShowAndSellDialog } from '../components/showSell/CreateShowAndSellDialog';
import type {
  CreateShowAndSellSubmission,
  CreateShowAndSellTarget,
} from '../components/showSell/CreateShowAndSellDialog';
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
  UNIT_CAMPAIGN_SHOW_AND_SELLS,
  CREATE_SHOW_AND_SELL,
} from '../lib/showAndSellGraphql';
import { createIdempotencyKey } from '../lib/idempotency';
import { toUnitCampaignUrlId } from '../lib/ids';
import { formatWindowInTimezone } from '../lib/zoneTime';
import { buildBoothSheetUrl, downloadSignupIcs } from '../lib/buildSignupIcs';
import type { SignupIcsInput } from '../lib/buildSignupIcs';
import { downloadBoothSheetPdf } from '../lib/boothSheetPdf';
import { resolvePaymentQrDataUrls } from '../lib/printSheets';
import type { PaymentQrMethod } from '../lib/printSheets';
import { MY_UNITS, PARTICIPANT_PAYMENT_METHOD_QR_DOWNLOAD_URL } from '../lib/unitGraphql';
import type {
  GqlListCampaignsByProfileQuery,
  GqlListMySharesQuery,
  GqlMyUnitsQuery,
  GqlParticipantPaymentMethodQrDownloadUrlQuery,
  GqlParticipantSignup,
  GqlShowAndSellOpportunity,
  GqlShowAndSellSlot,
  GqlShowAndSellStatus,
  GqlUnitCampaignShowAndSellsQuery,
  GqlUnitPaymentMethodSummary,
} from '../types';

const SHOW_SELLS_PATH = '/show-sells';
const PARENT_LIST_SUBTITLE = 'Browse upcoming Show & Sell events and sign up your scouts.';
const ADMIN_LIST_SUBTITLE =
  'Sign your scouts up for booth shifts, download booth PDFs, or schedule Show & Sells for your unit.';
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
  /** Set when the caller administers the event's hosting unit campaign. */
  adminLink?: AdminEventLink;
}

/** The caller's admin link to one event's hosting unit campaign. */
interface AdminEventLink {
  unitId: string;
  unitCampaignId: string;
}

/** One administered unit campaign with the unit context its events carry. */
interface AdminCampaignMeta {
  unitId: string;
  unitCampaignId: string;
  unitDisplayName: string;
  unitTimezone: string;
  campaignName: string;
  campaignYear: number;
}

/** A Show & Sell event on an administered campaign the caller has no scout presence in. */
interface AdminOnlyEvent {
  showAndSellId: string;
  locationName: string;
  address?: string | null;
  startAt: string;
  endAt: string;
  effectiveStatus: GqlShowAndSellStatus;
  slotCount: number;
  unitDisplayName: string;
  unitTimezone: string;
  campaignName: string;
  campaignYear: number;
  adminLink: AdminEventLink;
}

/** One hub list entry: a participant opportunity or an admin-only event. */
type HubListEntry =
  | { kind: 'scout'; entry: AggregatedOpportunity }
  | { kind: 'admin'; event: AdminOnlyEvent };

/** One administered unit as returned by MY_UNITS. */
type AdminUnit = GqlMyUnitsQuery['myUnits'][number];

/** One campaign row embedded in an administered unit. */
type AdminUnitCampaign = AdminUnit['campaigns'][number];

/** One Show & Sell row on an administered campaign (UNIT_CAMPAIGN_SHOW_AND_SELLS). */
type AdminCampaignEvent = GqlUnitCampaignShowAndSellsQuery['unitCampaignShowAndSells'][number];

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

/** The path of one administered event's page on its unit campaign. */
function manageEventPath(link: AdminEventLink, showAndSellId: string): string {
  const campaignUrlId = toUnitCampaignUrlId(link.unitCampaignId);
  return `/units/${encodeURIComponent(link.unitId)}/campaigns/${encodeURIComponent(campaignUrlId)}/show-sells/${encodeURIComponent(showAndSellId)}`;
}

/** One administered campaign paired with its unit, for sorting and target mapping. */
interface AdminCampaignEntry {
  unit: AdminUnit;
  campaign: AdminUnitCampaign;
}

/** Every (unit, campaign) pair across the administered units. */
function adminCampaignEntries(units: AdminUnit[]): AdminCampaignEntry[] {
  return units.flatMap((unit) => unit.campaigns.map((campaign) => ({ unit, campaign })));
}

/** Deterministic target order: campaign year desc, createdAt desc, unit display name asc. */
function compareAdminCampaignEntries(a: AdminCampaignEntry, b: AdminCampaignEntry): number {
  const byYear = b.campaign.campaignYear - a.campaign.campaignYear;
  if (byYear !== 0) {
    return byYear;
  }
  const byCreated = b.campaign.createdAt.localeCompare(a.campaign.createdAt);
  if (byCreated !== 0) {
    return byCreated;
  }
  return getUnitDisplayName(a.unit).localeCompare(getUnitDisplayName(b.unit));
}

/** The create-dialog target for one administered campaign. */
function toCreateTarget(entry: AdminCampaignEntry): CreateShowAndSellTarget {
  const { unit, campaign } = entry;
  return {
    unitId: unit.unitId,
    unitCampaignId: campaign.unitCampaignId,
    label: `${getUnitDisplayName(unit)} · ${campaign.campaignName} ${campaign.campaignYear}`,
    unitTimezone: unit.timezone,
    defaultSplitMethod: unit.splitDefault,
  };
}

/** The header's schedule targets: ACTIVE administered campaigns only, sorted deterministically. */
function buildActiveAdminTargets(units: AdminUnit[]): CreateShowAndSellTarget[] {
  return adminCampaignEntries(units)
    .filter((entry) => entry.campaign.isActive === true)
    .sort(compareAdminCampaignEntries)
    .map(toCreateTarget);
}

/** Every administered campaign visible in the includePast window, with the unit context its events carry. */
function buildAdminCampaignMeta(units: AdminUnit[], includePast: boolean): AdminCampaignMeta[] {
  return units.flatMap((unit) =>
    unit.campaigns
      .filter((campaign) => isVisibleCampaign(campaign, includePast))
      .map((campaign): AdminCampaignMeta => ({
        unitId: unit.unitId,
        unitCampaignId: campaign.unitCampaignId,
        unitDisplayName: getUnitDisplayName(unit),
        unitTimezone: unit.timezone,
        campaignName: campaign.campaignName,
        campaignYear: campaign.campaignYear,
      })),
  );
}

/** One administered campaign's scheduled Show & Sell events. */
interface AdminCampaignFeed {
  meta: AdminCampaignMeta;
  events: AdminCampaignEvent[];
}

/** An administered event with the campaign context it carries. */
interface AdministeredEvent {
  event: AdminCampaignEvent;
  meta: AdminCampaignMeta;
}

/** Indexes administered events by showAndSellId (first feed wins on a duplicate). */
function indexAdministeredEvents(feeds: AdminCampaignFeed[]): Map<string, AdministeredEvent> {
  const byId = new Map<string, AdministeredEvent>();
  for (const feed of feeds) {
    for (const event of feed.events) {
      if (!byId.has(event.showAndSellId)) {
        byId.set(event.showAndSellId, { event, meta: feed.meta });
      }
    }
  }
  return byId;
}

/** The admin link one administered event carries. */
function toAdminEventLink(event: AdminCampaignEvent): AdminEventLink {
  return { unitId: event.unitId, unitCampaignId: event.unitCampaignId };
}

/** Canonical key identifying one administered (unitId, unitCampaignId) pair. */
function adminCampaignKey(unitId: string, unitCampaignId: string): string {
  return `${unitId}#${unitCampaignId}`;
}

/** Every administered (unitId, unitCampaignId) pair across active and inactive campaigns. */
function buildAdministeredCampaignKeys(units: AdminUnit[]): Set<string> {
  const keys = new Set<string>();
  for (const entry of adminCampaignEntries(units)) {
    keys.add(adminCampaignKey(entry.unit.unitId, entry.campaign.unitCampaignId));
  }
  return keys;
}

/**
 * The caller's admin link to one scout opportunity: the hosted event when it
 * is in the administered feeds, else the (unitId, unitCampaignId) pair when
 * the caller administers the hosting campaign even outside the fetched
 * window — an inactive campaign is never fetched with Include past off, so
 * its events fall back to the pair from snapshot.adminUnits.
 */
function resolveAdminLink(
  opportunity: GqlShowAndSellOpportunity,
  administered: Map<string, AdministeredEvent>,
  administeredCampaignKeys: Set<string>,
): AdminEventLink | undefined {
  const administeredEvent = administered.get(opportunity.showAndSellId);
  if (administeredEvent) {
    return toAdminEventLink(administeredEvent.event);
  }
  if (administeredCampaignKeys.has(adminCampaignKey(opportunity.unitId, opportunity.unitCampaignId))) {
    return { unitId: opportunity.unitId, unitCampaignId: opportunity.unitCampaignId };
  }
  return undefined;
}

/** Attaches adminLink to every scout opportunity the caller administers (hosted event or administered pair). */
function attachAdminLinks(
  opportunities: AggregatedOpportunity[],
  administered: Map<string, AdministeredEvent>,
  administeredCampaignKeys: Set<string>,
): AggregatedOpportunity[] {
  return opportunities.map((entry) => {
    const adminLink = resolveAdminLink(entry.opportunity, administered, administeredCampaignKeys);
    return adminLink ? { ...entry, adminLink } : entry;
  });
}

/** The admin-only entry for one administered event with no scout presence. */
function toAdminOnlyEvent(event: AdminCampaignEvent, meta: AdminCampaignMeta): AdminOnlyEvent {
  return {
    showAndSellId: event.showAndSellId,
    locationName: event.locationName,
    address: event.address,
    startAt: event.startAt,
    endAt: event.endAt,
    effectiveStatus: event.effectiveStatus,
    slotCount: event.slots.length,
    unitDisplayName: meta.unitDisplayName,
    unitTimezone: meta.unitTimezone,
    campaignName: meta.campaignName,
    campaignYear: meta.campaignYear,
    adminLink: toAdminEventLink(event),
  };
}

/** Mirrors backend _live_or_past: CANCELLED is always hidden; past statuses need includePast. */
function isAdminEventInWindow(status: GqlShowAndSellStatus, includePast: boolean): boolean {
  if (status === 'CANCELLED') {
    return false;
  }
  return includePast || status === 'SCHEDULED' || status === 'ACTIVE';
}

/**
 * The administered events the caller has no scout presence in, sorted
 * chronologically — gated by the same includePast window rules as the
 * backend's participant feed, so a past admin-only event never leaks into
 * the default (live-only) list.
 */
function buildAdminOnlyEvents(
  opportunities: AggregatedOpportunity[],
  administered: Map<string, AdministeredEvent>,
  includePast: boolean,
): AdminOnlyEvent[] {
  const seen = new Set(opportunities.map((entry) => entry.opportunity.showAndSellId));
  const adminOnly: AdminOnlyEvent[] = [];
  for (const [showAndSellId, administeredEvent] of administered) {
    if (!seen.has(showAndSellId) && isAdminEventInWindow(administeredEvent.event.effectiveStatus, includePast)) {
      adminOnly.push(toAdminOnlyEvent(administeredEvent.event, administeredEvent.meta));
    }
  }
  return adminOnly.sort((a, b) => new Date(a.startAt).getTime() - new Date(b.startAt).getTime());
}

/** The sort key of one hub list entry: its event's start instant. */
function hubEntryStartMs(entry: HubListEntry): number {
  const startAt = entry.kind === 'scout' ? entry.entry.opportunity.startAt : entry.event.startAt;
  return new Date(startAt).getTime();
}

/** The unified chronological hub list: participant opportunities merged with admin-only events. */
function mergeHubEntries(opportunities: AggregatedOpportunity[], adminOnlyEvents: AdminOnlyEvent[]): HubListEntry[] {
  const entries: HubListEntry[] = [
    ...opportunities.map((entry): HubListEntry => ({ kind: 'scout', entry })),
    ...adminOnlyEvents.map((event): HubListEntry => ({ kind: 'admin', event })),
  ];
  return entries.sort((a, b) => hubEntryStartMs(a) - hubEntryStartMs(b));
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

/**
 * The caller's administered units. As everywhere else under errorPolicy
 * 'all', result.error is checked and rethrown: a failed unit lookup must
 * fail the whole load, never silently hide the admin controls.
 */
async function fetchAdminUnits(client: ApolloClient): Promise<AdminUnit[]> {
  const result = await client.query<GqlMyUnitsQuery>({
    query: MY_UNITS,
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  if (result.error) {
    throw result.error;
  }
  return result.data?.myUnits ?? [];
}

/** One administered campaign's Show & Sell events (the query has no past-window filter). */
async function fetchAdminCampaignEvents(
  client: ApolloClient,
  meta: AdminCampaignMeta,
): Promise<AdminCampaignEvent[]> {
  const result = await client.query<GqlUnitCampaignShowAndSellsQuery>({
    query: UNIT_CAMPAIGN_SHOW_AND_SELLS,
    variables: { unitCampaignId: meta.unitCampaignId },
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  if (result.error) {
    throw result.error;
  }
  return result.data?.unitCampaignShowAndSells ?? [];
}

/**
 * Every in-window administered campaign's events, fetched in parallel; none
 * when the caller administers no campaigns visible in the window.
 */
async function fetchAdminCampaignFeeds(
  client: ApolloClient,
  adminUnits: AdminUnit[],
  includePast: boolean,
): Promise<AdminCampaignFeed[]> {
  const metas = buildAdminCampaignMeta(adminUnits, includePast);
  if (metas.length === 0) {
    return [];
  }
  return Promise.all(metas.map(async (meta) => ({ meta, events: await fetchAdminCampaignEvents(client, meta) })));
}

/** One hub load: the scout aggregation plus the administered units and their campaign event feeds. */
interface HubSnapshotData {
  records: OpportunityRecord[];
  adminUnits: AdminUnit[];
  adminFeeds: AdminCampaignFeed[];
}

/**
 * One hub load. The administered-units chain (MY_UNITS, then the campaign
 * event feeds) runs fully in parallel with the scout aggregation — the
 * feeds never serialize behind a resolved records fetch.
 */
async function fetchHubSnapshot(client: ApolloClient, includePast: boolean): Promise<HubSnapshotData> {
  const adminDataPromise = fetchAdminUnits(client).then(async (adminUnits) => ({
    adminUnits,
    adminFeeds: await fetchAdminCampaignFeeds(client, adminUnits, includePast),
  }));
  const [records, { adminUnits, adminFeeds }] = await Promise.all([
    fetchAllOpportunityRecords(client, includePast),
    adminDataPromise,
  ]);
  return { records, adminUnits, adminFeeds };
}

// --- Data hook ---

interface ParentShowAndSellsSnapshot {
  records: OpportunityRecord[];
  adminUnits: AdminUnit[];
  adminFeeds: AdminCampaignFeed[];
  loading: boolean;
  loaded: boolean;
  /** The includePast window this snapshot was fetched with (stale mid-refetch). */
  includePast: boolean;
  error: ErrorLike | undefined;
}

const INITIAL_SNAPSHOT: ParentShowAndSellsSnapshot = {
  records: [],
  adminUnits: [],
  adminFeeds: [],
  loading: true,
  loaded: false,
  includePast: false,
  error: undefined,
};

interface ParentShowAndSellsState {
  opportunities: AggregatedOpportunity[];
  /** The unified chronological list the list view renders. */
  hubEntries: HubListEntry[];
  /** The header's schedule targets: ACTIVE administered campaigns. */
  activeAdminTargets: CreateShowAndSellTarget[];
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
 * Aggregates Show & Sell events across every accessible profile and campaign,
 * and merges in the caller's administered units' own events (schedule
 * targets, adminLinks, admin-only entries). `refresh()` re-fetches cleanly
 * after any signup/cancel/create mutation; toggling `includePast` re-runs
 * the fetch with the widened window. `showAndSellId` (the detail route's
 * param) lets the snapshot window follow resolveEffectiveIncludePast instead
 * of the toggle alone.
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
    fetchHubSnapshot(client, effectiveIncludePast)
      .then((data) => {
        if (active) {
          setSnapshot({
            ...data,
            loading: false,
            loaded: true,
            includePast: effectiveIncludePast,
            error: undefined,
          });
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setSnapshot({
            ...INITIAL_SNAPSHOT,
            loading: false,
            loaded: false,
            includePast: false,
            error: error as ErrorLike,
          });
        }
      });
    return () => {
      active = false;
    };
  }, [client, effectiveIncludePast, reloadToken]);

  const { opportunities, adminOnlyEvents } = useMemo(() => {
    const aggregated = aggregateOpportunities(snapshot.records);
    const administered = indexAdministeredEvents(snapshot.adminFeeds);
    const administeredCampaignKeys = buildAdministeredCampaignKeys(snapshot.adminUnits);
    return {
      opportunities: attachAdminLinks(aggregated, administered, administeredCampaignKeys),
      adminOnlyEvents: buildAdminOnlyEvents(aggregated, administered, snapshot.includePast),
    };
  }, [snapshot.records, snapshot.adminFeeds, snapshot.adminUnits, snapshot.includePast]);
  const hubEntries = useMemo(() => mergeHubEntries(opportunities, adminOnlyEvents), [opportunities, adminOnlyEvents]);
  const activeAdminTargets = useMemo(() => buildActiveAdminTargets(snapshot.adminUnits), [snapshot.adminUnits]);
  const refresh = useCallback(() => setReloadToken((token) => token + 1), []);
  return {
    opportunities,
    hubEntries,
    activeAdminTargets,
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

/** The header's Schedule Show & Sell action: dialog open state plus the create mutation. */
interface CreateShowAndSellActions {
  createOpen: boolean;
  openCreate: () => void;
  closeCreate: () => void;
  creating: boolean;
  submitCreate: (submission: CreateShowAndSellSubmission, idempotencyKey: string) => Promise<void>;
}

/**
 * The hub's create action: one CREATE_SHOW_AND_SELL mutation per submission,
 * then a hub refresh so the new event appears at once. A rejected mutation
 * propagates to the dialog, which stays open and surfaces the error itself.
 */
function useCreateShowAndSell(refresh: () => void): CreateShowAndSellActions {
  const [createOpen, setCreateOpen] = useState(false);
  const [createEvent, { loading: creating }] = useMutation(CREATE_SHOW_AND_SELL);

  const submitCreate = async (submission: CreateShowAndSellSubmission, idempotencyKey: string) => {
    await createEvent({
      variables: {
        input: {
          unitCampaignId: submission.unitCampaignId,
          locationName: submission.locationName,
          address: submission.address,
          startAt: submission.startAt,
          endAt: submission.endAt,
          splitMethod: submission.splitMethod,
          idempotencyKey,
        },
      },
    });
    refresh();
  };

  return {
    createOpen,
    openCreate: () => setCreateOpen(true),
    closeCreate: () => setCreateOpen(false),
    creating,
    submitCreate,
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

/**
 * The unit admin's Manage Event action: navigates to the event's page on its
 * administered unit campaign. The list card is click-to-drill, so the button
 * stops the card's navigation when told to.
 */
const ManageEventButton: React.FC<{
  link: AdminEventLink;
  showAndSellId: string;
  stopCardNavigation?: boolean;
}> = ({ link, showAndSellId, stopCardNavigation = false }) => {
  const navigate = useNavigate();
  const handleClick = (event: React.MouseEvent<HTMLElement>) => {
    if (stopCardNavigation) {
      event.stopPropagation();
    }
    void navigate(manageEventPath(link, showAndSellId));
  };
  return (
    <Button variant="outlined" size="small" onClick={handleClick}>
      Manage Event
    </Button>
  );
};

/**
 * The list card for an administered event the caller has no scout presence
 * in: location, status, slot count, unit/campaign context, window — plus
 * Manage Event. No participant actions (no slot drill-in, no booth PDF): the
 * caller manages the event on its unit campaign page instead.
 */
const AdminOnlyEventCard: React.FC<{ event: AdminOnlyEvent }> = ({ event }) => (
  <Card variant="outlined">
    <CardContent>
      <Stack spacing={1}>
        <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
          <Typography variant="h6">{event.locationName}</Typography>
          <Chip label={STATUS_LABELS[event.effectiveStatus]} size="small" />
          <Chip label={pluralizeSlotCount(event.slotCount)} size="small" variant="outlined" />
        </Stack>
        {event.address && <Typography color="text.secondary">{event.address}</Typography>}
        <Typography color="text.secondary">
          {`${event.unitDisplayName} · ${event.campaignName} ${event.campaignYear} · ${event.unitTimezone}`}
        </Typography>
        <Typography color="text.secondary">
          {formatWindowInTimezone(event.startAt, event.endAt, event.unitTimezone)}
        </Typography>
        <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
          <ManageEventButton link={event.adminLink} showAndSellId={event.showAndSellId} />
        </Stack>
      </Stack>
    </CardContent>
  </Card>
);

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
            {entry.adminLink && (
              <ManageEventButton link={entry.adminLink} showAndSellId={opportunity.showAndSellId} stopCardNavigation />
            )}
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
 * (on that route the banner card hosts the route's single copy) and, for an
 * administered event, the Manage Event action.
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
      {entry.adminLink && (
        <ManageEventButton link={entry.adminLink} showAndSellId={opportunity.showAndSellId} />
      )}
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

/** The list view's body: one card per hub entry, or the empty state. */
const OpportunityList: React.FC<{ entries: HubListEntry[]; pdf: BoothPdfActions }> = ({ entries, pdf }) =>
  entries.length === 0 ? (
    <NoOpportunitiesState />
  ) : (
    <Stack spacing={2}>
      {entries.map((item) =>
        item.kind === 'scout' ? (
          <EventSummaryCard key={item.entry.opportunity.showAndSellId} entry={item.entry} pdf={pdf} />
        ) : (
          <AdminOnlyEventCard key={item.event.showAndSellId} event={item.event} />
        ),
      )}
    </Stack>
  );

/** The list subtitle: the admin copy adds scheduling to the participant copy. */
function listSubtitle(hasAdminTargets: boolean): string {
  return hasAdminTargets ? ADMIN_LIST_SUBTITLE : PARENT_LIST_SUBTITLE;
}

interface ShowSellsListViewProps {
  includePast: boolean;
  onToggleIncludePast: (value: boolean) => void;
  state: ParentShowAndSellsState;
  pdf: BoothPdfActions;
  create: CreateShowAndSellActions;
}

/** The list view: header (+ the admin-only schedule action) + Include past toggle + event cards. */
const ShowSellsListView: React.FC<ShowSellsListViewProps> = ({
  includePast,
  onToggleIncludePast,
  state,
  pdf,
  create,
}) => {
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
  const hasAdminTargets = state.activeAdminTargets.length > 0;
  return (
    <Box>
      <PageHeader
        title="Show & Sells"
        subtitle={listSubtitle(hasAdminTargets)}
        action={
          <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
            {hasAdminTargets && (
              <Button variant="contained" startIcon={<AddIcon />} onClick={create.openCreate}>
                Schedule Show & Sell
              </Button>
            )}
            <IncludePastControl includePast={includePast} onToggle={onToggleIncludePast} />
          </Stack>
        }
      />
      <PdfErrorAlert pdf={pdf} />
      <OpportunityList entries={state.hubEntries} pdf={pdf} />
      <CreateShowAndSellDialog
        open={create.createOpen}
        targets={state.activeAdminTargets}
        isLoading={create.creating}
        onClose={create.closeCreate}
        onSubmit={create.submitCreate}
      />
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
  const create = useCreateShowAndSell(state.refresh);

  if (showAndSellId) {
    return <ShowSellsDetailView showAndSellId={showAndSellId} state={state} actions={actions} pdf={pdf} />;
  }
  return (
    <ShowSellsListView
      includePast={includePast}
      onToggleIncludePast={setIncludePast}
      state={state}
      pdf={pdf}
      create={create}
    />
  );
};
