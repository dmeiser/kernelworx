import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { ReportScreenView } from './ReportScreenView';
import { ReportTable } from './ReportTable';
import {
  assembleReport,
  measureReportDataset,
  REPORT_MAX_CELLS,
  REPORT_MAX_COLUMNS,
  REPORT_MAX_ROWS,
  REPORT_NARROWING_GUIDANCE,
  type ReportColumn,
  type ReportHeader,
  type ReportRowData,
  type ReportTable as ReportTableModel,
} from '../lib/reportModel';

function makeTable(rowCount: number, colCount: number): ReportTableModel {
  const columns: ReportColumn[] = Array.from({ length: colCount }, (_, index) => ({
    key: `col${String(index)}`,
    label: `Column ${String(index)}`,
    kind: index === 0 ? 'id' : 'text',
  }));
  const row: ReportRowData = Object.fromEntries(columns.map((column) => [column.key, 'value']));
  const rows: ReportRowData[] = Array.from({ length: rowCount }, () => row);
  return { columns, rows, totals: [] };
}

function makeHeader(report = 'Large Report'): ReportHeader {
  return {
    report,
    scope: { unitId: 'unit-1', unitCampaignId: 'uc-1' },
    filters: [],
    generatedAt: '2026-12-20T00:00:00.000Z',
    sourceVersions: { 'src:1': 1 },
  };
}

describe('ReportTable', () => {
  it('renders rows and cells when within the dataset budget', () => {
    const table = makeTable(3, 2);
    render(<ReportTable table={table} testId="demo" caption="Demo report" />);

    expect(screen.getByTestId('demo-table')).toBeInTheDocument();
    expect(screen.getByTestId('demo-caption')).toHaveTextContent('Demo report');
    expect(screen.getByTestId('demo-cell-col0-0')).toHaveTextContent('value');
    expect(screen.queryByTestId('demo-oversize')).not.toBeInTheDocument();
  });

  it('refuses a 10,000-row x 15-column report with all exceeded limits and alert semantics', () => {
    const table = makeTable(10_000, 15);
    const { container } = render(<ReportTable table={table} testId="oversize" caption="Large report" />);

    const notice = screen.getByTestId('oversize-oversize');
    expect(notice).toHaveAttribute('role', 'alert');
    expect(notice).not.toHaveAttribute('aria-label');
    expect(notice).toHaveTextContent('Large report:');
    expect(notice).toHaveTextContent('10,000 rows, 15 columns');
    expect(notice).toHaveTextContent(`150,015 cells exceed the ${REPORT_MAX_CELLS.toLocaleString('en-US')}-cell limit`);
    expect(notice).toHaveTextContent(`10,000 rows exceed the ${REPORT_MAX_ROWS.toLocaleString('en-US')}-row limit`);
    expect(notice).toHaveTextContent(REPORT_NARROWING_GUIDANCE);
    expect(screen.queryByTestId('oversize-table')).not.toBeInTheDocument();
    expect(container.querySelectorAll('td')).toHaveLength(0);
  });

  it('refuses a report exceeding the row limit with proper singular/plural grammar', () => {
    const table = makeTable(REPORT_MAX_ROWS + 1, 1);
    const { container } = render(<ReportTable table={table} testId="rows" caption="Tall report" />);

    const notice = screen.getByTestId('rows-oversize');
    expect(notice).toHaveTextContent('5,001 rows, 1 column');
    expect(notice).toHaveTextContent(`${(REPORT_MAX_ROWS + 1).toLocaleString('en-US')} rows exceed the ${REPORT_MAX_ROWS.toLocaleString('en-US')}-row limit`);
    expect(container.querySelectorAll('td')).toHaveLength(0);
  });

  it('handles a 0-column table safely and refuses a table exceeding the column limit', () => {
    const emptyCols = render(<ReportTable table={makeTable(1, 0)} testId="empty" caption="Empty cols" />);
    expect(screen.getByTestId('empty-table')).toBeInTheDocument();
    expect(emptyCols.container.querySelectorAll('td')).toHaveLength(0);
    emptyCols.unmount();

    const wide = render(
      <ReportTable table={makeTable(0, REPORT_MAX_COLUMNS + 1)} testId="wide" caption="Wide report" />,
    );
    expect(screen.getByTestId('wide-oversize')).toHaveTextContent(
      `${(REPORT_MAX_COLUMNS + 1).toLocaleString('en-US')} columns exceed the ${REPORT_MAX_COLUMNS.toLocaleString('en-US')}-column limit`,
    );
    expect(wide.container.querySelectorAll('th')).toHaveLength(0);
  });
});

describe('surface-aware dataset measurement', () => {
  it('passes an exact REPORT_MAX_ROWS boundary on table and print surfaces', () => {
    const subject = assembleReport(makeHeader(), makeTable(REPORT_MAX_ROWS, 1));
    expect(measureReportDataset(subject, 'table').exceeded).toBe(false);
    expect(measureReportDataset(subject, 'print').exceeded).toBe(false);
  });

  it('does not multiply source-version headers except for workbook sheets', () => {
    const versions = Object.fromEntries(Array.from({ length: 850 }, (_, index) => [`src:${String(index)}`, 1]));
    const header = { ...makeHeader(), sourceVersions: versions };
    const section = { caption: 'Section', table: makeTable(150, 2) };
    const subject = { header, tables: Array.from({ length: 6 }, () => section) };

    expect(measureReportDataset(subject, 'table').exceeded).toBe(false);
    expect(measureReportDataset(subject, 'print').exceeded).toBe(false);
    expect(measureReportDataset(subject, 'csv').exceeded).toBe(false);
    expect(measureReportDataset(subject, 'workbook').exceeded).toBe(true);
  });

  it('counts each serialized total row for csv and workbook, but only one footer row on screen', () => {
    const table = makeTable(10, 2);
    const totals = Array.from({ length: 6_000 }, (_, index) => ({
      key: `total${String(index)}`,
      label: `Total ${String(index)}`,
      kind: 'qty' as const,
      value: 1,
    }));
    const subject = assembleReport(makeHeader(), { ...table, totals });

    expect(measureReportDataset(subject, 'table').exceeded).toBe(false);
    expect(measureReportDataset(subject, 'csv').reasons).toContain('rows');
    expect(measureReportDataset(subject, 'workbook').reasons).toContain('rows');
  });
});

describe('ReportScreenView aggregate dataset budget', () => {
  it('refuses multiple sibling sections whose combined total exceeds the budget without mounting any table cells', () => {
    const sectionA = makeTable(3_000, 10);
    const sectionB = makeTable(3_000, 10);
    const header = makeHeader('Combined Report');
    const envelope = assembleReport(header, sectionA);

    const { container } = render(
      <MemoryRouter>
        <ReportScreenView
          title="Combined Report"
          load={{ phase: 'ready' }}
          onRetry={vi.fn()}
          report={{ header, sections: [sectionA, sectionB] }}
          headerOf={(r) => r.header}
          envelopeOf={() => envelope}
          sectionsOf={(r) => [
            { testId: 'sec-a', caption: 'Section A', table: r.sections[0] },
            { testId: 'sec-b', caption: 'Section B', table: r.sections[1] },
          ]}
        />
      </MemoryRouter>,
    );

    const notice = screen.getByTestId('report-oversize');
    expect(notice).toHaveAttribute('role', 'alert');
    expect(notice).toHaveTextContent('Combined Report:');
    expect(notice).toHaveTextContent('6,000 rows across 2 tables; up to 10 columns wide');
    expect(notice).toHaveTextContent(`60,020 cells exceed the ${REPORT_MAX_CELLS.toLocaleString('en-US')}-cell limit`);
    expect(notice).toHaveTextContent(`6,000 rows exceed the ${REPORT_MAX_ROWS.toLocaleString('en-US')}-row limit`);
    expect(container.querySelectorAll('td')).toHaveLength(0);
    expect(screen.queryByTestId('sec-a-table')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sec-b-table')).not.toBeInTheDocument();
  });
});
