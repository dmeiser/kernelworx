/**
 * An assembled table on the screen (checklist §7.4.1).
 *
 * The screen and the file are not allowed to be two arithmetic stories, and this
 * component is where that either holds or breaks: it renders the assembler's rows
 * and totals through the same formatter the CSV and the workbook use, and it never
 * adds a figure of its own. A total row that silently appeared on a table with no
 * totals would read as "nothing", which is worse than no row at all.
 */

import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ReportTable } from '../src/components/ReportTable';
import type { ReportTable as ReportTableModel } from '../src/lib/reportModel';

const TABLE: ReportTableModel = {
  columns: [
    { key: 'buyerName', label: 'Buyer', kind: 'text' },
    { key: 'remainingQty', label: 'Still owed', kind: 'qty' },
    { key: 'valueCents', label: 'Value', kind: 'cents' },
  ],
  rows: [
    { buyerName: 'Rosa Buyer', remainingQty: 4, valueCents: 4000 },
    { buyerName: 'Ivo Buyer', remainingQty: null, valueCents: 0 },
  ],
  totals: [
    { key: 'remainingQty', label: 'Still owed', kind: 'qty', value: 4 },
    { key: 'valueCents', label: 'Value', kind: 'cents', value: 4000 },
  ],
};

describe('ReportTable', () => {
  it('renders no stray text above the table', () => {
    // A `//` comment left inside the JSX children is not a comment: it renders as text,
    // above every report table in the app, in the accessibility tree as well.
    render(<ReportTable table={TABLE} testId="inventory" caption="Stock" />);

    expect(document.body.textContent).not.toMatch(/\/\/|Styled through/);
    expect(screen.getByTestId('inventory-table').firstElementChild?.tagName).toBe('TABLE');
  });

  it('renders every cell through the report formatters, so a screen cell and a CSV cell agree', () => {
    render(<ReportTable table={TABLE} testId="weowe" caption="We Owe obligations" />);

    expect(screen.getByRole('table', { name: 'We Owe obligations' })).toBeInTheDocument();
    expect(screen.getByTestId('weowe-cell-valueCents-0')).toHaveTextContent('$40.00');
    // A null cell is empty, never a zero: an absent figure and a zero figure are
    // different claims about the campaign.
    expect(screen.getByTestId('weowe-cell-remainingQty-1')).toHaveTextContent('');
  });

  it('reads its totals off the assembler’s totals row, keyed so a check can name one figure', () => {
    render(<ReportTable table={TABLE} testId="weowe" caption="We Owe obligations" />);

    expect(screen.getByTestId('weowe-total-remainingQty')).toHaveTextContent('4');
    expect(screen.getByTestId('weowe-total-valueCents')).toHaveTextContent('$40.00');
    // The leading column carries the row's label because no total was named for it.
    expect(screen.getByTestId('weowe-totals')).toHaveTextContent('Total');
  });

  it('names the table where the reader can see it, not only to a screen reader', () => {
    // A report screen stacks several tables on one page. With the caption kept as an
    // accessible name only, every one of them is unlabeled on the page, and the CSV and
    // workbook the reader downloads name the same tables the screen never showed.
    render(<ReportTable table={TABLE} testId="weowe" caption="We Owe obligations" />);

    expect(screen.getByText('We Owe obligations')).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'We Owe obligations' })).toBeInTheDocument();
  });

  it('puts its totals in a table footer, not in a row of the body', () => {
    // Cells outside a footer element are markup the browser repairs on its own, and the
    // footer is what tells a reader — and a screen reader — these figures are the
    // table's totals rather than one more row of data.
    render(<ReportTable table={TABLE} testId="weowe" caption="We Owe obligations" />);

    expect(document.querySelector('table > tfoot > tr > td')).not.toBeNull();
    expect(document.querySelectorAll('tbody > tr')).toHaveLength(2);
  });

  it('keys a row by position when its leading cell is empty', () => {
    // A report can legitimately print a row whose first column is blank. React needs a
    // stable key, and two rows keyed by an empty string would let one row’s cells render
    // inside another row.
    render(
      <ReportTable
        table={{ ...TABLE, rows: [{ seller: null, remainingQty: 1, valueCents: 100 }, { seller: null, remainingQty: 2, valueCents: 200 }] }}
        testId="blank"
        caption="Blank leaders"
      />,
    );

    expect(document.querySelectorAll('[data-testid^="blank-row-"]')).toHaveLength(2);
    expect(screen.getByTestId('blank-cell-remainingQty-1')).toHaveTextContent('2');
  });

  it('prints no totals row for a table the assembler gave no totals', () => {
    render(<ReportTable table={{ ...TABLE, totals: [] }} testId="custody" caption="With Scout" />);

    expect(screen.queryByTestId('custody-totals')).toBeNull();
  });
});
