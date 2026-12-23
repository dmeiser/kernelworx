/**
 * OrderEditorPage - Page for creating or editing an order
 */

import React, { useEffect, useRef } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery, useMutation } from '@apollo/client/react';
import { Box, Button, Stack, Typography, IconButton, Alert } from '@mui/material';
import { ArrowBack as ArrowBackIcon } from '@mui/icons-material';
import {
  CREATE_ORDER,
  UPDATE_ORDER,
  GET_ORDER,
  GET_CAMPAIGN,
  GET_PROFILE,
  GET_PAYMENT_METHODS_FOR_PROFILE,
} from '../lib/graphql';
import { LoadingState } from '../components/LoadingState';
import { NavBreadcrumbs } from '../components/NavBreadcrumbs';
import { OrderEntryFields } from '../components/OrderEntryForm';
import {
  PHONE_ERROR_MESSAGE,
  buildAddressInput,
  getDefaultPaymentMethodName,
  hasWriteInPermissions,
  isValidPhoneNumber,
  validateOrderForm,
  type PaymentMethodOption,
} from '../lib/orderEntry';
import { ensureProfileId, ensureCampaignId, ensureOrderId, toUrlId } from '../lib/ids';
import { useOrderForm, type OrderFormState, type LineItemInput } from '../hooks/useOrderForm';
import type { GqlProduct, GqlCatalog, GqlAddress, GqlLineItem } from '../types';

interface CampaignData {
  campaignId: string;
  catalog?: GqlCatalog;
}

interface ProfileData {
  profileId: string;
  isOwner: boolean;
  permissions?: readonly string[] | null;
}

interface OrderData {
  orderId: string;
  customerName?: string;
  customerPhone?: string;
  customerAddress?: GqlAddress;
  paymentMethod?: string;
  notes?: string;
  lineItems: GqlLineItem[];
  catalog?: GqlCatalog;
}

function buildCreateOrderInput(
  formState: OrderFormState,
  dbProfileId: string,
  dbCampaignId: string,
  validLineItems: LineItemInput[],
) {
  return {
    profileId: dbProfileId,
    campaignId: dbCampaignId,
    customerName: formState.customerName.trim(),
    customerPhone: formState.customerPhone.trim() || null,
    customerAddress: buildAddressInput(formState),
    orderDate: new Date().toISOString(),
    paymentMethod: formState.paymentMethod,
    lineItems: validLineItems.map(({ productId, quantity }) => ({ productId, quantity })),
    notes: formState.notes.trim() || null,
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
    lineItems: validLineItems.map(({ productId, quantity, lineItemId }) => ({
      productId,
      quantity,
      ...(lineItemId ? { lineItemId } : {}),
    })),
    notes: formState.notes.trim() || null,
  };
}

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

const OrderHeader: React.FC<{ isEditing: boolean; onCancel: () => void }> = ({ isEditing, onCancel }) => (
  <Stack direction="row" alignItems="center" spacing={2} flexWrap="wrap" mb={3}>
    <IconButton onClick={onCancel} edge="start" aria-label="Back to orders">
      <ArrowBackIcon />
    </IconButton>
    <Typography variant="h4">{isEditing ? 'Edit Order' : 'Create Order'}</Typography>
  </Stack>
);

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

interface SubmitOrderParams {
  formState: OrderFormState;
  urlParams: ParsedOrderParams;
  createOrder: (options: { variables: { input: ReturnType<typeof buildCreateOrderInput> } }) => Promise<unknown>;
  updateOrder: (options: { variables: { input: ReturnType<typeof buildUpdateOrderInput> } }) => Promise<unknown>;
  navigate: (path: string) => void;
}

async function submitOrder({
  formState,
  urlParams,
  createOrder,
  updateOrder,
  navigate,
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
    await executeOrderMutation(formState, urlParams, validation.validLineItems, createOrder, updateOrder);
    navigate(urlParams.ordersUrl);
  } catch (err: unknown) {
    const error = err as { message?: string };
    formState.setError(error.message || 'Failed to save order');
  }
}

async function executeOrderMutation(
  formState: OrderFormState,
  urlParams: ParsedOrderParams,
  validLineItems: LineItemInput[],
  createOrder: SubmitOrderParams['createOrder'],
  updateOrder: SubmitOrderParams['updateOrder'],
): Promise<void> {
  if (urlParams.isEditing) {
    const input = buildUpdateOrderInput(formState, urlParams.dbOrderId, validLineItems);
    await updateOrder({ variables: { input } });
  } else {
    const input = buildCreateOrderInput(formState, urlParams.dbProfileId, urlParams.dbCampaignId, validLineItems);
    await createOrder({ variables: { input } });
  }
}

interface UseOrderDataResult {
  products: GqlProduct[];
  hasWritePermission: boolean;
  isOwnerOrWrite: boolean;
  paymentMethods: PaymentMethodOption[];
  paymentMethodsLoading: boolean;
  orderLoading: boolean;
  orderData: OrderData | undefined;
  orderError: Error | undefined;
  retryOrder: () => Promise<unknown>;
}

function extractProducts(campaignData: { getCampaign: CampaignData } | undefined): GqlProduct[] {
  return campaignData?.getCampaign?.catalog?.products ?? [];
}

// The Order's own originating catalog, resolved by the Order.catalog field
// pipeline. An edit renders against this, not the Scout Campaign's current
// catalog — a Scout that left a Unit Campaign and switched catalogs would
// otherwise render '—'/0.00 for lines sold under the originating catalog.
function extractOrderProducts(orderData: { getOrder: OrderData } | undefined): GqlProduct[] {
  return orderData?.getOrder?.catalog?.products ?? [];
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

// Extracted optional-value helpers keep useOrderData's eslint complexity <= 5.
function resolvePaymentMethods(
  paymentMethodsData: { paymentMethodsForProfile: PaymentMethodOption[] } | undefined,
): PaymentMethodOption[] {
  return paymentMethodsData?.paymentMethodsForProfile ?? [];
}

function resolveLoadedOrder(orderData: { getOrder: OrderData } | undefined): OrderData | undefined {
  return orderData?.getOrder;
}

function useOrderData(urlParams: ParsedOrderParams): UseOrderDataResult {
  // Extracted skip helpers keep this function's eslint complexity <= 5.
  const campaignSkip = !urlParams.dbCampaignId || urlParams.isEditing;
  const profileSkip = !urlParams.dbProfileId;
  const orderSkip = !urlParams.dbOrderId;

  const { data: campaignData } = useQuery<{ getCampaign: CampaignData }>(GET_CAMPAIGN, {
    variables: { campaignId: urlParams.dbCampaignId },
    // Edit mode prices against Order.catalog, so the Scout Campaign's current
    // catalog is not needed; skip the query to avoid the extra round-trip.
    skip: campaignSkip,
  });

  const { data: profileData } = useQuery<{ getProfile: ProfileData }>(GET_PROFILE, {
    variables: { profileId: urlParams.dbProfileId },
    skip: profileSkip,
  });

  const {
    data: orderData,
    loading: orderLoading,
    error: orderError,
    refetch: retryOrder,
  } = useQuery<{
    getOrder: OrderData;
  }>(GET_ORDER, {
    variables: { orderId: urlParams.dbOrderId },
    skip: orderSkip,
    fetchPolicy: 'network-only',
  });

  const { data: paymentMethodsData, loading: paymentMethodsLoading } = useQuery<{
    paymentMethodsForProfile: PaymentMethodOption[];
  }>(GET_PAYMENT_METHODS_FOR_PROFILE, {
    variables: { profileId: urlParams.dbProfileId },
    skip: profileSkip,
  });

  // Extracted product-selection helper keeps this function's eslint complexity <= 5.
  const sourceProducts = urlParams.isEditing
    ? extractOrderProducts(orderData)
    : extractProducts(campaignData);
  // Extracted optional-value helpers keep this function's eslint complexity <= 5.
  const paymentMethodsList = resolvePaymentMethods(paymentMethodsData);
  const loadedOrder = resolveLoadedOrder(orderData);

  return {
    products: sourceProducts,
    hasWritePermission: checkWritePermission(profileData),
    isOwnerOrWrite: checkIsOwnerOrWrite(profileData),
    paymentMethods: paymentMethodsList,
    paymentMethodsLoading,
    orderLoading,
    orderData: loadedOrder,
    orderError,
    retryOrder,
  };
}

interface PermissionErrorProps {
  hasPermission: boolean;
}

export const PermissionError: React.FC<PermissionErrorProps> = ({ hasPermission }) => {
  if (hasPermission) {
    return null;
  }
  return <Alert severity="error">You don't have permission to edit orders</Alert>;
};

interface OrderLoadErrorProps {
  error: Error | undefined;
  onRetry: () => void;
}

const OrderLoadError: React.FC<OrderLoadErrorProps> = ({ error, onRetry }) => (
  <Stack spacing={2} alignItems="flex-start" sx={{ mb: 3 }}>
    <Alert severity="error" sx={{ width: '100%' }}>
      {error?.message || 'Failed to load order. Please try again.'}
    </Alert>
    <Button variant="outlined" onClick={onRetry}>
      Retry
    </Button>
  </Stack>
);

type OrderEditorGate = 'loading' | 'load-error' | 'forbidden' | 'ready';

function resolveOrderGate(
  isEditing: boolean,
  orderLoading: boolean,
  orderData: OrderData | undefined,
  hasWritePermission: boolean,
): OrderEditorGate {
  if (orderLoading) {
    return 'loading';
  }
  // An Order whose originating catalog is missing (the pipeline nulls the field
  // when the catalog row is gone) cannot price its lines, so treat it as a load
  // error rather than rendering '—'/$0.00 and walking into a refused update.
  if (isEditing && missingCatalog(orderData)) {
    return 'load-error';
  }
  if (!hasWritePermission) {
    return 'forbidden';
  }
  return 'ready';
}

// Extracted helper keeps resolveOrderGate's eslint complexity <= 5 by moving the
// catalog-presence test out of the gate function.
function missingCatalog(orderData: OrderData | undefined): boolean {
  return !orderData || !orderData.catalog;
}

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
    orderError,
    retryOrder,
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

  useEffect(() => {
    if (!orderData || orderLoading) {
      return;
    }
    if (loadedOrderIdRef.current === orderData.orderId) {
      return;
    }
    loadedOrderIdRef.current = orderData.orderId;
    loadFromOrder(orderData);
  }, [orderData, orderLoading, loadFromOrder]);

  useEffect(() => {
    if (paymentMethods.length === 0 || orderData) return;
    setPaymentMethod((current) => current || getDefaultPaymentMethodName(paymentMethods));
  }, [paymentMethods, orderData, setPaymentMethod]);

  const handleCancel = () => {
    void navigate(urlParams.ordersUrl);
  };

  const handleSubmit = () => {
    const methodExists = paymentMethods.some((m) => m.name === formState.paymentMethod);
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
      navigate: (path) => {
        void navigate(path);
      },
    });
  };

  const gate = resolveOrderGate(urlParams.isEditing, orderLoading, orderData, hasWritePermission);

  if (gate === 'loading') {
    return <LoadingState minHeight="200px" />;
  }

  if (gate === 'load-error') {
    return (
      <Box>
        <OrderHeader isEditing={urlParams.isEditing} onCancel={handleCancel} />
        <OrderLoadError
          error={orderError}
          onRetry={() => {
            void retryOrder();
          }}
        />
      </Box>
    );
  }

  if (gate === 'forbidden') {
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

interface OrderEditorContentProps {
  urlParams: ParsedOrderParams;
  formState: OrderFormState;
  products: GqlProduct[];
  paymentMethods: PaymentMethodOption[];
  paymentMethodsLoading: boolean;
  isOwnerOrWrite: boolean;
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

      <OrderEntryFields
        formState={formState}
        products={products}
        paymentMethods={paymentMethods}
        paymentMethodsLoading={paymentMethodsLoading}
        canViewQR={isOwnerOrWrite}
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
