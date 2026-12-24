import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import {
  Box,
  Button,
  Card,
  CardContent,
  MenuItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import { GET_INVENTORY_MOVEMENTS, LIST_UNIT_CAMPAIGN_ROSTER } from '../lib/graphql';
import { formatMoment } from '../lib/api-utils';
import {
  INVENTORY_PAGE_SIZE,
  MOVEMENT_TYPE_LABELS,
  describeInventoryFailure,
  movementDeltas,
  movementTypeLabel,
  page,
  parseDateRange,
  productLabel,
} from '../lib/inventory';
import { claimNextCursor } from '../lib/paginationCursor';
import { UNIT_PAGE_SIZE, refreshQuery } from '../lib/units';
import { ConnectionRestNotice } from './ConnectionRestNotice';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import { ErrorNote } from './ErrorAlert';
import { LoadingState } from './LoadingState';
import { QueryGate } from './QueryGate';
import type {
  GqlGetInventoryMovementsQuery,
  GqlInventoryMovementFieldsFragment,
  GqlInventoryMovementType,
  GqlListUnitCampaignRosterQuery,
  GqlUnitCampaignMembershipFieldsFragment,
} from '../types/graphql-generated';

type CatalogProduct = { productId: string; productName: string };
type ScoutOption = { profileId: string; label: string };

interface MovementFilters {
  productId: string;
  movementType: string;
  profileId: string;
  from: string;
  to: string;
}

const EMPTY_FILTERS: MovementFilters = { productId: '', movementType: '', profileId: '', from: '', to: '' };

const MOVEMENT_TYPES = Object.keys(MOVEMENT_TYPE_LABELS) as GqlInventoryMovementType[];

function filterVariables(unitCampaignId: string, filters: MovementFilters) {
  const dateRange = parseDateRange(filters.from, filters.to).dateRange;
  return {
    unitCampaignId,
    productId: filters.productId || undefined,
    movementType: (filters.movementType || undefined) as GqlInventoryMovementType | undefined,
    profileId: filters.profileId || undefined,
    dateRange,
    page: page(),
  };
}

type MovementConnection = NonNullable<GqlGetInventoryMovementsQuery['inventoryMovements']>;

type MovementVariables = ReturnType<typeof filterVariables>;

interface PageOutcome {
  nextCursor: string | null;
  hasMore: boolean;
  error: string | null;
}

interface LoadedMoreState extends PageOutcome {
  firstPage: MovementConnection | undefined;
  variables: MovementVariables;
  items: GqlInventoryMovementFieldsFragment[];
  loading: boolean;
}

const NO_CURSOR_ERROR = 'Could not load more movements because the server returned no next cursor.';
const STALLED_CURSOR_ERROR = 'Could not load more movements because the next page cursor did not advance.';

function nonEmptyCursor(value: string | null | undefined): string | null {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function initialLoadMoreState(
  firstPage: MovementConnection | undefined,
  variables: MovementVariables,
): LoadedMoreState {
  const base: LoadedMoreState = {
    firstPage,
    variables,
    items: [],
    nextCursor: null,
    hasMore: false,
    loading: false,
    error: null,
  };
  const info = firstPage?.pageInfo;
  if (!info?.hasNextPage) return base;
  const cursor = nonEmptyCursor(info.endCursor);
  if (!cursor) return { ...base, error: NO_CURSOR_ERROR };
  return { ...base, nextCursor: cursor, hasMore: true };
}

function nextPageOutcome(
  connection: MovementConnection,
  activeCursor: string,
  seenCursors: Set<string>,
): PageOutcome {
  const info = connection.pageInfo;
  if (!info?.hasNextPage) return { nextCursor: null, hasMore: false, error: null };
  const next = claimNextCursor(info.endCursor, activeCursor, seenCursors);
  if (next.ok) return { nextCursor: next.cursor, hasMore: true, error: null };
  return {
    nextCursor: null,
    hasMore: false,
    error: next.reason === 'no-cursor' ? NO_CURSOR_ERROR : STALLED_CURSOR_ERROR,
  };
}

async function fetchMovementPage(
  client: ReturnType<typeof useApolloClient>,
  variables: MovementVariables,
  cursor: string,
  signal: AbortSignal,
): Promise<MovementConnection> {
  const { data, error } = await client.query<GqlGetInventoryMovementsQuery>({
    query: GET_INVENTORY_MOVEMENTS,
    variables: { ...variables, page: { limit: INVENTORY_PAGE_SIZE, cursor } },
    fetchPolicy: 'no-cache',
    context: { fetchOptions: { signal } },
  });
  if (error) throw error;
  const connection = data?.inventoryMovements;
  if (!connection) throw new Error('Could not load more movements.');
  return connection;
}

function applyLoadedPage(
  prev: LoadedMoreState,
  connection: MovementConnection,
  outcome: PageOutcome,
): LoadedMoreState {
  return { ...prev, items: [...prev.items, ...(connection.items ?? [])], loading: false, ...outcome };
}

function applyLoadMoreFailure(prev: LoadedMoreState, err: unknown): LoadedMoreState {
  return {
    ...prev,
    loading: false,
    error: describeInventoryFailure(err, 'Could not load more movements.'),
  };
}

function useMovementPages(firstPage: MovementConnection | undefined, variables: MovementVariables) {
  const client = useApolloClient();
  const [more, setMore] = useState<LoadedMoreState>(() => initialLoadMoreState(firstPage, variables));
  const seenCursorsRef = useRef<Set<string>>(new Set());
  const abortRef = useRef<AbortController | null>(null);

  const matchesSource = more.firstPage === firstPage && more.variables === variables;
  const activeMore = useMemo(
    () => (matchesSource ? more : initialLoadMoreState(firstPage, variables)),
    [matchesSource, more, firstPage, variables],
  );

  const reset = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    const initial = initialLoadMoreState(firstPage, variables);
    seenCursorsRef.current = initial.nextCursor ? new Set([initial.nextCursor]) : new Set();
    setMore(initial);
  }, [firstPage, variables]);

  useEffect(() => {
    reset();
    return () => {
      abortRef.current?.abort();
      abortRef.current = null;
    };
  }, [reset]);

  const runLoadMore = useCallback(
    async (cursor: string) => {
      const controller = new AbortController();
      abortRef.current = controller;
      setMore((prev) => ({ ...prev, loading: true, error: null }));
      try {
        const connection = await fetchMovementPage(client, variables, cursor, controller.signal);
        if (!controller.signal.aborted) {
          const outcome = nextPageOutcome(connection, cursor, seenCursorsRef.current);
          setMore((prev) => applyLoadedPage(prev, connection, outcome));
        }
      } catch (err) {
        if (!controller.signal.aborted) setMore((prev) => applyLoadMoreFailure(prev, err));
      } finally {
        if (abortRef.current === controller) abortRef.current = null;
      }
    },
    [client, variables],
  );

  const loadMore = useCallback(async () => {
    if (!activeMore.hasMore || !activeMore.nextCursor || abortRef.current) return;
    await runLoadMore(activeMore.nextCursor);
  }, [activeMore.hasMore, activeMore.nextCursor, runLoadMore]);

  const firstItems = firstPage?.items;
  const rows = useMemo(() => [...(firstItems ?? []), ...activeMore.items], [firstItems, activeMore.items]);
  return { rows, more: activeMore, loadMore, reset };
}

export const InventoryMovementHistory: React.FC<{
  unitCampaignId: string;
  products: readonly CatalogProduct[];
  refreshToken: number;
}> = ({ unitCampaignId, products, refreshToken }) => {
  const [draft, setDraft] = useState<MovementFilters>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<MovementFilters>(EMPTY_FILTERS);
  const [filterError, setFilterError] = useState<string | null>(null);

  const variables = useMemo(() => filterVariables(unitCampaignId, applied), [unitCampaignId, applied]);
  const movements = useQuery<GqlGetInventoryMovementsQuery>(GET_INVENTORY_MOVEMENTS, { variables });
  const roster = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, {
    variables: { unitCampaignId, page: { limit: UNIT_PAGE_SIZE } },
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
  const { rows, more, loadMore, reset } = useMovementPages(movements.data?.inventoryMovements, variables);
  useTrailRefresh(movements, refreshToken, reset);
  const names = new Map(products.map((product) => [product.productId, product.productName]));
  const { scoutNames, scouts } = rosterLabelsOf(completeRoster.items);

  const apply = () => {
    const range = parseDateRange(draft.from, draft.to);
    if (range.error) {
      setFilterError(range.error);
      return;
    }
    setFilterError(null);
    setApplied(draft);
  };

  return (
    <Card variant="outlined">
      <CardContent>
        <Typography variant="h6" gutterBottom>
          Movement history
        </Typography>
        <FilterRow
          draft={draft}
          products={products}
          scouts={scouts}
          scoutsLoading={roster.loading || completeRoster.loadingRest}
          error={filterError}
          onChange={setDraft}
          onApply={apply}
        />
        <RosterNotices
          error={roster.error}
          loadingRest={completeRoster.loadingRest}
          failedRest={completeRoster.failedRest}
          onRetry={completeRoster.retry}
        />
        <QueryGate
          query={movements}
          loading={<LoadingState minHeight="200px" />}
          failure={
            <ErrorNote message={describeInventoryFailure(movements.error, 'Could not load the movement history.')} />
          }
        >
          <MovementTable rows={rows} names={names} scoutNames={scoutNames} hasMore={more.hasMore} />
          <LoadMoreFooter
            hasMore={more.hasMore}
            loading={more.loading}
            error={more.error}
            onLoadMore={() => void loadMore()}
          />
        </QueryGate>
      </CardContent>
    </Card>
  );
};

function rosterLabelsOf(items: readonly GqlUnitCampaignMembershipFieldsFragment[]): {
  scoutNames: Map<string, string>;
  scouts: ScoutOption[];
} {
  const scoutNames = new Map<string, string>();
  for (const member of items) {
    const name = member.scoutName.trim();
    if (name) scoutNames.set(member.profileId, name);
  }
  const scouts = [...new Map(
    items.map((member) => [
      member.profileId,
      { profileId: member.profileId, label: scoutNames.get(member.profileId) || 'Unknown Scout' },
    ]),
  ).values()].sort((a, b) => a.label.localeCompare(b.label));
  return { scoutNames, scouts };
}

const RosterNotices: React.FC<{
  error: unknown;
  loadingRest: boolean;
  failedRest: boolean;
  onRetry: () => void;
}> = ({ error, loadingRest, failedRest, onRetry }) => (
  <>
    <ErrorNote
      message={error ? describeInventoryFailure(error, 'Could not load the Scout list.') : null}
      data-testid="movement-roster-error"
    />
    <ConnectionRestNotice loading={loadingRest} failed={failedRest} />
    {failedRest ? (
      <Button size="small" onClick={onRetry} data-testid="movement-roster-retry">
        Retry loading Scouts
      </Button>
    ) : null}
  </>
);

function useTrailRefresh(movements: { refetch: () => Promise<unknown> }, refreshToken: number, reset: () => void): void {
  const seen = useRef(0);
  useEffect(() => {
    if (refreshToken === seen.current) return;
    seen.current = refreshToken;
    reset();
    void refreshQuery(() => movements.refetch());
  }, [movements, refreshToken, reset]);
}

const LoadMoreFooter: React.FC<{
  hasMore: boolean;
  loading: boolean;
  error: string | null;
  onLoadMore: () => void;
}> = ({ hasMore, loading, error, onLoadMore }) => (
  <Box sx={{ mt: 1 }}>
    {hasMore ? (
      <Button variant="outlined" size="small" onClick={onLoadMore} disabled={loading} data-testid="movement-load-more">
        {loading ? 'Loading…' : 'Load more'}
      </Button>
    ) : null}
    <ErrorNote message={error} />
  </Box>
);

const FilterRow: React.FC<{
  draft: MovementFilters;
  products: readonly CatalogProduct[];
  scouts: readonly ScoutOption[];
  scoutsLoading: boolean;
  error: string | null;
  onChange: (filters: MovementFilters) => void;
  onApply: () => void;
}> = ({ draft, products, scouts, scoutsLoading, error, onChange, onApply }) => (
  <Box sx={{ mb: 2 }}>
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} sx={{ mb: 1 }} alignItems="flex-end">
      <TextField
        select
        label="Product"
        value={draft.productId}
        onChange={(event) => onChange({ ...draft, productId: event.target.value })}
        size="small"
        data-testid="movement-filter-product"
      >
        <MenuItem value="">Every product</MenuItem>
        {products.map((product) => (
          <MenuItem key={product.productId} value={product.productId}>
            {product.productName}
          </MenuItem>
        ))}
      </TextField>
      <TextField
        select
        label="Movement type"
        value={draft.movementType}
        onChange={(event) => onChange({ ...draft, movementType: event.target.value })}
        size="small"
        data-testid="movement-filter-type"
      >
        <MenuItem value="">Every type</MenuItem>
        {MOVEMENT_TYPES.map((type) => (
          <MenuItem key={type} value={type}>
            {MOVEMENT_TYPE_LABELS[type]}
          </MenuItem>
        ))}
      </TextField>
      <TextField
        select
        label="Scout"
        value={draft.profileId}
        onChange={(event) => onChange({ ...draft, profileId: event.target.value })}
        size="small"
        disabled={scoutsLoading}
        helperText={scoutsLoading ? 'Loading Scouts…' : undefined}
        data-testid="movement-filter-scout"
      >
        <MenuItem value="">Every Scout</MenuItem>
        {scouts.map((scout) => (
          <MenuItem key={scout.profileId} value={scout.profileId}>
            {scout.label}
          </MenuItem>
        ))}
      </TextField>
      <TextField
        label="From"
        value={draft.from}
        onChange={(event) => onChange({ ...draft, from: event.target.value })}
        size="small"
        placeholder="YYYY-MM-DD"
        data-testid="movement-filter-from"
      />
      <TextField
        label="To"
        value={draft.to}
        onChange={(event) => onChange({ ...draft, to: event.target.value })}
        size="small"
        placeholder="YYYY-MM-DD"
        data-testid="movement-filter-to"
      />
      <Button variant="outlined" onClick={onApply} data-testid="movement-filter-apply">
        Apply filters
      </Button>
    </Stack>
    <ErrorNote message={error} />
  </Box>
);

const MovementTable: React.FC<{
  rows: GqlInventoryMovementFieldsFragment[];
  names: ReadonlyMap<string, string>;
  scoutNames: ReadonlyMap<string, string>;
  hasMore: boolean;
}> = ({ rows, names, scoutNames, hasMore }) => (
  <Box sx={{ overflowX: 'auto' }}>
    <Table size="small">
      <TableHead>
        <TableRow>
          <TableCell>When</TableCell>
          <TableCell>Product</TableCell>
          <TableCell>Type</TableCell>
          <TableCell>What moved</TableCell>
          <TableCell>Reason</TableCell>
          <TableCell>Scout</TableCell>
          <TableCell>Recorded by</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {rows.map((movement) => (
          <MovementRow key={movement.movementId} movement={movement} names={names} scoutNames={scoutNames} />
        ))}
        {rows.length === 0 ? <NoMovementsRow /> : null}
      </TableBody>
    </Table>
    <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }} data-testid="movement-count">
      {`${rows.length} ${rows.length === 1 ? 'movement' : 'movements'}${hasMore ? ' shown (more available)' : ''}`}
    </Typography>
  </Box>
);

const MovementRow: React.FC<{
  movement: GqlInventoryMovementFieldsFragment;
  names: ReadonlyMap<string, string>;
  scoutNames: ReadonlyMap<string, string>;
}> = ({ movement, names, scoutNames }) => (
  <TableRow data-testid={`movement-row-${movement.movementId}`}>
    <TableCell data-testid={`movement-when-${movement.movementId}`}>{formatMoment(movement.occurredAt)}</TableCell>
    <TableCell>{productLabel(names, movement.productId)}</TableCell>
    <TableCell data-testid={`movement-type-${movement.movementId}`}>
      {movementTypeLabel(movement.movementType)}
    </TableCell>
    <TableCell data-testid={`movement-delta-${movement.movementId}`}>{movementDeltas(movement)}</TableCell>
    <TableCell data-testid={`movement-reason-${movement.movementId}`}>{movement.reason ?? '—'}</TableCell>
    <TableCell>
      {movement.profileId ? scoutNames.get(movement.profileId) || 'Unknown Scout' : '—'}
    </TableCell>
    <TableCell data-testid={`movement-actor-${movement.movementId}`}>
      {movement.actorDisplayName || 'Unknown account'}
    </TableCell>
  </TableRow>
);

const NoMovementsRow: React.FC = () => (
  <TableRow>
    <TableCell colSpan={7}>
      <Box sx={{ p: 2 }}>
        <Typography color="text.secondary">No movements match these filters.</Typography>
      </Box>
    </TableCell>
  </TableRow>
);
