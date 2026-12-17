/**
 * The report screen's own state machine (checklist §7.4.1).
 *
 * The page tests reach these states through mocked responses, which makes the
 * moments where a cancel or a failure lands a matter of timing. This file drives the
 * hook with a client it controls, so the interesting moments — a cancel that lands
 * while a page is in flight, a screen that is not ready to walk yet, a walk that is
 * asked for again after it failed — happen exactly when the test says they do.
 */

import { describe, expect, it } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { gql } from '@apollo/client';
import type { ApolloClient } from '@apollo/client';
import { useReportScreen, type UseReportScreenInput } from '../src/hooks/useReportScreen';
import { reportRead, type ReportRead, type ReportWalkResult } from '../src/lib/reportScreen';

const QUERY = gql`
  query Walking($page: PageInput) {
    conn {
      items {
        unitCampaignId
        productId
        version
      }
      pageInfo {
        endCursor
        hasNextPage
      }
    }
  }
`;

const ROW = { unitCampaignId: 'UNITCAMP-fall', productId: 'PROD#cheese', version: 3 };

/** One connection page, in the shape a read answers with. */
function page(items: readonly unknown[], nextCursor: string | null = null) {
  return { items, pageInfo: { endCursor: nextCursor, hasNextPage: nextCursor !== null } };
}

/**
 * A client the test answers.
 *
 * Every request stays pending until the test settles it, which is the only way to
 * put a cancel, a re-render, or a second page at an exact point in a walk.
 */
class WalkingClient {
  readonly pending: { resolve: (value: unknown) => void; reject: (error: Error) => void }[] = [];
  /** When set, every request answers with this failure — a read that is down, not a page that was lost. */
  failing: string | null = null;

  query(): Promise<unknown> {
    if (this.failing !== null) return Promise.reject(new Error(this.failing));
    return new Promise((resolve, reject) => {
      this.pending.push({ resolve, reject });
    });
  }

  /** Answer the oldest open request with one page. */
  settle(items: readonly unknown[] = [ROW], nextCursor: string | null = null): void {
    const open = this.pending.shift();
    if (!open) throw new Error('no walk request is open');
    open.resolve({ data: { conn: page(items, nextCursor) } });
  }

  /** Go down: every open request fails, and so does every request after it. */
  startFailing(message: string): void {
    this.failing = message;
    this.failAll(message);
  }

  /** Fail every open request, which is what a page that will not come back looks like. */
  failAll(message: string): void {
    const open = this.pending.splice(0, this.pending.length);
    for (const request of open) request.reject(new Error(message));
  }

  get open(): number {
    return this.pending.length;
  }
}

const READS: ReportRead[] = [
  reportRead<{ unitCampaignId: string; productId: string; version: number }>({
    label: 'Stock balances',
    query: QUERY,
    field: 'conn',
    variables: { unitCampaignId: 'UNITCAMP-fall' },
  }),
];

interface ScreenArgs {
  client: WalkingClient;
  enabled?: boolean;
  walkKey?: string;
  assemble?: UseReportScreenInput<{ report: string; rows: number }>['assemble'];
}

function renderScreen({ client, enabled, walkKey = 'UNITCAMP-fall', assemble }: ScreenArgs) {
  return renderHook(() =>
    useReportScreen<{ report: string; rows: number }>({
      client: client as unknown as ApolloClient,
      scope: { unitCampaignId: 'UNITCAMP-fall' },
      reads: READS,
      walkKey,
      ...(enabled === undefined ? {} : { enabled }),
      ...(assemble === undefined ? { assemble: (walk: ReportWalkResult) => ({ report: 'inventory', rows: walk.reads[0].rows.length }) } : { assemble }),
    }),
  );
}

describe('useReportScreen', () => {
  it('says where the walk is, page by page, and then what it assembled', async () => {
    const client = new WalkingClient();
    const { result } = renderScreen({ client });

    expect(result.current.state.phase).toBe('loading');
    expect(client.open).toBe(1);

    act(() => client.settle([ROW], 'next-2'));
    await waitFor(() => expect(result.current.state.progress).toMatchObject({ label: 'Stock balances', pages: 1, rows: 1 }));

    act(() => client.settle([{ ...ROW, productId: 'PROD#caramel', version: 1 }]));
    await waitFor(() => expect(result.current.state.report).toEqual({ report: 'inventory', rows: 2 }));
    expect(result.current.state.versions).toEqual({});
  });

  it('stops, and says so, when a cancel lands while a page is in flight', async () => {
    const client = new WalkingClient();
    const { result } = renderScreen({ client });

    act(() => result.current.cancel?.());
    // The walk notices the cancel when the request settles, because the page that
    // arrived after a cancel is not kept — it is the reason the walk stops.
    act(() => client.settle([ROW]));

    await waitFor(() => expect(result.current.state.phase).toBe('cancelled'));
    expect(result.current.state.message).toBe('The report was cancelled.');
    expect(result.current.state.report).toBeUndefined();
  });

  it('does not walk a scope the screen is not ready to read yet', () => {
    const client = new WalkingClient();
    const { result } = renderScreen({ client, enabled: false });

    expect(client.open).toBe(0);
    expect(result.current.state.phase).toBe('loading');
  });

  it('walks again when the same question is asked a second time', async () => {
    const client = new WalkingClient();
    const { result } = renderScreen({ client });

    client.startFailing('the network went away');
    await waitFor(() => expect(result.current.state.phase).toBe('failed'), { timeout: 10000 });
    expect(result.current.state.message).toContain('the network went away');
    expect(client.open).toBe(0);

    client.failing = null;
    act(() => result.current.reload());
    await waitFor(() => expect(client.open).toBeGreaterThan(0));
    act(() => client.settle([ROW]));

    await waitFor(() => expect(result.current.state.report).toEqual({ report: 'inventory', rows: 1 }));
  });

  it('says what it was, when the walk stopped for a reason with no message', async () => {
    const client = new WalkingClient();
    const { result } = renderHook(() =>
      useReportScreen<{ report: string }>({
        client: client as unknown as ApolloClient,
        scope: { unitCampaignId: 'UNITCAMP-fall' },
        reads: READS,
        walkKey: 'UNITCAMP-fall',
        assemble: () => {
          throw 'a thing that is not an Error';
        },
      }),
    );

    act(() => client.settle([ROW]));
    await waitFor(() => expect(result.current.state.phase).toBe('failed'));
    expect(result.current.state.message).toBe('a thing that is not an Error');
  });

  it('calls a cancel that lands in the assembler its own reads make a cancel, not a failure', async () => {
    // The walk's own abort is a ReportLoadError, but a follow-up read an assembler runs
    // rejects with the transport's abort text ("This operation was aborted"). Shown as a
    // failure, that is raw transport wording plus a Retry prompt for a read the reader
    // asked to stop; the hook checks the signal, so every shape of cancel lands neutral.
    const client = new WalkingClient();
    let gate: { resolve: () => void; reject: (error: Error) => void } | undefined;
    const { result } = renderScreen({
      client,
      assemble: async (walk, _generatedAt, signal) => {
        await new Promise<void>((resolve, reject) => {
          gate = { resolve, reject };
        });
        if (signal?.aborted === true) throw new Error('This operation was aborted');
        return { report: 'inventory', rows: walk.reads[0].rows.length };
      },
    });

    act(() => client.settle([ROW]));
    await waitFor(() => expect(gate).toBeDefined());

    act(() => result.current.cancel?.());
    act(() => gate?.reject(new Error('This operation was aborted')));

    await waitFor(() => expect(result.current.state.phase).toBe('cancelled'));
    expect(result.current.state.message).toBe('The report was cancelled.');
    expect(result.current.state.report).toBeUndefined();
  });

  it('stops a walk already in flight when the screen stops being ready to answer it', async () => {
    // A page whose name reads went back into flight flips `enabled` false mid-walk. The
    // walk that was running is over a question the page no longer asks: finishing it would
    // show a report the controls offer no way to stop, because the walk is not owned.
    const client = new WalkingClient();
    const { result, rerender } = renderHook(
      ({ enabled }: { enabled: boolean }) =>
        useReportScreen<{ report: string; rows: number }>({
          client: client as unknown as ApolloClient,
          scope: { unitCampaignId: 'UNITCAMP-fall' },
          reads: READS,
          walkKey: 'UNITCAMP-fall',
          enabled,
          assemble: (walk: ReportWalkResult) => ({ report: 'inventory', rows: walk.reads[0].rows.length }),
        }),
      { initialProps: { enabled: true } },
    );

    expect(client.open).toBe(1);
    rerender({ enabled: false });
    act(() => client.settle([ROW]));

    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(result.current.state.report).toBeUndefined();
    expect(result.current.state.phase).not.toBe('ready');
  });

  it('gives up the progress it was showing when the screen stops being ready', async () => {
    // Aborting the walk is half of it. A `loading` state with progress figures from the
    // question the page stopped asking would keep a live-looking Stop control on screen
    // over a walk nobody owns, and the figures would read as current work.
    const client = new WalkingClient();
    const { result, rerender } = renderHook(
      ({ enabled }: { enabled: boolean }) =>
        useReportScreen<{ report: string; rows: number }>({
          client: client as unknown as ApolloClient,
          scope: { unitCampaignId: 'UNITCAMP-fall' },
          reads: READS,
          walkKey: 'UNITCAMP-fall',
          enabled,
          assemble: (walk: ReportWalkResult) => ({ report: 'inventory', rows: walk.reads[0].rows.length }),
        }),
      { initialProps: { enabled: true } },
    );

    // A walk that is actually mid-flight, so the screen has progress on it.
    act(() => client.settle([ROW], 'cursor-2'));
    await waitFor(() => expect(result.current.state.progress).toBeDefined());

    // A Stop control is offered only while a walk is owned.
    expect(result.current.cancel).toBeInstanceOf(Function);

    rerender({ enabled: false });

    expect(result.current.state).toEqual({ phase: 'loading' });
    expect(result.current.cancel).toBeUndefined();
  });

  it('re-walks when the filters change, and does not re-walk on a plain re-render', async () => {
    const client = new WalkingClient();
    const { result, rerender } = renderScreen({ client });
    await waitFor(() => expect(client.open).toBe(1));

    rerender();
    expect(client.open).toBe(1);

    act(() => result.current.cancel?.());
    act(() => client.settle([ROW]));
    await waitFor(() => expect(result.current.state.phase).toBe('cancelled'));

    rerender();
    // `walkKey` is the identity of the question; changing it asks a new one.
    const next = renderScreen({ client, walkKey: 'UNITCAMP-fall|product PROD#cheese' });
    await waitFor(() => expect(next.result.current.state.phase).toBe('loading'));
    expect(client.open).toBe(1);
  });
});
