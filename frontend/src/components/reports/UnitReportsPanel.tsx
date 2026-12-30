/**
 * UnitReportsPanel - the unit admin's four Slice 6A report tabs.
 *
 * Every tab builds its report from the ONE unit-campaign snapshot the panel
 * receives (plus the fully paginated order-line list for the seller tab), so
 * the screen data, the CSV, and the XLSX all read the same numbers: money is
 * integer cents everywhere and every display cell renders through
 * `formatCents`. The builders are imported from their own modules (the
 * `lib/reports` index also pulls in the order-line loader and the GraphQL
 * adapter, which this panel never calls), while the structural types come
 * from the index as type-only imports.
 *
 * - Show & Sell: per-event sales, pool, cash, discrepancy, confirmed minutes,
 *   and the payment-method breakdown frozen at sale time.
 * - Seller Report: per-scout individual sales beside Show & Sell approved
 *   credit, plus one detail row per order line.
 * - Inventory & Council Needs: every product position with BOTH council-need
 *   readings visible (SS-SM-10); the unit's basis annotates the primary need
 *   column with "(Primary)" instead of hiding the other reading.
 * - We Owe: obligations filtered by status, deliberately WITHOUT due date,
 *   assignee, or aging fields, which the schema does not track. We Owe is
 *   opt-in: the tab renders only when any event carries ``weOweEnabled`` or
 *   the dataset already has obligations, and a We Owe request that outlives
 *   its dataset falls back to the first tab.
 */

import React, { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  MenuItem,
  Paper,
  Stack,
  Tab,
  Tabs,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import { formatCents } from '../../lib/money';
import { downloadTableCsv, downloadWorkbookXlsx, type WorkbookSheetInput } from '../../lib/reportExport';
import { buildShowAndSellReport } from '../../lib/reports/buildShowAndSellReport';
import { buildSellerReport } from '../../lib/reports/buildSellerReport';
import { buildInventoryAndCouncilReport } from '../../lib/reports/buildInventoryAndCouncilReport';
import { buildWeOweReport } from '../../lib/reports/buildWeOweReport';
import type {
  CouncilNeedBasis,
  InventoryProductRow,
  SellerOrderDetailRow,
  SellerScoutRow,
  ShowAndSellEventReportRow,
  UnitCampaignDatasetInput,
  UnitCampaignOrderLineInput,
  WeOweReportFilter,
  WeOweReportRow,
} from '../../lib/reports';

/** The report tabs, in the order the Tabs bar shows them (We Owe renders only for opted-in campaigns). */
export type UnitReportTabValue = 'show-sell' | 'seller' | 'inventory' | 'we-owe';

interface UnitReportsPanelProps {
  dataset: UnitCampaignDatasetInput;
  orderLines: UnitCampaignOrderLineInput[];
  generatedAt: string;
  onRefresh: () => void;
  /** Controlled active tab (optional; falls back to internal state). */
  activeTab?: UnitReportTabValue;
  /** Notified when the user switches tabs (works in both controlled and uncontrolled modes). */
  onTabChange?: (tab: UnitReportTabValue) => void;
}

type WorkbookDownloadHandler = (sheets: WorkbookSheetInput[], filename: string) => void;

function toExportErrorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** Runs an XLSX export and surfaces sync throws or async rejections as a dismissible message. */
function useWorkbookDownload(): {
  exportError: string | null;
  clearExportError: () => void;
  downloadWorkbook: WorkbookDownloadHandler;
} {
  const [exportError, setExportError] = useState<string | null>(null);

  const downloadWorkbook: WorkbookDownloadHandler = (sheets, filename) => {
    setExportError(null);
    try {
      void Promise.resolve(downloadWorkbookXlsx(sheets, filename)).catch((err: unknown) => {
        setExportError(toExportErrorMessage(err));
      });
    } catch (err) {
      setExportError(toExportErrorMessage(err));
    }
  };

  return {
    exportError,
    clearExportError: () => setExportError(null),
    downloadWorkbook,
  };
}

/** Filesystem-safe stem for one campaign's export filenames. */
const exportFileStem = (campaignName: string, campaignYear: number): string =>
  `${campaignName}-${campaignYear}`.replace(/\s+/g, '-');

/** The panel header: campaign identity, generation time, and the Refresh button. */
const ReportHeaderBar: React.FC<{ title: string; generatedAt: string; onRefresh: () => void }> = ({
  title,
  generatedAt,
  onRefresh,
}) => (
  <Paper variant="outlined" sx={{ p: 2 }}>
    <Stack spacing={1}>
      <Typography variant="h6">{title}</Typography>
      <Typography variant="body2" color="text.secondary" data-testid="report-generated-at">
        {`Generated at: ${generatedAt}`}
      </Typography>
      <Button variant="outlined" onClick={onRefresh}>
        Refresh
      </Button>
    </Stack>
  </Paper>
);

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

/** One event's payment-method breakdown as `Name: $amount` pairs, sorted by name. */
function paymentMethodsCell(breakdown: Record<string, number>): string {
  const names = Object.keys(breakdown).sort();
  return names.map((name) => `${name}: ${formatCents(breakdown[name])}`).join('; ');
}

const SHOW_SELL_DISPLAY_HEADERS = [
  'Location',
  'Status',
  'Sales',
  'Pool',
  'Expected Cash',
  'Actual Cash',
  'Discrepancy',
  'Confirmed Min',
  'Payment Methods',
];

/** The Show & Sell tab's per-event display rows; money through `formatCents`. */
function showSellDisplayRows(events: ShowAndSellEventReportRow[]): (string | number)[][] {
  return events.map((event) => [
    event.locationName,
    event.effectiveStatus,
    event.saleCount,
    formatCents(event.wholePoolCents),
    formatCents(event.cashExpectedCents),
    formatCents(event.actualCashCents),
    formatCents(event.discrepancyCents),
    event.totalConfirmedMinutes,
    paymentMethodsCell(event.paymentMethodBreakdown),
  ]);
}

interface ShowSellReportTabProps {
  dataset: UnitCampaignDatasetInput;
  onDownloadXlsx: WorkbookDownloadHandler;
}

/** Tab 0: the Show & Sell report - event summary chips, the event table, exports. */
const ShowSellReportTab: React.FC<ShowSellReportTabProps> = ({ dataset, onDownloadXlsx }) => {
  const report = buildShowAndSellReport(dataset);
  const stem = exportFileStem(dataset.campaignName, dataset.campaignYear);

  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Chip label={`Total Pool: ${formatCents(report.totals.totalPoolCents)}`} variant="outlined" />
        <Chip label={`Total Sales: ${report.totals.totalSalesCount}`} variant="outlined" />
        <Chip label={`Confirmed Minutes: ${report.totals.totalConfirmedMinutes}`} variant="outlined" />
      </Stack>
      <DisplayTable
        title="Show & Sell events"
        headers={SHOW_SELL_DISPLAY_HEADERS}
        rows={showSellDisplayRows(report.events)}
        emptyMessage="No Show & Sell events yet."
        ariaLabel="Show & Sell events"
      />
      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Button
          variant="outlined"
          data-testid="download-show-sell-csv"
          onClick={() => downloadTableCsv(report.table.headers, report.table.rows, `${stem}-show-sell.csv`)}
        >
          Download CSV
        </Button>
        <Button
          variant="outlined"
          data-testid="download-show-sell-xlsx"
          onClick={() => onDownloadXlsx(report.sheets, `${stem}-show-sell.xlsx`)}
        >
          Download XLSX
        </Button>
      </Stack>
    </Stack>
  );
};

const SELLER_SUMMARY_HEADERS = [
  'Seller',
  'Orders',
  'Qty',
  'Individual Sales',
  'Show & Sell Approved',
  'Combined Total',
];
const ORDER_DETAILS_HEADERS = ['Order Date', 'Seller', 'Product', 'Qty', 'Fulfilled', 'Unit Price', 'Subtotal'];

/** The seller tab's per-scout summary display rows. */
function sellerSummaryRows(scouts: SellerScoutRow[]): (string | number)[][] {
  return scouts.map((scout) => [
    scout.sellerName,
    scout.individualOrderCount,
    scout.individualQuantity,
    formatCents(scout.individualSalesCents),
    formatCents(scout.showAndSellApprovedCents),
    formatCents(scout.combinedTotalCents),
  ]);
}

/** The seller tab's order-line detail display rows. */
function orderDetailRows(details: SellerOrderDetailRow[]): (string | number)[][] {
  return details.map((detail) => [
    detail.orderDate,
    detail.sellerName,
    detail.productName,
    detail.quantity,
    detail.fulfilledQuantity,
    formatCents(detail.pricePerUnitCents),
    formatCents(detail.subtotalCents),
  ]);
}

interface SellerReportTabProps {
  dataset: UnitCampaignDatasetInput;
  orderLines: UnitCampaignOrderLineInput[];
  onDownloadXlsx: WorkbookDownloadHandler;
}

/** Tab 1: the seller report - scout summary chips, both tables, and the exports. */
const SellerReportTab: React.FC<SellerReportTabProps> = ({ dataset, orderLines, onDownloadXlsx }) => {
  const report = buildSellerReport(dataset, orderLines);
  const stem = exportFileStem(dataset.campaignName, dataset.campaignYear);

  return (
    <Stack spacing={2}>
      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Chip label={`Individual Sales: ${formatCents(report.totals.totalIndividualSalesCents)}`} variant="outlined" />
        <Chip label={`Show & Sell Approved: ${formatCents(report.totals.totalShowAndSellCents)}`} variant="outlined" />
        <Chip label={`Grand Total: ${formatCents(report.totals.grandTotalCents)}`} variant="outlined" />
      </Stack>
      <DisplayTable
        title="Seller summaries"
        headers={SELLER_SUMMARY_HEADERS}
        rows={sellerSummaryRows(report.scouts)}
        emptyMessage="No sellers or orders yet."
        ariaLabel="Seller summaries"
      />
      <DisplayTable
        title="Order details"
        headers={ORDER_DETAILS_HEADERS}
        rows={orderDetailRows(report.orderDetails)}
        emptyMessage="No order details yet."
        ariaLabel="Order details"
      />
      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Button
          variant="outlined"
          data-testid="download-seller-csv"
          onClick={() =>
            downloadTableCsv(report.summaryTable.headers, report.summaryTable.rows, `${stem}-seller-summary.csv`)
          }
        >
          Download CSV
        </Button>
        <Button
          variant="outlined"
          data-testid="download-order-details-csv"
          onClick={() =>
            downloadTableCsv(
              report.orderDetailsTable.headers,
              report.orderDetailsTable.rows,
              `${stem}-order-details.csv`,
            )
          }
        >
          Download Order Details CSV
        </Button>
        <Button
          variant="outlined"
          data-testid="download-seller-xlsx"
          onClick={() => onDownloadXlsx(report.sheets, `${stem}-seller-report.xlsx`)}
        >
          Download XLSX
        </Button>
      </Stack>
    </Stack>
  );
};

const INVENTORY_DISPLAY_HEADERS = [
  'Product',
  'Physical',
  'Sellable',
  'Assigned',
  'Unassigned',
  'With Scout',
  'Total Unit-Owned',
  'On Order',
  'Unfulfilled Demand',
  'Uncovered We Owe',
  'Actual Demand',
];

/**
 * The inventory display headers: BOTH council-need columns stay visible
 * (SS-SM-10) and the unit's basis reading carries the "(Primary)" annotation.
 */
function inventoryDisplayHeaders(basis: CouncilNeedBasis): string[] {
  const physical = basis === 'PHYSICAL_STOCK' ? 'Physical Stock Need (Primary)' : 'Physical Stock Need';
  const afterAssignments =
    basis === 'AFTER_ASSIGNMENTS' ? 'After Assignments Need (Primary)' : 'After Assignments Need';
  return [...INVENTORY_DISPLAY_HEADERS, physical, afterAssignments];
}

/** One product's display row: every position field, quantities stay integers. */
function inventoryDisplayRows(products: InventoryProductRow[]): (string | number)[][] {
  return products.map((product) => [
    product.productName,
    product.kernelPhysicalQty,
    product.sellableKernelQty,
    product.assignedOpenQty,
    product.unassignedKernelQty,
    product.withScoutQty,
    product.totalUnitOwnedUndeliveredQty,
    product.councilOnOrderQty,
    product.unfulfilledIndividualQty,
    product.uncoveredWeOweQty,
    product.actualCouncilDemandQty,
    product.physicalStockCouncilNeed,
    product.afterAssignmentsCouncilNeed,
  ]);
}

/** The chip label naming the unit's council-need basis. */
function basisChipLabel(basis: CouncilNeedBasis): string {
  return basis === 'PHYSICAL_STOCK' ? 'Primary Basis: Physical Stock' : 'Primary Basis: After Assignments';
}

interface InventoryReportTabProps {
  dataset: UnitCampaignDatasetInput;
  onDownloadXlsx: WorkbookDownloadHandler;
}

/** Tab 2: inventory & council needs - the basis chip, both tables, exports. */
const InventoryReportTab: React.FC<InventoryReportTabProps> = ({ dataset, onDownloadXlsx }) => {
  const report = buildInventoryAndCouncilReport(dataset);
  const stem = exportFileStem(dataset.campaignName, dataset.campaignYear);

  return (
    <Stack spacing={2}>
      <Chip
        data-testid="council-need-basis-chip"
        label={basisChipLabel(report.primaryBasis)}
        color="primary"
        variant="outlined"
      />
      <DisplayTable
        title="Product inventory and council needs"
        headers={inventoryDisplayHeaders(report.primaryBasis)}
        rows={inventoryDisplayRows(report.products)}
        emptyMessage="No inventory positions yet."
        ariaLabel="Product inventory and council needs"
      />
      <DisplayTable
        title="Scout custody"
        headers={report.custodyTable.headers}
        rows={report.custodyTable.rows}
        emptyMessage="No scout custody yet."
        ariaLabel="Scout custody"
      />
      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Button
          variant="outlined"
          data-testid="download-inventory-csv"
          onClick={() =>
            downloadTableCsv(report.inventoryTable.headers, report.inventoryTable.rows, `${stem}-inventory.csv`)
          }
        >
          Download CSV
        </Button>
        <Button
          variant="outlined"
          data-testid="download-inventory-xlsx"
          onClick={() => onDownloadXlsx(report.sheets, `${stem}-inventory.xlsx`)}
        >
          Download XLSX
        </Button>
      </Stack>
    </Stack>
  );
};

const WE_OWE_DISPLAY_HEADERS = [
  'Buyer',
  'Event',
  'Product',
  'Original',
  'Fulfilled',
  'Remaining',
  'Reserved',
  'Uncovered',
  'Total Value',
  'Status',
];

/** The we-owe filter options with their display labels. */
const WE_OWE_FILTER_OPTIONS: Array<{ value: WeOweReportFilter; label: string }> = [
  { value: 'ALL', label: 'All' },
  { value: 'OPEN', label: 'Open' },
  { value: 'CLOSED', label: 'Closed' },
];

/** One obligation's display row; the value cell renders through `formatCents`. */
function weOweDisplayRows(rows: WeOweReportRow[]): (string | number)[][] {
  return rows.map((row) => [
    row.buyerName,
    row.locationName,
    row.productName,
    row.originalQty,
    row.fulfilledQty,
    row.remainingQty,
    row.reservedQty,
    row.uncoveredQty,
    formatCents(row.totalValueCents),
    row.status,
  ]);
}

interface WeOweReportTabProps {
  dataset: UnitCampaignDatasetInput;
  onDownloadXlsx: WorkbookDownloadHandler;
}

/** Tab 3: we owe - the status filter, summary chips, the obligations table, exports. */
const WeOweReportTab: React.FC<WeOweReportTabProps> = ({ dataset, onDownloadXlsx }) => {
  const [filter, setFilter] = useState<WeOweReportFilter>('ALL');
  const report = buildWeOweReport(dataset, filter);
  const stem = exportFileStem(dataset.campaignName, dataset.campaignYear);

  return (
    <Stack spacing={2}>
      <TextField
        select
        label="We Owe Status"
        size="small"
        value={filter}
        onChange={(event) => setFilter(event.target.value as WeOweReportFilter)}
      >
        {WE_OWE_FILTER_OPTIONS.map((option) => (
          <MenuItem key={option.value} value={option.value}>
            {option.label}
          </MenuItem>
        ))}
      </TextField>
      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Chip label={`Open: ${report.totals.openCount}`} variant="outlined" />
        <Chip label={`Closed: ${report.totals.closedCount}`} variant="outlined" />
        <Chip label={`Total Remaining: ${report.totals.totalRemainingQty}`} variant="outlined" />
        <Chip label={`Total Uncovered: ${report.totals.totalUncoveredQty}`} variant="outlined" />
        <Chip label={`Total Value: ${formatCents(report.totals.totalValueCents)}`} variant="outlined" />
      </Stack>
      <DisplayTable
        title="We owe obligations"
        headers={WE_OWE_DISPLAY_HEADERS}
        rows={weOweDisplayRows(report.rows)}
        emptyMessage="No We Owe obligations matching this filter."
        ariaLabel="We owe obligations"
      />
      <Stack direction="row" spacing={2} flexWrap="wrap">
        <Button
          variant="outlined"
          data-testid="download-we-owe-csv"
          onClick={() => downloadTableCsv(report.table.headers, report.table.rows, `${stem}-we-owe.csv`)}
        >
          Download CSV
        </Button>
        <Button
          variant="outlined"
          data-testid="download-we-owe-xlsx"
          onClick={() => onDownloadXlsx(report.sheets, `${stem}-we-owe.xlsx`)}
        >
          Download XLSX
        </Button>
      </Stack>
    </Stack>
  );
};

/** Renders the active tab's panel (kept outside the component to keep cyclomatic complexity low). */
function renderActiveTabContent(
  tab: UnitReportTabValue,
  dataset: UnitCampaignDatasetInput,
  orderLines: UnitCampaignOrderLineInput[],
  onDownloadXlsx: WorkbookDownloadHandler,
): React.ReactNode {
  switch (tab) {
    case 'seller':
      return <SellerReportTab dataset={dataset} orderLines={orderLines} onDownloadXlsx={onDownloadXlsx} />;
    case 'inventory':
      return <InventoryReportTab dataset={dataset} onDownloadXlsx={onDownloadXlsx} />;
    case 'we-owe':
      return <WeOweReportTab dataset={dataset} onDownloadXlsx={onDownloadXlsx} />;
    default:
      return <ShowSellReportTab dataset={dataset} onDownloadXlsx={onDownloadXlsx} />;
  }
}

/** True when the campaign opted into We Owe on any event or already carries obligations. */
function hasWeOweOptIn(dataset: UnitCampaignDatasetInput): boolean {
  return dataset.weOweObligations.length > 0 || dataset.events.some((event) => Boolean(event.weOweEnabled));
}

/**
 * The tab to render: a We Owe request the dataset no longer supports (the
 * campaign was switched mid-session and neither opted in nor carries
 * obligations) falls back to the first tab instead of rendering an empty panel.
 */
function resolveUnitReportTab(requestedTab: UnitReportTabValue, hasWeOwe: boolean): UnitReportTabValue {
  return requestedTab === 'we-owe' && !hasWeOwe ? 'show-sell' : requestedTab;
}

/** The unit report tabs over one shared campaign snapshot; We Owe renders only when the campaign opted in. */
export const UnitReportsPanel: React.FC<UnitReportsPanelProps> = ({
  dataset,
  orderLines,
  generatedAt,
  onRefresh,
  activeTab,
  onTabChange,
}) => {
  const [internalTab, setInternalTab] = useState<UnitReportTabValue>('show-sell');
  const hasWeOwe = hasWeOweOptIn(dataset);
  const tab = resolveUnitReportTab(activeTab ?? internalTab, hasWeOwe);
  const { exportError, clearExportError, downloadWorkbook } = useWorkbookDownload();

  const handleTabChange = (_event: React.SyntheticEvent, newValue: string) => {
    const nextTab = newValue as UnitReportTabValue;
    setInternalTab(nextTab);
    onTabChange?.(nextTab);
  };

  return (
    <Stack spacing={2}>
      <ReportHeaderBar
        title={`${dataset.campaignName} ${dataset.campaignYear}`}
        generatedAt={generatedAt}
        onRefresh={onRefresh}
      />
      {exportError !== null && (
        <Alert severity="error" onClose={clearExportError} data-testid="unit-xlsx-export-error">
          {exportError}
        </Alert>
      )}
      <Box sx={{ borderBottom: 1, borderColor: 'divider' }}>
        <Tabs value={tab} onChange={handleTabChange} aria-label="Unit Report Tabs">
          <Tab label="Show & Sell" value="show-sell" data-testid="unit-report-tab-show-sell" />
          <Tab label="Seller Report" value="seller" data-testid="unit-report-tab-seller" />
          <Tab label="Inventory & Council Needs" value="inventory" data-testid="unit-report-tab-inventory" />
          {hasWeOwe && <Tab label="We Owe" value="we-owe" data-testid="unit-report-tab-we-owe" />}
        </Tabs>
      </Box>
      {renderActiveTabContent(tab, dataset, orderLines, downloadWorkbook)}
    </Stack>
  );
};
