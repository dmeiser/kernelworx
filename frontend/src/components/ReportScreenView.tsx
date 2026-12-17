/**
 * The shape every report screen has (checklist §7.4.1–§7.4.2).
 *
 * A report screen is a header, its filters, the shared download controls, what the
 * report says about itself, and the assembler's tables — in that order, on every
 * report. Keeping the shape in one component is what makes "the screens agree" a
 * fact rather than a hope: the same disabled-until-validated rule, the same
 * progress/cancel/retry line, the same scope/filters/generated-at/source-versions
 * block, the same print document, once.
 *
 * What a screen still owns is its content: which connections it walked, which
 * filters it offers, and which of its assembled tables it shows. Those arrive as
 * the `…Of(report)` functions below, so this component never invents a figure and
 * never re-formats one — the tables and the header it renders came from the
 * assembler.
 */

import React from 'react';
import { Link } from 'react-router-dom';
import { Button, Stack } from '@mui/material';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import type { ReportArtifactKind, ReportArtifactSource } from '../lib/reportArtifacts';
import { reportPrintHtml, type ReportPrintSection } from '../lib/reportPrint';
import type { ReportDataset, ReportEnvelope, ReportHeader, ReportTable } from '../lib/reportModel';
import { ReportControls, type ReportLoadState } from './ReportControls';
import { ReportMeta } from './ReportMeta';
import { ReportTable as ReportTableView } from './ReportTable';
import { PageHeader } from './PageHeader';

/**
 * One of the report's tables.
 *
 * The same list is what the screen renders and what the print sheet prints, in the
 * order the screen gives it — one screen cannot show a set of tables and print a
 * different one.
 */
export interface ReportScreenSection {
  testId: string;
  caption: string;
  table: ReportTable;
}

export interface ReportScreenViewProps<R> {
  title: string;
  subtitle?: string;
  /** Where the reader came from. */
  backTo?: { to: string; label: string };
  /** The screen's own filter controls, above the download controls. */
  filters?: React.ReactNode;
  /** Which formats this report can produce; a report with no calendar rows does not offer ICS. */
  offered?: readonly ReportArtifactKind[];
  /** What this kind of report adds beside the scope line — which figure leads, which finalization is described. */
  note?: React.ReactNode;
  load: ReportLoadState;
  onRetry: () => void;
  onCancel: () => void;
  /** The assembled report, absent while the screen has none. */
  report?: R;
  /** The source records the figures came from. */
  versions?: Record<string, number>;
  headerOf: (report: R) => ReportHeader;
  envelopeOf: (report: R) => ReportEnvelope;
  /** Every table this report has, in display and print order. */
  sectionsOf: (report: R) => readonly ReportScreenSection[];
}

/**
 * The dataset a file is written from: every table the screen shows.
 *
 * A one-table report writes the file shape it always wrote. With several tables the
 * file carries every one of them, captioned, because a CSV holding only the leading
 * table is a smaller dataset than the one the reader was looking at — and the point of
 * the download is that the reader can add the rows up themselves.
 */
function datasetOf(envelope: ReportEnvelope, sections: readonly ReportScreenSection[]): ReportEnvelope | ReportDataset {
  if (sections.length <= 1) return envelope;
  return { header: envelope.header, tables: sections.map((section) => ({ caption: section.caption, table: section.table })) };
}

/** The same tables as a printed sheet. */
function printSections(sections: readonly ReportScreenSection[]): ReportPrintSection[] {
  return sections.map((section) => ({ caption: section.caption, table: section.table }));
}

/** The artifact sources for one assembled report; nothing is offered before one exists. */
function sourcesOf<R>(
  report: R | undefined,
  title: string,
  envelopeOf: (report: R) => ReportEnvelope,
  sectionsOf: (report: R) => readonly ReportScreenSection[],
): ReportArtifactSource | undefined {
  if (report === undefined) return undefined;
  const envelope = envelopeOf(report);
  return {
    report: () => datasetOf(envelope, sectionsOf(report)),
    printHtml: () => reportPrintHtml(title, envelope, printSections(sectionsOf(report))),
  };
}

/** The tables of an assembled report, each keyed for a test to read a figure out of. */
function ReportSections<R>({
  report,
  sectionsOf,
}: {
  report: R;
  sectionsOf: (report: R) => readonly ReportScreenSection[];
}) {
  return (
    <>
      {sectionsOf(report).map((section) => (
        <ReportTableView key={section.testId} table={section.table} testId={section.testId} caption={section.caption} />
      ))}
    </>
  );
}

/**
 * What an assembled report says about itself, then its tables.
 *
 * Nothing renders before a report exists: a half-walked scope has no scope line, no
 * filters line, and no totals, and showing an empty one of those would read as "the
 * campaign has nothing" rather than "this report has not finished asking".
 */
function ReportReady<R>({
  report,
  versions,
  headerOf,
  sectionsOf,
  onRefresh,
}: {
  report?: R;
  versions?: Record<string, number>;
  headerOf: (report: R) => ReportHeader;
  sectionsOf: (report: R) => readonly ReportScreenSection[];
  onRefresh: () => void;
}) {
  if (report === undefined) return null;
  return (
    <Stack spacing={2} sx={{ mt: 3 }}>
      <ReportMeta header={headerOf(report)} versions={versions ?? {}} onRefresh={onRefresh} />
      <ReportSections report={report} sectionsOf={sectionsOf} />
    </Stack>
  );
}

/** Where the reader came from, if the screen knows. */
const BackAction: React.FC<{ backTo: { to: string; label: string } }> = ({ backTo }) => (
  <Button component={Link} to={backTo.to} startIcon={<ArrowBackIcon />}>
    {backTo.label}
  </Button>
);

export function ReportScreenView<R>({
  title,
  subtitle,
  backTo,
  filters,
  offered,
  note,
  load,
  onRetry,
  onCancel,
  report,
  versions,
  headerOf,
  envelopeOf,
  sectionsOf,
}: ReportScreenViewProps<R>) {
  const source = sourcesOf(report, title, envelopeOf, sectionsOf);
  return (
    <>
      <PageHeader
        title={title}
        subtitle={subtitle}
        action={backTo === undefined ? undefined : <BackAction backTo={backTo} />}
      />
      {filters !== undefined && <Stack direction="row" spacing={1} sx={{ mb: 2 }} data-testid="report-filters-form">{filters}</Stack>}
      {note !== undefined && note}
      <ReportControls
        load={load}
        header={report === undefined ? undefined : headerOf(report)}
        source={source}
        offered={offered}
        onRetry={onRetry}
        onCancel={onCancel}
      />
      <ReportReady report={report} versions={versions} headerOf={headerOf} sectionsOf={sectionsOf} onRefresh={onRetry} />
    </>
  );
}
