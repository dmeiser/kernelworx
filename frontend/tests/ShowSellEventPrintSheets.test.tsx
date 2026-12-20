/**
 * Regression coverage for WORK-563 / ARCH-8 (PRINT-01, PRINT-02, PRINT-03; §7.3.3, §7.3.5).
 *
 * `buildSalesSheetHtml` and `buildPaymentHelpHtml` shipped with unit tests only and no
 * caller in the production UI. These tests open the Unit Admin's real Show & Sell event
 * page, reach the sheets from the header, and read the HTML handed to the browser's
 * native print flow the way a printer would: Unit/Campaign/event identity, generation
 * timestamp, current catalog prices, blank rows, active payment methods, the embedded
 * QR image bytes, the Other/split-payment guidance, and the We Owe indicator.
 *
 * They also pin the failure paths a Kernel meets at a store table: an offline or
 * refused QR image still prints a sheet, a failed read can be retried, a refused frame
 * can be tried again, and closing the dialog cancels an in-flight print.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, waitForElementToBeRemoved, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { GraphQLError } from 'graphql';
import {
  GET_SHOW_AND_SELL,
  GET_UNIT,
  GET_UNIT_CAMPAIGN,
  GET_UNIT_CAMPAIGN_CATALOG,
  GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_UNIT_PAYMENT_METHODS,
} from '../src/lib/graphql';
import { ShowSellEventDetailPage } from '../src/pages/ShowSellEventDetailPage';
import {
  PrintDocumentError,
  printDocument,
} from '../src/lib/printDocuments';
import * as printQrModule from '../src/lib/printQr';
import { SHOW_AND_SELL_PAGE_SIZE } from '../src/lib/showSell';
import { QR_IMAGE_DATA_URL, qrImageResponder } from './reportFixtures/datasets';
import { parsePrintHtml } from './reportFixtures/artifactReaders';
import { campaignFixture } from './helpers/unitFixtures';

const mockedPrint = vi.mocked(printDocument);

vi.mock('../src/lib/printDocuments', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/printDocuments')>();
  return { ...actual, printDocument: vi.fn() };
});

const UNIT = 'pack-3149';
const UC = 'pack-3149-fall';
const SSE = 'library';
const ZONE = 'America/Denver';
const CARAMEL = 'PROD#caramel';
const BUTTER = 'PROD#butter';
const VENMO = 'PM#venmo';
const SIGNED_URL = 'https://s3.example.invalid/qr.png?X-Amz-Signature=secret';

const START = '2026-03-28T15:00:00.000Z';
const END = '2026-03-28T18:30:00.000Z';
const DETAIL_PATH = '/show-sell/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId';
const DETAIL_ROUTE = `/show-sell/units/${UNIT}/campaigns/${UC}/show-sell/${SSE}`;
const READ_LIMIT = 10;

const unitRow = {
  __typename: 'Unit',
  unitId: UNIT,
  unitType: 'Pack',
  unitNumber: '3149',
  city: 'Monroe',
  state: 'MI',
  displayName: 'Pack 3149',
  timezone: ZONE,
  splitDefault: 'EQUAL',
  councilNeedBasis: 'FLAT',
  adminCount: 2,
  version: 4,
  createdAt: '2026-01-01T15:00:00.000Z',
  updatedAt: '2026-02-01T15:00:00.000Z',
  createdByAccountId: 'ACCOUNT#casey',
};

function eventFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ShowAndSellAdmin',
    showAndSellId: SSE,
    unitId: UNIT,
    unitCampaignId: UC,
    locationName: 'Library on Main',
    address: '200 Main St',
    startAt: START,
    endAt: END,
    status: 'SCHEDULED',
    splitMethod: 'TIME_WORKED',
    weOweEnabled: true,
    productIds: [CARAMEL, BUTTER],
    allocations: [],
    slots: [],
    version: 7,
    createdAt: '2026-03-01T15:00:00.000Z',
    updatedAt: '2026-03-20T15:00:00.000Z',
    createdByAccountId: 'ACCOUNT#casey',
    updatedByAccountId: 'ACCOUNT#casey',
    cancelledByAccountId: null,
    cancelledAt: null,
    cancellationReason: null,
    ...overrides,
  };
}

function methodRow(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'UnitPaymentMethod',
    paymentMethodId: 'CASH',
    unitId: UNIT,
    displayName: 'Cash',
    isActive: true,
    qrCodeS3Key: null,
    createdAt: null,
    version: 0,
    ...overrides,
  };
}

function activeMethods(overrides: Record<string, unknown>[] = []) {
  return [
    methodRow(),
    methodRow({ paymentMethodId: 'CHECK', displayName: 'Check' }),
    methodRow({ paymentMethodId: 'OTHER', displayName: 'Other' }),
    methodRow({
      paymentMethodId: VENMO,
      displayName: 'Troop Venmo',
      isActive: true,
      qrCodeS3Key: 'attachments/pack-3149/qr/venmo.png',
      createdAt: '2026-01-10T15:00:00.000Z',
      version: 2,
    }),
    ...overrides,
  ];
}

function catalogPayload(products?: unknown[]) {
  return {
    __typename: 'UnitCampaignCatalog',
    catalogId: 'CATALOG#popcorn-2026',
    catalogName: 'Popcorn 2026',
    products: products ?? [
      { __typename: 'CatalogProduct', productId: CARAMEL, productName: 'Caramel Corn', description: null, price: 6, sortOrder: 1 },
      { __typename: 'CatalogProduct', productId: BUTTER, productName: 'Butter Popcorn', description: null, price: 7.5, sortOrder: 2 },
    ],
  };
}

interface ReadOptions {
  methods?: unknown[];
  methodsDelayMs?: number;
  catalog?: unknown;
  qrAnswer?: unknown;
  catalogError?: Error;
  catalogRefusal?: { current: boolean };
}

function catalogMock(options: ReadOptions) {
  if (options.catalogRefusal) {
    const refusal = options.catalogRefusal;
    return {
      result: () =>
        refusal.current
          ? { errors: [options.catalogError ?? new GraphQLError('forbidden')] }
          : { data: { unitCampaignCatalog: catalogPayload() } },
    };
  }
  if (options.catalogError) return { error: options.catalogError };
  const catalog = options.catalog === undefined ? catalogPayload() : options.catalog;
  return { result: { data: { unitCampaignCatalog: catalog } } };
}

function baseReads(options: ReadOptions = {}) {
  const methods = options.methods ?? activeMethods();
  return [
    {
      request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: SSE } },
      maxUsageCount: READ_LIMIT,
      result: { data: { showAndSell: eventFixture() } },
    },
    {
      request: { query: GET_UNIT, variables: { unitId: UNIT } },
      maxUsageCount: READ_LIMIT,
      result: { data: { unit: unitRow } },
    },
    {
      request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: UC } },
      maxUsageCount: READ_LIMIT,
      result: {
        data: { unitCampaign: campaignFixture({ unitCampaignId: UC, unitId: UNIT, campaignName: 'Fall Popcorn 2026' }) },
      },
    },
    {
      request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } },
      maxUsageCount: READ_LIMIT,
      ...catalogMock(options),
    },
    {
      request: { query: LIST_UNIT_PAYMENT_METHODS, variables: { unitId: UNIT, includeInactive: false } },
      maxUsageCount: READ_LIMIT,
      delay: options.methodsDelayMs,
      result: (variables: { includeInactive?: boolean }) => ({
        data: {
          unitPaymentMethods: variables.includeInactive
            ? methods
            : methods.filter((row) => (row as { isActive?: boolean }).isActive !== false),
        },
      }),
    },
    {
      request: { query: GET_UNIT_PAYMENT_METHOD_QR_DOWNLOAD, variables: { unitId: UNIT, paymentMethodId: VENMO } },
      maxUsageCount: READ_LIMIT,
      result: {
        data: {
          unitPaymentMethodQrDownloadUrl: options.qrAnswer === undefined
            ? { __typename: 'UnitPaymentMethodQrDownload', downloadUrl: SIGNED_URL, expiresAt: '2099-01-01T00:00:00.000Z' }
            : options.qrAnswer,
        },
      },
    },
    {
      request: {
        query: LIST_EVENT_INVENTORY_ALLOCATIONS,
        variables: { unitCampaignId: UC, productId: undefined, showAndSellId: undefined, status: undefined, page: { limit: SHOW_AND_SELL_PAGE_SIZE } },
      },
      maxUsageCount: READ_LIMIT,
      result: {
        data: {
          eventInventoryAllocations: {
            __typename: 'EventInventoryAllocationConnection',
            items: [],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      },
    },
  ];
}

function renderPage(mocks: unknown[] = baseReads()) {
  return render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[DETAIL_ROUTE]}>
        <Routes>
          <Route path={DETAIL_PATH} element={<ShowSellEventDetailPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

async function openPrintDialog(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByTestId('event-status');
  await user.click(screen.getByTestId('print-sheets-open'));
  await screen.findByTestId('print-sheets-summary');
  await waitFor(() => expect(screen.getByTestId('print-sales-sheet')).toBeEnabled());
}

function lastPrintedHtml(): string {
  const call = mockedPrint.mock.calls.at(-1);
  if (call === undefined) throw new Error('printDocument was never called');
  return call[0];
}

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(qrImageResponder('ok')));
  mockedPrint.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  mockedPrint.mockReset();
});

describe('PRINT-01 / PRINT-02: the Unit Admin reaches both printable sheets from the event page', () => {
  it('opens the print dialog, embeds the QR image bytes, and prints the sales sheet', async () => {
    const user = userEvent.setup();
    renderPage();

    await openPrintDialog(user);
    expect(screen.getByTestId('print-sheets-summary')).toHaveTextContent('Popcorn 2026 · 2 products · 4 active payment methods');
    await waitFor(() => expect(screen.getByTestId(`print-qr-status-${VENMO}`)).toHaveTextContent('QR code embedded'));
    expect(screen.getByTestId('print-qr-status-CASH')).toHaveTextContent('no QR image attached');
    expect(fetch).toHaveBeenCalledWith(SIGNED_URL, { method: 'GET', cache: 'no-store', credentials: 'omit' });

    await user.click(screen.getByTestId('print-sales-sheet'));

    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
    const document = parsePrintHtml(lastPrintedHtml());
    const text = document.body.textContent ?? '';
    expect(text).toContain('Show & Sell sales sheet');
    expect(text).toContain('Pack 3149');
    expect(text).toContain('Fall Popcorn 2026 (pack-3149-fall)');
    expect(text).toContain('Library on Main');
    expect(text).toContain('200 Main St');
    expect(text).toContain('9:00 AM');
    expect(text).toContain(ZONE);
    expect(text).toContain('Caramel Corn$6.00');
    expect(text).toContain('Butter Popcorn$7.50');
    expect(text).toContain('We Owe is offered');
    expect(text).toContain('For split payments, select Other and enter each payment method and amount.');
    expect(document.querySelectorAll('table')[1].querySelectorAll('tbody tr')).toHaveLength(12);
    expect(lastPrintedHtml()).not.toContain(SIGNED_URL);
    expect(screen.getByTestId('print-sheets-status')).toHaveTextContent('Sales sheet sent to the browser print dialog.');
  });

  it('prints the payment/help sheet with the embedded QR data URL, buyer guidance, and no sales grid', async () => {
    const user = userEvent.setup();
    renderPage();

    await openPrintDialog(user);
    await waitFor(() => expect(screen.getByTestId(`print-qr-status-${VENMO}`)).toHaveTextContent('QR code embedded'));
    await user.click(screen.getByTestId('print-payment-help'));

    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
    const html = lastPrintedHtml();
    const document = parsePrintHtml(html);
    const text = document.body.textContent ?? '';
    expect(text).toContain('Payment help');
    expect(text).toContain('Ways to pay at this event');
    expect(text).toContain('Other and split payments');
    expect(text).toContain('Cash');
    expect(text).toContain('Check');
    expect(text).toContain('Other');
    expect(text).toContain('Troop Venmo');
    expect(document.querySelector(`img[src="${QR_IMAGE_DATA_URL}"]`)).not.toBeNull();
    expect(text).not.toContain('Sales (print one row per sale)');
    expect(html).not.toContain(SIGNED_URL);
    expect(screen.getByTestId('print-sheets-status')).toHaveTextContent('Payment help sheet sent to the browser print dialog.');
  });

  it('excludes retired payment methods from the printed snapshot', async () => {
    const user = userEvent.setup();
    const methods = activeMethods();
    methods[3] = methodRow({ ...methods[3], paymentMethodId: VENMO, displayName: 'Retired Venmo', isActive: false });
    renderPage(baseReads({ methods: [...methods, methodRow({ paymentMethodId: 'PM#old', displayName: 'Old Check', isActive: false, createdAt: '2026-01-01T00:00:00Z' })] }));

    await openPrintDialog(user);
    expect(screen.queryByTestId('print-qr-status-PM#old')).toBeNull();
    await user.click(screen.getByTestId('print-sales-sheet'));
    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
    expect(lastPrintedHtml()).not.toContain('Old Check');
  });
});

describe('the paper fallback when the network or data is not whole', () => {
  it('still prints the payment/help sheet when the browser is offline, and says why the QR is absent', async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis.navigator, 'onLine', 'get').mockReturnValue(false);
    renderPage();

    await openPrintDialog(user);
    await waitFor(() => expect(screen.getByTestId(`print-qr-status-${VENMO}`)).toHaveTextContent('This device is offline'));
    expect(fetch).not.toHaveBeenCalled();

    await user.click(screen.getByTestId('print-payment-help'));
    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
    const document = parsePrintHtml(lastPrintedHtml());
    expect(document.querySelector('img')).toBeNull();
    expect(document.body.textContent).toContain('No QR code for this method.');
  });

  it('still prints when the QR link is refused or the image fetch fails', async () => {
    const user = userEvent.setup();
    vi.stubGlobal('fetch', vi.fn(qrImageResponder('offline')));
    renderPage(baseReads({ qrAnswer: { __typename: 'UnitPaymentMethodQrDownload', downloadUrl: SIGNED_URL, expiresAt: '2020-01-01T00:00:00.000Z' } }));

    await openPrintDialog(user);
    await waitFor(() => expect(screen.getByTestId(`print-qr-status-${VENMO}`)).toHaveTextContent('had expired'));

    await user.click(screen.getByTestId('print-payment-help'));
    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
    expect(parsePrintHtml(lastPrintedHtml()).querySelector('img')).toBeNull();
  });

  it('keeps both print actions disabled while a slow payment-method read is in flight', async () => {
    // Catalog resolves quickly (as when cached by the Stock tab); methods answer slowly.
    renderPage(baseReads({ methodsDelayMs: 600 }));

    await screen.findByTestId('event-status');
    fireEvent.click(screen.getByTestId('print-sheets-open'));
    await act(() => new Promise((resolve) => setTimeout(resolve, 200)));
    expect(screen.getByTestId('print-sales-sheet')).toBeDisabled();
    expect(screen.getByTestId('print-payment-help')).toBeDisabled();
    expect(screen.queryByTestId('print-sheets-summary')).not.toBeInTheDocument();

    await screen.findByTestId('print-sheets-summary');
    await waitFor(() => expect(screen.getByTestId('print-sales-sheet')).toBeEnabled());
    expect(screen.getByTestId('print-payment-help')).toBeEnabled();
    expect(screen.getByTestId('print-sheets-summary')).toHaveTextContent('4 active payment methods');
  });

  it('prints the empty-catalog and no-methods sentences when the campaign has neither', async () => {
    const user = userEvent.setup();
    renderPage(baseReads({ catalog: catalogPayload([]), methods: [] }));

    await openPrintDialog(user);
    expect(screen.getByTestId('print-sheets-summary')).toHaveTextContent('0 products · 0 active payment methods');
    expect(screen.getByTestId('print-qr-empty')).toHaveTextContent('no payment methods listed');

    await user.click(screen.getByTestId('print-sales-sheet'));
    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
    expect(lastPrintedHtml()).toContain('catalog has no products');
  });

  it('falls back to the raw ids when the Unit and Unit Campaign reads are refused', async () => {
    const user = userEvent.setup();
    const mocks = baseReads().map((mock) => {
      const query = (mock as { request: { query: unknown } }).request.query;
      if (query === GET_UNIT) {
        return { ...mock, error: new GraphQLError('forbidden', { extensions: { errorCode: 'FORBIDDEN' } }) };
      }
      return query === GET_UNIT_CAMPAIGN ? { ...mock, result: { data: { unitCampaign: null } } } : mock;
    });
    renderPage(mocks);

    await openPrintDialog(user);
    await user.click(screen.getByTestId('print-sales-sheet'));
    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
    expect(lastPrintedHtml()).toContain(`Unit ${UNIT}`);
    expect(lastPrintedHtml()).toContain(`${UC} (${UC})`);
  });

  it('ignores a QR snapshot that finishes after the dialog has already closed', async () => {
    const user = userEvent.setup();
    let finishQr: ((snapshot: { methods: unknown[]; results: unknown[] }) => void) | undefined;
    vi.spyOn(printQrModule, 'attachQrImages').mockImplementationOnce(
      () => new Promise((resolve) => { finishQr = resolve as typeof finishQr; }),
    );
    renderPage();

    await screen.findByTestId('event-status');
    await user.click(screen.getByTestId('print-sheets-open'));
    await screen.findByTestId('print-sheets-title');
    await user.click(screen.getByTestId('print-sheets-close'));
    await waitForElementToBeRemoved(() => screen.queryByTestId('print-sheets-title'));

    finishQr?.({ methods: [], results: [] });
    await user.click(screen.getByTestId('print-sheets-open'));
    await openPrintDialog(user);
    expect(screen.getByTestId('print-sales-sheet')).toBeEnabled();
  });
});

describe('read and print failures stay recoverable', () => {
  it('surfaces a failed read with a retry that re-reads the catalog', async () => {
    const user = userEvent.setup();
    // The Stock board and the dialog share this query, so let the test clear the
    // refusal at the retry rather than counting how many reads the mount made.
    const catalogRefusal = { current: true };
    renderPage(baseReads({ catalogError: new GraphQLError('forbidden', { extensions: { errorCode: 'FORBIDDEN' } }), catalogRefusal }));

    await screen.findByTestId('allocation-note');
    await user.click(screen.getByTestId('print-sheets-open'));
    expect(await screen.findByTestId('print-sheets-read-error')).toHaveTextContent('The catalog and payment methods could not be loaded.');
    expect(screen.getByTestId('print-sales-sheet')).toBeDisabled();
    expect(screen.getByTestId('print-payment-help')).toBeDisabled();

    catalogRefusal.current = false;
    await user.click(screen.getByTestId('print-sheets-retry'));
    expect(await screen.findByTestId('print-sheets-summary', undefined, { timeout: 5000 })).toHaveTextContent('2 products');
    await user.click(screen.getByTestId('print-sales-sheet'));
    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
  });

  it('shows a print failure, dismisses it, and allows another attempt', async () => {
    const user = userEvent.setup();
    renderPage();
    mockedPrint.mockRejectedValueOnce(new PrintDocumentError('frame', 'The browser would not open a frame to print from.'));

    await openPrintDialog(user);
    await user.click(screen.getByTestId('print-sales-sheet'));

    expect(await screen.findByTestId('print-sheets-error')).toHaveTextContent('The browser would not open a frame to print from.');
    await user.click(within(screen.getByTestId('print-sheets-error')).getByRole('button'));
    expect(screen.queryByTestId('print-sheets-error')).toBeNull();

    await user.click(screen.getByTestId('print-sales-sheet'));
    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(2));
    expect(screen.getByTestId('print-sheets-status')).toHaveTextContent('Sales sheet sent to the browser print dialog.');
  });

  it('uses a readable fallback when a non-Error is thrown', async () => {
    const user = userEvent.setup();
    renderPage();
    mockedPrint.mockRejectedValueOnce('blocked');

    await openPrintDialog(user);
    await user.click(screen.getByTestId('print-payment-help'));
    expect(await screen.findByTestId('print-sheets-error')).toHaveTextContent('Could not open the browser print dialog.');
  });

  it('falls back to named methods without images if the QR snapshot itself rejects', async () => {
    const user = userEvent.setup();
    const attach = vi.spyOn(printQrModule, 'attachQrImages').mockRejectedValueOnce(new Error('unexpected'));
    renderPage();

    await openPrintDialog(user);
    await waitFor(() => expect(attach).toHaveBeenCalledTimes(1));
    await user.click(screen.getByTestId('print-payment-help'));
    await waitFor(() => expect(mockedPrint).toHaveBeenCalledTimes(1));
    expect(lastPrintedHtml()).toContain('Troop Venmo');
  });
});

describe('closing the dialog cancels an in-flight print and resets its state', () => {
  it('aborts the signal, blocks backdrop dismissal while printing, and drops a late failure', async () => {
    const user = userEvent.setup();
    let rejectPrint: ((reason: unknown) => void) | undefined;
    let capturedSignal: AbortSignal | undefined;
    mockedPrint.mockImplementationOnce((_html, options) => {
      capturedSignal = options?.signal;
      return new Promise((_resolve, reject) => {
        rejectPrint = reject;
      });
    });
    renderPage();

    await openPrintDialog(user);
    await user.click(screen.getByTestId('print-sales-sheet'));
    expect(mockedPrint).toHaveBeenCalledTimes(1);

    // MUI routes a backdrop/Escape close through Dialog's onClose, which is withheld
    // while a print is being prepared.
    await user.keyboard('{Escape}');
    expect(screen.getByTestId('print-sheets-title')).toBeInTheDocument();

    await user.click(screen.getByTestId('print-sheets-close'));
    expect(capturedSignal?.aborted).toBe(true);
    await waitForElementToBeRemoved(() => screen.queryByTestId('print-sheets-title'));

    rejectPrint?.(new Error('late failure'));
    await user.click(screen.getByTestId('print-sheets-open'));
    await screen.findByTestId('print-sheets-summary');
    expect(screen.queryByTestId('print-sheets-error')).toBeNull();
    expect(screen.getByTestId('print-sheets-status').textContent).toBe('');
  });

  it('aborts a pending native print on route unmount and ignores its late settlement', async () => {
    const user = userEvent.setup();
    let resolvePrint: (() => void) | undefined;
    let capturedSignal: AbortSignal | undefined;
    mockedPrint.mockImplementationOnce((_html: string, options?: { signal?: AbortSignal }) => {
      capturedSignal = options?.signal;
      return new Promise<void>((resolve) => { resolvePrint = resolve; });
    });
    const view = renderPage();

    await openPrintDialog(user);
    await user.click(screen.getByTestId('print-sales-sheet'));
    expect(capturedSignal?.aborted).toBe(false);
    view.unmount();
    expect(capturedSignal?.aborted).toBe(true);
    resolvePrint?.();
    expect(mockedPrint).toHaveBeenCalledTimes(1);

    // Reopen with no pending print and close via the Close button.
    const second = renderPage();
    await openPrintDialog(user);
    await user.click(screen.getByTestId('print-sheets-close'));
    await waitForElementToBeRemoved(() => screen.queryByTestId('print-sheets-title'));
    second.unmount();
  });
});
