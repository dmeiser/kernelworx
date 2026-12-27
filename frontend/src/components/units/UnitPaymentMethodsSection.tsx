/**
 * UnitPaymentMethodsSection - the unit's payment methods (Show & Sell, slice 2).
 *
 * Renders the shared PaymentMethodsPanel with the unit's reserved names
 * (cash, check, other), a 50-method cap, and the 'Deactivate' delete label,
 * and maps the unit fragment's payment methods onto panel rows. All writes go
 * through the unit mutations, each carrying `expectedUnitVersion: unit.version`
 * and a fresh `createIdempotencyKey()`:
 *
 * - create / rename / deactivate -> UPSERT_UNIT_PAYMENT_METHOD
 * - QR upload -> REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD (the file's SHA-256
 *   digest via sha256Hex), a direct S3 POST of the parsed `fields` JSON plus
 *   the file, then CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD (which re-checks the
 *   digest), then a refetch
 * - QR delete -> DELETE_UNIT_PAYMENT_METHOD_QR_CODE
 */

import React, { useRef, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import { Alert, Stack } from '@mui/material';

import {
  UPSERT_UNIT_PAYMENT_METHOD,
  REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  DELETE_UNIT_PAYMENT_METHOD_QR_CODE,
} from '../../lib/unitGraphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { sha256Hex } from '../../lib/sha256';
import { PaymentMethodsPanel } from '../PaymentMethodsPanel';
import type { PaymentMethodItem } from '../PaymentMethodsPanel';
import { UNIT_RESERVED_NAMES } from '../../lib/paymentMethodValidation';
import type { GqlUnitFieldsFragment } from '../../types';

/** The panel's cap on custom (non-built-in) unit payment methods. */
const UNIT_PAYMENT_METHOD_CAP = 50;

/** The pre-signed S3 POST credentials for one QR upload. */
interface UnitQrUploadInfo {
  uploadUrl: string;
  fields: string;
  s3Key: string;
}

/** Maps the unit fragment's payment methods onto panel rows. */
const toPanelItems = (unit: GqlUnitFieldsFragment): PaymentMethodItem[] =>
  unit.paymentMethods.map((method) => ({
    id: method.paymentMethodId,
    name: method.displayName,
    qrCodeUrl: method.qrCodeUrl ?? null,
    isBuiltIn: method.isBuiltIn,
    isActive: method.isActive,
  }));

/** POSTs the file to the pre-signed S3 URL with the credentials' fields. */
const uploadFileToS3 = async (uploadUrl: string, fields: string, file: File): Promise<void> => {
  const parsedFields: Record<string, string> = JSON.parse(fields);
  const formData = new FormData();
  Object.entries(parsedFields).forEach(([key, value]) => {
    formData.append(key, value);
  });
  formData.append('file', file);

  const response = await fetch(uploadUrl, { method: 'POST', body: formData });
  if (!response.ok) {
    throw new Error('Failed to upload QR code to S3');
  }
};

/** Turns a caught error into a user-facing message. */
/* v8 ignore start -- Apollo normalizes link rejections to Error instances and the upload helpers only throw Errors; the non-Error fallback is a defensive catch-all */
const toErrorMessage = (error: unknown, fallback: string): string =>
  error instanceof Error ? error.message : fallback;
/* v8 ignore stop */

export interface UnitPaymentMethodsSectionProps {
  unit: GqlUnitFieldsFragment;
  /** Refreshes the parent page after a successful mutation. */
  onUnitChanged: () => void;
}

export const UnitPaymentMethodsSection: React.FC<UnitPaymentMethodsSectionProps> = ({
  unit,
  onUnitChanged,
}) => {
  const [uploadingId, setUploadingId] = useState<string | null>(null);
  const [deletingQrId, setDeletingQrId] = useState<string | null>(null);
  const [qrError, setQrError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const qrOperationRef = useRef(false);

  const [upsertMethod, { loading: upsertLoading }] = useMutation(UPSERT_UNIT_PAYMENT_METHOD, {
    onCompleted: () => {
      onUnitChanged();
    },
    onError: (error) => {
      setMutationError(toErrorMessage(error, 'Failed to update payment method'));
      onUnitChanged();
    },
  });

  const [requestUpload] = useMutation<{ requestUnitPaymentMethodQrUpload: UnitQrUploadInfo }>(
    REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  );

  const [confirmUpload] = useMutation(CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD);

  const [deleteQr] = useMutation(DELETE_UNIT_PAYMENT_METHOD_QR_CODE);

  const panelMethods = toPanelItems(unit);
  const busy = upsertLoading || uploadingId !== null || deletingQrId !== null;

  const handleCreate = async (name: string) => {
    setMutationError(null);
    await upsertMethod({
      variables: {
        input: {
          unitId: unit.unitId,
          expectedUnitVersion: unit.version,
          displayName: name,
          isActive: true,
          idempotencyKey: createIdempotencyKey(),
        },
      },
    });
  };

  const handleUpdate = async (method: PaymentMethodItem, newName: string) => {
    setMutationError(null);
    await upsertMethod({
      variables: {
        input: {
          unitId: unit.unitId,
          expectedUnitVersion: unit.version,
          paymentMethodId: method.id,
          displayName: newName,
          idempotencyKey: createIdempotencyKey(),
        },
      },
    });
  };

  const handleDeactivate = async (method: PaymentMethodItem) => {
    setMutationError(null);
    await upsertMethod({
      variables: {
        input: {
          unitId: unit.unitId,
          expectedUnitVersion: unit.version,
          paymentMethodId: method.id,
          isActive: false,
          idempotencyKey: createIdempotencyKey(),
        },
      },
    });
  };

  const handleReactivate = async (method: PaymentMethodItem) => {
    setMutationError(null);
    await upsertMethod({
      variables: {
        input: {
          unitId: unit.unitId,
          expectedUnitVersion: unit.version,
          paymentMethodId: method.id,
          isActive: true,
          idempotencyKey: createIdempotencyKey(),
        },
      },
    });
  };

  const handleUploadQr = async (method: PaymentMethodItem, file: File) => {
    if (qrOperationRef.current) {
      throw new Error('A QR operation is already in progress');
    }
    qrOperationRef.current = true;
    setQrError(null);
    setUploadingId(method.id);

    try {
      const digest = await sha256Hex(file);
      const uploadData = await requestUpload({
        variables: {
          input: {
            unitId: unit.unitId,
            paymentMethodId: method.id,
            contentType: file.type,
            sha256Hex: digest,
            fileSizeBytes: file.size,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });

      /* v8 ignore start - Apollo resolves data on success; defensive guard */
      if (!uploadData.data) {
        throw new Error('Failed to request QR upload');
      }
      /* v8 ignore stop */

      const { uploadUrl, fields, s3Key } = uploadData.data.requestUnitPaymentMethodQrUpload;
      await uploadFileToS3(uploadUrl, fields, file);

      await confirmUpload({
        variables: {
          input: {
            unitId: unit.unitId,
            paymentMethodId: method.id,
            expectedUnitVersion: unit.version,
            uploadS3Key: s3Key,
            expectedSha256Hex: digest,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });

      onUnitChanged();
    } catch (error) {
      setQrError(toErrorMessage(error, 'Failed to upload QR code'));
      onUnitChanged();
      throw error;
    } finally {
      qrOperationRef.current = false;
      setUploadingId(null);
    }
  };

  const handleDeleteQr = async (method: PaymentMethodItem) => {
    if (qrOperationRef.current) {
      return;
    }
    qrOperationRef.current = true;
    setDeletingQrId(method.id);
    try {
      await deleteQr({
        variables: {
          input: {
            unitId: unit.unitId,
            paymentMethodId: method.id,
            expectedUnitVersion: unit.version,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
      onUnitChanged();
    } catch (error) {
      setMutationError(toErrorMessage(error, 'Failed to delete QR code'));
      onUnitChanged();
    } finally {
      qrOperationRef.current = false;
      setDeletingQrId(null);
    }
  };

  return (
    <Stack spacing={2}>
      {mutationError && (
        <Alert severity="error" onClose={() => setMutationError(null)}>
          {mutationError}
        </Alert>
      )}
      <PaymentMethodsPanel
        methods={panelMethods}
        reservedNames={UNIT_RESERVED_NAMES}
        maxCustomMethods={UNIT_PAYMENT_METHOD_CAP}
        deleteLabel="Deactivate"
        emptyTitle="No Payment Methods Yet"
        emptyMessage="Cash, Check, and Other are built in. Add custom methods and QR codes for apps like Venmo or PayPal."
        busy={busy}
        uploadingId={uploadingId}
        deletingQrId={deletingQrId}
        qrError={qrError}
        onClearQrError={() => setQrError(null)}
        onCreate={handleCreate}
        onUpdate={handleUpdate}
        onDelete={handleDeactivate}
        onReactivate={handleReactivate}
        onUploadQr={handleUploadQr}
        onDeleteQr={handleDeleteQr}
      />
    </Stack>
  );
};
