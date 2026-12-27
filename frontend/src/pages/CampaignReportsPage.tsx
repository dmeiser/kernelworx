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
 *    (LIST_ORDERS_BY_CAMPAIGN) and renders them through ScoutReportPanel.
 *    No finalization IDs, actor IDs, cash, or other scouts' data ever reach
 *    this surface (SEC-PARTICIPANT-PROJECTION).
 *
 * `?mode=scout` opens the scout tab; `?unitId` and `?unitCampaignId`
 * pre-select the unit and unit campaign (UnitCampaignDetailPage's "Open
 * Reports" button links here carrying both).
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Alert, Box, Button, MenuItem, Stack, Tab, Tabs, TextField, Typography } from '@mui/material';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { UnitReportsPanel } from '../components/reports/UnitReportsPanel';
import { ScoutReportPanel } from '../components/reports/ScoutReportPanel';
import { MY_UNITS, GET_UNIT } from '../lib/unitGraphql';
import { LIST_MY_PROFILES, LIST_CAMPAIGNS_BY_PROFILE, LIST_ORDERS_BY_CAMPAIGN } from '../lib/graphql';
import { UNIT_CAMPAIGN_DATASET, UNIT_CAMPAIGN_ORDER_LINES, SCOUT_CAMPAIGN_DATASET } from '../lib/reportingGraphql';
import {
  adaptUnitCampaignDataset,
  loadAllUnitOrderLines,
  type UnitCampaignOrderLineInput,
  type ScoutOrderInput,
} from '../lib/reports';
import { formatPrintTimestamp } from '../lib/printSheets';
import type {
  GqlMyUnitsQuery,
  GqlGetUnitQuery,
  GqlUnitCampaignDatasetQuery,
  GqlUnitCampaignOrderLinesQuery,
  GqlScoutCampaignDatasetQuery,
  GqlListMyProfilesQuery,
  GqlListCampaignsByProfileQuery,
  GqlListOrdersByCampaignQuery,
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
/** One order exactly as LIST_ORDERS_BY_CAMPAIGN returns it. */
type RawOrder = GqlListOrdersByCampaignQuery['listOrdersByCampaign']['orders'][number];

/** The tab's mode for a search param: scout when ?mode=scout, unit otherwise. */
const modeFromSearchParams = (searchParams: URLSearchParams): ReportMode =>
  searchParams.get('mode') === 'scout' ? 'scout' : 'unit';

/** The unit id to preselect: the ?unitId match when present, else the first unit's id. */
const pickUnitId = (units: UnitRecord[], requestedUnitId: string | null): string => {
  const requested = requestedUnitId === null ? undefined : units.find((unit) => unit.unitId === requestedUnitId);
  return (requested ?? units[0]).unitId;
};

/** The campaign id to preselect: the ?unitCampaignId match when present, else the first campaign's id. */
const pickUnitCampaignId = (campaigns: UnitCampaignRecord[], requestedCampaignId: string | null): string => {
  const requested =
    requestedCampaignId === null ? undefined : campaigns.find((campaign) => campaign.unitCampaignId === requestedCampaignId);
  return (requested ?? campaigns[0]).unitCampaignId;
};

/** Dropdown label for a unit: its type and number. */
const unitLabel = (unit: UnitRecord): string => `${unit.unitType} ${unit.unitNumber}`;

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

/** The report mode from the URL, held in state so the tabs can switch it. */
const useReportMode = (): { mode: ReportMode; setMode: (mode: ReportMode) => void } => {
  const [searchParams] = useSearchParams();
  const [mode, setMode] = useState<ReportMode>(modeFromSearchParams(searchParams));
  return { mode, setMode };
};

/** The caller's units, the selected unit id (auto-selected from ?unitId or the first), and its query state. */
const useUnitSelection = () => {
  const [searchParams] = useSearchParams();
  const { data, loading, error } = useQuery<GqlMyUnitsQuery>(MY_UNITS, { fetchPolicy: 'network-only' });
  const units = useMemo(() => data?.myUnits ?? [], [data]);
  const [selectedUnitId, setSelectedUnitId] = useState<string | null>(null);

  useEffect(() => {
    if (units.length === 0) {
      return;
    }
    if (selectedUnitId !== null && units.some((unit) => unit.unitId === selectedUnitId)) {
      return;
    }
    setSelectedUnitId(pickUnitId(units, searchParams.get('unitId')));
  }, [units, selectedUnitId, searchParams]);

  const selectUnit = useCallback((unitId: string) => {
    setSelectedUnitId(unitId);
  }, []);

  return { units, loading, error, selectedUnitId, selectUnit };
};

/** The selected unit's campaigns, the selected campaign id (auto-selected from ?unitCampaignId or the first), and its query state. */
const useUnitCampaignSelection = (selectedUnitId: string | null) => {
  const [searchParams] = useSearchParams();
  const { data, loading, error } = useQuery<GqlGetUnitQuery>(GET_UNIT, {
    variables: { unitId: selectedUnitId ?? '' },
    skip: selectedUnitId === null,
    fetchPolicy: 'network-only',
  });
  const campaigns = useMemo(() => data?.unit?.campaigns ?? [], [data]);
  const [selectedCampaignId, setSelectedCampaignId] = useState<string | null>(null);

  useEffect(() => {
    if (campaigns.length === 0) {
      setSelectedCampaignId(null);
      return;
    }
    if (selectedCampaignId !== null && campaigns.some((campaign) => campaign.unitCampaignId === selectedCampaignId)) {
      return;
    }
    setSelectedCampaignId(pickUnitCampaignId(campaigns, searchParams.get('unitCampaignId')));
  }, [campaigns, selectedCampaignId, searchParams]);

  const selectCampaign = useCallback((campaignId: string) => {
    setSelectedCampaignId(campaignId);
  }, []);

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
    });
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
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(undefined);
    void loadAllUnitOrderLines(fetchPage, unitCampaignId, { signal: controller.signal })
      .then((lines) => {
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

/** The caller's seller profiles, the selected profile id (auto-selected to the first), and its query state. */
const useScoutProfileSelection = () => {
  const { data, loading, error } = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, { fetchPolicy: 'network-only' });
  const profiles = useMemo(() => data?.listMyProfiles.profiles ?? [], [data]);
  const [selectedProfileId, setSelectedProfileId] = useState<string | null>(null);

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

/** The selected profile's campaigns, the selected campaign id (auto-selected to the first), and its query state. */
const useScoutCampaignSelection = (selectedProfileId: string | null) => {
  const { data, loading, error } = useQuery<GqlListCampaignsByProfileQuery>(LIST_CAMPAIGNS_BY_PROFILE, {
    variables: { profileId: selectedProfileId ?? '' },
    skip: selectedProfileId === null,
    fetchPolicy: 'network-only',
  });
  const campaigns = useMemo(() => data?.listCampaignsByProfile.campaigns ?? [], [data]);
  const [selectedCampaignId, setSelectedCampaignId] = useState<string | null>(null);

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

/** The caller's own orders query for one campaign, skipped while no campaign is selected. */
const useScoutOrders = (campaignId: string | null) =>
  useQuery<GqlListOrdersByCampaignQuery>(LIST_ORDERS_BY_CAMPAIGN, {
    variables: { campaignId: campaignId ?? '' },
    skip: campaignId === null,
    fetchPolicy: 'network-only',
  });

/** The scout report: its dataset, the caller's orders, combined loading/error state, and refresh. */
const useScoutReport = (campaignId: string | null) => {
  const datasetQuery = useScoutDataset(campaignId);
  const ordersQuery = useScoutOrders(campaignId);

  const refresh = () => {
    void datasetQuery.refetch();
    void ordersQuery.refetch();
  };

  return {
    dataset: datasetQuery.data?.scoutCampaignDataset,
    orders: mapScoutOrders(ordersQuery.data?.listOrdersByCampaign.orders),
    loading: datasetQuery.loading || ordersQuery.loading,
    error: firstError(datasetQuery.error, ordersQuery.error),
    refresh,
  };
};

interface UnitReportAreaProps {
  dataset: RawUnitDataset | undefined;
  orderLines: UnitCampaignOrderLineInput[];
  loading: boolean;
  error: ReportFailure | undefined;
  refresh: () => void;
}

/** The unit report area: loading, a failed load with Retry, or the four report tabs. */
const UnitReportArea: React.FC<UnitReportAreaProps> = ({ dataset, orderLines, loading, error, refresh }) => {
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
    <UnitReportsPanel
      dataset={adaptUnitCampaignDataset(dataset)}
      orderLines={orderLines}
      generatedAt={formatPrintTimestamp(dataset.snapshotAt, dataset.unitTimezone)}
      onRefresh={refresh}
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
      <UnitReportArea {...report} />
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

/** The Unit Reports mode: unit selector, campaign selector, and the unit report area. */
const UnitReportsMode: React.FC = () => {
  const { units, loading: unitsLoading, error: unitsError, selectedUnitId, selectUnit } = useUnitSelection();
  const { campaigns, loading: campaignsLoading, error: campaignsError, selectedCampaignId, selectCampaign } =
    useUnitCampaignSelection(selectedUnitId);
  const report = useUnitCampaignReport(selectedCampaignId);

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

/** Campaign Reports: the mode tabs over the unit and scout report modes. */
export const CampaignReportsPage: React.FC = () => {
  const { mode, setMode } = useReportMode();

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
