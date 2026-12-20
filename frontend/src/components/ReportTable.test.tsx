import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ReportTable } from './ReportTable';
import {
  REPORT_MAX_CELLS,
  REPORT_MAX_ROWS,
  type ReportColumn,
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

describe('ReportTable', () => {
  it('renders rows and cells when within the dataset budget', () => {
    const table = makeTable(3, 2);
    render(<ReportTable table={table} testId="demo" caption="Demo report" />);

    expect(screen.getByTestId('demo-table')).toBeInTheDocument();
    expect(screen.getByTestId('demo-caption')).toHaveTextContent('Demo report');
    expect(screen.getByTestId('demo-cell-col0-0')).toHaveTextContent('value');
    expect(screen.queryByTestId('demo-oversize')).not.toBeInTheDocument();
  });

  it('refuses a 10,000-row x 15-column report with the measured limit and narrower-filter guidance', () => {
    const table = makeTable(10_000, 15);
    const { container } = render(<ReportTable table={table} testId="oversize" caption="Large report" />);

    const alert = screen.getByTestId('oversize-oversize');
    expect(alert).toHaveTextContent('Large report:');
    expect(alert).toHaveTextContent('10,000 rows, 15 columns');
    expect(alert).toHaveTextContent('150,000 cells');
    expect(alert).toHaveTextContent(`${REPORT_MAX_CELLS.toLocaleString('en-US')}-cell limit`);
    expect(alert).toHaveTextContent(/Narrow your filters/i);
    expect(screen.queryByTestId('oversize-table')).not.toBeInTheDocument();
    expect(container.querySelectorAll('td')).toHaveLength(0);
  });

  it('refuses a report exceeding the row limit even when cell count is within budget', () => {
    const table = makeTable(REPORT_MAX_ROWS + 1, 1);
    const { container } = render(<ReportTable table={table} testId="rows" caption="Tall report" />);

    const alert = screen.getByTestId('rows-oversize');
    expect(alert).toHaveTextContent(`${(REPORT_MAX_ROWS + 1).toLocaleString('en-US')} rows`);
    expect(alert).toHaveTextContent(`${REPORT_MAX_ROWS.toLocaleString('en-US')}-row limit`);
    expect(alert).toHaveTextContent(/Narrow your filters/i);
    expect(container.querySelectorAll('td')).toHaveLength(0);
  });
});
