/**
 * The Scout Campaign report builder (Slice 6A).
 *
 * Pure function over the participant-side dataset — the scout's campaign
 * identity and unit-campaign linkage, custody scopes, event commitments,
 * approved credits, and pending allocations, in the exact shape
 * `GqlScoutCampaignDatasetQuery['scoutCampaignDataset']` returns — plus the
 * scout's own orders: a participant-safe summary (individual order count and
 * sales, the dataset's approved credit total, and their combined total) and
 * the five workbook sheets (Scout Campaign Summary, Approved Credits,
 * Pending Show & Sell, Custody Scopes, Commitments).
 *
 * The dataset carries NO finalization IDs, actor IDs, cash, or other
 * scouts' data (SEC-PARTICIPANT-PROJECTION), and no sheet cell ever
 * reintroduces them: the credit sheet's columns are Event, Date, Credit,
 * Minutes — there is no Finalization column. Participants see only their own
 * campaign's story.
 *
 * Money is integer cents; display cells render through `formatCents`.
 */

import { formatCents } from '../money';
import { formatWindowInTimezone } from '../zoneTime';
import type {
  ApprovedCredit,
  CustodyScope,
  PendingAllocation,
  ScoutCampaignDatasetInput,
  ScoutCampaignReport,
  ScoutCampaignSummary,
  ScoutCommitment,
  ScoutOrderInput,
  WorkbookSheet,
} from './types';

const SUMMARY_HEADERS = ['Metric', 'Value'];
const CREDIT_HEADERS = ['Show & Sell Event', 'Date', 'Credit', 'Minutes'];
const PENDING_HEADERS = ['Show & Sell Event', 'Date', 'Status', 'Confirmed Minutes'];
const CUSTODY_HEADERS = ['Product', 'In Custody'];
const COMMITMENT_HEADERS = ['Location', 'Slot', 'Start', 'End', 'Minutes Logged'];

/**
 * The participant-safe summary: the dataset's identity fields (null seller
 * name renders empty; a campaign that is not joined to a unit campaign keeps
 * null unit-campaign pointers), the order totals, the dataset's credit total,
 * and their combination — with the four participant-safe detail lists carried
 * through unchanged.
 */
function buildSummary(dataset: ScoutCampaignDatasetInput, orders: ScoutOrderInput[]): ScoutCampaignSummary {
  const individualSalesCents = orders.reduce((total, order) => total + order.totalAmountCents, 0);
  const approvedCreditTotalCents = dataset.approvedCreditTotalCents;
  return {
    profileId: dataset.profileId,
    sellerName: dataset.sellerName ?? '',
    campaignId: dataset.campaignId,
    campaignName: dataset.campaignName,
    campaignYear: dataset.campaignYear,
    isJoinedToUnitCampaign: dataset.isJoinedToUnitCampaign,
    unitCampaignId: dataset.unitCampaignId ?? null,
    unitCampaignName: dataset.unitCampaignName ?? null,
    individualOrderCount: orders.length,
    individualSalesCents,
    approvedCreditTotalCents,
    combinedTotalCents: individualSalesCents + approvedCreditTotalCents,
    approvedCredits: dataset.approvedCredits,
    pendingAllocations: dataset.pendingAllocations,
    custodyScopes: dataset.custodyScopes,
    commitments: dataset.commitments,
  };
}

/** The summary sheet as metric/value rows: money through `formatCents`. */
function summaryRows(summary: ScoutCampaignSummary): (string | number)[][] {
  return [
    ['Seller', summary.sellerName],
    ['Campaign', summary.campaignName],
    ['Individual Orders', summary.individualOrderCount],
    ['Individual Sales', formatCents(summary.individualSalesCents)],
    ['Approved Credits', formatCents(summary.approvedCreditTotalCents)],
    ['Combined Total', formatCents(summary.combinedTotalCents)],
  ];
}

/** The approved credits as sheet rows: event location, date, credit, minutes — never a finalization ID. */
function creditRows(credits: ApprovedCredit[]): (string | number)[][] {
  return credits.map((credit) => [credit.locationName, credit.startAt, formatCents(credit.amountCents), credit.actualMinutes]);
}

/** The pending event allocations as sheet rows: event location, date, status, confirmed minutes. */
function pendingRows(allocations: PendingAllocation[]): (string | number)[][] {
  return allocations.map((allocation) => [allocation.locationName, allocation.startAt, allocation.effectiveStatus, allocation.actualMinutes]);
}

/** The custody scopes as sheet rows. */
function custodyRows(scopes: CustodyScope[]): (string | number)[][] {
  return scopes.map((scope) => [scope.productName, scope.withScoutQty]);
}

/**
 * The commitment's slot cell: a non-blank stored label, else the slot's
 * formatted time window in the commitment's unit timezone, else (only if the
 * window instants are missing) the slot id. A null/blank label NEVER falls
 * through to the raw 36-char slotId UUID — the window is the readable identity.
 */
export function commitmentSlotCell(commitment: ScoutCommitment): string {
  const label = commitment.slotLabel?.trim();
  if (label) {
    return label;
  }
  if (commitment.startAt && commitment.endAt) {
    return formatWindowInTimezone(commitment.startAt, commitment.endAt, commitment.unitTimezone);
  }
  return commitment.slotId;
}

/** The event commitments as sheet rows: location, slot (label or formatted window, never a raw id), start, end, minutes logged. */
function commitmentRows(commitments: ScoutCommitment[]): (string | number)[][] {
  return commitments.map((commitment) => [commitment.locationName, commitmentSlotCell(commitment), commitment.startAt, commitment.endAt, commitment.actualMinutes]);
}

/** Every participant-safe sheet of the report, in summary-first order. */
function buildSheets(summary: ScoutCampaignSummary): WorkbookSheet[] {
  return [
    { name: 'Scout Campaign Summary', headers: SUMMARY_HEADERS, rows: summaryRows(summary) },
    { name: 'Approved Credits', headers: CREDIT_HEADERS, rows: creditRows(summary.approvedCredits) },
    { name: 'Pending Show & Sell', headers: PENDING_HEADERS, rows: pendingRows(summary.pendingAllocations) },
    { name: 'Custody Scopes', headers: CUSTODY_HEADERS, rows: custodyRows(summary.custodyScopes) },
    { name: 'Commitments', headers: COMMITMENT_HEADERS, rows: commitmentRows(summary.commitments) },
  ];
}

/**
 * Builds the Scout Campaign report: the participant-safe summary and the
 * workbook sheets (summary, approved credits, pending Show & Sell, custody
 * scopes, commitments). The credit total comes from the dataset's
 * `approvedCreditTotalCents`; the combined total is individual sales plus it.
 */
export function buildScoutCampaignReport(dataset: ScoutCampaignDatasetInput, orders: ScoutOrderInput[]): ScoutCampaignReport {
  const summary = buildSummary(dataset, orders);
  const sheets = buildSheets(summary);
  return { summary, sheets };
}
