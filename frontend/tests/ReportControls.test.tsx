
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { ReportControls, type ReportLoadState } from '../src/components/ReportControls';
import { assembleReport, type ReportColumn, type ReportEnvelope, type ReportHeader } from '../src/lib/reportModel';
import { csvFileName } from '../src/lib/reportCsv';
import { xlsxFileName } from '../src/lib/reportXlsx';
import type { ReportArtifactSource } from '../src/lib/reportArtifacts';
import { calendarFileName } from '../src/lib/reportIcs';
import type { GqlCalendarInviteData } from '../src/types/graphql-generated';

// jsdom lacks print support.
const printDocument = vi.fn((_html: string) => Promise.resolve());
vi.mock('../src/lib/printDocuments', () => ({
  printDocument: (html: string) => printDocument(html).then(() => undefined),
  PrintDocumentError: class PrintDocumentError extends Error {},
}));

const workbook = vi.hoisted(() => {
  const holder: { gate: Promise<void>; release: () => void } = { gate: Promise.resolve(), release: () => undefined };
  return holder;
});
vi.mock('../src/lib/reportXlsx', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/reportXlsx')>();
  return {
    ...actual,
    buildWorkbookBytes: async () => {
      await workbook.gate;
      return actual.buildWorkbookBytes({
        header: { report: 'unit-seller', scope: {}, filters: [], generatedAt: '2026-12-16T04:00:00.000Z', sourceVersions: {} },
        table: { columns: [], rows: [], totals: [] },
      });
    },
  };
});

const COLUMNS: readonly ReportColumn[] = [{ key: 'seller', label: 'Seller', kind: 'id' }];

const HEADER: ReportHeader = {
  report: 'unit-seller',
  scope: { unitId: 'unit-7', unitCampaignId: 'uc-7' },
  filters: ['approved only'],
  generatedAt: '2026-12-16T04:00:00.000Z',
  sourceVersions: { 'balance:uc-7:p-1': 3 },
};

const INVITE: GqlCalendarInviteData = {
  __typename: 'CalendarInviteData',
  unitId: 'UNIT#pack-3149',
  unitDisplayName: 'Pack 3149',
  unitCampaignId: 'UNITCAMP#fall',
  unitCampaignName: 'Fall Popcorn 2026',
  showAndSellId: 'SSE#library',
  slotId: 'SLOT#first',
  profileId: 'PROFILE#avery',
  slotLabel: 'First Sales',
  locationName: 'Library on Main',
  address: null,
  timezone: 'America/Denver',
  slotStartAt: '2026-03-28T15:00:00.000Z',
  slotEndAt: '2026-03-28T16:30:00.000Z',
};

function reportEnvelope(): ReportEnvelope {
  return assembleReport(HEADER, { columns: COLUMNS, rows: [{ seller: 'Ada' }], totals: [] });
}

const source = {
  report: reportEnvelope,
  printHtml: () => '<!doctype html><html><head><title>Sales sheet</title></head><body><p>Sales</p></body></html>',
  calendarEvents: () => [INVITE],
};

const READY: ReportLoadState = { phase: 'ready' };

interface Downloaded {
  fileName: string;
  href: string;
}

let downloads: Downloaded[] = [];
let createdUrls: string[] = [];
let revokedUrls: string[] = [];
let fetchSpy: ReturnType<typeof vi.fn>;

beforeEach(() => {
  let release: () => void = () => undefined;
  workbook.gate = new Promise<void>((resolve) => {
    release = () => resolve();
  });
  workbook.release = release;
  downloads = [];
  createdUrls = [];
  revokedUrls = [];
  printDocument.mockClear();

  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push({ fileName: this.download, href: this.href });
  });
  let next = 0;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
    next += 1;
    const url = `blob:kernelworx-${String(next)}`;
    createdUrls.push(url);
    return url;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url: string) => {
    revokedUrls.push(url);
  });

  fetchSpy = vi.fn(() => Promise.reject(new Error('offline')));
  Object.defineProperty(window, 'fetch', { configurable: true, writable: true, value: fetchSpy });
});

afterEach(() => {
  vi.restoreAllMocks();
});

function renderControls(
  load: ReportLoadState,
  options: { header?: ReportHeader; source?: ReportArtifactSource; onRetry?: () => void; onCancel?: () => void } = {},
) {
  render(
    <MockedProvider>
      <ReportControls load={load} header={options.header ?? HEADER} source={options.source ?? source} {...options} />
    </MockedProvider>,
  );
}

function artifactButtons(): HTMLElement[] {
  return ['csv', 'xlsx', 'print', 'ics'].map((kind) => screen.getByTestId(`report-${kind}`));
}

function responsiveMedia(width: number) {
  return (query: string) => {
    const max = /max-width:\s*(\d+)px/.exec(query);
    const min = /min-width:\s*(\d+)px/.exec(query);
    const matches = (max === null || width <= Number(max[1])) && (min === null || width >= Number(min[1]));
    return {
      matches,
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => true,
    };
  };
}

async function atViewport<T>(width: number, run: () => Promise<T>): Promise<T> {
  const kept = ['innerWidth', 'outerWidth', 'matchMedia'].map((key) => [key, Object.getOwnPropertyDescriptor(window, key)] as const);
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
  Object.defineProperty(window, 'outerWidth', { configurable: true, value: width });
  Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: responsiveMedia(width) });
  try {
    return await run();
  } finally {
    for (const [key, descriptor] of kept) {
      if (descriptor) Object.defineProperty(window, key, descriptor);
    }
  }
}

describe('incomplete data keeps the controls shut (§7.4.3)', () => {
  it('disables every format while the validator has refused the dataset, and says why', async () => {
    renderControls({ phase: 'incomplete', message: 'A page of the Order lines changed while the report was loading.' });

    for (const button of artifactButtons()) {
      expect(button).toBeDisabled();
    }
    expect(await screen.findByTestId('report-waiting')).toHaveTextContent(
      'A page of the Order lines changed while the report was loading.',
    );
  });

  it('disables every format while the walk is still running, before any file could be complete', async () => {
    renderControls({ phase: 'loading', progress: { pages: 2, rows: 100, nextCursor: 'c-3' } });

    for (const button of artifactButtons()) {
      expect(button).toBeDisabled();
    }
    expect(await screen.findByTestId('report-waiting')).toHaveTextContent('Reading page 2 — 100 rows so far.');
  });

  it('offers no calendar control on a screen with nothing selected, and no print with no sheet', () => {
    renderControls(READY, { source: { report: reportEnvelope } });

    expect(screen.getByTestId('report-ics')).toBeDisabled();
    expect(screen.getByTestId('report-print')).toBeDisabled();
    expect(screen.getByTestId('report-csv')).toBeEnabled();
  });
});

describe('progress, cancel, retry, errors (§7.4.3)', () => {
  it('says it is loading when the walk has not reported yet', async () => {
    renderControls({ phase: 'loading' });

    expect(await screen.findByTestId('report-waiting')).toHaveTextContent('Loading the report data…');
  });

  it('shows how far the walk came and stops it when asked', async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    renderControls({ phase: 'loading', progress: { pages: 3, rows: 150, nextCursor: 'c-4' } }, { onCancel });

    await user.click(await screen.findByTestId('report-cancel-load'));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('reads a stopped walk as a warning, not a failure, and says who stopped it', () => {
    const onCancel = vi.fn();
    const onRetry = vi.fn();
    renderControls({ phase: 'cancelled' }, { onCancel, onRetry });

    const alert = screen.getByTestId('report-waiting');
    expect(alert).toHaveClass('MuiAlert-standardWarning');
    expect(alert).toHaveTextContent('The report was cancelled.');
    expect(screen.getByTestId('report-csv')).toBeDisabled();
    expect(within(screen.getByTestId('report-control-actions')).getByTestId('report-retry')).toBeInTheDocument();
  });

  it('names the failure and offers the walk again', async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    renderControls({ phase: 'failed', message: 'Page 4 of the Order lines could not be read.' }, { onRetry });

    expect(await screen.findByTestId('report-waiting')).toHaveTextContent('Page 4 of the Order lines could not be read.');
    await user.click(screen.getByTestId('report-retry'));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it('ignores a second control pressed while a file is being written', async () => {
    const user = userEvent.setup();
    renderControls(READY);

    await user.click(await screen.findByTestId('report-xlsx'));
    await waitFor(() => expect(screen.getByTestId('report-writing')).toBeInTheDocument());
    await user.click(screen.getByTestId('report-csv')).catch(() => undefined);
    workbook.release();

    await waitFor(() => expect(downloads.length).toBe(1), { timeout: 3000 });
    expect(downloads[0].fileName).toBe(xlsxFileName(HEADER));
  });

  it('cancels a workbook that is still building, and no file arrives after', async () => {
    const user = userEvent.setup();
    renderControls(READY);

    await user.click(await screen.findByTestId('report-xlsx'));
    expect(await screen.findByTestId('report-writing')).toHaveTextContent('Writing Spreadsheet…');
    await user.click(screen.getByTestId('report-cancel'));
    workbook.release();

    await waitFor(() => expect(screen.getByTestId('report-error')).toHaveTextContent('The download was cancelled.'));
    await new Promise((resolve) => setTimeout(resolve, 50));
    for (const file of downloads) {
      expect(file.fileName.endsWith('.xlsx')).toBe(false);
    }
  });

  it('says what a failed download was, in the writer’s words, and how to get out', async () => {
    const user = userEvent.setup();
    renderControls(READY, { source: { ...source, calendarEvents: () => [] } });

    await user.click(await screen.findByTestId('report-ics'));

    await waitFor(() => expect(screen.getByTestId('report-error')).toHaveTextContent('no selected signup'));
    expect(screen.getByTestId('report-error')).toHaveTextContent('Try the same control again.');
  });

  it('shows the narrowing guidance once, with no suffix, on an oversize failure', async () => {
    const user = userEvent.setup();
    const oversized = assembleReport(HEADER, {
      columns: COLUMNS,
      rows: Array.from({ length: 5_001 }, () => ({ seller: 'Ada' })),
      totals: [],
    });
    renderControls(READY, { source: { report: () => oversized } });

    await user.click(await screen.findByTestId('report-csv'));

    const error = await screen.findByTestId('report-error');
    expect(error).toHaveTextContent('Narrow the available filters or reduce the selected scope, then try again.');
    expect(error).not.toHaveTextContent('Narrow the selection, then try again.');
    expect(error).not.toHaveTextContent('Try the same control again.');
  });
});

describe('local names, blob URLs, and native print (§7.4.3)', () => {
  it('names the CSV the report’s own scoped name and hands the browser a blob URL', async () => {
    const user = userEvent.setup();
    renderControls(READY);

    const csv = await screen.findByTestId('report-csv');
    expect(csv).toHaveAttribute('aria-label', `Download CSV as ${csvFileName(HEADER)}`);

    await user.click(csv);

    await waitFor(() => expect(downloads).toHaveLength(1));
    expect(downloads[0].fileName).toBe(csvFileName(HEADER));
    expect(downloads[0].href.startsWith('blob:')).toBe(true);
    expect(await screen.findByTestId('report-written')).toHaveTextContent(`${csvFileName(HEADER)} ready.`);
  });

  it('drops the last download’s sentence when the screen assembles a newer report', async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <MockedProvider>
        <ReportControls load={READY} header={HEADER} source={source} />
      </MockedProvider>,
    );
    await user.click(await screen.findByTestId('report-csv'));
    await waitFor(() => expect(screen.getByTestId('report-written')).toBeInTheDocument());

    rerender(
      <MockedProvider>
        <ReportControls
          load={READY}
          header={{ ...HEADER, generatedAt: '2026-12-17T04:00:00.000Z' }}
          source={source}
        />
      </MockedProvider>,
    );

    await waitFor(() => expect(screen.getByTestId('report-ready')).toHaveTextContent('Data checked. Choose a format.'));
  });

  it('revokes the object URL of every file it handed over', async () => {
    const user = userEvent.setup();
    renderControls(READY);

    await user.click(await screen.findByTestId('report-csv'));
    await waitFor(() => expect(downloads).toHaveLength(1));

    expect(revokedUrls).toEqual(createdUrls);
    expect(createdUrls.length).toBeGreaterThan(0);
  });

  it('names the calendar after the slots it holds', async () => {
    const user = userEvent.setup();
    renderControls(READY);

    await user.click(await screen.findByTestId('report-ics'));

    await waitFor(() => expect(downloads).toHaveLength(1));
    expect(downloads[0].fileName).toBe(calendarFileName([INVITE]));
  });

  it('prints through the browser’s own print flow, with this screen’s sheet', async () => {
    const user = userEvent.setup();
    renderControls(READY);

    await user.click(await screen.findByTestId('report-print'));

    await waitFor(() => expect(printDocument).toHaveBeenCalledTimes(1));
    expect(printDocument.mock.calls[0][0]).toContain('<title>Sales sheet</title>');
    expect(downloads).toHaveLength(0);
    expect(await screen.findByTestId('report-written')).toHaveTextContent('Sent to the browser print dialog.');
  });

  it('makes no request of its own once the data is on the page', async () => {
    const user = userEvent.setup();
    renderControls(READY);

    await user.click(await screen.findByTestId('report-csv'));
    await user.click(await screen.findByTestId('report-ics'));
    await waitFor(() => expect(downloads).toHaveLength(2));

    expect(fetchSpy).not.toHaveBeenCalled();
    for (const file of downloads) {
      expect(file.href.startsWith('blob:')).toBe(true);
    }
  });
});

describe('keyboard at phone width (§7.4.3)', () => {
  async function focusByTab(element: HTMLElement, user: ReturnType<typeof userEvent.setup>): Promise<void> {
    for (let step = 0; step < 15; step += 1) {
      if (document.activeElement === element) return;
      await user.tab();
    }
    throw new Error(`Tab never reached ${element.getAttribute('data-testid') ?? ''}`);
  }

  it('reaches and runs all four controls with Tab and Enter at 390 pixels', async () => {
    const user = userEvent.setup();
    await atViewport(390, async () => {
      renderControls(READY);

      const buttons = artifactButtons();
      for (const button of buttons) {
        await waitFor(() => expect(button).toBeEnabled(), { timeout: 3000 });
        await focusByTab(button, user);
        await user.keyboard('{Enter}');
        workbook.release();
        if (button.getAttribute('data-testid') === 'report-print') {
          await waitFor(() => expect(printDocument).toHaveBeenCalledTimes(1), { timeout: 3000 });
        } else {
          await waitFor(() => expect(screen.getByTestId('report-written')).toBeInTheDocument(), { timeout: 3000 });
        }
      }

      const names = downloads.map((file) => file.fileName);
      expect(names).toHaveLength(3);
      expect(names.some((name) => name.endsWith('.csv'))).toBe(true);
      expect(names.some((name) => name.endsWith('.xlsx'))).toBe(true);
      expect(names.some((name) => name.endsWith('.ics'))).toBe(true);
      expect(within(screen.getByTestId('report-status')).getByTestId('report-written')).toBeInTheDocument();
    });
  });
});
