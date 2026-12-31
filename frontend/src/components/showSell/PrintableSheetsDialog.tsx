/**
 * PrintableSheetsDialog - the printable Sales Sheet and Payment Help Sheet
 * for one Show & Sell event (Show & Sell, slice 5, PRINT-01..03).
 *
 * Two tabs: "Sales Sheet" lists the event's countable (non-VOIDED) sales -
 * each with its buyer (falling back to "Walk-up"), payment method snapshot,
 * integer-cents total, and product lines - plus the running total; "Payment
 * Help Sheet" lists the unit's active payment methods, embedding each QR
 * code as an offline-safe base64 `data:` URL so the sheet prints identically
 * forever after its pre-signed URL expires (PRINT-02).
 *
 * The QR pipeline: while the dialog is open, every active method with a QR
 * upload gets its pre-signed URL from UNIT_PAYMENT_METHOD_QR_DOWNLOAD_URL
 * (network-only, one query per method) through the shared
 * `resolvePaymentQrDataUrls` helper, which embeds the image bytes itself;
 * a method whose URL is missing or whose fetch fails simply degrades to a
 * text entry. While the URLs are resolving, "Print Sheet" stays disabled;
 * the stamp on the sheet is the generation timestamp formatted in the
 * unit's timezone (PRINT-03), and "Print Sheet" calls `window.print()`.
 *
 * The action row also offers "Download Booth PDF", which builds the Landscape
 * (11" x 8.5") booth workbook through `downloadBoothSheetPdf` - the sales
 * ledger with payment checkboxes, the inventory tally sheet, and the payment
 * QR sign(s) - reusing the same resolved QR data URLs. A generation failure
 * surfaces as a dismissible error alert rather than crashing the dialog.
 */

import React, { useEffect, useState } from 'react';
import { useApolloClient } from '@apollo/client/react';
import {
  Alert,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  GlobalStyles,
  Stack,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  Typography,
} from '@mui/material';
import { PictureAsPdf } from '@mui/icons-material';

import { UNIT_PAYMENT_METHOD_QR_DOWNLOAD_URL } from '../../lib/unitGraphql';
import { downloadBoothSheetPdf } from '../../lib/boothSheetPdf';
import type { BoothSheetPdfInput } from '../../lib/boothSheetPdf';
import { resolvePaymentQrDataUrls, formatPrintTimestamp } from '../../lib/printSheets';
import type { PaymentQrMethod } from '../../lib/printSheets';
import { formatCents } from '../../lib/money';
import type {
  GqlShowAndSellDatasetQuery,
  GqlUnitPaymentMethodQrDownloadUrlQuery,
} from '../../types';

/** One row of the unit admin's dataset for a single Show & Sell event. */
type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];
/** One sale recorded at the event. */
type SaleRow = DatasetRow['sales'][number];
/** One of the unit's payment methods as the dataset summarizes it. */
type PaymentMethodRow = DatasetRow['unitPaymentMethods'][number];
/** One product in the unit campaign's catalog as the dataset summarizes it. */
type CatalogProductRow = DatasetRow['catalogProducts'][number];

/** Print stylesheet: isolates the dialog sheet, hides app chrome/tabs/actions, avoids clipping. */
const PRINT_STYLES = {
  '@media print': {
    'body > *:not(.MuiDialog-root)': {
      display: 'none !important',
    },
    '.MuiBackdrop-root': {
      display: 'none !important',
    },
    '.no-print': {
      display: 'none !important',
    },
    '.MuiDialog-root': {
      position: 'static !important',
    },
    '.MuiDialog-container': {
      display: 'block !important',
      height: 'auto !important',
    },
    '.MuiDialog-paper': {
      boxShadow: 'none !important',
      margin: '0 !important',
      maxWidth: 'none !important',
      width: '100% !important',
      maxHeight: 'none !important',
      overflow: 'visible !important',
    },
    '.MuiDialogContent-root': {
      overflow: 'visible !important',
      maxHeight: 'none !important',
      padding: '0 !important',
    },
    '.printable-sheet-root': {
      display: 'block !important',
    },
  },
};

/** The sheets the dialog prints: the sale records and the payment help. */
type SheetTab = 'sales' | 'payment';

/**
 * The payment methods the Payment Help Sheet embeds QR codes for: the unit's
 * active methods with a QR upload (the resolver only touches the ones it is
 * told carry a QR code).
 */
const qrMethodsFor = (methods: PaymentMethodRow[]): PaymentQrMethod[] =>
  methods
    .filter((method) => method.isActive && method.hasQrCode)
    .map((method) => ({ paymentMethodId: method.paymentMethodId, hasQrCode: true }));

/** The payment methods the Payment Help Sheet lists: the unit's active methods. */
const activePaymentMethods = (methods: PaymentMethodRow[]): PaymentMethodRow[] =>
  methods.filter((method) => method.isActive);

/** The sales that count toward the event's totals: the non-VOIDED ones. */
const countableSales = (sales: SaleRow[]): SaleRow[] =>
  sales.filter((sale) => sale.status === 'ACTIVE');

/** Assemble the Landscape Booth PDF input from the event dataset and resolved QR data URLs. */
const buildBoothPdfInput = (
  dataset: DatasetRow,
  qrDataUrls: Record<string, string>,
): BoothSheetPdfInput => ({
  unitDisplayName: dataset.unitDisplayName,
  campaignName: dataset.campaignName,
  locationName: dataset.event.locationName,
  address: dataset.event.address,
  startAt: dataset.event.startAt,
  endAt: dataset.event.endAt,
  unitTimezone: dataset.unitTimezone,
  weOweEnabled: dataset.event.weOweEnabled,
  catalogProducts: dataset.catalogProducts,
  paymentMethods: dataset.unitPaymentMethods,
  qrDataUrls,
});

interface SaleSheetRowProps {
  sale: SaleRow;
}

/** Trimmed Other payment details when present, else null. */
const paymentOtherDetails = (sale: SaleRow): string | null => {
  const trimmed = (sale.paymentMethodSnapshot.otherDetails ?? '').trim();
  return trimmed === '' ? null : trimmed;
};

/** One sale's sheet row: buyer, payment method, other details, total, and its product lines. */
const SaleSheetRow: React.FC<SaleSheetRowProps> = ({ sale }) => {
  const otherDetails = paymentOtherDetails(sale);
  return (
    <Stack spacing={0.5}>
      <Typography variant="body2">
        {`${sale.buyerName ?? 'Walk-up'} · ${sale.paymentMethodSnapshot.displayName} · ${formatCents(sale.totalCents)}`}
      </Typography>
      {otherDetails !== null && (
        <Typography variant="caption" color="text.secondary">
          {otherDetails}
        </Typography>
      )}
      {sale.lineItems.map((line) => (
        <Typography key={line.lineItemId} variant="caption" color="text.secondary">
          {`${line.productNameSnapshot} × ${line.immediateQty + line.weOweQty} · ${formatCents(line.subtotalCents)}`}
        </Typography>
      ))}
    </Stack>
  );
};

/** Printable catalog & offline tally table shown above recorded sales (PRINT-01). */
const CatalogTallyTable: React.FC<{ products: CatalogProductRow[] }> = ({ products }) => {
  const sorted = [...products].sort((a, b) => a.sortOrder - b.sortOrder);
  return (
    <TableContainer>
      <Table size="small" aria-label="Catalog and offline tally">
        <TableHead>
          <TableRow>
            <TableCell>Product</TableCell>
            <TableCell align="right">Unit Price</TableCell>
            <TableCell>Sold Qty / Tally</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {sorted.map((product) => (
            <TableRow key={product.productId}>
              <TableCell>{product.productName}</TableCell>
              <TableCell align="right">{formatCents(product.priceCents)}</TableCell>
              <TableCell sx={{ minWidth: 160 }} />
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
};

interface SalesSheetPanelProps {
  catalogProducts: CatalogProductRow[];
  sales: SaleRow[];
}

/** The Sales Sheet: offline catalog tally table plus countable sales and their running total. */
const SalesSheetPanel: React.FC<SalesSheetPanelProps> = ({ catalogProducts, sales }) => {
  const countable = countableSales(sales);
  const totalCents = countable.reduce((total, sale) => total + sale.totalCents, 0);
  return (
    <Stack spacing={2}>
      <CatalogTallyTable products={catalogProducts} />
      {countable.length === 0 ? (
        <Typography variant="body2" color="text.secondary">
          No sales recorded yet.
        </Typography>
      ) : (
        <Stack spacing={1}>
          {countable.map((sale) => (
            <SaleSheetRow key={sale.saleId} sale={sale} />
          ))}
          <Typography variant="subtitle2">{`Total: ${formatCents(totalCents)}`}</Typography>
        </Stack>
      )}
    </Stack>
  );
};

interface PaymentHelpPanelProps {
  methods: PaymentMethodRow[];
  qrDataUrls: Record<string, string>;
}

/** The Payment Help Sheet: the unit's active payment methods with their QR codes. */
const PaymentHelpPanel: React.FC<PaymentHelpPanelProps> = ({ methods, qrDataUrls }) => (
  <Stack spacing={1}>
    {activePaymentMethods(methods).map((method) => {
      const dataUrl = qrDataUrls[method.paymentMethodId];
      return (
        <Stack key={method.paymentMethodId} spacing={0.5}>
          <Typography variant="body2">{method.displayName}</Typography>
          {dataUrl !== undefined && (
            <img
              src={dataUrl}
              alt={`${method.displayName} QR code`}
              style={{ maxWidth: 200, maxHeight: 200 }}
            />
          )}
        </Stack>
      );
    })}
  </Stack>
);

interface SheetActionsProps {
  onClose: () => void;
  onPrint: () => void;
  onDownloadPdf: () => void;
  qrLoading: boolean;
  pdfLoading: boolean;
}

/**
 * The dialog's action row: Close, Print Sheet, and the Landscape Booth PDF
 * download. Both sheet actions stay disabled while the QR data URLs are still
 * resolving or a PDF build is in flight; the download button doubles as the
 * in-flight indicator ("Preparing PDF...").
 */
const SheetActions: React.FC<SheetActionsProps> = ({
  onClose,
  onPrint,
  onDownloadPdf,
  qrLoading,
  pdfLoading,
}) => {
  const busy = qrLoading || pdfLoading;
  return (
    <DialogActions className="no-print">
      <Button onClick={onClose}>Close</Button>
      <Button onClick={onPrint} variant="outlined" disabled={busy}>
        Print Sheet
      </Button>
      <Button
        onClick={onDownloadPdf}
        variant="contained"
        startIcon={<PictureAsPdf />}
        disabled={busy}
      >
        {pdfLoading ? 'Preparing PDF...' : 'Download Booth PDF'}
      </Button>
    </DialogActions>
  );
};

export interface PrintableSheetsDialogProps {
  open: boolean;
  onClose: () => void;
  dataset: DatasetRow;
}

/** The printable sheets dialog for one Show & Sell event. */
export const PrintableSheetsDialog: React.FC<PrintableSheetsDialogProps> = ({ open, onClose, dataset }) => {
  const client = useApolloClient();
  const [tab, setTab] = useState<SheetTab>('sales');
  const [qrDataUrls, setQrDataUrls] = useState<Record<string, string>>({});
  const [qrLoading, setQrLoading] = useState(false);
  const [pdfLoading, setPdfLoading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);

  useEffect(() => {
    setQrDataUrls({});
    // A (re)open starts from a clean slate: a stale PDF failure from the last
    // visit must not greet the user on the next one.
    setPdfError(null);
    if (!open) {
      setQrLoading(false);
      return;
    }
    const methods = qrMethodsFor(dataset.unitPaymentMethods);
    if (methods.length === 0) {
      setQrLoading(false);
      return;
    }
    let cancelled = false;
    setQrLoading(true);
    void resolvePaymentQrDataUrls(methods, async (paymentMethodId) => {
      try {
        const result = await client.query<GqlUnitPaymentMethodQrDownloadUrlQuery>({
          query: UNIT_PAYMENT_METHOD_QR_DOWNLOAD_URL,
          variables: { unitId: dataset.unitId, paymentMethodId },
          fetchPolicy: 'network-only',
        });
        /* v8 ignore next -- Apollo resolves a matched query with data; the absent-data guard is defensive */
        const url = result.data?.unitPaymentMethodQrDownloadUrl;
        return url ?? null;
      } catch {
        return null;
      }
    }).then((urls) => {
      if (cancelled) {
        return;
      }
      setQrDataUrls(urls);
      setQrLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [open, client, dataset]);

  const handlePrint = (): void => {
    window.print();
  };

  const handleDownloadPdf = (): void => {
    setPdfError(null);
    setPdfLoading(true);
    void downloadBoothSheetPdf(buildBoothPdfInput(dataset, qrDataUrls))
      .catch((err: unknown) => setPdfError(err instanceof Error ? err.message : String(err)))
      .finally(() => setPdfLoading(false));
  };

  return (
    <>
      {open && <GlobalStyles styles={PRINT_STYLES} />}
      <Dialog open={open} onClose={onClose} fullWidth>
        <DialogTitle className="no-print">Printable Sheets</DialogTitle>
        <DialogContent>
          {pdfError !== null && (
            <Alert
              severity="error"
              className="no-print"
              onClose={() => setPdfError(null)}
              data-testid="booth-pdf-error"
            >
              {pdfError}
            </Alert>
          )}
          <Typography className="no-print" variant="caption" color="text.secondary">
            Need paper sheets for the booth? Download the Landscape Booth PDF (sales ledger with
            payment checkboxes, inventory tally sheet, and payment QR sign).
          </Typography>
          <Stack className="printable-sheet-root" spacing={2} sx={{ pt: 1 }}>
            <Typography variant="caption" color="text.secondary">
              {`Generated ${formatPrintTimestamp(new Date().toISOString(), dataset.unitTimezone)}`}
            </Typography>
            <Tabs className="no-print" value={tab} onChange={(_, newValue: SheetTab) => setTab(newValue)}>
              <Tab label="Sales Sheet" value="sales" data-testid="printable-sales-sheet" />
              <Tab label="Payment Help Sheet" value="payment" data-testid="printable-payment-help-sheet" />
            </Tabs>
            {tab === 'sales' ? (
              <SalesSheetPanel catalogProducts={dataset.catalogProducts} sales={dataset.sales} />
            ) : (
              <PaymentHelpPanel methods={dataset.unitPaymentMethods} qrDataUrls={qrDataUrls} />
            )}
          </Stack>
        </DialogContent>
        <SheetActions
          onClose={onClose}
          onPrint={handlePrint}
          onDownloadPdf={handleDownloadPdf}
          qrLoading={qrLoading}
          pdfLoading={pdfLoading}
        />
      </Dialog>
    </>
  );
};
