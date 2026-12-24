import React, { useMemo, useState } from 'react';
import { useQuery } from '@apollo/client/react';
import { Alert, Box } from '@mui/material';
import { GET_UNIT_CAMPAIGN_CATALOG, LIST_UNIT_CAMPAIGN_ROSTER } from '../lib/graphql';
import { UNIT_PAGE_SIZE } from '../lib/units';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import type { GqlGetUnitCampaignCatalogQuery, GqlListUnitCampaignRosterQuery, GqlUnitCampaignMembershipFieldsFragment } from '../types/graphql-generated';

import { ORDER_NOTE, campaignOf } from './fulfillmentPanelModel';
import type { PendingAction, ProductNames, ScoutCampaign } from './fulfillmentPanelModel';
import { useFulfillmentWrites, useScoutOrders } from './useOrderFulfillment';
import { CampaignPicker, OrdersArea } from './FulfillmentOrderList';
import { PendingDialog } from './FulfillmentDialogs';

export const OrderFulfillmentPanel: React.FC<{ unitCampaignId: string }> = ({ unitCampaignId }) => {
  const roster = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, {
    variables: { unitCampaignId, page: { limit: UNIT_PAGE_SIZE } },
  });
  const catalog = useQuery<GqlGetUnitCampaignCatalogQuery>(GET_UNIT_CAMPAIGN_CATALOG, {
    variables: { unitCampaignId },
  });
  const completeRoster = useCompleteConnection<GqlUnitCampaignMembershipFieldsFragment>(
    roster.data?.unitCampaignRoster,
    {
      query: LIST_UNIT_CAMPAIGN_ROSTER,
      field: 'unitCampaignRoster',
      limit: UNIT_PAGE_SIZE,
      variables: { unitCampaignId },
    },
  );
  const campaigns = useMemo<ScoutCampaign[]>(
    () =>
      completeRoster.items.map((member) => ({
        campaignId: member.campaignId,
        profileId: member.profileId,
        scoutName: member.scoutName,
        campaignName: member.campaignName,
        scoutCampaignCatalogId: member.scoutCampaignCatalogId,
        status: member.status,
      })),
    [completeRoster.items],
  );

  const [campaignId, setCampaignId] = useState('');
  const orders = useScoutOrders(unitCampaignId, campaignId);
  const products = useMemo(() => catalog.data?.unitCampaignCatalog?.products ?? [], [catalog.data]);
  const catalogId = catalog.data?.unitCampaignCatalog?.catalogId;
  const names = useMemo<ProductNames>(
    () => new Map(products.map((product) => [product.productId, product.productName])),
    [products],
  );
  const writes = useFulfillmentWrites(orders.refresh);
  const [pending, setPending] = useState<PendingAction | null>(null);

  return (
    <Box sx={{ pt: 2 }}>
      <Alert severity="info" sx={{ mb: 2 }} data-testid="fulfillment-note">
        {ORDER_NOTE}
      </Alert>
      <CampaignPicker
        campaigns={campaigns}
        campaignId={campaignId}
        catalogId={catalogId}
        onChange={setCampaignId}
        onAskSale={() => setPending({ kind: 'sale' })}
      />
      <OrdersArea campaignId={campaignId} state={orders} names={names} onAsk={setPending} />
      <PendingDialog
        pending={pending}
        orders={orders.orders}
        ordersLoading={orders.loading}
        campaign={campaignOf(campaigns, campaignId)}
        products={products}
        names={names}
        writes={writes}
        onClose={() => setPending(null)}
      />
    </Box>
  );
};
