import React from 'react';
import { Stack } from '@mui/material';
import type { ReportArtifactKind, ReportArtifactSource } from '../lib/reportArtifacts';
import { reportPrintHtml, type ReportPrintSection } from '../lib/reportPrint';
import {
  measureReportDataset,
  reportBudgetMessage,
  type ReportDataset,
  type ReportEnvelope,
  type ReportHeader,
  type ReportTable,
} from '../lib/reportModel';
import type { GqlCalendarInviteData } from '../types/graphql-generated';
import { ReportControls, type ReportLoadState } from './ReportControls';
import { ReportMeta } from './ReportMeta';
import { OversizeNotice, ReportTable as ReportTableView } from './ReportTable';
import { PageHeader } from './PageHeader';

export interface ReportScreenSection {
  testId: string;
  caption: string;
  table: ReportTable;
}

export interface ReportScreenViewProps<R> {
  title: string;
  subtitle?: string;
  backTo?: { to: string; label: string };
  filters?: React.ReactNode;
  offered?: readonly ReportArtifactKind[];
  note?: React.ReactNode;
  load: ReportLoadState;
  onRetry: () => void;
  onCancel?: () => void;
  report?: R;
  versions?: Record<string, number>;
  headerOf: (report: R) => ReportHeader;
  envelopeOf: (report: R) => ReportEnvelope;
  sectionsOf: (report: R) => readonly ReportScreenSection[];
  calendarEventsOf?: (report: R) => readonly GqlCalendarInviteData[];
}

function datasetOf(envelope: ReportEnvelope, sections: readonly ReportScreenSection[]): ReportEnvelope | ReportDataset {
  if (sections.length === 0) return envelope;
  if (sections.length === 1) return { header: envelope.header, table: sections[0].table };
  return {
    header: envelope.header,
    tables: sections.map((section) => ({ caption: section.caption, table: section.table })),
  };
}

function printSections(sections: readonly ReportScreenSection[]): ReportPrintSection[] {
  return sections.map((section) => ({ caption: section.caption, table: section.table }));
}

function sourcesOf<R>(
  report: R | undefined,
  title: string,
  envelopeOf: (report: R) => ReportEnvelope,
  sectionsOf: (report: R) => readonly ReportScreenSection[],
  calendarEventsOf?: (report: R) => readonly GqlCalendarInviteData[],
): ReportArtifactSource | undefined {
  if (report === undefined) return undefined;
  const envelope = envelopeOf(report);
  const sections = sectionsOf(report);
  return {
    report: () => datasetOf(envelope, sections),
    printHtml: () => reportPrintHtml(title, envelope, printSections(sections)),
    ...(calendarEventsOf === undefined ? {} : { calendarEvents: () => calendarEventsOf(report) }),
  };
}

function ReportSections<R>({
  report,
  header,
  title,
  sectionsOf,
}: {
  report: R;
  header: ReportHeader;
  title: string;
  sectionsOf: (report: R) => readonly ReportScreenSection[];
}) {
  const sections = sectionsOf(report);
  const budget = measureReportDataset({
    header,
    tables: sections.map((section) => ({ caption: section.caption, table: section.table })),
  });
  if (budget.exceeded) {
    return <OversizeNotice caption={title} testId="report" message={reportBudgetMessage(budget, 'table')} />;
  }
  return (
    <>
      {sections.map((section) => (
        <ReportTableView key={section.testId} table={section.table} testId={section.testId} caption={section.caption} />
      ))}
    </>
  );
}

function ReportReady<R>({
  report,
  versions,
  title,
  headerOf,
  sectionsOf,
  onRefresh,
}: {
  report?: R;
  versions?: Record<string, number>;
  title: string;
  headerOf: (report: R) => ReportHeader;
  sectionsOf: (report: R) => readonly ReportScreenSection[];
  onRefresh: () => void;
}) {
  if (report === undefined) return null;
  const header = headerOf(report);
  return (
    <Stack spacing={2} sx={{ mt: 3 }}>
      <ReportMeta
        header={header}
        versions={versions ?? header.sourceVersions}
        onRefresh={onRefresh}
      />
      <ReportSections report={report} header={header} title={title} sectionsOf={sectionsOf} />
    </Stack>
  );
}

function backButtonOf(backTo: { to: string; label: string } | undefined) {
  return backTo === undefined ? undefined : { to: backTo.to, label: backTo.label, 'aria-label': backTo.label };
}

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
  calendarEventsOf,
}: ReportScreenViewProps<R>) {
  const source = sourcesOf(report, title, envelopeOf, sectionsOf, calendarEventsOf);
  return (
    <>
      <PageHeader title={title} subtitle={subtitle} backButton={backButtonOf(backTo)} />
      {filters !== undefined && (
        <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 2 }} data-testid="report-filters-form">
          {filters}
        </Stack>
      )}
      {note !== undefined && note}
      <ReportControls
        load={load}
        header={report === undefined ? undefined : headerOf(report)}
        source={source}
        offered={offered}
        onRetry={onRetry}
        onCancel={onCancel}
      />
      <ReportReady
        report={report}
        versions={versions}
        title={title}
        headerOf={headerOf}
        sectionsOf={sectionsOf}
        onRefresh={onRetry}
      />
    </>
  );
}
