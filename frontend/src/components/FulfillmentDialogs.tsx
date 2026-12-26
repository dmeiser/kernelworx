import React, { useMemo, useState } from 'react';
import { useQuery } from '@apollo/client/react';
import { Box, Button, MenuItem, Stack, TextField, Typography } from '@mui/material';
import { GET_ORDER_FULFILLMENTS } from '../lib/graphql';
import { fulfillmentSourceLabel, fulfillmentStockNote, fulfillmentVersionOf, isCustodySale, page, parseQuantity, participantProjection, productLabel, reversedFulfillmentIds, unfulfilledQuantity } from '../lib/inventory';
import type { UnitOrderRow } from '../lib/inventory';
import { ConfirmDialog } from './ConfirmDialog';
import { ErrorAlert } from './ErrorAlert';
import { FormDialog } from './FormDialog';
import { LoadingState } from './LoadingState';
import { QueryGate } from './QueryGate';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import type { GqlGetOrderFulfillmentsQuery, GqlOrderFulfillmentFieldsFragment, GqlOrderFulfillmentSource } from '../types/graphql-generated';

import { currentOrder, participantRowLabel, reversalControl } from './fulfillmentPanelModel';
import type { CatalogProduct, OrderLine, PendingAction, ProductNames, ScoutCampaign } from './fulfillmentPanelModel';
import { useFulfillmentWrites } from './useOrderFulfillment';
import { SaleDialog } from './FulfillmentSaleDialog';

export const PendingDialog: React.FC<{
  pending: PendingAction | null;
  orders: readonly UnitOrderRow[];
  ordersLoading: boolean;
  campaign: ScoutCampaign;
  products: readonly CatalogProduct[];
  names: ProductNames;
  writes: ReturnType<typeof useFulfillmentWrites>;
  onClose: () => void;
}> = ({ pending, orders, ordersLoading, campaign, products, names, writes, onClose }) => {
  if (pending === null) return null;
  if (pending.kind === 'sale')
    return <SaleDialog campaign={campaign} products={products} writes={writes} onClose={onClose} />;
  if (pending.kind === 'fulfill') {
    return (
      <FulfillDialog
        order={pending.order}
        line={pending.line}
        version={pending.version}
        names={names}
        writes={writes}
        onClose={onClose}
      />
    );
  }
  return (
    <HistoryDialog
      order={currentOrder(orders, pending.orderId, pending.order)}
      refreshing={ordersLoading}
      names={names}
      writes={writes}
      onClose={onClose}
    />
  );
};

const FulfillDialog: React.FC<{
  order: UnitOrderRow;
  line: OrderLine;
  version: number;
  names: ProductNames;
  writes: ReturnType<typeof useFulfillmentWrites>;
  onClose: () => void;
}> = ({ order, line, version, names, writes, onClose }) => {
  const owed = unfulfilledQuantity(line.quantity, line.fulfilledQuantity);
  const [state, setState] = useState({
    quantity: '',
    source: 'KERNEL_STOCK' as GqlOrderFulfillmentSource,
    fieldError: null as string | null,
  });

  const submit = async () => {
    const quantity = parseQuantity(state.quantity);
    if (quantity.error) {
      setState({ ...state, fieldError: quantity.error });
      throw new Error(quantity.error);
    }
    if ((quantity.value as number) > owed) {
      const message = `Only ${owed} ${owed === 1 ? 'unit is' : 'units are'} left to fulfill on this line.`;
      setState({ ...state, fieldError: message });
      throw new Error(message);
    }
    await writes.fulfill(order, line, version, quantity.value as number, state.source);
    onClose();
  };

  return (
    <FormDialog
      title={`Fulfill ${productLabel(names, line.productId)}`}
      confirmLabel="Fulfill line"
      onCancel={onClose}
      onConfirm={submit}
      error={state.fieldError}
    >
      <Stack spacing={2}>
        <Typography variant="body2" color="text.secondary" data-testid="fulfill-owed-note">
          {`${owed} of ${line.quantity} still owed on this line.`}
        </Typography>
        <TextField
          label="Quantity to fulfill"
          value={state.quantity}
          onChange={(event) => setState({ ...state, quantity: event.target.value, fieldError: null })}
          inputMode="numeric"
          helperText={`At most ${owed} units.`}
          data-testid="fulfill-quantity"
        />
        <TextField
          select
          label="Stock source"
          value={state.source}
          onChange={(event) =>
            setState({ ...state, source: event.target.value as GqlOrderFulfillmentSource, fieldError: null })
          }
          data-testid="fulfill-source"
        >
          <MenuItem value="KERNEL_STOCK">{fulfillmentSourceLabel('KERNEL_STOCK')}</MenuItem>
          <MenuItem value="EXTERNAL_COUNCIL">{fulfillmentSourceLabel('EXTERNAL_COUNCIL')}</MenuItem>
        </TextField>
        <Typography variant="body2" color="text.secondary" data-testid="fulfill-source-note">
          {state.source === 'EXTERNAL_COUNCIL'
            ? 'A direct Council supply leaves Unit stock where it is and records no balance movement.'
            : 'Unit stock moves out of unassigned stock for this line.'}
        </Typography>
      </Stack>
    </FormDialog>
  );
};

const HistoryDialog: React.FC<{
  order: UnitOrderRow;
  refreshing: boolean;
  names: ProductNames;
  writes: ReturnType<typeof useFulfillmentWrites>;
  onClose: () => void;
}> = ({ order, refreshing, names, writes, onClose }) => {
  const admin = useQuery<GqlGetOrderFulfillmentsQuery>(GET_ORDER_FULFILLMENTS, {
    variables: { orderId: order.orderId, page: page() },
  });
  const completeAdmin = useCompleteConnection<GqlOrderFulfillmentFieldsFragment>(admin.data?.orderFulfillments, {
    query: GET_ORDER_FULFILLMENTS,
    field: 'orderFulfillments',
    limit: page().limit as number,
    variables: { orderId: order.orderId },
  });
  const [pendingReversal, setPendingReversal] = useState<string | null>(null);
  const records = completeAdmin.items;
  const reversed = useMemo(() => reversedFulfillmentIds(records), [records]);
  const reversing = records.find((record) => record.fulfillmentId === pendingReversal);
  const version = fulfillmentVersionOf(order);

  return (
    <FormDialog title="Fulfillment history" confirmLabel="Done" onCancel={onClose} onConfirm={onClose}>
      <Stack spacing={2}>
        <Typography variant="body2" color="text.secondary" data-testid="audit-note">
          Every record names the admin account that wrote it and the inventory movement it belongs to. Nothing here is
          edited: a correction is a reversal, and a reversal restores only what its own record took.
        </Typography>
        <QueryGate
          query={admin}
          loading={<LoadingState minHeight="120px" />}
          failure={<ErrorAlert message="Could not load this Order's fulfillment history." />}
        >
          <AdminRecords
            records={records}
            names={names}
            reversed={reversed}
            version={version}
            refreshing={refreshing}
            onAskReverse={setPendingReversal}
          />
        </QueryGate>
        <ParticipantBlock records={records} names={names} />
        {reversing ? (
          <ConfirmDialog
            open
            title="Reverse this fulfillment"
            confirmLabel="Reverse"
            confirmColor="warning"
            onClose={() => setPendingReversal(null)}
            onConfirm={async () => {
              await writes.reverse(order, reversing.fulfillmentId, version as number);
              await completeAdmin.refresh(() => admin.refetch());
            }}
          >
            <Typography variant="body2" data-testid="reversal-copy">
              {`Reversing returns ${reversing.quantity} ${reversing.quantity === 1 ? 'unit' : 'units'} to ${fulfillmentSourceLabel(reversing.source)}. The fulfillment stays in the history; the reversal is a new record linked to it.`}
            </Typography>
          </ConfirmDialog>
        ) : null}
      </Stack>
    </FormDialog>
  );
};

const ParticipantBlock: React.FC<{
  records: readonly GqlOrderFulfillmentFieldsFragment[];
  names: ProductNames;
}> = ({ records, names }) => {
  const [asked, setAsked] = useState(false);

  if (!asked) {
    return (
      <Button variant="text" onClick={() => setAsked(true)} type="button" data-testid="participant-view-toggle">
        What the Scout sees
      </Button>
    );
  }
  const rows = participantProjection(records);
  return (
    <Box data-testid="participant-view">
      <Typography variant="body2" color="text.secondary" data-testid="participant-note">
        Preview of what the Scout's family sees: the same records without the admin account or stock movement details.
      </Typography>
      {rows.map((record) => (
        <Typography key={record.fulfillmentId} variant="body2" data-testid={`participant-row-${record.fulfillmentId}`}>
          {participantRowLabel(names, record)}
        </Typography>
      ))}
      {rows.length === 0 ? (
        <Typography variant="body2" color="text.secondary" data-testid="no-participant-fulfillments-note">
          No records to show the Scout.
        </Typography>
      ) : null}
    </Box>
  );
};

const AdminRecords: React.FC<{
  records: readonly GqlOrderFulfillmentFieldsFragment[];
  names: ProductNames;
  reversed: ReadonlySet<string>;
  version: number | null;
  refreshing: boolean;
  onAskReverse: (fulfillmentId: string) => void;
}> = ({ records, names, reversed, version, refreshing, onAskReverse }) => (
  <Box>
    {isCustodySale(records) ? (
      <Typography variant="body2" color="text.secondary" data-testid="custody-sale-note">
        This Order drew on the Scout's held stock first.
      </Typography>
    ) : null}
    {records.map((record) => {
      const control = reversalControl(record, reversed, version, refreshing);
      return (
        <HistoryRow
          key={record.fulfillmentId}
          record={record}
          names={names}
          reversible={control.reversible}
          stateLabel={control.stateLabel}
          onAskReverse={onAskReverse}
        />
      );
    })}
    {records.length === 0 ? (
      <Typography variant="body2" color="text.secondary" data-testid="no-fulfillments-note">
        Nothing has been fulfilled on this Order yet.
      </Typography>
    ) : null}
  </Box>
);

const HistoryRow: React.FC<{
  record: GqlOrderFulfillmentFieldsFragment;
  names: ProductNames;
  reversible: boolean;
  stateLabel: string;
  onAskReverse: (fulfillmentId: string) => void;
}> = ({ record, names, reversible, stateLabel, onAskReverse }) => (
  <Stack
    direction={{ xs: 'column', sm: 'row' }}
    spacing={2}
    alignItems={{ xs: 'flex-start', sm: 'center' }}
    data-testid={`fulfillment-row-${record.fulfillmentId}`}
  >
    <Typography variant="body2" data-testid={`fulfillment-type-${record.fulfillmentId}`}>
      {record.recordType === 'REVERSAL' ? 'Reversal' : 'Fulfilled'}
    </Typography>
    <Typography variant="body2">{`${productLabel(names, record.productId)} · ${record.quantity}`}</Typography>
    <Typography variant="body2" data-testid={`fulfillment-source-${record.fulfillmentId}`}>
      {`${fulfillmentSourceLabel(record.source)} · ${fulfillmentStockNote(record)}`}
    </Typography>
    <Typography variant="body2" color="text.secondary" data-testid={`fulfillment-actor-${record.fulfillmentId}`}>
      {`${record.actorAccountId}${record.inventoryMovementId ? ` · ${record.inventoryMovementId}` : ' · no movement'}`}
    </Typography>
    <Box>
      {reversible ? (
        <Button
          size="small"
          variant="outlined"
          color="warning"
          onClick={() => onAskReverse(record.fulfillmentId)}
          type="button"
          data-testid={`reverse-${record.fulfillmentId}`}
        >
          Reverse
        </Button>
      ) : (
        <Typography variant="body2" color="text.secondary" data-testid={`reversal-state-${record.fulfillmentId}`}>
          {stateLabel}
        </Typography>
      )}
    </Box>
  </Stack>
);
