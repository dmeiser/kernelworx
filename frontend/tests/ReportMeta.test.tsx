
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

  it('shows Last updated and never dumps internal version keys, even when versions are supplied', () => {
    const versions = Object.fromEntries(Array.from({ length: 9 }, (_unused, index) => [`record-${String(index)}`, index + 1]));

    render(<ReportMeta header={header()} versions={versions} />);

    expect(screen.getByTestId('report-generated-at')).toHaveTextContent('Last updated 2026-03-04T15:00:00.000Z');
    expect(screen.getByTestId('report-meta')).not.toHaveTextContent('record-0');
    expect(screen.getByTestId('report-meta')).not.toHaveTextContent('Assembled from');
    expect(screen.queryByTestId('report-source-versions')).toBeNull();
  });

  it('hides raw partition-key version vectors from the rendered metadata', () => {
    render(<ReportMeta header={header()} versions={{ 'balance:uc-7:PROD#cheese': 3 }} />);

    expect(screen.getByTestId('report-meta')).not.toHaveTextContent('balance:uc-7:PROD#cheese');
    expect(screen.getByTestId('report-meta')).toHaveTextContent('Last updated');
  });

  it('renders plain scope and filter fallbacks without scope jargon', () => {
    render(<ReportMeta header={header({ scope: {} })} />);

    expect(screen.getByTestId('report-scope')).not.toHaveTextContent('No scope named');
    expect(screen.getByTestId('report-filters')).toHaveTextContent('No filters applied');
    expect(screen.getByTestId('report-filters')).not.toHaveTextContent('scope');
  });
});
