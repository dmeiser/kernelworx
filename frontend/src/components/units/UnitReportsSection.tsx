/**
 * UnitReportsSection - unit-scoped campaign reports (Show & Sell, Seller
 * Report, Inventory & Council Needs) for one unit's selected campaign.
 *
 * This is the unit-scoped home for the reporting suite that used to live on
 * the retired CampaignReportsPage's unit mode: the unit is fixed (the route's
 * unit), and the campaign comes from the unit's campaign list — pre-selected
 * from the optional `selectedCampaignParam` route segment (the bare campaign
 * UUID, or a legacy `UC#` composite re-composed by `ensureUnitCampaignId`)
 * or, without a param, the deterministic latest-campaign pick
 * (`selectLatestUnitCampaign`). The section loads the campaign's full
 * reporting snapshot (UNIT_CAMPAIGN_DATASET) together with the fully
 * paginated, PII-redacted order lines (UNIT_CAMPAIGN_ORDER_LINES, walked to
 * completion by `loadAllUnitOrderLines` — a failed or malformed page fails
 * loudly instead of silently truncating) as ONE atomic cycle
 * (`useUnitReportSnapshot`) and renders them through UnitReportsPanel. Both
 * halves commit together, so the panel only renders once BOTH have settled
 * for the selected campaign: a Refresh never mixes a pre-refresh dataset
 * with post-refresh lines, and the Seller Report numbers (and exports) are
 * never understated or drawn from another campaign's lines mid-walk. Money
 * is integer cents everywhere.
 *
 * The selection lives in local state, synchronized with the route param by
 * the same ref-tracked param-transition pattern the old page used: a param
 * the effect has not seen yet is a route-driven transition (Back/Forward or
 * an in-app link under the pathless layout route) and wins the selection; an
 * unchanged param is the old URL a dropdown pick has not navigated away from
 * yet, and must not clobber the new selection back to it. Dropdown picks
 * notify the page through `onSelectCampaign` so the URL stays canonical.
 */

import React, { useEffect, useRef, useState } from 'react';
import type { ApolloClient } from '@apollo/client';
import { useApolloClient } from '@apollo/client/react';
import { Alert, Button, MenuItem, Stack, TextField, Typography } from '@mui/material';
import { UnitReportsPanel, type UnitReportTabValue } from '../reports/UnitReportsPanel';
import { EmptyState } from '../EmptyState';
import { LoadingState } from '../LoadingState';
import { UNIT_CAMPAIGN_DATASET, UNIT_CAMPAIGN_ORDER_LINES } from '../../lib/reportingGraphql';
import {
  adaptUnitCampaignDataset,
  loadAllUnitOrderLines,
  type UnitCampaignOrderLineInput,
  type UnitOrderPageFetcher,
  type UnitOrderPageInput,
} from '../../lib/reports';
import { formatPrintTimestamp } from '../../lib/printSheets';
import { ensureUnitCampaignId } from '../../lib/ids';
import { selectLatestUnitCampaign, type UnitCampaign } from './UnitCard';
import type {
  GqlUnitCampaignDatasetQuery,
  GqlUnitCampaignOrderLinesQuery,
  GqlUnitFieldsFragment,
} from '../../types';

export interface UnitReportsSectionProps {
  unit: GqlUnitFieldsFragment;
  /** Optional campaign param from `/units/:unitId/reports/:unitCampaignId` (bare UUID or composite). */
  selectedCampaignParam?: string;
  /** Called when the user picks a campaign from the dropdown so the URL stays canonical. */
  onSelectCampaign?: (unitCampaignId: string) => void;
}

/** The unit campaign dataset exactly as UNIT_CAMPAIGN_DATASET returns it. */
type RawUnitDataset = GqlUnitCampaignDatasetQuery['unitCampaignDataset'];
/** One order line exactly as UNIT_CAMPAIGN_ORDER_LINES returns it. */
type RawOrderLine = GqlUnitCampaignOrderLinesQuery['unitCampaignOrderLines']['items'][number];

/** The Error for any thrown value (Apollo's ErrorLike included); a non-Error throw becomes an Error carrying its string form. */
const toSnapshotError = (err: unknown): Error => (err instanceof Error ? err : new Error(String(err)));

/** One order line as the report loader's structural input, sellerName normalized to null. */
const toOrderLineInput = (item: RawOrderLine): UnitCampaignOrderLineInput => ({
  orderId: item.orderId,
  profileId: item.profileId,
  campaignId: item.campaignId,
  sellerName: item.sellerName ?? null,
  orderDate: item.orderDate,
  productId: item.productId,
  productName: item.productName,
  quantity: item.quantity,
  fulfilledQuantity: item.fulfilledQuantity,
  pricePerUnitCents: item.pricePerUnitCents,
  subtotalCents: item.subtotalCents,
});

/** Dropdown label for a campaign: its name and year. */
const campaignLabel = (campaign: { campaignName: string; campaignYear: number }): string =>
  `${campaign.campaignName} ${campaign.campaignYear}`;

/**
 * The campaign the param names: the composed composite id or the raw param,
 * matched against the unit's campaign list (undefined when it names none).
 * The direct raw-param match is a just-in-case fallback for a campaign list
 * that carries bare (non-composite) ids.
 */
const paramCampaignMatch = (
  campaigns: ReadonlyArray<UnitCampaign>,
  composedParamId: string | null,
  rawParam: string | undefined,
): UnitCampaign | undefined => {
  if (composedParamId === null) {
    return undefined;
  }
  return campaigns.find(
    (campaign) => campaign.unitCampaignId === composedParamId || campaign.unitCampaignId === rawParam,
  );
};

/** The selection when no route param wins: the current selection while it is
 * still one of the unit's campaigns, else the deterministic latest-campaign pick. */
const fallbackCampaignId = (campaigns: ReadonlyArray<UnitCampaign>, currentId: string | null): string | null => {
  if (currentId !== null && campaigns.some((campaign) => campaign.unitCampaignId === currentId)) {
    return currentId;
  }
  return selectLatestUnitCampaign(campaigns)?.unitCampaignId ?? null;
};

/**
 * The selected campaign id and the dropdown pick handler. Pre-selection
 * follows the route param; a param the effect has not seen yet (a Back/Forward
 * or link transition under the preserved mount) wins the selection, while an
 * unchanged param — the old URL a dropdown pick has not navigated away from
 * yet — must not clobber the new selection back to it (the same
 * last-applied-param ref rule the retired CampaignReportsPage used).
 */
const useCampaignSelection = (
  unit: GqlUnitFieldsFragment,
  selectedCampaignParam: string | undefined,
  onSelectCampaign: ((unitCampaignId: string) => void) | undefined,
) => {
  const campaigns = unit.campaigns;
  const [selectedCampaignId, setSelectedCampaignId] = useState<string | null>(null);
  const lastParamCampaignIdRef = useRef<string | null | undefined>(undefined);
  const requestedCampaignId =
    selectedCampaignParam !== undefined ? ensureUnitCampaignId(unit.unitId, selectedCampaignParam) : null;

  useEffect(() => {
    if (campaigns.length === 0) {
      setSelectedCampaignId(null);
      return;
    }
    const paramChanged = requestedCampaignId !== lastParamCampaignIdRef.current;
    lastParamCampaignIdRef.current = requestedCampaignId;
    const routed = paramChanged ? paramCampaignMatch(campaigns, requestedCampaignId, selectedCampaignParam) : undefined;
    setSelectedCampaignId((current) => routed?.unitCampaignId ?? fallbackCampaignId(campaigns, current));
  }, [campaigns, requestedCampaignId, selectedCampaignParam]);

  const handleSelectCampaign = (nextCampaignId: string) => {
    setSelectedCampaignId(nextCampaignId);
    onSelectCampaign?.(nextCampaignId);
  };

  return { selectedCampaignId, handleSelectCampaign };
};

/** One page of the unit campaign's order lines, fetched for the pagination loader. */
const fetchOrderLinePage = async (
  client: ApolloClient,
  unitCampaignId: string,
  nextToken: string | null,
): Promise<UnitOrderPageInput> => {
  const result = await client.query<GqlUnitCampaignOrderLinesQuery>({
    query: UNIT_CAMPAIGN_ORDER_LINES,
    variables: { unitCampaignId, nextToken },
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  // With errorPolicy 'all' (and Apollo v4's non-throwing client.query), GraphQL errors land on result.error.
  if (result.error) {
    throw result.error;
  }
  const connection = result.data?.unitCampaignOrderLines;
  if (connection === undefined) {
    throw new Error('Unit campaign order lines returned no data');
  }
  return { items: connection.items.map(toOrderLineInput), nextToken: connection.nextToken ?? null };
};

/** Fetches one unit campaign's reporting dataset snapshot; a missing connection fails loudly. */
const fetchUnitCampaignDataset = async (client: ApolloClient, unitCampaignId: string): Promise<RawUnitDataset> => {
  const result = await client.query<GqlUnitCampaignDatasetQuery>({
    query: UNIT_CAMPAIGN_DATASET,
    variables: { unitCampaignId },
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  // With errorPolicy 'all' (and Apollo v4's non-throwing client.query), GraphQL errors land on result.error.
  if (result.error) {
    throw result.error;
  }
  const dataset = result.data?.unitCampaignDataset ?? null;
  if (dataset === null) {
    throw new Error('Unit campaign dataset returned no data');
  }
  return dataset;
};

/**
 * One campaign's fully settled reporting snapshot: the campaign BOTH halves
 * were fetched for, the dataset, the walked order lines, the success instant
 * (the panel's generated-at stamp), the in-flight flag, and the failure. The
 * two halves commit ATOMICALLY — the panel renders only once both landed for
 * the selected campaign — so a Refresh can never mix a pre-refresh dataset
 * with post-refresh lines (or the other way around). `forCampaignId` ties the
 * snapshot to the campaign it was walked for: a campaign switch drops the
 * previous campaign's snapshot before the new cycle starts, and a
 * same-campaign Refresh keeps the previous snapshot in state but reports
 * loading, so the panel (and the section's lifted sub-tab) is replaced by the
 * loading state until the fresh pair lands.
 */
interface UnitReportSnapshot {
  forCampaignId: string | null;
  dataset: RawUnitDataset | null;
  orderLines: UnitCampaignOrderLineInput[];
  loadedAtIso: string | null;
  loading: boolean;
  error: Error | null;
}

/** The settled-empty snapshot for a section with no selected campaign. */
const EMPTY_SNAPSHOT: UnitReportSnapshot = {
  forCampaignId: null,
  dataset: null,
  orderLines: [],
  loadedAtIso: null,
  loading: false,
  error: null,
};

/**
 * The unit campaign's reporting snapshot as ONE atomic cycle per
 * (unitCampaignId, refreshNonce): the UNIT_CAMPAIGN_DATASET query AND the
 * fully paginated UNIT_CAMPAIGN_ORDER_LINES walk run together in a single
 * `Promise.all` and commit only when both succeed. The walk fails loudly —
 * never silently truncates — and an aborted cycle (campaign switch, unmount,
 * or a superseded Refresh) swallows its own resolution and error.
 */
const useUnitReportSnapshot = (unitCampaignId: string | null, refreshNonce: number) => {
  const client = useApolloClient();
  const [snapshot, setSnapshot] = useState<UnitReportSnapshot>(() => ({
    ...EMPTY_SNAPSHOT,
    loading: unitCampaignId !== null,
  }));

  useEffect(() => {
    if (unitCampaignId === null) {
      setSnapshot(EMPTY_SNAPSHOT);
      return;
    }
    const controller = new AbortController();
    setSnapshot((prev) =>
      prev.forCampaignId === unitCampaignId
        ? // Refresh: the previous snapshot stays in state, but loading hides it.
          { ...prev, loading: true, error: null }
        : // Campaign switch or first load: drop the previous campaign's snapshot.
          { ...EMPTY_SNAPSHOT, forCampaignId: unitCampaignId, loading: true },
    );
    const fetchPage: UnitOrderPageFetcher = (pageCampaignId, nextToken) =>
      fetchOrderLinePage(client, pageCampaignId, nextToken);
    void Promise.all([
      fetchUnitCampaignDataset(client, unitCampaignId),
      loadAllUnitOrderLines(fetchPage, unitCampaignId, { signal: controller.signal }),
    ])
      .then(([dataset, orderLines]) => {
        if (controller.signal.aborted) {
          return;
        }
        setSnapshot({
          forCampaignId: unitCampaignId,
          dataset,
          orderLines,
          loadedAtIso: new Date().toISOString(),
          loading: false,
          error: null,
        });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setSnapshot((prev) => ({
          ...prev,
          forCampaignId: unitCampaignId,
          loading: false,
          error: toSnapshotError(err),
        }));
      });
    return () => {
      controller.abort();
    };
  }, [client, unitCampaignId, refreshNonce]);

  return snapshot;
};

/**
 * True while the panel must not render: the atomic cycle is still in flight
 * (initial load, campaign switch, OR Refresh), the snapshot does not belong to
 * the selected campaign, or its dataset is missing or names a different
 * campaign than the selection. Every Refresh shows the loading state — the
 * dataset and the re-walked lines commit together, so a mixed pre/post-refresh
 * pair can never reach the panel.
 */
const isSnapshotPending = (snapshot: UnitReportSnapshot, selectedCampaignId: string | null): boolean =>
  snapshot.loading ||
  snapshot.forCampaignId !== selectedCampaignId ||
  snapshot.dataset === null ||
  snapshot.dataset.unitCampaignId !== selectedCampaignId;

/** The panel's generation stamp: the snapshot's success instant formatted in
 * the unit's timezone ('' until a cycle has succeeded and the dataset has landed). */
const formatGeneratedAt = (loadedAtIso: string | null, dataset: RawUnitDataset | null): string => {
  if (loadedAtIso === null || dataset === null) {
    return '';
  }
  return formatPrintTimestamp(loadedAtIso, dataset.unitTimezone);
};

interface ReportErrorWithRetryProps {
  message: string;
  onRetry: () => void;
}

/** A failed report load: the error message beside a Retry button that restarts the load. */
const ReportErrorWithRetry: React.FC<ReportErrorWithRetryProps> = ({ message, onRetry }) => (
  <Alert severity="error">
    <Stack direction="row" spacing={2} alignItems="center">
      <Typography variant="body2">{message}</Typography>
      <Button size="small" variant="outlined" onClick={onRetry}>
        Retry
      </Button>
    </Stack>
  </Alert>
);

interface CampaignSelectFieldProps {
  campaigns: ReadonlyArray<UnitCampaign>;
  selectedCampaignId: string | null;
  onSelectCampaign: (campaignId: string) => void;
}

/** The campaign dropdown: the unit's campaigns by name and year. */
const CampaignSelectField: React.FC<CampaignSelectFieldProps> = ({
  campaigns,
  selectedCampaignId,
  onSelectCampaign,
}) => (
  <TextField
    select
    label="Campaign"
    value={selectedCampaignId ?? ''}
    onChange={(event) => onSelectCampaign(event.target.value)}
    inputProps={{ 'data-testid': 'unit-reports-campaign-select' }}
    fullWidth
  >
    {campaigns.map((campaign) => (
      <MenuItem key={campaign.unitCampaignId} value={campaign.unitCampaignId}>
        {campaignLabel(campaign)}
      </MenuItem>
    ))}
  </TextField>
);

interface UnitReportsAreaProps {
  dataset: RawUnitDataset | null;
  orderLines: UnitCampaignOrderLineInput[];
  /** True until the atomic dataset+order-line cycle for the selected campaign
   * has settled: the panel must not render against missing, stale, or mixed
   * snapshot halves. */
  pending: boolean;
  error: Error | null;
  generatedAt: string;
  onRefresh: () => void;
  activeTab: UnitReportTabValue;
  onTabChange: (tab: UnitReportTabValue) => void;
}

/**
 * The report area: a failed cycle with Retry, the loading state (initial
 * load, campaign switch, Refresh, or a snapshot that does not belong to the
 * selected campaign), or the three report tabs. The section owns
 * `activeReportTab`, so the loading state never resets the user's sub-tab —
 * it comes back when the fresh snapshot commits.
 */
const UnitReportsArea: React.FC<UnitReportsAreaProps> = ({
  dataset,
  orderLines,
  pending,
  error,
  generatedAt,
  onRefresh,
  activeTab,
  onTabChange,
}) => {
  if (error !== null) {
    return <ReportErrorWithRetry message={error.message} onRetry={onRefresh} />;
  }
  if (dataset === null || pending) {
    return <LoadingState minHeight="200px" />;
  }
  return (
    <UnitReportsPanel
      dataset={adaptUnitCampaignDataset(dataset)}
      orderLines={orderLines}
      generatedAt={generatedAt}
      onRefresh={onRefresh}
      activeTab={activeTab}
      onTabChange={onTabChange}
    />
  );
};

/** Unit-scoped campaign reports for one unit: the campaign selector over the
 * three report tabs (Show & Sell, Seller Report, Inventory & Council Needs). */
export const UnitReportsSection: React.FC<UnitReportsSectionProps> = ({
  unit,
  selectedCampaignParam,
  onSelectCampaign,
}) => {
  const campaigns = unit.campaigns;
  const { selectedCampaignId, handleSelectCampaign } = useCampaignSelection(
    unit,
    selectedCampaignParam,
    onSelectCampaign,
  );
  const [activeReportTab, setActiveReportTab] = useState<UnitReportTabValue>('show-sell');
  const [refreshNonce, setRefreshNonce] = useState(0);
  const snapshot = useUnitReportSnapshot(selectedCampaignId, refreshNonce);

  const handleRefresh = () => {
    // One atomic cycle: the dataset refetch and the order-line re-walk commit
    // together, so the panel never renders a mixed pre/post-refresh pair.
    setRefreshNonce((nonce) => nonce + 1);
  };

  if (campaigns.length === 0) {
    return (
      <EmptyState message="No campaigns yet for this unit. Create a campaign on the Campaigns tab to generate reports." />
    );
  }

  return (
    <Stack spacing={2}>
      <CampaignSelectField
        campaigns={campaigns}
        selectedCampaignId={selectedCampaignId}
        onSelectCampaign={handleSelectCampaign}
      />
      <UnitReportsArea
        dataset={snapshot.dataset}
        orderLines={snapshot.orderLines}
        pending={isSnapshotPending(snapshot, selectedCampaignId)}
        error={snapshot.error}
        generatedAt={formatGeneratedAt(snapshot.loadedAtIso, snapshot.dataset)}
        onRefresh={handleRefresh}
        activeTab={activeReportTab}
        onTabChange={setActiveReportTab}
      />
    </Stack>
  );
};
