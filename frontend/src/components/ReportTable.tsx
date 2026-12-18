/**
 * One assembled table on the screen (checklist §7.4.1).
 *
 * The screen and the file must not be two arithmetic stories. This component is
 * given the assembler's `ReportTable` — its columns, its rows in print order, and
 * its totals — and renders each cell through `formatCell`, the same formatter the
 * CSV and the workbook already use. A total is therefore read from the assembler's
 * `totals`, never re-added here: a test that reads the screen's total line and the
 * assembler's total line gets one number, and a screen that quietly re-derived a
 * figure would disagree with its own download.
 */

import React from 'react';
import { Table, TableBody, TableCell, TableContainer, TableFooter, TableHead, TableRow, Paper } from '@mui/material';
import {
  formatCell,
  type ReportColumn,
  type ReportTable as ReportTableModel,
  type ReportTotal,
} from '../lib/reportModel';

/**
 * One cell of the total line.
 *
 * A column with no total is blank except the first, which carries the word "Total" so
 * the line reads as a line; a figure is keyed so a test can read one number out of it.
 */
function totalCell(testId: string, column: ReportColumn, total: ReportTotal | undefined, index: number) {
  if (total === undefined) return index === 0 ? 'Total' : '';
  return <span data-testid={`${testId}-total-${column.key}`}>{formatCell(total.kind, total.value)}</span>;
}

/** The total line, keyed so a test can read one figure out of it. */
const TotalRow: React.FC<{ columns: ReportTableModel['columns']; totals: readonly ReportTotal[]; testId: string }> = ({
  columns,
  totals,
  testId,
}) => {
  if (totals.length === 0) return null;
  const byKey = new Map(totals.map((total) => [total.key, total]));
  return (
    // A real table footer, not a `tfoot` borrowed onto a row: footer cells outside a
    // footer element are markup the browser repairs, and the footer is what says these
    // figures are the table's totals rather than another row of data.
    <TableFooter data-testid={`${testId}-totals`}>
      <TableRow>
        {columns.map((column, index) => (
          <TableCell key={column.key} sx={{ fontWeight: index === 0 ? 700 : 600 }}>
            {totalCell(testId, column, byKey.get(column.key), index)}
          </TableCell>
        ))}
      </TableRow>
    </TableFooter>
  );
};

export const ReportTable: React.FC<{ table: ReportTableModel; testId: string; caption: string }> = ({
  table,
  testId,
  caption,
}) => (
  // `tabIndex` on the scroll container: at phone width a wide report does not fit, and
  // an overflow container nobody can focus cannot be scrolled by keyboard. The table
  // itself stays in the reading order; the container is what moves.
  <TableContainer
    component={Paper}
    variant="outlined"
    tabIndex={0}
    // A tab stop nobody can name is a mystery: the reader lands on it and cannot tell
    // which of the screen's stacked tables will move. The caption names the table, so it
    // names the scroll container too; an unnamed table has no name to borrow.
    role={caption === '' ? undefined : 'region'}
    aria-label={caption === '' ? undefined : caption}
    data-testid={`${testId}-table`}
  >
    <Table
      size="small"
      // The caption is styled through `sx`, like the rest of the component, so the theme's
      // palette and typography apply to it as they do to the cells.
      sx={{
        '& > caption': {
          captionSide: 'top',
          textAlign: 'left',
          fontWeight: 600,
          px: 1.5,
          py: 1,
          color: 'text.primary',
        },
      }}
    >
      {/* The caption is visible, not only an accessible name: a report screen stacks
          several tables, and unlabeled ones cannot be told apart — while the CSV and
          the workbook already caption every one of the same tables. */}
      {caption !== '' && <caption data-testid={`${testId}-caption`}>{caption}</caption>}
      <TableHead>
        <TableRow>
          {table.columns.map((column) => (
            <TableCell key={column.key} sx={{ whiteSpace: 'nowrap', fontWeight: 700 }}>
              {column.label}
            </TableCell>
          ))}
        </TableRow>
      </TableHead>
      <TableBody>
        {table.rows.map((row, index) => (
          <TableRow key={String(row[table.columns[0].key] ?? index)} data-testid={`${testId}-row-${String(index)}`}>
            {table.columns.map((column) => (
              <TableCell key={column.key} data-testid={`${testId}-cell-${column.key}-${String(index)}`}>
                {formatCell(column.kind, row[column.key] ?? null)}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
      <TotalRow columns={table.columns} totals={table.totals} testId={testId} />
    </Table>
  </TableContainer>
);
