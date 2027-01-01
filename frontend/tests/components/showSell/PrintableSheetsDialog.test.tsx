/**
 * Tests for PrintableSheetsDialog (Show & Sell, slice 5, PRINT-01..03).
 *
 * Covers the Sales Sheet default tab (the "Generated" stamp, buyer/payment
 * summary/total rows with the Walk-up fallback, split-leg payment summaries,
 * OTHER-leg details, product-line labels, the running total, and
 * the exclusion of voided sales), the Payment Help Sheet tab (the embedded QR
 * image for an active method that carries one, no image for built-ins, and the
 * omission of inactive methods), the QR loading gate (Print Sheet disabled
 * while the pre-signed URLs resolve, enabled once they settle or when no method
 * carries a QR code), the per-method degradation paths (a failing URL lookup
 * and a missing download URL both fall back to a text entry), the browser print
 * trigger, the Landscape Booth PDF download (the disabled-while-resolving gate,
 * the exact input assembled from the dataset, and the dismissible error alert on
 * failure), the Close button, and the closed dialog rendering nothing.
 */

// The inactive payment-method fixture's id token (pm-oldpay) is not a dictionary word.
// cspell:ignore oldpay

import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { PrintableSheetsDialog } from '../../../src/components/showSell/PrintableSheetsDialog';
import { UNIT_PAYMENT_METHOD_QR_DOWNLOAD_URL } from '../../../src/lib/unitGraphql';
import type { GqlShowAndSellDatasetQuery } from '../../../src/types';
import { downloadBoothSheetPdf } from '../../../src/lib/boothSheetPdf';

// The booth-sheet PDF generator pulls in pdf-lib (dynamically) and drives a
// browser download; stub the whole module so the dialog tests never build a
// real PDF and can assert on the exact input the dialog assembles.
vi.mock('../../../src/lib/boothSheetPdf', () => ({
  downloadBoothSheetPdf: vi.fn(),
}));

const downloadPdfMock = vi.mocked(downloadBoothSheetPdf);

type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];
type EventRow = DatasetRow['event'];
type PreviewRow = DatasetRow['finalizationPreview'];
type PaymentMethodRow = DatasetRow['unitPaymentMethods'][number];
type SaleRow = DatasetRow['sales'][number];
type SaleLineRow = SaleRow['lineItems'][number];

/** The canonical PNG signature bytes the QR fetch stub returns. */
const pngBytes = [137, 80, 78, 71, 13, 10, 26, 10];

/** The base64 of those bytes, as the embedded data URL carries them. */
const pngBase64 = 'iVBORw0KGgo=';

/** The pre-signed QR URL the download-url mock hands back. */
const QR_URL = 'https://exports.example.com/qr/pm-venmo.png?signature=abc';

/** The data URL the QR pipeline embeds for a successful fetch. */
const QR_DATA_URL = `data:image/png;base64,${pngBase64}`;

/** A Response-shaped stub carrying just enough for the QR fetch. */
const qrResponse = (): Response =>
  ({
    ok: true,
    headers: {
      get: (name: string): string | null =>
        name.toLowerCase() === 'content-type' ? 'image/png' : null,
    },
    arrayBuffer: async (): Promise<ArrayBuffer> => {
      const buffer = new ArrayBuffer(pngBytes.length);
      new Uint8Array(buffer).set(pngBytes);
      return buffer;
    },
  }) as unknown as Response;

/** The global fetch stub: every QR fetch answers with a PNG image. */
const pngFetchStub = vi.fn().mockResolvedValue(qrResponse()) as unknown as typeof fetch;

/** One payment-method summary row; overrides replace individual fields. */
const makePaymentMethod = (overrides: Partial<PaymentMethodRow> = {}): PaymentMethodRow => ({
  __typename: 'UnitPaymentMethodSummary',
  paymentMethodId: 'pm-venmo',
  displayName: 'Venmo',
  isBuiltIn: false,
  isActive: true,
  hasQrCode: true,
  ...overrides,
});

/**
 * The default payment methods: the Cash and Check built-ins (no QR codes),
 * an active custom Venmo that carries a QR code, and an inactive OldPay.
 */
const DEFAULT_PAYMENT_METHODS: PaymentMethodRow[] = [
  makePaymentMethod({ paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, hasQrCode: false }),
  makePaymentMethod({ paymentMethodId: 'BUILTIN#CHECK', displayName: 'Check', isBuiltIn: true, hasQrCode: false }),
  makePaymentMethod(),
  makePaymentMethod({ paymentMethodId: 'pm-oldpay', displayName: 'OldPay', isActive: false, hasQrCode: false }),
];

/** One sale line; overrides replace individual fields. */
const makeSaleLine = (overrides: Partial<SaleLineRow> = {}): SaleLineRow => ({
  __typename: 'ShowAndSellSaleLine',
  lineItemId: 'line-1',
  productId: 'prod-1',
  productNameSnapshot: 'Cookie',
  unitPriceCentsSnapshot: 500,
  immediateQty: 2,
  subtotalCents: 1000,
  ...overrides,
});

/** One recorded sale; overrides replace individual fields. */
const makeSale = (overrides: Partial<SaleRow> = {}): SaleRow => ({
  __typename: 'ShowAndSellSale',
  saleId: 'sale-1',
  showAndSellId: 'ss-1',
  unitCampaignId: 'uc-1',
  saleAt: '2026-03-01T10:00:00.000Z',
  status: 'ACTIVE',
  revision: 0,
  buyerName: 'Ada Buyer',
  buyerPhone: null,
  buyerEmail: null,
  totalCents: 1000,
  enteredByAccountId: 'acct-1',
  voidedByAccountId: null,
  voidedAt: null,
  voidReason: null,
  version: 7,
  createdAt: '2026-03-01T10:00:00.000Z',
  updatedAt: '2026-03-01T10:00:00.000Z',
  paymentMethodSnapshot: {
    __typename: 'PaymentMethodSnapshot',
    methodCode: 'CASH',
    displayName: 'Cash',
    otherDetails: null,
  },
  payments: [
    { __typename: 'SalePaymentSnapshot', methodCode: 'CASH', displayName: 'Cash', otherDetails: null, amountCents: 1000 },
  ],
  lineItems: [makeSaleLine()],
  priorRevisions: [],
  ...overrides,
});

/**
 * The default sales: an ACTIVE Cash sale, an ACTIVE Venmo sale with a
 * nameless buyer (the Walk-up fallback), and a VOIDED sale that must not
 * count toward the sheet's total. Every sale's payment legs match its
 * snapshot and total (a single-method sale carries exactly one leg).
 */
const DEFAULT_SALES: SaleRow[] = [
  makeSale(),
  makeSale({
    saleId: 'sale-2',
    buyerName: null,
    saleAt: '2026-03-01T11:00:00.000Z',
    paymentMethodSnapshot: {
      __typename: 'PaymentMethodSnapshot',
      methodCode: 'pm-venmo',
      displayName: 'Venmo',
      otherDetails: null,
    },
    payments: [
      { __typename: 'SalePaymentSnapshot', methodCode: 'pm-venmo', displayName: 'Venmo', otherDetails: null, amountCents: 900 },
    ],
    lineItems: [
      makeSaleLine({
        lineItemId: 'line-2',
        productId: 'prod-2',
        productNameSnapshot: 'Muffin',
        unitPriceCentsSnapshot: 300,
        immediateQty: 3,
        subtotalCents: 900,
      }),
    ],
    totalCents: 900,
  }),
  makeSale({
    saleId: 'sale-3',
    buyerName: 'Cy Buyer',
    status: 'VOIDED',
    voidedByAccountId: 'acct-2',
    voidedAt: '2026-03-01T12:00:00.000Z',
    voidReason: 'Duplicate sale',
    payments: [
      { __typename: 'SalePaymentSnapshot', methodCode: 'CASH', displayName: 'Cash', otherDetails: null, amountCents: 500 },
    ],
    lineItems: [makeSaleLine({ lineItemId: 'line-3', immediateQty: 1, subtotalCents: 500 })],
    totalCents: 500,
  }),
];

/** One Show & Sell event; overrides replace individual fields. */
const makeEvent = (overrides: Partial<EventRow> = {}): EventRow => ({
  __typename: 'ShowAndSell',
  showAndSellId: 'ss-1',
  unitId: 'unit-1',
  unitCampaignId: 'uc-1',
  locationName: 'Community Center',
  address: null,
  startAt: '2026-03-01T09:00:00.000Z',
  endAt: '2026-03-01T17:00:00.000Z',
  status: 'ACTIVE',
  effectiveStatus: 'ACTIVE',
  splitMethod: 'EQUAL',
  productIds: ['prod-1', 'prod-2'],
  approvedFinalizationId: null,
  latestFinalizationId: null,
  cancellationReason: null,
  version: 3,
  createdAt: '2026-02-01T00:00:00.000Z',
  updatedAt: '2026-02-02T00:00:00.000Z',
  roundingDraft: [],
  slots: [],
  ...overrides,
});

/** The dry-run finalization preview (the dialog never reads it; the type demands it). */
const makePreview = (overrides: Partial<PreviewRow> = {}): PreviewRow => ({
  __typename: 'ShowAndSellFinalizationPreview',
  wholePoolCents: 1900,
  calculatedExpectedCashCents: 1900,
  splitMethod: 'EQUAL',
  totalConfirmedMinutes: 0,
  unassignedCents: 0,
  canFinalize: true,
  blockingReasons: [],
  expectedReturns: [],
  scoutPreviews: [],
  ...overrides,
});

/** The full dataset row: every required field, with the fixtures above as defaults. */
const makeDataset = (overrides: Partial<DatasetRow> = {}): DatasetRow => ({
  __typename: 'ShowAndSellDataset',
  unitId: 'unit-1',
  unitDisplayName: 'Camp Council',
  unitTimezone: 'America/Chicago',
  unitCampaignId: 'uc-1',
  campaignName: 'Spring Show',
  campaignYear: 2026,
  catalogId: 'cat-1',
  catalogProducts: [],
  unitPaymentMethods: DEFAULT_PAYMENT_METHODS,
  event: makeEvent(),
  allocations: [],
  signups: [],
  sales: DEFAULT_SALES,
  finalizationPreview: makePreview(),
  finalizations: [],
  selectedFinalization: null,
  ...overrides,
});

/** A QR download-url mock for one method; `delay` holds the query open. */
const qrMock = (paymentMethodId: string, url: string | null, delay?: number): MockedResponse => ({
  request: {
    query: UNIT_PAYMENT_METHOD_QR_DOWNLOAD_URL,
    variables: { unitId: 'unit-1', paymentMethodId },
  },
  result: { data: { unitPaymentMethodQrDownloadUrl: url } },
  ...(delay !== undefined ? { delay } : {}),
});

/** A QR download-url mock that rejects, exercising the lookup's catch path. */
const qrErrorMock = (paymentMethodId: string): MockedResponse => ({
  request: {
    query: UNIT_PAYMENT_METHOD_QR_DOWNLOAD_URL,
    variables: { unitId: 'unit-1', paymentMethodId },
  },
  error: new Error('qr lookup failed'),
});

/** Renders the dialog with the given dataset/mocks; returns the harness. */
const renderDialog = (
  dataset: DatasetRow = makeDataset(),
  mocks: MockedResponse[] = [],
  open = true,
  onClose = vi.fn(),
) => {
  const result = render(
    <MockedProvider mocks={mocks}>
      <PrintableSheetsDialog open={open} onClose={onClose} dataset={dataset} />
    </MockedProvider>,
  );
  return { ...result, onClose };
};

/** The Print Sheet action button, by its accessible name. */
const printButton = (): HTMLElement => screen.getByRole('button', { name: /^Print Sheet$/ });

/** The Download Booth PDF action button, by its accessible name. */
const downloadButton = (): HTMLElement =>
  screen.getByRole('button', { name: /^Download Booth PDF$/ });

/** Clicks the Payment Help Sheet tab and returns once its panel renders. */
const openPaymentHelpTab = async (user: ReturnType<typeof userEvent.setup>): Promise<void> => {
  await user.click(screen.getByTestId('printable-payment-help-sheet'));
};

describe('PrintableSheetsDialog', () => {
  // The QR pipeline falls back to the global fetch, which the repo's setup does
  // not stub; stub it here and restore after every test.
  beforeEach(() => {
    vi.stubGlobal('fetch', pngFetchStub);
    // Reset the PDF-download mock to a resolving default; failure-path tests
    // override the implementation. The repo's afterEach clearAllMocks clears
    // calls but not implementations, so each test re-establishes one here.
    downloadPdfMock.mockReset();
    downloadPdfMock.mockResolvedValue(undefined);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  test('the sales sheet lists buyers, payment methods, lines, and the total', async () => {
    renderDialog();

    // The generation stamp (PRINT-03) frames the sheet.
    expect(await screen.findByText(/^Generated /)).toBeInTheDocument();

    // Buyer, payment summary, and total per sale; the Walk-up
    // fallback stands in for the nameless buyer.
    expect(screen.getByText('Ada Buyer · Cash · $10.00')).toBeInTheDocument();
    expect(screen.getByText('Walk-up · Venmo · $9.00')).toBeInTheDocument();

    // Product lines with their combined quantity and subtotal.
    expect(screen.getByText('Cookie × 2 · $10.00')).toBeInTheDocument();
    expect(screen.getByText('Muffin × 3 · $9.00')).toBeInTheDocument();

    // The running total counts only the ACTIVE sales.
    expect(screen.getByText('Total: $19.00')).toBeInTheDocument();

    // The voided sale is excluded from the sheet entirely.
    expect(screen.queryByText('Cy Buyer')).not.toBeInTheDocument();
    expect(screen.queryByText(/Duplicate sale/)).not.toBeInTheDocument();
  });

  test('the sales sheet reports no sales when the event has none', async () => {
    renderDialog(makeDataset({ sales: [] }), [qrMock('pm-venmo', QR_URL)]);

    expect(await screen.findByText('No sales recorded yet.')).toBeInTheDocument();
    expect(screen.queryByText(/Total:/)).not.toBeInTheDocument();
  });

  test('the sales sheet reports no sales when every sale is voided', async () => {
    renderDialog(
      makeDataset({ sales: [makeSale({ status: 'VOIDED', totalCents: 500 })] }),
      [qrMock('pm-venmo', QR_URL)],
    );

    expect(await screen.findByText('No sales recorded yet.')).toBeInTheDocument();
  });

  test('the payment help sheet embeds QR images and omits built-ins and inactive methods', async () => {
    const user = userEvent.setup();
    renderDialog(makeDataset(), [qrMock('pm-venmo', QR_URL)]);

    await openPaymentHelpTab(user);

    // The active method that carries a QR code renders its embedded image.
    const qrImage = await screen.findByRole('img', { name: 'Venmo QR code' });
    expect(qrImage).toHaveAttribute('src', QR_DATA_URL);
    expect(qrImage).toHaveStyle({ maxWidth: '200px', maxHeight: '200px' });

    // The built-in methods are listed but carry no QR image.
    expect(screen.getByText('Cash')).toBeInTheDocument();
    expect(screen.getByText('Check')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: 'Cash QR code' })).not.toBeInTheDocument();
    expect(screen.queryByRole('img', { name: 'Check QR code' })).not.toBeInTheDocument();

    // The inactive method is omitted from the sheet entirely.
    expect(screen.queryByText('OldPay')).not.toBeInTheDocument();
  });

  test('Print Sheet stays disabled while the QR codes resolve', async () => {
    // A delay of Infinity keeps the download-url query (and thus the whole QR
    // pipeline) pending, holding the print button disabled.
    renderDialog(makeDataset(), [qrMock('pm-venmo', QR_URL, Infinity)]);

    await waitFor(() => {
      expect(printButton()).toBeDisabled();
    });
  });

  test('Print Sheet is enabled when no active method carries a QR code', async () => {
    const user = userEvent.setup();
    // Only the built-ins: none carries a QR code, so the pipeline is skipped
    // and the print button is enabled without waiting.
    renderDialog(
      makeDataset({
        unitPaymentMethods: [
          makePaymentMethod({ paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, hasQrCode: false }),
          makePaymentMethod({ paymentMethodId: 'BUILTIN#CHECK', displayName: 'Check', isBuiltIn: true, hasQrCode: false }),
        ],
      }),
      [],
    );

    expect(printButton()).toBeEnabled();

    await openPaymentHelpTab(user);
    expect(screen.getByText('Cash')).toBeInTheDocument();
    expect(screen.getByText('Check')).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });

  test('a failing QR lookup degrades the method to a text entry', async () => {
    const user = userEvent.setup();
    renderDialog(makeDataset(), [qrErrorMock('pm-venmo')]);

    await openPaymentHelpTab(user);

    // Venmo is still listed, but without an embedded image.
    expect(screen.getByText('Venmo')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: 'Venmo QR code' })).not.toBeInTheDocument();

    // The print button becomes enabled once the lookup settles (with no image).
    await waitFor(() => {
      expect(printButton()).toBeEnabled();
    });
  });

  test('a missing download URL degrades the method to a text entry', async () => {
    const user = userEvent.setup();
    renderDialog(makeDataset(), [qrMock('pm-venmo', null)]);

    await openPaymentHelpTab(user);

    // Venmo is still listed, but without an embedded image.
    expect(screen.getByText('Venmo')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: 'Venmo QR code' })).not.toBeInTheDocument();

    // The print button becomes enabled once the lookup settles (with no image).
    await waitFor(() => {
      expect(printButton()).toBeEnabled();
    });
  });

  test('Print Sheet triggers the browser print dialog', async () => {
    const user = userEvent.setup();
    const printSpy = vi.spyOn(window, 'print').mockImplementation(() => {});
    // Built-ins only: no QR pipeline, so the button is enabled immediately.
    renderDialog(
      makeDataset({
        unitPaymentMethods: [
          makePaymentMethod({ paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, hasQrCode: false }),
        ],
      }),
      [],
    );

    await user.click(printButton());
    expect(printSpy).toHaveBeenCalledTimes(1);
  });

  test('Download Booth PDF is disabled while the QR codes resolve and enabled once they settle', async () => {
    // A pending QR pipeline (Infinity delay) holds the download button disabled.
    const pending = renderDialog(makeDataset(), [qrMock('pm-venmo', QR_URL, Infinity)]);
    await waitFor(() => {
      expect(downloadButton()).toBeDisabled();
    });
    pending.unmount();

    // No active method carries a QR code: the pipeline is skipped and the
    // button is enabled without waiting.
    renderDialog(
      makeDataset({
        unitPaymentMethods: [
          makePaymentMethod({ paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, hasQrCode: false }),
        ],
      }),
      [],
    );
    expect(downloadButton()).toBeEnabled();
  });

  test('Download Booth PDF passes the event metadata, catalog, payment methods, and QR data URLs', async () => {
    const user = userEvent.setup();
    const catalogProducts: DatasetRow['catalogProducts'] = [
      { __typename: 'Product', productId: 'p1', productName: 'Butter Corn', priceCents: 1000, sortOrder: 1 },
    ];
    renderDialog(makeDataset({ catalogProducts }), [qrMock('pm-venmo', QR_URL)]);

    // Wait for the QR pipeline to settle so the button is enabled and
    // qrDataUrls carries the resolved Venmo data URL.
    await waitFor(() => {
      expect(downloadButton()).toBeEnabled();
    });
    await user.click(downloadButton());

    expect(downloadPdfMock).toHaveBeenCalledTimes(1);
    expect(downloadPdfMock).toHaveBeenCalledWith({
      unitDisplayName: 'Camp Council',
      campaignName: 'Spring Show',
      locationName: 'Community Center',
      address: null,
      startAt: '2026-03-01T09:00:00.000Z',
      endAt: '2026-03-01T17:00:00.000Z',
      unitTimezone: 'America/Chicago',
      catalogProducts,
      paymentMethods: DEFAULT_PAYMENT_METHODS,
      qrDataUrls: { 'pm-venmo': QR_DATA_URL },
    });
  });

  test('a PDF generation failure shows a dismissible error alert without crashing the dialog', async () => {
    const user = userEvent.setup();
    downloadPdfMock.mockRejectedValue(new Error('pdf build failed'));
    // Built-ins only: no QR pipeline, so the download button is enabled at once.
    renderDialog(
      makeDataset({
        unitPaymentMethods: [
          makePaymentMethod({ paymentMethodId: 'BUILTIN#CASH', displayName: 'Cash', isBuiltIn: true, hasQrCode: false }),
        ],
      }),
      [],
    );

    await user.click(downloadButton());

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('pdf build failed');
    // The dialog survives the failure: the title and the other actions remain.
    expect(screen.getByText('Printable Sheets')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Print Sheet$/ })).toBeInTheDocument();

    // Dismissible: the alert's close control removes it.
    await user.click(within(alert).getByRole('button', { name: /^Close$/ }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  test('Close dismisses the dialog', async () => {
    const user = userEvent.setup();
    const { onClose } = renderDialog();

    await user.click(screen.getByRole('button', { name: /^Close$/ }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  test('the closed dialog renders nothing', () => {
    renderDialog(makeDataset(), [], false);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.queryByText('Printable Sheets')).not.toBeInTheDocument();
  });

  test('the sales sheet renders split payment legs with their own amounts', async () => {
    renderDialog(
      makeDataset({
        sales: [
          makeSale({
            buyerName: null,
            totalCents: 2500,
            payments: [
              { __typename: 'SalePaymentSnapshot', methodCode: 'CASH', displayName: 'Cash', otherDetails: null, amountCents: 1000 },
              { __typename: 'SalePaymentSnapshot', methodCode: 'pm-venmo', displayName: 'Venmo', otherDetails: null, amountCents: 1500 },
            ],
          }),
        ],
      }),
    );

    // A split sale lists each leg's name and amount; the total stays the sale's own.
    expect(await screen.findByText('Walk-up · Cash $10.00 + Venmo $15.00 · $25.00')).toBeInTheDocument();
  });

  test('the sales sheet renders the OTHER payment leg details when present', async () => {
    renderDialog(
      makeDataset({
        sales: [
          makeSale({
            payments: [
              {
                __typename: 'SalePaymentSnapshot',
                methodCode: 'OTHER',
                displayName: 'Other',
                otherDetails: 'Split: $5 cash, $5 check #104',
                amountCents: 1000,
              },
            ],
          }),
        ],
      }),
    );

    expect(await screen.findByText('Split: $5 cash, $5 check #104')).toBeInTheDocument();
  });

  test('renders catalog & offline tally table above sales even when no sales exist', async () => {
    renderDialog(
      makeDataset({
        sales: [],
        catalogProducts: [
          { __typename: 'Product', productId: 'p2', productName: 'Caramel Corn', priceCents: 1500, sortOrder: 2 },
          { __typename: 'Product', productId: 'p1', productName: 'Butter Corn', priceCents: 1000, sortOrder: 1 },
        ],
      }),
      [qrMock('pm-venmo', QR_URL)],
    );

    const table = await screen.findByRole('table', { name: 'Catalog and offline tally' });
    const rows = within(table).getAllByRole('row');
    expect(within(rows[0]).getByText('Product')).toBeInTheDocument();
    expect(within(rows[0]).getByText('Unit Price')).toBeInTheDocument();
    expect(within(rows[0]).getByText('Sold Qty / Tally')).toBeInTheDocument();
    // Sorted by sortOrder ascending.
    expect(rows[1]).toHaveTextContent('Butter Corn');
    expect(rows[1]).toHaveTextContent('$10.00');
    expect(rows[2]).toHaveTextContent('Caramel Corn');
    expect(rows[2]).toHaveTextContent('$15.00');
    expect(screen.getByText('No sales recorded yet.')).toBeInTheDocument();
  });

  test('marks print-only wrapper and no-print chrome and injects @media print styles while open', async () => {
    const { container } = renderDialog();

    await screen.findByText('Printable Sheets');
    expect(screen.getByText('Printable Sheets').closest('.no-print')).not.toBeNull();
    expect(screen.getByRole('tablist').closest('.no-print')).not.toBeNull();
    expect(screen.getByRole('button', { name: /^Print Sheet$/ }).closest('.no-print')).not.toBeNull();
    expect(document.querySelector('.printable-sheet-root')).not.toBeNull();

    const styleTags = Array.from(document.querySelectorAll('style')).map((tag) => tag.textContent ?? '');
    expect(styleTags.some((css) => css.includes('@media print') && css.includes('.no-print'))).toBe(true);
    expect(container).toBeTruthy();
  });
});
