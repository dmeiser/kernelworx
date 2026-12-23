/**
 * UnitReportsPage - Generate and view shared campaign sales reports
 *
 * Provides three report views:
 * 1. Campaign Summary - Overall campaign totals
 * 2. Seller Report - Totals by seller with product breakdown
 * 3. Order Details - Each seller with all their orders
 */

import React, { useMemo, useState, useEffect, useCallback } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import {
  Box,
  Typography,
  Paper,
  Stack,
  Button,
  CircularProgress,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  MenuItem,
  Alert,
  Chip,
  Snackbar,
} from '@mui/material';
import { Download as DownloadIcon, Assessment as ReportIcon } from '@mui/icons-material';
import { PageHeader } from '../components/PageHeader';
import { useSnackbar } from '../hooks/useSnackbar';
import { LIST_MY_SHARED_CAMPAIGNS } from '../lib/graphql';
import { formatCurrency } from '../lib/api-utils';
import { centsLabel } from '../lib/finalization';
import { downloadBlob } from '../lib/reportExport';
import {
  averageSalesPerSeller,
  sharedCampaignProductNames,
  sharedCampaignScopeLabel,
  sharedCampaignTopSellers,
  sellerItemCount,
  sellerShareOfTotal,
  type SharedCampaignUnitSummary,
} from '../lib/sharedCampaignUnitSummary';
import {
  sharedCampaignRenderedTable,
  sharedCampaignReportTableDimensions,
  writeSharedCampaignWorkbook,
  type SharedCampaignReportCell,
  type SharedCampaignReportTable,
} from '../lib/sharedCampaignReportTables';
import { measureReportDimensions, reportBudgetMessage, ReportBudgetError } from '../lib/reportModel';
import { OversizeNotice } from '../components/ReportTable';
import { loadSharedCampaignUnitReport, sharedCampaignScopeOfCampaign, type SharedCampaignUnitReport } from '../lib/sharedCampaignUnitReport';
import type { GqlSharedCampaign } from '../types';

type ReportView = 'summary' | 'detailed' | 'unit';

type ColumnAlign = 'left' | 'center' | 'right';

const getActiveCampaigns = (data?: { listMySharedCampaigns: GqlSharedCampaign[] }) =>
  data?.listMySharedCampaigns?.filter((campaign) => campaign.isActive) || [];

interface CampaignSelectorProps {
  campaigns: GqlSharedCampaign[];
  selectedCode: string;
  loading: boolean;
  selectedCampaign: GqlSharedCampaign | undefined;
  onSelect: (code: string) => void;
  onGenerate: () => void;
  canGenerate: boolean;
  loadingReport: boolean;
}

const CampaignSelectorCard: React.FC<CampaignSelectorProps> = ({
  campaigns,
  selectedCode,
  loading,
  selectedCampaign,
  onSelect,
  onGenerate,
  canGenerate,
  loadingReport,
}) => {
  if (loading) {
    return (
      <CampaignSelectorShell>
        <CircularProgress />
      </CampaignSelectorShell>
    );
  }

  if (!campaigns.length) {
    return (
      <CampaignSelectorShell>
        <Alert severity="info">
          You don't have any active shared campaigns yet. Create one to start generating reports.
        </Alert>
      </CampaignSelectorShell>
    );
  }

  return (
    <CampaignSelectorShell>
      <CampaignSelectorForm
        campaigns={campaigns}
        selectedCode={selectedCode}
        selectedCampaign={selectedCampaign}
        onSelect={onSelect}
        onGenerate={onGenerate}
        canGenerate={canGenerate}
        loadingReport={loadingReport}
      />
    </CampaignSelectorShell>
  );
};

const CampaignSelectorShell: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <Paper sx={{ p: 3 }}>
    <Stack spacing={2}>
      <Typography variant="h6">Select Shared Campaign</Typography>
      {children}
    </Stack>
  </Paper>
);

const CampaignSelectorForm: React.FC<{
  campaigns: GqlSharedCampaign[];
  selectedCode: string;
  selectedCampaign: GqlSharedCampaign | undefined;
  onSelect: (code: string) => void;
  onGenerate: () => void;
  canGenerate: boolean;
  loadingReport: boolean;
}> = ({ campaigns, selectedCode, selectedCampaign, onSelect, onGenerate, canGenerate, loadingReport }) => (
  <Stack spacing={2}>
    <TextField
      select
      label="Shared Campaign"
      value={selectedCode}
      onChange={(event) => onSelect(event.target.value)}
      fullWidth
      helperText="Select a shared campaign to view its sales report"
    >
      {campaigns.map((campaign) => (
        <MenuItem key={campaign.sharedCampaignCode} value={campaign.sharedCampaignCode}>
          {campaign.unitType} {campaign.unitNumber} - {campaign.campaignName} {campaign.campaignYear} (
          {campaign.catalog?.catalogName ?? 'Unknown'}){campaign.description ? ` - ${campaign.description}` : ''}
        </MenuItem>
      ))}
    </TextField>

    {selectedCampaign ? <CampaignDetails campaign={selectedCampaign} /> : null}

    <Button
      variant="contained"
      onClick={onGenerate}
      disabled={!canGenerate || loadingReport}
      startIcon={loadingReport ? <CircularProgress size={20} /> : <ReportIcon />}
    >
      {loadingReport ? 'Generating...' : 'Generate Report'}
    </Button>
  </Stack>
);

const CampaignDetails: React.FC<{ campaign: GqlSharedCampaign }> = ({ campaign }) => (
  <Paper variant="outlined" sx={{ p: 2, bgcolor: 'grey.50' }}>
    <Typography variant="subtitle2" gutterBottom>
      Campaign Details:
    </Typography>
    <Stack spacing={0.5}>
      <Typography variant="body2">
        <strong>Unit:</strong> {campaign.unitType} {campaign.unitNumber}
      </Typography>
      <Typography variant="body2">
        <strong>Location:</strong> {campaign.city}, {campaign.state}
      </Typography>
      <Typography variant="body2">
        <strong>Campaign:</strong> {campaign.campaignName} {campaign.campaignYear}
      </Typography>
      <Typography variant="body2">
        <strong>Catalog:</strong> {campaign.catalog?.catalogName ?? 'Unknown'}
      </Typography>
    </Stack>
  </Paper>
);

const ReportSummaryChips: React.FC<{ summary: SharedCampaignUnitSummary }> = ({ summary }) => (
  <Stack direction="row" spacing={2} flexWrap="wrap">
    <Chip label={`${summary.sellers.length} Sellers`} color="primary" variant="outlined" />
    <Chip label={`${summary.totalOrders} Orders`} color="secondary" variant="outlined" />
    <Chip label={`${centsLabel(summary.totalSalesCents)} Total Sales`} color="success" variant="outlined" />
  </Stack>
);

const ReportViewSelector: React.FC<{
  view: ReportView;
  onChange: (view: ReportView) => void;
}> = ({ view, onChange }) => (
  <Stack direction="row" spacing={1} flexWrap="wrap">
    <Button variant={view === 'unit' ? 'contained' : 'outlined'} onClick={() => onChange('unit')}>
      Unit Summary
    </Button>
    <Button variant={view === 'summary' ? 'contained' : 'outlined'} onClick={() => onChange('summary')}>
      Seller Report
    </Button>
    <Button variant={view === 'detailed' ? 'contained' : 'outlined'} onClick={() => onChange('detailed')}>
      Order Details
    </Button>
  </Stack>
);

const ReportSectionFrame: React.FC<{
  title: string;
  onExport: () => void;
  children: React.ReactNode;
}> = ({ title, onExport, children }) => (
  <Paper sx={{ p: { xs: 1.5, sm: 3 } }}>
    <Box
      sx={{
        display: 'flex',
        justifyContent: 'space-between',
        alignItems: 'center',
        mb: 2,
      }}
    >
      <Typography variant="h6">{title}</Typography>
      <Button size="small" variant="outlined" startIcon={<DownloadIcon />} onClick={onExport}>
        Export to Excel
      </Button>
    </Box>
    {children}
  </Paper>
);

const screenColumnAlign = (index: number, columnCount: number, leadingColumns: number): ColumnAlign => {
  if (index < leadingColumns) return 'left';
  return index === columnCount - 1 ? 'right' : 'center';
};

const screenCellText = (cell: SharedCampaignReportCell, isMoney: boolean): React.ReactNode =>
  isMoney && typeof cell === 'number' ? formatCurrency(cell) : cell;

const LegacyScreenMatrix: React.FC<{ table: SharedCampaignReportTable; leadingColumns: number }> = ({
  table,
  leadingColumns,
}) => {
  const screen = sharedCampaignRenderedTable(table, 'screen');
  const columnCount = screen.header.length;
  return (
    <TableContainer sx={{ overflowX: 'auto' }}>
      <Table size="small">
        <TableHead>
          <TableRow sx={{ bgcolor: 'grey.100' }}>
            {screen.header.map((label, index) => (
              <TableCell
                key={`${String(index)}-${String(label)}`}
                align={screenColumnAlign(index, columnCount, leadingColumns)}
              >
                <strong>{label}</strong>
              </TableCell>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {screen.rows.map((row, rowIndex) => (
            <TableRow key={rowIndex}>
              {row.map((cell, index) => (
                <TableCell key={index} align={screenColumnAlign(index, row.length, leadingColumns)}>
                  {screenCellText(cell, index === row.length - 1)}
                </TableCell>
              ))}
            </TableRow>
          ))}
          <TableRow sx={{ bgcolor: 'grey.100' }}>
            {screen.totalsRow.map((cell, index) =>
              index > 0 && index < leadingColumns ? null : (
                <TableCell
                  key={index}
                  colSpan={index === 0 ? leadingColumns : 1}
                  align={screenColumnAlign(index, screen.totalsRow.length, leadingColumns)}
                >
                  <strong>{screenCellText(cell, index === screen.totalsRow.length - 1)}</strong>
                </TableCell>
              ),
            )}
          </TableRow>
        </TableBody>
      </Table>
    </TableContainer>
  );
};

const SellerReportSection: React.FC<{
  table: SharedCampaignReportTable;
  onExport: () => void;
}> = ({ table, onExport }) => {
  const budget = measureReportDimensions(sharedCampaignReportTableDimensions(table));
  return (
    <ReportSectionFrame title="Seller Report" onExport={onExport}>
      {budget.exceeded ? (
        <OversizeNotice caption="Seller Report" testId="seller-report" message={reportBudgetMessage(budget, 'table')} />
      ) : (
        <LegacyScreenMatrix table={table} leadingColumns={1} />
      )}
    </ReportSectionFrame>
  );
};

const OrderDetailsSection: React.FC<{
  table: SharedCampaignReportTable;
  onExport: () => void;
}> = ({ table, onExport }) => {
  const budget = measureReportDimensions(sharedCampaignReportTableDimensions(table));
  return (
    <ReportSectionFrame title="All Orders" onExport={onExport}>
      {budget.exceeded ? (
        <OversizeNotice caption="All Orders" testId="order-details" message={reportBudgetMessage(budget, 'table')} />
      ) : (
        <LegacyScreenMatrix table={table} leadingColumns={2} />
      )}
    </ReportSectionFrame>
  );
};

const UnitSummarySection: React.FC<{ summary: SharedCampaignUnitSummary }> = ({ summary }) => (
  <Paper sx={{ p: 3 }}>
    <Stack spacing={3}>
      <Typography variant="h6">Unit Overview</Typography>

      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={3}>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Total Sellers
          </Typography>
          <Typography variant="h4">{summary.sellers.length}</Typography>
        </Box>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Total Orders
          </Typography>
          <Typography variant="h4">{summary.totalOrders}</Typography>
        </Box>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Total Items
          </Typography>
          <Typography variant="h4">{summary.totalItems}</Typography>
        </Box>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Total Sales
          </Typography>
          <Typography variant="h4" color="success.main">
            {centsLabel(summary.totalSalesCents)}
          </Typography>
        </Box>
        <Box flex={1}>
          <Typography variant="body2" color="text.secondary">
            Avg per Seller
          </Typography>
          <Typography variant="h4">{formatCurrency(averageSalesPerSeller(summary))}</Typography>
        </Box>
      </Stack>

      <Typography variant="h6" sx={{ mt: 2 }}>
        Top Sellers
      </Typography>
      <TableContainer sx={{ width: '100%', overflowX: 'auto' }}>
        <Table>
          <TableHead>
            <TableRow>
              <TableCell>Rank</TableCell>
              <TableCell>Seller</TableCell>
              <TableCell align="right">Items</TableCell>
              <TableCell align="right">Sales</TableCell>
              <TableCell align="right">% of Total</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {sharedCampaignTopSellers(summary).map((seller, idx) => (
              <TableRow key={seller.profileId}>
                <TableCell>{idx + 1}</TableCell>
                <TableCell>{seller.sellerName}</TableCell>
                <TableCell align="right">{sellerItemCount(seller)}</TableCell>
                <TableCell align="right">{centsLabel(seller.totalSalesCents)}</TableCell>
                <TableCell align="right">{sellerShareOfTotal(seller, summary).toFixed(1)}%</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Stack>
  </Paper>
);

export const CampaignReportsPage: React.FC = () => {
  const {
    campaigns,
    sharedCampaignsLoading,
    selectedSharedCampaignCode,
    setSelectedSharedCampaignCode,
    selectedCampaign,
    canGenerateReport,
    loaded,
    loading,
    error,
    reportView,
    setReportView,
    handleGenerateReport,
    handleExportSellerReport,
    handleExportOrderDetails,
    snackbarMessage,
    snackbarOpen,
    snackbarKey,
    closeSnackbar,
  } = useCampaignReportState();

  return (
    <Box sx={{ p: 3 }}>
      <Stack spacing={3}>
        <PageHeader
          title="Shared Campaign Reports"
          subtitle="View aggregated sales data for all sellers in your shared campaigns"
          icon={ReportIcon}
        />

        <CampaignSelectorCard
          campaigns={campaigns}
          selectedCode={selectedSharedCampaignCode}
          loading={sharedCampaignsLoading}
          selectedCampaign={selectedCampaign}
          onSelect={setSelectedSharedCampaignCode}
          onGenerate={handleGenerateReport}
          canGenerate={canGenerateReport}
          loadingReport={loading}
        />

        {error ? <Alert severity="error">Error loading report: {error.message}</Alert> : null}

        <ReportPanels
          report={loaded}
          reportView={reportView}
          onChangeView={setReportView}
          onExportSellerReport={handleExportSellerReport}
          onExportOrderDetails={handleExportOrderDetails}
        />
      </Stack>

      <Snackbar
        key={snackbarKey}
        open={snackbarOpen}
        autoHideDuration={4000}
        onClose={closeSnackbar}
        message={snackbarMessage}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      />
    </Box>
  );
};

const useCampaignReportState = () => {
  const [reportView, setReportView] = useState<ReportView>('unit');

  const {
    campaigns,
    sharedCampaignsLoading,
    selectedSharedCampaignCode,
    setSelectedSharedCampaignCode,
    selectedCampaign,
    canGenerateReport,
  } = useSharedCampaignSelection();

  const { loaded, loading, error, refetch } = useUnitReport(selectedCampaign, canGenerateReport);

  const { message, open, key, show, close } = useSnackbar();

  const { handleGenerateReport, handleExportSellerReport, handleExportOrderDetails } = useReportActions({
    canGenerateReport,
    refetch,
    loaded,
    showSnackbar: show,
  });

  return {
    campaigns,
    sharedCampaignsLoading,
    selectedSharedCampaignCode,
    setSelectedSharedCampaignCode,
    selectedCampaign,
    canGenerateReport,
    loaded,
    loading,
    error,
    reportView,
    setReportView,
    handleGenerateReport,
    handleExportSellerReport,
    handleExportOrderDetails,
    snackbarMessage: message,
    snackbarOpen: open,
    snackbarKey: key,
    closeSnackbar: close,
  };
};

const useSharedCampaignSelection = () => {
  const [selectedSharedCampaignCode, setSelectedSharedCampaignCode] = useState<string>('');

  const { data: sharedCampaignsData, loading: sharedCampaignsLoading } = useQuery<{
    listMySharedCampaigns: GqlSharedCampaign[];
  }>(LIST_MY_SHARED_CAMPAIGNS);

  const campaigns = useMemo(() => getActiveCampaigns(sharedCampaignsData), [sharedCampaignsData]);

  useEffect(() => {
    if (campaigns.length === 1 && !selectedSharedCampaignCode) {
      setSelectedSharedCampaignCode(campaigns[0].sharedCampaignCode);
    }
  }, [campaigns, selectedSharedCampaignCode]);

  const selectedCampaign = useMemo(
    () => campaigns.find((campaign) => campaign.sharedCampaignCode === selectedSharedCampaignCode),
    [campaigns, selectedSharedCampaignCode],
  );

  return {
    campaigns,
    sharedCampaignsLoading,
    selectedSharedCampaignCode,
    setSelectedSharedCampaignCode,
    selectedCampaign,
    canGenerateReport: Boolean(selectedCampaign),
  };
};

type LoadedReportState = { scopeKey: string; report?: SharedCampaignUnitReport };

type SharedCampaignUnitReportScope = Parameters<typeof loadSharedCampaignUnitReport>[1];

const scopeFromKey = (scopeKey: string): SharedCampaignUnitReportScope | undefined =>
  scopeKey ? (JSON.parse(scopeKey) as SharedCampaignUnitReportScope) : undefined;

/** Run one scope's browser load and publish only if it was not superseded or aborted. */
const runUnitReportLoad = async (
  client: ReturnType<typeof useApolloClient>,
  scope: SharedCampaignUnitReportScope,
  scopeKey: string,
  controller: AbortController,
  setLoadedState: (state: LoadedReportState) => void,
  setLoading: (loading: boolean) => void,
  setError: (error: Error | null) => void,
): Promise<void> => {
  try {
    const next = await loadSharedCampaignUnitReport(client, scope, { signal: controller.signal });
    if (!controller.signal.aborted) setLoadedState({ scopeKey, report: next });
  } catch (cause) {
    failUnitReportLoad(cause, controller.signal, scopeKey, setLoadedState, setError);
  } finally {
    if (!controller.signal.aborted) setLoading(false);
  }
};

const failUnitReportLoad = (
  cause: unknown,
  signal: AbortSignal,
  scopeKey: string,
  setLoadedState: (state: LoadedReportState) => void,
  setError: (error: Error | null) => void,
): void => {
  if (signal.aborted) return;
  setLoadedState({ scopeKey });
  setError(cause instanceof Error ? cause : new Error('Failed to load the report.'));
};

const useUnitReport = (selectedCampaign: GqlSharedCampaign | undefined, canGenerateReport: boolean) => {
  const client = useApolloClient();
  const scopeKey = selectedCampaign ? JSON.stringify(sharedCampaignScopeOfCampaign(selectedCampaign)) : '';
  const scope = useMemo(() => scopeFromKey(scopeKey), [scopeKey]);
  // Tag the result with the scope it was assembled for: a campaign switch hides
  // the previous unit's report (and export buttons) while the new scope loads,
  // while a same-scope refetch keeps the current rows on screen.
  const [loadedState, setLoadedState] = useState<LoadedReportState>({ scopeKey: '' });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [reloadCount, setReloadCount] = useState(0);

  useEffect(() => {
    if (!canGenerateReport || !scope) {
      setLoadedState({ scopeKey: '' });
      setLoading(false);
      setError(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void runUnitReportLoad(client, scope, scopeKey, controller, setLoadedState, setLoading, setError);
    return () => controller.abort();
  }, [client, scope, scopeKey, canGenerateReport, reloadCount]);

  const loaded = loadedState.scopeKey === scopeKey ? loadedState.report : undefined;
  const refetch = useCallback(() => {
    setReloadCount((count) => count + 1);
  }, []);

  return { loaded, loading, error, refetch };
};

const createGenerateHandler = (canGenerate: boolean, refetch: () => void) => {
  if (!canGenerate) return;
  refetch();
};

/** Write one assembled legacy workbook to the browser as a download. */
const downloadSharedCampaignTable = async (table: Parameters<typeof writeSharedCampaignWorkbook>[0]) => {
  const bytes = await writeSharedCampaignWorkbook(table);
  downloadBlob(
    new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }),
    table.fileName,
  );
};

/** Surface a workbook refusal to the user: the budget message for a budget error,
 *  or the generic retry message for anything else. */
const reportDownloadFailure = (err: unknown, label: string, showSnackbar: (message: string) => void): void => {
  if (err instanceof ReportBudgetError) {
    showSnackbar(err.message);
    return;
  }
  if (import.meta.env.DEV) {
    console.error(`Failed to download ${label}:`, err);
  }
  showSnackbar('Failed to download Excel file. Please try again.');
};

const createExportSellerHandler = async (
  loaded: SharedCampaignUnitReport | undefined,
  showSnackbar: (message: string) => void,
) => {
  if (!loaded || !sharedCampaignProductNames(loaded.summary).length) return;
  try {
    await downloadSharedCampaignTable(loaded.sellerTable);
  } catch (err) {
    reportDownloadFailure(err, 'seller report', showSnackbar);
  }
};

const createExportOrderHandler = async (loaded: SharedCampaignUnitReport, showSnackbar: (message: string) => void) => {
  try {
    await downloadSharedCampaignTable(loaded.orderTable);
  } catch (err) {
    reportDownloadFailure(err, 'order details', showSnackbar);
  }
};

const useReportActions = ({
  canGenerateReport,
  refetch,
  loaded,
  showSnackbar,
}: {
  canGenerateReport: boolean;
  refetch: () => void;
  loaded: SharedCampaignUnitReport | undefined;
  showSnackbar: (message: string) => void;
}) => {
  const handleGenerateReport = useCallback(
    () => createGenerateHandler(canGenerateReport, refetch),
    [canGenerateReport, refetch],
  );

  const handleExportSellerReport = useCallback(() => {
    void createExportSellerHandler(loaded, showSnackbar);
  }, [loaded, showSnackbar]);

  const handleExportOrderDetails = useCallback(() => {
    if (!loaded || !sharedCampaignProductNames(loaded.summary).length || !loaded.orderTable.rows.length) return;
    void createExportOrderHandler(loaded, showSnackbar);
  }, [loaded, showSnackbar]);

  return {
    handleGenerateReport,
    handleExportSellerReport,
    handleExportOrderDetails,
  };
};

const ReportPanels: React.FC<{
  report?: SharedCampaignUnitReport;
  reportView: ReportView;
  onChangeView: (view: ReportView) => void;
  onExportSellerReport: () => void;
  onExportOrderDetails: () => void;
}> = ({ report, reportView, onChangeView, onExportSellerReport, onExportOrderDetails }) => {
  if (!report) return null;

  const { summary } = report;
  const hasSellers = summary.sellers.length > 0;

  return (
    <>
      <ReportHeaderCard summary={summary} hasSellers={hasSellers} />
      {hasSellers ? (
        <ReportViewContent
          summary={summary}
          sellerTable={report.sellerTable}
          orderTable={report.orderTable}
          reportView={reportView}
          onChangeView={onChangeView}
          onExportSellerReport={onExportSellerReport}
          onExportOrderDetails={onExportOrderDetails}
        />
      ) : null}
    </>
  );
};

const ReportHeaderCard: React.FC<{
  summary: SharedCampaignUnitSummary;
  hasSellers: boolean;
}> = ({ summary, hasSellers }) => (
  <Paper sx={{ p: 3 }}>
    <Stack spacing={2}>
      <Typography variant="h5" sx={{ wordBreak: 'break-word' }}>
        {sharedCampaignScopeLabel(summary)}
      </Typography>
      <ReportSummaryChips summary={summary} />
      {!hasSellers && (
        <Alert severity="info">
          No sales data found for this unit in {summary.campaignYear}. Make sure sellers have set their unit type and
          number on their profiles.
        </Alert>
      )}
    </Stack>
  </Paper>
);

const ReportViewContent: React.FC<{
  summary: SharedCampaignUnitSummary;
  sellerTable: SharedCampaignReportTable;
  orderTable: SharedCampaignReportTable;
  reportView: ReportView;
  onChangeView: (view: ReportView) => void;
  onExportSellerReport: () => void;
  onExportOrderDetails: () => void;
}> = ({ summary, sellerTable, orderTable, reportView, onChangeView, onExportSellerReport, onExportOrderDetails }) => {
  const viewContent: Record<ReportView, React.ReactNode> = {
    summary: <SellerReportSection table={sellerTable} onExport={onExportSellerReport} />,
    detailed: <OrderDetailsSection table={orderTable} onExport={onExportOrderDetails} />,
    unit: <UnitSummarySection summary={summary} />,
  };

  return (
    <>
      <ReportViewSelector view={reportView} onChange={onChangeView} />
      {viewContent[reportView]}
    </>
  );
};
