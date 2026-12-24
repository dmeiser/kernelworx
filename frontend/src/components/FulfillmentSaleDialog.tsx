import React, { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@apollo/client/react';
import { Alert, Button, Paper, TextField, Typography } from '@mui/material';
import { GET_PAYMENT_METHODS_FOR_PROFILE } from '../lib/graphql';
import { scoutLabel } from '../lib/inventory';
import { dateToISO } from '../lib/date-utils';
import { FormDialog } from './FormDialog';
import { OrderEntryFields } from './OrderEntryForm';
import { buildAddressInput, getDefaultPaymentMethodName, validateOrderForm } from '../lib/orderEntry';
import type { PaymentMethodOption } from '../lib/orderEntry';
import { isForbiddenError } from '../lib/api-utils';
import { useOrderForm } from '../hooks/useOrderForm';

import { ORDER_NOTE, localToday, saleDraftError, saleHeaderError } from './fulfillmentPanelModel';
import type { CatalogProduct, ScoutCampaign } from './fulfillmentPanelModel';
import { useFulfillmentWrites } from './useOrderFulfillment';

export const SaleDialog: React.FC<{
  campaign: ScoutCampaign;
  products: readonly CatalogProduct[];
  writes: ReturnType<typeof useFulfillmentWrites>;
  onClose: () => void;
}> = ({ campaign, products, writes, onClose }) => {
  const formState = useOrderForm({ preserveRawQuantity: true });
  const [orderDate, setOrderDate] = useState(localToday);
  const {
    data: paymentData,
    loading: paymentMethodsLoading,
    error: paymentMethodsError,
    refetch: refetchPaymentMethods,
  } = useQuery<{
    paymentMethodsForProfile: PaymentMethodOption[];
  }>(GET_PAYMENT_METHODS_FOR_PROFILE, {
    variables: { profileId: campaign.profileId },
    // A Unit Admin without a Profile share is expected to get FORBIDDEN and use the
    // free-text fallback; the form already surfaces any write failure in the dialog.
    context: { suppressErrorToast: true },
  });
  const paymentMethods = useMemo(() => paymentData?.paymentMethodsForProfile ?? [], [paymentData]);
  const paymentMethodsForbidden = isForbiddenError(paymentMethodsError);
  const paymentMethodsReadError = paymentMethodsError && !paymentMethodsForbidden ? paymentMethodsError : null;
  const { setPaymentMethod } = formState;

  useEffect(() => {
    if (paymentMethods.length === 0) return;
    setPaymentMethod((current) => current || getDefaultPaymentMethodName(paymentMethods));
  }, [paymentMethods, setPaymentMethod]);

  const submit = async () => {
    const validation = validateOrderForm(formState.customerName, formState.lineItems);
    const error = saleHeaderError(formState) ?? saleDraftError(formState, orderDate, validation);
    if (error) {
      throw new Error(error);
    }
    formState.setLoading(true);
    try {
      await writes.sale(campaign, {
        customerName: formState.customerName.trim(),
        customerPhone: formState.customerPhone.trim() || null,
        customerAddress: buildAddressInput(formState),
        notes: formState.notes.trim() || null,
        orderDate: dateToISO(orderDate.trim()),
        paymentMethod: formState.paymentMethod.trim(),
        lineItems: validation.validLineItems.map(({ productId, quantity }) => ({ productId, quantity })),
      });
    } finally {
      formState.setLoading(false);
    }
    onClose();
  };

  return (
    <FormDialog title="Record a door-to-door sale" confirmLabel="Record sale" onCancel={onClose} onConfirm={submit}>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }} data-testid="sale-mode-note">
        {`${ORDER_NOTE} This sale is recorded as consuming ${scoutLabel(campaign)}'s held stock first.`}
      </Typography>
      {paymentMethodsReadError ? (
        <Alert
          severity="warning"
          sx={{ mb: 2 }}
          data-testid="sale-payment-read-error"
          action={
            <Button
              color="inherit"
              size="small"
              disabled={paymentMethodsLoading || formState.loading}
              onClick={() => void refetchPaymentMethods().catch(() => undefined)}
              type="button"
            >
              Retry
            </Button>
          }
        >
          Could not load this Scout's payment methods. Retry to keep your entered details.
        </Alert>
      ) : null}
      <Paper sx={{ p: 3, mb: 3 }}>
        <Typography variant="h6" gutterBottom>
          Order Details
        </Typography>
        <TextField
          fullWidth
          label="Order date"
          value={orderDate}
          onChange={(event) => setOrderDate(event.target.value)}
          disabled={formState.loading}
          helperText="YYYY-MM-DD"
          data-testid="sale-date"
        />
      </Paper>
      <OrderEntryFields
        formState={formState}
        products={products}
        paymentMethods={paymentMethods}
        paymentMethodsLoading={paymentMethodsLoading}
        paymentMethodsUnavailable={paymentMethodsForbidden}
        // The paymentMethodsForProfile pipeline strips QR URLs for callers without
        // owner/WRITE access before signing, so any QR URL returned here is authorized.
        canViewQR
        testIds={{
          customerName: 'sale-customer',
          customerPhone: 'sale-phone',
          street: 'sale-street',
          city: 'sale-city',
          state: 'sale-state',
          zipCode: 'sale-zip',
          paymentMethod: 'sale-payment',
          notes: 'sale-notes',
          addLine: 'sale-add-line',
          lineProduct: (index) => `sale-product-${index}`,
          lineQuantity: (index) => `sale-quantity-${index}`,
          removeLine: (index) => `sale-remove-line-${index}`,
        }}
      />
    </FormDialog>
  );
};
