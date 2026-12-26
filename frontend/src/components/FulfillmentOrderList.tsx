import React from 'react';
import { Box, Button, Card, CardContent, MenuItem, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography } from '@mui/material';
import { campaignLabel, fulfillmentVersionOf, productLabel, scoutLabel, unfulfilledQuantity } from '../lib/inventory';
import type { UnitOrderRow } from '../lib/inventory';
import { ErrorAlert } from './ErrorAlert';
import { LoadingState } from './LoadingState';

import { formatOrderDate, lineIdentity, noFulfillLabel, orderFulfillmentSummary, saleOffer } from './fulfillmentPanelModel';
import type { OrderLine, PendingAction, ProductNames, ScoutCampaign } from './fulfillmentPanelModel';

export const CampaignPicker: React.FC<{
  campaigns: readonly ScoutCampaign[];
  campaignId: string;
  catalogId: string | undefined;
  onChange: (campaignId: string) => void;
  onAskSale: () => void;
}> = ({ campaigns, campaignId, catalogId, onChange, onAskSale }) => {
  const sale = saleOffer(
    campaigns.find((campaign) => campaign.campaignId === campaignId),
    catalogId,
  );
  return (
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} sx={{ mb: 2 }} alignItems="flex-end">
      <TextField
        select
        label="Scout"
        value={campaignId}
        onChange={(event) => onChange(event.target.value)}
        helperText="A Scout Campaign joined to this Unit Campaign."
        data-testid="fulfillment-campaign"
      >
        {campaigns.map((campaign) => (
          <MenuItem key={campaign.campaignId} value={campaign.campaignId}>
            {`${scoutLabel(campaign)} · ${campaignLabel(campaign)}`}
          </MenuItem>
        ))}
      </TextField>
      <Button variant="contained" onClick={onAskSale} disabled={!sale.available} data-testid="record-custody-sale">
        Record a door-to-door sale
      </Button>
      {sale.note ? (
        <Typography variant="body2" color="text.secondary" data-testid="catalog-mismatch-note">
          {sale.note}
        </Typography>
      ) : null}
      {campaigns.length === 0 ? (
        <Typography variant="body2" color="text.secondary" data-testid="no-campaign-note">
          No Scout Campaign is joined to this Unit Campaign, so there are no individual Orders to fulfill.
        </Typography>
      ) : null}
    </Stack>
  );
};

export const OrdersArea: React.FC<{
  campaignId: string;
  state: { orders: readonly UnitOrderRow[]; loading: boolean; failed: boolean };
  names: ProductNames;
  onAsk: (action: PendingAction) => void;
}> = ({ campaignId, state, names, onAsk }) => {
  if (state.loading) return <LoadingState minHeight="200px" />;
  if (state.failed) return <ErrorAlert message="Could not load this Scout's individual Orders." />;
  if (!campaignId) {
    return (
      <Typography variant="body2" color="text.secondary" data-testid="no-order-selected-note">
        Choose a Scout to see the individual Orders and what each line still owes.
      </Typography>
    );
  }
  return <OrderTable orders={state.orders} names={names} onAsk={onAsk} />;
};

const OrderTable: React.FC<{
  orders: readonly UnitOrderRow[];
  names: ProductNames;
  onAsk: (action: PendingAction) => void;
}> = ({ orders, names, onAsk }) => (
  <Card variant="outlined">
    <CardContent>
      <Typography variant="h6" gutterBottom>
        Individual Orders
      </Typography>
      {orders.map((order) => (
        <OrderBlock key={order.orderId} order={order} names={names} onAsk={onAsk} />
      ))}
      {orders.length === 0 ? (
        <Typography color="text.secondary" data-testid="no-orders-note">
          This Scout has no individual Orders in this campaign.
        </Typography>
      ) : null}
    </CardContent>
  </Card>
);

const OrderBlock: React.FC<{
  order: UnitOrderRow;
  names: ProductNames;
  onAsk: (action: PendingAction) => void;
}> = ({ order, names, onAsk }) => (
  <Box sx={{ mb: 3 }} data-testid={`order-block-${order.orderId}`}>
    <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 1 }}>
      <Typography variant="subtitle2" data-testid={`order-customer-${order.orderId}`}>
        {`${order.customerName} · ${formatOrderDate(order.orderDate)}`}
      </Typography>
      <Typography variant="body2" color="text.secondary" data-testid={`order-version-${order.orderId}`}>
        {orderFulfillmentSummary(order)}
      </Typography>
      <Button
        size="small"
        variant="text"
        onClick={() => onAsk({ kind: 'history', orderId: order.orderId, order })}
        data-testid={`order-history-${order.orderId}`}
      >
        Fulfillment history
      </Button>
    </Stack>
    <Box sx={{ overflowX: 'auto' }}>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Product</TableCell>
            <TableCell align="right">Ordered</TableCell>
            <TableCell align="right">Fulfilled</TableCell>
            <TableCell align="right">Still owed</TableCell>
            <TableCell align="right">Fulfill</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {order.lineItems.map((line) => (
            <LineRow key={lineIdentity(order, line)} order={order} line={line} names={names} onAsk={onAsk} />
          ))}
        </TableBody>
      </Table>
    </Box>
  </Box>
);

const LineRow: React.FC<{
  order: UnitOrderRow;
  line: OrderLine;
  names: ProductNames;
  onAsk: (action: PendingAction) => void;
}> = ({ order, line, names, onAsk }) => {
  const owed = unfulfilledQuantity(line.quantity, line.fulfilledQuantity);
  const version = fulfillmentVersionOf(order);
  const id = lineIdentity(order, line);
  return (
    <TableRow data-testid={`line-row-${id}`}>
      <TableCell>{productLabel(names, line.productId)}</TableCell>
      <TableCell align="right">{line.quantity}</TableCell>
      <TableCell align="right" data-testid={`line-fulfilled-${id}`}>
        {line.fulfilledQuantity ?? 0}
      </TableCell>
      <TableCell align="right" data-testid={`line-owed-${id}`}>
        {owed}
      </TableCell>
      <TableCell align="right">
        {line.lineItemId && owed > 0 && version !== null ? (
          <Button
            size="small"
            variant="outlined"
            onClick={() => onAsk({ kind: 'fulfill', order, line, version })}
            data-testid={`fulfill-${order.orderId}-${line.lineItemId}`}
          >
            Fulfill
          </Button>
        ) : (
          <Typography variant="body2" color="text.secondary" data-testid={`no-fulfill-${id}`}>
            {noFulfillLabel(line, version)}
          </Typography>
        )}
      </TableCell>
    </TableRow>
  );
};
