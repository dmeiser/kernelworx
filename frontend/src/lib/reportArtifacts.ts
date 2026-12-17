/**
 * The shared artifact step of every report screen (checklist §7.4.3,
 * BROWSER_REPORTING_ARCHITECTURE §3 and §6).
 *
 * A screen owns its data: it loads the authorized pages, validates them, and
 * assembles a report. What every screen then needs is the same last step — write
 * the file this browser already holds, under a name this browser chose, with no
 * server involved. That step is here, once, so the four writers cannot drift
 * apart on the parts that matter:
 *
 * - **Local names.** `csvFileName`, `xlsxFileName` and `calendarFileName` build a
 *   name from the report's own scope and generation instant, so a Scout who
 *   downloaded three sheets last week can tell them apart. Nothing here invents a
 *   name, and no name comes from the network.
 * - **Cancellation with a bite.** A cancel that lands while the spreadsheet
 *   library is still loading has to stop the file, not merely hide the spinner,
 *   so the abort is checked again after every await and before every download.
 * - **No network in the write path.** Printing, CSV, XLSX and ICS all read data
 *   this page already has; the only requests a report screen makes are the
 *   authorized GraphQL reads that loaded it.
 * - **One error vocabulary.** Each writer fails in its own words; a screen shows
 *   one message with one retry, so the mapping is here rather than per page.
 */

import { buildCalendar, calendarFileName, downloadInvite, IcsBuildError } from './reportIcs';
import type { ReportDataset, ReportEnvelope, ReportHeader } from './reportModel';
import { csvFileName, downloadCsv } from './reportCsv';
import { buildWorkbookBytes, xlsxFileName } from './reportXlsx';
import { downloadBlob } from './reportExport';
import { printDocument } from './printDocuments';
import type { GqlCalendarInviteData } from '../types/graphql-generated';

/** What a reporting screen can hand the reader. */
export type ReportArtifactKind = 'csv' | 'xlsx' | 'print' | 'ics';

/** The order the controls present themselves in, left to right on a wide screen. */
export const REPORT_ARTIFACT_ORDER: readonly ReportArtifactKind[] = ['csv', 'xlsx', 'print', 'ics'];

/** The label on a control. */
const ARTIFACT_LABELS: Readonly<Record<ReportArtifactKind, string>> = {
  csv: 'CSV',
  xlsx: 'Spreadsheet',
  print: 'Print',
  ics: 'Calendar (.ics)',
};

/** The MIME type of each download, so the browser opens what it says it holds. */
const XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

/**
 * What a screen must be able to build for a control to mean anything.
 *
 * `report` is the assembled envelope every tabular writer reads. `printHtml` and
 * `calendarEvents` are optional because a screen offers Print only when it has a
 * printable sheet (a sales sheet, a payment/help sheet) and the calendar control
 * only where slot signups were already read — a control that would write an empty
 * file is not offered at all rather than left disabled.
 */
export interface ReportArtifactSource {
  /** The tables to write: one envelope, or every table of a report that has several. */
  report: () => ReportEnvelope | ReportDataset;
  printHtml?: () => string;
  calendarEvents?: () => readonly GqlCalendarInviteData[];
}

/** A generation the reader asked to stop before the file existed. */
export class ReportArtifactCancelledError extends Error {
  constructor() {
    super('The download was cancelled.');
    this.name = 'ReportArtifactCancelledError';
  }
}

/** Whether this screen can offer `kind` at all. */
export function artifactAvailable(kind: ReportArtifactKind, source: ReportArtifactSource | undefined): boolean {
  if (source === undefined) return false;
  if (kind === 'print') return source.printHtml !== undefined;
  if (kind === 'ics') return source.calendarEvents !== undefined;
  return true;
}

/** The label a control carries. */
export function artifactLabel(kind: ReportArtifactKind): string {
  return ARTIFACT_LABELS[kind];
}

/**
 * The name the file is written under, or `undefined` for Print.
 *
 * Print has no file of its own: the browser's own print dialog names the job and
 * a saved PDF takes the printable document's title, which the HTML builder owns.
 * Inventing a file name here would be a claim the browser does not honour.
 */
const FILE_NAMES: Readonly<
  Record<Exclude<ReportArtifactKind, 'print'>, (header: ReportHeader, source: ReportArtifactSource) => string>
> = {
  csv: (header) => csvFileName(header),
  xlsx: (header) => xlsxFileName(header),
  ics: (_header, source) => calendarFileName(source.calendarEvents?.() ?? []),
};

export function artifactFileName(
  kind: ReportArtifactKind,
  header: ReportHeader,
  source: ReportArtifactSource,
): string | undefined {
  if (kind === 'print') return undefined;
  return FILE_NAMES[kind](header, source);
}

/**
 * What one generation produced.
 *
 * `fileName` is null for Print, which produces no file of its own; `label` is what
 * a status line reads back, so the screen can name exactly what the reader now
 * holds without re-deriving a name it never asked for.
 */
export interface ReportArtifactReceipt {
  fileName: string | null;
  label: string;
}

/** Stop a generation that was cancelled before it began. */
function throwIfAborted(signal: AbortSignal | undefined): void {
  if (signal?.aborted) throw new ReportArtifactCancelledError();
}

/** A control this screen cannot build: its wiring is wrong, and the same click cannot fix it. */
export class ReportArtifactUnavailableError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ReportArtifactUnavailableError';
  }
}

/** The printable HTML this screen offers, or a refusal naming the control. */
function printableHtml(source: ReportArtifactSource): string {
  const html = source.printHtml?.();
  if (html === undefined) throw new ReportArtifactUnavailableError('This screen has no printable sheet.');
  return html;
}

/** The calendar rows this screen already read, or a refusal naming the control. */
function calendarRows(source: ReportArtifactSource): readonly GqlCalendarInviteData[] {
  const events = source.calendarEvents?.();
  if (events === undefined) throw new IcsBuildError('empty', 'This screen has no selected signup to invite.');
  return events;
}

/** The workbook bytes in a Blob, written by the shared download path. */
function xlsxBlob(bytes: ArrayBuffer): Blob {
  return new Blob([bytes], { type: XLSX_MIME });
}

/**
 * Write one artifact, honouring a cancel that lands part-way through.
 *
 * Two paths await, and both check the cancel at the point where it still changes
 * what the reader gets. The spreadsheet library is imported on first use
 * (BROWSER §7), and a workbook that finished building after the reader pressed
 * Cancel must not land in their downloads anyway. The print path awaits the
 * frame's load, and a cancel landing there prevents the dialog — the only
 * moment one still can. CSV and the calendar write synchronously, so the check
 * before them is the whole check. Each writer revokes its object URL in a
 * `finally` of its own.
 *
 * Returns what was produced, so the screen can read back exactly what the reader
 * now holds.
 */
export async function writeReportArtifact(request: {
  kind: ReportArtifactKind;
  header: ReportHeader;
  source: ReportArtifactSource;
  signal?: AbortSignal;
}): Promise<ReportArtifactReceipt> {
  const { kind, header, source, signal } = request;
  throwIfAborted(signal);
  if (kind === 'csv') return writeCsv(header, source);
  if (kind === 'xlsx') return await writeXlsx(header, source, signal);
  if (kind === 'print') return await printArtifact(source, signal);
  return writeCalendar(source);
}

/** The CSV of every table the screen is showing. */
function writeCsv(header: ReportHeader, source: ReportArtifactSource): ReportArtifactReceipt {
  const fileName = csvFileName(header);
  downloadCsv(source.report(), fileName);
  return { fileName, label: fileName };
}

/** The workbook, held until the bytes exist and dropped if the reader stopped first. */
async function writeXlsx(
  header: ReportHeader,
  source: ReportArtifactSource,
  signal: AbortSignal | undefined,
): Promise<ReportArtifactReceipt> {
  const fileName = xlsxFileName(header);
  const bytes = await buildWorkbookBytes(source.report());
  throwIfAborted(signal);
  downloadBlob(xlsxBlob(bytes), fileName);
  return { fileName, label: fileName };
}

/**
 * The print dialog, with the signal reaching the print itself.
 *
 * The frame load is the last moment a dialog can still be prevented; a check after
 * `print()` could only relabel a sheet the reader had already been shown. A print the
 * reader stopped keeps the one vocabulary the controls speak, and anything the browser
 * itself refused keeps its own words.
 */
async function printArtifact(
  source: ReportArtifactSource,
  signal: AbortSignal | undefined,
): Promise<ReportArtifactReceipt> {
  const html = printableHtml(source);
  throwIfAborted(signal);
  try {
    await printDocument(html, { signal });
  } catch (error) {
    if (signal?.aborted) throw new ReportArtifactCancelledError();
    throw error;
  }
  return { fileName: null, label: 'The print dialog' };
}

/** The calendar invite for the signups the screen already read. */
function writeCalendar(source: ReportArtifactSource): ReportArtifactReceipt {
  const events = calendarRows(source);
  const fileName = calendarFileName(events);
  downloadInvite(fileName, buildCalendar(events));
  return { fileName, label: fileName };
}

/**
 * One sentence for a failed artifact, in the reader's terms.
 *
 * The writers already name what they refused (a workbook that could not be
 * written, a calendar over the size limit, a frame the browser would not open),
 * so this only maps and never re-diagnoses. Anything unexpected keeps its own
 * message: a report failure the reader cannot act on should still say what it
 * was, rather than "something went wrong".
 */
export function artifactErrorMessage(error: unknown): string {
  // ReportWorkbookError, PrintDocumentError and IcsBuildError each already say what
  // they refused, in the reader's terms, so passing their message through is the
  // whole mapping.
  if (error instanceof Error) return error.message;
  // Anything else is a throwable this module never meant to produce; a reader-facing
  // sentence beats "[object Object]".
  return 'The report could not be generated.';
}

/**
 * Whether a failure is worth the same click again.
 *
 * Two failures are not worth the same click: a calendar too large for its own limit
 * (which needs a narrower selection, not another attempt at the same one) and a control
 * this screen cannot build (its wiring is wrong, not transient). A cancel is not among
 * them: it is the reader's own act, the control stays enabled, and the same click is
 * what they usually want next — the advice beside a non-retryable failure would send
 * them somewhere they do not need to go. Everything else — the library failing to load,
 * a browser that refused a frame or a print job, a network read that dropped — is worth
 * one more try.
 *
 * A `PrintDocumentError` is always worth retrying, including its `frame` stage: that
 * stage is the browser refusing to open a frame, which a second attempt often settles.
 * A screen with no printable sheet is a different failure and carries its own type,
 * `ReportArtifactUnavailableError`.
 */
export function artifactErrorRetryable(error: unknown): boolean {
  if (error instanceof ReportArtifactUnavailableError) return false;
  return !(error instanceof IcsBuildError && error.kind === 'oversize');
}
