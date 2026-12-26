/**
 * OrdersPage - List and manage orders for a campaign
 */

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
import { LIST_ORDERS_BY_CAMPAIGN, DELETE_ORDER, GET_PROFILE, UPDATE_ORDER } from '../lib/graphql';
import { ensureProfileId, ensureCampaignId, ensureOrderId, toUrlId } from '../lib/ids';
import { formatPhoneNumber } from '../lib/api-utils';
import { formatCents } from '../lib/money';
import { formatDisplayDate } from '../lib/date-utils';
import { getOrderStatusPresentation } from '../lib/orderStatus';
import type { GqlSellerProfile, GqlOrder, GqlLineItem } from '../types';

// Use SellerProfile with only the fields we need for permission checking
type ProfilePermissions = Pick<GqlSellerProfile, 'profileId' | 'isOwner' | 'permissions'>;

// --- Helper Functions (extracted outside component) ---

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

// Only the public order path writes a lifecycle status, so a row carrying NEW
// is exactly the order awaiting the seller's confirmation. Authenticated and
// pre-feature rows carry no status at all, and a CONFIRMED row has no path
// back, so neither gets the action.
const canConfirmPayment = (order: GqlOrder): boolean => order.status === 'NEW';

const checkWritePermission = (profile: ProfilePermissions | undefined): boolean => {
  if (!profile) return false;
  return profile.isOwner || (profile.permissions?.includes('WRITE') ?? false);
};

// --- Sub-Components ---

interface SummarySectionProps {
  summaryExpanded: boolean;
  onToggle: () => void;
  campaignId: string;
}

const SummarySection: React.FC<SummarySectionProps> = ({ summaryExpanded, onToggle, campaignId }) => (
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
        <CampaignSummaryTiles campaignId={campaignId} />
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

// Its own component so the row does not grow a second conditional layer (and a
// second eslint complexity branch) for the lifecycle action.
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
    <TableCell>
      <Typography variant="body2">{getTotalItems(order.lineItems)}</Typography>
    </TableCell>
    <TableCell>
      <Chip
        label={order.paymentMethod.replace('_', ' ')}
        size="small"
        color={getPaymentMethodColor(order.paymentMethod)}
      />
    </TableCell>
    <StatusCell order={order} />
    <TableCell align="right">
      <Typography variant="body2" fontWeight="medium">
        {formatCents(order.totalAmountCents)}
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

const OrdersTable: React.FC<OrdersTableProps> = ({
  orders,
  hasWritePermission,
  onEdit,
  onDelete,
  onConfirmPayment,
}) => (
  <TableContainer component={Paper}>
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
          <TableCell align="right">Total</TableCell>
          {hasWritePermission && <TableCell align="right">Actions</TableCell>}
        </TableRow>
      </TableHead>
      <TableBody>
        {orders.map((order) => (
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
);

// --- URL Parameter Helpers ---

const decodeParam = (param: string | undefined): string => {
  return param ? decodeURIComponent(param) : '';
};

// --- Custom Hook for Orders Data ---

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
    data: ordersData,
    loading: ordersLoading,
    error: ordersError,
    refetch: refetchOrders,
  } = useQuery<{ listOrdersByCampaign: { orders: GqlOrder[] } }>(LIST_ORDERS_BY_CAMPAIGN, {
    variables: { campaignId: dbCampaignId },
    skip: !dbCampaignId,
  });

  const [deleteOrder] = useMutation(DELETE_ORDER, {
    onCompleted: () => {
      void refetchOrders();
    },
  });

  // The lifecycle write: status CONFIRMED on a public order. The list is
  // refetched rather than patched locally, so the chip flips from the server's
  // authoritative row.
  const [updateOrder] = useMutation(UPDATE_ORDER, {
    onCompleted: () => {
      void refetchOrders();
    },
  });

  return {
    orders: ordersData?.listOrdersByCampaign.orders ?? [],
    profile: profileData?.getProfile,
    loading: ordersLoading,
    error: ordersError,
    deleteOrder,
    updateOrder,
  };
};

// --- Main Component ---

interface OrdersContentProps {
  orders: GqlOrder[];
  hasWritePermission: boolean;
  summaryExpanded: boolean;
  onToggleSummary: () => void;
  campaignId: string;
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
  campaignId,
  onCreateOrder,
  onEditOrder,
  onDeleteOrder,
  onConfirmPayment,
}) => (
  <Box>
    <SummarySection summaryExpanded={summaryExpanded} onToggle={onToggleSummary} campaignId={campaignId} />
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

  // The order awaiting the seller's confirmation, or null when the dialog is
  // closed. The action is permanent, so it always goes through the dialog.
  const [confirmTarget, setConfirmTarget] = React.useState<GqlOrder | null>(null);
  const [deleteTarget, setDeleteTarget] = React.useState<string | null>(null);

  const hasWritePermission = checkWritePermission(profile);

  const handleCreateOrder = () => {
    void navigate(`/scouts/${toUrlId(profileId)}/campaigns/${toUrlId(campaignId)}/orders/new`);
  };

  const handleEditOrder = (orderId: string) => {
    // Order IDs now embed the campaign ID (ORDER#<campaign-uuid>#<order-uuid>),
    // so stripPrefix/toUrlId would leave a literal # in the path. Encode the
    // full prefixed ID so React Router decodes it back to the original value.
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

  // ConfirmDialog awaits this, shows the rejection inside the dialog, and only
  // closes it on success.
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
        campaignId={campaignId}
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
