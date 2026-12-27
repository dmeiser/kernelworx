/**
 * OrderEditorPage - Page for creating or editing an order
 */

import React, { useEffect, useRef, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery, useMutation } from '@apollo/client/react';
import {
  Box,
  Button,
  TextField,
  Stack,
  Typography,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  IconButton,
  Divider,
  Alert,
  Paper,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  FormControlLabel,
  Switch,
} from '@mui/material';
import {
  Add as AddIcon,
  Delete as DeleteIcon,
  ArrowBack as ArrowBackIcon,
  QrCode as QrCodeIcon,
} from '@mui/icons-material';
import {
  CREATE_ORDER,
  UPDATE_ORDER,
  GET_ORDER,
  GET_CAMPAIGN,
  GET_PROFILE,
  GET_PAYMENT_METHODS_FOR_PROFILE,
} from '../lib/graphql';
import { QrCodeImage } from '../components/QrCodeImage';
import { StateAutocomplete } from '../components/StateAutocomplete';
import { LoadingState } from '../components/LoadingState';
import { NavBreadcrumbs } from '../components/NavBreadcrumbs';
import { ensureProfileId, ensureCampaignId, ensureOrderId, toUrlId } from '../lib/ids';
import { formatPhoneNumber } from '../lib/api-utils';
import { formatCents } from '../lib/money';
import { createIdempotencyKey } from '../lib/idempotency';
import { useOrderForm, type OrderFormState, type LineItemInput } from '../hooks/useOrderForm';
import type { GqlProduct, GqlCatalog, GqlAddress, GqlLineItem, GqlOrderFulfillment } from '../types';

// Payment method interface for dynamic payment methods
interface PaymentMethodOption {
  name: string;
  qrCodeUrl: string | null;
}

// ============================================================================
// Types (page-specific types not in the generated GraphQL types)
// ============================================================================

interface CampaignData {
  campaignId: string;
  catalog?: GqlCatalog;
}

interface ProfileData {
  profileId: string;
  isOwner: boolean;
  permissions?: string[];
}

interface OrderData {
  orderId: string;
  customerName?: string;
  customerPhone?: string;
  customerAddress?: GqlAddress;
  paymentMethod?: string;
  notes?: string;
  lineItems: GqlLineItem[];
  fulfillments?: GqlOrderFulfillment[] | null;
}

interface CreateAttempt {
  signature: string;
  idempotencyKey: string;
  orderDate: string;
}

type CreateAttemptRef = { current: CreateAttempt | null };

// ============================================================================
// Helper Functions
// ============================================================================

// Integer-cents arithmetic only: priceCents times a quantity is exact, and
// formatCents renders the sum — no float ever touches a total.
function calculateTotalCents(lineItems: LineItemInput[], products: GqlProduct[]): number {
  return lineItems.reduce((sum, item) => {
    const product = products.find((p) => p.productId === item.productId);
    return sum + (product?.priceCents ?? 0) * item.quantity;
  }, 0);
}

// ============================================================================
// Validation
// ============================================================================

interface ValidationResult {
  isValid: boolean;
  error?: string;
  validLineItems: LineItemInput[];
}

function validateOrderForm(customerName: string, lineItems: LineItemInput[]): ValidationResult {
  /* v8 ignore start -- Submit button is disabled when customer name is empty; defensive guard */
  if (!customerName.trim()) {
    return {
      isValid: false,
      error: 'Customer name is required',
      validLineItems: [],
    };
  }
  /* v8 ignore stop */

  const validLineItems = lineItems.filter((item) => item.productId && item.quantity > 0);

  if (validLineItems.length === 0) {
    return {
      isValid: false,
      error: 'At least one product is required',
      validLineItems: [],
    };
  }

  return { isValid: true, validLineItems };
}

const PHONE_ERROR_MESSAGE = 'Phone number must be a valid 10-digit US number';

/**
 * Check whether a phone number looks like a valid US phone.
 * Accepts 10 digits or 11 digits starting with 1, ignoring formatting chars.
 */
function isValidPhoneNumber(phone: string): boolean {
  if (!phone.trim()) {
    return true;
  }
  const digits = phone.replace(/\D/g, '');
  return digits.length === 10 || (digits.length === 11 && digits.startsWith('1'));
}

/**
 * Gets the default payment method name.
 * Prefers "Cash" if available, otherwise uses the first method.
 */
// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export function getDefaultPaymentMethodName(paymentMethods: PaymentMethodOption[]): string {
  const cashMethod = paymentMethods.find((m) => m.name === 'Cash');
  if (cashMethod) return 'Cash';
  return paymentMethods[0]?.name ?? '';
}

// ============================================================================
// Input Builders
// ============================================================================

interface AddressInput {
  street: string | null;
  city: string | null;
  state: string | null;
  zipCode: string | null;
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export function trimOrNull(value: string): string | null {
  const trimmed = value.trim();
  return trimmed || null;
}

function buildAddressInput(formState: OrderFormState): AddressInput | null {
  const { street, city, state, zipCode } = formState;
  const hasAddress = street || city || state || zipCode;
  if (!hasAddress) {
    return null;
  }
  return {
    street: trimOrNull(street),
    city: trimOrNull(city),
    state: trimOrNull(state),
    zipCode: trimOrNull(zipCode),
  };
}

function buildCreateSignature(
  formState: OrderFormState,
  validLineItems: LineItemInput[],
  dbProfileId: string,
  dbCampaignId: string,
): string {
  return JSON.stringify({
    dbProfileId,
    dbCampaignId,
    customerName: formState.customerName,
    customerPhone: formState.customerPhone,
    street: formState.street,
    city: formState.city,
    state: formState.state,
    zipCode: formState.zipCode,
    paymentMethod: formState.paymentMethod,
    consumeScoutCustody: formState.consumeScoutCustody,
    notes: formState.notes,
    lineItems: validLineItems.map((item) => ({ productId: item.productId, quantity: item.quantity })),
  });
}

function resolveCreateAttempt(ref: CreateAttemptRef, signature: string): CreateAttempt {
  if (ref.current?.signature === signature) {
    return ref.current;
  }
  const attempt: CreateAttempt = {
    signature,
    idempotencyKey: createIdempotencyKey(),
    orderDate: new Date().toISOString(),
  };
  ref.current = attempt;
  return attempt;
}

function getFulfillmentLineIds(order: OrderData | undefined): ReadonlySet<string> {
  return new Set((order?.fulfillments ?? []).map((record) => record.lineItemId));
}

function buildCreateOrderInput(
  formState: OrderFormState,
  dbProfileId: string,
  dbCampaignId: string,
  validLineItems: LineItemInput[],
  attempt: Pick<CreateAttempt, 'idempotencyKey' | 'orderDate'>,
) {
  return {
    profileId: dbProfileId,
    campaignId: dbCampaignId,
    customerName: formState.customerName.trim(),
    customerPhone: formState.customerPhone.trim() || null,
    customerAddress: buildAddressInput(formState),
    orderDate: attempt.orderDate,
    paymentMethod: formState.paymentMethod,
    // New orders consume scout custody stock unless the editor toggle opts
    // out; the mode is create-only (updateOrder has no such field).
    fulfillmentMode: formState.consumeScoutCustody ? 'CONSUME_SCOUT_CUSTODY' : 'NONE',
    // One key per logical create attempt: retries replay the original request.
    idempotencyKey: attempt.idempotencyKey,
    // GraphQL LineItemInput carries only productId/quantity — never leak the
    // form's lineItemId/fulfilledQuantity bookkeeping into it.
    lineItems: validLineItems.map((item) => ({ productId: item.productId, quantity: item.quantity })),
    notes: formState.notes.trim() || null,
  };
}

/**
 * Map a form line to UpdateOrderInput's LineItemInput: keep `lineItemId` on
 * existing rows so fulfillments keep addressing them, omit it on newly added
 * rows so the backend generates one. Never pass `fulfilledQuantity`.
 */
function toUpdateLineItem(item: LineItemInput): { lineItemId?: string; productId: string; quantity: number } {
  return {
    ...(item.lineItemId ? { lineItemId: item.lineItemId } : {}),
    productId: item.productId,
    quantity: item.quantity,
  };
}

function buildUpdateOrderInput(formState: OrderFormState, dbOrderId: string | null, validLineItems: LineItemInput[]) {
  /* v8 ignore start -- dbOrderId is always present when editing; defensive guard */
  if (!dbOrderId) {
    throw new Error('Order ID is required for update');
  }
  /* v8 ignore stop */
  return {
    orderId: dbOrderId,
    customerName: formState.customerName.trim(),
    customerPhone: formState.customerPhone.trim() || null,
    customerAddress: buildAddressInput(formState),
    paymentMethod: formState.paymentMethod,
    lineItems: validLineItems.map(toUpdateLineItem),
    notes: formState.notes.trim() || null,
  };
}

// ============================================================================
// Sub-Components
// ============================================================================

interface OrderBreadcrumbsProps {
  profileId: string;
  onNavigate: (path: string) => void;
  onCancel: () => void;
  isEditing: boolean;
}

const OrderBreadcrumbs: React.FC<OrderBreadcrumbsProps> = ({ profileId, onNavigate, onCancel, isEditing }) => (
  <NavBreadcrumbs
    variant="body2"
    items={[
      { label: 'Profiles', onClick: () => onNavigate('/scouts') },
      { label: 'Campaigns', onClick: () => onNavigate(`/scouts/${toUrlId(profileId)}/campaigns`) },
      { label: 'Orders', onClick: onCancel },
      { label: isEditing ? 'Edit Order' : 'New Order' },
    ]}
  />
);

interface CustomerInfoFormProps {
  formState: OrderFormState;
  loading: boolean;
}

const CustomerInfoForm: React.FC<CustomerInfoFormProps> = ({ formState, loading }) => {
  const handlePhoneBlur = (e: React.FocusEvent<HTMLInputElement>) => {
    const raw = e.target.value;
    if (!raw.trim()) {
      formState.setCustomerPhone('');
      return;
    }
    formState.setCustomerPhone(formatPhoneNumber(raw));
  };

  return (
    <Paper sx={{ p: 3, mb: 3 }}>
      <Typography variant="h6" gutterBottom>
        Customer Information
      </Typography>
      <Stack spacing={2}>
        <TextField
          fullWidth
          label="Customer Name"
          value={formState.customerName}
          onChange={(e) => formState.setCustomerName(e.target.value)}
          required
          disabled={loading}
        />
        <TextField
          fullWidth
          label="Phone Number"
          value={formState.customerPhone}
          onChange={(e) => formState.setCustomerPhone(e.target.value)}
          onBlur={handlePhoneBlur}
          placeholder="(555) 123-4567"
          disabled={loading}
        />
        <TextField
          fullWidth
          label="Street Address"
          value={formState.street}
          onChange={(e) => formState.setStreet(e.target.value)}
          disabled={loading}
        />
        <Stack direction="row" spacing={2} flexWrap="wrap">
          <TextField
            fullWidth
            label="City"
            value={formState.city}
            onChange={(e) => formState.setCity(e.target.value)}
            disabled={loading}
            sx={{ flex: '1 1 140px' }}
          />
          <StateAutocomplete
            value={formState.state}
            onChange={formState.setState}
            disabled={loading}
            sx={{ width: 100, flex: '0 0 auto' }}
          />
          <TextField
            label="Zip Code"
            value={formState.zipCode}
            onChange={(e) => formState.setZipCode(e.target.value)}
            sx={{ width: 120, flex: '0 0 auto' }}
            disabled={loading}
          />
        </Stack>
      </Stack>
    </Paper>
  );
};

// ============================================================================
// Line item fulfillment guards
// ============================================================================

/** How much of a line's quantity has already been fulfilled from stock. */
function getFulfilledQuantity(item: LineItemInput): number {
  return item.fulfilledQuantity ?? 0;
}

/**
 * A line with fulfillment history is locked: swapping its product or removing
 * it would orphan the fulfillment records that address it by lineItemId.
 */
function hasFulfilledQuantity(item: LineItemInput): boolean {
  return getFulfilledQuantity(item) > 0;
}

function hasFulfillmentHistory(item: LineItemInput, fulfillmentLineIds: ReadonlySet<string>): boolean {
  return item.lineItemId !== undefined && fulfillmentLineIds.has(item.lineItemId);
}

function isLineLocked(item: LineItemInput, lineHasHistory: boolean): boolean {
  return lineHasHistory || hasFulfilledQuantity(item);
}

function isProductSelectDisabled(item: LineItemInput, loading: boolean, lineHasHistory: boolean): boolean {
  return loading || isLineLocked(item, lineHasHistory);
}

function isRemoveDisabled(item: LineItemInput, loading: boolean, canRemove: boolean, lineHasHistory: boolean): boolean {
  return loading || !canRemove || isLineLocked(item, lineHasHistory);
}

interface FulfilledQuantityCaptionProps {
  quantity: number;
}

/** Subtle marker on a line that already has stock fulfilled against it. */
const FulfilledQuantityCaption: React.FC<FulfilledQuantityCaptionProps> = ({ quantity }) => (
  <Typography variant="caption" display="block" sx={{ color: 'text.secondary' }}>
    {`${quantity} fulfilled`}
  </Typography>
);

interface LineItemRowProps {
  item: LineItemInput;
  index: number;
  products: GqlProduct[];
  loading: boolean;
  canRemove: boolean;
  lineHasHistory: boolean;
  onProductChange: (value: string) => void;
  onQuantityChange: (value: string) => void;
  onRemove: () => void;
}

const LineItemRow: React.FC<LineItemRowProps> = ({
  item,
  index,
  products,
  loading,
  canRemove,
  lineHasHistory,
  onProductChange,
  onQuantityChange,
  onRemove,
}) => {
  const product = products.find((p) => p.productId === item.productId);
  const subtotalCents = product ? product.priceCents * item.quantity : 0;
  const fulfilledQuantity = getFulfilledQuantity(item);

  return (
    <TableRow key={index}>
      <TableCell>
        <Select
          fullWidth
          value={item.productId}
          onChange={(e) => onProductChange(e.target.value)}
          disabled={isProductSelectDisabled(item, loading, lineHasHistory)}
          size="small"
        >
          {products.map((p) => (
            <MenuItem key={p.productId} value={p.productId}>
              {p.productName}
            </MenuItem>
          ))}
        </Select>
        {hasFulfilledQuantity(item) && <FulfilledQuantityCaption quantity={fulfilledQuantity} />}
      </TableCell>
      <TableCell align="right">
        <TextField
          type="number"
          value={item.quantity}
          onChange={(e) => onQuantityChange(e.target.value)}
          disabled={loading}
          size="small"
          sx={{ width: 80 }}
          inputProps={{ min: Math.max(1, fulfilledQuantity), max: 99999, step: 1 }}
        />
      </TableCell>
      <TableCell align="right">{product ? formatCents(product.priceCents) : '—'}</TableCell>
      <TableCell align="right">{formatCents(subtotalCents)}</TableCell>
      <TableCell align="right">
        <IconButton
          size="small"
          onClick={onRemove}
          disabled={isRemoveDisabled(item, loading, canRemove, lineHasHistory)}
          color="error"
          aria-label="Remove product"
        >
          <DeleteIcon fontSize="small" />
        </IconButton>
      </TableCell>
    </TableRow>
  );
};

interface LineItemsTableProps {
  lineItems: LineItemInput[];
  products: GqlProduct[];
  loading: boolean;
  fulfillmentLineIds: ReadonlySet<string>;
  onAddItem: () => void;
  onRemoveItem: (index: number) => void;
  onItemChange: (index: number, field: 'productId' | 'quantity', value: string) => void;
}

const LineItemsTable: React.FC<LineItemsTableProps> = ({
  lineItems,
  products,
  loading,
  fulfillmentLineIds,
  onAddItem,
  onRemoveItem,
  onItemChange,
}) => {
  const totalCents = calculateTotalCents(lineItems, products);
  const canRemoveItems = lineItems.length > 1;

  return (
    <Paper sx={{ p: 3, mb: 3 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1} mb={2}>
        <Typography variant="h6">Products</Typography>
        <Button startIcon={<AddIcon />} onClick={onAddItem} disabled={loading}>
          Add Product
        </Button>
      </Stack>

      <Box sx={{ overflowX: 'auto' }}>
        <Table>
          <TableHead>
            <TableRow>
              <TableCell>Product</TableCell>
              <TableCell align="right">Quantity</TableCell>
              <TableCell align="right">Price</TableCell>
              <TableCell align="right">Subtotal</TableCell>
              <TableCell align="right">Actions</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {lineItems.map((item, index) => (
              <LineItemRow
                key={index}
                item={item}
                index={index}
                products={products}
                loading={loading}
                canRemove={canRemoveItems}
                lineHasHistory={hasFulfillmentHistory(item, fulfillmentLineIds)}
                onProductChange={(v) => onItemChange(index, 'productId', v)}
                onQuantityChange={(v) => onItemChange(index, 'quantity', v)}
                onRemove={() => onRemoveItem(index)}
              />
            ))}
          </TableBody>
        </Table>
      </Box>

      <Divider sx={{ my: 2 }} />

      <Box display="flex" justifyContent="flex-end">
        <Typography variant="h6">Total: {formatCents(totalCents)}</Typography>
      </Box>
    </Paper>
  );
};

// ============================================================================
// QR Preview Modal
// ============================================================================

interface QRPreviewModalProps {
  open: boolean;
  onClose: () => void;
  qrCodeUrl: string | null;
  methodName: string;
}

const QRPreviewModal: React.FC<QRPreviewModalProps> = ({ open, onClose, qrCodeUrl, methodName }) => (
  <Dialog open={open} onClose={onClose} maxWidth="xs" fullWidth>
    <DialogTitle>Payment QR Code - {methodName}</DialogTitle>
    <DialogContent>
      <QrCodeImage qrCodeUrl={qrCodeUrl} methodName={methodName} maxHeight={300} />
    </DialogContent>
    <DialogActions>
      <Button onClick={onClose}>Close</Button>
    </DialogActions>
  </Dialog>
);

// ============================================================================
// Payment Notes Form
// ============================================================================

function renderPaymentMethodOptions(
  paymentMethods: PaymentMethodOption[],
  paymentMethodsLoading: boolean,
): React.ReactNode[] {
  if (paymentMethodsLoading) {
    return [
      <MenuItem key="loading" value="" disabled>
        Loading...
      </MenuItem>,
    ];
  }
  if (paymentMethods.length === 0) {
    return [
      <MenuItem key="empty" value="" disabled>
        No payment methods available
      </MenuItem>,
    ];
  }
  return paymentMethods.map((method) => (
    <MenuItem key={method.name} value={method.name}>
      {method.name}
    </MenuItem>
  ));
}

// QR button with modal for payment method form
interface QRButtonWithModalProps {
  selectedMethod: PaymentMethodOption | null;
  canViewQR: boolean;
}

function useShowQRButton(selectedMethod: PaymentMethodOption | null, canViewQR: boolean): boolean {
  const hasQRCode = selectedMethod?.qrCodeUrl != null;
  return canViewQR && hasQRCode;
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export function getQRModalData(selectedMethod: PaymentMethodOption | null): {
  qrCodeUrl: string | null;
  methodName: string;
} {
  return {
    qrCodeUrl: selectedMethod?.qrCodeUrl ?? null,
    methodName: selectedMethod?.name ?? '',
  };
}

const QRButtonWithModal: React.FC<QRButtonWithModalProps> = ({ selectedMethod, canViewQR }) => {
  const [qrModalOpen, setQrModalOpen] = useState(false);
  const showQRButton = useShowQRButton(selectedMethod, canViewQR);

  if (!showQRButton) return null;

  const { qrCodeUrl, methodName } = getQRModalData(selectedMethod);

  return (
    <>
      <IconButton onClick={() => setQrModalOpen(true)} color="primary" aria-label="View QR code" sx={{ mt: 1 }}>
        <QrCodeIcon />
      </IconButton>
      <QRPreviewModal
        open={qrModalOpen}
        onClose={() => setQrModalOpen(false)}
        qrCodeUrl={qrCodeUrl}
        methodName={methodName}
      />
    </>
  );
};

interface ScoutCustodyToggleProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled: boolean;
}

/**
 * Create-mode opt-out of scout-custody stock consumption. Edit mode never
 * renders it — updateOrder has no fulfillmentMode field.
 */
const ScoutCustodyToggle: React.FC<ScoutCustodyToggleProps> = ({ checked, onChange, disabled }) => (
  <FormControlLabel
    control={<Switch checked={checked} onChange={(_, next) => onChange(next)} disabled={disabled} />}
    label="Consume With Scout custody stock"
  />
);

interface PaymentNotesFormProps {
  paymentMethod: string;
  setPaymentMethod: (value: string) => void;
  notes: string;
  setNotes: (value: string) => void;
  loading: boolean;
  paymentMethods: PaymentMethodOption[];
  paymentMethodsLoading: boolean;
  canViewQR: boolean;
  isEditing: boolean;
  consumeScoutCustody: boolean;
  setConsumeScoutCustody: (value: boolean) => void;
}

const PaymentNotesForm: React.FC<PaymentNotesFormProps> = ({
  paymentMethod,
  setPaymentMethod,
  notes,
  setNotes,
  loading,
  paymentMethods,
  paymentMethodsLoading,
  canViewQR,
  isEditing,
  consumeScoutCustody,
  setConsumeScoutCustody,
}) => {
  const selectedMethod = paymentMethods.find((m) => m.name === paymentMethod) ?? null;
  // Only disable based on mutation loading, NOT query loading
  // If payment methods query fails, user should still be able to interact with the form
  const isFormDisabled = loading;

  return (
    <Paper sx={{ p: 3, mb: 3 }}>
      <Typography variant="h6" gutterBottom>
        Payment & Notes
      </Typography>
      <Stack spacing={2}>
        <Stack direction="row" spacing={1} alignItems="flex-start" flexWrap="wrap">
          <FormControl fullWidth disabled={isFormDisabled}>
            <InputLabel>Payment Method</InputLabel>
            <Select value={paymentMethod} onChange={(e) => setPaymentMethod(e.target.value)} label="Payment Method">
              {renderPaymentMethodOptions(paymentMethods, paymentMethodsLoading)}
            </Select>
          </FormControl>
          <QRButtonWithModal selectedMethod={selectedMethod} canViewQR={canViewQR} />
        </Stack>
        <TextField
          fullWidth
          label="Notes"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          multiline
          rows={3}
          disabled={loading}
        />
        {!isEditing && (
          <ScoutCustodyToggle
            checked={consumeScoutCustody}
            onChange={setConsumeScoutCustody}
            disabled={loading}
          />
        )}
      </Stack>
    </Paper>
  );
};

interface OrderHeaderProps {
  isEditing: boolean;
  onCancel: () => void;
}

const OrderHeader: React.FC<OrderHeaderProps> = ({ isEditing, onCancel }) => (
  <Stack direction="row" alignItems="center" spacing={2} flexWrap="wrap" mb={3}>
    <IconButton onClick={onCancel} edge="start" aria-label="Back to orders">
      <ArrowBackIcon />
    </IconButton>
    <Typography variant="h4">{isEditing ? 'Edit Order' : 'Create Order'}</Typography>
  </Stack>
);

interface OrderErrorAlertProps {
  error: string | null;
  onClose: () => void;
}

const OrderErrorAlert: React.FC<OrderErrorAlertProps> = ({ error, onClose }) => {
  if (!error) {
    return null;
  }
  return (
    <Alert severity="error" sx={{ mb: 3 }} onClose={onClose}>
      {error}
    </Alert>
  );
};

interface OrderActionsProps {
  isEditing: boolean;
  loading: boolean;
  customerName: string;
  hasValidPaymentMethod: boolean;
  onCancel: () => void;
  onSubmit: () => void;
}

const OrderActions: React.FC<OrderActionsProps> = ({
  isEditing,
  loading,
  customerName,
  hasValidPaymentMethod,
  onCancel,
  onSubmit,
}) => {
  const submitLabel = getSubmitLabel(isEditing, loading);
  const isDisabled = loading || !customerName.trim() || !hasValidPaymentMethod;
  return (
    <Stack direction="row" spacing={2} justifyContent="flex-end" flexWrap="wrap">
      <Button onClick={onCancel} disabled={loading}>
        Cancel
      </Button>
      <Button variant="contained" onClick={onSubmit} disabled={isDisabled}>
        {submitLabel}
      </Button>
    </Stack>
  );
};

function getSubmitLabel(isEditing: boolean, loading: boolean): string {
  if (loading) {
    return isEditing ? 'Updating...' : 'Creating...';
  }
  return isEditing ? 'Update Order' : 'Create Order';
}

// ============================================================================
// URL Parsing Helper
// ============================================================================

interface ParsedOrderParams {
  profileId: string;
  campaignId: string;
  orderId: string | null;
  dbProfileId: string;
  dbCampaignId: string;
  dbOrderId: string | null;
  isEditing: boolean;
  ordersUrl: string;
}

function parseOrderParams(params: { profileId?: string; campaignId?: string; orderId?: string }): ParsedOrderParams {
  /* v8 ignore start -- URL params are always present when route matches; defensive fallbacks */
  const profileId = params.profileId ? decodeURIComponent(params.profileId) : '';
  const campaignId = params.campaignId ? decodeURIComponent(params.campaignId) : '';
  const orderId = params.orderId ? decodeURIComponent(params.orderId) : null;
  /* v8 ignore stop */
  return {
    profileId,
    campaignId,
    orderId,
    dbProfileId: ensureProfileId(profileId)!,
    dbCampaignId: ensureCampaignId(campaignId)!,
    dbOrderId: orderId ? ensureOrderId(orderId)! : null,
    isEditing: !!orderId,
    ordersUrl: `/scouts/${toUrlId(profileId)}/campaigns/${toUrlId(campaignId)}/orders`,
  };
}

// ============================================================================
// Submit Handler
// ============================================================================

interface SubmitOrderParams {
  formState: OrderFormState;
  urlParams: ParsedOrderParams;
  createOrder: (options: { variables: { input: ReturnType<typeof buildCreateOrderInput> } }) => Promise<unknown>;
  updateOrder: (options: { variables: { input: ReturnType<typeof buildUpdateOrderInput> } }) => Promise<unknown>;
  navigate: (path: string) => void;
  createAttemptRef: CreateAttemptRef;
}

async function submitOrder({
  formState,
  urlParams,
  createOrder,
  updateOrder,
  navigate,
  createAttemptRef,
}: SubmitOrderParams): Promise<void> {
  formState.setError(null);

  const validation = validateOrderForm(formState.customerName, formState.lineItems);
  if (!validation.isValid) {
    formState.setError(validation.error!);
    return;
  }

  if (!isValidPhoneNumber(formState.customerPhone)) {
    formState.setError(PHONE_ERROR_MESSAGE);
    return;
  }

  formState.setLoading(true);

  try {
    await executeOrderMutation(
      formState,
      urlParams,
      validation.validLineItems,
      createOrder,
      updateOrder,
      createAttemptRef,
    );
    navigate(urlParams.ordersUrl);
  } catch (err: unknown) {
    const error = err as { message?: string };
    formState.setError(error.message || 'Failed to save order');
    // Note: loading state is now handled by mutation onError callback
  }
}

async function executeOrderMutation(
  formState: OrderFormState,
  urlParams: ParsedOrderParams,
  validLineItems: LineItemInput[],
  createOrder: SubmitOrderParams['createOrder'],
  updateOrder: SubmitOrderParams['updateOrder'],
  createAttemptRef: CreateAttemptRef,
): Promise<void> {
  if (urlParams.isEditing) {
    const input = buildUpdateOrderInput(formState, urlParams.dbOrderId, validLineItems);
    await updateOrder({ variables: { input } });
    return;
  }
  const signature = buildCreateSignature(formState, validLineItems, urlParams.dbProfileId, urlParams.dbCampaignId);
  const attempt = resolveCreateAttempt(createAttemptRef, signature);
  const input = buildCreateOrderInput(formState, urlParams.dbProfileId, urlParams.dbCampaignId, validLineItems, attempt);
  await createOrder({ variables: { input } });
  createAttemptRef.current = null;
}

// ============================================================================
// Main Component
// ============================================================================
// Data Fetching Hook
// ============================================================================

interface UseOrderDataResult {
  products: GqlProduct[];
  hasWritePermission: boolean;
  isOwnerOrWrite: boolean;
  paymentMethods: PaymentMethodOption[];
  paymentMethodsLoading: boolean;
  orderLoading: boolean;
  orderData: OrderData | undefined;
}

function extractProducts(campaignData: { getCampaign: CampaignData } | undefined): GqlProduct[] {
  return campaignData?.getCampaign?.catalog?.products ?? [];
}

function checkWritePermission(profileData: { getProfile: ProfileData } | undefined): boolean {
  const profile = profileData?.getProfile;
  if (!profile) {
    return false;
  }
  return profile.isOwner || hasWriteInPermissions(profile.permissions);
}

function checkIsOwnerOrWrite(profileData: { getProfile: ProfileData } | undefined): boolean {
  const profile = profileData?.getProfile;
  if (!profile) {
    return false;
  }
  return profile.isOwner || hasWriteInPermissions(profile.permissions);
}

// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export function hasWriteInPermissions(permissions: string[] | undefined): boolean {
  return permissions?.includes('WRITE') ?? false;
}

function useOrderData(urlParams: ParsedOrderParams): UseOrderDataResult {
  const { data: campaignData } = useQuery<{ getCampaign: CampaignData }>(GET_CAMPAIGN, {
    variables: { campaignId: urlParams.dbCampaignId },
    skip: !urlParams.dbCampaignId,
  });

  const { data: profileData } = useQuery<{ getProfile: ProfileData }>(GET_PROFILE, {
    variables: { profileId: urlParams.dbProfileId },
    skip: !urlParams.dbProfileId,
  });

  const { data: orderData, loading: orderLoading } = useQuery<{
    getOrder: OrderData;
  }>(GET_ORDER, {
    variables: { orderId: urlParams.dbOrderId },
    skip: !urlParams.dbOrderId,
  });

  const { data: paymentMethodsData, loading: paymentMethodsLoading } = useQuery<{
    paymentMethodsForProfile: PaymentMethodOption[];
  }>(GET_PAYMENT_METHODS_FOR_PROFILE, {
    variables: { profileId: urlParams.dbProfileId },
    skip: !urlParams.dbProfileId,
  });

  return {
    products: extractProducts(campaignData),
    hasWritePermission: checkWritePermission(profileData),
    isOwnerOrWrite: checkIsOwnerOrWrite(profileData),
    paymentMethods: paymentMethodsData?.paymentMethodsForProfile ?? [],
    paymentMethodsLoading,
    orderLoading,
    orderData: orderData?.getOrder,
  };
}

// ============================================================================
// Loading and Error States
// ============================================================================

interface PermissionErrorProps {
  hasPermission: boolean;
}

export const PermissionError: React.FC<PermissionErrorProps> = ({ hasPermission }) => {
  if (hasPermission) {
    return null;
  }
  return <Alert severity="error">You don't have permission to edit orders</Alert>;
};

// ============================================================================
// Main Component
// ============================================================================

export const OrderEditorPage: React.FC = () => {
  const params = useParams<{
    profileId: string;
    campaignId: string;
    orderId?: string;
  }>();
  const navigate = useNavigate();
  const urlParams = parseOrderParams(params);
  const formState = useOrderForm();
  const {
    products,
    hasWritePermission,
    isOwnerOrWrite,
    paymentMethods,
    paymentMethodsLoading,
    orderLoading,
    orderData,
  } = useOrderData(urlParams);

  const [createOrder] = useMutation(CREATE_ORDER, {
    onCompleted: () => {
      formState.setLoading(false);
    },
    onError: (error) => {
      formState.setError(error.message || 'Failed to create order');
      formState.setLoading(false);
    },
  });
  const [updateOrder] = useMutation(UPDATE_ORDER, {
    onCompleted: () => {
      formState.setLoading(false);
    },
    onError: (error) => {
      formState.setError(error.message || 'Failed to update order');
      formState.setLoading(false);
    },
  });

  const { loadFromOrder, setPaymentMethod } = formState;
  const loadedOrderIdRef = useRef<string | undefined>(undefined);
  const createAttemptRef = useRef<CreateAttempt | null>(null);

  // Only load order data into the form when the order ID changes. Apollo can re-emit the same
  // order with a new object identity (for example, after a cache write), and reloading would
  // overwrite any in-progress edits the user has made.
  useEffect(() => {
    if (!orderData) {
      return;
    }
    if (loadedOrderIdRef.current === orderData.orderId) {
      return;
    }
    loadedOrderIdRef.current = orderData.orderId;
    loadFromOrder(orderData);
  }, [orderData, loadFromOrder]);

  // Set default payment method when payment methods load for a new order.
  // Uses a functional update so a stale closure value cannot clobber a payment method
  // that was already set from a loaded order or by the user.
  useEffect(() => {
    if (paymentMethods.length === 0 || orderData) return;
    setPaymentMethod((current) => current || getDefaultPaymentMethodName(paymentMethods));
  }, [paymentMethods, orderData, setPaymentMethod]);

  const handleCancel = () => navigate(urlParams.ordersUrl);

  const handleSubmit = () => {
    // Validate payment method exists before submitting
    const methodExists = paymentMethods.some((m) => m.name === formState.paymentMethod);
    // Submit button is disabled when payment method is invalid; defensive guard
    /* v8 ignore start */
    if (!methodExists) {
      formState.setError('Please select a valid payment method');
      return;
    }
    /* v8 ignore stop */
    void submitOrder({
      formState,
      urlParams,
      createOrder,
      updateOrder,
      createAttemptRef,
      navigate: (path) => {
        void navigate(path);
      },
    });
  };

  if (orderLoading) {
    return <LoadingState minHeight="200px" />;
  }

  if (!hasWritePermission) {
    return <PermissionError hasPermission={false} />;
  }

  return (
    <OrderEditorContent
      urlParams={urlParams}
      formState={formState}
      products={products}
      paymentMethods={paymentMethods}
      paymentMethodsLoading={paymentMethodsLoading}
      isOwnerOrWrite={isOwnerOrWrite}
      fulfillmentLineIds={getFulfillmentLineIds(orderData)}
      navigate={(path) => {
        void navigate(path);
      }}
      handleCancel={() => {
        void handleCancel();
      }}
      handleSubmit={() => {
        void handleSubmit();
      }}
    />
  );
};

// ============================================================================
// Order Editor Content
// ============================================================================

interface OrderEditorContentProps {
  urlParams: ParsedOrderParams;
  formState: OrderFormState;
  products: GqlProduct[];
  paymentMethods: PaymentMethodOption[];
  paymentMethodsLoading: boolean;
  isOwnerOrWrite: boolean;
  fulfillmentLineIds: ReadonlySet<string>;
  navigate: (path: string) => void;
  handleCancel: () => void;
  handleSubmit: () => void;
}

const OrderEditorContent: React.FC<OrderEditorContentProps> = ({
  urlParams,
  formState,
  products,
  paymentMethods,
  paymentMethodsLoading,
  isOwnerOrWrite,
  fulfillmentLineIds,
  navigate,
  handleCancel,
  handleSubmit,
}) => {
  const hasValidPaymentMethod = paymentMethods.some((m) => m.name === formState.paymentMethod);

  return (
    <Box>
      <OrderBreadcrumbs
        profileId={urlParams.profileId}
        onNavigate={navigate}
        onCancel={handleCancel}
        isEditing={urlParams.isEditing}
      />

      <OrderHeader isEditing={urlParams.isEditing} onCancel={handleCancel} />

      <OrderErrorAlert error={formState.error} onClose={() => formState.setError(null)} />

      <CustomerInfoForm formState={formState} loading={formState.loading} />

      <LineItemsTable
        lineItems={formState.lineItems}
        products={products}
        loading={formState.loading}
        fulfillmentLineIds={fulfillmentLineIds}
        onAddItem={formState.addLineItem}
        onRemoveItem={formState.removeLineItem}
        onItemChange={formState.updateLineItem}
      />

      <PaymentNotesForm
        paymentMethod={formState.paymentMethod}
        setPaymentMethod={formState.setPaymentMethod}
        notes={formState.notes}
        setNotes={formState.setNotes}
        loading={formState.loading}
        paymentMethods={paymentMethods}
        paymentMethodsLoading={paymentMethodsLoading}
        canViewQR={isOwnerOrWrite}
        isEditing={urlParams.isEditing}
        consumeScoutCustody={formState.consumeScoutCustody}
        setConsumeScoutCustody={formState.setConsumeScoutCustody}
      />

      <OrderActions
        isEditing={urlParams.isEditing}
        loading={formState.loading}
        customerName={formState.customerName}
        hasValidPaymentMethod={hasValidPaymentMethod}
        onCancel={handleCancel}
        onSubmit={handleSubmit}
      />
    </Box>
  );
};
