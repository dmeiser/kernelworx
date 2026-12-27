/**
 * InventoryMovementsSection - the movement ledger of one unit campaign
 * (Show & Sell, slice 3).
 *
 * Queries INVENTORY_MOVEMENTS (newest first) behind a product selector and a
 * movement-type selector, and pages forward with a "Load More" button driven by
 * the connection's nextToken: each page appends to the rows already shown, and
 * changing either filter resets the accumulated pages and refetches from the
 * first. Rows render Timestamp, Type, Product, Change (formatMovementDelta),
 * Reason, and Actor.
 *
 * Every fallback (`|| undefined`, `?? []`, `?? null`) lives in a small pure
 * helper so this component's own branches stay well under the complexity gate.
 */

import React, { useEffect, useRef, useState } from 'react';
import { useQuery, useApolloClient } from '@apollo/client/react';
import {
  Alert,
  Button,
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

import { INVENTORY_MOVEMENTS } from '../../lib/inventoryGraphql';
import { formatMovementDelta } from '../../lib/inventoryMath';
import { LoadingState } from '../LoadingState';
import { ErrorAlert } from '../ErrorAlert';
import type {
  GqlInventoryMovementsQuery,
  GqlInventoryMovementsQueryVariables,
  GqlInventoryMovementType,
} from '../../types';
import type { ProductOption } from './ScoutCustodySection';

/** The page size each movements fetch requests. */
const PAGE_SIZE = 25;

/** One ledger movement, as fetched by the INVENTORY_MOVEMENTS query. */
type MovementRow = GqlInventoryMovementsQuery['inventoryMovements']['items'][number];

/** Friendly labels for every movement type; the selector and the table share this map. */
const MOVEMENT_TYPE_LABELS: Record<GqlInventoryMovementType, string> = {
  ADJUSTMENT: 'Stock Adjustment',
  COUNCIL_ON_ORDER_ADJUSTMENT: 'Council On-Order Adjustment',
  EVENT_ASSIGN: 'Event Assignment',
  EVENT_AUTO_REDUCE: 'Event Auto-Reduce',
  EVENT_RELEASE: 'Event Release',
  EVENT_RETURN_VARIANCE: 'Event Return Variance',
  EVENT_SALE: 'Event Sale',
  EVENT_SALE_CORRECTION: 'Event Sale Correction',
  EVENT_SALE_VOID: 'Event Sale Void',
  ORDER_COUNCIL_FULFILLMENT: 'Order Council Fulfillment',
  ORDER_CUSTODY_FULFILLMENT: 'Order Custody Fulfillment',
  ORDER_FULFILLMENT_REVERSAL: 'Order Fulfillment Reversal',
  ORDER_KERNEL_FULFILLMENT: 'Order Kernel Fulfillment',
  RECEIPT: 'Receipt',
  SCOUT_ISSUE: 'Scout Issue',
  SCOUT_RETURN: 'Scout Return',
  WE_OWE_FULFILL: 'We Owe Fulfillment',
  WE_OWE_RELEASE: 'We Owe Release',
  WE_OWE_RESERVE: 'We Owe Reserve',
};

/** The movement-type selector options, in label-map order. */
const MOVEMENT_TYPE_OPTIONS = (
  Object.keys(MOVEMENT_TYPE_LABELS) as GqlInventoryMovementType[]
).map((value) => ({ value, label: MOVEMENT_TYPE_LABELS[value] }));

/** The label for one movement type. */
const movementTypeLabel = (type: GqlInventoryMovementType): string => MOVEMENT_TYPE_LABELS[type];

/** Maps an empty selector value to "no filter"; otherwise the value itself. */
const optionalFilter = (value: string): string | undefined => (value === '' ? undefined : value);

/** Maps an empty selector value to "no filter"; otherwise the movement type. */
const optionalMovementType = (value: string): GqlInventoryMovementType | undefined =>
  value === '' ? undefined : (value as GqlInventoryMovementType);

/** Resolves a product id to its display name, falling back to the id itself. */
const productNameFor = (productId: string, products: ProductOption[]): string =>
  products.find((product) => product.productId === productId)?.productName ?? productId;

/** The INVENTORY_MOVEMENTS variables for one page request. */
const buildMovementsVariables = (
  unitCampaignId: string,
  productId: string | undefined,
  movementType: GqlInventoryMovementType | undefined,
  nextToken: string | null,
): GqlInventoryMovementsQueryVariables => ({
  unitCampaignId,
  productId,
  movementType,
  limit: PAGE_SIZE,
  nextToken: nextToken ?? undefined,
});

/** The movement rows of one fetched page (empty when the query has no data yet). */
const pageMovementRows = (data: GqlInventoryMovementsQuery | undefined): MovementRow[] =>
  data?.inventoryMovements.items ?? [];

/** The next-page token of one fetched page (null when there is no more). */
const pageMovementToken = (data: GqlInventoryMovementsQuery | undefined): string | null =>
  data?.inventoryMovements.nextToken ?? null;

/** The rows to display: the first page plus any appended pages. */
const displayedMovementRows = (
  data: GqlInventoryMovementsQuery | undefined,
  appendedRows: MovementRow[],
): MovementRow[] => [...pageMovementRows(data), ...appendedRows];

/** The token to page forward from: the last appended page's once paged, else the first page's. */
const movementNextToken = (
  data: GqlInventoryMovementsQuery | undefined,
  hasLoadedMore: boolean,
  lastAppendedToken: string | null,
): string | null =>
  hasLoadedMore ? lastAppendedToken : pageMovementToken(data);

/** Formats an ISO timestamp in the viewer's local date and time. */
const formatLocalTimestamp = (iso: string): string =>
  new Intl.DateTimeFormat('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(iso));

/** Turns a caught error into a user-facing message. */
/* v8 ignore start -- Apollo normalizes link rejections to Error instances; the non-Error fallback is a defensive catch-all */
const toErrorMessage = (error: unknown, fallback: string): string =>
  error instanceof Error ? error.message : fallback;
/* v8 ignore stop */

interface MovementRowCellProps {
  row: MovementRow;
  products: ProductOption[];
}

/** One movement row: timestamp, type, product, change, reason, actor. */
const MovementRowCell: React.FC<MovementRowCellProps> = ({ row, products }) => (
  <TableRow key={row.movementId}>
    <TableCell>{formatLocalTimestamp(row.occurredAt)}</TableCell>
    <TableCell>{movementTypeLabel(row.movementType)}</TableCell>
    <TableCell>{productNameFor(row.productId, products)}</TableCell>
    <TableCell>{formatMovementDelta(row)}</TableCell>
    <TableCell>{row.reason ?? '—'}</TableCell>
    <TableCell>{row.actorAccountId}</TableCell>
  </TableRow>
);

interface MovementsTableProps {
  rows: MovementRow[];
  products: ProductOption[];
}

/** The movements table: one row per ledger movement. */
const MovementsTable: React.FC<MovementsTableProps> = ({ rows, products }) => (
  <TableContainer sx={{ overflowX: 'auto' }}>
    <Table size="small">
      <TableHead>
        <TableRow>
          <TableCell>Timestamp</TableCell>
          <TableCell>Type</TableCell>
          <TableCell>Product</TableCell>
          <TableCell>Change</TableCell>
          <TableCell>Reason</TableCell>
          <TableCell>Actor</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {rows.map((row) => (
          <MovementRowCell key={row.movementId} row={row} products={products} />
        ))}
      </TableBody>
    </Table>
  </TableContainer>
);

interface MovementsListProps {
  loading: boolean;
  error?: Error;
  rows: MovementRow[];
  products: ProductOption[];
}

/** Loading / error / empty / table states for the movements list. */
const MovementsList: React.FC<MovementsListProps> = ({ loading, error, rows, products }) => {
  if (loading) {
    return <LoadingState minHeight="200px" />;
  }
  if (error) {
    return <ErrorAlert message={`Failed to load movements: ${error.message}`} />;
  }
  if (rows.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No movements recorded yet.
      </Typography>
    );
  }
  return <MovementsTable rows={rows} products={products} />;
};

interface MovementFiltersProps {
  productId: string | undefined;
  movementType: GqlInventoryMovementType | undefined;
  products: ProductOption[];
  onProductChange: (value: string) => void;
  onMovementTypeChange: (value: string) => void;
}

/** The product and movement-type selector pair. */
const MovementFilters: React.FC<MovementFiltersProps> = ({
  productId,
  movementType,
  products,
  onProductChange,
  onMovementTypeChange,
}) => (
  <Stack direction="row" spacing={2} flexWrap="wrap">
    <TextField select label="Product" value={productId ?? ''} onChange={(event) => onProductChange(event.target.value)}>
      <MenuItem value="">All products</MenuItem>
      {products.map((product) => (
        <MenuItem key={product.productId} value={product.productId}>
          {product.productName}
        </MenuItem>
      ))}
    </TextField>
    <TextField
      select
      label="Movement Type"
      value={movementType ?? ''}
      onChange={(event) => onMovementTypeChange(event.target.value)}
    >
      <MenuItem value="">All types</MenuItem>
      {MOVEMENT_TYPE_OPTIONS.map((option) => (
        <MenuItem key={option.value} value={option.value}>
          {option.label}
        </MenuItem>
      ))}
    </TextField>
  </Stack>
);

export interface InventoryMovementsSectionProps {
  unitCampaignId: string;
  products: ProductOption[];
}

export const InventoryMovementsSection: React.FC<InventoryMovementsSectionProps> = ({
  unitCampaignId,
  products,
}) => {
  const client = useApolloClient();
  const [productId, setProductId] = useState<string | undefined>(undefined);
  const [movementType, setMovementType] = useState<GqlInventoryMovementType | undefined>(undefined);
  const [appendedRows, setAppendedRows] = useState<MovementRow[]>([]);
  const [hasLoadedMore, setHasLoadedMore] = useState(false);
  const [lastAppendedToken, setLastAppendedToken] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const loadGenerationRef = useRef(0);

  const { data, loading, error } = useQuery<GqlInventoryMovementsQuery>(INVENTORY_MOVEMENTS, {
    variables: buildMovementsVariables(unitCampaignId, productId, movementType, null),
    fetchPolicy: 'network-only',
  });

  useEffect(() => {
    loadGenerationRef.current += 1;
    setAppendedRows([]);
    setHasLoadedMore(false);
    setLastAppendedToken(null);
    setLoadError(null);
  }, [unitCampaignId, productId, movementType]);

  const handleLoadMore = async () => {
    const nextToken = movementNextToken(data, hasLoadedMore, lastAppendedToken);
    /* v8 ignore start -- The Load More button only renders while a nextToken exists; the guard is unreachable in the UI */
    if (nextToken === null) {
      return;
    }
    /* v8 ignore stop */
    const generation = loadGenerationRef.current;
    setLoadingMore(true);
    setLoadError(null);
    try {
      const result = await client.query<GqlInventoryMovementsQuery>({
        query: INVENTORY_MOVEMENTS,
        variables: buildMovementsVariables(unitCampaignId, productId, movementType, nextToken),
        fetchPolicy: 'network-only',
      });
      if (generation !== loadGenerationRef.current) {
        return;
      }
      const page = result.data;
      setAppendedRows((previous) => [...previous, ...pageMovementRows(page)]);
      setLastAppendedToken(pageMovementToken(page));
      setHasLoadedMore(true);
    } catch (caught) {
      if (generation !== loadGenerationRef.current) {
        return;
      }
      setLoadError(toErrorMessage(caught, 'Failed to load more movements'));
    } finally {
      setLoadingMore(false);
    }
  };

  const nextToken = movementNextToken(data, hasLoadedMore, lastAppendedToken);

  return (
    <Stack spacing={2}>
      {loadError !== null && (
        <Alert severity="error" onClose={() => setLoadError(null)}>
          {loadError}
        </Alert>
      )}

      <MovementFilters
        productId={productId}
        movementType={movementType}
        products={products}
        onProductChange={(value) => setProductId(optionalFilter(value))}
        onMovementTypeChange={(value) => setMovementType(optionalMovementType(value))}
      />

      <MovementsList loading={loading} error={error} rows={displayedMovementRows(data, appendedRows)} products={products} />

      {nextToken !== null && (
        <Button onClick={() => { void handleLoadMore(); }} disabled={loadingMore}>
          {loadingMore ? 'Loading…' : 'Load More'}
        </Button>
      )}
    </Stack>
  );
};
