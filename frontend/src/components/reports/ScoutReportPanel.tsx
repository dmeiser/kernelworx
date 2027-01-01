/**
 * ScoutUnitBreakdown - the participant-safe unit Show & Sell tables of a
 * Scout Campaign report.
 *
 * Renders strictly participant-safe surfaces (SEC-PARTICIPANT-PROJECTION): the
 * approved-credit table (Event, Date, Credit, Minutes — ZERO finalization IDs,
 * plus a bold reconciled total footer), the pending Show & Sell hours, the
 * custody scopes, and the event commitments with a per-commitment "Download
 * .ics" button and, when opted in, a subtle "Booth PDF" link to the
 * booth-sheet deep-link view. The caller builds the report from the scout's
 * own dataset and orders and passes it in.
 *
 * Money is integer cents everywhere; every money cell renders through
 * `formatCents`, so the screen, the CSV, and the XLSX carry identical amounts.
 */

import React from 'react';
import { Link } from 'react-router-dom';
import {
  Button,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { formatCents } from '../../lib/money';
import { buildBoothSheetPath, buildBoothSheetUrl, downloadSignupIcs } from '../../lib/buildSignupIcs';
import type { SignupIcsInput } from '../../lib/buildSignupIcs';
import { commitmentSlotCell } from '../../lib/reports/buildScoutCampaignReport';
import { formatPrintTimestamp } from '../../lib/printSheets';
import type {
  ApprovedCredit,
  CustodyScope,
  PendingAllocation,
  ScoutCampaignDatasetInput,
  ScoutCampaignReport,
  ScoutCommitment,
} from '../../lib/reports';

interface DisplayTableProps {
  /** The quiet section heading above the table (and inside its empty note). */
  title: string;
  headers: string[];
  rows: (string | number)[][];
  /** Optional bold footer row appended to the table body (never to the empty note). */
  footerRow?: (string | number)[];
  emptyMessage: string;
  ariaLabel: string;
}

/**
 * One report table on screen: a quiet section heading above the table, or —
 * when there is nothing to show yet — a muted outlined note carrying the same
 * heading and the empty message. Deliberately never an `Alert`: a missing
 * report section is quiet information, not a warning banner.
 */
const DisplayTable: React.FC<DisplayTableProps> = ({ title, headers, rows, footerRow, emptyMessage, ariaLabel }) =>
  rows.length === 0 ? (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Typography variant="subtitle2">{title}</Typography>
      <Typography variant="body2" color="text.secondary">
        {emptyMessage}
      </Typography>
    </Paper>
  ) : (
    <>
      <Typography variant="subtitle2" sx={{ mb: 1 }}>
        {title}
      </Typography>
      <TableContainer>
        <Table size="small" aria-label={ariaLabel}>
          <TableHead>
            <TableRow>
              {headers.map((header) => (
                <TableCell key={header}>{header}</TableCell>
              ))}
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row, rowIndex) => (
              <TableRow key={rowIndex}>
                {row.map((cell, cellIndex) => (
                  <TableCell key={cellIndex}>{cell}</TableCell>
                ))}
              </TableRow>
            ))}
            {footerRow !== undefined && (
              <TableRow sx={{ '& .MuiTableCell-root': { fontWeight: 'bold' } }}>
                {footerRow.map((cell, cellIndex) => (
                  <TableCell key={cellIndex}>{cell}</TableCell>
                ))}
              </TableRow>
            )}
          </TableBody>
        </Table>
      </TableContainer>
    </>
  );

const APPROVED_CREDIT_HEADERS = ['Event', 'Date', 'Credit', 'Minutes'];
const PENDING_ALLOCATION_HEADERS = ['Event', 'Date', 'Status', 'Confirmed Minutes'];
const CUSTODY_SCOPE_HEADERS = ['Product', 'In Custody'];
const COMMITMENT_HEADERS = ['Location', 'Slot', 'Start', 'End', 'Minutes Logged'];

/**
 * The approved credits as display rows: event, date, credit, minutes — the
 * participant-safe shape carries no finalization ID, and none is reintroduced.
 */
function approvedCreditRows(credits: ApprovedCredit[], timeZone: string): (string | number)[][] {
  return credits.map((credit) => [
    credit.locationName,
    formatPrintTimestamp(credit.startAt, timeZone),
    formatCents(credit.amountCents),
    credit.actualMinutes,
  ]);
}

/** The pending allocations as display rows: event, date, status, confirmed minutes. */
function pendingAllocationRows(allocations: PendingAllocation[], timeZone: string): (string | number)[][] {
  return allocations.map((allocation) => [
    allocation.locationName,
    formatPrintTimestamp(allocation.startAt, timeZone),
    allocation.effectiveStatus,
    allocation.actualMinutes,
  ]);
}

/** The custody scopes as display rows: product, in custody. */
function custodyScopeRows(scopes: CustodyScope[]): (string | number)[][] {
  return scopes.map((scope) => [scope.productName, scope.withScoutQty]);
}

/** The bold approved-credits footer row: the campaign-level credit total and the summed confirmed minutes. */
function creditTotalFooterRow(credits: ApprovedCredit[], totalCents: number): (string | number)[] {
  const totalMinutes = credits.reduce((sum, credit) => sum + credit.actualMinutes, 0);
  return ['Show & Sell Total', '—', formatCents(totalCents), totalMinutes];
}

/** The commitments as display rows: location, slot (label or formatted window, never a raw id), start, end, minutes logged. */
function commitmentRows(commitments: ScoutCommitment[], timeZone: string): (string | number)[][] {
  return commitments.map((commitment) => [
    commitment.locationName,
    commitmentSlotCell(commitment),
    formatPrintTimestamp(commitment.startAt, timeZone),
    formatPrintTimestamp(commitment.endAt, timeZone),
    commitment.actualMinutes,
  ]);
}

/**
 * The commitment's screen identity for the action buttons' aria-labels:
 * location plus the SAME slot cell the table row shows (`commitmentSlotCell`
 * — stored label, else the formatted window, else the slot id). Deriving the
 * label from the table's own helper keeps the button's accessible name and
 * the row's slot cell identical for blank-label commitments, instead of a
 * second (timestamp-only) spelling that could drift from the table.
 */
const commitmentLabel = (commitment: ScoutCommitment): string =>
  `${commitment.locationName} (${commitmentSlotCell(commitment)})`;

/**
 * Assemble the .ics payload for one commitment, from the scout's own dataset.
 * The payload also carries the booth sales sheet link for this event, so a
 * calendar invite downloaded from Scout Reports points straight at
 * `/show-sells/:showAndSellId/booth-sheet` (the same link the PDF export uses).
 */
function buildCommitmentIcsInput(commitment: ScoutCommitment, dataset: ScoutCampaignDatasetInput): SignupIcsInput {
  return {
    showAndSellId: commitment.showAndSellId,
    slotId: commitment.slotId,
    profileId: dataset.profileId,
    locationName: commitment.locationName,
    address: commitment.address,
    unitDisplayName: commitment.unitDisplayName,
    campaignName: dataset.campaignName,
    unitTimezone: commitment.unitTimezone,
    slotLabel: commitment.slotLabel,
    startAt: commitment.startAt,
    endAt: commitment.endAt,
    boothSheetUrl: buildBoothSheetUrl(window.location.origin, commitment.showAndSellId),
  };
}

interface CommitmentActionsProps {
  commitments: ScoutCommitment[];
  dataset: ScoutCampaignDatasetInput;
  showBoothSheetLink: boolean;
}

/**
 * The per-commitment action row: the "Download .ics" calendar download (its
 * payload carries the booth sales sheet URL) and, when opted in, the subtle
 * "Booth PDF" link to the in-app booth-sheet deep-link view. Each commitment's
 * two buttons live in their own row `Stack` so they never separate when the
 * action row wraps, and a campaign with no commitments renders nothing (no
 * empty trailing gap). Both buttons' aria-labels carry the commitment's
 * table-row slot identity (`commitmentLabel`), never a bare timestamp.
 */
const CommitmentActions: React.FC<CommitmentActionsProps> = ({ commitments, dataset, showBoothSheetLink }) => {
  if (commitments.length === 0) {
    return null;
  }
  return (
    <Stack direction="row" spacing={2} flexWrap="wrap">
      {commitments.map((commitment) => (
        <Stack direction="row" spacing={1} alignItems="center" key={commitment.slotId}>
          <Button
            variant="outlined"
            aria-label={`Download .ics for ${commitmentLabel(commitment)}`}
            onClick={() => downloadSignupIcs(buildCommitmentIcsInput(commitment, dataset))}
          >
            Download .ics
          </Button>
          {showBoothSheetLink && (
            <Button
              component={Link}
              to={buildBoothSheetPath(commitment.showAndSellId)}
              variant="text"
              size="small"
              aria-label={`Booth PDF for ${commitmentLabel(commitment)}`}
            >
              Booth PDF
            </Button>
          )}
        </Stack>
      ))}
    </Stack>
  );
};

interface ScoutUnitBreakdownProps {
  dataset: ScoutCampaignDatasetInput;
  report: ScoutCampaignReport;
  /** Render the subtle per-commitment "Booth PDF" link to the booth-sheet view. */
  showBoothSheetLink?: boolean;
}

/**
 * The participant-safe unit Show & Sell tables: approved credits (Event,
 * Date, Credit, Minutes — ZERO finalization IDs, plus a bold reconciled total
 * footer whenever there are credits), pending Show & Sell hours, custody
 * scopes, and event commitments with their per-commitment .ics downloads.
 */
export const ScoutUnitBreakdown: React.FC<ScoutUnitBreakdownProps> = ({ dataset, report, showBoothSheetLink }) => {
  const summary = report.summary;
  const timeZone = dataset.unitTimezone ?? 'UTC';
  const creditFooter =
    summary.approvedCredits.length > 0
      ? creditTotalFooterRow(summary.approvedCredits, summary.approvedCreditTotalCents)
      : undefined;

  return (
    <Stack spacing={2}>
      <DisplayTable
        title="Approved credits"
        headers={APPROVED_CREDIT_HEADERS}
        rows={approvedCreditRows(summary.approvedCredits, timeZone)}
        footerRow={creditFooter}
        emptyMessage="No approved credits yet."
        ariaLabel="Approved credits"
      />
      <DisplayTable
        title="Pending Show & Sell hours"
        headers={PENDING_ALLOCATION_HEADERS}
        rows={pendingAllocationRows(summary.pendingAllocations, timeZone)}
        emptyMessage="No pending Show & Sell hours yet."
        ariaLabel="Pending Show & Sell hours"
      />
      <DisplayTable
        title="Scout custody"
        headers={CUSTODY_SCOPE_HEADERS}
        rows={custodyScopeRows(summary.custodyScopes)}
        emptyMessage="No products in custody yet."
        ariaLabel="Scout custody"
      />
      <DisplayTable
        title="Event commitments"
        headers={COMMITMENT_HEADERS}
        rows={commitmentRows(summary.commitments, timeZone)}
        emptyMessage="No event commitments yet."
        ariaLabel="Event commitments"
      />
      <CommitmentActions
        commitments={summary.commitments}
        dataset={dataset}
        showBoothSheetLink={showBoothSheetLink === true}
      />
    </Stack>
  );
};
