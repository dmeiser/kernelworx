/**
 * OrderFulfillmentSection - the PII-redacted orders of one unit campaign and
 * their stock-consumption bookkeeping (Show & Sell, slice 3).
 *
 * Queries UNIT_SCOUT_CAMPAIGN_ORDERS (paged forward with a "Load More" button
 * driven by nextToken, each page appending to the orders already shown) and
 * renders one card per order: the scout's name, the order date, every line item
 * (product, ordered qty, fulfilled qty, remaining via getLineRemainingQty), and
 * the order's fulfillment history (source, record type, quantity, timestamp).
 * Two writes live here, each reusing one idempotency key per dialog open/payload
 * and the order's fulfillmentVersion as expectedFulfillmentVersion:
 *
 * - Fulfill -> FULFILL_INDIVIDUAL_ORDER_LINE from a dialog that picks the stock
 *   source (KERNEL_STOCK or COUNCIL_DIRECT — never SCOUT_CUSTODY) and a quantity
 *   in 1..remaining, offered on every line with remaining > 0
 * - Reverse -> REVERSE_INDIVIDUAL_ORDER_FULFILLMENT from a dialog that requires
 *   a reason, offered on every FULFILLMENT record that is not already reversed
 *   (isFulfillmentReversed)
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery, useMutation, useApolloClient } from '@apollo/client/react';
import {
  Alert,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  MenuItem,
  Stack,
  Table,
  TableContainer,
  TableHead,
  TableRow,
  TableCell,
  TableBody,
  TextField,
  Typography,
} from '@mui/material';

import { UNIT_SCOUT_CAMPAIGN_ORDERS, FULFILL_INDIVIDUAL_ORDER_LINE, REVERSE_INDIVIDUAL_ORDER_FULFILLMENT } from '../../lib/inventoryGraphql';
import { getLineRemainingQty, isFulfillmentReversed } from '../../lib/inventoryMath';
import { createIdempotencyKey } from '../../lib/idempotency';
import { formatDisplayDate } from '../../lib/date-utils';
import { LoadingState } from '../LoadingState';
import { ErrorAlert } from '../ErrorAlert';
import type {
  GqlUnitScoutCampaignOrdersQuery,
  GqlOrderFulfillmentSource,
  GqlOrderFulfillmentRecordType,
} from '../../types';

/** The page size each orders fetch requests. */
const PAGE_SIZE = 25;

/** One unit order, as fetched by the UNIT_SCOUT_CAMPAIGN_ORDERS query. */
type OrderRow = GqlUnitScoutCampaignOrdersQuery['unitScoutCampaignOrders']['items'][number];
/** One order line item. */
type OrderLine = OrderRow['lineItems'][number];
/** One order fulfillment record. */
type FulfillmentRecord = OrderRow['fulfillments'][number];
/** The stock sources a manual fulfillment may draw from (never SCOUT_CUSTODY). */
type FulfillSource = 'KERNEL_STOCK' | 'COUNCIL_DIRECT';

/** The selectable fulfillment stock sources, in display order. */
const FULFILL_SOURCES: FulfillSource[] = ['KERNEL_STOCK', 'COUNCIL_DIRECT'];

/** Friendly labels for fulfillment sources and record types. */
const SOURCE_LABELS: Record<GqlOrderFulfillmentSource, string> = {
  KERNEL_STOCK: 'Kernel Stock',
  COUNCIL_DIRECT: 'Council Direct',
  SCOUT_CUSTODY: 'Scout Custody',
};
const RECORD_TYPE_LABELS: Record<GqlOrderFulfillmentRecordType, string> = {
  FULFILLMENT: 'Fulfillment',
  REVERSAL: 'Reversal',
};

/** Parses a strictly positive whole number; null for anything else. */
const parsePositiveWholeNumber = (raw: string): number | null => {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const value = Number(trimmed);
  return value > 0 ? value : null;
};

/** The validated fulfill selection, or the rejection reason. */
type FulfillValidation = { ok: true; source: FulfillSource; quantity: number } | { ok: false; error: string };

/** Validates the fulfill dialog: a known source and a quantity in 1..remaining. */
const validateFulfill = (source: string, quantityRaw: string, remaining: number): FulfillValidation => {
  if (!FULFILL_SOURCES.includes(source as FulfillSource)) {
    return { ok: false, error: 'Select where the stock comes from.' };
  }
  const quantity = parsePositiveWholeNumber(quantityRaw);
  if (quantity === null) {
    return { ok: false, error: 'Enter a whole-number quantity.' };
  }
  if (quantity > remaining) {
    return { ok: false, error: `Cannot fulfill ${quantity}: only ${remaining} remaining.` };
  }
  return { ok: true, source: source as FulfillSource, quantity };
};

/** The order rows of one fetched page (empty when the query has no data yet). */
const pageOrderRows = (data: GqlUnitScoutCampaignOrdersQuery | undefined): OrderRow[] =>
  data?.unitScoutCampaignOrders.items ?? [];

/** The next-page token of one fetched page (null when there is no more). */
const pageOrderToken = (data: GqlUnitScoutCampaignOrdersQuery | undefined): string | null =>
  data?.unitScoutCampaignOrders.nextToken ?? null;

/** The token to page forward from: the last appended page's once paged, else the first page's. */
const ordersNextToken = (
  data: GqlUnitScoutCampaignOrdersQuery | undefined,
  hasLoadedMore: boolean,
  lastAppendedToken: string | null,
): string | null =>
  hasLoadedMore ? lastAppendedToken : pageOrderToken(data);

interface IdempotencyKeySlot {
  fingerprint: string;
  key: string;
}

/** Returns the slot unchanged for an unchanged payload, else a fresh-keyed slot. */
const resolveIdempotencySlot = (
  existing: IdempotencyKeySlot | null,
  fingerprint: string,
): IdempotencyKeySlot =>
  existing !== null && existing.fingerprint === fingerprint
    ? existing
    : { fingerprint, key: createIdempotencyKey() };

/** The Load More button label: a progress hint while paging, the action label otherwise. */
const loadMoreLabel = (loading: boolean): string => (loading ? 'Loading…' : 'Load More');

/** Turns a caught error into a user-facing message. */
/* v8 ignore start -- Apollo normalizes link rejections to Error instances; the non-Error fallback is a defensive catch-all */
const toErrorMessage = (error: unknown, fallback: string): string =>
  error instanceof Error ? error.message : fallback;
/* v8 ignore stop */

interface FulfillDialogProps {
  line: OrderLine;
  isLoading: boolean;
  errorMessage: string | null;
  onClearError: () => void;
  onClose: () => void;
  onSubmit: (source: FulfillSource, quantity: number) => Promise<void>;
}

/** The fulfill dialog: pick the stock source and a quantity in 1..remaining. */
const FulfillDialog: React.FC<FulfillDialogProps> = ({
  line,
  isLoading,
  errorMessage,
  onClearError,
  onClose,
  onSubmit,
}) => {
  const [source, setSource] = useState('');
  const [quantityRaw, setQuantityRaw] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const remaining = getLineRemainingQty(line);
  const alertMessage = formError ?? errorMessage;

  const handleDismissAlert = () => {
    setFormError(null);
    onClearError();
  };

  const handleSubmit = async () => {
    const validated = validateFulfill(source, quantityRaw, remaining);
    if (!validated.ok) {
      setFormError(validated.error);
      return;
    }
    setFormError(null);
    try {
      await onSubmit(validated.source, validated.quantity);
      onClose();
    } catch {
      // The parent surfaces the mutation error inside this dialog; keep it open.
    }
  };

  return (
    <Dialog open onClose={onClose} fullWidth>
      <DialogTitle>Fulfill Order Line</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {alertMessage !== null && (
            <Alert severity="error" onClose={handleDismissAlert}>
              {alertMessage}
            </Alert>
          )}
          <Typography variant="body2" color="text.secondary">
            {`${line.productName}: ${remaining} remaining`}
          </Typography>
          <TextField
            select
            label="Stock Source"
            value={source}
            onChange={(event) => setSource(event.target.value)}
            disabled={isLoading}
            required
          >
            {FULFILL_SOURCES.map((option) => (
              <MenuItem key={option} value={option}>
                {SOURCE_LABELS[option]}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            label="Quantity"
            value={quantityRaw}
            onChange={(event) => setQuantityRaw(event.target.value)}
            disabled={isLoading}
            required
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Fulfill Line
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface ReverseDialogProps {
  fulfillment: FulfillmentRecord;
  isLoading: boolean;
  errorMessage: string | null;
  onClearError: () => void;
  onClose: () => void;
  onSubmit: (reason: string) => Promise<void>;
}

/** The reverse dialog: a reason is required because a reversal must be explainable. */
const ReverseDialog: React.FC<ReverseDialogProps> = ({
  fulfillment,
  isLoading,
  errorMessage,
  onClearError,
  onClose,
  onSubmit,
}) => {
  const [reason, setReason] = useState('');
  const [formError, setFormError] = useState<string | null>(null);
  const alertMessage = formError ?? errorMessage;

  const handleDismissAlert = () => {
    setFormError(null);
    onClearError();
  };

  const handleSubmit = async () => {
    const trimmed = reason.trim();
    if (trimmed === '') {
      setFormError('A reason is required to reverse a fulfillment.');
      return;
    }
    setFormError(null);
    try {
      await onSubmit(trimmed);
      onClose();
    } catch {
      // The parent surfaces the mutation error inside this dialog; keep it open.
    }
  };

  return (
    <Dialog open onClose={onClose} fullWidth>
      <DialogTitle>Reverse Fulfillment</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          {alertMessage !== null && (
            <Alert severity="error" onClose={handleDismissAlert}>
              {alertMessage}
            </Alert>
          )}
          <Typography variant="body2" color="text.secondary">
            {`${SOURCE_LABELS[fulfillment.source]} ${RECORD_TYPE_LABELS[fulfillment.recordType]}: ${fulfillment.quantity} unit(s)`}
          </Typography>
          <TextField
            label="Reason"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            disabled={isLoading}
            required
            multiline
            rows={2}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={isLoading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={isLoading}>
          Reverse Fulfillment
        </Button>
      </DialogActions>
    </Dialog>
  );
};

interface OrderLineCellProps {
  line: OrderLine;
  onFulfill: (line: OrderLine) => void;
}

/** One order line: product, ordered / fulfilled / remaining quantities, and Fulfill. */
const OrderLineCell: React.FC<OrderLineCellProps> = ({ line, onFulfill }) => {
  const remaining = getLineRemainingQty(line);
  return (
    <TableRow key={line.lineItemId}>
      <TableCell>{line.productName}</TableCell>
      <TableCell align="right">{line.quantity}</TableCell>
      <TableCell align="right">{line.fulfilledQuantity}</TableCell>
      <TableCell align="right">{remaining}</TableCell>
      <TableCell align="right">
        {remaining > 0 ? (
          <Button size="small" onClick={() => onFulfill(line)}>
            Fulfill
          </Button>
        ) : (
          <Typography variant="caption" color="text.secondary">
            —
          </Typography>
        )}
      </TableCell>
    </TableRow>
  );
};

interface FulfillmentCellProps {
  fulfillment: FulfillmentRecord;
  allFulfillments: FulfillmentRecord[];
  onReverse: (fulfillment: FulfillmentRecord) => void;
}

/** One fulfillment record: source, record type, quantity, timestamp, and Reverse. */
const FulfillmentCell: React.FC<FulfillmentCellProps> = ({ fulfillment, allFulfillments, onReverse }) => {
  const reversed = isFulfillmentReversed(fulfillment.fulfillmentId, allFulfillments);
  return (
    <TableRow key={fulfillment.fulfillmentId}>
      <TableCell>{SOURCE_LABELS[fulfillment.source]}</TableCell>
      <TableCell>{RECORD_TYPE_LABELS[fulfillment.recordType]}</TableCell>
      <TableCell align="right">{fulfillment.quantity}</TableCell>
      <TableCell>{formatDisplayDate(fulfillment.occurredAt)}</TableCell>
      <TableCell align="right">
        {fulfillment.recordType === 'FULFILLMENT' ? (
          <Button size="small" disabled={reversed} onClick={() => onReverse(fulfillment)}>
            Reverse
          </Button>
        ) : (
          <Typography variant="caption" color="text.secondary">
            —
          </Typography>
        )}
      </TableCell>
    </TableRow>
  );
};

interface OrderCardProps {
  order: OrderRow;
  onFulfill: (order: OrderRow, line: OrderLine) => void;
  onReverse: (order: OrderRow, fulfillment: FulfillmentRecord) => void;
}

/** One order card: scout name, order date, line items, and fulfillment history. */
const OrderCard: React.FC<OrderCardProps> = ({ order, onFulfill, onReverse }) => (
  <Stack spacing={1} sx={{ py: 1, borderBottom: 1, borderColor: 'divider' }}>
    <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
      {order.sellerName ?? `Seller ${order.profileId}`} · Ordered {formatDisplayDate(order.orderDate)}
    </Typography>
    <TableContainer sx={{ overflowX: 'auto' }}>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Product</TableCell>
            <TableCell align="right">Ordered</TableCell>
            <TableCell align="right">Fulfilled</TableCell>
            <TableCell align="right">Remaining</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {order.lineItems.map((line) => (
            <OrderLineCell key={line.lineItemId} line={line} onFulfill={(target) => onFulfill(order, target)} />
          ))}
        </TableBody>
      </Table>
    </TableContainer>
    <TableContainer sx={{ overflowX: 'auto' }}>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Source</TableCell>
            <TableCell>Record Type</TableCell>
            <TableCell align="right">Quantity</TableCell>
            <TableCell>When</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {order.fulfillments.map((fulfillment) => (
            <FulfillmentCell
              key={fulfillment.fulfillmentId}
              fulfillment={fulfillment}
              allFulfillments={order.fulfillments}
              onReverse={(target) => onReverse(order, target)}
            />
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  </Stack>
);

interface OrdersListProps {
  loading: boolean;
  error?: Error;
  orders: OrderRow[];
  onFulfill: (order: OrderRow, line: OrderLine) => void;
  onReverse: (order: OrderRow, fulfillment: FulfillmentRecord) => void;
}

/** Loading / error / empty / order cards for the orders list. */
const OrdersList: React.FC<OrdersListProps> = ({ loading, error, orders, onFulfill, onReverse }) => {
  if (loading) {
    return <LoadingState minHeight="200px" />;
  }
  if (error) {
    return <ErrorAlert message={`Failed to load orders: ${error.message}`} />;
  }
  if (orders.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No orders recorded for this campaign yet.
      </Typography>
    );
  }
  return (
    <Stack spacing={0}>
      {orders.map((order) => (
        <OrderCard key={order.orderId} order={order} onFulfill={onFulfill} onReverse={onReverse} />
      ))}
    </Stack>
  );
};

interface FulfillTarget {
  order: OrderRow;
  line: OrderLine;
}

interface ReverseTarget {
  order: OrderRow;
  fulfillment: FulfillmentRecord;
}

export interface OrderFulfillmentSectionProps {
  unitCampaignId: string;
  /** Notifies the page so the inventory snapshot refreshes after fulfill/reverse. */
  onInventoryChanged?: () => void;
}

export const OrderFulfillmentSection: React.FC<OrderFulfillmentSectionProps> = ({
  unitCampaignId,
  onInventoryChanged,
}) => {
  const client = useApolloClient();
  const [fulfillTarget, setFulfillTarget] = useState<FulfillTarget | null>(null);
  const [reverseTarget, setReverseTarget] = useState<ReverseTarget | null>(null);
  const [appendedOrders, setAppendedOrders] = useState<OrderRow[]>([]);
  const [hasLoadedMore, setHasLoadedMore] = useState(false);
  const [lastAppendedToken, setLastAppendedToken] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [fulfillError, setFulfillError] = useState<string | null>(null);
  const [reverseError, setReverseError] = useState<string | null>(null);
  const fulfillKeySlotRef = useRef<IdempotencyKeySlot | null>(null);
  const reverseKeySlotRef = useRef<IdempotencyKeySlot | null>(null);
  const loadGenerationRef = useRef(0);

  const { data, loading, error, refetch } = useQuery<GqlUnitScoutCampaignOrdersQuery>(
    UNIT_SCOUT_CAMPAIGN_ORDERS,
    {
      variables: { unitCampaignId, limit: PAGE_SIZE },
      fetchPolicy: 'network-only',
    },
  );

  const resetPagination = useCallback(() => {
    setAppendedOrders([]);
    setHasLoadedMore(false);
    setLastAppendedToken(null);
    setLoadError(null);
  }, []);

  useEffect(() => {
    loadGenerationRef.current += 1;
    resetPagination();
  }, [unitCampaignId, resetPagination]);

  // A fulfillment or reversal rewrites order bookkeeping, so refresh this
  // section's own orders query and the page's inventory snapshot once it lands.
  const refreshOrders = () => {
    resetPagination();
    void refetch().catch(() => undefined);
    onInventoryChanged?.();
  };

  const [fulfillLine, { loading: fulfilling }] = useMutation(FULFILL_INDIVIDUAL_ORDER_LINE, {
    onCompleted: () => {
      fulfillKeySlotRef.current = null;
      setFulfillError(null);
      refreshOrders();
    },
    onError: (mutationErr: Error) => {
      setFulfillError(mutationErr.message);
    },
  });

  const [reverseFulfillment, { loading: reversing }] = useMutation(REVERSE_INDIVIDUAL_ORDER_FULFILLMENT, {
    onCompleted: () => {
      reverseKeySlotRef.current = null;
      setReverseError(null);
      refreshOrders();
    },
    onError: (mutationErr: Error) => {
      setReverseError(mutationErr.message);
    },
  });

  const orders = [...pageOrderRows(data), ...appendedOrders];
  const currentToken = ordersNextToken(data, hasLoadedMore, lastAppendedToken);

  const handleFulfillSubmit = async (source: FulfillSource, quantity: number) => {
    /* v8 ignore start -- The dialog only mounts while fulfillTarget is set */
    if (!fulfillTarget) {
      return;
    }
    /* v8 ignore stop */
    const { order, line } = fulfillTarget;
    setFulfillError(null);
    const fingerprint = `${order.orderId}:${line.lineItemId}:${source}:${quantity}`;
    const slot = resolveIdempotencySlot(fulfillKeySlotRef.current, fingerprint);
    fulfillKeySlotRef.current = slot;
    await fulfillLine({
      variables: {
        input: {
          unitCampaignId,
          orderId: order.orderId,
          lineItemId: line.lineItemId,
          quantity,
          source,
          expectedFulfillmentVersion: order.fulfillmentVersion,
          idempotencyKey: slot.key,
        },
      },
    });
  };

  const handleReverseSubmit = async (reason: string) => {
    /* v8 ignore start -- The dialog only mounts while reverseTarget is set */
    if (!reverseTarget) {
      return;
    }
    /* v8 ignore stop */
    const { order, fulfillment } = reverseTarget;
    setReverseError(null);
    const fingerprint = `${order.orderId}:${fulfillment.fulfillmentId}:${reason}`;
    const slot = resolveIdempotencySlot(reverseKeySlotRef.current, fingerprint);
    reverseKeySlotRef.current = slot;
    await reverseFulfillment({
      variables: {
        input: {
          unitCampaignId,
          orderId: order.orderId,
          fulfillmentId: fulfillment.fulfillmentId,
          reason,
          expectedFulfillmentVersion: order.fulfillmentVersion,
          idempotencyKey: slot.key,
        },
      },
    });
  };

  const handleOpenFulfill = (order: OrderRow, line: OrderLine) => {
    fulfillKeySlotRef.current = null;
    setFulfillError(null);
    setFulfillTarget({ order, line });
  };

  const handleOpenReverse = (order: OrderRow, fulfillment: FulfillmentRecord) => {
    reverseKeySlotRef.current = null;
    setReverseError(null);
    setReverseTarget({ order, fulfillment });
  };

  const handleLoadMore = async () => {
    /* v8 ignore start -- The Load More button only renders while a nextToken exists; the guard is unreachable in the UI */
    if (currentToken === null) {
      return;
    }
    /* v8 ignore stop */
    const generation = loadGenerationRef.current;
    setLoadingMore(true);
    try {
      const result = await client.query<GqlUnitScoutCampaignOrdersQuery>({
        query: UNIT_SCOUT_CAMPAIGN_ORDERS,
        variables: { unitCampaignId, limit: PAGE_SIZE, nextToken: currentToken },
        fetchPolicy: 'network-only',
      });
      if (generation !== loadGenerationRef.current) {
        return;
      }
      setAppendedOrders((previous) => [...previous, ...pageOrderRows(result.data)]);
      setLastAppendedToken(pageOrderToken(result.data));
      setHasLoadedMore(true);
    } catch (caught) {
      if (generation !== loadGenerationRef.current) {
        return;
      }
      setLoadError(toErrorMessage(caught, 'Failed to load more orders'));
    } finally {
      setLoadingMore(false);
    }
  };

  return (
    <Stack spacing={2}>
      {loadError !== null && (
        <Alert severity="error" onClose={() => setLoadError(null)}>
          {loadError}
        </Alert>
      )}

      <OrdersList
        loading={loading}
        error={error}
        orders={orders}
        onFulfill={handleOpenFulfill}
        onReverse={handleOpenReverse}
      />

      {currentToken !== null && (
        <Button onClick={() => { void handleLoadMore(); }} disabled={loadingMore}>
          {loadMoreLabel(loadingMore)}
        </Button>
      )}

      {fulfillTarget !== null && (
        <FulfillDialog
          line={fulfillTarget.line}
          isLoading={fulfilling}
          errorMessage={fulfillError}
          onClearError={() => setFulfillError(null)}
          onClose={() => setFulfillTarget(null)}
          onSubmit={handleFulfillSubmit}
        />
      )}

      {reverseTarget !== null && (
        <ReverseDialog
          fulfillment={reverseTarget.fulfillment}
          isLoading={reversing}
          errorMessage={reverseError}
          onClearError={() => setReverseError(null)}
          onClose={() => setReverseTarget(null)}
          onSubmit={handleReverseSubmit}
        />
      )}
    </Stack>
  );
};
