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

  it('prints no totals row for a table the assembler gave no totals', () => {
    render(<ReportTable table={{ ...TABLE, totals: [] }} testId="custody" caption="With Scout" />);

    expect(screen.queryByTestId('custody-totals')).toBeNull();
  });
});
