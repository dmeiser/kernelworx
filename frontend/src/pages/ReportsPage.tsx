/**
 * ReportsPage - the parent-friendly campaign report.
 *
 * Two surfaces on one screen: EVERY customer order (Name, Phone, Address,
 * per-product quantities, Total) with CSV/XLSX exports, and — when the
 * campaign is joined to a Unit Campaign — the participant-safe Unit Show &
 * Sell Breakdown (approved credits, pending hours, custody scopes, event
 * commitments with .ics downloads) built from SCOUT_CAMPAIGN_DATASET.
 *
 * SECURITY INVARIANT: the Show & Sell surfaces carry ZERO finalization IDs
 * (SEC-PARTICIPANT-PROJECTION) — the dataset and every exported sheet are
 * participant-safe by construction. The customer orders table never hides
 * behind a failed credits load: a dataset error surfaces as a quiet warning
 * while the orders remain visible and exportable.
 *
 * Money is integer cents everywhere; every money cell renders through
 * `formatCents`, so the screen, the CSV, and the XLSX carry identical
 * amounts.
 */

import React from 'react';
import { useParams } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Snackbar,
  Typography,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import { Download as DownloadIcon, Refresh as RefreshIcon } from '@mui/icons-material';
import { SCOUT_CAMPAIGN_DATASET } from '../lib/reportingGraphql';
import { ensureCampaignId, ensureProfileId } from '../lib/ids';
import { buildOrdersWorkbookSheet, downloadAsCSV, downloadAsXLSX, downloadWorkbookXlsx } from '../lib/reportExport';
import { buildScoutCampaignReport } from '../lib/reports';
import { ScoutUnitBreakdown } from '../components/reports/ScoutReportPanel';
import { formatPhoneNumber } from '../lib/api-utils';
import { formatCents } from '../lib/money';
import { useSnackbar } from '../hooks/useSnackbar';
import { useCampaignOrders } from '../hooks/useCampaignOrders';
import type { GqlOrder } from '../types';
import type { GqlScoutCampaignDatasetQuery } from '../types/graphql-generated';
import type {
  ScoutCampaignDatasetInput,
  ScoutCampaignReport,
  ScoutCampaignSummary,
  ScoutOrderInput,
  ScoutOrderLineInput,
} from '../lib/reports';

// Helper to format city/state/zip into a single string
const formatCityStateZip = (address: GqlOrder['customerAddress']): string =>
  [address?.city, address?.state, address?.zipCode].filter(Boolean).join(' ');

// Helper to check if address has displayable content
const hasAddressContent = (street: boolean, cityStateZip: string): boolean => street || Boolean(cityStateZip);

// Helper component to render customer address
const CustomerAddressCell: React.FC<{
  address: GqlOrder['customerAddress'];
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

// Helper to safely decode URL component
const decodeUrlParam = (encoded: string | undefined): string => (encoded ? decodeURIComponent(encoded) : '');

/** The route's optional profile param as a DB-prefixed id (null when absent). */
const dbProfileIdFromParam = (encoded: string | undefined): string | null =>
  encoded === undefined ? null : ensureProfileId(decodeUrlParam(encoded));

/** Filesystem-safe stem for this page's workbook export filename. */
const workbookFileStem = (campaignName: string, campaignYear: number): string =>
  `${campaignName}-${campaignYear}`.replace(/\s+/g, '-');

/** The resolved participant-safe dataset (null until it loads, or when the query is skipped). */
const scoutDatasetOf = (data: GqlScoutCampaignDatasetQuery | undefined): ScoutCampaignDatasetInput | null =>
  data?.scoutCampaignDataset ?? null;

/** The Show & Sell credit numbers for the summary strip, zeroed when no summary is loaded. */
const scoutCreditNumbers = (summary: ScoutCampaignSummary | null | undefined) => ({
  approvedCredits: summary?.approvedCredits ?? [],
  approvedCreditTotalCents: summary?.approvedCreditTotalCents ?? 0,
});

/** One order line as the participant-safe scout report's structural input. */
const toScoutOrderLineInput = (lineItem: GqlOrder['lineItems'][number]): ScoutOrderLineInput => ({
  productId: lineItem.productId,
  productName: lineItem.productName,
  quantity: lineItem.quantity,
  pricePerUnitCents: lineItem.pricePerUnitCents,
  subtotalCents: lineItem.subtotalCents,
  fulfilledQuantity: lineItem.fulfilledQuantity ?? 0,
});

/** One customer order as the participant-safe scout report's structural input. */
const toScoutOrderInput = (order: GqlOrder): ScoutOrderInput => ({
  orderId: order.orderId,
  orderDate: order.orderDate,
  status: order.status ?? undefined,
  totalAmountCents: order.totalAmountCents,
  lineItems: order.lineItems.map(toScoutOrderLineInput),
});

/** The campaign's customer orders as the scout report builder's structural inputs. */
const mapOrdersToScoutOrderInputs = (orders: GqlOrder[]): ScoutOrderInput[] => orders.map(toScoutOrderInput);

/**
 * The raw participant-safe scout dataset query for the route's profile +
 * campaign, skipped when either param is absent (a minimal
 * `/reports/:campaignId` route simply has no unit context to load).
 */
const useScoutCampaignDatasetQuery = (dbProfileId: string | null, dbCampaignId: string | null) =>
  useQuery<GqlScoutCampaignDatasetQuery>(SCOUT_CAMPAIGN_DATASET, {
    variables: { campaignId: dbCampaignId ?? '' },
    skip: !dbProfileId || !dbCampaignId,
    fetchPolicy: 'network-only',
  });

// Helper to get all unique products from orders
const getAllProducts = (orders: GqlOrder[]): string[] =>
  Array.from(new Set(orders.flatMap((order) => order.lineItems.map((item) => item.productName)))).sort();

/** One order's total quantity for one product (0 when the order has no such line). */
const quantityOfProduct = (order: GqlOrder, product: string): number =>
  order.lineItems
    .filter((lineItem) => lineItem.productName === product)
    .reduce((sum, lineItem) => sum + lineItem.quantity, 0);

/** Per-product quantity totals across every order, for the subtotal footer row. */
const getProductTotals = (orders: GqlOrder[], allProducts: string[]): number[] =>
  allProducts.map((product) => orders.reduce((sum, order) => sum + quantityOfProduct(order, product), 0));

// Helper component for order table content
const OrderTableContent: React.FC<{
  orders: GqlOrder[];
  ordersLoading: boolean;
  hasError: boolean;
  subtotalCents: number;
}> = ({ orders, ordersLoading, hasError, subtotalCents }) => {
  if (ordersLoading) {
    return (
      <Box display="flex" justifyContent="center" py={4}>
        <CircularProgress />
      </Box>
    );
  }

  if (hasError) {
    return null;
  }

  if (orders.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No orders found for this campaign.
      </Typography>
    );
  }

  const allProducts = getAllProducts(orders);
  const productTotals = getProductTotals(orders, allProducts);

  return (
    <TableContainer sx={{ overflowX: 'auto' }}>
      <Table size="small" aria-label="Customer orders">
        <TableHead>
          <TableRow sx={{ bgcolor: 'grey.100' }}>
            <TableCell>
              <strong>Name</strong>
            </TableCell>
            <TableCell>
              <strong>Phone</strong>
            </TableCell>
            <TableCell>
              <strong>Address</strong>
            </TableCell>
            {allProducts.map((product) => (
              <TableCell key={product} align="center">
                <strong>{product}</strong>
              </TableCell>
            ))}
            <TableCell align="right">
              <strong>Total</strong>
            </TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {orders.map((order) => (
            <OrderRow key={order.orderId} order={order} allProducts={allProducts} />
          ))}
          <TableRow>
            <TableCell colSpan={3}>
              <strong>Orders Subtotal</strong>
            </TableCell>
            {productTotals.map((quantity, index) => (
              <TableCell key={allProducts[index]} align="center">
                <strong>{quantity}</strong>
              </TableCell>
            ))}
            <TableCell align="right">
              <strong>{formatCents(subtotalCents)}</strong>
            </TableCell>
          </TableRow>
        </TableBody>
      </Table>
    </TableContainer>
  );
};

// Helper component for single order row
const OrderRow: React.FC<{ order: GqlOrder; allProducts: string[] }> = ({ order, allProducts }) => (
  <TableRow>
    <TableCell>{order.customerName}</TableCell>
    <TableCell>{formatPhoneNumber(order.customerPhone ?? undefined)}</TableCell>
    <TableCell>
      <CustomerAddressCell address={order.customerAddress} />
    </TableCell>
    {allProducts.map((product) => {
      const totalQuantity = quantityOfProduct(order, product);
      return (
        <TableCell key={product} align="center">
          {totalQuantity > 0 ? totalQuantity : '-'}
        </TableCell>
      );
    })}
    <TableCell align="right" sx={{ fontWeight: 'bold' }}>
      {formatCents(order.totalAmountCents)}
    </TableCell>
  </TableRow>
);

/** Runs the XLSX export: the multi-sheet scout workbook when a dataset is loaded, else the orders-only workbook. */
async function runXlsxExport(
  orders: GqlOrder[],
  campaignId: string,
  scoutReport: ScoutCampaignReport | null,
): Promise<void> {
  if (scoutReport !== null) {
    const stem = workbookFileStem(scoutReport.summary.campaignName, scoutReport.summary.campaignYear);
    await downloadWorkbookXlsx(
      [buildOrdersWorkbookSheet(orders), ...scoutReport.sheets],
      `${stem}-scout-report.xlsx`,
    );
    return;
  }
  await downloadAsXLSX(orders, campaignId);
}

/**
 * Which export buttons a campaign may show. Exports appear only once the
 * orders walk has settled cleanly (`ordersReady`), so a click can never export
 * an empty or partial order set. XLSX also waits for the scout dataset: a
 * joined campaign must never silently downgrade to the single-sheet
 * orders-only workbook while its dataset is still in flight. A scout with
 * Show & Sell credits and zero door-to-door orders can still download their
 * workbook; CSV is orders-only and hides with no orders.
 */
function orderExportVisibility(
  ordersReady: boolean,
  scoutDatasetLoading: boolean,
  orderCount: number,
  isJoined: boolean,
): { showCsv: boolean; showXlsx: boolean } {
  if (!ordersReady) {
    return { showCsv: false, showXlsx: false };
  }
  const showXlsx = !scoutDatasetLoading && (orderCount > 0 || isJoined);
  return { showCsv: orderCount > 0, showXlsx };
}

interface OrderDownloadButtonsProps {
  orders: GqlOrder[];
  campaignId: string;
  scoutReport: ScoutCampaignReport | null;
  isJoined: boolean;
  ordersLoading: boolean;
  ordersErrored: boolean;
  scoutDatasetLoading: boolean;
}

// Helper component for download buttons
const OrderDownloadButtons: React.FC<OrderDownloadButtonsProps> = ({
  orders,
  campaignId,
  scoutReport,
  isJoined,
  ordersLoading,
  ordersErrored,
  scoutDatasetLoading,
}) => {
  const {
    message: snackbarMessage,
    open: snackbarOpen,
    key: snackbarKey,
    show: showSnackbar,
    close: closeSnackbar,
  } = useSnackbar();

  const ordersReady = !ordersLoading && !ordersErrored;
  const { showCsv, showXlsx } = orderExportVisibility(ordersReady, scoutDatasetLoading, orders.length, isJoined);

  const handleDownloadXLSX = () => {
    void runXlsxExport(orders, campaignId, scoutReport).catch((err: unknown) => {
      if (import.meta.env.DEV) {
        console.error('Failed to download XLSX:', err);
      }
      showSnackbar('Failed to download Excel file. Please try again.');
    });
  };

  return (
    <Stack direction="row" spacing={1} flexWrap="wrap">
      {showCsv && (
        <Button
          size="small"
          startIcon={<DownloadIcon />}
          data-testid="download-scout-csv"
          onClick={() => downloadAsCSV(orders, campaignId)}
          variant="outlined"
        >
          Download CSV
        </Button>
      )}
      {showXlsx && (
        <Button
          size="small"
          startIcon={<DownloadIcon />}
          data-testid="download-scout-xlsx"
          onClick={handleDownloadXLSX}
          variant="outlined"
        >
          Download XLSX
        </Button>
      )}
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

// Helper component for mobile warning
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

interface KpiCardProps {
  label: string;
  value: string;
  detail: string;
  highlighted?: boolean;
}

/** One summary-strip card; `highlighted` draws the primary border on the combined total. */
const KpiCard: React.FC<KpiCardProps> = ({ label, value, detail, highlighted = false }) => (
  <Paper
    variant="outlined"
    sx={{ p: 2, borderColor: highlighted ? 'primary.main' : 'divider', borderWidth: highlighted ? 2 : 1 }}
  >
    <Typography variant="body2" color="text.secondary">
      {label}
    </Typography>
    <Typography variant="h5">{value}</Typography>
    <Typography variant="body2" color="text.secondary">
      {detail}
    </Typography>
  </Paper>
);

/** The "N orders · M items" detail line under an orders card. */
const ordersDetail = (orderCount: number, itemTotal: number): string =>
  `${orderCount} ${orderCount === 1 ? 'order' : 'orders'} · ${itemTotal} ${itemTotal === 1 ? 'item' : 'items'}`;

/** The "N finalized booths · M min" detail line under the credits card. */
const creditsDetail = (creditCount: number, minutes: number): string =>
  `${creditCount} finalized ${creditCount === 1 ? 'booth' : 'booths'} · ${minutes} min`;

interface SummaryStripProps {
  isJoined: boolean;
  orderCount: number;
  itemTotal: number;
  individualSalesCents: number;
  summary?: ScoutCampaignSummary | null;
  ordersLoading: boolean;
  ordersErrored: boolean;
}

/**
 * The top summary strip: a joined campaign gets the three reconciled KPI
 * cards (Individual Orders, Show & Sell Credits, highlighted Scout Campaign
 * Total) plus the exact-number chips; anything else gets the compact
 * Individual Orders card with zero Show & Sell clutter. While `ordersLoading`
 * (the orders walk OR the scout dataset — the caller ORs them, because the
 * joined strip's credit numbers need the dataset too) is in flight, or the
 * orders walk has failed, it renders nothing — an authoritative `$0.00` /
 * `0 orders · 0 items` would misrepresent a campaign whose numbers have not
 * loaded (the table area already shows the spinner or the error alert).
 */
const SummaryStrip: React.FC<SummaryStripProps> = ({
  isJoined,
  orderCount,
  itemTotal,
  individualSalesCents,
  summary,
  ordersLoading,
  ordersErrored,
}) => {
  if (ordersLoading || ordersErrored) {
    return null;
  }

  const { approvedCredits, approvedCreditTotalCents } = scoutCreditNumbers(summary);
  const approvedCreditMinutes = approvedCredits.reduce((sum, credit) => sum + credit.actualMinutes, 0);

  if (!isJoined) {
    return (
      <Box sx={{ mb: 3 }}>
        <KpiCard
          label="Individual Orders"
          value={formatCents(individualSalesCents)}
          detail={ordersDetail(orderCount, itemTotal)}
        />
      </Box>
    );
  }

  const combinedCents = individualSalesCents + approvedCreditTotalCents;

  return (
    <>
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(3, 1fr)' }, gap: 2, mb: 2 }}>
        <KpiCard
          label="Individual Orders"
          value={formatCents(individualSalesCents)}
          detail={ordersDetail(orderCount, itemTotal)}
        />
        <KpiCard
          label="Show & Sell Credits"
          value={formatCents(approvedCreditTotalCents)}
          detail={creditsDetail(approvedCredits.length, approvedCreditMinutes)}
        />
        <KpiCard
          label="Scout Campaign Total"
          value={formatCents(combinedCents)}
          detail="Orders + Approved Show & Sell"
          highlighted
        />
      </Box>
      <Stack direction="row" spacing={1} flexWrap="wrap" mb={3}>
        <Chip label={`Individual Sales: ${formatCents(individualSalesCents)}`} variant="outlined" />
        <Chip label={`Approved Show & Sell Credits: ${formatCents(approvedCreditTotalCents)}`} variant="outlined" />
        <Chip label={`Combined Total: ${formatCents(combinedCents)}`} variant="outlined" />
      </Stack>
    </>
  );
};

/** The error shape the scout dataset query surfaces (Apollo v4's ErrorLike). */
type ScoutDatasetError = ReturnType<typeof useScoutCampaignDatasetQuery>['error'];

interface ScoutDatasetAlertProps {
  profileId: string | null;
  error: ScoutDatasetError | undefined;
  onRetry: () => void;
}

/**
 * Surfaces a failed participant-safe dataset load WITHOUT hiding the parent's
 * orders: the orders table stays visible and exportable, and the quiet
 * warning only ever speaks about the Show & Sell credits section. Its Retry
 * action re-runs the refresh so a first-load dataset failure is recoverable
 * right from the alert.
 */
const ScoutDatasetAlert: React.FC<ScoutDatasetAlertProps> = ({ profileId, error, onRetry }) => {
  if (profileId === null || error === undefined) {
    return null;
  }
  return (
    <Alert
      severity="warning"
      sx={{ mb: 2 }}
      data-testid="scout-dataset-error"
      action={
        <Button color="inherit" size="small" onClick={onRetry} data-testid="scout-dataset-retry">
          Retry
        </Button>
      }
    >
      Show &amp; Sell credits could not be loaded — your customer orders below are unaffected. ({error.message})
    </Alert>
  );
};

interface UnitBreakdownCardProps {
  isJoined: boolean;
  dataset: ScoutCampaignDatasetInput | null;
  report: ScoutCampaignReport | null;
}

/**
 * The Unit Show & Sell Breakdown card — rendered ONLY for a joined campaign
 * with a loaded participant-safe dataset. Every table, the .ics downloads,
 * and the exported sheets carry ZERO finalization IDs. Refreshing lives on the
 * All Customer Orders card header so every campaign — joined or not — has one.
 */
const UnitBreakdownCard: React.FC<UnitBreakdownCardProps> = ({ isJoined, dataset, report }) => {
  if (!isJoined || dataset === null || report === null) {
    return null;
  }
  return (
    <Paper sx={{ p: { xs: 1.5, sm: 3 } }}>
      <Typography variant="h6" sx={{ mb: 2 }}>
        Unit Show & Sell Breakdown
      </Typography>
      <ScoutUnitBreakdown dataset={dataset} report={report} showBoothSheetLink />
    </Paper>
  );
};

export const ReportsPage: React.FC = () => {
  const { profileId: encodedProfileId, campaignId: encodedCampaignId } = useParams<{
    profileId?: string;
    campaignId: string;
  }>();
  const dbProfileId = dbProfileIdFromParam(encodedProfileId);
  const dbCampaignId = ensureCampaignId(decodeUrlParam(encodedCampaignId));
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));
  const [reloadToken, setReloadToken] = React.useState(0);

  const { orders, loading: ordersLoading, error: ordersError } = useCampaignOrders(dbCampaignId, reloadToken);
  const {
    data: scoutData,
    error: scoutError,
    loading: scoutDatasetLoading,
    refetch: refetchScoutDataset,
  } = useScoutCampaignDatasetQuery(dbProfileId, dbCampaignId);

  const scoutDataset = scoutDatasetOf(scoutData);
  const isJoined = scoutDataset?.isJoinedToUnitCampaign === true;
  const scoutReport = React.useMemo(
    () => (scoutDataset === null ? null : buildScoutCampaignReport(scoutDataset, mapOrdersToScoutOrderInputs(orders))),
    [scoutDataset, orders],
  );

  const individualSalesCents = orders.reduce((sum, order) => sum + order.totalAmountCents, 0);
  const itemTotal = orders.reduce(
    (sum, order) => sum + order.lineItems.reduce((lineSum, lineItem) => lineSum + lineItem.quantity, 0),
    0,
  );

  const handleRefresh = () => {
    setReloadToken((token) => token + 1);
    // A failed refresh must never surface as an unhandled promise rejection.
    void refetchScoutDataset().catch(() => undefined);
  };

  return (
    <Box sx={{ width: '100%' }}>
      <Typography variant="h5" gutterBottom>
        Reports & Exports
      </Typography>

      <MobileWarning show={isMobile} />

      {ordersError !== null && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {ordersError}
        </Alert>
      )}

      <ScoutDatasetAlert profileId={dbProfileId} error={scoutError} onRetry={handleRefresh} />

      <SummaryStrip
        isJoined={isJoined}
        orderCount={orders.length}
        itemTotal={itemTotal}
        individualSalesCents={individualSalesCents}
        summary={scoutReport?.summary}
        // The joined strip's credit numbers come from the dataset: hold the
        // whole strip (joined or standalone) until BOTH the orders walk and
        // the dataset have settled, so a joined campaign never flashes the
        // standalone 1-card strip mid-load.
        ordersLoading={ordersLoading || scoutDatasetLoading}
        ordersErrored={ordersError !== null}
      />

      <Paper sx={{ p: { xs: 1.5, sm: 3 }, mb: 3 }}>
        <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1} mb={2}>
          <Typography variant="h6">All Customer Orders</Typography>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
            <Button
              size="small"
              startIcon={<RefreshIcon />}
              onClick={handleRefresh}
              variant="outlined"
              data-testid="refresh-reports"
            >
              Refresh
            </Button>
            <OrderDownloadButtons
              orders={orders}
              campaignId={decodeUrlParam(encodedCampaignId)}
              scoutReport={scoutReport}
              isJoined={isJoined}
              ordersLoading={ordersLoading}
              ordersErrored={ordersError !== null}
              scoutDatasetLoading={scoutDatasetLoading}
            />
          </Stack>
        </Stack>

        <OrderTableContent
          orders={orders}
          ordersLoading={ordersLoading}
          hasError={ordersError !== null}
          subtotalCents={individualSalesCents}
        />
      </Paper>

      <UnitBreakdownCard isJoined={isJoined} dataset={scoutDataset} report={scoutReport} />
    </Box>
  );
};
