/**
 * CampaignSummaryPage - High-level statistics and summary for a campaign
 */

import React from 'react';
import { useParams } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Grid, Paper, Typography, Stack } from '@mui/material';
import { ShoppingCart, AttachMoney, People, Assessment } from '@mui/icons-material';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { GET_PAYMENT_METHODS_FOR_PROFILE } from '../lib/graphql';
import { SCOUT_CAMPAIGN_CREDIT_SUMMARY } from '../lib/reportingGraphql';
import type { ScoutCampaignCreditSummaryQuery } from '../lib/reportingGraphql';
import { ensureCampaignId, ensureProfileId } from '../lib/ids';
import { formatCents } from '../lib/money';
import { useCampaignOrders } from '../hooks/useCampaignOrders';
import type { GqlOrder } from '../types';
import type { GqlPaymentMethod } from '../types/graphql-generated';

// Helper to safely decode URL component
const decodeUrlParam = (encoded: string | undefined): string => (encoded ? decodeURIComponent(encoded) : '');

// Helper to get active payment method names (lowercase for comparison)
const getActiveMethodNames = (methods: GqlPaymentMethod[]): Set<string> =>
  new Set(methods.map((m) => m.name.toLowerCase()));

// Helper to calculate payment totals (integer cents) from orders
interface PaymentTotal {
  amountCents: number;
  orderCount: number;
  isActive: boolean;
}

const calculatePaymentTotals = (orders: GqlOrder[], activeMethodNames: Set<string>): Record<string, PaymentTotal> =>
  orders.reduce(
    (acc, order) => {
      const methodName = order.paymentMethod;
      if (!acc[methodName]) {
        acc[methodName] = {
          amountCents: 0,
          orderCount: 0,
          isActive: activeMethodNames.has(methodName.toLowerCase()),
        };
      }
      acc[methodName].amountCents += order.totalAmountCents;
      acc[methodName].orderCount += 1;
      return acc;
    },
    {} as Record<string, PaymentTotal>,
  );

// Helper to sort payment totals alphabetically
const getSortedPaymentTotals = (totals: Record<string, PaymentTotal>): [string, PaymentTotal][] =>
  Object.entries(totals).sort((a, b) => a[0].toLowerCase().localeCompare(b[0].toLowerCase()));

// Helper to calculate product breakdown from orders
const calculateProductBreakdown = (orders: GqlOrder[]): Record<string, { quantity: number; revenueCents: number }> =>
  orders.reduce(
    (acc, order) => {
      order.lineItems.forEach((item) => {
        if (!acc[item.productName]) {
          acc[item.productName] = { quantity: 0, revenueCents: 0 };
        }
        acc[item.productName].quantity += item.quantity;
        acc[item.productName].revenueCents += item.subtotalCents;
      });
      return acc;
    },
    {} as Record<string, { quantity: number; revenueCents: number }>,
  );

// Helper to get top products sorted by revenue
const getTopProducts = (
  productBreakdown: Record<string, { quantity: number; revenueCents: number }>,
  limit: number,
): [string, { quantity: number; revenueCents: number }][] =>
  Object.entries(productBreakdown)
    .sort((a, b) => b[1].revenueCents - a[1].revenueCents)
    .slice(0, limit);

// --- Sub-Components ---

interface MetricCardProps {
  icon: React.ReactNode;
  value: string | number;
  label: string;
}

const MetricCard: React.FC<MetricCardProps> = ({ icon, value, label }) => (
  <Paper sx={{ p: 3 }}>
    <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
      {icon}
      <Box>
        <Typography variant="h4">{value}</Typography>
        <Typography variant="body2" color="text.secondary">
          {label}
        </Typography>
      </Box>
    </Stack>
  </Paper>
);

interface JoinedScoutMetricCardsProps {
  isJoined: boolean;
  approvedCreditTotalCents: number;
  totalRevenueCents: number;
}

/** The two Show & Sell metric cards; renders nothing for a campaign that is not joined to a Unit Campaign. */
const JoinedScoutMetricCards: React.FC<JoinedScoutMetricCardsProps> = ({
  isJoined,
  approvedCreditTotalCents,
  totalRevenueCents,
}) => {
  if (!isJoined) {
    return null;
  }
  return (
    <>
      <Grid size={{ xs: 12, sm: 6, md: 6 }}>
        <MetricCard
          icon={<AttachMoney color="primary" sx={{ fontSize: 40 }} />}
          value={formatCents(approvedCreditTotalCents)}
          label="Show & Sell Credits"
        />
      </Grid>
      <Grid size={{ xs: 12, sm: 6, md: 6 }}>
        <MetricCard
          icon={<Assessment color="primary" sx={{ fontSize: 40 }} />}
          value={formatCents(totalRevenueCents + approvedCreditTotalCents)}
          label="Scout Campaign Total"
        />
      </Grid>
    </>
  );
};

interface PaymentMethodItemProps {
  method: string;
  totals: PaymentTotal;
}

const PaymentMethodItem: React.FC<PaymentMethodItemProps> = ({ method, totals }) => (
  <Box>
    <Typography variant="body1">
      {method}
      {!totals.isActive && (
        <Typography component="span" variant="body2" color="text.secondary" sx={{ ml: 1 }}>
          (inactive)
        </Typography>
      )}
    </Typography>
    <Typography variant="h6" color="primary">
      {formatCents(totals.amountCents)}
    </Typography>
    <Typography variant="body2" color="text.secondary">
      {totals.orderCount} {totals.orderCount === 1 ? 'order' : 'orders'}
    </Typography>
  </Box>
);

interface TopProductItemProps {
  productName: string;
  stats: { quantity: number; revenueCents: number };
}

const TopProductItem: React.FC<TopProductItemProps> = ({ productName, stats }) => (
  <Box>
    <Stack direction="row" justifyContent="space-between" alignItems="center" flexWrap="wrap" gap={1}>
      <Typography variant="body1" sx={{ wordBreak: 'break-word', minWidth: 0, flex: 1 }}>
        {productName}
      </Typography>
      <Stack direction="row" spacing={3} alignItems="center" flexWrap="wrap">
        <Typography variant="body2" color="text.secondary">
          {stats.quantity} sold
        </Typography>
        <Typography variant="body1" fontWeight="medium">
          {formatCents(stats.revenueCents)}
        </Typography>
      </Stack>
    </Stack>
  </Box>
);

// --- Custom Hook ---

/**
 * The narrow SCOUT_CAMPAIGN_CREDIT_SUMMARY query, skipped when the route
 * carries no profile or campaign.
 */
const useScoutCampaignCreditSummaryQuery = (dbProfileId: string | null, dbCampaignId: string | null) =>
  useQuery<ScoutCampaignCreditSummaryQuery>(SCOUT_CAMPAIGN_CREDIT_SUMMARY, {
    variables: { campaignId: dbCampaignId ?? '' },
    skip: !dbProfileId || !dbCampaignId,
    fetchPolicy: 'cache-and-network',
  });

/**
 * The summary's Show & Sell enrichment: the joined flag and the approved
 * credit total, both false/zero when the query is absent or still loading.
 * A failed load is deliberately ignored — the orders summary never blocks on
 * it (an unmocked or errored query simply leaves the cards hidden).
 */
const useScoutCredits = (dbProfileId: string | null, dbCampaignId: string | null) => {
  const { data } = useScoutCampaignCreditSummaryQuery(dbProfileId, dbCampaignId);
  const creditSummary = data?.scoutCampaignDataset;
  return {
    isJoinedToUnitCampaign: creditSummary?.isJoinedToUnitCampaign === true,
    approvedCreditTotalCents: creditSummary?.approvedCreditTotalCents ?? 0,
  };
};

function useCampaignSummaryData(dbCampaignId: string | null, dbProfileId: string | null) {
  const { orders, loading: ordersLoading, error: ordersError } = useCampaignOrders(dbCampaignId);

  const { data: paymentMethodsData, loading: paymentMethodsLoading } = useQuery<{
    paymentMethodsForProfile: GqlPaymentMethod[];
  }>(GET_PAYMENT_METHODS_FOR_PROFILE, {
    variables: { profileId: dbProfileId },
    skip: !dbProfileId,
  });

  const { isJoinedToUnitCampaign, approvedCreditTotalCents } = useScoutCredits(dbProfileId, dbCampaignId);

  const paymentMethods = paymentMethodsData?.paymentMethodsForProfile ?? [];
  const activeMethodNames = getActiveMethodNames(paymentMethods);

  return {
    orders,
    activeMethodNames,
    loading: ordersLoading || paymentMethodsLoading,
    error: ordersError,
    isJoinedToUnitCampaign,
    approvedCreditTotalCents,
  };
}

// --- Main Component ---

export const CampaignSummaryPage: React.FC = () => {
  const { profileId: encodedProfileId, campaignId: encodedCampaignId } = useParams<{
    profileId: string;
    campaignId: string;
  }>();
  const profileId = decodeUrlParam(encodedProfileId);
  const campaignId = decodeUrlParam(encodedCampaignId);
  const dbProfileId = ensureProfileId(profileId);
  const dbCampaignId = ensureCampaignId(campaignId);

  const { orders, activeMethodNames, loading, error, isJoinedToUnitCampaign, approvedCreditTotalCents } =
    useCampaignSummaryData(dbCampaignId, dbProfileId);

  // Calculate statistics
  const totalOrders = orders.length;
  const totalRevenueCents = orders.reduce((sum, order) => sum + order.totalAmountCents, 0);
  const uniqueCustomers = new Set(orders.map((order) => order.customerName)).size;

  // Compute breakdowns using helpers
  const paymentTotals = calculatePaymentTotals(orders, activeMethodNames);
  const sortedPaymentTotals = getSortedPaymentTotals(paymentTotals);
  const productBreakdown = calculateProductBreakdown(orders);
  const topProducts = getTopProducts(productBreakdown, 5);

  if (loading) {
    return <LoadingState minHeight="200px" />;
  }

  if (error) {
    return <ErrorAlert message={`Failed to load summary: ${error}`} />;
  }

  return (
    <Box>
      <Typography variant="h5" gutterBottom>
        Campaign Summary
      </Typography>

      {/* Key Metrics. The three base cards stay 3-up at `sm` AND `md+`
          (`sm: 4, md: 4`), so a joined campaign lays out as a clean 3+2
          (row 2's two cards at `sm: 6, md: 6`) — never 2+2+1. */}
      <Grid container spacing={3} mb={4}>
        <Grid size={{ xs: 12, sm: 4, md: 4 }}>
          <MetricCard
            icon={<ShoppingCart color="primary" sx={{ fontSize: 40 }} />}
            value={totalOrders}
            label="Total Orders"
          />
        </Grid>

        <Grid size={{ xs: 12, sm: 4, md: 4 }}>
          <MetricCard
            icon={<AttachMoney color="success" sx={{ fontSize: 40 }} />}
            value={formatCents(totalRevenueCents)}
            label="Total Sales"
          />
        </Grid>

        <Grid size={{ xs: 12, sm: 4, md: 4 }}>
          <MetricCard
            icon={<People color="info" sx={{ fontSize: 40 }} />}
            value={uniqueCustomers}
            label="Unique Customers"
          />
        </Grid>

        <JoinedScoutMetricCards
          isJoined={isJoinedToUnitCampaign}
          approvedCreditTotalCents={approvedCreditTotalCents}
          totalRevenueCents={totalRevenueCents}
        />
      </Grid>

      {/* Payment Methods */}
      <Paper sx={{ p: 3, mb: 3 }}>
        <Typography variant="h6" gutterBottom>
          Payment Methods
        </Typography>
        <Grid container spacing={2}>
          {sortedPaymentTotals.map(([method, totals]) => (
            <Grid key={method} size={{ xs: 6, sm: 4, md: 3 }}>
              <PaymentMethodItem method={method} totals={totals} />
            </Grid>
          ))}
          {sortedPaymentTotals.length === 0 && (
            <Grid size={{ xs: 12 }}>
              <Typography variant="body2" color="text.secondary">
                No orders yet
              </Typography>
            </Grid>
          )}
        </Grid>
      </Paper>

      {/* Top Products */}
      <Paper sx={{ p: 3 }}>
        <Typography variant="h6" gutterBottom>
          Top Products
        </Typography>
        <Stack spacing={2}>
          {topProducts.map(([productName, stats]) => (
            <TopProductItem key={productName} productName={productName} stats={stats} />
          ))}
          {topProducts.length === 0 && (
            <Typography variant="body2" color="text.secondary">
              No product sales yet
            </Typography>
          )}
        </Stack>
      </Paper>
    </Box>
  );
};
