/**
 * ReportsPage - Generate and download campaign reports
 */

import React from 'react';
import { useParams } from 'react-router-dom';
import type { ApolloClient } from '@apollo/client';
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
import { LIST_ORDERS_BY_CAMPAIGN } from '../lib/graphql';
import { ensureCampaignId } from '../lib/ids';
import { downloadAsCSV, downloadAsXLSX } from '../lib/reportExport';
import { formatPhoneNumber } from '../lib/api-utils';
import { formatCents } from '../lib/money';
import { useSnackbar } from '../hooks/useSnackbar';
import type { GqlOrder } from '../types';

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

interface OrdersConnection {
  orders: GqlOrder[];
  nextToken?: string | null;
}

interface OrdersWalkAccumulator {
  orders: GqlOrder[];
  seenTokens: Set<string>;
  nextToken: string | null;
}

const isNonEmptyToken = (token: string | null | undefined): token is string =>
  typeof token === 'string' && token !== '';

/** Merges one fetched orders page into the accumulator, rejecting cyclic tokens. */
function absorbOrdersPage(acc: OrdersWalkAccumulator, connection: OrdersConnection): void {
  acc.orders.push(...connection.orders);
  if (!isNonEmptyToken(connection.nextToken)) {
    acc.nextToken = null;
    return;
  }
  if (acc.seenTokens.has(connection.nextToken)) {
    throw new Error(`Cyclic orders pagination: "${connection.nextToken}"`);
  }
  acc.seenTokens.add(connection.nextToken);
  acc.nextToken = connection.nextToken;
}

/** Fetches one page of orders for a campaign. */
async function fetchOrdersPage(
  client: ApolloClient,
  campaignId: string,
  nextToken: string | null,
): Promise<OrdersConnection> {
  const variables = nextToken === null ? { campaignId } : { campaignId, nextToken };
  const result = await client.query<{ listOrdersByCampaign: OrdersConnection }>({
    query: LIST_ORDERS_BY_CAMPAIGN,
    variables,
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  if (result.error) {
    throw result.error;
  }
  const connection = result.data?.listOrdersByCampaign;
  if (connection === undefined) {
    throw new Error('Orders query returned no data');
  }
  return connection;
}

/** Walks every nextToken page of LIST_ORDERS_BY_CAMPAIGN without silently truncating. */
async function loadAllCampaignOrders(
  client: ApolloClient,
  campaignId: string,
  signal: AbortSignal,
): Promise<GqlOrder[]> {
  const acc: OrdersWalkAccumulator = { orders: [], seenTokens: new Set(), nextToken: null };
  do {
    const page = await fetchOrdersPage(client, campaignId, acc.nextToken);
    if (signal.aborted) {
      return acc.orders;
    }
    absorbOrdersPage(acc, page);
  } while (acc.nextToken !== null && !signal.aborted);
  return acc.orders;
}

/** Loads all paginated orders for a campaign, aborting stale walks and surfacing errors. */
const useCampaignOrders = (campaignId: string | null) => {
  const client = useApolloClient();
  const [orders, setOrders] = React.useState<GqlOrder[]>([]);
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!campaignId) {
      setOrders([]);
      setLoading(false);
      setError(null);
      return;
    }
    const controller = new AbortController();
    setOrders([]);
    setLoading(true);
    setError(null);
    void loadAllCampaignOrders(client, campaignId, controller.signal)
      .then((loaded) => {
        if (controller.signal.aborted) {
          return;
        }
        setOrders(loaded);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setError(err instanceof Error ? err.message : String(err));
        setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [client, campaignId]);

  return { orders, loading, error };
};

// Helper to get all unique products from orders
const getAllProducts = (orders: GqlOrder[]): string[] =>
  Array.from(new Set(orders.flatMap((order) => order.lineItems.map((item) => item.productName)))).sort();

// Helper component for order table content
const OrderTableContent: React.FC<{
  orders: GqlOrder[];
  ordersLoading: boolean;
  hasError: boolean;
}> = ({ orders, ordersLoading, hasError }) => {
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

  return (
    <TableContainer sx={{ overflowX: 'auto' }}>
      <Table size="small">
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
      const totalQuantity = order.lineItems
        .filter((li) => li.productName === product)
        .reduce((sum, item) => sum + item.quantity, 0);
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

// Helper component for download buttons
const DownloadButtons: React.FC<{ orders: GqlOrder[]; campaignId: string }> = ({ orders, campaignId }) => {
  const {
    message: snackbarMessage,
    open: snackbarOpen,
    key: snackbarKey,
    show: showSnackbar,
    close: closeSnackbar,
  } = useSnackbar();

  if (orders.length === 0) return null;

  const handleDownloadXLSX = async () => {
    try {
      await downloadAsXLSX(orders, campaignId);
    } catch (err) {
      if (import.meta.env.DEV) {
        console.error('Failed to download XLSX:', err);
      }
      showSnackbar('Failed to download Excel file. Please try again.');
    }
  };

  return (
    <Stack direction="row" spacing={1} flexWrap="wrap">
      <Button
        size="small"
        startIcon={<DownloadIcon />}
        onClick={() => downloadAsCSV(orders, campaignId)}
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

export const ReportsPage: React.FC = () => {
  const { campaignId: encodedCampaignId } = useParams<{ campaignId: string }>();
  const campaignId = decodeUrlParam(encodedCampaignId);
  const dbCampaignId = ensureCampaignId(campaignId);
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));

  // About Reports collapse state - collapsed on mobile by default, expanded on desktop
  const [aboutExpanded, setAboutExpanded] = React.useState(!isMobile);

  // Update when screen size changes
  React.useEffect(() => {
    setAboutExpanded(!isMobile);
  }, [isMobile]);

  const { orders, loading: ordersLoading, error: ordersError } = useCampaignOrders(dbCampaignId);

  return (
    <Box sx={{ width: '100%' }}>
      <Typography variant="h5" gutterBottom>
        Reports & Exports
      </Typography>

      {/* Report Info - Always Visible */}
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

      {/* Mobile Warning */}
      <MobileWarning show={isMobile} />

      {ordersError && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {ordersError}
        </Alert>
      )}

      {/* Complete Order Table - Collapsible */}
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
            {/* Complete Order Table */}
            <Paper sx={{ p: { xs: 1.5, sm: 3 }, mt: 3 }}>
              <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1} mb={2}>
                <Typography variant="h6">All Orders</Typography>
                <DownloadButtons orders={orders} campaignId={campaignId} />
              </Stack>

              <OrderTableContent orders={orders} ordersLoading={ordersLoading} hasError={ordersError !== null} />
            </Paper>
          </Box>
        )}
      </Box>
    </Box>
  );
};
