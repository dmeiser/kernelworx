import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { drainConnection, type ConnectionRead } from '../lib/units';

export type ConnectionQuery = ConnectionRead;

export interface ConnectionLike<T> {
  items?: readonly T[] | null;
  pageInfo?: { endCursor?: string | null; hasNextPage?: boolean | null } | null;
}

interface RestState<T> {
  source: ConnectionLike<T> | undefined;
  items: T[];
  loading: boolean;
  failed: boolean;
}

const EMPTY_ITEMS: readonly never[] = [];

const noRest = <T>(source?: ConnectionLike<T>): RestState<T> => ({
  source,
  items: [],
  loading: false,
  failed: false,
});

function continuationOf<T>(firstPage: ConnectionLike<T> | undefined): { cursor: string | null; more: boolean } {
  const info = firstPage?.pageInfo;
  if (!info || !info.hasNextPage) return { cursor: null, more: false };
  return { cursor: info.endCursor ?? null, more: true };
}

function visibleRest<T>(
  rest: RestState<T>,
  firstPage: ConnectionLike<T> | undefined,
  more: boolean,
  cursor: string | null,
): { items: readonly T[]; loadingRest: boolean; failedRest: boolean } {
  if (rest.source === firstPage) {
    return { items: rest.items, loadingRest: rest.loading, failedRest: rest.failed };
  }
  return { items: EMPTY_ITEMS, loadingRest: Boolean(more && cursor), failedRest: false };
}

export function useCompleteConnection<T>(
  firstPage: ConnectionLike<T> | undefined,
  read: ConnectionQuery,
): {
  items: T[];
  loadingRest: boolean;
  failedRest: boolean;
  retry: () => void;
  refresh: (refetchFirstPage: () => Promise<unknown>) => Promise<void>;
} {
  const client = useApolloClient();
  const [rest, setRest] = useState<RestState<T>>(noRest);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((previous) => previous + 1), []);
  const refresh = useCallback(
    async (refetchFirstPage: () => Promise<unknown>) => {
      try {
        await refetchFirstPage();
      } finally {
        retry();
      }
    },
    [retry],
  );

  const readRef = useRef(read);
  useEffect(() => {
    readRef.current = read;
  }, [read]);

  const { cursor, more } = continuationOf(firstPage);

  useEffect(() => {
    if (!more) {
      setRest(noRest(firstPage));
      return;
    }
    if (!cursor) {
      setRest({ source: firstPage, items: [], loading: false, failed: true });
      return;
    }
    const controller = new AbortController();
    setRest({ source: firstPage, items: [], loading: true, failed: false });
    void drainConnection<T>(client, readRef.current, cursor, controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) setRest({ source: firstPage, items, loading: false, failed: false });
      })
      .catch(() => {
        if (!controller.signal.aborted) setRest({ source: firstPage, items: [], loading: false, failed: true });
      });
    return () => {
      controller.abort();
    };
  }, [client, firstPage, cursor, more, attempt]);

  const firstItems = firstPage?.items;
  const visible = visibleRest(rest, firstPage, more, cursor);
  const items = useMemo(
    () => [...(firstItems ?? []), ...visible.items],
    [firstItems, visible.items],
  );
  return { items, loadingRest: visible.loadingRest, failedRest: visible.failedRest, retry, refresh };
}
