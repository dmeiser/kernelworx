/**
 * Stage 7 §7.5.6 — the access checks over the reporting surfaces, and what a report
 * session leaves behind when it ends.
 *
 * The order asks for two things, and they are measured differently:
 *
 * - **Accessibility and mobile** are read off the artifact the reader actually gets:
 *   the screen's own DOM (roles, names, live region, tab ring, table semantics) and
 *   the printed document (language, table names, column headers, picture text). A
 *   stylesheet claim is checked against the CSS the app emits, not against a comment
 *   in the component.
 * - **Cleanup** is a census, not a promise: every object URL the session created is
 *   accounted for, no anchor or print frame survives it, a walk or a file still in
 *   flight is aborted when the screen goes away or the report changes, and the rows
 *   the report walked never enter the shared cache — while an unrelated lane's record
 *   in that same cache comes back byte for byte.
 *
 * The access checks found three defects in the printed report sheet, and they are
 * fixed in this branch rather than filed: the print document had no `lang`, its
 * column headers had no `scope`, its tables carried no accessible name, and its
 * totals row was bare numbers under unlabelled columns. The wide-table container was
 * also not keyboard-scrollable, which is the only way a phone-width report can be
 * read in full. Each fix is named by a test below and killed by a plant in §7.5.6's
 * mutation run.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApolloClient, ApolloLink, InMemoryCache, Observable, gql, type FetchResult } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { configure, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { InventoryReportPage } from '../src/pages/InventoryReportPage';
import { ReportControls } from '../src/components/ReportControls';
import { assembleInventoryReport } from '../src/lib/inventoryReport';
import { reportPrintHtml } from '../src/lib/reportPrint';
import { buildPaymentHelpHtml, buildSalesSheetHtml, type PrintCatalogProduct } from '../src/lib/printDocuments';
import { attachQrImages, apolloQrDownloadReader, type QrDownloadReader } from '../src/lib/printQr';
import type { ReportArtifactSource } from '../src/lib/reportArtifacts';
import type { ReportHeader } from '../src/lib/reportModel';
import { parsePrintHtml } from './reportFixtures/artifactReaders';
import { FIXTURE_SCOUTS, FIXTURE_SCOPE, noSalesEvent, qrImageResponder } from './reportFixtures/datasets';
import { campaignFixture, catalogViewFixture, membershipFixture, unitFixture } from './helpers/unitFixtures';
import { readFile } from 'node:fs/promises';

configure({ asyncUtilTimeout: 15000 });

const UNIT_ID = 'UNIT-7560';
const CAMPAIGN_ID = 'UNITCAMP-756';

const NOW = new Date('2026-12-16T04:00:00.000Z');

// ---------------------------------------------------------------------------
// Fixtures: the rows the app answers with.
// ---------------------------------------------------------------------------

const balance = (productId: string, kernel: number, onOrder: number) => ({
  __typename: 'InventoryPosition',
  unitCampaignId: CAMPAIGN_ID,
  productId,
  kernelPhysicalQty: kernel,
  soldInPossessionQty: 0,
  councilOnOrderQty: onOrder,
  version: 3,
  createdAt: '2026-01-05T15:00:00Z',
  updatedAt: '2026-01-05T15:00:00Z',
  sellableKernelQty: kernel,
  assignedOpenQty: 0,
  unassignedKernelQty: kernel,
  assignmentOverageQty: 0,
  withScoutQty: 0,
  totalUnitOwnedUndeliveredQty: kernel,
});

const custody = (productId: string, profileId: string, withScoutQty: number) => ({
  __typename: 'ScoutCustodyBalance',
  unitCampaignId: CAMPAIGN_ID,
  productId,
  profileId,
  campaignId: 'CAMPAIGN-756',
  withScoutQty,
  version: 2,
  createdAt: '2026-01-05T15:00:00Z',
  updatedAt: '2026-01-05T15:00:00Z',
});

const allocation = (productId: string, showAndSellId: string, allocatedQty: number, soldQty: number) => ({
  __typename: 'ShowAndSellAllocation',
  unitCampaignId: CAMPAIGN_ID,
  productId,
  showAndSellId,
  startAt: '2026-03-01T18:00:00Z',
  endAt: '2026-03-01T20:00:00Z',
  status: 'OPEN',
  allocatedQty,
  soldQty,
  releasedQty: 0,
  remainingQty: allocatedQty - soldQty,
  version: 1,
  createdAt: '2026-01-05T15:00:00Z',
  updatedAt: '2026-01-05T15:00:00Z',
});

const obligation = (weOweId: string, productId: string, originalQty: number) => ({
  __typename: 'WeOweObligation',
  weOweId,
  unitCampaignId: CAMPAIGN_ID,
  showAndSellId: 'SSE#library-756',
  saleId: `SALE-${weOweId}`,
  lineItemId: `LINE-${weOweId}`,
  buyerName: 'Rosa Buyer Fixture',
  productId,
  productNameSnapshot: 'Cheese Block',
  originalQty,
  fulfilledQty: 1,
  cancelledQty: 0,
  reservedQty: 1,
  remainingQty: originalQty - 1,
  uncoveredQty: 0,
  valueCentsSnapshot: originalQty * 1000,
  status: 'OPEN',
  closeReason: null,
  version: 1,
  createdAt: '2026-01-05T15:00:00Z',
  closedAt: null,
});

const orderLine = (orderId: string, productId: string, quantity: number) => ({
  __typename: 'AdminOrderLineFact',
  orderId,
  campaignId: 'CAMPAIGN-756',
  profileId: 'PROFILE-scout-756',
  unitId: UNIT_ID,
  unitCampaignId: CAMPAIGN_ID,
  customerName: 'Rosa Buyer Fixture',
  customerPhone: null,
  customerAddress: null,
  productId,
  productName: 'Cheese Block',
  lineItemId: `${orderId}-1`,
  quantity,
  fulfilledQuantity: 0,
  pricePerUnitCents: 1000,
  subtotalCents: quantity * 1000,
  orderTotalCents: quantity * 1000,
  paymentMethod: 'CASH',
  orderDate: '2026-03-01T18:30:00Z',
  fulfillmentVersion: 1,
});

function page(field: string, items: readonly unknown[], nextCursor: string | null = null) {
  return {
    items,
    pageInfo: { __typename: 'PageInfo', endCursor: nextCursor, hasNextPage: nextCursor !== null },
    __typename: `${field.charAt(0).toUpperCase()}${field.slice(1)}Connection`,
  };
}

/** What each operation this screen issues answers with, by operation name. */
const ANSWERS: Record<string, () => Record<string, unknown>> = {
  GetUnitCampaign: () => ({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
  GetUnit: () => ({ unit: unitFixture({ unitId: UNIT_ID, councilNeedBasis: 'AFTER_ASSIGNMENTS' }) }),
  GetUnitCampaignCatalog: () => ({ unitCampaignCatalog: catalogViewFixture() }),
  ListUnitCampaignRoster: () => ({
    unitCampaignRoster: page('unitCampaignRoster', [
      membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: 'PROFILE-scout-756', scoutName: 'Scout Of This Report' }),
    ]),
  }),
  GetInventoryPositions: () => ({ inventoryPositions: page('inventoryPositions', [balance('PROD#cheese', 30, 4)]) }),
  GetScoutCustodyBalances: () => ({ scoutCustodyBalances: page('scoutCustodyBalances', [custody('PROD#cheese', 'PROFILE-scout-756', 10)]) }),
  ListEventInventoryAllocations: () => ({ eventInventoryAllocations: page('eventInventoryAllocations', [allocation('PROD#cheese', 'SSE#library-756', 8, 2)]) }),
  ListWeOweObligations: () => ({ weOweObligations: page('weOweObligations', [obligation('OWE#756', 'PROD#cheese', 5)]) }),
  ListUnitCampaignOrderLines: () => ({ unitCampaignOrderLines: page('unitCampaignOrderLines', [orderLine('ORD#756', 'PROD#cheese', 6)]) }),
  UnitPaymentMethodQrDownloadUrl: () => ({
    unitPaymentMethodQrDownloadUrl: { __typename: 'QrDownloadPayload', downloadUrl: 'https://example.invalid/qr.png', expiresAt: '2026-12-16T04:10:00Z' },
  }),
};

function answerFor(operationName: string): Record<string, unknown> | undefined {
  return ANSWERS[operationName]?.();
}

interface ClientOptions {
  /** How long each read waits before answering, which is what makes a cancel observable. */
  delayMs?: number;
  /** Every signal the report walks handed to the transport, in the order they arrived. */
  signals: AbortSignal[];
}

/** A transport that answers this screen's reads and records the walk's cancellation. */
function scriptedClient(options: ClientOptions): ApolloClient {
  const link = new ApolloLink((operation) => {
    const context = operation.getContext() as { fetchOptions?: { signal?: AbortSignal } };
    if (context.fetchOptions?.signal !== undefined) options.signals.push(context.fetchOptions.signal);
    const data = answerFor(operation.operationName ?? '');
    return new Observable<FetchResult>((observer) => {
      const timer = setTimeout(() => {
        observer.next({ data });
        observer.complete();
      }, options.delayMs ?? 0);
      return () => clearTimeout(timer);
    });
  });
  return new ApolloClient({ link, cache: new InMemoryCache() });
}

/** The same transport with one operation refusing, which is how a failed page is reached. */
function failingClient(failOn: string, message: string): ApolloClient {
  const link = new ApolloLink((operation) => {
    if (operation.operationName === failOn) {
      return new Observable<FetchResult>((observer) => {
        observer.error(new Error(message));
      });
    }
    return new Observable<FetchResult>((observer) => {
      observer.next({ data: answerFor(operation.operationName ?? '') });
      observer.complete();
    });
  });
  return new ApolloClient({ link, cache: new InMemoryCache() });
}

function renderReport(client: ApolloClient) {
  return render(
    <ApolloProvider client={client}>
      <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/inventory`]}>
        <Routes>
          <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/inventory" element={<InventoryReportPage />} />
        </Routes>
      </MemoryRouter>
    </ApolloProvider>,
  );
}

async function renderReady(client: ApolloClient) {
  const view = renderReport(client);
  await screen.findByTestId('inventory-table');
  return view;
}

// ---------------------------------------------------------------------------
// The browser's download seam, and the CSS the app emits.
// ---------------------------------------------------------------------------

let createdUrls: string[] = [];
let revokedUrls: string[] = [];
let handedOver: Blob[] = [];

interface CapturedFile {
  fileName: string;
  blob: Blob;
}

let capturedFiles: CapturedFile[] = [];

beforeEach(() => {
  createdUrls = [];
  revokedUrls = [];
  handedOver = [];
  capturedFiles = [];
  vi.spyOn(URL, 'createObjectURL').mockImplementation((blob: Blob | MediaSource) => {
    const url = `blob:kernelworx-756-${String(handedOver.length + 1)}`;
    handedOver.push(blob as Blob);
    createdUrls.push(url);
    return url;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url: string) => {
    revokedUrls.push(url);
  });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    capturedFiles.push({ fileName: this.download, blob: handedOver[capturedFiles.length] });
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

/** Every rule the app injected into the document, as text — what the browser really got. */
function emittedCss(): string {
  return [...document.querySelectorAll('style')].map((node) => node.textContent ?? '').join('\n');
}

/** The CSS rules that apply to one element, by the class names it carries. */
function cssFor(element: Element): string {
  const css = emittedCss();
  return [...element.classList]
    .map((name) => css.split('}').filter((rule) => rule.includes(`.${name}`)).join('}'))
    .join('}');
}

// ---------------------------------------------------------------------------
// A report assembled for the print-document checks.
// ---------------------------------------------------------------------------

const header: Omit<ReportHeader, 'report' | 'scope'> = {
  generatedAt: NOW.toISOString(),
  filters: [],
  sourceVersions: { 'balance:uc-fixture:PROD#cheese': 3 },
};

/** The same rows, addressed to the fixture scope the assembler is asked about. */
function scoped<T extends { unitCampaignId: string }>(row: T): T {
  return { ...row, unitCampaignId: FIXTURE_SCOPE.unitCampaignId } as T;
}

const assembled = assembleInventoryReport(
  {
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    balances: [scoped(balance('PROD#cheese', 30, 4))] as never,
    custody: [scoped(custody('PROD#cheese', FIXTURE_SCOUTS[0].profileId, 10))] as never,
    allocations: [scoped(allocation('PROD#cheese', 'SSE#library-fixture', 8, 2))] as never,
    obligations: [scoped(obligation('OWE#fixture', 'PROD#cheese', 5))] as never,
    orderLines: [{ ...scoped(orderLine('ORD#fixture', 'PROD#cheese', 6)), unitId: FIXTURE_SCOPE.unitId }] as never,
  },
  header,
);

const printSections = [
  { caption: 'Product inventory', table: assembled.table },
  { caption: 'Custody with Scouts', table: assembled.custody },
];

const printHtml = reportPrintHtml('Inventory', assembled, printSections);

const CATALOG: PrintCatalogProduct[] = [{ productId: 'PROD#cheese', productName: 'Cheese Block', priceCents: 1000 }];

// ---------------------------------------------------------------------------

describe('the printed report sheet is readable by assistive technology (§7.5.6)', () => {
  it('names the document language, and never carries a script or a remote asset', () => {
    const document = parsePrintHtml(printHtml);
    expect(document.documentElement.getAttribute('lang'), 'a paper report still needs a language').toBe('en');
    expect(String(document.querySelector('title')?.textContent).trim()).not.toBe('');
    expect(printHtml).not.toContain('<script');
    expect(printHtml).not.toMatch(/\s(src|href)=/);
  });

  it('names every table, and scopes every column header to its column', () => {
    const document = parsePrintHtml(printHtml);
    const tables = [...document.querySelectorAll('table')];
    expect(tables).toHaveLength(printSections.length);
    printSections.forEach((section, index) => {
      const table = tables[index];
      const labelId = table.getAttribute('aria-labelledby');
      expect(labelId, `the ${section.caption} table carries an accessible name`).not.toBeNull();
      expect(String(document.getElementById(String(labelId))?.textContent)).toBe(section.caption);
      const heads = [...table.querySelectorAll('thead th')];
      expect(heads.map((th) => th.getAttribute('scope'))).toEqual(section.table.columns.map(() => 'col'));
      expect(heads.map((th) => th.textContent)).toEqual(section.table.columns.map((column) => column.label));
      expect(table.querySelectorAll('tbody tr')).toHaveLength(section.table.rows.length);
    });
  });

  it('says the foot is a total line, and not another row of the report', () => {
    const document = parsePrintHtml(printHtml);
    for (const table of [...document.querySelectorAll('table')]) {
      const foot = [...table.querySelectorAll('tfoot td')].map((cell) => String(cell.textContent));
      expect(foot.length).toBeGreaterThan(0);
      expect(foot[0], 'the first footer cell speaks').toBe('Total');
    }
  });

  it('the paper sheets carry a language, a title, and row headers on the grids', () => {
    const sales = parsePrintHtml(buildSalesSheetHtml(noSalesEvent(), CATALOG, [{ paymentMethodId: 'PM#cash', displayName: 'Cash', qr: null }], { generatedAt: NOW }));
    expect(sales.documentElement.getAttribute('lang')).toBe('en');
    expect(String(sales.querySelector('title')?.textContent).trim()).not.toBe('');
    expect(sales.querySelectorAll('tbody th[scope="row"]').length).toBeGreaterThan(0);
    expect(sales.querySelectorAll('table caption').length).toBeGreaterThan(0);
  });

  it('the QR picture is described by name, not by position', async () => {
    const read: QrDownloadReader = async () => ({ downloadUrl: 'https://example.invalid/qr.png', expiresAt: '2026-12-16T04:10:00.000Z' });
    const snapshot = await attachQrImages(read, FIXTURE_SCOPE.unitId, [{ paymentMethodId: 'PM#qr', unitId: FIXTURE_SCOPE.unitId, displayName: 'QR Pay', qrCodeS3Key: 'qr/qr.png' }], { now: NOW, fetchImage: qrImageResponder('ok') });
    const help = parsePrintHtml(buildPaymentHelpHtml(noSalesEvent(), snapshot.methods, { generatedAt: NOW }));
    const images = [...help.querySelectorAll('img')];
    expect(images).toHaveLength(1);
    expect(String(images[0].getAttribute('alt'))).toContain('QR Pay');
  });

  it('the boxes a pen ticks are decoration, and their meaning is in words beside them', () => {
    const sales = parsePrintHtml(buildSalesSheetHtml(noSalesEvent(), CATALOG, [{ paymentMethodId: 'PM#cash', displayName: 'Cash', qr: null }], { generatedAt: NOW }));
    const decorative = [...sales.querySelectorAll('[aria-hidden="true"]')];
    expect(decorative.length).toBeGreaterThan(0);
    expect([...decorative].every((node) => String(node.textContent) === ''), 'a hidden box carries no text of its own').toBe(true);
    expect([...sales.querySelectorAll('li')].map((item) => String(item.textContent))).toContain('Cash');
  });

  it('the paper sheet never makes meaning out of color alone', () => {
    const html = buildSalesSheetHtml(noSalesEvent(), CATALOG, [], { generatedAt: NOW });
    const styles = String(html.match(/<style>([\s\S]*?)<\/style>/)?.[1] ?? '');
    expect(styles).toContain('color: #000');
    expect(styles).not.toMatch(/color:\s*(red|green|blue|#f00|#0f0|#00f)/);
    const document = parsePrintHtml(html);
    expect([...document.querySelectorAll('p.note')].some((note) => String(note.textContent).includes('We Owe'))).toBe(true);
  });
});

describe('the screen announces what it is doing and can be worked without a mouse (§7.5.6)', () => {
  it('every control names the file it will hand over', async () => {
    await renderReady(scriptedClient({ signals: [] }));
    await waitFor(() => expect(screen.getByTestId('report-csv')).toBeEnabled());
    expect(screen.getByTestId('report-csv')).toHaveAccessibleName(/^Download CSV as .+\.csv$/);
    expect(screen.getByTestId('report-xlsx')).toHaveAccessibleName(/^Download Spreadsheet as .+\.xlsx$/);
    expect(screen.getByTestId('report-print')).toHaveAccessibleName('Print this report');
  });

  it('a dataset that did not check out shuts the controls and says why where the reader is listening', async () => {
    renderReport(failingClient('ListUnitCampaignOrderLines', 'the order lines page went away'));
    const waiting = await screen.findByTestId('report-waiting');
    await waitFor(() => expect(within(waiting).getByText(/order lines page went away/)).toBeInTheDocument());
    const status = screen.getByTestId('report-status');
    expect(within(status).getByTestId('report-waiting').textContent).toContain('order lines page went away');
    for (const kind of ['csv', 'xlsx', 'print']) expect(screen.getByTestId(`report-${kind}`)).toBeDisabled();
    expect(screen.getByTestId('report-retry')).toBeEnabled();
    expect(waiting).toBeInTheDocument();
  });

  it('one live region carries the walk, the write, and the answer', async () => {
    renderReport(scriptedClient({ signals: [] }));
    const status = await screen.findByTestId('report-status');
    expect(status).toHaveAttribute('role', 'status');
    expect(status).toHaveAttribute('aria-live', 'polite');
    expect(status).toHaveAttribute('aria-atomic', 'true');
    expect(status).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByTestId('report-waiting')).toHaveAttribute('role', 'none');

    await waitFor(() => expect(status).toHaveAttribute('aria-busy', 'false'));
    expect(within(status).getByTestId('report-ready')).toHaveTextContent('Data checked. Choose a format.');

    await userEvent.click(screen.getByTestId('report-csv'));
    await waitFor(() => expect(within(status).getByTestId('report-written')).toBeInTheDocument());
    const csvSentence = String(within(status).getByTestId('report-written').textContent);
    expect(csvSentence, 'the announced sentence names the file the browser was handed').toMatch(/^inventory-.+\.csv ready\.$/);

    // The workbook is the writer with an await inside it, which is the only moment a
    // screen has a "writing" state to announce.
    fireEvent.click(screen.getByTestId('report-xlsx'));
    expect(within(status).getByTestId('report-writing')).toHaveTextContent('Writing Spreadsheet…');
    await waitFor(() => expect(within(status).getByTestId('report-written')).toHaveTextContent(/ready\.$/));
    expect(String(within(status).getByTestId('report-written').textContent)).toContain('.xlsx ready.');
  });

  it('the keyboard reaches every control, and Enter starts the download', async () => {
    await renderReady(scriptedClient({ signals: [] }));
    await waitFor(() => expect(screen.getByTestId('report-csv')).toBeEnabled());

    const visited = new Set<Element>();
    (document.body as HTMLElement).focus();
    for (let step = 0; step < 40; step += 1) {
      await userEvent.tab();
      const active = document.activeElement;
      if (active === null || active === document.body) break;
      visited.add(active);
    }
    for (const kind of ['report-csv', 'report-xlsx', 'report-print']) {
      expect(visited.has(screen.getByTestId(kind)), `${kind} is in the tab ring`).toBe(true);
    }

    screen.getByTestId('report-csv').focus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(capturedFiles).toHaveLength(1));
    expect(capturedFiles[0].fileName.endsWith('.csv')).toBe(true);
  });

  it('a walk that is still fetching can be stopped from the keyboard', async () => {
    const signals: AbortSignal[] = [];
    const client = scriptedClient({ signals, delayMs: 400 });
    renderReport(client);
    const stop = await screen.findByTestId('report-cancel-load');
    stop.focus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(screen.getByTestId('report-waiting')).toHaveTextContent('The report was cancelled.'));
    expect(screen.queryByTestId('inventory-table')).toBeNull();
    expect(signals.some((signal) => signal.aborted)).toBe(true);
  });

  it('a table on the screen is named, header-scoped, and scrollable by keyboard', async () => {
    await renderReady(scriptedClient({ signals: [] }));
    for (const testId of ['inventory', 'custody']) {
      const container = screen.getByTestId(`${testId}-table`);
      expect(within(container).getByTestId(`${testId}-caption`)).toBeInTheDocument();
      const heads = container.querySelectorAll('thead th');
      expect(heads.length).toBeGreaterThan(0);
      expect([...heads].every((th) => th.getAttribute('scope') === 'col')).toBe(true);
      expect(container.querySelector('tfoot')).not.toBeNull();
      expect(container.getAttribute('tabindex'), 'a wide report at phone width is read by scrolling it').toBe('0');
      // The tab stop names the table it moves: a screen reader landing on an unnamed
      // container in a stack of tables cannot tell which one a scroll key presses.
      expect(container.getAttribute('role'), 'the scroll container is a landmark the reader can stop on').toBe('region');
      const caption = within(container).getByTestId(`${testId}-caption`).textContent;
      expect(container, 'the scroll container carries the name of the table it scrolls').toHaveAccessibleName(caption ?? '');
    }
  });

  it('a dataset the validator refused speaks as loudly as a read that failed', () => {
    // Both leave nothing to download and need the reader to act, so both interrupt; only
    // progress and the reader's own Stop stay inside the polite region.
    render(
      <ReportControls
        load={{ phase: 'incomplete', message: 'Two rows carried the same order id.' }}
        offered={['csv', 'xlsx', 'print', 'ics']}
        onRetry={() => undefined}
      />,
    );
    const waiting = screen.getByTestId('report-waiting');
    expect(within(waiting).getByText(/same order id/)).toBeInTheDocument();
    expect(waiting).toHaveAttribute('role', 'alert');
    for (const kind of ['csv', 'xlsx', 'print', 'ics']) expect(screen.getByTestId(`report-${kind}`)).toBeDisabled();
    expect(screen.getByTestId('report-retry')).toBeEnabled();
  });

  it('a write that failed is announced by the live region, not twice by a nested one', async () => {
    const boom: ReportArtifactSource = {
      report: () => {
        throw new Error('the balance rows went away');
      },
    };
    const view = render(<ReportControls load={{ phase: 'ready' }} header={assembled.header} source={boom} offered={['csv']} />);
    await userEvent.click(screen.getByTestId('report-csv'));
    const failure = await screen.findByTestId('report-error');
    expect(within(failure).getByText(/balance rows went away/)).toBeInTheDocument();
    expect(failure).toHaveAttribute('role', 'none');
    expect(screen.getByTestId('report-status')).toHaveAttribute('aria-live', 'polite');
    view.unmount();
  });

  it('a stopped walk is announced assertively, and the same walk is offered again', async () => {
    renderReport(failingClient('GetInventoryPositions', 'the page went away'));
    const waiting = await screen.findByTestId('report-waiting');
    await waitFor(() => expect(within(waiting).getByText(/page went away/)).toBeInTheDocument());
    expect(waiting).toHaveAttribute('role', 'alert');
    expect(screen.getByTestId('report-retry')).toBeEnabled();
  });
});

describe('the controls are built for a phone held in one hand (§7.5.6)', () => {
  it('one column at phone width, and the same controls again at desktop width', async () => {
    await renderReady(scriptedClient({ signals: [] }));
    const buttons = screen.getByTestId('report-control-buttons');
    const css = cssFor(buttons);
    expect(css).toContain('grid-template-columns:1fr');
    expect(emittedCss()).toMatch(/@media \(min-width:600px\)\{[^}]*repeat\(auto-fit/);
  });

  it('every control is a finger-sized target', async () => {
    await renderReady(scriptedClient({ signals: [] }));
    for (const kind of ['csv', 'xlsx', 'print']) {
      const button = screen.getByTestId(`report-${kind}`);
      expect(cssFor(button), `${kind} carries a 44px target`).toContain('min-height:44px');
    }
  });

  it('the table scrolls rather than clipping at phone width', async () => {
    await renderReady(scriptedClient({ signals: [] }));
    const container = screen.getByTestId('inventory-table');
    expect(emittedCss()).toMatch(/MuiTableContainer-root\{[^}]*overflow-x:auto/);
    expect(container.getAttribute('tabindex')).toBe('0');
  });

  it('no reporting screen hides a control at any width', async () => {
    const files = ['src/components/ReportControls.tsx', 'src/components/ReportTable.tsx', 'src/components/ReportScreenView.tsx', 'src/pages/InventoryReportPage.tsx', 'src/pages/WeOweReportPage.tsx', 'src/pages/ShowSellReportPage.tsx', 'src/pages/SellerReportPage.tsx', 'src/pages/ScoutReportPage.tsx'];
    for (const file of files) {
      const source = await readFile(`${process.cwd()}/${file}`, 'utf8');
      expect(source, `${file} hides a control responsively`).not.toMatch(/display:\s*\{/);
      expect(source, `${file} hides a control responsively`).not.toMatch(/<(Button|Box|Stack)[^>]*\shidden(\s|>)/);
      expect(source, `${file} branches on a media query`).not.toContain('useMediaQuery');
    }
  });
});

describe('the session leaves nothing behind (§7.5.6)', () => {
  it('every object URL the session made is revoked, and no anchor or frame survives it', async () => {
    await renderReady(scriptedClient({ signals: [] }));
    await waitFor(() => expect(screen.getByTestId('report-csv')).toBeEnabled());
    await userEvent.click(screen.getByTestId('report-csv'));
    await waitFor(() => expect(capturedFiles).toHaveLength(1));
    await userEvent.click(screen.getByTestId('report-xlsx'));
    await waitFor(() => expect(capturedFiles).toHaveLength(2));
    await userEvent.click(screen.getByTestId('report-print'));
    await waitFor(() => expect(screen.getByTestId('report-written')).toBeInTheDocument());

    expect(capturedFiles.map((file) => file.fileName.split('.').pop())).toEqual(['csv', 'xlsx']);
    expect(createdUrls).toHaveLength(2);
    expect(revokedUrls).toEqual(createdUrls);
    expect(document.querySelectorAll('a[download]')).toHaveLength(0);
    expect(document.querySelectorAll('iframe')).toHaveLength(0);
  });

  it('leaving the screen mid-walk aborts the walk', async () => {
    const signals: AbortSignal[] = [];
    const view = renderReport(scriptedClient({ signals, delayMs: 400 }));
    await waitFor(() => expect(signals.length).toBeGreaterThan(0));
    view.unmount();
    await waitFor(() => expect(signals.every((signal) => signal.aborted)).toBe(true));
  });

  it('leaving the screen while a workbook is being built means the file never arrives', async () => {
    const source: ReportArtifactSource = { report: () => assembled };
    const view = render(<ReportControls load={{ phase: 'ready' }} header={assembled.header} source={source} offered={['xlsx']} />);
    fireEvent.click(screen.getByTestId('report-xlsx'));
    expect(screen.getByTestId('report-writing')).toBeInTheDocument();
    view.unmount();
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(capturedFiles, 'a file the reader navigated away from does not turn up afterwards').toHaveLength(0);
  });

  it('a new report stops the file the previous one was writing, and its answer never speaks', async () => {
    const source: ReportArtifactSource = { report: () => assembled };
    const view = render(<ReportControls load={{ phase: 'ready' }} header={assembled.header} source={source} offered={['xlsx']} />);
    fireEvent.click(screen.getByTestId('report-xlsx'));
    view.rerender(<ReportControls load={{ phase: 'ready' }} header={{ ...assembled.header, generatedAt: new Date(NOW.getTime() + 60000).toISOString() }} source={source} offered={['xlsx']} />);
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(capturedFiles).toHaveLength(0);
    expect(screen.getByTestId('report-ready')).toHaveTextContent('Data checked. Choose a format.');
  });

  it('a report session leaves no scenario data in the shared store, and the other lane’s row is untouched', async () => {
    const client = scriptedClient({ signals: [] });
    const canary = { canaryLane: { __typename: 'LaneCanary', id: 'LANE#other-lane', label: 'another lane owns this row' } };
    client.cache.writeQuery({ query: CANARY_QUERY, data: canary });

    // The whole session: gate and context reads, the walked connections, all three
    // writers, and the QR read a print of a payment sheet would make — on one store.
    const view = renderReport(client);
    await screen.findByTestId('inventory-table');
    await waitFor(() => expect(screen.getByTestId('report-csv')).toBeEnabled());
    await userEvent.click(screen.getByTestId('report-csv'));
    await waitFor(() => expect(capturedFiles).toHaveLength(1));
    await userEvent.click(screen.getByTestId('report-xlsx'));
    await waitFor(() => expect(capturedFiles).toHaveLength(2));
    await userEvent.click(screen.getByTestId('report-print'));
    await waitFor(() => expect(screen.getByTestId('report-written')).toBeInTheDocument());
    const qr = await apolloQrDownloadReader(client as never)(FIXTURE_SCOPE.unitId, 'PM#qr');
    expect(qr?.downloadUrl).toBe('https://example.invalid/qr.png');

    // The gate's own read is the one report read that runs through the cache — it has to,
    // so it can speak a campaign or a refusal another component already loaded. It is
    // removed when the report closes rather than never written.
    const open = client.cache.extract() as Record<string, Record<string, unknown>>;
    expect(Object.keys(open.ROOT_QUERY ?? {}).some((field) => field.startsWith('unitCampaign(')), 'the gate read wrote the campaign').toBe(true);
    view.unmount();
    // The eviction waits for a real unmount — StrictMode's simulated one must not cost the
    // gate its answer — so it lands a tick after the route goes away.
    await new Promise((resolve) => setTimeout(resolve, 50));

    // Nothing the report read is left in the store: its root fields are only the canary's.
    const store = client.cache.extract() as Record<string, Record<string, unknown>>;
    const rootFields = Object.keys(store.ROOT_QUERY ?? {}).filter((field) => !field.startsWith('__'));
    expect(rootFields, 'the store holds no report read at all').toEqual(['canaryLane']);

    // And no piece of the scenario — campaign, Unit, roster/Scout, catalog/product, the
    // walked rows, the join code, or the QR link — appears anywhere in it.
    const snapshot = JSON.stringify(store);
    for (const marker of [
      CAMPAIGN_ID,
      UNIT_ID,
      'PROFILE-scout-756',
      'PROD#cheese',
      'CATALOG#popcorn-2026',
      'ORD#756',
      'OWE#756',
      'SSE#library-756',
      'JOIN1234CODE5678',
      'Scout Of This Report',
      'Rosa Buyer Fixture',
      'example.invalid',
    ]) {
      expect(snapshot, `${marker} stayed out of the shared store`).not.toContain(marker);
    }

    // The unrelated lane's row survives, byte for byte.
    expect(client.readQuery({ query: CANARY_QUERY })).toEqual(canary);
    expect(snapshot).toContain('another lane owns this row');
  });

  it('every read a report screen owns is cache-free at its call site', async () => {
    const files = [
      'src/pages/InventoryReportPage.tsx',
      'src/pages/WeOweReportPage.tsx',
      'src/pages/ShowSellReportPage.tsx',
      'src/pages/SellerReportPage.tsx',
      'src/pages/ScoutReportPage.tsx',
      'src/lib/reportLoader.ts',
      'src/lib/reportScreen.ts',
      'src/lib/scoutScopes.ts',
      'src/lib/printQr.ts',
    ];
    for (const file of files) {
      const source = await readFile(`${process.cwd()}/${file}`, 'utf8');
      for (const [label, block] of callSites(source)) {
        expect(block, `${file}: ${label} leaves its answer in the shared store`).toContain("fetchPolicy: 'no-cache'");
      }
      for (const [label, block] of callSites(source, ['useCompleteConnection<', 'useCompleteConnection('])) {
        expect(block, `${file}: ${label} continues into the shared store`).toContain("fetchPolicy: 'no-cache'");
      }
    }
  });

  it('the pre-signed QR link leaves no address behind in the store', async () => {
    const client = scriptedClient({ signals: [] });
    const canary = { canaryLane: { __typename: 'LaneCanary', id: 'LANE#other-lane', label: 'another lane owns this row' } };
    client.cache.writeQuery({ query: CANARY_QUERY, data: canary });
    const answer = await apolloQrDownloadReader(client as never)(FIXTURE_SCOPE.unitId, 'PM#qr');
    expect(answer?.downloadUrl).toBe('https://example.invalid/qr.png');
    const snapshot = JSON.stringify(client.cache.extract());
    expect(snapshot, 'a short-lived object address is not kept after the read that needed it').not.toContain('example.invalid');
    expect(client.readQuery({ query: CANARY_QUERY })).toEqual(canary);
  });

  it('the unrelated lane’s canary comes back byte for byte', async () => {
    const client = scriptedClient({ signals: [] });
    const canary = { canaryLane: { __typename: 'LaneCanary', id: 'LANE#other-lane', label: 'another lane owns this row' } };
    client.cache.writeQuery({ query: CANARY_QUERY, data: canary });
    const view = renderReport(client);
    await screen.findByTestId('inventory-table');
    view.unmount();
    expect(client.readQuery({ query: CANARY_QUERY })).toEqual(canary);
  });
});

/** Every call site of `patterns`, paired with the source up to the next one of its kind. */
function callSites(source: string, patterns: readonly string[] = ['useQuery<', 'client.query<', 'client.query(']): [string, string][] {
  const sites: { index: number; label: string }[] = [];
  for (const pattern of patterns) {
    for (let index = source.indexOf(pattern); index >= 0; index = source.indexOf(pattern, index + 1)) {
      sites.push({ index, label: pattern });
    }
  }
  sites.sort((left, right) => left.index - right.index);
  return sites.map((site, position) => {
    const next = sites[position + 1]?.index ?? site.index + 600;
    return [site.label, source.slice(site.index, Math.max(next, site.index + 40))];
  });
}

// ---------------------------------------------------------------------------
// The cache canary of another lane, used by the two cleanup checks above.
// ---------------------------------------------------------------------------

const CANARY_QUERY = gql`
  query UnrelatedLaneCanary {
    canaryLane {
      __typename
      id
      label
    }
  }
`;
