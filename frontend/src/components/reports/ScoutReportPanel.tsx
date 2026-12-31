/**
 * ScoutReportPanel - the participant-side Scout Campaign report.
 *
 * Builds `buildScoutCampaignReport` from the scout's OWN dataset and orders
 * and renders strictly participant-safe surfaces (SEC-PARTICIPANT-PROJECTION):
 * the summary chips, the approved-credit table (Event, Date, Credit, Minutes —
 * ZERO finalization IDs), the pending Show & Sell hours, the custody scopes,
 * and the event commitments with a per-commitment "Download .ics" button.
 * A campaign that is not joined to a Unit Campaign shows a quiet muted note
 * while still serving the individual sales summary and both exports.
 *
 * Money is integer cents everywhere; every money cell renders through
 * `formatCents`, so the screen, the CSV, and the XLSX carry identical amounts.
 */

import React, { useState } from 'react';
import {
  Alert,
  Button,
  Chip,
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
import { downloadTableCsv, downloadWorkbookXlsx } from '../../lib/reportExport';
import { buildBoothSheetUrl, downloadSignupIcs } from '../../lib/buildSignupIcs';
import type { SignupIcsInput } from '../../lib/buildSignupIcs';
import { buildScoutCampaignReport, commitmentSlotCell } from '../../lib/reports/buildScoutCampaignReport';
import { formatPrintTimestamp } from '../../lib/printSheets';
import type {
  ApprovedCredit,
  CustodyScope,
  PendingAllocation,
  ScoutCampaignDatasetInput,
  ScoutCampaignReport,
  ScoutCommitment,
  ScoutOrderInput,
} from '../../lib/reports';

interface ScoutReportPanelProps {
  dataset: ScoutCampaignDatasetInput;
  orders: ScoutOrderInput[];
  generatedAt: string;
  onRefresh: () => void;
}

/** Filesystem-safe stem for one campaign's export filenames. */
const exportFileStem = (campaignName: string, campaignYear: number): string =>
  `${campaignName}-${campaignYear}`.replace(/\s+/g, '-');

interface DisplayTableProps {
  /** The quiet section heading above the table (and inside its empty note). */
  title: string;
  headers: string[];
  rows: (string | number)[][];
  emptyMessage: string;
  ariaLabel: string;
}

/**
 * One report table on screen: a quiet section heading above the table, or —
 * when there is nothing to show yet — a muted outlined note carrying the same
 * heading and the empty message. Deliberately never an `Alert`: a missing
 * report section is quiet information, not a warning banner.
 */
const DisplayTable: React.FC<DisplayTableProps> = ({ title, headers, rows, emptyMessage, ariaLabel }) =>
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

interface ScoutHeaderBarProps {
  title: string;
  generatedAt: string;
  onRefresh: () => void;
  report: ScoutCampaignReport;
  stem: string;
}

/** The panel header: campaign identity, generation time, Refresh, and the exports. */
const ScoutHeaderBar: React.FC<ScoutHeaderBarProps> = ({ title, generatedAt, onRefresh, report, stem }) => {
  const [exportError, setExportError] = useState<string | null>(null);

  const handleDownloadXlsx = () => {
    setExportError(null);
    try {
      void Promise.resolve(downloadWorkbookXlsx(report.sheets, `${stem}-scout-report.xlsx`)).catch((err: unknown) => {
        setExportError(err instanceof Error ? err.message : String(err));
      });
    } catch (err) {
      setExportError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack spacing={1}>
        <Typography variant="h6">{title}</Typography>
        <Typography variant="body2" color="text.secondary" data-testid="scout-report-generated-at">
          {`Generated at: ${generatedAt}`}
        </Typography>
        <Stack direction="row" spacing={2} flexWrap="wrap">
          <Button variant="outlined" onClick={onRefresh}>
            Refresh
          </Button>
          <Button
            variant="outlined"
            data-testid="download-scout-csv"
            onClick={() => downloadTableCsv(report.sheets[0].headers, report.sheets[0].rows, `${stem}-scout-summary.csv`)}
          >
            Download CSV
          </Button>
          <Button variant="outlined" data-testid="download-scout-xlsx" onClick={handleDownloadXlsx}>
            Download XLSX
          </Button>
        </Stack>
        {exportError !== null && (
          <Alert severity="error" onClose={() => setExportError(null)} data-testid="scout-xlsx-export-error">
            {exportError}
          </Alert>
        )}
      </Stack>
    </Paper>
  );
};

/** The participant-safe Scout Campaign report: summary chips, four tables, exports. */
export const ScoutReportPanel: React.FC<ScoutReportPanelProps> = ({ dataset, orders, generatedAt, onRefresh }) => {
  const report = buildScoutCampaignReport(dataset, orders);
  const summary = report.summary;
  const stem = exportFileStem(dataset.campaignName, dataset.campaignYear);
  const timeZone = dataset.unitTimezone ?? 'UTC';

  return (
    <Stack spacing={2}>
      <ScoutHeaderBar
        title={`${dataset.campaignName} ${dataset.campaignYear}`}
        generatedAt={generatedAt}
        onRefresh={onRefresh}
        report={report}
        stem={stem}
      />

      {dataset.isJoinedToUnitCampaign ? null : (
        <Typography variant="body2" color="text.secondary">
          This campaign is not joined to a Unit Campaign yet. Your individual sales summary and exports still work.
        </Typography>
      )}

      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Chip label={`Individual Sales: ${formatCents(summary.individualSalesCents)}`} variant="outlined" />
        <Chip
          label={`Approved Show & Sell Credits: ${formatCents(summary.approvedCreditTotalCents)}`}
          variant="outlined"
        />
        <Chip label={`Combined Total: ${formatCents(summary.combinedTotalCents)}`} variant="outlined" />
      </Stack>

      <DisplayTable
        title="Approved credits"
        headers={APPROVED_CREDIT_HEADERS}
        rows={approvedCreditRows(summary.approvedCredits, timeZone)}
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

      <Stack direction="row" spacing={2} flexWrap="wrap">
        {summary.commitments.map((commitment) => (
          <Button
            key={commitment.slotId}
            variant="outlined"
            aria-label={`Download .ics for ${commitment.locationName} (${commitment.slotLabel ?? formatPrintTimestamp(commitment.startAt, timeZone)})`}
            onClick={() => downloadSignupIcs(buildCommitmentIcsInput(commitment, dataset))}
          >
            Download .ics
          </Button>
        ))}
      </Stack>
    </Stack>
  );
};
