/**
 * CampaignReportsPage - generate and export unit and scout reports in the
 * browser (Slice 6A reporting suite).
 *
 * Two report modes behind the top tabs:
 *
 * 1. Unit Reports - the unit admin's view. Pick one of the caller's units
 *    (MY_UNITS), then one of its campaigns (GET_UNIT); the page loads the
 *    unit's full campaign snapshot (UNIT_CAMPAIGN_DATASET) together with the
 *    fully paginated, PII-redacted order lines (UNIT_CAMPAIGN_ORDER_LINES,
 *    walked to completion by loadAllUnitOrderLines) and renders them through
 *    UnitReportsPanel. Money is integer cents everywhere; a failed or
 *    malformed order-line page fails loudly instead of silently truncating.
 *
 * 2. My Scout Report - the participant's view. Pick the caller's seller
 *    profile (LIST_MY_PROFILES), then one of its campaigns
 *    (LIST_CAMPAIGNS_BY_PROFILE); the page loads the participant-safe scout
 *    dataset (SCOUT_CAMPAIGN_DATASET) and the caller's own orders
 *    (LIST_SCOUT_REPORT_ORDERS, walked across nextToken pages, a narrow
 *    projection with zero buyer PII and zero fulfillments) and renders them
 *    through ScoutReportPanel. No finalization IDs, actor IDs, cash, or other
 *    scouts' data ever reach this surface (SEC-PARTICIPANT-PROJECTION).
 *
 * Clean slash URLs carry the state (no query strings): `/campaign-reports`
 * and `/campaign-reports/:mode` pick the tab (`scout` opens the scout tab,
 * anything else the unit tab), and `/campaign-reports/unit/:unitId/:unitCampaignId`
 * pre-selects the unit and unit campaign (the bare campaign UUID in the last
 * segment is re-composed into the composite database id by
 * `ensureUnitCampaignId`). Switching tabs or selections navigates with
 * `replace: true`, so a hard refresh always restores the active mode and
 * selection with zero query strings. Legacy query-string bookmarks
 * (`?mode=`, `?unitId=`, `?unitCampaignId=`) are silently redirected into the
 * canonical slash paths (replace), like every other migrated page. Because
 * the pathless layout route keeps this page mounted across `/campaign-reports`
 * URL transitions, the selection follows the route params on Back/Forward and
 * in-app link transitions instead of blocking them.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Navigate, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import type { ApolloClient } from '@apollo/client';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Alert, Box, Button, MenuItem, Stack, Tab, Tabs, TextField, Typography } from '@mui/material';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { UnitReportsPanel, type UnitReportTabValue } from '../components/reports/UnitReportsPanel';
import { ScoutReportPanel } from '../components/reports/ScoutReportPanel';
import { MY_UNITS, GET_UNIT } from '../lib/unitGraphql';
import { LIST_MY_SHARES, LIST_CAMPAIGNS_BY_PROFILE } from '../lib/graphql';
import { fetchAllMyProfiles, type MyProfile } from '../lib/myProfiles';
import {
  UNIT_CAMPAIGN_DATASET,
  UNIT_CAMPAIGN_ORDER_LINES,
  SCOUT_CAMPAIGN_DATASET,
  LIST_SCOUT_REPORT_ORDERS,
  type ListScoutReportOrdersQuery,
  type ListScoutReportOrdersVariables,
} from '../lib/reportingGraphql';
import {
  adaptUnitCampaignDataset,
  loadAllUnitOrderLines,
  type UnitCampaignOrderLineInput,
  type ScoutOrderInput,
} from '../lib/reports';
import { formatPrintTimestamp } from '../lib/printSheets';
import { ensureUnitCampaignId, toUnitCampaignUrlId } from '../lib/ids';
import type {
  GqlMyUnitsQuery,
  GqlGetUnitQuery,
  GqlUnitCampaignDatasetQuery,
  GqlUnitCampaignOrderLinesQuery,
  GqlScoutCampaignDatasetQuery,
  GqlListMySharesQuery,
  GqlListCampaignsByProfileQuery,
} from '../types/graphql-generated';

/** The two report modes behind the top tabs. */
type ReportMode = 'unit' | 'scout';

/** One unit as MY_UNITS / GET_UNIT return it. */
type UnitRecord = GqlMyUnitsQuery['myUnits'][number];
/** One unit campaign of a unit. */
type UnitCampaignRecord = UnitRecord['campaigns'][number];
/** One campaign of a profile as LIST_CAMPAIGNS_BY_PROFILE returns it. */
type ProfileCampaignRecord = GqlListCampaignsByProfileQuery['listCampaignsByProfile']['campaigns'][number];
/** The unit campaign dataset exactly as UNIT_CAMPAIGN_DATASET returns it. */
type RawUnitDataset = GqlUnitCampaignDatasetQuery['unitCampaignDataset'];
/** One order line exactly as UNIT_CAMPAIGN_ORDER_LINES returns it. */
type RawOrderLine = GqlUnitCampaignOrderLinesQuery['unitCampaignOrderLines']['items'][number];
/** The scout dataset exactly as SCOUT_CAMPAIGN_DATASET returns it. */
type RawScoutDataset = GqlScoutCampaignDatasetQuery['scoutCampaignDataset'];
/** One order exactly as LIST_SCOUT_REPORT_ORDERS returns it. */
type RawOrder = ListScoutReportOrdersQuery['listOrdersByCampaign']['orders'][number];
/** One orders connection page of LIST_SCOUT_REPORT_ORDERS. */
type ScoutReportConnection = ListScoutReportOrdersQuery['listOrdersByCampaign'];

/** The route params this page reads across its three slash-URL shapes. */
type ReportRouteParams = {
  mode?: string;
  unitId?: string;
  unitCampaignId?: string;
};

/** The tab's mode for the :mode path segment: scout when "scout", unit otherwise. */
const modeFromRouteParam = (modeParam: string | undefined): ReportMode => (modeParam === 'scout' ? 'scout' : 'unit');

/** The unit id to preselect: the :unitId path-segment match when present, else the first unit's id. */
const pickUnitId = (units: UnitRecord[], requestedUnitId: string | null): string => {
  const requested = requestedUnitId === null ? undefined : units.find((unit) => unit.unitId === requestedUnitId);
  return (requested ?? units[0]).unitId;
};

/** The campaign id to preselect: the :unitCampaignId path-segment match when present, else the first campaign's id. */
const pickUnitCampaignId = (campaigns: UnitCampaignRecord[], requestedCampaignId: string | null): string => {
  const requested =
    requestedCampaignId === null ? undefined : campaigns.find((campaign) => campaign.unitCampaignId === requestedCampaignId);
  return (requested ?? campaigns[0]).unitCampaignId;
};

/** The :unitId route param when it names one of the caller's units (undefined
 * otherwise): under the pathless layout route the selection must follow the
 * route on every transition (Back/Forward and in-app links keep this page
 * mounted), so a known param wins over the previous selection. */
const knownRequestedUnitId = (units: UnitRecord[], requestedUnitId: string | undefined): string | undefined =>
  requestedUnitId !== undefined && units.some((unit) => unit.unitId === requestedUnitId) ? requestedUnitId : undefined;

/** The unit selection when no :unitId param names a known unit: the current
 * selection while it is still valid, else the param match or the first unit. */
const fallbackUnitId = (
  units: UnitRecord[],
  selectedUnitId: string | null,
  requestedUnitId: string | undefined,
): string => {
  if (selectedUnitId !== null && units.some((unit) => unit.unitId === selectedUnitId)) {
    return selectedUnitId;
  }
  return pickUnitId(units, requestedUnitId ?? null);
};

/** The :unitCampaignId route param (re-composed into the composite database
 * id) when it names one of the selected unit's campaigns (null otherwise). */
const knownRequestedCampaignId = (
  campaigns: UnitCampaignRecord[],
  requestedCampaignId: string | null,
): string | null =>
  requestedCampaignId !== null && campaigns.some((campaign) => campaign.unitCampaignId === requestedCampaignId)
    ? requestedCampaignId
    : null;

/** The campaign selection when no :unitCampaignId param names a known campaign:
 * the current selection while it is still valid, else the param match or the
 * first campaign. */
const fallbackCampaignId = (
  campaigns: UnitCampaignRecord[],
  selectedCampaignId: string | null,
  requestedCampaignId: string | null,
): string => {
  if (selectedCampaignId !== null && campaigns.some((campaign) => campaign.unitCampaignId === selectedCampaignId)) {
    return selectedCampaignId;
  }
  return pickUnitCampaignId(campaigns, requestedCampaignId);
};

/** Dropdown label for a unit: type + number plus display name (or `city, state`) so same-number units stay distinguishable. */
const unitLabel = (unit: UnitRecord): string =>
  `${unit.unitType} ${unit.unitNumber} (${unit.displayName || `${unit.city}, ${unit.state}`})`;

/** Dropdown label for a campaign: its name and year. */
const campaignLabel = (campaign: { campaignName: string; campaignYear: number }): string =>
  `${campaign.campaignName} ${campaign.campaignYear}`;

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

/** The caller's own orders as the scout report's structural inputs. */
const mapScoutOrders = (orders: RawOrder[] | undefined): ScoutOrderInput[] =>
  (orders ?? []).map((order) => ({
    orderId: order.orderId,
    orderDate: order.orderDate,
    status: order.status ?? undefined,
    totalAmountCents: order.totalAmountCents,
    lineItems: order.lineItems.map((lineItem) => ({
      productId: lineItem.productId,
      productName: lineItem.productName,
      quantity: lineItem.quantity,
      pricePerUnitCents: lineItem.pricePerUnitCents,
      subtotalCents: lineItem.subtotalCents,
      fulfilledQuantity: lineItem.fulfilledQuantity ?? 0,
    })),
  }));

/** The failure shape the report areas render: anything carrying a message (Apollo's ErrorLike and Error both satisfy it). */
type ReportFailure = { message: string };

/** The Error for any thrown value; a non-Error throw becomes an Error carrying its string form. */
const toWalkError = (err: unknown): ReportFailure => (err instanceof Error ? err : new Error(String(err)));

/** The first of two failures, if either failed (undefined when both are clean). */
const firstError = (first: ReportFailure | undefined, second: ReportFailure | undefined): ReportFailure | undefined =>
  first ?? second;

interface SelectFieldProps {
  label: string;
  testId: string;
  value: string | null;
  options: Array<{ id: string; label: string }>;
  onSelect: (id: string) => void;
}

/** One dropdown selector: a labelled MUI select over id/label options. */
const SelectField: React.FC<SelectFieldProps> = ({ label, testId, value, options, onSelect }) => (
  <TextField
    select
    label={label}
    value={value ?? ''}
    onChange={(event) => onSelect(event.target.value)}
    inputProps={{ 'data-testid': testId }}
    fullWidth
  >
    {options.map((option) => (
      <MenuItem key={option.id} value={option.id}>
        {option.label}
      </MenuItem>
    ))}
  </TextField>
);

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

interface ReportModeTabsProps {
  mode: ReportMode;
  onChange: (mode: ReportMode) => void;
}

/** The two report-mode tabs above the report content. */
const ReportModeTabs: React.FC<ReportModeTabsProps> = ({ mode, onChange }) => (
  <Box sx={{ borderBottom: 1, borderColor: 'divider' }}>
    <Tabs value={mode} onChange={(_, newValue) => onChange(newValue as ReportMode)} aria-label="Report Mode Tabs">
      <Tab label="Unit Reports" value="unit" data-testid="report-mode-tab-unit" />
      <Tab label="My Scout Report" value="scout" data-testid="report-mode-tab-scout" />
    </Tabs>
  </Box>
);

/**
 * The report mode from the :mode path segment (never query strings). Switching
 * tabs navigates to `/campaign-reports/unit` or `/campaign-reports/scout`
 * with `replace: true`, so a hard refresh keeps the active mode.
 */
const useReportMode = (): { mode: ReportMode; setMode: (mode: ReportMode) => void } => {
  const { mode: modeParam } = useParams<ReportRouteParams>();
  const navigate = useNavigate();
  const mode = modeFromRouteParam(modeParam);
  const setMode = useCallback(
    (nextMode: ReportMode) => {
      void navigate(`/campaign-reports/${nextMode}`, { replace: true });
    },
    [navigate],
  );
  return { mode, setMode };
};

/** The caller's units, the selected unit id (auto-selected from the :unitId segment or the first), and its query state. */
const useUnitSelection = () => {
  const { unitId: requestedUnitId } = useParams<ReportRouteParams>();
  const navigate = useNavigate();
  const { data, loading, error } = useQuery<GqlMyUnitsQuery>(MY_UNITS, { fetchPolicy: 'network-only' });
  const units = useMemo(() => data?.myUnits ?? [], [data]);
  const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null);
  // The :unitId param the selection effect last reconciled against. A param
  // the effect has not seen yet is a route-driven transition (Back/Forward or
  // an in-app link under the pathless layout route) and wins the selection;
  // an unchanged param is the OLD url a dropdown pick has not navigated away
  // from yet, and must not clobber the new selection back to it.
  const lastParamUnitIdRef = useRef<string | undefined>(undefined);

  useEffect(() => {
    if (units.length === 0) {
      return;
    }
    const paramChanged = requestedUnitId !== lastParamUnitIdRef.current;
    lastParamUnitIdRef.current = requestedUnitId;
    const routed = paramChanged ? knownRequestedUnitId(units, requestedUnitId) : undefined;
    setSelectedUnitId(routed ?? fallbackUnitId(units, selectedUnitId, requestedUnitId));
  }, [units, selectedUnitId, requestedUnitId]);

  // The dropdown pick points the URL at the bare unit route first — the new
  // unit's campaigns are not loaded yet, so no campaign segment can be
  // composed — and useSelectionUrlSync republishes the full selection once
  // the new unit's campaign list settles.
  const selectUnit = useCallback(
    (unitId: string) => {
      setSelectedUnitId(unitId);
      void navigate('/campaign-reports/unit', { replace: true });
    },
    [navigate],
  );

  return { units, loading, error, selectedUnitId, selectUnit };
};

/**
 * The selected unit's campaigns, the selected campaign id (auto-selected from
 * the :unitCampaignId segment or the first), and its query state. The URL
 * segment is the bare campaign UUID; `ensureUnitCampaignId` re-composes the
 * composite database id (`UC#<unitId>#<uuid>`).
 */
const useUnitCampaignSelection = (selectedUnitId: string | null) => {
  const { unitId: unitIdParam, unitCampaignId: unitCampaignIdParam } = useParams<ReportRouteParams>();
  const navigate = useNavigate();
  const { data, loading, error } = useQuery<GqlGetUnitQuery>(GET_UNIT, {
    variables: { unitId: selectedUnitId ?? '' },
    skip: selectedUnitId === null,
    fetchPolicy: 'network-only',
  });
  const campaigns = useMemo(() => data?.unit?.campaigns ?? [], [data]);
  const [selectedCampaignId, setSelectedCampaignId] = useState<string | null>(null);
  const requestedCampaignId =
    unitIdParam !== undefined && unitCampaignIdParam !== undefined
      ? ensureUnitCampaignId(unitIdParam, decodeURIComponent(unitCampaignIdParam))
      : null;

  // Same route-param rule as the unit selection, with the same last-applied
  // param ref: a :unitCampaignId param the effect has not seen yet (a route
  // transition under the preserved mount) wins; an unchanged param is the old
  // url a dropdown pick has not navigated away from yet and must not clobber
  // the new selection.
  const lastParamCampaignIdRef = useRef<string | null>(null);

  useEffect(() => {
    if (campaigns.length === 0) {
      setSelectedCampaignId(null);
      return;
    }
    const paramChanged = requestedCampaignId !== lastParamCampaignIdRef.current;
    lastParamCampaignIdRef.current = requestedCampaignId;
    const routed = paramChanged ? knownRequestedCampaignId(campaigns, requestedCampaignId) : null;
    setSelectedCampaignId(routed ?? fallbackCampaignId(campaigns, selectedCampaignId, requestedCampaignId));
  }, [campaigns, selectedCampaignId, requestedCampaignId]);

  // The dropdown pick publishes the full clean URL right away (the unit is
  // known, so the whole selection fits one slash route); the route-param
  // effect above converges the state to it and the URL sync sees no drift.
  const selectCampaign = useCallback(
    (campaignId: string) => {
      setSelectedCampaignId(campaignId);
      if (selectedUnitId !== null) {
        void navigate(
          `/campaign-reports/unit/${encodeURIComponent(selectedUnitId)}/${encodeURIComponent(
            toUnitCampaignUrlId(campaignId),
          )}`,
          { replace: true },
        );
      }
    },
    [navigate, selectedUnitId],
  );

  return { campaigns, loading, error, selectedCampaignId, selectCampaign };
};

/** One page of the unit campaign's order lines, fetched for the pagination loader. */
const useOrderLinePageFetcher = () => {
  const client = useApolloClient();

  return useCallback(async (unitCampaignId: string, nextToken: string | null) => {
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
  }, [client]);
};

/** The fully paginated order-line walk for one unit campaign: its lines, loading state, failure, and restart. */
const useOrderLineWalk = (unitCampaignId: string | null) => {
  const fetchPage = useOrderLinePageFetcher();
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [orderLines, setOrderLines] = useState<UnitCampaignOrderLineInput[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ReportFailure | undefined>(undefined);

  useEffect(() => {
    if (unitCampaignId === null) {
      setOrderLines([]);
      setLoading(false);
      setError(undefined);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(undefined);
    void loadAllUnitOrderLines(fetchPage, unitCampaignId, { signal: controller.signal })
      .then((lines) => {
        if (controller.signal.aborted) {
          return;
        }
        setOrderLines(lines);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setError(toWalkError(err));
        setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [unitCampaignId, refreshNonce, fetchPage]);

  const restart = useCallback(() => {
    setRefreshNonce((nonce) => nonce + 1);
  }, []);

  return { orderLines, loading, error, restart };
};

/** The unit campaign report: its snapshot, order lines, combined loading/error state, and refresh. */
const useUnitCampaignReport = (unitCampaignId: string | null) => {
  const datasetQuery = useQuery<GqlUnitCampaignDatasetQuery>(UNIT_CAMPAIGN_DATASET, {
    variables: { unitCampaignId: unitCampaignId ?? '' },
    skip: unitCampaignId === null,
    fetchPolicy: 'network-only',
  });
  const walk = useOrderLineWalk(unitCampaignId);

  const refresh = () => {
    void datasetQuery.refetch();
    walk.restart();
  };

  return {
    dataset: datasetQuery.data?.unitCampaignDataset,
    orderLines: walk.orderLines,
    loading: datasetQuery.loading || walk.loading,
    error: firstError(datasetQuery.error, walk.error),
    refresh,
  };
};

/** One seller profile selectable in My Scout Report (owned or READ/WRITE shared). */
interface ScoutProfileOption {
  profileId: string;
  sellerName: string;
  isOwner?: boolean | null;
  permissions?: ReadonlyArray<string> | null;
}

const isReadableShare = (share: GqlListMySharesQuery['listMyShares'][number]): boolean => {
  const perms = share.permissions ?? [];
  return perms.includes('READ') || perms.includes('WRITE');
};

/** Merges owned profiles and READ/WRITE shared profiles (owned wins on overlap). */
const mergeAccessibleProfiles = (
  owned: MyProfile[],
  shared: GqlListMySharesQuery['listMyShares'],
): ScoutProfileOption[] => {
  const byId = new Map<string, ScoutProfileOption>();
  for (const profile of owned) {
    byId.set(profile.profileId, profile);
  }
  for (const share of shared) {
    if (!byId.has(share.profileId) && isReadableShare(share)) {
      byId.set(share.profileId, { ...share, isOwner: false });
    }
  }
  return Array.from(byId.values());
};

/** Fetches all owned profiles (paginated) and shared profiles (READ/WRITE). */
async function fetchAllScoutProfiles(client: ApolloClient): Promise<ScoutProfileOption[]> {
  const [owned, sharesResult] = await Promise.all([
    fetchAllMyProfiles(client),
    client.query<GqlListMySharesQuery>({
      query: LIST_MY_SHARES,
      fetchPolicy: 'network-only',
      errorPolicy: 'all',
    }),
  ]);
  if (sharesResult.error) {
    throw sharesResult.error;
  }
  return mergeAccessibleProfiles(owned, sharesResult.data?.listMyShares ?? []);
}

/** The caller's accessible seller profiles (owned + READ/WRITE shared) and selected profile id. */
const useScoutProfileSelection = () => {
  const client = useApolloClient();
  const [profiles, setProfiles] = useState<ScoutProfileOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ReportFailure | undefined>(undefined);
  const [selectedProfileId, setSelectedProfileId] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(undefined);
    void fetchAllScoutProfiles(client)
      .then((loaded) => {
        if (!active) {
          return;
        }
        setProfiles(loaded);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (!active) {
          return;
        }
        setError(toWalkError(err));
        setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [client]);

  useEffect(() => {
    if (profiles.length === 0) {
      return;
    }
    if (selectedProfileId !== null && profiles.some((profile) => profile.profileId === selectedProfileId)) {
      return;
    }
    setSelectedProfileId(profiles[0].profileId);
  }, [profiles, selectedProfileId]);

  const selectProfile = useCallback((profileId: string) => {
    setSelectedProfileId(profileId);
  }, []);

  return { profiles, loading, error, selectedProfileId, selectProfile };
};

type ProfileCampaignConnection = GqlListCampaignsByProfileQuery['listCampaignsByProfile'];

interface CampaignsWalkAccumulator {
  campaigns: ProfileCampaignRecord[];
  seenTokens: Set<string>;
  nextToken: string | null;
}

/** Merges one page of profile campaigns, rejecting cyclic continuation tokens. */
function absorbCampaignsPage(acc: CampaignsWalkAccumulator, connection: ProfileCampaignConnection): void {
  acc.campaigns.push(...connection.campaigns);
  if (!isNonEmptyToken(connection.nextToken)) {
    acc.nextToken = null;
    return;
  }
  if (acc.seenTokens.has(connection.nextToken)) {
    throw new Error(`Cyclic campaign pagination: "${connection.nextToken}"`);
  }
  acc.seenTokens.add(connection.nextToken);
  acc.nextToken = connection.nextToken;
}

/** Fetches one page of LIST_CAMPAIGNS_BY_PROFILE for a profile. */
async function fetchCampaignsPage(
  client: ApolloClient,
  profileId: string,
  nextToken: string | null,
): Promise<ProfileCampaignConnection> {
  const variables = nextToken === null ? { profileId } : { profileId, nextToken };
  const result = await client.query<GqlListCampaignsByProfileQuery>({
    query: LIST_CAMPAIGNS_BY_PROFILE,
    variables,
    fetchPolicy: 'network-only',
    errorPolicy: 'all',
  });
  if (result.error) {
    throw result.error;
  }
  const connection = result.data?.listCampaignsByProfile;
  if (connection === undefined) {
    throw new Error('Profile campaigns returned no data');
  }
  return connection;
}

/** Walks every nextToken page of LIST_CAMPAIGNS_BY_PROFILE for one profile. */
async function loadAllProfileCampaigns(
  client: ApolloClient,
  profileId: string,
  signal: AbortSignal,
): Promise<ProfileCampaignRecord[]> {
  const acc: CampaignsWalkAccumulator = { campaigns: [], seenTokens: new Set(), nextToken: null };
  do {
    const page = await fetchCampaignsPage(client, profileId, acc.nextToken);
    if (signal.aborted) {
      return acc.campaigns;
    }
    absorbCampaignsPage(acc, page);
  } while (acc.nextToken !== null && !signal.aborted);
  return acc.campaigns;
}

/** The selected profile's campaigns (all nextToken pages) and selected campaign id. */
const useScoutCampaignSelection = (selectedProfileId: string | null) => {
  const client = useApolloClient();
  const [campaigns, setCampaigns] = useState<ProfileCampaignRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ReportFailure | undefined>(undefined);
  const [selectedCampaignId, setSelectedCampaignId] = useState<string | null>(null);

  useEffect(() => {
    if (selectedProfileId === null) {
      setCampaigns([]);
      setLoading(false);
      setError(undefined);
      return;
    }
    const controller = new AbortController();
    setCampaigns([]);
    setLoading(true);
    setError(undefined);
    void loadAllProfileCampaigns(client, selectedProfileId, controller.signal)
      .then((loaded) => {
        if (controller.signal.aborted) {
          return;
        }
        setCampaigns(loaded);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setError(toWalkError(err));
        setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [client, selectedProfileId]);

  useEffect(() => {
    if (campaigns.length === 0) {
      setSelectedCampaignId(null);
      return;
    }
    if (selectedCampaignId !== null && campaigns.some((campaign) => campaign.campaignId === selectedCampaignId)) {
      return;
    }
    setSelectedCampaignId(campaigns[0].campaignId);
  }, [campaigns, selectedCampaignId]);

  const selectCampaign = useCallback((campaignId: string) => {
    setSelectedCampaignId(campaignId);
  }, []);

  return { campaigns, loading, error, selectedCampaignId, selectCampaign };
};

/** The scout dataset query for one campaign, skipped while no campaign is selected. */
const useScoutDataset = (campaignId: string | null) =>
  useQuery<GqlScoutCampaignDatasetQuery>(SCOUT_CAMPAIGN_DATASET, {
    variables: { campaignId: campaignId ?? '' },
    skip: campaignId === null,
    fetchPolicy: 'network-only',
  });

type ScoutOrdersPageFetcher = (
  campaignId: string,
  nextToken: string | null,
) => Promise<ScoutReportConnection>;

/** Fetches one page of the caller's scout-report orders through the narrow, PII-free query. */
const useScoutOrdersPageFetcher = (): ScoutOrdersPageFetcher => {
  const client = useApolloClient();

  return useCallback(
    async (campaignId: string, nextToken: string | null) => {
      const result = await client.query<ListScoutReportOrdersQuery, ListScoutReportOrdersVariables>({
        query: LIST_SCOUT_REPORT_ORDERS,
        variables: { campaignId, nextToken },
        fetchPolicy: 'network-only',
        errorPolicy: 'all',
      });
      if (result.error) {
        throw result.error;
      }
      const connection = result.data?.listOrdersByCampaign;
      if (connection === undefined) {
        throw new Error('Scout report orders returned no data');
      }
      return connection;
    },
    [client],
  );
};

const isNonEmptyToken = (token: string | null | undefined): token is string =>
  typeof token === 'string' && token !== '';

interface ScoutOrdersWalkAccumulator {
  orders: ScoutOrderInput[];
  seenTokens: Set<string>;
  nextToken: string | null;
}

/** Merges one fetched page into the walk accumulator, tracking continuation tokens and rejecting cycles. */
function absorbScoutOrdersPage(acc: ScoutOrdersWalkAccumulator, connection: ScoutReportConnection): void {
  acc.orders.push(...mapScoutOrders(connection.orders));
  if (!isNonEmptyToken(connection.nextToken)) {
    acc.nextToken = null;
    return;
  }
  if (acc.seenTokens.has(connection.nextToken)) {
    throw new Error(`Cyclic scout order pagination: "${connection.nextToken}"`);
  }
  acc.seenTokens.add(connection.nextToken);
  acc.nextToken = connection.nextToken;
}

/** Walks every nextToken page of LIST_SCOUT_REPORT_ORDERS to completion (never truncating). */
async function loadAllScoutOrders(
  fetchPage: ScoutOrdersPageFetcher,
  campaignId: string,
  signal: AbortSignal,
): Promise<ScoutOrderInput[]> {
  const acc: ScoutOrdersWalkAccumulator = { orders: [], seenTokens: new Set(), nextToken: null };
  do {
    const page = await fetchPage(campaignId, acc.nextToken);
    if (signal.aborted) {
      return acc.orders;
    }
    absorbScoutOrdersPage(acc, page);
  } while (acc.nextToken !== null && !signal.aborted);
  return acc.orders;
}

/** The fully paginated scout orders walk for one campaign: its orders, loading state, failure, and restart. */
const useScoutOrdersWalk = (campaignId: string | null) => {
  const fetchPage = useScoutOrdersPageFetcher();
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [orders, setOrders] = useState<ScoutOrderInput[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ReportFailure | undefined>(undefined);

  useEffect(() => {
    if (campaignId === null) {
      setOrders([]);
      setLoading(false);
      setError(undefined);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(undefined);
    void loadAllScoutOrders(fetchPage, campaignId, controller.signal)
      .then((loaded) => {
        if (controller.signal.aborted) {
          return;
        }
        setOrders(loaded);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setError(toWalkError(err));
        setLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [campaignId, refreshNonce, fetchPage]);

  const restart = useCallback(() => {
    setRefreshNonce((nonce) => nonce + 1);
  }, []);

  return { orders, loading, error, restart };
};

/** The scout report: its dataset, the caller's orders (all pages), combined loading/error state, and refresh. */
const useScoutReport = (campaignId: string | null) => {
  const datasetQuery = useScoutDataset(campaignId);
  const ordersWalk = useScoutOrdersWalk(campaignId);

  const refresh = () => {
    void datasetQuery.refetch();
    ordersWalk.restart();
  };

  return {
    dataset: datasetQuery.data?.scoutCampaignDataset,
    orders: ordersWalk.orders,
    loading: datasetQuery.loading || ordersWalk.loading,
    error: firstError(datasetQuery.error, ordersWalk.error),
    refresh,
  };
};

interface UnitReportAreaProps {
  dataset: RawUnitDataset | undefined;
  orderLines: UnitCampaignOrderLineInput[];
  loading: boolean;
  error: ReportFailure | undefined;
  refresh: () => void;
  activeTab: UnitReportTabValue;
  onTabChange: (tab: UnitReportTabValue) => void;
}

/**
 * The unit report area: initial loading (no dataset yet), a failed load with
 * Retry, or the four report tabs. While a Refresh is in flight the dataset is
 * already loaded, so UnitReportsPanel stays mounted and never resets its tab.
 */
const UnitReportArea: React.FC<UnitReportAreaProps> = ({
  dataset,
  orderLines,
  error,
  refresh,
  activeTab,
  onTabChange,
}) => {
  if (error !== undefined) {
    return <ReportErrorWithRetry message={error.message} onRetry={refresh} />;
  }
  if (dataset === undefined) {
    return <LoadingState />;
  }
  return (
    <UnitReportsPanel
      dataset={adaptUnitCampaignDataset(dataset)}
      orderLines={orderLines}
      generatedAt={formatPrintTimestamp(dataset.snapshotAt, dataset.unitTimezone)}
      onRefresh={refresh}
      activeTab={activeTab}
      onTabChange={onTabChange}
    />
  );
};

interface ScoutReportAreaProps {
  dataset: RawScoutDataset | undefined;
  orders: ScoutOrderInput[];
  loading: boolean;
  error: ReportFailure | undefined;
  refresh: () => void;
}

/** The scout report area: loading, a failed load with Retry, or the participant-safe report. */
const ScoutReportArea: React.FC<ScoutReportAreaProps> = ({ dataset, orders, loading, error, refresh }) => {
  if (loading) {
    return <LoadingState />;
  }
  if (error !== undefined) {
    return <ReportErrorWithRetry message={error.message} onRetry={refresh} />;
  }
  if (dataset === undefined) {
    return <LoadingState />;
  }
  return (
    <ScoutReportPanel
      dataset={dataset}
      orders={orders}
      generatedAt={formatPrintTimestamp(dataset.snapshotAt, dataset.unitTimezone ?? 'UTC')}
      onRefresh={refresh}
    />
  );
};

interface UnitCampaignSectionProps {
  campaigns: UnitCampaignRecord[];
  campaignsLoading: boolean;
  campaignsError: ReportFailure | undefined;
  selectedCampaignId: string | null;
  onSelectCampaign: (campaignId: string) => void;
  activeTab: UnitReportTabValue;
  onTabChange: (tab: UnitReportTabValue) => void;
  report: {
    dataset: RawUnitDataset | undefined;
    orderLines: UnitCampaignOrderLineInput[];
    loading: boolean;
    error: ReportFailure | undefined;
    refresh: () => void;
  };
}

/** The campaign selector plus the unit report area, behind the unit selector. */
const UnitCampaignSection: React.FC<UnitCampaignSectionProps> = ({
  campaigns,
  campaignsLoading,
  campaignsError,
  selectedCampaignId,
  onSelectCampaign,
  activeTab,
  onTabChange,
  report,
}) => {
  if (campaignsLoading) {
    return <LoadingState />;
  }
  if (campaignsError !== undefined) {
    return <ErrorAlert message={`Failed to load unit campaigns: ${campaignsError.message}`} />;
  }
  if (campaigns.length === 0) {
    return <EmptyState title="No unit campaigns yet" message="Create a unit campaign to view unit reports." />;
  }
  return (
    <Stack spacing={2}>
      <SelectField
        label="Unit Campaign"
        testId="report-unit-campaign-select"
        value={selectedCampaignId}
        options={campaigns.map((campaign) => ({ id: campaign.unitCampaignId, label: campaignLabel(campaign) }))}
        onSelect={onSelectCampaign}
      />
      <UnitReportArea {...report} activeTab={activeTab} onTabChange={onTabChange} />
    </Stack>
  );
};

interface ScoutCampaignSectionProps {
  campaigns: ProfileCampaignRecord[];
  campaignsLoading: boolean;
  campaignsError: ReportFailure | undefined;
  selectedCampaignId: string | null;
  onSelectCampaign: (campaignId: string) => void;
  report: {
    dataset: RawScoutDataset | undefined;
    orders: ScoutOrderInput[];
    loading: boolean;
    error: ReportFailure | undefined;
    refresh: () => void;
  };
}

/** The campaign selector plus the scout report area, behind the profile selector. */
const ScoutCampaignSection: React.FC<ScoutCampaignSectionProps> = ({
  campaigns,
  campaignsLoading,
  campaignsError,
  selectedCampaignId,
  onSelectCampaign,
  report,
}) => {
  if (campaignsLoading) {
    return <LoadingState />;
  }
  if (campaignsError !== undefined) {
    return <ErrorAlert message={`Failed to load campaigns: ${campaignsError.message}`} />;
  }
  if (campaigns.length === 0) {
    return <EmptyState title="No campaigns yet" message="Create a campaign on this profile to view the scout report." />;
  }
  return (
    <Stack spacing={2}>
      <SelectField
        label="Campaign"
        testId="report-campaign-select"
        value={selectedCampaignId}
        options={campaigns.map((campaign) => ({ id: campaign.campaignId, label: campaignLabel(campaign) }))}
        onSelect={onSelectCampaign}
      />
      <ScoutReportArea {...report} />
    </Stack>
  );
};

/**
 * True while the route still carries :unitId/:unitCampaignId params the
 * selection has not caught up to yet (a Back/Forward or in-app-link transition
 * under the pathless layout route): the URL must win, so the sync holds off
 * instead of publishing the stale selection over the new route.
 */
const selectionPendingOnRoute = (
  routeUnitId: string | undefined,
  routeCampaignId: string | undefined,
  selectedUnitId: string | null,
  selectedCampaignId: string | null,
): boolean =>
  routeUnitId !== undefined &&
  routeCampaignId !== undefined &&
  (selectedUnitId !== routeUnitId ||
    selectedCampaignId !== ensureUnitCampaignId(routeUnitId, decodeURIComponent(routeCampaignId)));

/** True when the URL sync has nothing clean to publish: the selection is not
 * settled yet, or the route params have not been applied to it. */
const selectionUrlSyncBlocked = (selectionSettled: boolean, selectionPending: boolean): boolean =>
  !selectionSettled || selectionPending;

/**
 * Keeps the selected unit and campaign in a clean slash URL
 * (`/campaign-reports/unit/:unitId/:unitCampaignId`, `replace: true`) once
 * both are selected, so a hard refresh restores the exact selection with zero
 * query strings. The bare campaign UUID rides the last segment
 * (`toUnitCampaignUrlId`), percent-encoded like every other page's path
 * segments; the composite database id never appears in a URL.
 * `selectionSettled` gates the sync: while the campaign list is reloading for
 * a unit switch the previous selection is stale, and publishing it under the
 * new unit would be wrong. `selectionPending` gates it the other way: while
 * the route carries params the selection has not caught up to yet, publishing
 * the stale selection would clobber the Back/Forward or link navigation.
 */
const useSelectionUrlSync = (
  selectionSettled: boolean,
  selectionPending: boolean,
  selectedUnitId: string | null,
  selectedCampaignId: string | null,
): void => {
  const navigate = useNavigate();
  const { pathname } = useLocation();

  useEffect(() => {
    if (selectedUnitId === null || selectedCampaignId === null) {
      return;
    }
    if (selectionUrlSyncBlocked(selectionSettled, selectionPending)) {
      return;
    }
    const target = `/campaign-reports/unit/${encodeURIComponent(selectedUnitId)}/${encodeURIComponent(
      toUnitCampaignUrlId(selectedCampaignId),
    )}`;
    if (pathname !== target) {
      void navigate(target, { replace: true });
    }
  }, [selectionSettled, selectionPending, selectedUnitId, selectedCampaignId, pathname, navigate]);
};

/** The Unit Reports mode: unit selector, campaign selector, and the unit report area. */
const UnitReportsMode: React.FC = () => {
  const { units, loading: unitsLoading, error: unitsError, selectedUnitId, selectUnit } = useUnitSelection();
  const { campaigns, loading: campaignsLoading, error: campaignsError, selectedCampaignId, selectCampaign } =
    useUnitCampaignSelection(selectedUnitId);
  const report = useUnitCampaignReport(selectedCampaignId);
  const [activeTab, setActiveTab] = useState<UnitReportTabValue>('show-sell');
  const { unitId: routeUnitId, unitCampaignId: routeCampaignId } = useParams<ReportRouteParams>();
  // The URL only tracks a selection that belongs to the LOADED campaign list,
  // so a unit switch never publishes the previous unit's campaign id — and a
  // route param the selection has not caught up to yet (Back/Forward, in-app
  // link) never gets overwritten by the stale selection either.
  const selectionSettled =
    selectedCampaignId !== null && campaigns.some((campaign) => campaign.unitCampaignId === selectedCampaignId);
  const selectionPending = selectionPendingOnRoute(routeUnitId, routeCampaignId, selectedUnitId, selectedCampaignId);
  useSelectionUrlSync(selectionSettled, selectionPending, selectedUnitId, selectedCampaignId);

  if (unitsLoading) {
    return <LoadingState />;
  }
  if (unitsError !== undefined) {
    return <ErrorAlert message={`Failed to load units: ${unitsError.message}`} />;
  }
  if (units.length === 0) {
    return <EmptyState title="No units available" message="Create or join a unit to view unit campaign reports." />;
  }
  return (
    <Stack spacing={2}>
      <SelectField
        label="Unit"
        testId="report-unit-select"
        value={selectedUnitId}
        options={units.map((unit) => ({ id: unit.unitId, label: unitLabel(unit) }))}
        onSelect={selectUnit}
      />
      <UnitCampaignSection
        campaigns={campaigns}
        campaignsLoading={campaignsLoading}
        campaignsError={campaignsError}
        selectedCampaignId={selectedCampaignId}
        onSelectCampaign={selectCampaign}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        report={report}
      />
    </Stack>
  );
};

/** The My Scout Report mode: profile selector, campaign selector, and the scout report area. */
const ScoutReportsMode: React.FC = () => {
  const { profiles, loading: profilesLoading, error: profilesError, selectedProfileId, selectProfile } =
    useScoutProfileSelection();
  const { campaigns, loading: campaignsLoading, error: campaignsError, selectedCampaignId, selectCampaign } =
    useScoutCampaignSelection(selectedProfileId);
  const report = useScoutReport(selectedCampaignId);

  if (profilesLoading) {
    return <LoadingState />;
  }
  if (profilesError !== undefined) {
    return <ErrorAlert message={`Failed to load seller profiles: ${profilesError.message}`} />;
  }
  if (profiles.length === 0) {
    return <EmptyState title="No seller profiles yet" message="Create a seller profile to view the scout campaign report." />;
  }
  return (
    <Stack spacing={2}>
      <SelectField
        label="Seller Profile"
        testId="report-profile-select"
        value={selectedProfileId}
        options={profiles.map((profile) => ({ id: profile.profileId, label: profile.sellerName }))}
        onSelect={selectProfile}
      />
      <ScoutCampaignSection
        campaigns={campaigns}
        campaignsLoading={campaignsLoading}
        campaignsError={campaignsError}
        selectedCampaignId={selectedCampaignId}
        onSelectCampaign={selectCampaign}
        report={report}
      />
    </Stack>
  );
};

/** Reads one legacy query value into a trimmed string ('' when absent). */
const legacyQueryValue = (searchParams: URLSearchParams, key: string): string => (searchParams.get(key) ?? '').trim();

/** The canonical clean path for a legacy ?unitId=...&unitCampaignId=... bookmark:
 * the unit and the bare campaign UUID as percent-encoded path segments. */
const legacyUnitSelectionPath = (unitId: string, unitCampaignId: string): string =>
  `/campaign-reports/unit/${encodeURIComponent(unitId)}/${encodeURIComponent(toUnitCampaignUrlId(unitCampaignId))}`;

/** The canonical clean path for a legacy query-string bookmark (?mode=,
 * ?unitId=, ?unitCampaignId= — the pre-slash-URL spellings): scout mode opens
 * the scout tab, a unit+campaign pair lands on its full selection route, and
 * any other legacy value lands on the plain unit reports route. Returns null
 * when the URL carries no legacy query values. */
const legacyRedirectTarget = (searchParams: URLSearchParams): string | null => {
  const legacyMode = legacyQueryValue(searchParams, 'mode');
  const legacyUnitId = legacyQueryValue(searchParams, 'unitId');
  const legacyCampaignId = legacyQueryValue(searchParams, 'unitCampaignId');
  // Concatenation keeps this branch-free beyond the `if` (the function and
  // the component both carry the complexity budget).
  if (legacyMode + legacyUnitId + legacyCampaignId === '') {
    return null;
  }
  if (legacyMode === 'scout') {
    return '/campaign-reports/scout';
  }
  if (legacyUnitId !== '' && legacyCampaignId !== '') {
    return legacyUnitSelectionPath(legacyUnitId, legacyCampaignId);
  }
  return '/campaign-reports/unit';
};

/** Campaign Reports: the mode tabs over the unit and scout report modes. */
export const CampaignReportsPage: React.FC = () => {
  const { mode, setMode } = useReportMode();
  const [searchParams] = useSearchParams();

  // Legacy ?mode=.../?unitId=.../?unitCampaignId=... bookmarks keep working:
  // redirect once, silently, into the canonical clean path (replace, so Back
  // does not bounce between the two spellings). This sits AFTER every hook (an
  // early return above them would change the hook count between renders).
  const legacyTarget = legacyRedirectTarget(searchParams);
  if (legacyTarget !== null) {
    return <Navigate to={legacyTarget} replace />;
  }

  return (
    <Box sx={{ p: 3 }}>
      <Stack spacing={3}>
        <PageHeader title="Campaign Reports" subtitle="Generate and export unit and scout reports in your browser." />
        <ReportModeTabs mode={mode} onChange={setMode} />
        {mode === 'unit' ? <UnitReportsMode /> : <ScoutReportsMode />}
      </Stack>
    </Box>
  );
};
