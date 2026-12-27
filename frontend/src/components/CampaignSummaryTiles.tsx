/**
 * CampaignSummaryTiles - Summary statistics tiles for a campaign
 *
 * Displays key metrics:
 * - Total Orders
 * - Total Sales
 * - Unique Customers
 */

import React from 'react';
import { useQuery } from '@apollo/client/react';
import { Box, Grid, Paper, Typography, Stack } from '@mui/material';
import { ShoppingCart, AttachMoney, People, Inventory2 } from '@mui/icons-material';
import { LoadingState } from './LoadingState';
import { ErrorAlert } from './ErrorAlert';
import { LIST_ORDERS_BY_CAMPAIGN } from '../lib/graphql';
import { ensureCampaignId } from '../lib/ids';
import { formatCents } from '../lib/money';
import type { GqlOrder } from '../types';

interface CampaignSummaryTilesProps {
  campaignId: string;
}

export const CampaignSummaryTiles: React.FC<CampaignSummaryTilesProps> = ({ campaignId }) => {
  const dbCampaignId = ensureCampaignId(campaignId);

  const {
    data: ordersData,
    loading,
    error,
  } = useQuery<{ listOrdersByCampaign: { orders: GqlOrder[] } }>(LIST_ORDERS_BY_CAMPAIGN, {
    variables: { campaignId: dbCampaignId },
    skip: !dbCampaignId,
  });

  const orders = ordersData?.listOrdersByCampaign.orders || [];

  // Calculate statistics
  const totalOrders = orders.length;
  const totalRevenueCents = orders.reduce((sum, order) => sum + order.totalAmountCents, 0);
  const uniqueCustomers = new Set(orders.map((order) => order.customerName)).size;
  const totalItemsSold = orders.reduce(
    (sum, order) => sum + order.lineItems.reduce((itemSum, item) => itemSum + item.quantity, 0),
    0,
  );

  if (loading) {
    return <LoadingState minHeight="100px" />;
  }

  if (error) {
    return <ErrorAlert message={`Failed to load summary statistics: ${error.message}`} />;
  }

  return (
    <Grid container spacing={{ xs: 2, sm: 3 }} mb={{ xs: 2, sm: 4 }}>
      <Grid size={{ xs: 12, sm: 6, md: 3 }}>
        <Paper sx={{ p: 3 }}>
          <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
            <ShoppingCart color="primary" sx={{ fontSize: 40 }} />
            <Box>
              <Typography variant="h4">{totalOrders}</Typography>
              <Typography variant="body2" color="text.secondary">
                Total Orders
              </Typography>
            </Box>
          </Stack>
        </Paper>
      </Grid>

      <Grid size={{ xs: 12, sm: 6, md: 3 }}>
        <Paper sx={{ p: 3 }}>
          <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
            <AttachMoney color="success" sx={{ fontSize: 40 }} />
            <Box>
              <Typography variant="h4">{formatCents(totalRevenueCents)}</Typography>
              <Typography variant="body2" color="text.secondary">
                Total Sales
              </Typography>
            </Box>
          </Stack>
        </Paper>
      </Grid>

      <Grid size={{ xs: 12, sm: 6, md: 3 }}>
        <Paper sx={{ p: 3 }}>
          <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
            <People color="info" sx={{ fontSize: 40 }} />
            <Box>
              <Typography variant="h4">{uniqueCustomers}</Typography>
              <Typography variant="body2" color="text.secondary">
                Unique Customers
              </Typography>
            </Box>
          </Stack>
        </Paper>
      </Grid>

      <Grid size={{ xs: 12, sm: 6, md: 3 }}>
        <Paper sx={{ p: 3 }}>
          <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
            <Inventory2 color="primary" sx={{ fontSize: 40 }} />
            <Box>
              <Typography variant="h4">{totalItemsSold}</Typography>
              <Typography variant="body2" color="text.secondary">
                Items Sold
              </Typography>
            </Box>
          </Stack>
        </Paper>
      </Grid>
    </Grid>
  );
};
