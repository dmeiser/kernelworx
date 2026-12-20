/**
 * The Unit Admin's entry point to the paper fallback (PRINT-01, PRINT-02, PRINT-03;
 * checklist §7.3.3 and §7.3.5).
 *
 * A grocery-store table may have no signal. From the event an admin manages, this
 * dialog loads the current catalog and the Unit's active payment methods, embeds
 * the QR images while the browser is still online, and hands the resulting
 * snapshot to the browser-only sheet builders. Printing goes through the native
 * browser dialog (`printDocument`), so no document ever reaches a server.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import PrintIcon from '@mui/icons-material/Print';
import {
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Typography,
} from '@mui/material';
import {
  GET_UNIT_CAMPAIGN,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_UNIT_PAYMENT_METHODS,
} from '../../lib/graphql';
import {
  buildPaymentHelpHtml,
  buildSalesSheetHtml,
  printDocument,
  type PrintCatalogProduct,
  type PrintEventIdentity,
  type PrintPaymentMethod,
} from '../../lib/printDocuments';
import {
  apolloQrDownloadReader,
  attachQrImages,
  describeQrLoad,
  type QrLoadResult,
  type QrPaymentMethodRef,
  type QrSnapshot,
} from '../../lib/printQr';
import { unitDisplayName } from '../../lib/units';
import { ErrorNote } from '../ErrorAlert';
import { LoadingState } from '../LoadingState';
import type {
  GqlGetUnitCampaignCatalogQuery,
  GqlGetUnitCampaignQuery,
  GqlGetUnitQuery,
  GqlListUnitPaymentMethodsQuery,
  GqlShowAndSellAdminFieldsFragment,
} from '../../types/graphql-generated';

type Event = GqlShowAndSellAdminFieldsFragment;
type Unit = NonNullable<GqlGetUnitQuery['unit']>;
type SheetKind = 'sales' | 'help';

const METHODS_VARIABLES = (unitId: string) => ({ unitId, includeInactive: false });
const NO_METHODS: readonly PrintPaymentMethod[] = [];

function printProductsOf(data?: GqlGetUnitCampaignCatalogQuery): PrintCatalogProduct[] {
  return (data?.unitCampaignCatalog?.products ?? []).map((product) => ({
    productId: product.productId,
    productName: product.productName,
    priceCents: Math.round(product.price * 100),
  }));
}

function qrRefsOf(data?: GqlListUnitPaymentMethodsQuery): QrPaymentMethodRef[] {
  return (data?.unitPaymentMethods ?? []).map((method) => ({
    paymentMethodId: method.paymentMethodId,
    unitId: method.unitId,
    displayName: method.displayName,
    qrCodeS3Key: method.qrCodeS3Key,
  }));
}

function identityOf(
  event: Event,
  unit: Unit | null,
  campaign: GqlGetUnitCampaignQuery['unitCampaign'],
  timezone: string,
): PrintEventIdentity {
  return {
    unitId: event.unitId,
    unitDisplayName: unit === null ? null : unitDisplayName(unit),
    unitCampaignId: event.unitCampaignId,
    unitCampaignName: campaign?.campaignName ?? event.unitCampaignId,
    showAndSellId: event.showAndSellId,
    locationName: event.locationName,
    address: event.address,
    startAt: event.startAt,
    endAt: event.endAt,
    timezone,
    splitMethod: event.splitMethod,
    weOweEnabled: event.weOweEnabled,
  };
}

function qrStatusOf(result: QrLoadResult | undefined): string {
  if (result === undefined) return 'Checking the QR image…';
  if (result.reason === 'embedded') return 'QR code embedded';
  return describeQrLoad(result.reason);
}

function sentMessage(kind: SheetKind): string {
  return kind === 'sales'
    ? 'Sales sheet sent to the browser print dialog.'
    : 'Payment help sheet sent to the browser print dialog.';
}

function printFailureMessage(failure: unknown): string {
  return failure instanceof Error ? failure.message : 'Could not open the browser print dialog.';
}

function buildEventSheet(
  kind: SheetKind,
  event: Event,
  unit: Unit | null,
  campaign: GqlGetUnitCampaignQuery['unitCampaign'],
  timezone: string,
  products: readonly PrintCatalogProduct[],
  snapshot: QrSnapshot | null,
): string {
  const identity = identityOf(event, unit, campaign, timezone);
  const methods = snapshot?.methods ?? NO_METHODS;
  return kind === 'sales'
    ? buildSalesSheetHtml(identity, products, methods)
    : buildPaymentHelpHtml(identity, methods);
}

function dismissibleClose(printing: SheetKind | null, onClose: () => void): (() => void) | undefined {
  return printing === null ? onClose : undefined;
}

function hasReadError(...errors: readonly (unknown | undefined)[]): boolean {
  return errors.some((error) => error !== undefined);
}

function isDialogLoading(open: boolean, snapshot: QrSnapshot | null, ...queries: readonly { loading: boolean }[]): boolean {
  return open && (snapshot === null || queries.some((query) => query.loading));
}

interface MethodSnapshot extends QrSnapshot {
  /** The exact method list this snapshot was built from; a newer list makes it stale. */
  source: readonly QrPaymentMethodRef[];
}

function isSnapshotCurrent(
  snapshot: MethodSnapshot | null,
  methods: readonly QrPaymentMethodRef[],
): snapshot is MethodSnapshot {
  return snapshot !== null && snapshot.source === methods;
}

function isSheetReady(
  open: boolean,
  loading: boolean,
  readFailed: boolean,
  catalog: unknown,
  snapshot: MethodSnapshot | null,
  methods: readonly QrPaymentMethodRef[],
): boolean {
  return open && !loading && !readFailed && catalog != null && isSnapshotCurrent(snapshot, methods);
}

function publishPrintFailure(failure: unknown, setPrintError: (message: string) => void): void {
  setPrintError(printFailureMessage(failure));
}

function releasePrint(
  controller: AbortController,
  abortRef: React.MutableRefObject<AbortController | null>,
  setPrinting: (kind: SheetKind | null) => void,
): void {
  if (abortRef.current !== controller) return;
  abortRef.current = null;
  setPrinting(null);
}

function emptySnapshot(methods: readonly QrPaymentMethodRef[]): QrSnapshot {
  return {
    methods: methods.map((method) => ({
      paymentMethodId: method.paymentMethodId,
      displayName: method.displayName,
      qr: null,
    })),
    results: methods.map(() => ({ reason: 'unreachable', image: null })),
  };
}

/**
 * Embeds the methods' QR images while the dialog is open and the methods read has
 * answered. An unanswered read is never treated as an empty method list.
 */
function useQrSnapshot(
  open: boolean,
  unitId: string,
  methods: readonly QrPaymentMethodRef[],
  methodsLoaded: boolean,
) {
  const client = useApolloClient();
  const [snapshot, setSnapshot] = useState<MethodSnapshot | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open || !methodsLoaded) {
      setSnapshot(null);
      setLoading(false);
      return;
    }
    if (methods.length === 0) {
      setSnapshot({ source: methods, methods: [], results: [] });
      setLoading(false);
      return;
    }
    let active = true;
    setSnapshot(null);
    setLoading(true);
    void attachQrImages(apolloQrDownloadReader(client), unitId, methods)
      .catch(() => emptySnapshot(methods))
      .then((next) => {
        if (!active) return;
        setSnapshot({ ...next, source: methods });
        setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, unitId, client, methods, methodsLoaded]);

  return { snapshot, loading };
}

const QrStatusList: React.FC<{
  methods: readonly QrPaymentMethodRef[];
  results?: readonly QrLoadResult[];
}> = ({ methods, results }) => {
  if (methods.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary" data-testid="print-qr-empty">
        This Unit has no payment methods listed. The sheets will leave space for Other payments.
      </Typography>
    );
  }
  return (
    <Stack spacing={0.5} data-testid="print-qr-list">
      {methods.map((method, index) => (
        <Stack
          key={method.paymentMethodId}
          direction="row"
          spacing={2}
          alignItems="baseline"
          justifyContent="space-between"
          flexWrap="wrap"
          useFlexGap
          data-testid={`print-qr-status-${method.paymentMethodId}`}
        >
          <Typography variant="body2">{method.displayName}</Typography>
          <Typography variant="body2" color="text.secondary">
            {qrStatusOf(results?.[index])}
          </Typography>
        </Stack>
      ))}
    </Stack>
  );
};

const PrintSheetReadError: React.FC<{ onRetry: () => void }> = ({ onRetry }) => (
  <Stack spacing={1} alignItems="flex-start">
    <ErrorNote message="The catalog and payment methods could not be loaded." data-testid="print-sheets-read-error" />
    <Button size="small" onClick={onRetry} data-testid="print-sheets-retry">
      Try again
    </Button>
  </Stack>
);

function catalogNameOf(catalog?: GqlGetUnitCampaignCatalogQuery['unitCampaignCatalog']): string | undefined {
  return catalog?.catalogName;
}

const PrintSheetReadyBody: React.FC<{
  catalogName?: string;
  productCount: number;
  methods: readonly QrPaymentMethodRef[];
  snapshot: QrSnapshot | null;
}> = ({ catalogName = 'Campaign catalog', productCount, methods, snapshot }) => (
  <Stack spacing={2}>
    <Typography variant="body2" color="text.secondary">
      Paper sheets are generated in this browser from the catalog and payment methods loaded now. Each sheet prints
      its generation time so a stale price, payment method, or QR code is easy to spot.
    </Typography>
    <Typography variant="body2" data-testid="print-sheets-summary">
      {`${catalogName} · ${String(productCount)} products · ${String(methods.length)} active payment methods`}
    </Typography>
    <QrStatusList methods={methods} results={snapshot?.results ?? undefined} />
  </Stack>
);

const PrintSheetBody: React.FC<{
  loading: boolean;
  readFailed: boolean;
  catalog?: GqlGetUnitCampaignCatalogQuery['unitCampaignCatalog'];
  products: readonly PrintCatalogProduct[];
  methods: readonly QrPaymentMethodRef[];
  snapshot: QrSnapshot | null;
  onRetry: () => void;
}> = ({ loading, readFailed, catalog, products, methods, snapshot, onRetry }) => {
  // A failed read stays on screen with its retry rather than flashing back to a
  // spinner while the other reads or the QR pass settle.
  if (readFailed) return <PrintSheetReadError onRetry={onRetry} />;
  if (loading) return <LoadingState minHeight="120px" />;
  return (
    <PrintSheetReadyBody
      catalogName={catalogNameOf(catalog)}
      productCount={products.length}
      methods={methods}
      snapshot={snapshot}
    />
  );
};

const PrintStatusRegion: React.FC<{
  notice: string | null;
  printError: string | null;
  onDismissError: () => void;
}> = ({ notice, printError, onDismissError }) => (
  <>
    <ErrorNote message={printError} onDismiss={onDismissError} sx={{ mt: 2 }} data-testid="print-sheets-error" />
    <Box role="status" aria-live="polite" data-testid="print-sheets-status" sx={{ mt: 1 }}>
      <Typography variant="body2" color="text.secondary">
        {notice ?? ''}
      </Typography>
    </Box>
  </>
);

const PrintDialogActions: React.FC<{
  ready: boolean;
  printing: SheetKind | null;
  onClose: () => void;
  onPrint: (kind: SheetKind) => void;
}> = ({ ready, printing, onClose, onPrint }) => (
  <DialogActions>
    <Button onClick={onClose} data-testid="print-sheets-close">
      Close
    </Button>
    <Button
      variant="outlined"
      startIcon={printing === 'sales' ? <CircularProgress size={16} /> : <PrintIcon />}
      disabled={!ready || printing !== null}
      onClick={() => onPrint('sales')}
      data-testid="print-sales-sheet"
    >
      Print sales sheet
    </Button>
    <Button
      variant="contained"
      startIcon={printing === 'help' ? <CircularProgress size={16} /> : <PrintIcon />}
      disabled={!ready || printing !== null}
      onClick={() => onPrint('help')}
      data-testid="print-payment-help"
    >
      Print payment help
    </Button>
  </DialogActions>
);

function useSheetPrinter(open: boolean) {
  const abortRef = useRef<AbortController | null>(null);
  const [printing, setPrinting] = useState<SheetKind | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [printError, setPrintError] = useState<string | null>(null);

  const stopPrint = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  useEffect(() => {
    if (!open) {
      stopPrint();
      setPrinting(null);
      setNotice(null);
      setPrintError(null);
    }
    // Leaving the route mid-wait must stop the frame before it opens the dialog.
    return stopPrint;
  }, [open, stopPrint]);

  const print = async (kind: SheetKind, html: () => string) => {
    stopPrint();
    const controller = new AbortController();
    abortRef.current = controller;
    setPrinting(kind);
    setNotice(null);
    setPrintError(null);
    try {
      await printDocument(html(), { signal: controller.signal });
      if (abortRef.current === controller) setNotice(sentMessage(kind));
    } catch (failure) {
      if (abortRef.current === controller) publishPrintFailure(failure, setPrintError);
    } finally {
      releasePrint(controller, abortRef, setPrinting);
    }
  };

  return { printing, notice, printError, setPrintError, print, stopPrint };
}

export const EventPrintSheetsDialog: React.FC<{
  open: boolean;
  event: Event;
  unit: Unit | null;
  timezone: string;
  onClose: () => void;
}> = ({ open, event, unit, timezone, onClose }) => {
  const campaignQuery = useQuery<GqlGetUnitCampaignQuery>(GET_UNIT_CAMPAIGN, {
    variables: { unitCampaignId: event.unitCampaignId },
    skip: !open,
  });
  const catalogQuery = useQuery<GqlGetUnitCampaignCatalogQuery>(GET_UNIT_CAMPAIGN_CATALOG, {
    variables: { unitCampaignId: event.unitCampaignId },
    skip: !open,
  });
  const methodsQuery = useQuery<GqlListUnitPaymentMethodsQuery>(LIST_UNIT_PAYMENT_METHODS, {
    variables: METHODS_VARIABLES(event.unitId),
    skip: !open,
  });
  const products = useMemo(() => printProductsOf(catalogQuery.data), [catalogQuery.data]);
  const methods = useMemo(() => qrRefsOf(methodsQuery.data), [methodsQuery.data]);
  const { snapshot } = useQrSnapshot(open, event.unitId, methods, methodsQuery.data !== undefined);
  const printer = useSheetPrinter(open);

  const handleClose = () => {
    printer.stopPrint();
    onClose();
  };

  const retryReads = () => {
    void campaignQuery.refetch();
    void catalogQuery.refetch();
    void methodsQuery.refetch();
  };

  const campaign = campaignQuery.data?.unitCampaign;
  const catalog = catalogQuery.data?.unitCampaignCatalog;
  const readFailed = hasReadError(campaignQuery.error, catalogQuery.error, methodsQuery.error);
  const loading = isDialogLoading(open, snapshot, campaignQuery, catalogQuery, methodsQuery);
  const ready = isSheetReady(open, loading, readFailed, catalog, snapshot, methods);
  return (
    <Dialog open={open} onClose={dismissibleClose(printer.printing, handleClose)} maxWidth="sm" fullWidth>
      <DialogTitle data-testid="print-sheets-title">Printable sheets</DialogTitle>
      <DialogContent>
        <PrintSheetBody
          loading={loading}
          readFailed={readFailed}
          catalog={catalog}
          products={products}
          methods={methods}
          snapshot={snapshot}
          onRetry={retryReads}
        />
        <PrintStatusRegion
          notice={printer.notice}
          printError={printer.printError}
          onDismissError={() => printer.setPrintError(null)}
        />
      </DialogContent>
      <PrintDialogActions
        ready={ready}
        printing={printer.printing}
        onClose={handleClose}
        onPrint={(kind) => void printer.print(kind, () => buildEventSheet(kind, event, unit, campaign, timezone, products, snapshot))}
      />
    </Dialog>
  );
};
