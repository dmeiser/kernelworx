import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { drainConnection, type ConnectionRead } from '../lib/units';

export type ConnectionQuery = ConnectionRead;

export interface ConnectionLike<T> {
  items?: readonly T[] | null;
  pageInfo?: { endCursor?: string | null; hasNextPage?: boolean | null } | null;
}

interface RestState<T> {
  items: T[];
  loading: boolean;
  failed: boolean;
}

const noRest = <T>(): RestState<T> => ({ items: [], loading: false, failed: false });

function continuationOf<T>(firstPage: ConnectionLike<T> | undefined): { cursor: string | null; more: boolean } {
  const info = firstPage?.pageInfo;
  if (!info || !info.hasNextPage) return { cursor: null, more: false };
  return { cursor: info.endCursor ?? null, more: true };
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
      setRest(noRest());
      return;
    }
    if (!cursor) {
      setRest({ items: [], loading: false, failed: true });
      return;
    }
    const controller = new AbortController();
    setRest({ items: [], loading: true, failed: false });
    void drainConnection<T>(client, readRef.current, cursor, controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) setRest({ items, loading: false, failed: false });
      })
      .catch(() => {
        if (!controller.signal.aborted) setRest({ items: [], loading: false, failed: true });
      });
    return () => {
      controller.abort();
    };
  }, [client, firstPage, cursor, more, attempt]);

  const firstItems = firstPage?.items;
  const items = useMemo(
    () => [...(firstItems ?? []), ...rest.items],
    [firstItems, rest.items],
  );
  return { items, loadingRest: rest.loading, failedRest: rest.failed, retry, refresh };
}
