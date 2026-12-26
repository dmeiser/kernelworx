
import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useReportArtifacts } from '../src/hooks/useReportArtifacts';
import {
  assembleReport,
  REPORT_MAX_ROWS,
  type ReportColumn,
  type ReportEnvelope,
  type ReportHeader,
} from '../src/lib/reportModel';
import { csvFileName } from '../src/lib/reportCsv';
import { xlsxFileName } from '../src/lib/reportXlsx';

const workbook = vi.hoisted(() => {
  const holder: { gate: Promise<void>; release: () => void } = { gate: Promise.resolve(), release: () => undefined };
  return holder;
});
vi.mock('../src/lib/reportXlsx', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/reportXlsx')>();
  return {
    ...actual,
    buildWorkbookBytes: async () => {
      await workbook.gate;
      return actual.buildWorkbookBytes({
        header: { report: 'unit-seller', scope: {}, filters: [], generatedAt: '2026-12-16T04:00:00.000Z', sourceVersions: {} },
        table: { columns: [], rows: [], totals: [] },
      });
    },
  };
});

const COLUMNS: readonly ReportColumn[] = [{ key: 'seller', label: 'Seller', kind: 'id' }];

const HEADER: ReportHeader = {
  report: 'unit-seller',
  scope: { unitId: 'unit-7', unitCampaignId: 'uc-7' },
  filters: [],
  generatedAt: '2026-12-16T04:00:00.000Z',
  sourceVersions: {},
};

function report(): ReportEnvelope {
  return assembleReport(HEADER, { columns: COLUMNS, rows: [{ seller: 'Ada' }], totals: [] });
}

const source = { report };

let downloads: string[] = [];

beforeEach(() => {
  workbook.gate = Promise.resolve();
  workbook.release = () => undefined;
  downloads = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push(this.download);
  });
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => 'blob:kernelworx');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('the generation state (§7.4.3)', () => {
  it('starts nothing when the screen has no assembled report', async () => {
    const { result } = renderHook(() => useReportArtifacts({}));

    await act(async () => {
      await result.current.generate('csv');
    });

    expect(result.current.state.phase).toBe('idle');
    expect(downloads).toHaveLength(0);
  });

  it('writes the file the reader asked for, under its local name', async () => {
    const { result } = renderHook(() => useReportArtifacts({ header: HEADER, source }));

    await act(async () => {
      await result.current.generate('csv');
    });

    expect(downloads).toEqual([csvFileName(HEADER)]);
    expect(result.current.state).toMatchObject({ phase: 'written', fileName: csvFileName(HEADER) });
  });

  it('ignores a second request while a file is still being written', async () => {
    let release: () => void = () => undefined;
    workbook.gate = new Promise<void>((resolve) => {
      release = () => resolve();
    });
    workbook.release = release;
    const { result } = renderHook(() => useReportArtifacts({ header: HEADER, source }));

    await act(async () => {
      void result.current.generate('xlsx');
    });
    expect(result.current.state.phase).toBe('writing');
    await act(async () => {
      await result.current.generate('csv');
    });
    workbook.release();

    await waitFor(() => expect(result.current.state.phase).toBe('written'), { timeout: 3000 });
    expect(downloads).toEqual([xlsxFileName(HEADER)]);
  });

  it('stops a generation when the screen goes away, and writes no file after', async () => {
    let release: () => void = () => undefined;
    workbook.gate = new Promise<void>((resolve) => {
      release = () => resolve();
    });
    workbook.release = release;
    const { result, unmount } = renderHook(() => useReportArtifacts({ header: HEADER, source }));

    await act(async () => {
      void result.current.generate('xlsx');
    });
    unmount();
    workbook.release();
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(downloads).toHaveLength(0);
  });

  it('stops a file still being built when the screen moves to another report', async () => {
    let release: () => void = () => undefined;
    workbook.gate = new Promise<void>((resolve) => {
      release = () => resolve();
    });
    workbook.release = release;
    const { result, rerender } = renderHook(({ header }: { header: ReportHeader }) => useReportArtifacts({ header, source }), {
      initialProps: { header: HEADER },
    });

    await act(async () => {
      void result.current.generate('xlsx');
    });
    expect(result.current.state.phase).toBe('writing');

    rerender({ header: { ...HEADER, generatedAt: '2026-12-16T05:00:00.000Z' } });
    workbook.release();
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(downloads).toHaveLength(0);
    expect(result.current.state.phase).toBe('idle');
  });

  it('gives the controls back to the reader when a generation is cancelled', async () => {
    let release: () => void = () => undefined;
    workbook.gate = new Promise<void>((resolve) => {
      release = () => resolve();
    });
    workbook.release = release;
    const { result } = renderHook(() => useReportArtifacts({ header: HEADER, source }));

    await act(async () => {
      void result.current.generate('xlsx');
    });
    act(() => result.current.cancel());

    expect(result.current.state).toMatchObject({ phase: 'failed', message: 'The download was cancelled.', retryable: true });

    workbook.release();
    await act(async () => {
      await result.current.generate('csv');
    });

    expect(downloads).toEqual([csvFileName(HEADER)]);
    expect(result.current.state.phase).toBe('written');
  });

  it('has nothing to stop when no control is running', async () => {
    const { result } = renderHook(() => useReportArtifacts({ header: HEADER, source }));

    act(() => result.current.cancel());

    expect(result.current.state.phase).toBe('idle');
    expect(downloads).toHaveLength(0);
  });

  it('reports a failed write in the writer’s words, and says whether to retry', async () => {
    const { result } = renderHook(() =>
      useReportArtifacts({ header: HEADER, source: { report: () => ({ header: HEADER, table: { columns: [], rows: [], totals: [] } }) } }),
    );

    await act(async () => {
      await result.current.generate('ics');
    });

    expect(result.current.state.phase).toBe('failed');
    expect(result.current.state.message).toContain('no selected signup');
    expect(result.current.state.retryable).toBe(true);
    expect(result.current.state.oversize).toBe(false);
  });

  it('flags an oversize CSV failure structurally so controls do not repeat the guidance', async () => {
    const oversized = assembleReport(HEADER, {
      columns: COLUMNS,
      rows: Array.from({ length: REPORT_MAX_ROWS + 1 }, () => ({ seller: 'Ada' })),
      totals: [],
    });
    const { result } = renderHook(() => useReportArtifacts({ header: HEADER, source: { report: () => oversized } }));

    await act(async () => {
      await result.current.generate('csv');
    });

    expect(result.current.state.phase).toBe('failed');
    expect(result.current.state.oversize).toBe(true);
    expect(result.current.state.retryable).toBe(false);
    expect(result.current.state.message).toContain('Narrow the available filters');
    expect(downloads).toHaveLength(0);
  });
});
