/**
 * Stage 7 dataset refusal: an invalid dataset never reaches an artifact writer
 * (delivery checklist §7.5.2).
 *
 * §7.5.2 asks for the proof, not the promise: pagination failure, cancellation,
 * incomplete data, a version that moved, and a walk that stopped short of the end
 * each have to end with no file, no workbook, no print sheet, no calendar. So this
 * suite drives the real composition — `useReportScreen` walking real connections
 * through `walkReportReads`, validating with `validateReportDataset`, assembling
 * with the real assembler, handing `ReportControls` a source — and counts every
 * call into the writers. Each case asserts the count stayed at zero, including
 * after the reader forces a click onto the disabled controls.
 *
 * The last case is what makes the zeroes mean something: with the same harness,
 * the same spies and a dataset that did validate, the writers do get called. A
 * suite whose spies never bite would report silence forever and call it safe.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { gql } from '@apollo/client';
import type { ApolloClient } from '@apollo/client';
import { ReportControls } from '../src/components/ReportControls';
import { useReportScreen } from '../src/hooks/useReportScreen';
import { assembleInventoryReport, type InventoryReportResult } from '../src/lib/inventoryReport';
import { reportPrintHtml } from '../src/lib/reportPrint';
import { reportRead, type ReportRead, type ReportWalkResult } from '../src/lib/reportScreen';
import { custodyBalanceSource, inventoryBalanceSource } from '../src/lib/reportValidation';
import type { ReportArtifactSource } from '../src/lib/reportArtifacts';
import { invite } from './reportFixtures/datasets';

// Every writer seam, wrapped so a call is counted and then happens for real. A
// writer that is invoked anyway lands in `writerCalls`, and the artifact still
// goes out, so a passing suite cannot be a suite whose spy swallowed the call.
const writerCalls = vi.hoisted(() => ({ csv: 0, xlsx: 0, ics: 0, print: 0, download: 0 }));

vi.mock('../src/lib/reportCsv', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/reportCsv')>();
  return {
    ...actual,
    buildCsv: (subject: Parameters<typeof actual.buildCsv>[0]) => {
      writerCalls.csv += 1;
      return actual.buildCsv(subject);
    },
    downloadCsv: (subject: Parameters<typeof actual.downloadCsv>[0], fileName?: string) => {
      writerCalls.csv += 1;
      return actual.downloadCsv(subject, fileName);
    },
  };
});

vi.mock('../src/lib/reportXlsx', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/reportXlsx')>();
  return {
    ...actual,
    buildWorkbookBytes: async (subject: Parameters<typeof actual.buildWorkbookBytes>[0]) => {
      writerCalls.xlsx += 1;
      return actual.buildWorkbookBytes(subject);
    },
  };
});

vi.mock('../src/lib/reportIcs', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/reportIcs')>();
  return {
    ...actual,
    buildCalendar: (events: Parameters<typeof actual.buildCalendar>[0]) => {
      writerCalls.ics += 1;
      return actual.buildCalendar(events);
    },
  };
});

vi.mock('../src/lib/printDocuments', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/printDocuments')>();
  return {
    ...actual,
    printDocument: async (html: string) => {
      writerCalls.print += 1;
      return actual.printDocument(html);
    },
  };
});

vi.mock('../src/lib/reportExport', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/reportExport')>();
  return {
    ...actual,
    downloadBlob: (blob: Blob, fileName: string) => {
      writerCalls.download += 1;
      return actual.downloadBlob(blob, fileName);
    },
  };
});

beforeEach(() => {
  for (const key of Object.keys(writerCalls)) writerCalls[key as keyof typeof writerCalls] = 0;
  // The download path needs an anchor click that does nothing but exist.
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:kernelworx-stage7-refusal');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
});

// ---------------------------------------------------------------------------
// The dataset shape and the scripted client.
// ---------------------------------------------------------------------------

const UNIT_CAMPAIGN = 'UNITCAMP#fall-2026-fixture';
const PRODUCT = 'PRODUCT#quart-fixture';

const CONNECTION = gql`
  query Stage7Refusal($page: PageInput) {
    conn {
      items {
        unitCampaignId
        productId
        profileId
        kernelPhysicalQty
        councilOnOrderQty
        withScoutQty
        version
      }
      pageInfo {
        endCursor
        hasNextPage
      }
    }
  }
`;

/** A row of the scripted connection. */
interface Row {
  /** The row's own identity within a page, so a rejoin can be told from a repeat. */
  rowKey?: string;
  unitCampaignId: string;
  productId: string;
  /** Every scripted row names a profile; a balance row names no one with an empty string. */
  profileId: string;
  kernelPhysicalQty?: number;
  councilOnOrderQty?: number;
  withScoutQty?: number;
  version: number;
}

/** One scripted answer: a page of rows, or a read that is down. */
type Answer = { rows: readonly Row[]; cursor?: string | null } | { error: string } | 'pending';

/**
 * A client the test answers, page by page, in walk order.
 *
 * `pending` holds a request open, which is the only way to place a cancellation at
 * an exact point in a walk rather than hoping a mocked response is slow enough.
 */
class ScriptedClient {
  private index = 0;

  private readonly answers: readonly Answer[];

  readonly open: { resolve: (value: unknown) => void; reject: (error: Error) => void }[] = [];

  constructor(answers: readonly Answer[]) {
    this.answers = answers;
  }

  query(): Promise<unknown> {
    const answer = this.answers[this.index];
    this.index += 1;
    if (answer === undefined) return Promise.reject(new Error('the scripted client ran out of answers'));
    if (answer === 'pending') {
      return new Promise((resolve, reject) => {
        this.open.push({ resolve, reject });
      });
    }
    if ('error' in answer) return Promise.reject(new Error(answer.error));
    const cursor = answer.cursor === undefined ? null : answer.cursor;
    return Promise.resolve({
      data: { conn: { items: answer.rows, pageInfo: { endCursor: cursor, hasNextPage: cursor !== null } } },
    });
  }

  /** Reject every held request, which is what an aborted fetch looks like. */
  rejectOpen(): void {
    const held = this.open.splice(0, this.open.length);
    for (const request of held) request.reject(new Error('The operation was aborted'));
  }

  /** Settle the oldest held request with an empty final page. */
  settleLast(rows: readonly Row[] = []): void {
    const held = this.open.shift();
    if (held === undefined) throw new Error('no request is held open');
    held.resolve({ data: { conn: { items: rows, pageInfo: { endCursor: null, hasNextPage: false } } } });
  }
}

const balanceRow = (version: number, overrides: Partial<Row> = {}): Row => ({
  rowKey: `balance-${String(version)}`,
  profileId: '',
  unitCampaignId: UNIT_CAMPAIGN,
  productId: PRODUCT,
  kernelPhysicalQty: 30,
  councilOnOrderQty: 4,
  version,
  ...overrides,
});

const custodyRow = (version: number, overrides: Partial<Row> = {}): Row => ({
  rowKey: `custody-${String(version)}`,
  unitCampaignId: UNIT_CAMPAIGN,
  productId: PRODUCT,
  profileId: 'PROFILE#scout-a-fixture',
  withScoutQty: 6,
  version,
  ...overrides,
});

const BALANCE_READ = reportRead<Row>({
  label: 'Stock balances',
  query: CONNECTION,
  field: 'conn',
  identity: (row) => `line:${String(row.rowKey)}`,
  versions: inventoryBalanceSource,
});

/**
 * A second read of one balance record.
 *
 * Real reports read the same record through more than one connection (an
 * allocation row and the event's own allocation read both name the allocation
 * source), and `mergeVersionPictures` is what refuses the pair answering at two
 * versions. This is that pair.
 */
const BALANCE_MIRROR_READ = reportRead<Row>({
  label: 'Stock balances, read again',
  query: CONNECTION,
  field: 'conn',
  identity: (row) => `mirror:${String(row.rowKey)}`,
  versions: inventoryBalanceSource,
});

const CUSTODY_READ = reportRead<Row>({
  label: 'Scout custody',
  query: CONNECTION,
  field: 'conn',
  identity: (row) => `custody:${row.unitCampaignId}:${row.productId}:${String(row.profileId)}`,
  versions: custodyBalanceSource,
});

/** The two reads this report walks, in the order the walk takes them. */
const READS: readonly ReportRead[] = [BALANCE_READ, CUSTODY_READ];

/** The screen's assembler, run over whatever the walk returned. */
function assembleWalk(walk: ReportWalkResult, generatedAt: string): InventoryReportResult {
  const balances = (walk.reads[0]?.rows ?? []) as Row[];
  const custody = (walk.reads[1]?.rows ?? []) as Row[];
  return assembleInventoryReport(
    {
      unitCampaignId: UNIT_CAMPAIGN,
      balances: balances.map((row) => ({
        unitCampaignId: row.unitCampaignId,
        productId: row.productId,
        kernelPhysicalQty: row.kernelPhysicalQty ?? 0,
        councilOnOrderQty: row.councilOnOrderQty ?? 0,
      })),
      custody: custody.map((row) => ({
        unitCampaignId: row.unitCampaignId,
        productId: row.productId,
        profileId: String(row.profileId),
        withScoutQty: row.withScoutQty ?? 0,
      })),
      allocations: [],
      obligations: [],
      orderLines: [],
    },
    { filters: [], generatedAt, sourceVersions: walk.versions },
  );
}

/** What a ready screen can write: every format this harness is able to produce. */
function sourceOf(report: InventoryReportResult): ReportArtifactSource {
  const events = [invite('slot-refusal-fixture', '2026-06-01T13:00:00.000Z', '2026-06-01T14:00:00.000Z')];
  return {
    report: () => report,
    printHtml: () => reportPrintHtml('Refusal harness', report, [{ caption: 'Inventory', table: report.table }]),
    calendarEvents: () => events,
  };
}

/** The composition every report screen uses, with nothing left out but the page chrome. */
const Harness: React.FC<{ client: ApolloClient; walkKey?: string; reads?: readonly ReportRead[] }> = ({
  client,
  walkKey = 'fixture',
  reads = READS,
}) => {
  const state = useReportScreen<InventoryReportResult>({
    client,
    scope: { unitCampaignId: UNIT_CAMPAIGN },
    reads,
    walkKey,
    assemble: assembleWalk,
  });
  const report = state.state.report;
  return (
    <ReportControls
      load={state.state}
      header={report?.header}
      source={report === undefined ? undefined : sourceOf(report)}
      onRetry={state.reload}
      onCancel={state.cancel}
    />
  );
};

/** The four format controls, in display order. */
function controls(): HTMLElement[] {
  return ['csv', 'xlsx', 'print', 'ics'].map((kind) => screen.getByTestId(`report-${kind}`));
}

/** Every format control is shut, and a forced click on each still writes nothing. */
async function expectShutAndSilent(): Promise<void> {
  for (const button of controls()) {
    expect(button, `${String(button.getAttribute('data-testid'))} is disabled`).toBeDisabled();
    fireEvent.click(button);
  }
  await waitFor(() => undefined);
  expect(writerCalls, 'no artifact writer was invoked').toEqual({ csv: 0, xlsx: 0, ics: 0, print: 0, download: 0 });
}

/**
 * Waits until the walk settled, then returns the sentence the screen is showing.
 *
 * Every case below is about a state that is only reached after the loader gave up,
 * so the wait is part of the claim: the transient progress lines are not an answer.
 */
async function phaseShown(): Promise<string> {
  await waitFor(() => {
    const text = screen.getByTestId('report-status').textContent ?? '';
    if (text === '' || /^Reading page|^Loading the report/.test(text)) throw new Error('the walk has not settled');
  });
  return screen.getByTestId('report-status').textContent ?? '';
}

// ---------------------------------------------------------------------------

describe('a page that failed never writes (§7.5.2)', () => {
  it('a read that is down stops the walk and leaves the controls shut', async () => {
    // The loader spends its three attempts on a page, then gives up: the answers
    // below are those attempts, not three separate reads.
    const client = new ScriptedClient([{ rows: [balanceRow(3)] }, { error: 'the read is down' }, { error: 'the read is down' }, { error: 'the read is down' }]);
    render(<Harness client={client as unknown as ApolloClient} />);
    const shown = await phaseShown();
    expect(shown, 'the screen says which page failed').toContain('the read is down');
    await expectShutAndSilent();
    expect(screen.queryByTestId('inventory-table'), 'no table of a prefix').toBeNull();
  });

  it('the retry offers the same walk, and a second failure is still silent', async () => {
    const client = new ScriptedClient([
      { rows: [balanceRow(3)] },
      { error: 'the read is down' },
      { error: 'the read is down' },
      { error: 'the read is down' },
      { rows: [balanceRow(3)] },
      { error: 'the read is down again' },
      { error: 'the read is down again' },
      { error: 'the read is down again' },
    ]);
    render(<Harness client={client as unknown as ApolloClient} />);
    await phaseShown();
    fireEvent.click(await screen.findByTestId('report-retry'));
    const shown = await phaseShown();
    expect(shown).toContain('the read is down again');
    await expectShutAndSilent();
  });
});

describe('a walk that stopped short of the end never writes (§7.5.2)', () => {
  it('a page that promises more rows and names no cursor is a failure, not a dataset', async () => {
    render(<Harness client={truncatingClient([balanceRow(3)])} />);
    const shown = await phaseShown();
    expect(shown, 'the screen refuses rather than reporting a prefix').toMatch(/more rows exist/i);
    await expectShutAndSilent();
    expect(screen.queryByTestId('inventory-table'), 'no table over a prefix').toBeNull();
  });

  it('a row answered twice is refused, so a total is never counted twice', async () => {
    render(<Harness client={repeatingClient([balanceRow(3)])} />);
    const shown = await phaseShown();
    expect(shown, 'the walk stopped at the duplicate, not after it').toMatch(/appeared twice/i);
    await expectShutAndSilent();
  });
});

describe('a dataset the validator refuses never writes (§7.5.2)', () => {
  it('a row from another Unit Campaign ends the report as incomplete', async () => {
    const client = new ScriptedClient([
      { rows: [balanceRow(3)] },
      { rows: [custodyRow(2, { unitCampaignId: 'UNITCAMP#other-fixture' })] },
    ]);
    render(<Harness client={client as unknown as ApolloClient} />);
    const shown = await phaseShown();
    expect(shown, 'the refusal names the foreign row as the validator saw it').toContain('belongs to unitCampaignId UNITCAMP#other-fixture');
    await expectShutAndSilent();
    expect(screen.queryByTestId('inventory-table'), 'no table across a scope boundary').toBeNull();
  });

  it('one balance answered at two versions is a race, and a race has no file', async () => {
    const client = new ScriptedClient([
      { rows: [balanceRow(3), balanceRow(4, { rowKey: 'balance-rejoin' })] },
      { rows: [custodyRow(2)] },
    ]);
    render(<Harness client={client as unknown as ApolloClient} />);
    const shown = await phaseShown();
    expect(shown.toLowerCase(), 'the refusal names the version race').toContain('version');
    await expectShutAndSilent();
  });

  it('two reads answering one record at different versions cannot be added together', async () => {
    render(<Harness client={crossRacingClient()} reads={[BALANCE_READ, BALANCE_MIRROR_READ]} />);
    const shown = await phaseShown();
    expect(shown.toLowerCase(), 'the merged picture names the version race').toContain('version');
    await expectShutAndSilent();
  });
});

describe('a cancelled walk never writes (§7.5.2)', () => {
  it('stopping a walk in flight leaves nothing to download', async () => {
    const client = new ScriptedClient(['pending', 'pending']);
    const { container } = render(<Harness client={client as unknown as ApolloClient} />);
    await screen.findByTestId('report-cancel-load');
    fireEvent.click(screen.getByTestId('report-cancel-load'));
    client.rejectOpen();
    const shown = await phaseShown();
    expect(shown.toLowerCase()).toContain('cancel');
    await expectShutAndSilent();
    expect(container.querySelector('table'), 'no table from a partial walk').toBeNull();
  });

  it('leaving the screen mid-walk writes nothing a second later', async () => {
    const client = new ScriptedClient(['pending']);
    const { unmount } = render(<Harness client={client as unknown as ApolloClient} />);
    await waitFor(() => expect(client.open.length).toBe(1));
    unmount();
    client.settleLast([{ ...balanceRow(3), profileId: 'PROFILE#scout-a-fixture' }]);
    await waitFor(() => undefined);
    expect(writerCalls).toEqual({ csv: 0, xlsx: 0, ics: 0, print: 0, download: 0 });
  });
});

describe('a screen that had a report and then lost one never writes (§7.5.2)', () => {
  it('a failed re-walk keeps the old report un-downloadable', async () => {
    const good = new ScriptedClient([{ rows: [balanceRow(3)] }, { rows: [custodyRow(2)] }]);
    const { rerender } = render(<Harness client={good as unknown as ApolloClient} walkKey="first" />);
    await screen.findByTestId('report-ready');
    expect(controls().every((button) => !button.hasAttribute('disabled')), 'the controls opened once the data checked').toBe(true);

    const broken = new ScriptedClient([
      { rows: [balanceRow(3)] },
      { error: 'the read went down mid-season' },
      { error: 'the read went down mid-season' },
      { error: 'the read went down mid-season' },
    ]);
    rerender(<Harness client={broken as unknown as ApolloClient} walkKey="second" />);
    const shown = await phaseShown();
    expect(shown).toContain('the read went down mid-season');
    const before = { ...writerCalls };
    await expectShutAndSilent();
    expect(writerCalls).toEqual(before);
  });
});

describe('the spies bite: a valid dataset does write (§7.5.2)', () => {
  it('the same harness with whole data opens the controls and calls the writers', async () => {
    const client = new ScriptedClient([{ rows: [balanceRow(3)] }, { rows: [custodyRow(2)] }]);
    render(<Harness client={client as unknown as ApolloClient} />);
    await screen.findByTestId('report-ready');
    fireEvent.click(screen.getByTestId('report-csv'));
    await waitFor(() => expect(writerCalls.csv).toBeGreaterThan(0));
    fireEvent.click(screen.getByTestId('report-ics'));
    await waitFor(() => expect(writerCalls.ics).toBeGreaterThan(0));
    fireEvent.click(screen.getByTestId('report-print'));
    await waitFor(() => expect(writerCalls.print).toBeGreaterThan(0));
    await waitFor(() => expect(writerCalls.download).toBeGreaterThan(0));
  });
});

// ---------------------------------------------------------------------------
// Two more clients for the truncation shapes, which the loader sees as malformed
// pages rather than refusals.
// ---------------------------------------------------------------------------

/** A client whose first page claims more rows exist and names no cursor. */
function truncatingClient(rows: readonly Row[]): ApolloClient {
  return malformedCursorClient(rows, null, true);
}

/** A client that answers the same page twice, then stops — the rejoin a report would double-count. */
function repeatingClient(rows: readonly Row[]): ApolloClient {
  let asked = 0;
  return {
    query: async () => {
      asked += 1;
      const cursor = asked === 1 ? 'p1' : null;
      return { data: { conn: { items: rows, pageInfo: { endCursor: cursor, hasNextPage: cursor !== null } } } };
    },
  } as unknown as ApolloClient;
}

function malformedCursorClient(rows: readonly Row[], cursor: string | null, hasNextPage: boolean): ApolloClient {
  return {
    query: async () => ({ data: { conn: { items: rows, pageInfo: { endCursor: cursor, hasNextPage } } } }),
  } as unknown as ApolloClient;
}

/**
 * A client that answers the custody read with the balance source's identity at a
 * different version, which is the cross-read race `mergeVersionPictures` refuses.
 */
function crossRacingClient(): ApolloClient {
  let called = 0;
  return {
    query: async () => {
      called += 1;
      if (called === 1) return { data: { conn: { items: [balanceRow(3)], pageInfo: { endCursor: null, hasNextPage: false } } } };
      return {
        data: {
          conn: {
            items: [balanceRow(9)],
            pageInfo: { endCursor: null, hasNextPage: false },
          },
        },
      };
    },
  } as unknown as ApolloClient;
}
