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

import React, { useState } from 'react';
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

interface MethodRowProps {
  item: PaymentMethodItem;
  isBuiltIn: boolean;
  isDeleting: boolean;
  isUploadingQR: boolean;
  onEdit: () => void;
  onDelete: () => void;
  onUploadQR: () => void;
  onDeleteQR: () => void;
}

const MethodRow: React.FC<MethodRowProps> = ({
  item,
  isBuiltIn,
  isDeleting,
  isUploadingQR,
  onEdit,
  onDelete,
  onUploadQR,
  onDeleteQR,
}) => (
  <Box sx={item.isActive === false ? { opacity: 0.6 } : undefined}>
    {item.isActive === false && (
      <Chip label="Inactive" size="small" color="default" variant="outlined" sx={{ mb: 1 }} />
    )}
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
  </Box>
);

interface PanelBodyProps {
  methods: PaymentMethodItem[];
  reservedNames: readonly string[];
  busy?: boolean;
  uploadingId?: string | null;
  deletingQrId?: string | null;
  emptyTitle?: string;
  emptyMessage?: string;
  onEdit: (item: PaymentMethodItem) => void;
  onDelete: (item: PaymentMethodItem) => void;
  onUploadQR: (item: PaymentMethodItem) => void;
  onDeleteQR: (item: PaymentMethodItem) => Promise<void>;
}

const PanelBody: React.FC<PanelBodyProps> = ({
  methods,
  reservedNames,
  busy,
  uploadingId,
  deletingQrId,
  emptyTitle = 'No Payment Methods Yet',
  emptyMessage = 'Cash and Check are always available. Add custom methods and QR codes for apps like Venmo or PayPal.',
  onEdit,
  onDelete,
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
          isDeleting={busy || deletingQrId === item.id}
          isUploadingQR={uploadingId === item.id}
          onEdit={() => onEdit(item)}
          onDelete={() => onDelete(item)}
          onUploadQR={() => onUploadQR(item)}
          onDeleteQR={() => {
            void onDeleteQR(item);
          }}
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
  isLoading?: boolean;
  qrError?: string | null;
  reservedNames: readonly string[];
  deleteLabel?: string;
  onCreate: (name: string) => Promise<void>;
  onUpdate: (method: PaymentMethodItem, newName: string) => Promise<void>;
  onDelete: (method: PaymentMethodItem) => Promise<void>;
  onUploadQr: (method: PaymentMethodItem, file: File) => Promise<void>;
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
  onDelete,
  onUploadQr,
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
        onConfirm={() => runOnSelected(selectedItem, onDelete)}
      />

      <QRUploadDialog
        open={qrOpen}
        onClose={onCloseQr}
        onUpload={(file) => runOnSelected(selectedItem, (item) => onUploadQr(item, file))}
        methodName={selectedName}
        isLoading={isLoading}
        uploadError={qrError}
      />
    </>
  );
};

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
  onUploadQr,
  onDeleteQr,
  headerAction,
}) => {
  const [createOpen, setCreateOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [qrOpen, setQrOpen] = useState(false);
  const [selectedItem, setSelectedItem] = useState<PaymentMethodItem | null>(null);

  const sortedMethods = [...methods].sort((a, b) =>
    a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }),
  );
  const existingNames = sortedMethods.map((item) => item.name);
  const customMethodCount = sortedMethods.filter((item) => !isBuiltInItem(item, reservedNames)).length;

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
    setSelectedItem(item);
    setQrOpen(true);
    onClearQrError?.();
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
        busy={busy}
        uploadingId={uploadingId}
        deletingQrId={deletingQrId}
        emptyTitle={emptyTitle}
        emptyMessage={emptyMessage}
        onEdit={openEdit}
        onDelete={openDelete}
        onUploadQR={openQr}
        onDeleteQR={onDeleteQr}
      />

      <PanelDialogs
        createOpen={createOpen}
        editOpen={editOpen}
        deleteOpen={deleteOpen}
        qrOpen={qrOpen}
        selectedItem={selectedItem}
        existingNames={existingNames}
        isLoading={busy}
        qrError={qrError}
        reservedNames={reservedNames}
        deleteLabel={deleteLabel}
        onCreate={onCreate}
        onUpdate={onUpdate}
        onDelete={onDelete}
        onUploadQr={onUploadQr}
        onCloseCreate={closeCreate}
        onCloseEdit={closeEdit}
        onCloseDelete={closeDelete}
        onCloseQr={closeQr}
      />
    </Stack>
  );
};
