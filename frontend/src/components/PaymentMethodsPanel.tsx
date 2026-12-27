/**
 * PaymentMethodsPanel - Reusable payment-methods list with full CRUD dialogs
 *
 * Parameterized panel shared by the Account payment-methods page and the
 * Unit Settings page (slice 2). It owns the dialog open state for create,
 * edit, delete, and QR upload, and forwards the caller's mutation callbacks.
 *
 * Features:
 * - Sorted list of payment methods rendered via PaymentMethodCard
 * - Built-in items (isBuiltIn, or reserved names) render non-editable
 * - Inactive items (isActive === false) show an "Inactive" chip, muted
 * - Optional maxCustomMethods cap disables the Add button with a hint
 * - Configurable reserved names, empty-state copy, and delete label
 * - Loading / query-error states reuse LoadingState and ErrorAlert
 */

import React, { useRef, useState } from 'react';
import { Stack, Button, Typography, Box, Chip } from '@mui/material';
import { Add as AddIcon } from '@mui/icons-material';

import { PaymentMethodCard } from './PaymentMethodCard';
import { CreatePaymentMethodDialog } from './CreatePaymentMethodDialog';
import { EditPaymentMethodDialog } from './EditPaymentMethodDialog';
import { DeletePaymentMethodDialog } from './DeletePaymentMethodDialog';
import { ConfirmDialog } from './ConfirmDialog';
import { QRUploadDialog } from './QRUploadDialog';
import { EmptyState } from './EmptyState';
import { LoadingState } from './LoadingState';
import { ErrorAlert } from './ErrorAlert';
import { RESERVED_NAMES, isReservedName } from '../lib/paymentMethodValidation';

/**
 * One payment method row as consumed by the panel. `id` identifies the row
 * for per-item loading state; Account pages can use the method name.
 */
export interface PaymentMethodItem {
  id: string;
  name: string;
  qrCodeUrl: string | null;
  isBuiltIn?: boolean;
  isActive?: boolean;
}

export interface PaymentMethodsPanelProps {
  methods: PaymentMethodItem[];
  /** Reserved names to reject; defaults to the Account list (cash, check). */
  reservedNames?: readonly string[];
  /** Optional cap on custom (non-built-in) methods; Add is disabled at the cap. */
  maxCustomMethods?: number;
  emptyTitle?: string;
  emptyMessage?: string;
  /** Confirmation verb for the delete dialog; Unit mode can pass 'Deactivate'. */
  deleteLabel?: string;
  loading?: boolean;
  queryError?: string | null;
  /** Any mutation in flight; dialogs show their loading state. */
  busy?: boolean;
  uploadingId?: string | null;
  deletingQrId?: string | null;
  qrError?: string | null;
  onClearQrError?: () => void;
  onCreate: (name: string) => Promise<void>;
  onUpdate: (method: PaymentMethodItem, newName: string) => Promise<void>;
  onDelete: (method: PaymentMethodItem) => Promise<void>;
  onUploadQr: (method: PaymentMethodItem, file: File) => Promise<void>;
  onDeleteQr: (method: PaymentMethodItem) => Promise<void>;
  onReactivate?: (method: PaymentMethodItem) => Promise<void>;
  /** Optional extra header content rendered beside the Add button. */
  headerAction?: React.ReactNode;
}

/**
 * Built-in flag for a row: explicit isBuiltIn wins, otherwise fall back to
 * the reserved-name check (cash/check are built-in everywhere).
 */
const isBuiltInItem = (item: PaymentMethodItem, reservedNames: readonly string[]): boolean =>
  item.isBuiltIn ?? isReservedName(item.name, reservedNames);

/** Hint shown beside a disabled Add button once the custom-method cap is hit. */
const getCapHint = (customMethodCount: number, maxCustomMethods?: number): string | null => {
  if (maxCustomMethods === undefined || customMethodCount < maxCustomMethods) {
    return null;
  }
  return `Maximum of ${maxCustomMethods} payment methods reached.`;
};

/** Run a dialog callback against the selected item; guard is defensive only. */
const runOnSelected = (
  selectedItem: PaymentMethodItem | null,
  action: (item: PaymentMethodItem) => Promise<void>,
): Promise<void> => {
  /* v8 ignore start - Dialog callbacks only fire while an item is selected; defensive guard */
  if (!selectedItem) return Promise.resolve();
  /* v8 ignore stop */
  return action(selectedItem);
};

interface PanelHeaderProps {
  customMethodCount: number;
  maxCustomMethods?: number;
  onAdd: () => void;
  headerAction?: React.ReactNode;
}

const PanelHeader: React.FC<PanelHeaderProps> = ({ customMethodCount, maxCustomMethods, onAdd, headerAction }) => {
  const atCap = maxCustomMethods !== undefined && customMethodCount >= maxCustomMethods;
  const capHint = getCapHint(customMethodCount, maxCustomMethods);

  return (
    <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
      <Button variant="contained" startIcon={<AddIcon />} onClick={onAdd} disabled={atCap}>
        Add Payment Method
      </Button>
      {capHint && (
        <Typography variant="caption" color="text.secondary">
          {capHint}
        </Typography>
      )}
      {headerAction}
    </Stack>
  );
};

const isQrOperationActive = (uploadingId?: string | null, deletingQrId?: string | null): boolean =>
  uploadingId != null || deletingQrId != null;

const computeDialogsLoading = (busy?: boolean, qrBusy?: boolean, methodDeleting?: boolean): boolean =>
  Boolean(busy) || Boolean(qrBusy) || Boolean(methodDeleting);

const isDialogDismissReason = (reason?: string): boolean =>
  reason === 'backdropClick' || reason === 'escapeKeyDown';

const guardLoadingDialogClose = (isLoading: boolean, onClose: () => void, reason?: string): void => {
  if (isLoading && isDialogDismissReason(reason)) return;
  onClose();
};

interface InactiveMethodRowProps {
  name: string;
  reactivateDisabled: boolean;
  onReactivate?: () => void;
}

const InactiveMethodRow: React.FC<InactiveMethodRowProps> = ({ name, reactivateDisabled, onReactivate }) => (
  <Box sx={{ border: 1, borderColor: 'divider', borderRadius: 1, p: 2, opacity: 0.8 }}>
    <Stack direction="row" spacing={2} alignItems="center" justifyContent="space-between" flexWrap="wrap">
      <Stack direction="row" spacing={1} alignItems="center">
        <Chip label="Inactive" size="small" color="default" variant="outlined" />
        <Typography variant="h6">{name}</Typography>
      </Stack>
      {onReactivate && (
        <Button variant="outlined" size="small" onClick={onReactivate} disabled={reactivateDisabled}>
          Reactivate
        </Button>
      )}
    </Stack>
  </Box>
);

interface MethodRowProps {
  item: PaymentMethodItem;
  isBuiltIn: boolean;
  isDeleting: boolean;
  isUploadingQR: boolean;
  actionsDisabled: boolean;
  onEdit: () => void;
  onDelete: () => void;
  onReactivate?: () => void;
  onUploadQR: () => void;
  onDeleteQR: () => void;
}

const MethodRow: React.FC<MethodRowProps> = ({
  item,
  isBuiltIn,
  isDeleting,
  isUploadingQR,
  actionsDisabled,
  onEdit,
  onDelete,
  onReactivate,
  onUploadQR,
  onDeleteQR,
}) => {
  if (item.isActive === false) {
    return (
      <InactiveMethodRow
        name={item.name}
        reactivateDisabled={actionsDisabled}
        onReactivate={onReactivate}
      />
    );
  }

  return (
    <PaymentMethodCard
      method={{ name: item.name, qrCodeUrl: item.qrCodeUrl }}
      isReserved={isBuiltIn}
      onEdit={onEdit}
      onDelete={onDelete}
      onUploadQR={onUploadQR}
      onDeleteQR={onDeleteQR}
      isDeleting={isDeleting}
      isUploadingQR={isUploadingQR}
    />
  );
};

interface PanelBodyProps {
  methods: PaymentMethodItem[];
  reservedNames: readonly string[];
  actionsDisabled: boolean;
  deletingMethodId: string | null;
  uploadingId?: string | null;
  deletingQrId?: string | null;
  emptyTitle?: string;
  emptyMessage?: string;
  onEdit: (item: PaymentMethodItem) => void;
  onDelete: (item: PaymentMethodItem) => void;
  onReactivate?: (item: PaymentMethodItem) => void;
  onUploadQR: (item: PaymentMethodItem) => void;
  onDeleteQR: (item: PaymentMethodItem) => void;
}

const PanelBody: React.FC<PanelBodyProps> = ({
  methods,
  reservedNames,
  actionsDisabled,
  deletingMethodId,
  uploadingId,
  deletingQrId,
  emptyTitle = 'No Payment Methods Yet',
  emptyMessage = 'Cash and Check are always available. Add custom methods and QR codes for apps like Venmo or PayPal.',
  onEdit,
  onDelete,
  onReactivate,
  onUploadQR,
  onDeleteQR,
}) => {
  const sorted = [...methods].sort((a, b) =>
    a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }),
  );

  return (
    <Stack spacing={2}>
      {sorted.map((item) => (
        <MethodRow
          key={item.id}
          item={item}
          isBuiltIn={isBuiltInItem(item, reservedNames)}
          isDeleting={deletingQrId === item.id || deletingMethodId === item.id}
          isUploadingQR={uploadingId === item.id}
          actionsDisabled={actionsDisabled}
          onEdit={() => onEdit(item)}
          onDelete={() => onDelete(item)}
          onReactivate={onReactivate ? () => onReactivate(item) : undefined}
          onUploadQR={() => onUploadQR(item)}
          onDeleteQR={() => onDeleteQR(item)}
        />
      ))}

      {sorted.length === 0 && (
        <EmptyState title={emptyTitle} message={emptyMessage} />
      )}
    </Stack>
  );
};

interface MethodDeleteDialogProps {
  open: boolean;
  methodName: string;
  /** Defaults to 'Delete'; Unit mode passes 'Deactivate'. */
  deleteLabel?: string;
  isLoading?: boolean;
  onClose: () => void;
  onConfirm: () => Promise<void>;
}

/**
 * Delete confirmation: the stock DeletePaymentMethodDialog for the default
 * 'Delete' label, or a ConfirmDialog parameterized by deleteLabel (e.g.
 * 'Deactivate' for Unit payment methods).
 */
const MethodDeleteDialog: React.FC<MethodDeleteDialogProps> = ({
  open,
  methodName,
  deleteLabel = 'Delete',
  isLoading,
  onClose,
  onConfirm,
}) =>
  deleteLabel === 'Delete' ? (
    <DeletePaymentMethodDialog
      open={open}
      onClose={onClose}
      onDelete={onConfirm}
      methodName={methodName}
      isLoading={isLoading}
    />
  ) : (
    <ConfirmDialog
      open={open}
      title={`${deleteLabel} Payment Method`}
      onClose={onClose}
      onConfirm={onConfirm}
      confirmLabel={deleteLabel}
      confirmColor="error"
      isLoading={isLoading}
      loadingLabel={`${deleteLabel}...`}
    >
      <Typography>
        Are you sure you want to {deleteLabel.toLowerCase()} the payment method{' '}
        <strong>&quot;{methodName}&quot;</strong>?
      </Typography>
    </ConfirmDialog>
  );

interface PanelDialogsProps {
  createOpen: boolean;
  editOpen: boolean;
  deleteOpen: boolean;
  qrOpen: boolean;
  selectedItem: PaymentMethodItem | null;
  existingNames: string[];
  isLoading: boolean;
  qrError?: string | null;
  reservedNames: readonly string[];
  deleteLabel?: string;
  onCreate: (name: string) => Promise<void>;
  onUpdate: (method: PaymentMethodItem, newName: string) => Promise<void>;
  onConfirmDelete: () => Promise<void>;
  onUploadFile: (file: File) => Promise<void>;
  onCloseCreate: () => void;
  onCloseEdit: () => void;
  onCloseDelete: () => void;
  onCloseQr: () => void;
}

const PanelDialogs: React.FC<PanelDialogsProps> = ({
  createOpen,
  editOpen,
  deleteOpen,
  qrOpen,
  selectedItem,
  existingNames,
  isLoading,
  qrError,
  reservedNames,
  deleteLabel,
  onCreate,
  onUpdate,
  onConfirmDelete,
  onUploadFile,
  onCloseCreate,
  onCloseEdit,
  onCloseDelete,
  onCloseQr,
}) => {
  const selectedName = selectedItem?.name ?? '';

  return (
    <>
      <CreatePaymentMethodDialog
        open={createOpen}
        onClose={onCloseCreate}
        onCreate={onCreate}
        existingNames={existingNames}
        isLoading={isLoading}
        reservedNames={reservedNames}
      />

      <EditPaymentMethodDialog
        open={editOpen}
        onClose={onCloseEdit}
        onUpdate={(_oldName, newName) => runOnSelected(selectedItem, (item) => onUpdate(item, newName))}
        currentName={selectedName}
        existingNames={existingNames}
        isLoading={isLoading}
        reservedNames={reservedNames}
      />

      <MethodDeleteDialog
        open={deleteOpen}
        methodName={selectedName}
        deleteLabel={deleteLabel}
        isLoading={isLoading}
        onClose={onCloseDelete}
        onConfirm={onConfirmDelete}
      />

      <QRUploadDialog
        open={qrOpen}
        onClose={(_event?: unknown, reason?: string) =>
          guardLoadingDialogClose(isLoading, onCloseQr, reason)
        }
        onUpload={onUploadFile}
        methodName={selectedName}
        isLoading={isLoading}
        uploadError={qrError}
      />
    </>
  );
};

const getDeletingMethodId = (inFlight: boolean, selectedItem: PaymentMethodItem | null): string | null =>
  inFlight ? (selectedItem?.id ?? null) : null;

export const PaymentMethodsPanel: React.FC<PaymentMethodsPanelProps> = ({
  methods,
  reservedNames = RESERVED_NAMES,
  maxCustomMethods,
  emptyTitle,
  emptyMessage,
  deleteLabel,
  loading,
  queryError,
  busy,
  uploadingId,
  deletingQrId,
  qrError,
  onClearQrError,
  onCreate,
  onUpdate,
  onDelete,
  onReactivate,
  onUploadQr,
  onDeleteQr,
  headerAction,
}) => {
  const [createOpen, setCreateOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [qrOpen, setQrOpen] = useState(false);
  const [selectedItem, setSelectedItem] = useState<PaymentMethodItem | null>(null);
  const [isMethodDeleteInFlight, setIsMethodDeleteInFlight] = useState(false);
  const qrOperationRef = useRef(false);

  const sortedMethods = [...methods].sort((a, b) =>
    a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }),
  );
  const existingNames = sortedMethods.map((item) => item.name);
  const customMethodCount = sortedMethods.filter(
    (item) => !isBuiltInItem(item, reservedNames) && item.isActive !== false,
  ).length;
  const qrBusy = isQrOperationActive(uploadingId, deletingQrId);
  const dialogsLoading = computeDialogsLoading(busy, qrBusy, isMethodDeleteInFlight);
  const deletingMethodId = getDeletingMethodId(isMethodDeleteInFlight, selectedItem);

  const openCreate = () => {
    setCreateOpen(true);
  };

  const openEdit = (item: PaymentMethodItem) => {
    setSelectedItem(item);
    setEditOpen(true);
  };

  const openDelete = (item: PaymentMethodItem) => {
    setSelectedItem(item);
    setDeleteOpen(true);
  };

  const openQr = (item: PaymentMethodItem) => {
    if (qrBusy || qrOperationRef.current) return;
    setSelectedItem(item);
    setQrOpen(true);
    onClearQrError?.();
  };

  const handleDeleteQr = (item: PaymentMethodItem) => {
    if (qrBusy || qrOperationRef.current) return;
    qrOperationRef.current = true;
    void onDeleteQr(item)
      .catch(() => undefined)
      .finally(() => {
        qrOperationRef.current = false;
      });
  };

  const handleUploadFile = (file: File): Promise<void> => {
    if (qrBusy || qrOperationRef.current) {
      return Promise.reject(new Error('A QR operation is already in progress'));
    }
    qrOperationRef.current = true;
    return runOnSelected(selectedItem, (item) => onUploadQr(item, file)).finally(() => {
      qrOperationRef.current = false;
    });
  };

  const handleReactivate = (item: PaymentMethodItem) => {
    if (!onReactivate || dialogsLoading) return;
    void onReactivate(item).catch(() => undefined);
  };

  const handleDeleteConfirm = async () => {
    if (!selectedItem || isMethodDeleteInFlight) return;
    setIsMethodDeleteInFlight(true);
    try {
      await onDelete(selectedItem);
    } finally {
      setIsMethodDeleteInFlight(false);
    }
  };

  const closeCreate = () => {
    setCreateOpen(false);
  };

  const closeEdit = () => {
    setEditOpen(false);
    setSelectedItem(null);
  };

  const closeDelete = () => {
    setDeleteOpen(false);
    setSelectedItem(null);
  };

  const closeQr = () => {
    setQrOpen(false);
    setSelectedItem(null);
    onClearQrError?.();
  };

  if (loading) {
    return <LoadingState />;
  }

  if (queryError) {
    return <ErrorAlert message={queryError} />;
  }

  return (
    <Stack spacing={2}>
      <PanelHeader
        customMethodCount={customMethodCount}
        maxCustomMethods={maxCustomMethods}
        onAdd={openCreate}
        headerAction={headerAction}
      />

      <PanelBody
        methods={sortedMethods}
        reservedNames={reservedNames}
        actionsDisabled={dialogsLoading}
        deletingMethodId={deletingMethodId}
        uploadingId={uploadingId}
        deletingQrId={deletingQrId}
        emptyTitle={emptyTitle}
        emptyMessage={emptyMessage}
        onEdit={openEdit}
        onDelete={openDelete}
        onReactivate={onReactivate ? handleReactivate : undefined}
        onUploadQR={openQr}
        onDeleteQR={handleDeleteQr}
      />

      <PanelDialogs
        createOpen={createOpen}
        editOpen={editOpen}
        deleteOpen={deleteOpen}
        qrOpen={qrOpen}
        selectedItem={selectedItem}
        existingNames={existingNames}
        isLoading={dialogsLoading}
        qrError={qrError}
        reservedNames={reservedNames}
        deleteLabel={deleteLabel}
        onCreate={onCreate}
        onUpdate={onUpdate}
        onConfirmDelete={handleDeleteConfirm}
        onUploadFile={handleUploadFile}
        onCloseCreate={closeCreate}
        onCloseEdit={closeEdit}
        onCloseDelete={closeDelete}
        onCloseQr={closeQr}
      />
    </Stack>
  );
};
