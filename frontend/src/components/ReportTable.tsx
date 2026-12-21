import React from 'react';
import { Alert, Table, TableBody, TableCell, TableContainer, TableFooter, TableHead, TableRow, Paper } from '@mui/material';
import {
  formatCell,
  measureReportTable,
  reportBudgetMessage,
  type ReportColumn,
  type ReportTable as ReportTableModel,
  type ReportTotal,
} from '../lib/reportModel';

function totalCell(testId: string, column: ReportColumn, total: ReportTotal | undefined, index: number) {
  if (total === undefined) return index === 0 ? 'Total' : '';
  return <span data-testid={`${testId}-total-${column.key}`}>{formatCell(total.kind, total.value)}</span>;
}

const TotalRow: React.FC<{ columns: ReportTableModel['columns']; totals: readonly ReportTotal[]; testId: string }> = ({
  columns,
  totals,
  testId,
}) => {
  if (totals.length === 0) return null;
  const byKey = new Map(totals.map((total) => [total.key, total]));
  return (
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

export const OversizeNotice: React.FC<{
  caption: string;
  testId: string;
  message: string;
}> = ({ caption, testId, message }) => (
  <Alert
    severity="warning"
    tabIndex={0}
    role={caption === '' ? undefined : 'region'}
    aria-label={caption === '' ? undefined : caption}
    data-testid={`${testId}-oversize`}
  >
    {caption !== '' && <strong>{caption}: </strong>}
    {message}
  </Alert>
);

export const ReportTable: React.FC<{ table: ReportTableModel; testId: string; caption: string }> = ({
  table,
  testId,
  caption,
}) => {
  const budget = measureReportTable(table);
  if (budget.exceeded) {
    return <OversizeNotice caption={caption} testId={testId} message={reportBudgetMessage(budget, 'table')} />;
  }
  return (
    <TableContainer
      component={Paper}
      variant="outlined"
      tabIndex={0}
      role={caption === '' ? undefined : 'region'}
      aria-label={caption === '' ? undefined : caption}
      data-testid={`${testId}-table`}
    >
      <Table
        size="small"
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
            <TableRow key={String(row[table.columns[0]?.key ?? ''] ?? index)} data-testid={`${testId}-row-${String(index)}`}>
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
};
