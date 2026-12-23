import React from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery, useMutation } from '@apollo/client/react';
import {
  Box,
  Button,
  Typography,
  Alert,
  Stack,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  IconButton,
  Chip,
  Collapse,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import {
  Add as AddIcon,
  CheckCircleOutline as ConfirmPaymentIcon,
  Edit as EditIcon,
  Delete as DeleteIcon,
  ExpandMore as ExpandMoreIcon,
  ExpandLess as ExpandLessIcon,
} from '@mui/icons-material';
import { CampaignSummaryTiles } from '../components/CampaignSummaryTiles';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { DELETE_ORDER, GET_PROFILE, UPDATE_ORDER } from '../lib/graphql';
import { useCampaignOrders } from '../hooks/useCampaignOrders';
import { ensureProfileId, ensureCampaignId, ensureOrderId, toUrlId } from '../lib/ids';
import { formatCurrency, formatPhoneNumber } from '../lib/api-utils';
import { formatDisplayDate } from '../lib/date-utils';
import { getOrderFulfillmentStatus, getOrderStatusPresentation } from '../lib/orderStatus';
import type { GqlSellerProfile, GqlOrder, GqlLineItem } from '../types';

type ProfilePermissions = Pick<GqlSellerProfile, 'profileId' | 'isOwner' | 'permissions'>;

const getPaymentMethodColor = (method: string): 'default' | 'primary' | 'secondary' | 'success' | 'warning' => {
  const colors: Record<string, 'default' | 'primary' | 'secondary' | 'success' | 'warning'> = {
    CASH: 'success',
    Cash: 'success',
    CHECK: 'primary',
    Check: 'primary',
    CREDIT_CARD: 'secondary',
    OTHER: 'default',
  };
  return colors[method] ?? 'default';
};

const getTotalItems = (lineItems: GqlLineItem[]): number => {
  return lineItems.reduce((sum, item) => sum + item.quantity, 0);
};

const canConfirmPayment = (order: GqlOrder): boolean => order.status === 'NEW';

const checkWritePermission = (profile: ProfilePermissions | undefined): boolean => {
  if (!profile) return false;
  return profile.isOwner || (profile.permissions?.includes('WRITE') ?? false);
};

interface SummarySectionProps {
  summaryExpanded: boolean;
  onToggle: () => void;
  orders: GqlOrder[];
}

const SummarySection: React.FC<SummarySectionProps> = ({ summaryExpanded, onToggle, orders }) => (
  <Box mb={3}>
    <Button
      onClick={onToggle}
      startIcon={summaryExpanded ? <ExpandLessIcon /> : <ExpandMoreIcon />}
      sx={{ mb: 1 }}
      size="small"
    >
      {summaryExpanded ? 'Hide Summary' : 'Show Summary'}
    </Button>
    <Collapse in={summaryExpanded}>
      <Box mb={2}>
        <CampaignSummaryTiles orders={orders} />
      </Box>
    </Collapse>
  </Box>
);

interface OrdersHeaderProps {
  hasWritePermission: boolean;
  onCreateOrder: () => void;
}

const OrdersHeader: React.FC<OrdersHeaderProps> = ({ hasWritePermission, onCreateOrder }) => (
  <Stack
    direction={{ xs: 'column', sm: 'row' }}
    justifyContent="space-between"
    alignItems={{ xs: 'stretch', sm: 'center' }}
    spacing={2}
    mb={3}
  >
    <Typography variant="h5">Orders</Typography>
    {hasWritePermission && (
      <Button variant="contained" startIcon={<AddIcon />} onClick={onCreateOrder}>
        New Order
      </Button>
    )}
  </Stack>
);

interface OrderRowProps {
  order: GqlOrder;
  hasWritePermission: boolean;
  onEdit: (orderId: string) => void;
  onDelete: (orderId: string) => void;
  onConfirmPayment: (order: GqlOrder) => void;
}

const ConfirmPaymentAction: React.FC<{ order: GqlOrder; onConfirmPayment: (order: GqlOrder) => void }> = ({
  order,
  onConfirmPayment,
}) =>
  canConfirmPayment(order) ? (
    <IconButton
      size="small"
      color="success"
      onClick={() => onConfirmPayment(order)}
      aria-label={`Confirm payment for ${order.customerName}`}
      data-testid="confirm-payment-button"
    >
      <ConfirmPaymentIcon fontSize="small" />
    </IconButton>
  ) : null;

const StatusCell: React.FC<{ order: GqlOrder }> = ({ order }) => (
  <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>
    {order.status ? (
      <Chip
        label={getOrderStatusPresentation(order.status).label}
        size="small"
        color={getOrderStatusPresentation(order.status).color}
        data-testid="order-status-chip"
      />
    ) : (
      <Typography variant="body2" color="text.secondary">
        —
      </Typography>
    )}
  </TableCell>
);

const ItemsCell: React.FC<{ lineItems: GqlLineItem[] }> = ({ lineItems }) => {
  const fulfillment = getOrderFulfillmentStatus(lineItems);
  return (
    <TableCell>
      <Stack spacing={0.5} alignItems="flex-start">
        <Typography variant="body2">{getTotalItems(lineItems)}</Typography>
        {fulfillment && (
          <Chip
            label={fulfillment.label}
            size="small"
            color={fulfillment.color}
            sx={{ display: { xs: 'inline-flex', md: 'none' } }}
            data-testid="order-fulfillment-chip-mobile"
          />
        )}
      </Stack>
    </TableCell>
  );
};

const FulfillmentCell: React.FC<{ lineItems: GqlLineItem[] }> = ({ lineItems }) => {
  const fulfillment = getOrderFulfillmentStatus(lineItems);
  return (
    <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>
      {fulfillment ? (
        <Chip
          label={fulfillment.label}
          size="small"
          color={fulfillment.color}
          data-testid="order-fulfillment-chip"
        />
      ) : (
        <Typography variant="body2" color="text.secondary">
          —
        </Typography>
      )}
    </TableCell>
  );
};

const OrderRow: React.FC<OrderRowProps> = ({ order, hasWritePermission, onEdit, onDelete, onConfirmPayment }) => (
  <TableRow key={order.orderId} hover>
    <TableCell sx={{ display: { xs: 'none', sm: 'table-cell' } }}>
      {formatDisplayDate(order.orderDate, { year: 'numeric', month: 'short', day: 'numeric' }) || '—'}
    </TableCell>
    <TableCell>
      <Typography variant="body2" fontWeight="medium">
        {order.customerName}
      </Typography>
    </TableCell>
    <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>
      <Typography variant="body2" color="text.secondary">
        {order.customerPhone ? formatPhoneNumber(order.customerPhone) : '—'}
      </Typography>
    </TableCell>
    <ItemsCell lineItems={order.lineItems} />
    <TableCell>
      <Chip
        label={order.paymentMethod.replace('_', ' ')}
        size="small"
        color={getPaymentMethodColor(order.paymentMethod)}
      />
    </TableCell>
    <StatusCell order={order} />
    <FulfillmentCell lineItems={order.lineItems} />
    <TableCell align="right">
      <Typography variant="body2" fontWeight="medium">
        {formatCurrency(order.totalAmount)}
      </Typography>
    </TableCell>
    {hasWritePermission && (
      <TableCell align="right">
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={0.5}>
          <ConfirmPaymentAction order={order} onConfirmPayment={onConfirmPayment} />
          <IconButton
            size="small"
            onClick={() => onEdit(order.orderId)}
            color="primary"
            aria-label={`Edit order for ${order.customerName}`}
          >
            <EditIcon fontSize="small" />
          </IconButton>
          <IconButton
            size="small"
            onClick={() => onDelete(order.orderId)}
            color="error"
            aria-label={`Delete order for ${order.customerName}`}
          >
            <DeleteIcon fontSize="small" />
          </IconButton>
        </Stack>
      </TableCell>
    )}
  </TableRow>
);

interface OrdersTableProps {
  orders: GqlOrder[];
  hasWritePermission: boolean;
  onEdit: (orderId: string) => void;
  onDelete: (orderId: string) => void;
  onConfirmPayment: (order: GqlOrder) => void;
}

const DEFAULT_ORDERS_PER_PAGE = 50;
const ORDERS_PAGE_SIZE_OPTIONS = [25, 50, 100];

const OrdersTable: React.FC<OrdersTableProps> = ({
  orders,
  hasWritePermission,
  onEdit,
  onDelete,
  onConfirmPayment,
}) => {
  const [page, setPage] = React.useState(0);
  const [rowsPerPage, setRowsPerPage] = React.useState(DEFAULT_ORDERS_PER_PAGE);

  const maxPage = Math.max(0, Math.ceil(orders.length / rowsPerPage) - 1);
  const currentPage = Math.min(page, maxPage);
  const visibleOrders = orders.slice(currentPage * rowsPerPage, (currentPage + 1) * rowsPerPage);

  return (
    <Paper>
      <TableContainer>
        <Table
          size="small"
          sx={{
            '& .MuiTableCell-root': {
              px: { xs: 1, sm: 2 },
              py: { xs: 0.75, sm: 1.5 },
            },
          }}
        >
          <TableHead>
            <TableRow>
              <TableCell sx={{ display: { xs: 'none', sm: 'table-cell' } }}>Date</TableCell>
              <TableCell>Customer</TableCell>
              <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>Phone</TableCell>
              <TableCell>Items</TableCell>
              <TableCell>Payment</TableCell>
              <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>Status</TableCell>
              <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>Fulfillment</TableCell>
              <TableCell align="right">Total</TableCell>
              {hasWritePermission && <TableCell align="right">Actions</TableCell>}
            </TableRow>
          </TableHead>
          <TableBody>
            {visibleOrders.map((order) => (
              <OrderRow
                key={order.orderId}
                order={order}
                hasWritePermission={hasWritePermission}
                onEdit={onEdit}
                onDelete={onDelete}
                onConfirmPayment={onConfirmPayment}
              />
            ))}
          </TableBody>
        </Table>
      </TableContainer>
      {orders.length > ORDERS_PAGE_SIZE_OPTIONS[0] && (
        <TablePagination
          component="div"
          count={orders.length}
          page={currentPage}
          rowsPerPage={rowsPerPage}
          rowsPerPageOptions={ORDERS_PAGE_SIZE_OPTIONS}
          onPageChange={(_event, nextPage) => setPage(nextPage)}
          onRowsPerPageChange={(event) => {
            setRowsPerPage(Number(event.target.value));
            setPage(0);
          }}
        />
      )}
    </Paper>
  );
};

const decodeParam = (param: string | undefined): string => {
  return param ? decodeURIComponent(param) : '';
};

interface UseOrdersDataParams {
  profileId: string;
  campaignId: string;
}

const useOrdersData = ({ profileId, campaignId }: UseOrdersDataParams) => {
  const dbProfileId = ensureProfileId(profileId);
  const dbCampaignId = ensureCampaignId(campaignId);

  const { data: profileData } = useQuery<{ getProfile: ProfilePermissions }>(GET_PROFILE, {
    variables: { profileId: dbProfileId },
    skip: !dbProfileId,
  });

  const {
    orders,
    loading: ordersLoading,
    error: ordersError,
    refetch: refetchOrders,
  } = useCampaignOrders(dbCampaignId, dbProfileId);

  const [deleteOrder] = useMutation(DELETE_ORDER, {
    onCompleted: () => {
      refetchOrders();
    },
  });

  const [updateOrder] = useMutation(UPDATE_ORDER, {
    onCompleted: () => {
      refetchOrders();
    },
  });

  return {
    orders,
    profile: profileData?.getProfile,
    loading: ordersLoading,
    error: ordersError,
    deleteOrder,
    updateOrder,
  };
};

interface OrdersContentProps {
  orders: GqlOrder[];
  hasWritePermission: boolean;
  summaryExpanded: boolean;
  onToggleSummary: () => void;
  onCreateOrder: () => void;
  onEditOrder: (orderId: string) => void;
  onDeleteOrder: (orderId: string) => void;
  onConfirmPayment: (order: GqlOrder) => void;
}

const OrdersContent: React.FC<OrdersContentProps> = ({
  orders,
  hasWritePermission,
  summaryExpanded,
  onToggleSummary,
  onCreateOrder,
  onEditOrder,
  onDeleteOrder,
  onConfirmPayment,
}) => (
  <Box>
    <SummarySection summaryExpanded={summaryExpanded} onToggle={onToggleSummary} orders={orders} />
    <OrdersHeader hasWritePermission={hasWritePermission} onCreateOrder={onCreateOrder} />
    {orders.length > 0 ? (
      <OrdersTable
        orders={orders}
        hasWritePermission={hasWritePermission}
        onEdit={onEditOrder}
        onDelete={onDeleteOrder}
        onConfirmPayment={onConfirmPayment}
      />
    ) : (
      <Alert severity="info">No orders yet. Click "New Order" to add your first customer order!</Alert>
    )}
  </Box>
);

export const OrdersPage: React.FC = () => {
  const { profileId: encodedProfileId, campaignId: encodedCampaignId } = useParams<{
    profileId: string;
    campaignId: string;
  }>();
  const profileId = decodeParam(encodedProfileId);
  const campaignId = decodeParam(encodedCampaignId);
  const navigate = useNavigate();
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));

  const [summaryExpanded, setSummaryExpanded] = React.useState(!isMobile);

  React.useEffect(() => {
    setSummaryExpanded(!isMobile);
  }, [isMobile]);

  const { orders, profile, loading, error, deleteOrder, updateOrder } = useOrdersData({
    profileId,
    campaignId,
  });

  const [confirmTarget, setConfirmTarget] = React.useState<GqlOrder | null>(null);
  const [deleteTarget, setDeleteTarget] = React.useState<string | null>(null);

  const hasWritePermission = checkWritePermission(profile);

  const handleCreateOrder = () => {
    void navigate(`/scouts/${toUrlId(profileId)}/campaigns/${toUrlId(campaignId)}/orders/new`);
  };

  const handleEditOrder = (orderId: string) => {
    void navigate(
      `/scouts/${toUrlId(profileId)}/campaigns/${toUrlId(campaignId)}/orders/${encodeURIComponent(orderId)}/edit`,
    );
  };

  const handleDeleteOrder = async (orderId: string) => {
    await deleteOrder({ variables: { orderId: ensureOrderId(orderId) } });
  };

  const handleToggleSummary = () => {
    setSummaryExpanded(!summaryExpanded);
  };

  const handleConfirmPayment = (order: GqlOrder) => {
    setConfirmTarget(order);
  };

  const submitPaymentConfirmation = async () => {
    if (!confirmTarget) return;
    await updateOrder({
      variables: { input: { orderId: ensureOrderId(confirmTarget.orderId), status: 'CONFIRMED' } },
    });
  };

  if (loading) {
    return <LoadingState minHeight="200px" />;
  }

  if (error) {
    return <ErrorAlert message={`Failed to load orders: ${error.message}`} />;
  }

  return (
    <>
      <OrdersContent
        orders={orders}
        hasWritePermission={hasWritePermission}
        summaryExpanded={summaryExpanded}
        onToggleSummary={handleToggleSummary}
        onCreateOrder={handleCreateOrder}
        onEditOrder={handleEditOrder}
        onDeleteOrder={(orderId) => {
          setDeleteTarget(orderId);
        }}
        onConfirmPayment={handleConfirmPayment}
      />
      <ConfirmDialog
        open={confirmTarget !== null}
        title="Confirm payment?"
        onClose={() => setConfirmTarget(null)}
        onConfirm={submitPaymentConfirmation}
        confirmLabel="Confirm payment"
        confirmColor="success"
        loadingLabel="Confirming..."
      >
        <Typography>
          Mark the payment for {confirmTarget?.customerName} as received? This is permanent: a confirmed order cannot be
          moved back to pending.
        </Typography>
      </ConfirmDialog>
      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete order?"
        onClose={() => setDeleteTarget(null)}
        onConfirm={() => handleDeleteOrder(deleteTarget!)}
        confirmLabel="Delete"
        confirmColor="error"
        loadingLabel="Deleting..."
      >
        <Typography>Are you sure you want to delete this order?</Typography>
      </ConfirmDialog>
    </>
  );
};
