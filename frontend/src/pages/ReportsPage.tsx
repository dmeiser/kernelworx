import React, { useEffect, useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useApolloClient } from '@apollo/client/react';
import {
  Alert,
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
  useMediaQuery,
  useTheme,
  Snackbar,
} from '@mui/material';
import {
  Download as DownloadIcon,
  ExpandMore as ExpandMoreIcon,
  ExpandLess as ExpandLessIcon,
} from '@mui/icons-material';
import { ensureCampaignId, ensureProfileId } from '../lib/ids';
import { loadReportDataset } from '../lib/reportLoader';
import {
  sharedCampaignOrderFetcher,
  normalizeSharedCampaignOrder,
  type SharedCampaignAddress,
  type SharedCampaignOrder,
  type SharedCampaignOrderRow,
} from '../lib/sharedCampaignReportLoader';
import { assertSharedCampaignsReadable } from '../lib/sharedCampaignAccessRecheck';
import { OversizeNotice } from '../components/ReportTable';
import { ReportBudgetError, reportBudgetMessage } from '../lib/reportModel';
import {
  CAMPAIGN_ORDER_LEADING,
  campaignOrderScreenBudget,
  campaignOrderScreenQuantity,
  campaignOrderScreenTotal,
  campaignOrderTable,
  downloadCampaignOrderTableCsv,
  downloadCampaignOrderTableWorkbook,
  type CampaignOrderRowView,
  type CampaignOrderTable,
} from '../lib/campaignOrderReport';
import type { ApolloClient } from '@apollo/client';
import { useSnackbar } from '../hooks/useSnackbar';

const formatCityStateZip = (address: SharedCampaignAddress | null): string =>
  [address?.city, address?.state, address?.zipCode].filter(Boolean).join(' ');

const hasAddressContent = (street: boolean, cityStateZip: string): boolean => street || Boolean(cityStateZip);

const CustomerAddressCell: React.FC<{
  address: SharedCampaignAddress | null;
}> = ({ address }) => {
  if (!address) return <>-</>;

  const cityStateZip = formatCityStateZip(address);
  const hasStreet = Boolean(address.street);

  if (!hasAddressContent(hasStreet, cityStateZip)) return <>-</>;

  return (
    <Box sx={{ fontSize: '0.875rem' }}>
      {hasStreet && <div>{address.street}</div>}
      {cityStateZip && <div>{cityStateZip}</div>}
    </Box>
  );
};

const decodeUrlParam = (encoded: string | undefined): string => (encoded ? decodeURIComponent(encoded) : '');

interface OrderLoadState {
  loading: boolean;
  error: string | null;
  orders: SharedCampaignOrder[];
}

const loadingState: OrderLoadState = { loading: true, error: null, orders: [] };

const loadFailureMessage = (error: unknown): string =>
  error instanceof Error && error.message ? error.message : 'The orders for this campaign could not be loaded.';

const useCampaignOrders = (dbCampaignId: string | null, profileId: string): OrderLoadState => {
  const client = useApolloClient();
  const [state, setState] = useState<OrderLoadState>(loadingState);

  useEffect(() => {
    if (!dbCampaignId) {
      setState({ loading: false, error: null, orders: [] });
      return;
    }
    const controller = new AbortController();
    setState(loadingState);
    // walkCampaignOrders resolves failures (including aborts) into state; ignore results from aborted
    // walks so a superseded campaign cannot overwrite the current campaign's state.
    void walkCampaignOrders(client, dbCampaignId, profileId, controller.signal).then((next) => {
      if (!controller.signal.aborted) setState(next);
    });
    return () => controller.abort();
  }, [client, dbCampaignId, profileId]);

  return state;
};

async function walkCampaignOrders(
  client: ApolloClient,
  campaignId: string,
  profileId: string,
  signal: AbortSignal,
): Promise<OrderLoadState> {
  try {
    const dataset = await loadReportDataset<SharedCampaignOrderRow>(sharedCampaignOrderFetcher(client, campaignId, signal), {
      signal,
      identity: (row) => String(row.orderId),
    });
    // A revoked share returns an empty terminal page; recheck getCampaign's strongly consistent share check after
    // the walk so a mid-walk revocation cannot publish earlier pages.
    await assertSharedCampaignsReadable(client, [{ campaignId, profileId }], signal);
    return { loading: false, error: null, orders: dataset.rows.map(normalizeSharedCampaignOrder) };
  } catch (error) {
    return { loading: false, error: loadFailureMessage(error), orders: [] };
  }
}

const OrderTableContent: React.FC<{
  loading: boolean;
  table: CampaignOrderTable;
}> = ({ loading, table }) => {
  if (loading) {
    return (
      <Box display="flex" justifyContent="center" py={4}>
        <CircularProgress />
      </Box>
    );
  }

  if (table.views.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No orders found for this campaign.
      </Typography>
    );
  }

  const budget = campaignOrderScreenBudget(table);
  if (budget.exceeded) {
    return (
      <OversizeNotice
        caption="Campaign orders"
        testId="campaign-orders"
        message={reportBudgetMessage(budget, 'table')}
      />
    );
  }

  return (
    <TableContainer sx={{ overflowX: 'auto' }}>
      <Table size="small">
        <TableHead>
          <TableRow sx={{ bgcolor: 'grey.100' }}>
            {table.screenHeader.map((label, index) => (
              <TableCell key={`${label}-${index}`} align={headerAlign(index, table.screenHeader.length)}>
                <strong>{label}</strong>
              </TableCell>
            ))}
          </TableRow>
        </TableHead>
        <TableBody>
          {table.views.map((row) => (
            <OrderRow key={row.orderId} row={row} productNames={table.productNames} />
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
};

const headerAlign = (index: number, columnCount: number): 'left' | 'center' | 'right' => {
  if (index === columnCount - 1) return 'right';
  return index >= CAMPAIGN_ORDER_LEADING.length ? 'center' : 'left';
};

const OrderRow: React.FC<{ row: CampaignOrderRowView; productNames: string[] }> = ({ row, productNames }) => (
  <TableRow>
    <TableCell>{row.customerName}</TableCell>
    <TableCell>{row.screenPhone}</TableCell>
    <TableCell>
      <CustomerAddressCell address={row.address} />
    </TableCell>
    {row.quantities.map((quantity, index) => (
      <TableCell key={productNames[index]} align="center">
        {campaignOrderScreenQuantity(quantity)}
      </TableCell>
    ))}
    <TableCell align="right" sx={{ fontWeight: 'bold' }}>
      {campaignOrderScreenTotal(row.totalDollars)}
    </TableCell>
  </TableRow>
);

const DownloadButtons: React.FC<{ table: CampaignOrderTable }> = ({ table }) => {
  const {
    message: snackbarMessage,
    open: snackbarOpen,
    key: snackbarKey,
    show: showSnackbar,
    close: closeSnackbar,
  } = useSnackbar();

  if (table.views.length === 0) return null;

  const handleDownloadXLSX = async () => {
    try {
      await downloadCampaignOrderTableWorkbook(table);
    } catch (err) {
      if (err instanceof ReportBudgetError) {
        showSnackbar(err.message);
        return;
      }
      if (import.meta.env.DEV) {
        console.error('Failed to download XLSX:', err);
      }
      showSnackbar('Failed to download Excel file. Please try again.');
    }
  };

  const handleDownloadCsv = () => {
    try {
      downloadCampaignOrderTableCsv(table);
    } catch (err) {
      if (err instanceof ReportBudgetError) {
        showSnackbar(err.message);
        return;
      }
      if (import.meta.env.DEV) {
        console.error('Failed to download CSV:', err);
      }
      showSnackbar('Failed to download CSV file. Please try again.');
    }
  };

  return (
    <Stack direction="row" spacing={1} flexWrap="wrap">
      <Button
        size="small"
        startIcon={<DownloadIcon />}
        onClick={handleDownloadCsv}
        variant="outlined"
      >
        CSV
      </Button>
      <Button
        size="small"
        startIcon={<DownloadIcon />}
        onClick={() => {
          void handleDownloadXLSX();
        }}
        variant="outlined"
      >
        XLSX
      </Button>
      <Snackbar
        key={snackbarKey}
        open={snackbarOpen}
        autoHideDuration={4000}
        onClose={closeSnackbar}
        message={snackbarMessage}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      />
    </Stack>
  );
};

const MobileWarning: React.FC<{ show: boolean }> = ({ show }) => {
  if (!show) return null;
  return (
    <Box
      mb={3}
      sx={{
        p: { xs: 1, sm: 2 },
        bgcolor: 'info.light',
        borderRadius: 1,
      }}
    >
      <Typography variant="body2" color="info.main">
        💡 <strong>Note:</strong> The order table below is designed for desktop viewing. For the best experience viewing
        and editing detailed order data, please use a larger screen.
      </Typography>
    </Box>
  );
};

const OrderTableCard: React.FC<{
  isMobile: boolean;
  ordersLoading: boolean;
  ordersError: string | null;
  table: CampaignOrderTable;
}> = ({ isMobile, ordersLoading, ordersError, table }) => {
  const [aboutExpanded, setAboutExpanded] = React.useState(!isMobile);

  React.useEffect(() => {
    setAboutExpanded(!isMobile);
  }, [isMobile]);

  return (
    <Box mb={3}>
      <Button
        onClick={() => setAboutExpanded(!aboutExpanded)}
        startIcon={aboutExpanded ? <ExpandLessIcon /> : <ExpandMoreIcon />}
        sx={{ mb: 1 }}
        size="small"
      >
        {aboutExpanded ? 'Hide Order Table' : 'Show Order Table'}
      </Button>
      {aboutExpanded && (
        <Box sx={{ width: '100%', overflowX: 'auto' }}>
          <Paper sx={{ p: { xs: 1.5, sm: 3 }, mt: 3 }}>
            <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1} mb={2}>
              <Typography variant="h6">All Orders</Typography>
              <DownloadButtons table={table} />
            </Stack>

            {ordersError ? null : <OrderTableContent loading={ordersLoading} table={table} />}
          </Paper>
        </Box>
      )}
    </Box>
  );
};

export const ReportsPage: React.FC = () => {
  const { profileId: routeProfileId, campaignId: encodedCampaignId } = useParams<{ profileId?: string; campaignId: string }>();
  const campaignId = decodeUrlParam(encodedCampaignId);
  const dbCampaignId = ensureCampaignId(campaignId);
  const profileId = ensureProfileId(decodeUrlParam(routeProfileId)) ?? '';
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));

  const { loading: ordersLoading, error: ordersError, orders } = useCampaignOrders(dbCampaignId, profileId);
  // One assembly for the table, the CSV and the workbook, so the three cannot disagree.
  // Legacy download names use the unprefixed URL campaignId, not the prefixed dbCampaignId used for data reads.
  const table = useMemo(() => campaignOrderTable(orders, campaignId), [orders, campaignId]);

  return (
    <Box sx={{ width: '100%' }}>
      <Typography variant="h5" gutterBottom>
        Reports & Exports
      </Typography>

      <Paper
        sx={{
          p: { xs: 1, sm: 3 },
          mb: 3,
        }}
      >
        <Typography variant="h6" gutterBottom>
          About Reports
        </Typography>
        <Box
          component="ul"
          sx={{
            m: 0,
            pl: { xs: 2.5, sm: 3 },
            '& li': {
              typography: 'body2',
              mb: 1,
            },
          }}
        >
          <li>
            <strong>Excel (XLSX):</strong> Formatted spreadsheet with product columns, suitable for further analysis and
            pivot tables.
          </li>
          <li>
            <strong>CSV:</strong> Plain text file, compatible with all spreadsheet programs and databases.
          </li>
        </Box>
      </Paper>

      {ordersError ? (
        <Alert severity="error" sx={{ mb: 3 }}>
          {ordersError}
        </Alert>
      ) : null}

      <MobileWarning show={isMobile} />

      <OrderTableCard
        isMobile={isMobile}
        ordersLoading={ordersLoading}
        ordersError={ordersError}
        table={table}
      />
    </Box>
  );
};
