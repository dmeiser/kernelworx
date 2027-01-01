/**
 * useCampaignOrders - the shared paginated customer-orders walker for the
 * campaign report surfaces (ReportsPage, CampaignSummaryPage).
 *
 * Walks every `nextToken` page of LIST_ORDERS_BY_CAMPAIGN to completion —
 * a cyclic token, a missing connection, or a GraphQL failure fails loudly
 * instead of silently truncating — and exposes the settled walk as ONE
 * atomic snapshot tied to the campaign it was walked for.
 *
 * Staleness contract: the return values are derived synchronously against
 * the CURRENT `campaignId` prop, never against state that may still belong
 * to a previous campaign. On the very first render with a non-null campaign
 * (before the effect fires) and the instant the campaign switches
 * (Back/Forward), the hook reports `{ orders: [], loading: true, error: null }`
 * — it never flashes a previous campaign's orders, an authoritative `$0.00`
 * summary, or a "No orders found" empty state under the wrong campaign.
 * A same-campaign re-walk (the `reloadToken` bump — the page's Refresh
 * action) keeps the previous orders on screen until the fresh walk replaces
 * them; a campaign switch drops them before the new walk starts.
 */

import React from 'react';
import type { ApolloClient } from '@apollo/client';
import { useApolloClient } from '@apollo/client/react';
import { LIST_ORDERS_BY_CAMPAIGN } from '../lib/graphql';
import type { GqlOrder } from '../types';

/** One page of the campaign's orders connection, as `listOrdersByCampaign` returns it. */
interface OrdersConnection {
  orders: GqlOrder[];
  nextToken?: string | null;
}

/** Accumulator for the paginated orders walk (cyclic-token detection included). */
interface OrdersWalkAccumulator {
  orders: GqlOrder[];
  seenTokens: Set<string>;
  nextToken: string | null;
}

const isNonEmptyToken = (token: string | null | undefined): token is string =>
  typeof token === 'string' && token !== '';

/** Merges one fetched orders page into the accumulator, rejecting cyclic tokens. */
function absorbOrdersPage(acc: OrdersWalkAccumulator, connection: OrdersConnection): void {
  acc.orders.push(...connection.orders);
  if (!isNonEmptyToken(connection.nextToken)) {
    acc.nextToken = null;
    return;
  }
  if (acc.seenTokens.has(connection.nextToken)) {
    throw new Error(`Cyclic orders pagination: "${connection.nextToken}"`);
  }
  acc.seenTokens.add(connection.nextToken);
  acc.nextToken = connection.nextToken;
}

/** Fetches one page of orders for a campaign. */
async function fetchOrdersPage(
  client: ApolloClient,
  campaignId: string,
  nextToken: string | null,
): Promise<OrdersConnection> {
  const variables = nextToken === null ? { campaignId } : { campaignId, nextToken };
  const result = await client.query<{ listOrdersByCampaign: OrdersConnection }>({
    query: LIST_ORDERS_BY_CAMPAIGN,
    variables,
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  if (result.error) {
    throw result.error;
  }
  const connection = result.data?.listOrdersByCampaign;
  if (connection === undefined) {
    throw new Error('Orders query returned no data');
  }
  return connection;
}

/** Walks every nextToken page of LIST_ORDERS_BY_CAMPAIGN without silently truncating. */
async function loadAllCampaignOrders(
  client: ApolloClient,
  campaignId: string,
  signal: AbortSignal,
): Promise<GqlOrder[]> {
  const acc: OrdersWalkAccumulator = { orders: [], seenTokens: new Set(), nextToken: null };
  do {
    const page = await fetchOrdersPage(client, campaignId, acc.nextToken);
    if (signal.aborted) {
      return acc.orders;
    }
    absorbOrdersPage(acc, page);
  } while (acc.nextToken !== null && !signal.aborted);
  return acc.orders;
}

/**
 * One campaign's orders snapshot: the campaign the walk belongs to, the
 * orders, the in-flight flag, and the failure. `forCampaignId` ties the
 * orders to the campaign they were walked for, so a stale previous-campaign
 * set can never reach the screen: a campaign switch drops the snapshot
 * before the new walk starts, and a same-campaign re-walk keeps the previous
 * (still valid) orders on screen until the fresh walk replaces them.
 */
interface CampaignOrdersState {
  forCampaignId: string | null;
  orders: GqlOrder[];
  loading: boolean;
  error: string | null;
}

/** Normalizes a walk failure to the user-facing message. */
const walkErrorMessage = (err: unknown): string =>
  err instanceof Error ? err.message : String(err);

/**
 * Starts the orders walk for one campaign and returns the effect cleanup.
 * The initial setState stamps `forCampaignId` and decides whether the
 * previous orders survive (same-campaign re-walk) or are dropped (campaign
 * switch / first load), so the catch handler below can keep `prev.orders`
 * unconditionally: a non-aborted walk always belongs to the current campaign.
 */
const startCampaignOrdersWalk = (
  client: ApolloClient,
  campaignId: string,
  setState: React.Dispatch<React.SetStateAction<CampaignOrdersState>>,
): (() => void) => {
  const controller = new AbortController();
  setState((prev) => ({
    forCampaignId: campaignId,
    // Same-campaign re-walk: keep the previous orders until the fresh walk
    // replaces them; campaign switch or first load: drop them so they can
    // never surface under the new campaign's URL.
    orders: prev.forCampaignId === campaignId ? prev.orders : [],
    loading: true,
    error: null,
  }));
  void loadAllCampaignOrders(client, campaignId, controller.signal)
    .then((orders) => {
      if (controller.signal.aborted) {
        return;
      }
      setState({ forCampaignId: campaignId, orders, loading: false, error: null });
    })
    .catch((err: unknown) => {
      if (controller.signal.aborted) {
        return;
      }
      // Not aborted, so this walk belongs to the CURRENT campaign: keep the
      // previous orders — the effect's empty set on a failed first load, the
      // still-valid set on a failed same-campaign re-walk.
      setState((prev) => ({
        forCampaignId: campaignId,
        orders: prev.orders,
        loading: false,
        error: walkErrorMessage(err),
      }));
    });
  return () => {
    controller.abort();
  };
};

/**
 * Derives the hook's return view synchronously against the CURRENT
 * campaignId: while the state still belongs to a previous campaign (first
 * render, or the render right after a Back/Forward switch), report the
 * neutral loading shape instead of the stale snapshot — never a previous
 * campaign's orders, an authoritative `$0.00` summary, or a "No orders
 * found" empty state under the wrong campaign.
 */
const deriveCampaignOrdersView = (
  state: CampaignOrdersState,
  campaignId: string | null,
): { orders: GqlOrder[]; loading: boolean; error: string | null } => {
  // A null campaignId's reset state carries forCampaignId null, so plain
  // equality already marks it current (and neutral: empty orders, no error).
  const isCurrent = state.forCampaignId === campaignId;
  return {
    orders: isCurrent ? state.orders : [],
    loading: isCurrent ? campaignId !== null && state.loading : true,
    error: isCurrent ? state.error : null,
  };
};

/**
 * Loads all paginated orders for a campaign, aborting stale walks and
 * surfacing errors. `reloadToken` re-runs the walk on demand (the page's
 * Refresh action) without remounting the component.
 */
export const useCampaignOrders = (campaignId: string | null, reloadToken = 0) => {
  const client = useApolloClient();
  const [state, setState] = React.useState<CampaignOrdersState>({
    forCampaignId: null,
    orders: [],
    // A non-null campaign starts in the loading state, so the very first
    // render (before the effect fires) never claims "no orders" or `$0.00`.
    loading: campaignId !== null,
    error: null,
  });

  React.useEffect(() => {
    if (campaignId === null) {
      setState({ forCampaignId: null, orders: [], loading: false, error: null });
      return;
    }
    return startCampaignOrdersWalk(client, campaignId, setState);
  }, [client, campaignId, reloadToken]);

  return deriveCampaignOrdersView(state, campaignId);
};