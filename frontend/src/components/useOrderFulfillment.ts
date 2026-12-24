import { useCallback, useEffect, useRef, useState } from 'react';
import { useApolloClient, useMutation } from '@apollo/client/react';
import { FULFILL_INDIVIDUAL_ORDER_LINE, RECORD_CUSTODY_SALE, REVERSE_INDIVIDUAL_ORDER_FULFILLMENT } from '../lib/graphql';
import { describeInventoryFailure, fetchUnitScoutCampaignOrders } from '../lib/inventory';
import type { UnitOrderRow } from '../lib/inventory';
import { createWriteIntent, refreshQuery } from '../lib/units';
import type { GqlOrderFulfillmentSource } from '../types/graphql-generated';

import { custodySaleInput } from './fulfillmentPanelModel';
import type { OrderLine, SaleDraft, ScoutCampaign } from './fulfillmentPanelModel';

export function useScoutOrders(unitCampaignId: string, campaignId: string) {
  const client = useApolloClient();
  const [state, setState] = useState<{ orders: UnitOrderRow[]; loading: boolean; failed: boolean }>({
    orders: [],
    loading: false,
    failed: false,
  });
  const live = useRef<{ done: Promise<void> } | null>(null);

  const refresh = useCallback((): Promise<void> => {
    if (!campaignId) {
      setState({ orders: [], loading: false, failed: false });
      return Promise.resolve();
    }
    setState((previous) => ({ orders: previous.orders, loading: true, failed: false }));
    const done = fetchUnitScoutCampaignOrders(client, unitCampaignId, campaignId)
      .then((orders) => {
        if (live.current?.done === done) setState({ orders, loading: false, failed: false });
      })
      .catch(() => {
        if (live.current?.done === done) setState({ orders: [], loading: false, failed: true });
      });
    live.current = { done };
    return done;
  }, [client, unitCampaignId, campaignId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  return { ...state, refresh };
}

export function useFulfillmentWrites(refreshOrders: () => Promise<void>) {
  const [createSale] = useMutation(RECORD_CUSTODY_SALE);
  const [fulfillLine] = useMutation(FULFILL_INDIVIDUAL_ORDER_LINE);
  const [reverseFulfillment] = useMutation(REVERSE_INDIVIDUAL_ORDER_FULFILLMENT);
  const intent = useRef(createWriteIntent());

  const send = async (mutation: typeof createSale, body: Record<string, unknown>, fallback: string) => {
    try {
      const isSale = body.fulfillmentMode !== undefined;
      const input = isSale
        ? { ...body, idempotencyKey: intent.current.keyFor(body) }
        : { ...body, idempotency: { idempotencyKey: intent.current.keyFor(body) } };
      await mutation({ variables: { input } });
    } catch (failure) {
      await refreshQuery(refreshOrders);
      throw new Error(describeInventoryFailure(failure, fallback), { cause: failure });
    }
    intent.current.reset();
    await refreshQuery(refreshOrders);
  };

  return {
    sale: (campaign: ScoutCampaign, orderDraft: SaleDraft) =>
      send(createSale, custodySaleInput(campaign, orderDraft), 'The sale could not be recorded.'),
    fulfill: (
      order: UnitOrderRow,
      line: OrderLine,
      version: number,
      quantity: number,
      source: GqlOrderFulfillmentSource,
    ) =>
      send(
        fulfillLine,
        {
          orderId: order.orderId,
          lineItemId: line.lineItemId as string,
          quantity,
          source,
          fulfillmentVersion: { expectedVersion: version },
        },
        'The line could not be fulfilled.',
      ),
    reverse: (order: UnitOrderRow, fulfillmentId: string, version: number) =>
      send(
        reverseFulfillment,
        { orderId: order.orderId, fulfillmentId, fulfillmentVersion: { expectedVersion: version } },
        'The fulfillment could not be reversed.',
      ),
  };
}
