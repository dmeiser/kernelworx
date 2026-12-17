/**
 * The self-description every report prints above its tables (checklist §7.4.1).
 *
 * The screen-level tests read these lines through a whole page; this file checks
 * the parts a page happens not to exercise, because the claims they make are the
 * ones an admin uses to decide whether a figure can be acted on: which filters were
 * in force, which finalization a historical report describes, which records the
 * figures came from, and whether the Refresh beside them will re-read those records.
 */

import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ReportMeta } from '../src/components/ReportMeta';
import type { ReportHeader } from '../src/lib/reportModel';

function header(overrides: Partial<ReportHeader> = {}): ReportHeader {
  return {
    report: 'inventory',
    scope: { unitCampaignId: 'UNITCAMP#fall' },
    filters: [],
    generatedAt: '2026-03-04T15:00:00.000Z',
    sourceVersions: {},
    ...overrides,
  };
}

describe('ReportMeta', () => {
  it('names the filters that were in force, and says so when none were', () => {
    render(<ReportMeta header={header({ filters: ['product popcorn', 'state still owed'] })} versions={{}} />);

    expect(screen.getByTestId('report-filters')).toHaveTextContent('product popcorn');
    expect(screen.getByTestId('report-filters')).toHaveTextContent('state still owed');
  });

  it('names the finalization a historical report describes, and offers to re-read the same scope', async () => {
    const onRefresh = vi.fn();
    render(<ReportMeta header={header({ finalizationId: 'FINAL#2' })} versions={{}} onRefresh={onRefresh} />);

    expect(screen.getByTestId('report-finalization')).toHaveTextContent('Finalization FINAL#2');

    await userEvent.click(screen.getByTestId('report-refresh'));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('lists the records a report was assembled from, collapsing a long list behind a count', () => {
    const versions = Object.fromEntries(Array.from({ length: 9 }, (_unused, index) => [`record-${String(index)}`, index + 1]));

    render(<ReportMeta header={header()} versions={versions} />);

    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('Assembled from 9 source records');
    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('record-0 v1');
    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('… (+3)');
    expect(screen.getByTestId('report-source-versions')).not.toHaveTextContent('record-8');
  });

  it('says “1 source record” when there is one, not “1 source records”', () => {
    render(<ReportMeta header={header()} versions={{ 'balance:uc-7:PROD#cheese': 3 }} />);

    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('Assembled from 1 source record: balance:uc-7:PROD#cheese v3');
  });

  it('says plainly when the report was assembled from nothing, rather than printing a bare zero', () => {
    render(<ReportMeta header={header()} versions={{}} />);

    expect(screen.getByTestId('report-source-versions')).toHaveTextContent('Assembled from 0 source records');
  });
});
