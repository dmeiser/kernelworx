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
 */

import React, { useEffect, useState } from 'react';
import { useApolloClient } from '@apollo/client/react';
import {
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Tab,
  Tabs,
  Typography,
} from '@mui/material';

import { UNIT_PAYMENT_METHOD_QR_DOWNLOAD_URL } from '../../lib/unitGraphql';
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

interface SalesSheetPanelProps {
  sales: SaleRow[];
}

/** The Sales Sheet: the event's countable sales and their running total. */
const SalesSheetPanel: React.FC<SalesSheetPanelProps> = ({ sales }) => {
  const countable = countableSales(sales);
  if (countable.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No sales recorded yet.
      </Typography>
    );
  }
  const totalCents = countable.reduce((total, sale) => total + sale.totalCents, 0);
  return (
    <Stack spacing={1}>
      {countable.map((sale) => (
        <SaleSheetRow key={sale.saleId} sale={sale} />
      ))}
      <Typography variant="subtitle2">{`Total: ${formatCents(totalCents)}`}</Typography>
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

  useEffect(() => {
    setQrDataUrls({});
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

  return (
    <Dialog open={open} onClose={onClose} fullWidth>
      <DialogTitle>Printable Sheets</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="caption" color="text.secondary">
            {`Generated ${formatPrintTimestamp(new Date().toISOString(), dataset.unitTimezone)}`}
          </Typography>
          <Tabs value={tab} onChange={(_, newValue: SheetTab) => setTab(newValue)}>
            <Tab label="Sales Sheet" value="sales" data-testid="printable-sales-sheet" />
            <Tab label="Payment Help Sheet" value="payment" data-testid="printable-payment-help-sheet" />
          </Tabs>
          {tab === 'sales' ? (
            <SalesSheetPanel sales={dataset.sales} />
          ) : (
            <PaymentHelpPanel methods={dataset.unitPaymentMethods} qrDataUrls={qrDataUrls} />
          )}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
        <Button onClick={handlePrint} variant="contained" disabled={qrLoading}>
          Print Sheet
        </Button>
      </DialogActions>
    </Dialog>
  );
};
