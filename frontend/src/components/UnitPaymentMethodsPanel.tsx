import React, { useCallback, useState } from 'react';
import { useLazyQuery, useMutation, useQuery } from '@apollo/client/react';
import {
  Box,
  Button,
  Card,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import {
  CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  CREATE_UNIT_PAYMENT_METHOD,
  DEACTIVATE_UNIT_PAYMENT_METHOD,
  DELETE_UNIT_PAYMENT_METHOD_QR_CODE,
  GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD,
  LIST_UNIT_PAYMENT_METHODS,
  REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  UPDATE_UNIT_PAYMENT_METHOD,
} from '../lib/graphql';
import { linkIsLive } from '../lib/printQr';
import { downloadBlob } from '../lib/reportExport';
import { assertHttpsUrl, S3_FETCH_OPTIONS, uploadToS3 } from '../lib/s3Upload';
import { isBuiltInMethod } from '../lib/saleDesk';
import {
  createWriteIntent,
  isPaymentMethodTakenError,
  isStaleVersionError,
  refreshQuery,
} from '../lib/units';
import type { WriteIntent } from '../lib/units';
import { ConfirmDialog } from './ConfirmDialog';
import { ErrorNote } from './ErrorAlert';
import { FormDialog } from './FormDialog';
import { LoadingState } from './LoadingState';
import { QueryGate } from './QueryGate';
import { QRUploadDialog } from './QRUploadDialog';
import { QrCodeImage } from './QrCodeImage';
import { QrPreviewModal } from './QrPreviewModal';
import type {
  GqlListUnitPaymentMethodsQuery,
  GqlS3UploadInfo,
  GqlUnit,
  GqlUnitPaymentMethod,
  GqlUnitPaymentMethodQrDownload,
} from '../types/graphql-generated';

const MAX_ACTIVE_CUSTOM_METHODS = 50;
const EXPIRED_QR_MESSAGE = 'The QR image link has expired. Close this dialog and open it again.';

interface PreviewLink {
  url: string;
  expiresAt: string;
}

function isSubmittableName(name: string): boolean {
  const trimmed = name.trim();
  return trimmed.length > 0 && trimmed.length <= 100;
}

function readMethods(data?: GqlListUnitPaymentMethodsQuery | null): GqlUnitPaymentMethod[] {
  return data?.unitPaymentMethods ?? [];
}

function countActiveCustom(methods: GqlUnitPaymentMethod[]): number {
  return methods.filter((method) => !isBuiltInMethod(method) && method.isActive).length;
}

function readDownload(
  data?: { unitPaymentMethodQrDownloadUrl?: GqlUnitPaymentMethodQrDownload } | null,
): GqlUnitPaymentMethodQrDownload | null {
  return data?.unitPaymentMethodQrDownloadUrl ?? null;
}

function resolveQrPreview(download: GqlUnitPaymentMethodQrDownload | null): PreviewLink | { error: string } {
  if (!download || !download.downloadUrl) return { error: qrDownloadFailure(undefined) };
  if (!linkIsLive(download.expiresAt, new Date())) return { error: EXPIRED_QR_MESSAGE };
  return { url: download.downloadUrl, expiresAt: download.expiresAt };
}

function attachmentName(method: GqlUnitPaymentMethod | null): string {
  const key = method?.qrCodeS3Key ?? '';
  return key.split('/').pop() || 'qr-code';
}

function nameOfMethod(method?: GqlUnitPaymentMethod | null): string {
  return method?.displayName ?? '';
}

function idOfMethod(method?: GqlUnitPaymentMethod | null): string {
  return method?.paymentMethodId ?? '';
}

interface UnitPaymentMethodsPanelProps {
  unit: GqlUnit;
}

type NameDialog = { kind: 'create' } | { kind: 'rename'; method: GqlUnitPaymentMethod };

interface PendingWrite {
  kind: 'deactivate' | 'remove-qr';
  method: GqlUnitPaymentMethod;
}

function liveRow(method: GqlUnitPaymentMethod | null, listed: GqlUnitPaymentMethod[]): GqlUnitPaymentMethod | null {
  if (!method) return null;
  return listed.find((row) => row.paymentMethodId === method.paymentMethodId) ?? method;
}

function withLiveRow(write: PendingWrite, listed: GqlUnitPaymentMethod[]): PendingWrite {
  return { ...write, method: liveRow(write.method, listed) ?? write.method };
}

export const UnitPaymentMethodsPanel: React.FC<UnitPaymentMethodsPanelProps> = ({ unit }) => {
  const [includeInactive, setIncludeInactive] = useState(false);
  const [nameDialog, setNameDialog] = useState<NameDialog | null>(null);
  const [pending, setPending] = useState<PendingWrite | null>(null);
  const [qrMethod, setQrMethod] = useState<GqlUnitPaymentMethod | null>(null);
  const [preview, setPreview] = useState<GqlUnitPaymentMethod | null>(null);
  const [previewLink, setPreviewLink] = useState<PreviewLink | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const methods = useQuery<GqlListUnitPaymentMethodsQuery>(LIST_UNIT_PAYMENT_METHODS, {
    variables: { unitId: unit.unitId, includeInactive },
  });
  const [runQrDownload] = useLazyQuery<{
    unitPaymentMethodQrDownloadUrl: GqlUnitPaymentMethodQrDownload;
  }>(GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, { fetchPolicy: 'no-cache' });
  const writes = usePaymentMethodWrites({ unitId: unit.unitId, refetch: methods.refetch, setActionError });

  const listed = readMethods(methods.data);
  const activeCustom = countActiveCustom(listed);
  const atLimit = activeCustom >= MAX_ACTIVE_CUSTOM_METHODS;

  const askToRename = useCallback((method: GqlUnitPaymentMethod) => {
    setFormError(null);
    setNameDialog({ kind: 'rename', method });
  }, []);

  const askToRetire = useCallback((method: GqlUnitPaymentMethod) => {
    setPending({ kind: 'deactivate', method });
  }, []);

  const askToRemoveQr = useCallback((method: GqlUnitPaymentMethod) => {
    setPending({ kind: 'remove-qr', method });
  }, []);

  const openPreview = useCallback(
    async (method: GqlUnitPaymentMethod): Promise<void> => {
      setPreviewError(null);
      setPreviewLink(null);
      setPreviewLoading(true);
      setPreview(method);
      try {
        const result = await runQrDownload({
          variables: { unitId: unit.unitId, paymentMethodId: method.paymentMethodId },
        });
        const resolved = resolveQrPreview(readDownload(result.data));
        if ('error' in resolved) setPreviewError(resolved.error);
        else setPreviewLink(resolved);
      } catch (error) {
        setPreviewError(qrDownloadFailure(error));
      } finally {
        setPreviewLoading(false);
      }
    },
    [runQrDownload, unit.unitId],
  );

  const submitName = useCallback(
    async (dialog: NameDialog, displayName: string): Promise<void> => {
      const failure = await writes.submitName(dialog, unit.unitId, displayName);
      setFormError(failure);
      if (!failure) setNameDialog(null);
    },
    [unit.unitId, writes],
  );

  const runPending = useCallback(
    async (write: PendingWrite): Promise<void> => {
      await writes.runPending(write);
      setPending(null);
    },
    [writes],
  );

  return (
    <QueryGate
      query={methods}
      loading={<LoadingState minHeight="200px" />}
      failure={<ErrorNote message="Could not load this Unit's payment methods." />}
    >
      <Box sx={{ pt: 2 }}>
        <ErrorNote message={actionError} onDismiss={() => setActionError(null)} />

        <MethodActions
          atLimit={atLimit}
          activeCustom={activeCustom}
          includeInactive={includeInactive}
          onToggleInactive={setIncludeInactive}
          onCreate={() => {
            setFormError(null);
            setNameDialog({ kind: 'create' });
          }}
        />

        <MethodTable
          methods={listed}
          onRename={askToRename}
          onQr={setQrMethod}
          onPreview={(method) => void openPreview(method)}
          onRemoveQr={askToRemoveQr}
          onDeactivate={askToRetire}
        />

        {nameDialog ? (
          <NameFormDialog
            dialog={nameDialog}
            formError={formError}
            onDismissError={() => setFormError(null)}
            onCancel={() => setNameDialog(null)}
            onSubmit={submitName}
          />
        ) : null}

        <QrUploadFlow method={liveRow(qrMethod, listed)} onUpload={writes.uploadQr} onClose={() => setQrMethod(null)} />

        <QrPreviewModal
          open={preview !== null}
          methodName={nameOfMethod(preview)}
          title={`QR code for ${nameOfMethod(preview)}`}
          maxWidth="sm"
          closeButtonTestId="close-qr-preview"
          onClose={() => {
            setPreview(null);
            setPreviewLink(null);
            setPreviewError(null);
          }}
        >
          <QrPreviewBody
            link={previewLink}
            failure={previewError}
            loading={previewLoading}
            methodName={nameOfMethod(preview)}
            fileName={attachmentName(preview)}
          />
        </QrPreviewModal>

        {pending ? (
          <PendingWriteDialog
            pending={withLiveRow(pending, listed)}
            onConfirm={(write) => void runPending(write)}
            onClose={() => setPending(null)}
          />
        ) : null}
      </Box>
    </QueryGate>
  );
};

interface WritesArgs {
  unitId: string;
  refetch: () => unknown;
  setActionError: (message: string | null) => void;
}

function usePaymentMethodWrites({ unitId, refetch, setActionError }: WritesArgs) {
  const [createMethod] = useMutation(CREATE_UNIT_PAYMENT_METHOD);
  const [renameMethod] = useMutation(UPDATE_UNIT_PAYMENT_METHOD);
  const [deactivateMethod] = useMutation(DEACTIVATE_UNIT_PAYMENT_METHOD);
  const [requestQr] = useMutation<{ requestUnitPaymentMethodQrUpload: GqlS3UploadInfo }>(
    REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  );
  const [confirmQr] = useMutation(CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD);
  const [deleteQr] = useMutation(DELETE_UNIT_PAYMENT_METHOD_QR_CODE);
  const createIntent = React.useRef(createWriteIntent());
  const renameIntents = React.useRef(new Map<string, WriteIntent>());
  const deactivateIntents = React.useRef(new Map<string, WriteIntent>());
  const removeQrIntents = React.useRef(new Map<string, WriteIntent>());
  const requestQrIntents = React.useRef(new Map<string, WriteIntent>());
  const confirmQrIntents = React.useRef(new Map<string, WriteIntent>());

  const failed = useCallback(
    async (error: unknown, fallback: string): Promise<string> => {
      if (isStaleWrite(error)) {
        await refreshQuery(refetch);
        return STALE_MESSAGE;
      }
      return serverSentence(error, fallback);
    },
    [refetch],
  );

  const submitName = useCallback(
    async (dialog: NameDialog, targetUnitId: string, displayName: string): Promise<string | null> => {
      try {
        if (dialog.kind === 'create') {
          await createMethod({ variables: { input: createInput(targetUnitId, displayName, createIntent.current) } });
          createIntent.current.reset();
        } else {
          const methodId = dialog.method.paymentMethodId;
          const intent = getIntent(renameIntents.current, methodId);
          await renameMethod({
            variables: { input: renameInput(dialog, targetUnitId, displayName, intent) },
          });
          intent.reset();
          renameIntents.current.delete(methodId);
        }
      } catch (error) {
        return failed(error, 'That payment method could not be saved.');
      }
      await refreshQuery(refetch);
      return null;
    },
    [createMethod, renameMethod, refetch, failed],
  );

  const runPending = useCallback(
    async (write: PendingWrite): Promise<void> => {
      const map = write.kind === 'deactivate' ? deactivateIntents.current : removeQrIntents.current;
      const methodId = write.method.paymentMethodId;
      const intent = getIntent(map, methodId);
      const input = versionedInput(unitId, write, intent);
      try {
        if (write.kind === 'deactivate') await deactivateMethod({ variables: { input } });
        else await deleteQr({ variables: { input } });
        intent.reset();
        map.delete(methodId);
      } catch (error) {
        setActionError(await failed(error, 'That change could not be made.'));
      }
      await refreshQuery(refetch);
    },
    [unitId, deactivateMethod, deleteQr, refetch, failed, setActionError],
  );

  const uploadQr = useCallback(
    async (method: GqlUnitPaymentMethod, file: File): Promise<void> => {
      const methodId = method.paymentMethodId;
      const requestIntent = getIntent(requestQrIntents.current, methodId);
      const confirmIntent = getIntent(confirmQrIntents.current, methodId);
      const requestInput = await uploadRequestInput(unitId, method, file, requestIntent);
      const requested = await requestQr({ variables: { input: requestInput } });
      const target = requested.data?.requestUnitPaymentMethodQrUpload;
      if (!target) throw new Error('The upload target could not be prepared.');
      await postQrFile(target, file, requestIntent);
      try {
        await confirmQr({ variables: { input: confirmInput(unitId, method, target.s3Key, confirmIntent) } });
        confirmIntent.reset();
        requestIntent.reset();
        confirmQrIntents.current.delete(methodId);
        requestQrIntents.current.delete(methodId);
      } catch (error) {
        if (isStaleWrite(error)) {
          requestIntent.reset();
          confirmIntent.reset();
          confirmQrIntents.current.delete(methodId);
          requestQrIntents.current.delete(methodId);
          await refreshQuery(refetch);
        }
        throw error;
      }
      await refreshQuery(refetch);
    },
    [unitId, requestQr, confirmQr, refetch],
  );

  return { submitName, runPending, uploadQr };
}

async function postQrFile(target: GqlS3UploadInfo, file: File, requestIntent: WriteIntent): Promise<void> {
  try {
    await uploadToS3(target.uploadUrl, target.fields, file, 'The image could not be sent to storage.');
  } catch (error) {
    requestIntent.reset();
    throw error;
  }
}

function getIntent(map: Map<string, WriteIntent>, key: string): WriteIntent {
  const existing = map.get(key);
  if (existing) return existing;
  const created = createWriteIntent();
  map.set(key, created);
  return created;
}

const STALE_MESSAGE =
  'This payment method changed while you were working. The list has been reloaded — check it and try again.';

function createInput(unitId: string, displayName: string, intent: WriteIntent): Record<string, unknown> {
  const body = { unitId, displayName: displayName.trim() };
  return { ...body, idempotency: { idempotencyKey: intent.keyFor(body) } };
}

function renameInput(
  dialog: Extract<NameDialog, { kind: 'rename' }>,
  unitId: string,
  displayName: string,
  intent: WriteIntent,
): Record<string, unknown> {
  const body = {
    unitId,
    paymentMethodId: dialog.method.paymentMethodId,
    displayName: displayName.trim(),
    version: { expectedVersion: dialog.method.version },
  };
  return { ...body, idempotency: { idempotencyKey: intent.keyFor(body) } };
}

function versionedInput(unitId: string, write: PendingWrite, intent: WriteIntent): Record<string, unknown> {
  const body = {
    unitId,
    paymentMethodId: write.method.paymentMethodId,
    version: { expectedVersion: write.method.version },
  };
  return { ...body, idempotency: { idempotencyKey: intent.keyFor(body) } };
}

async function uploadRequestInput(
  unitId: string,
  method: GqlUnitPaymentMethod,
  file: File,
  intent: WriteIntent,
): Promise<Record<string, unknown>> {
  const body = {
    unitId,
    paymentMethodId: method.paymentMethodId,
    contentType: file.type,
    sha256: await sha256Hex(file),
  };
  return { ...body, idempotency: { idempotencyKey: intent.keyFor(body) } };
}

async function sha256Hex(file: File): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('');
}

function confirmInput(
  unitId: string,
  method: GqlUnitPaymentMethod,
  s3Key: string,
  intent: WriteIntent,
): Record<string, unknown> {
  const body = {
    unitId,
    paymentMethodId: method.paymentMethodId,
    s3Key,
    version: { expectedVersion: method.version },
  };
  return { ...body, idempotency: { idempotencyKey: intent.keyFor(body) } };
}

function isStaleWrite(error: unknown): boolean {
  return isStaleVersionError(error) && !isPaymentMethodTakenError(error);
}

function serverSentence(error: unknown, fallback: string): string {
  return (error as Error)?.message || fallback;
}

function qrUploadFailure(error: unknown): string {
  if (isStaleWrite(error)) return STALE_MESSAGE;
  return serverSentence(error, 'The QR image could not be uploaded.');
}

function qrDownloadFailure(error: unknown): string {
  if (isStaleWrite(error)) return STALE_MESSAGE;
  return serverSentence(error, 'The QR image could not be opened.');
}

const MethodActions: React.FC<{
  atLimit: boolean;
  activeCustom: number;
  includeInactive: boolean;
  onToggleInactive: (next: boolean) => void;
  onCreate: () => void;
}> = ({ atLimit, activeCustom, includeInactive, onToggleInactive, onCreate }) => (
  <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 2 }} flexWrap="wrap">
    <Tooltip title={atLimit ? `A Unit keeps at most ${MAX_ACTIVE_CUSTOM_METHODS} active methods.` : ''}>
      <span>
        <Button
          variant="contained"
          startIcon={<AddIcon />}
          onClick={onCreate}
          disabled={atLimit}
          data-testid="create-payment-method"
        >
          Add payment method
        </Button>
      </span>
    </Tooltip>
    <Typography variant="body2" color="text.secondary" data-testid="active-method-count">
      {activeCustom} active custom method{activeCustom === 1 ? '' : 's'}
    </Typography>
    <Stack direction="row" spacing={1} alignItems="center">
      <Typography variant="body2" color="text.secondary" component="label" htmlFor="show-inactive-methods">
        Show retired methods
      </Typography>
      <Switch
        id="show-inactive-methods"
        checked={includeInactive}
        onChange={(event) => onToggleInactive(event.target.checked)}
        data-testid="show-inactive-methods"
      />
    </Stack>
  </Stack>
);

const MethodTable: React.FC<{
  methods: GqlUnitPaymentMethod[];
  onRename: (method: GqlUnitPaymentMethod) => void;
  onQr: (method: GqlUnitPaymentMethod) => void;
  onPreview: (method: GqlUnitPaymentMethod) => void;
  onRemoveQr: (method: GqlUnitPaymentMethod) => void;
  onDeactivate: (method: GqlUnitPaymentMethod) => void;
}> = ({ methods, onRename, onQr, onPreview, onRemoveQr, onDeactivate }) => (
  <Card variant="outlined">
    <Table size="small">
      <TableHead>
        <TableRow>
          <TableCell>Method</TableCell>
          <TableCell>QR image</TableCell>
          <TableCell align="right">Actions</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {methods.map((method) => (
          <MethodRow
            key={method.paymentMethodId}
            method={method}
            onRename={onRename}
            onQr={onQr}
            onPreview={onPreview}
            onRemoveQr={onRemoveQr}
            onDeactivate={onDeactivate}
          />
        ))}
      </TableBody>
    </Table>
  </Card>
);

const MethodRow: React.FC<{
  method: GqlUnitPaymentMethod;
  onRename: (method: GqlUnitPaymentMethod) => void;
  onQr: (method: GqlUnitPaymentMethod) => void;
  onPreview: (method: GqlUnitPaymentMethod) => void;
  onRemoveQr: (method: GqlUnitPaymentMethod) => void;
  onDeactivate: (method: GqlUnitPaymentMethod) => void;
}> = ({ method, onRename, onQr, onPreview, onRemoveQr, onDeactivate }) => (
  <TableRow data-testid={`method-row-${method.paymentMethodId}`}>
    <TableCell>
      <MethodLabel method={method} />
    </TableCell>
    <QrCell method={method} onPreview={onPreview} />
    <MethodControls
      method={method}
      onRename={onRename}
      onQr={onQr}
      onRemoveQr={onRemoveQr}
      onDeactivate={onDeactivate}
    />
  </TableRow>
);

const MethodLabel: React.FC<{ method: GqlUnitPaymentMethod }> = ({ method }) => (
  <Stack direction="row" spacing={1} alignItems="center">
    <Typography>{method.displayName}</Typography>
    {isBuiltInMethod(method) ? (
      <Typography variant="caption" color="text.secondary" data-testid={`computed-${method.paymentMethodId}`}>
        always available
      </Typography>
    ) : null}
    {!method.isActive ? (
      <Typography variant="caption" color="text.secondary" data-testid={`retired-${method.paymentMethodId}`}>
        retired — sales already made still read this way
      </Typography>
    ) : null}
  </Stack>
);

const QrCell: React.FC<{ method: GqlUnitPaymentMethod; onPreview: (method: GqlUnitPaymentMethod) => void }> = ({
  method,
  onPreview,
}) => (
  <TableCell data-testid={`qr-state-${method.paymentMethodId}`}>
    {method.qrCodeS3Key ? (
      <Button size="small" onClick={() => onPreview(method)} data-testid={`view-qr-${method.paymentMethodId}`}>
        View QR
      </Button>
    ) : (
      <Typography variant="body2" color="text.secondary">
        None
      </Typography>
    )}
  </TableCell>
);

const MethodControls: React.FC<{
  method: GqlUnitPaymentMethod;
  onRename: (method: GqlUnitPaymentMethod) => void;
  onQr: (method: GqlUnitPaymentMethod) => void;
  onRemoveQr: (method: GqlUnitPaymentMethod) => void;
  onDeactivate: (method: GqlUnitPaymentMethod) => void;
}> = ({ method, onRename, onQr, onRemoveQr, onDeactivate }) => {
  const computed = isBuiltInMethod(method);
  const id = method.paymentMethodId;
  return (
    <TableCell align="right">
      <Stack direction="row" spacing={1} justifyContent="flex-end">
        <Button size="small" onClick={() => onRename(method)} disabled={computed} data-testid={`rename-${id}`}>
          Rename
        </Button>
        <Button size="small" onClick={() => onQr(method)} disabled={computed} data-testid={`qr-${id}`}>
          {QrActionLabel(method)}
        </Button>
        {QrRemovalControl(method, onRemoveQr)}
        <Button
          size="small"
          color="error"
          onClick={() => onDeactivate(method)}
          disabled={computed || !method.isActive}
          data-testid={`deactivate-${id}`}
        >
          Deactivate
        </Button>
      </Stack>
    </TableCell>
  );
};

function QrActionLabel(method: GqlUnitPaymentMethod): string {
  return method.qrCodeS3Key ? 'Replace QR' : 'Upload QR';
}

function QrRemovalControl(
  method: GqlUnitPaymentMethod,
  onRemoveQr: (method: GqlUnitPaymentMethod) => void,
): React.ReactElement | null {
  if (isBuiltInMethod(method) || !method.qrCodeS3Key) return null;
  return (
    <Button size="small" onClick={() => onRemoveQr(method)} data-testid={`remove-qr-${method.paymentMethodId}`}>
      Remove QR
    </Button>
  );
}

function nameDialogCopy(dialog: NameDialog): { title: string; confirmLabel: string } {
  if (dialog.kind === 'create') return { title: 'Add a payment method', confirmLabel: 'Add method' };
  return { title: `Rename ${nameOfMethod(rowInDialog(dialog))}`, confirmLabel: 'Save name' };
}

function rowInDialog(dialog: NameDialog): GqlUnitPaymentMethod | null {
  return dialog.kind === 'rename' ? dialog.method : null;
}

function shownError(local: string | null, server: string | null): string | null {
  return local ?? server;
}

const NameFormDialog: React.FC<{
  dialog: NameDialog;
  formError: string | null;
  onDismissError: () => void;
  onCancel: () => void;
  onSubmit: (dialog: NameDialog, displayName: string) => Promise<void>;
}> = ({ dialog, formError, onDismissError, onCancel, onSubmit }) => {
  const [name, setName] = useState(nameOfMethod(rowInDialog(dialog)));
  const [localError, setLocalError] = useState<string | null>(null);
  const copy = nameDialogCopy(dialog);

  const submit = async (): Promise<void> => {
    if (!isSubmittableName(name)) {
      setLocalError('A method needs a name of 1 to 100 characters.');
      return;
    }
    setLocalError(null);
    await onSubmit(dialog, name);
  };

  return (
    <FormDialog
      title={copy.title}
      confirmLabel={copy.confirmLabel}
      onCancel={onCancel}
      onConfirm={submit}
      error={shownError(localError, formError)}
      onDismissError={() => {
        setLocalError(null);
        onDismissError();
      }}
    >
      <TextField
        autoFocus
        fullWidth
        label="Method name"
        value={name}
        onChange={(event) => setName(event.target.value)}
        helperText="Cash, Check, and Other are reserved. A name must be different from every other method on this Unit, ignoring capitalization."
        inputProps={{ maxLength: 100, 'aria-label': 'Payment method name' }}
        data-testid="method-name-field"
        data-method-id={idOfMethod(rowInDialog(dialog))}
      />
    </FormDialog>
  );
};

const QrUploadFlow: React.FC<{
  method: GqlUnitPaymentMethod | null;
  onUpload: (method: GqlUnitPaymentMethod, file: File) => Promise<void>;
  onClose: () => void;
}> = ({ method, onUpload, onClose }) => {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const upload = async (file: File): Promise<void> => {
    if (!method) return;
    setBusy(true);
    setError(null);
    try {
      await onUpload(method, file);
    } catch (uploadError) {
      setError(qrUploadFailure(uploadError));
      throw uploadError;
    } finally {
      setBusy(false);
    }
  };

  return (
    <QRUploadDialog
      open={method !== null}
      onClose={() => {
        setError(null);
        onClose();
      }}
      onUpload={(file) => upload(file)}
      methodName={nameOfMethod(method)}
      isLoading={busy}
      uploadError={error}
    />
  );
};

const QrPreviewBody: React.FC<{
  link: PreviewLink | null;
  failure: string | null;
  loading: boolean;
  methodName: string;
  fileName: string;
}> = ({ link, failure, loading, methodName, fileName }) => {
  if (link) {
    return (
      <>
        <QrCodeImage qrCodeUrl={link.url} methodName={methodName} />
        <SaveQrButton url={link.url} expiresAt={link.expiresAt} fileName={fileName} />
      </>
    );
  }
  if (loading) return <LoadingState minHeight="160px" />;
  return <ErrorNote message={failure ?? 'The QR image could not be opened.'} />;
};

async function downloadQrImage(url: string, fileName: string): Promise<void> {
  assertHttpsUrl(url, 'Download URL must use HTTPS.');
  const response = await fetch(url, { ...S3_FETCH_OPTIONS });
  if (!response.ok) throw new Error(`storage answered ${response.status}`);
  downloadBlob(await response.blob(), fileName);
}

const SaveQrButton: React.FC<{ url: string; expiresAt: string; fileName: string }> = ({ url, expiresAt, fileName }) => {
  const [failure, setFailure] = useState<string | null>(null);

  const save = async (): Promise<void> => {
    setFailure(null);
    if (!linkIsLive(expiresAt, new Date())) {
      setFailure(EXPIRED_QR_MESSAGE);
      return;
    }
    try {
      await downloadQrImage(url, fileName);
    } catch (error) {
      setFailure(`The image could not be saved: ${(error as Error)?.message || 'the request failed'}`);
    }
  };

  return (
    <>
      <Button size="small" onClick={() => void save()} data-testid="save-qr-file">
        Save image
      </Button>
      {failure ? <ErrorNote message={failure} /> : null}
    </>
  );
};

function pendingCopy(pending: PendingWrite): { title: string; label: string; notice: string } {
  if (pending.kind === 'deactivate') {
    return {
      title: 'Retire this payment method?',
      label: 'Retire method',
      notice:
        'It stops appearing for new sales. Sales already made under it keep their own copy of the name, and it stays readable in history.',
    };
  }
  return {
    title: 'Remove this QR image?',
    label: 'Remove QR image',
    notice: 'The image is deleted and unattached. The method itself and every sale made with it are untouched.',
  };
}

const PendingWriteDialog: React.FC<{
  pending: PendingWrite;
  onConfirm: (write: PendingWrite) => void;
  onClose: () => void;
}> = ({ pending, onConfirm, onClose }) => {
  const copy = pendingCopy(pending);
  return (
    <ConfirmDialog
      open
      title={copy.title}
      confirmLabel={copy.label}
      confirmColor="error"
      onClose={onClose}
      onConfirm={() => onConfirm(pending)}
    >
      <Typography data-testid="pending-write-warning">{copy.notice}</Typography>
    </ConfirmDialog>
  );
};
