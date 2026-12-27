/**
 * PaymentMethodsPage - Manage custom payment methods with optional QR codes
 *
 * Features:
 * - List all payment methods (alphabetically sorted)
 * - Create new custom payment methods
 * - Edit/rename payment methods
 * - Upload/delete QR codes for payment methods
 * - Delete payment methods
 *
 * Authorization: Owner only can create/update/delete. Cash and Check are global and read-only.
 *
 * The list, dialog state, and empty/loading states live in the shared
 * PaymentMethodsPanel; this page owns the GraphQL mutations, the S3 upload
 * flow, and the success/error alerts.
 */

import React, { useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery, useMutation } from '@apollo/client/react';
import { Box, Alert } from '@mui/material';

import {
  GET_MY_PAYMENT_METHODS,
  CREATE_PAYMENT_METHOD,
  UPDATE_PAYMENT_METHOD,
  DELETE_PAYMENT_METHOD,
  REQUEST_PAYMENT_METHOD_QR_UPLOAD,
  CONFIRM_PAYMENT_METHOD_QR_UPLOAD,
  DELETE_PAYMENT_METHOD_QR_CODE,
} from '../lib/graphql';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { PaymentMethodsPanel } from '../components/PaymentMethodsPanel';
import type { PaymentMethodItem } from '../components/PaymentMethodsPanel';

interface PaymentMethod {
  name: string;
  qrCodeUrl: string | null;
}

interface S3UploadInfo {
  uploadUrl: string;
  fields: string;
  s3Key: string;
}

interface RequestQRUploadData {
  requestPaymentMethodQRCodeUpload: S3UploadInfo;
}

// Message alerts component
interface MessageAlertsProps {
  successMessage: string | null;
  error: string | null;
  onDismissSuccess: () => void;
  onDismissError: () => void;
}

const MessageAlerts: React.FC<MessageAlertsProps> = ({ successMessage, error, onDismissSuccess, onDismissError }) => (
  <>
    {successMessage && (
      <Alert severity="success" sx={{ mb: 2 }} onClose={onDismissSuccess}>
        {successMessage}
      </Alert>
    )}
    {error && (
      <Alert severity="error" sx={{ mb: 2 }} onClose={onDismissError}>
        {error}
      </Alert>
    )}
  </>
);

export const PaymentMethodsPage: React.FC = () => {
  const navigate = useNavigate();

  // Error/success states
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const successTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (successTimeoutRef.current) clearTimeout(successTimeoutRef.current);
    };
  }, []);

  // Helper to show success message with auto-dismiss
  const showSuccess = (message: string) => {
    setSuccessMessage(message);
    if (successTimeoutRef.current) clearTimeout(successTimeoutRef.current);
    successTimeoutRef.current = setTimeout(() => setSuccessMessage(null), 3000);
  };

  // Query payment methods
  const {
    data,
    loading,
    error: queryError,
    refetch,
  } = useQuery<{ myPaymentMethods: PaymentMethod[] }>(GET_MY_PAYMENT_METHODS, {
    fetchPolicy: 'network-only',
  });

  // Mutation error handler
  const handleMutationError = (err: Error) => setError(err.message);

  // Mutations. Dialog open/close state lives in PaymentMethodsPanel; the
  // dialogs close themselves once their submit handler resolves.
  const [createPaymentMethod, { loading: creating }] = useMutation(CREATE_PAYMENT_METHOD, {
    onCompleted: () => {
      showSuccess('Payment method created successfully');
      refetch().catch(handleMutationError);
    },
    onError: handleMutationError,
  });

  const [updatePaymentMethod, { loading: updating }] = useMutation(UPDATE_PAYMENT_METHOD, {
    onCompleted: () => {
      showSuccess('Payment method updated successfully');
      refetch().catch(handleMutationError);
    },
    onError: handleMutationError,
  });

  const [deletePaymentMethod, { loading: deleting }] = useMutation(DELETE_PAYMENT_METHOD, {
    onCompleted: () => {
      showSuccess('Payment method deleted successfully');
      refetch().catch(handleMutationError);
    },
    onError: handleMutationError,
  });

  // QR code upload/delete states
  const [uploadingQR, setUploadingQR] = useState(false);
  const [qrUploadError, setQrUploadError] = useState<string | null>(null);
  const [uploadingMethodId, setUploadingMethodId] = useState<string | null>(null);
  const [deletingQrId, setDeletingQrId] = useState<string | null>(null);
  const [requestQRUpload] = useMutation<RequestQRUploadData>(REQUEST_PAYMENT_METHOD_QR_UPLOAD);
  const [confirmQRUpload] = useMutation(CONFIRM_PAYMENT_METHOD_QR_UPLOAD);
  const [deleteQRCode] = useMutation(DELETE_PAYMENT_METHOD_QR_CODE, {
    onCompleted: () => {
      showSuccess('QR code deleted successfully');
      refetch().catch(handleMutationError);
    },
    onError: handleMutationError,
  });

  // Panel rows: the Account query has no separate id, so the name is the id
  const panelMethods: PaymentMethodItem[] = (data?.myPaymentMethods ?? []).map((method) => ({
    id: method.name,
    name: method.name,
    qrCodeUrl: method.qrCodeUrl,
  }));

  // Handlers
  const handleCreate = async (name: string) => {
    setError(null);
    await createPaymentMethod({ variables: { name } });
  };

  const handleUpdate = async (method: PaymentMethodItem, newName: string) => {
    setError(null);
    await updatePaymentMethod({
      variables: { currentName: method.name, newName },
    });
  };

  const handleDelete = async (method: PaymentMethodItem) => {
    setError(null);
    await deletePaymentMethod({ variables: { name: method.name } });
  };

  // Helper to parse S3 fields and upload file
  const uploadToS3 = async (uploadUrl: string, fields: string, file: File): Promise<void> => {
    const parsedFields = typeof fields === 'string' ? JSON.parse(fields) : fields;
    const formData = new FormData();
    Object.entries(parsedFields).forEach(([key, value]) => {
      formData.append(key, value as string);
    });
    formData.append('file', file);

    const uploadResponse = await fetch(uploadUrl, { method: 'POST', body: formData });
    if (!uploadResponse.ok) {
      throw new Error('Failed to upload file to S3');
    }
  };

  const handleUploadQr = async (method: PaymentMethodItem, file: File) => {
    setError(null);
    setQrUploadError(null);
    setUploadingQR(true);
    setUploadingMethodId(method.id);

    try {
      // Request pre-signed upload URL
      const { data: uploadData } = await requestQRUpload({
        variables: { paymentMethodName: method.name },
      });

      /* v8 ignore start - Apollo Client returns data on success; defensive null check */
      if (!uploadData) {
        throw new Error('Failed to get upload URL');
      }
      /* v8 ignore stop */

      const { uploadUrl, fields, s3Key } = uploadData.requestPaymentMethodQRCodeUpload;

      // Upload to S3
      await uploadToS3(uploadUrl, fields, file);

      // Confirm upload
      await confirmQRUpload({
        variables: {
          paymentMethodName: method.name,
          s3Key,
        },
      });

      await refetch().catch(() => {});
      showSuccess('QR code uploaded successfully');
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Failed to upload QR code';
      setQrUploadError(message);
      throw err; // Re-throw to let dialog handle error state
    } finally {
      setUploadingQR(false);
      setUploadingMethodId(null);
    }
  };

  const handleDeleteQr = async (method: PaymentMethodItem) => {
    setError(null);
    setDeletingQrId(method.id);
    try {
      await deleteQRCode({ variables: { paymentMethodName: method.name } });
    } finally {
      setDeletingQrId(null);
    }
  };

  if (loading) {
    return <LoadingState />;
  }

  if (queryError) {
    return <ErrorAlert message={`Failed to load payment methods: ${queryError.message}`} />;
  }

  const busy = [creating, updating, deleting, uploadingQR, Boolean(deletingQrId)].some(Boolean);

  return (
    <Box>
      {/* Header */}
      <PageHeader
        title="Payment Methods"
        subtitle="Cash and Check are always available. Create custom methods and add QR codes for apps like Venmo or PayPal."
        backButton={{
          onClick: () => {
            void navigate('/settings');
          },
          label: 'Back',
          'aria-label': 'Back to settings',
        }}
      />

      {/* Success/Error Messages */}
      <MessageAlerts
        successMessage={successMessage}
        error={error}
        onDismissSuccess={() => setSuccessMessage(null)}
        onDismissError={() => setError(null)}
      />

      {/* Payment Methods List + dialogs */}
      <PaymentMethodsPanel
        methods={panelMethods}
        busy={busy}
        uploadingId={uploadingMethodId}
        deletingQrId={deletingQrId}
        qrError={qrUploadError}
        onClearQrError={() => setQrUploadError(null)}
        onCreate={handleCreate}
        onUpdate={handleUpdate}
        onDelete={handleDelete}
        onUploadQr={handleUploadQr}
        onDeleteQr={handleDeleteQr}
      />
    </Box>
  );
};
