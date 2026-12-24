import React from 'react';
import { Box, Typography, Paper, Stack, Button, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Alert, Chip } from '@mui/material';
import { Download as DownloadIcon } from '@mui/icons-material';
import { formatCurrency } from '../lib/api-utils';
import { centsLabel } from '../lib/finalization';
import { averageSalesPerSeller, sharedCampaignScopeLabel, sharedCampaignTopSellers, sellerItemCount, sellerShareOfTotal } from '../lib/sharedCampaignUnitSummary';
import type { SharedCampaignUnitSummary } from '../lib/sharedCampaignUnitSummary';
import { sharedCampaignRenderedTable, sharedCampaignReportTableDimensions } from '../lib/sharedCampaignReportTables';
import type { SharedCampaignReportTable } from '../lib/sharedCampaignReportTables';
import { measureReportDimensions, reportBudgetMessage } from '../lib/reportModel';
import { OversizeNotice } from '../components/ReportTable';
import type { SharedCampaignUnitReport } from '../lib/sharedCampaignUnitReport';

import { screenCellText, screenColumnAlign } from './campaignReportModel';
import type { ReportView } from './campaignReportModel';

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

export const ReportPanels: React.FC<{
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
