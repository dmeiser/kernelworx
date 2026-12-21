import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { ReportScreenView } from './ReportScreenView';
import { ReportTable } from './ReportTable';
import {
  assembleReport,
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
    expect(notice).toHaveTextContent('6,014 rows across 2 tables; up to 10 columns wide');
    expect(notice).toHaveTextContent(`60,048 cells exceed the ${REPORT_MAX_CELLS.toLocaleString('en-US')}-cell limit`);
    expect(notice).toHaveTextContent(`6,014 rows exceed the ${REPORT_MAX_ROWS.toLocaleString('en-US')}-row limit`);
    expect(container.querySelectorAll('td')).toHaveLength(0);
    expect(screen.queryByTestId('sec-a-table')).not.toBeInTheDocument();
    expect(screen.queryByTestId('sec-b-table')).not.toBeInTheDocument();
  });
});
