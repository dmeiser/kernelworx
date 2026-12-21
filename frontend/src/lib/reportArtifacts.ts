import { buildCalendar, calendarFileName, downloadInvite, IcsBuildError } from './reportIcs';
import {
  measureReportDataset,
  ReportBudgetError,
  reportBudgetMessage,
  type ReportDataset,
  type ReportEnvelope,
  type ReportHeader,
} from './reportModel';
import { csvFileName, downloadCsv } from './reportCsv';
import { buildWorkbookBytes, ReportWorkbookError, xlsxFileName } from './reportXlsx';
import { downloadBlob } from './reportExport';
import { printDocument } from './printDocuments';
import type { GqlCalendarInviteData } from '../types/graphql-generated';

export type ReportArtifactKind = 'csv' | 'xlsx' | 'print' | 'ics';

export const REPORT_ARTIFACT_ORDER: readonly ReportArtifactKind[] = ['csv', 'xlsx', 'print', 'ics'];

const ARTIFACT_LABELS: Readonly<Record<ReportArtifactKind, string>> = {
  csv: 'CSV',
  xlsx: 'Spreadsheet',
  print: 'Print',
  ics: 'Calendar (.ics)',
};

const XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

export interface ReportArtifactSource {
  report: () => ReportEnvelope | ReportDataset;
  printHtml?: () => string;
  calendarEvents?: () => readonly GqlCalendarInviteData[];
}

export class ReportArtifactCancelledError extends Error {
  constructor() {
    super('The download was cancelled.');
    this.name = 'ReportArtifactCancelledError';
  }
}

export function artifactAvailable(kind: ReportArtifactKind, source: ReportArtifactSource | undefined): boolean {
  if (source === undefined) return false;
  if (kind === 'print') return source.printHtml !== undefined;
  if (kind === 'ics') return source.calendarEvents !== undefined;
  return true;
}

export function artifactLabel(kind: ReportArtifactKind): string {
  return ARTIFACT_LABELS[kind];
}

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

export interface ReportArtifactReceipt {
  fileName: string | null;
  label: string;
}

function throwIfAborted(signal: AbortSignal | undefined): void {
  if (signal?.aborted) throw new ReportArtifactCancelledError();
}

export class ReportArtifactUnavailableError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ReportArtifactUnavailableError';
  }
}

function printableHtml(source: ReportArtifactSource): string {
  const html = source.printHtml?.();
  if (html === undefined) throw new ReportArtifactUnavailableError('This screen has no printable sheet.');
  return html;
}

function calendarRows(source: ReportArtifactSource): readonly GqlCalendarInviteData[] {
  const events = source.calendarEvents?.();
  if (events === undefined) throw new IcsBuildError('empty', 'This screen has no selected signup to invite.');
  return events;
}

function xlsxBlob(bytes: ArrayBuffer): Blob {
  return new Blob([bytes], { type: XLSX_MIME });
}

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

function assertArtifactBudget(
  data: ReportEnvelope | ReportDataset,
  surface: 'csv' | 'print',
): ReportEnvelope | ReportDataset {
  const budget = measureReportDataset(data, surface);
  if (budget.exceeded) {
    throw new ReportBudgetError(budget, reportBudgetMessage(budget, surface));
  }
  return data;
}

function writeCsv(header: ReportHeader, source: ReportArtifactSource): ReportArtifactReceipt {
  const data = assertArtifactBudget(source.report(), 'csv');
  const fileName = csvFileName(header);
  downloadCsv(data, fileName);
  return { fileName, label: fileName };
}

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

async function printArtifact(
  source: ReportArtifactSource,
  signal: AbortSignal | undefined,
): Promise<ReportArtifactReceipt> {
  assertArtifactBudget(source.report(), 'print');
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

function writeCalendar(source: ReportArtifactSource): ReportArtifactReceipt {
  const events = calendarRows(source);
  const fileName = calendarFileName(events);
  downloadInvite(fileName, buildCalendar(events));
  return { fileName, label: fileName };
}

export function artifactErrorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return 'The report could not be generated.';
}

export function isOversizeError(error: unknown): boolean {
  if (error instanceof ReportBudgetError) return true;
  if (error instanceof ReportWorkbookError && error.stage === 'oversize') return true;
  return error instanceof IcsBuildError && error.kind === 'oversize';
}

export function artifactErrorRetryable(error: unknown): boolean {
  return !(error instanceof ReportArtifactUnavailableError) && !isOversizeError(error);
}
