import { useCallback, useEffect, useState } from 'react';
import type { ApolloClient } from '@apollo/client';
import { useApolloClient } from '@apollo/client/react';
import { LIST_ORDERS_BY_CAMPAIGN } from '../lib/graphql';
import { assertSharedCampaignsReadable } from '../lib/sharedCampaignAccessRecheck';
import { tokenConnectionFetcher } from '../lib/tokenConnection';
import { REPORT_MAX_PAGE_SIZE, loadReportDataset } from '../lib/reportLoader';
import type { GqlOrder } from '../types';

interface OrdersState {
  campaignId: string;
  orders: GqlOrder[];
  loading: boolean;
  error: Error | null;
}

const emptyState = (campaignId: string, loading: boolean): OrdersState => ({
  campaignId,
  orders: [],
  loading,
  error: null,
});

const toError = (caught: unknown): Error => (caught instanceof Error ? caught : new Error(String(caught)));

const selectOrdersState = (state: OrdersState, campaignId: string) => {
  if (!campaignId) return { orders: [] as GqlOrder[], loading: false, error: null as Error | null };
  if (state.campaignId !== campaignId) {
    return { orders: [] as GqlOrder[], loading: true, error: null as Error | null };
  }
  return { orders: state.orders, loading: state.loading, error: state.error };
};

async function drainCampaignOrders(
  client: ApolloClient,
  campaignId: string,
  profileId: string,
  signal: AbortSignal,
): Promise<GqlOrder[]> {
  const fetchPage = tokenConnectionFetcher<GqlOrder>({
    client,
    query: LIST_ORDERS_BY_CAMPAIGN,
    rootField: 'listOrdersByCampaign',
    rowsField: 'orders',
    variables: { campaignId },
    signal,
  });
  const dataset = await loadReportDataset(fetchPage, {
    limit: REPORT_MAX_PAGE_SIZE,
    signal,
    identity: (order) => order.orderId,
    // Single attempt per page so failed pages surface immediately without silent retries.
    retry: { attempts: 1 },
  });
  // `listOrdersByCampaign` returns an empty terminal page instead of an error when
  // authorization is revoked mid-walk; recheck via strongly consistent `getCampaign`.
  await assertSharedCampaignsReadable(client, [{ campaignId, profileId }], signal);
  return dataset.rows;
}

/**
 * Drains every page of `LIST_ORDERS_BY_CAMPAIGN` for a campaign via the shared
 * `tokenConnectionFetcher` + `loadReportDataset` helpers and verifies read access
 * before publishing rows.
 */
export function useCampaignOrders(
  dbCampaignId: string | null | undefined,
  dbProfileId?: string | null | undefined,
): {
  orders: GqlOrder[];
  loading: boolean;
  error: Error | null;
  refetch: () => void;
} {
  const campaignId = dbCampaignId ?? '';
  const profileId = dbProfileId ?? '';
  const client = useApolloClient();
  const [refreshCount, setRefreshCount] = useState(0);
  const [state, setState] = useState<OrdersState>(() => emptyState(campaignId, Boolean(campaignId)));

  const refetch = useCallback(() => {
    setRefreshCount((count) => count + 1);
  }, []);

  useEffect(() => {
    if (!campaignId) {
      setState(emptyState('', false));
      return;
    }
    const controller = new AbortController();
    setState((prev) => (prev.campaignId === campaignId ? prev : emptyState(campaignId, true)));
    void drainCampaignOrders(client, campaignId, profileId, controller.signal)
      .then((orders) => {
        if (!controller.signal.aborted) {
          setState({ campaignId, orders, loading: false, error: null });
        }
      })
      .catch((caught: unknown) => {
        if (!controller.signal.aborted) {
          setState({ campaignId, orders: [], loading: false, error: toError(caught) });
        }
      });
    return () => {
      controller.abort();
    };
  }, [client, campaignId, profileId, refreshCount]);

  return { ...selectOrdersState(state, campaignId), refetch };
}
