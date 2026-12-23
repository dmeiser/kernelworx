/**
 * Shared Order-entry form sections.
 *
 * Extracted from `OrderEditorPage` so the established editor and the Show & Sell
 * door-to-door custody sale (`OrderFulfillmentPanel`) render the same customer
 * details, product lines, structured payment-method dropdown, QR preview, and notes.
 */

import React, { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import { Add as AddIcon, Delete as DeleteIcon, QrCode as QrCodeIcon } from '@mui/icons-material';
import { QrCodeImage } from './QrCodeImage';
import { StateAutocomplete } from './StateAutocomplete';
import { formatCurrency, formatPhoneNumber } from '../lib/api-utils';
import {
  calculateTotal,
  getQRModalData,
  paymentMethodForName,
  resolveOrderEntryTestIds,
  type OrderEntryProduct,
  type OrderEntryTestIds,
  type PaymentMethodOption,
} from '../lib/orderEntry';
import type { OrderFormState, LineItemInput } from '../hooks/useOrderForm';

export type { OrderEntryTestIds, PaymentMethodOption } from '../lib/orderEntry';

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

const QRButtonWithModal: React.FC<{ selectedMethod: PaymentMethodOption | null; canViewQR: boolean }> = ({
  selectedMethod,
  canViewQR,
}) => {
  const [qrModalOpen, setQrModalOpen] = useState(false);
  const { qrCodeUrl, methodName } = getQRModalData(selectedMethod);
  if (!canViewQR || qrCodeUrl === null) return null;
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

function renderPaymentMethodOptions(
  paymentMethods: readonly PaymentMethodOption[],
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

interface CustomerInfoFormProps {
  formState: OrderFormState;
  loading: boolean;
  testIds: OrderEntryTestIds;
}

const CustomerInfoForm: React.FC<CustomerInfoFormProps> = ({ formState, loading, testIds }) => {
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
          data-testid={testIds.customerName}
        />
        <TextField
          fullWidth
          label="Phone Number"
          value={formState.customerPhone}
          onChange={(e) => formState.setCustomerPhone(e.target.value)}
          onBlur={handlePhoneBlur}
          placeholder="(555) 123-4567"
          disabled={loading}
          data-testid={testIds.customerPhone}
        />
        <TextField
          fullWidth
          label="Street Address"
          value={formState.street}
          onChange={(e) => formState.setStreet(e.target.value)}
          disabled={loading}
          data-testid={testIds.street}
        />
        <Stack direction="row" spacing={2} flexWrap="wrap">
          <TextField
            fullWidth
            label="City"
            value={formState.city}
            onChange={(e) => formState.setCity(e.target.value)}
            disabled={loading}
            sx={{ flex: '1 1 140px' }}
            data-testid={testIds.city}
          />
          <StateAutocomplete
            value={formState.state}
            onChange={formState.setState}
            disabled={loading}
            data-testid={testIds.state}
            sx={{ width: 100, flex: '0 0 auto' }}
          />
          <TextField
            label="Zip Code"
            value={formState.zipCode}
            onChange={(e) => formState.setZipCode(e.target.value)}
            sx={{ width: 120, flex: '0 0 auto' }}
            disabled={loading}
            data-testid={testIds.zipCode}
          />
        </Stack>
      </Stack>
    </Paper>
  );
};

// A line that has already been fulfilled cannot drop below the fulfilled count
// or be removed: the mutation server rejects both, so the form locks them here
// rather than letting the caller walk into a refused update.
function quantityFloor(item: LineItemInput): number {
  return Math.max(1, item.fulfilledQuantity ?? 0);
}

function isLineFulfilled(item: LineItemInput): boolean {
  return (item.fulfilledQuantity ?? 0) > 0;
}

function removeDisabled(loading: boolean, canRemove: boolean, item: LineItemInput): boolean {
  return loading || !canRemove || isLineFulfilled(item);
}

interface LineItemRowProps {
  item: LineItemInput;
  index: number;
  products: readonly OrderEntryProduct[];
  loading: boolean;
  canRemove: boolean;
  testIds: OrderEntryTestIds;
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
  testIds,
  onProductChange,
  onQuantityChange,
  onRemove,
}) => {
  const product = products.find((p) => p.productId === item.productId);
  const subtotal = product ? product.price * item.quantity : 0;

  return (
    <TableRow>
      <TableCell>
        <Select
          fullWidth
          value={item.productId}
          onChange={(e) => onProductChange(e.target.value)}
          // A fulfilled line may not change product (the mutation server rejects
          // it), so lock the Select the same way the remove button is locked.
          disabled={loading || isLineFulfilled(item)}
          size="small"
          data-testid={testIds.lineProduct(index)}
        >
          {products.map((p) => (
            <MenuItem key={p.productId} value={p.productId}>
              {p.productName}
            </MenuItem>
          ))}
        </Select>
      </TableCell>
      <TableCell align="right">
        <TextField
          type="number"
          value={item.rawQuantity ?? item.quantity}
          onChange={(e) => onQuantityChange(e.target.value)}
          disabled={loading}
          size="small"
          sx={{ width: 80 }}
          inputProps={{ min: quantityFloor(item), max: 1_000_000, step: 1 }}
          data-testid={testIds.lineQuantity(index)}
        />
      </TableCell>
      <TableCell align="right">{product ? formatCurrency(product.price) : '—'}</TableCell>
      <TableCell align="right">{formatCurrency(subtotal)}</TableCell>
      <TableCell align="right">
        <IconButton
          size="small"
          onClick={onRemove}
          disabled={removeDisabled(loading, canRemove, item)}
          color="error"
          aria-label="Remove product"
          data-testid={testIds.removeLine(index)}
        >
          <DeleteIcon fontSize="small" />
        </IconButton>
      </TableCell>
    </TableRow>
  );
};

interface LineItemsTableProps {
  lineItems: LineItemInput[];
  products: readonly OrderEntryProduct[];
  loading: boolean;
  testIds: OrderEntryTestIds;
  onAddItem: () => void;
  onRemoveItem: (index: number) => void;
  onItemChange: (index: number, field: 'productId' | 'quantity', value: string) => void;
}

const LineItemsTable: React.FC<LineItemsTableProps> = ({
  lineItems,
  products,
  loading,
  testIds,
  onAddItem,
  onRemoveItem,
  onItemChange,
}) => {
  const total = calculateTotal(lineItems, products);
  const canRemoveItems = lineItems.length > 1;

  return (
    <Paper sx={{ p: 3, mb: 3 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1} mb={2}>
        <Typography variant="h6">Products</Typography>
        <Button startIcon={<AddIcon />} onClick={onAddItem} disabled={loading} data-testid={testIds.addLine}>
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
                key={item.lineItemId ?? `new-${index}`}
                item={item}
                index={index}
                products={products}
                loading={loading}
                canRemove={canRemoveItems}
                testIds={testIds}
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
        <Typography variant="h6">Total: {formatCurrency(total)}</Typography>
      </Box>
    </Paper>
  );
};

interface PaymentNotesFormProps {
  paymentMethod: string;
  setPaymentMethod: (value: string) => void;
  notes: string;
  setNotes: (value: string) => void;
  loading: boolean;
  paymentMethods: readonly PaymentMethodOption[];
  paymentMethodsLoading: boolean;
  paymentMethodsUnavailable: boolean;
  canViewQR: boolean;
  testIds: OrderEntryTestIds;
}

const PaymentNotesForm: React.FC<PaymentNotesFormProps> = ({
  paymentMethod,
  setPaymentMethod,
  notes,
  setNotes,
  loading,
  paymentMethods,
  paymentMethodsLoading,
  paymentMethodsUnavailable,
  canViewQR,
  testIds,
}) => {
  const selectedMethod = paymentMethodForName(paymentMethods, paymentMethod);

  return (
    <Paper sx={{ p: 3, mb: 3 }}>
      <Typography variant="h6" gutterBottom>
        Payment & Notes
      </Typography>
      <Stack spacing={2}>
        {paymentMethodsUnavailable ? (
          <TextField
            fullWidth
            label="Payment method"
            value={paymentMethod}
            onChange={(e) => setPaymentMethod(e.target.value)}
            disabled={loading}
            helperText="Cash and Check are always accepted; enter the Scout campaign's custom payment method name if used."
            data-testid={testIds.paymentMethod}
          />
        ) : (
          <Stack direction="row" spacing={1} alignItems="flex-start" flexWrap="wrap">
            <FormControl fullWidth disabled={loading} data-testid={testIds.paymentMethod}>
              <InputLabel>Payment Method</InputLabel>
              <Select
                value={paymentMethod}
                onChange={(e) => setPaymentMethod(e.target.value)}
                label="Payment Method"
              >
                {renderPaymentMethodOptions(paymentMethods, paymentMethodsLoading)}
              </Select>
            </FormControl>
            <QRButtonWithModal selectedMethod={selectedMethod} canViewQR={canViewQR} />
          </Stack>
        )}
        <TextField
          fullWidth
          label="Notes"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          multiline
          rows={3}
          disabled={loading}
          data-testid={testIds.notes}
        />
      </Stack>
    </Paper>
  );
};

export interface OrderEntryFieldsProps {
  formState: OrderFormState;
  products: readonly OrderEntryProduct[];
  paymentMethods: readonly PaymentMethodOption[];
  paymentMethodsLoading?: boolean;
  /** True when the caller is not authorized to list the profile's payment methods. */
  paymentMethodsUnavailable?: boolean;
  canViewQR: boolean;
  testIds?: Partial<OrderEntryTestIds>;
}

/** The shared Order-entry sections: customer, products, and payment/notes. */
export const OrderEntryFields: React.FC<OrderEntryFieldsProps> = ({
  formState,
  products,
  paymentMethods,
  paymentMethodsLoading = false,
  paymentMethodsUnavailable = false,
  canViewQR,
  testIds,
}) => {
  const loading = formState.loading;
  const resolvedTestIds = resolveOrderEntryTestIds(testIds);
  return (
    <>
      {formState.error ? (
        <Alert severity="error" sx={{ mb: 3 }} onClose={() => formState.setError(null)}>
          {formState.error}
        </Alert>
      ) : null}

      <CustomerInfoForm
        formState={formState}
        loading={loading}
        testIds={resolvedTestIds}
      />

      <LineItemsTable
        lineItems={formState.lineItems}
        products={products}
        loading={loading}
        testIds={resolvedTestIds}
        onAddItem={formState.addLineItem}
        onRemoveItem={formState.removeLineItem}
        onItemChange={formState.updateLineItem}
      />

      <PaymentNotesForm
        paymentMethod={formState.paymentMethod}
        setPaymentMethod={formState.setPaymentMethod}
        notes={formState.notes}
        setNotes={formState.setNotes}
        loading={loading}
        paymentMethods={paymentMethods}
        paymentMethodsLoading={paymentMethodsLoading}
        paymentMethodsUnavailable={paymentMethodsUnavailable}
        canViewQR={canViewQR}
        testIds={resolvedTestIds}
      />
    </>
  );
};
