/**
 * ShowAndSellDetailPage - one Show & Sell event's admin schedule view
 * (Show & Sell, slice 3).
 *
 * Decodes the route's :unitId, :unitCampaignId (the bare campaign UUID — the
 * UC#<unitId>#<campaignUuid> database composite is reconstructed with
 * `ensureUnitCampaignId`, so no internal prefix ever reaches the URL), and
 * :showAndSellId, fetches
 * GET_UNIT (for the unit's display name, the campaign's metadata, and its
 * active roster), UNIT_CAMPAIGN_INVENTORY (the positions the allocations
 * section edits against), and SHOW_AND_SELL_DATASET (network-only, refetched
 * after event writes), and renders the event through five MUI tabs in
 * workflow order: Allocations, Slots & Signups, Work Confirmation, Sales
 * Desk, and Finalization & Reopen. The active tab is persisted in the URL as
 * a clean path segment (/units/:unitId/campaigns/:unitCampaignId/show-sells/
 * :showAndSellId/:tab — zero query strings), so a hard refresh or a shared
 * link lands on the exact tab. Legacy `?tab=` links are silently redirected
 * into the canonical path. Breadcrumbs lead back to /units, the unit, and
 * the unit campaign; the header carries the event's location name, its
 * start-end window in the unit's timezone (plus the address when set), a back
 * button to the campaign, the event's effective status as a chip, and a
 * "Printable Sheets" button that opens the printable Sales Sheet / Payment
 * Help Sheet dialog - which the Sales Desk section can also open.
 */

import React, { useState, type SyntheticEvent } from 'react';
import { useParams, useNavigate, useSearchParams, Navigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Button, Stack, Tabs, Tab, Chip } from '@mui/material';
import {
  Inventory as AllocationsIcon,
  Event as SlotsIcon,
  Assignment as WorkIcon,
  PointOfSale as SalesIcon,
  FactCheck as FinalizationIcon,
} from '@mui/icons-material';

import { GET_UNIT } from '../lib/unitGraphql';
import { UNIT_CAMPAIGN_INVENTORY } from '../lib/inventoryGraphql';
import { SHOW_AND_SELL_DATASET } from '../lib/showAndSellGraphql';
import { ensureUnitCampaignId, toUnitCampaignUrlId } from '../lib/ids';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { NavBreadcrumbs } from '../components/NavBreadcrumbs';
import { EventAllocationsSection } from '../components/showSell/EventAllocationsSection';
import { EventSlotsAndSignupsSection, type RosterScout } from '../components/showSell/EventSlotsAndSignupsSection';
import { EventWorkSection } from '../components/showSell/EventWorkSection';
import { EventSalesSection } from '../components/showSell/EventSalesSection';
import { EventFinalizationSection } from '../components/showSell/EventFinalizationSection';
import { PrintableSheetsDialog } from '../components/showSell/PrintableSheetsDialog';
import { STATUS_LABELS } from '../lib/showAndSellStatus';
import { formatWindowInTimezone } from '../lib/zoneTime';
import type {
  GqlUnitFieldsFragment,
  GqlUnitCampaign,
  GqlUnitCampaignInventoryQuery,
  GqlShowAndSellDatasetQuery,
} from '../types';

/** The campaign inventory snapshot, as fetched by UNIT_CAMPAIGN_INVENTORY. */
type InventorySnapshot = GqlUnitCampaignInventoryQuery['unitCampaignInventory'];

/** One row of the unit admin's dataset for a single Show & Sell event. */
type DatasetRow = GqlShowAndSellDatasetQuery['showAndSellDataset'];

/** The event itself, including its saved rounding draft. */
type EventRow = DatasetRow['event'];

/** The five tab identifiers; the order here is the tab order on screen. */
type ScheduleTabValue = 'allocations' | 'slots' | 'work' | 'sales' | 'finalization';

/** The valid :tab path segments; the first is the fallback for missing/invalid ones. */
const SCHEDULE_TAB_VALUES = ['allocations', 'slots', 'work', 'sales', 'finalization'] as const;

/** The tab from the URL: a valid :tab path segment, else the allocations fallback. */
const parseScheduleTab = (raw: string | undefined): ScheduleTabValue =>
  SCHEDULE_TAB_VALUES.find((value) => value === raw) ?? 'allocations';

/** The clean tab segment for a legacy ?tab= URL value. Returns null when the
 * path already names a tab (path wins) or no legacy tab is present. */
const legacyTabSegment = (searchParams: URLSearchParams, tabParam: string | undefined): string | null => {
  if (tabParam !== undefined) {
    return null;
  }
  const legacyTab = (searchParams.get('tab') ?? '').trim();
  return legacyTab === '' ? null : legacyTab;
};

/** Decodes a route param, falling back to the empty string when absent. */
const decodeUrlParam = (encoded: string | undefined): string => (encoded ? decodeURIComponent(encoded) : '');

/**
 * The canonical event URL a legacy bookmark redirects to, or null when the
 * URL is already canonical: both `?tab=` links and `UC%23<unitId>#<uuid>`
 * composite campaign bookmarks land on the bare-UUID path, keeping the
 * active tab as the `:tab` segment when one is present (the path segment wins
 * over the legacy `?tab=` query, and no segment is invented when neither is
 * present). Pure URL normalization — the redirect target never depends on
 * query results.
 */
const canonicalBookmarkRedirect = (
  unitId: string,
  unitCampaignId: string,
  showAndSellId: string,
  rawCampaignParam: string | undefined,
  tabParam: string | undefined,
  searchParams: URLSearchParams,
): string | null => {
  const legacyTab = legacyTabSegment(searchParams, tabParam);
  const campaignIsCanonical = decodeUrlParam(rawCampaignParam) === toUnitCampaignUrlId(unitCampaignId);
  if (campaignIsCanonical && legacyTab === null) {
    return null;
  }
  const tabSegment = tabParam ?? legacyTab;
  const suffix = tabSegment === null ? '' : `/${encodeURIComponent(tabSegment)}`;
  const basePath = `/units/${encodeURIComponent(unitId)}/campaigns/${encodeURIComponent(toUnitCampaignUrlId(unitCampaignId))}/show-sells/${encodeURIComponent(showAndSellId)}`;
  return `${basePath}${suffix}`;
};

/** The unit campaign page this event's breadcrumbs and back button lead to:
 * the bare campaign UUID segment (never the UC# composite). */
const campaignPath = (unitId: string, unitCampaignId: string): string =>
  `/units/${unitId}/campaigns/${encodeURIComponent(toUnitCampaignUrlId(unitCampaignId))}`;

/** Friendly unit title: the displayName, or "Type Number". */
const getUnitDisplayName = (unit: GqlUnitFieldsFragment): string =>
  unit.displayName?.trim() || `${unit.unitType} ${unit.unitNumber}`;

/** The campaign's display title: name and year. */
const getCampaignTitle = (campaign: GqlUnitCampaign): string => `${campaign.campaignName} ${campaign.campaignYear}`;

/** The header subtitle: the event window, the unit timezone, and the address when set. */
const getHeaderSubtitle = (event: EventRow, unitTimezone: string): string => {
  const windowAndZone = `${formatWindowInTimezone(event.startAt, event.endAt, unitTimezone)} · ${unitTimezone}`;
  return event.address ? `${windowAndZone} · ${event.address}` : windowAndZone;
};

/** The unit from a GET_UNIT result (null when the query has no data yet). */
const queriedUnit = (data: { unit: GqlUnitFieldsFragment | null } | undefined): GqlUnitFieldsFragment | null | undefined =>
  data?.unit;

/** The inventory snapshot from the inventory query result (undefined when there is no data). */
const queriedInventory = (data: GqlUnitCampaignInventoryQuery | undefined): InventorySnapshot | undefined =>
  data?.unitCampaignInventory;

/** The dataset row from the dataset query result (undefined when there is no data). */
const queriedDataset = (data: GqlShowAndSellDatasetQuery | undefined): DatasetRow | undefined =>
  data?.showAndSellDataset;

/** The campaign matching the route param within a unit's campaigns, if any. */
const findUnitCampaign = (
  unit: GqlUnitFieldsFragment | null | undefined,
  unitCampaignId: string,
): GqlUnitCampaign | undefined => unit?.campaigns.find((entry) => entry.unitCampaignId === unitCampaignId);

/** True while any of the page's three queries is still in flight. */
const anyQueryLoading = (unitLoading: boolean, inventoryLoading: boolean, datasetLoading: boolean): boolean =>
  unitLoading || inventoryLoading || datasetLoading;

/** The first of the three query errors, if any query failed. */
const firstQueryError = (
  unitError: Error | undefined,
  inventoryError: Error | undefined,
  datasetError: Error | undefined,
): Error | undefined => unitError ?? inventoryError ?? datasetError;

/** The campaign's ACTIVE memberships as the roster the slots section signs up. */
const getActiveRoster = (campaign: GqlUnitCampaign): RosterScout[] =>
  campaign.memberships
    .filter((membership) => membership.status === 'ACTIVE')
    .map((membership) => ({
      profileId: membership.profileId,
      campaignId: membership.campaignId,
      sellerName: membership.sellerName,
    }));

/** The four pieces of a resolved event view. */
interface DetailViewPieces {
  unit: GqlUnitFieldsFragment;
  campaign: GqlUnitCampaign;
  inventory: InventorySnapshot;
  dataset: DatasetRow;
}

/** True when the dataset exists and matches the route's unit and campaign. */
const datasetMatchesRoute = (
  dataset: DatasetRow | null | undefined,
  unitId: string,
  unitCampaignId: string,
): dataset is DatasetRow =>
  dataset !== null &&
  dataset !== undefined &&
  dataset.unitId === unitId &&
  dataset.unitCampaignId === unitCampaignId;

/** The resolved view pieces, or null when any of the four is missing or mismatched. */
const resolveDetailView = (
  unit: GqlUnitFieldsFragment | null | undefined,
  campaign: GqlUnitCampaign | undefined,
  inventory: InventorySnapshot | null | undefined,
  dataset: DatasetRow | null | undefined,
  unitId: string,
  unitCampaignId: string,
): DetailViewPieces | null => {
  if (!unit || !campaign || !inventory || !datasetMatchesRoute(dataset, unitId, unitCampaignId)) {
    return null;
  }
  return { unit, campaign, inventory, dataset };
};

/** The not-found message for a missing or route-mismatched dataset. */
const datasetNotFoundMessage = (
  dataset: DatasetRow | null | undefined,
  unitId: string,
  unitCampaignId: string,
  showAndSellId: string,
): string =>
  dataset !== null && dataset !== undefined && !datasetMatchesRoute(dataset, unitId, unitCampaignId)
    ? `Show & Sell "${showAndSellId}" does not belong to unit "${unitId}" and campaign "${unitCampaignId}".`
    : `No Show & Sell dataset is available for event "${showAndSellId}".`;

/** The not-found message for whichever piece of the event view is missing or mismatched. */
const getNotFoundMessage = (
  unit: GqlUnitFieldsFragment | null | undefined,
  campaign: GqlUnitCampaign | undefined,
  inventory: InventorySnapshot | null | undefined,
  dataset: DatasetRow | null | undefined,
  unitId: string,
  unitCampaignId: string,
  showAndSellId: string,
): string => {
  if (!unit) {
    return `No unit with ID "${unitId}" exists, or you do not have access to it.`;
  }
  if (!campaign) {
    return `Campaign "${unitCampaignId}" is not one of unit "${unitId}"'s campaigns.`;
  }
  if (!inventory) {
    return `No inventory snapshot is available for unit campaign "${unitCampaignId}".`;
  }
  return datasetNotFoundMessage(dataset, unitId, unitCampaignId, showAndSellId);
};

interface ScheduleTabsProps {
  tabValue: ScheduleTabValue;
  onTabChange: (event: SyntheticEvent, newValue: string) => void;
}

/** The five Show & Sell tabs, in workflow order. */
const ScheduleTabs: React.FC<ScheduleTabsProps> = ({ tabValue, onTabChange }) => (
  <Box sx={{ borderBottom: 1, borderColor: 'divider', mb: 3 }}>
    <Tabs value={tabValue} onChange={onTabChange} variant="scrollable" scrollButtons="auto">
      <Tab label="Allocations" value="allocations" icon={<AllocationsIcon />} iconPosition="start" />
      <Tab label="Slots & Signups" value="slots" icon={<SlotsIcon />} iconPosition="start" />
      <Tab label="Work Confirmation" value="work" icon={<WorkIcon />} iconPosition="start" />
      <Tab label="Sales Desk" value="sales" icon={<SalesIcon />} iconPosition="start" />
      <Tab label="Finalization & Reopen" value="finalization" icon={<FinalizationIcon />} iconPosition="start" />
    </Tabs>
  </Box>
);

/** Everything the active tab's section can read from the resolved view. */
interface SectionProps {
  tab: ScheduleTabValue;
  event: EventRow;
  unitTimezone: string;
  allocations: DatasetRow['allocations'];
  positions: InventorySnapshot['positions'];
  signups: DatasetRow['signups'];
  sales: DatasetRow['sales'];
  catalogProducts: DatasetRow['catalogProducts'];
  unitPaymentMethods: DatasetRow['unitPaymentMethods'];
  dataset: DatasetRow;
  roster: RosterScout[];
  refetchAll: () => Promise<void>;
  onOpenPrintableSheets: () => void;
}

/** One renderer per tab value; each is a tiny function so the dispatch stays simple. */
const renderAllocationsSection = ({ event, allocations, positions, refetchAll }: SectionProps) => (
  <EventAllocationsSection
    event={event}
    allocations={allocations}
    positions={positions}
    onChanged={() => { void refetchAll(); }}
  />
);

const renderSlotsAndSignupsSection = ({ event, unitTimezone, signups, roster, refetchAll }: SectionProps) => (
  <EventSlotsAndSignupsSection
    event={event}
    unitTimezone={unitTimezone}
    signups={signups}
    roster={roster}
    onChanged={() => { void refetchAll(); }}
  />
);

const renderWorkSection = ({ event, unitTimezone, signups, refetchAll }: SectionProps) => (
  <EventWorkSection event={event} unitTimezone={unitTimezone} signups={signups} onChanged={refetchAll} />
);

const renderSalesSection = ({
  event,
  unitTimezone,
  catalogProducts,
  unitPaymentMethods,
  allocations,
  sales,
  refetchAll,
  onOpenPrintableSheets,
}: SectionProps) => (
  <EventSalesSection
    event={event}
    unitTimezone={unitTimezone}
    catalogProducts={catalogProducts}
    unitPaymentMethods={unitPaymentMethods}
    allocations={allocations}
    sales={sales}
    onChanged={() => { void refetchAll(); }}
    onOpenPrintableSheets={onOpenPrintableSheets}
  />
);

const renderFinalizationSection = ({ dataset, refetchAll }: SectionProps) => (
  <EventFinalizationSection dataset={dataset} onChanged={() => { void refetchAll(); }} />
);

/** The renderer type: every section renderer takes the full section props. */
type SectionRenderer = (props: SectionProps) => React.ReactElement;

/** One renderer per tab value; the Record keeps the mapping exhaustive. */
const SECTION_RENDERERS: Record<ScheduleTabValue, SectionRenderer> = {
  allocations: renderAllocationsSection,
  slots: renderSlotsAndSignupsSection,
  work: renderWorkSection,
  sales: renderSalesSection,
  finalization: renderFinalizationSection,
};

/** The section behind the active tab; event writes refetch the dataset and inventory. */
const ScheduleSections: React.FC<SectionProps> = (props) => SECTION_RENDERERS[props.tab](props);

interface EventDetailViewProps {
  unit: GqlUnitFieldsFragment;
  campaign: GqlUnitCampaign;
  inventory: InventorySnapshot;
  dataset: DatasetRow;
  tab: ScheduleTabValue;
  onTabChange: (event: SyntheticEvent, newValue: string) => void;
  onBackToUnits: () => void;
  onBackToUnit: () => void;
  onBackToCampaign: () => void;
  refetchAll: () => Promise<void>;
}

/** The resolved event view: breadcrumbs, header, tabs, sections, and the print dialog. */
const EventDetailView: React.FC<EventDetailViewProps> = ({
  unit,
  campaign,
  inventory,
  dataset,
  tab,
  onTabChange,
  onBackToUnits,
  onBackToUnit,
  onBackToCampaign,
  refetchAll,
}) => {
  const [printOpen, setPrintOpen] = useState(false);

  const event = dataset.event;
  const roster = getActiveRoster(campaign);

  const openPrintableSheets = () => setPrintOpen(true);

  return (
    <Box>
      <NavBreadcrumbs
        items={[
          { label: 'Units', onClick: onBackToUnits },
          { label: getUnitDisplayName(unit), onClick: onBackToUnit },
          { label: getCampaignTitle(campaign), onClick: onBackToCampaign },
          { label: event.locationName },
        ]}
      />
      <PageHeader
        title={event.locationName}
        subtitle={getHeaderSubtitle(event, dataset.unitTimezone)}
        backButton={{
          onClick: onBackToCampaign,
          label: 'Back',
          'aria-label': 'Back to campaign',
        }}
        action={
          <Stack direction="row" spacing={1} alignItems="center">
            <Chip label={STATUS_LABELS[event.effectiveStatus]} size="small" variant="outlined" />
            <Button size="small" variant="outlined" onClick={openPrintableSheets}>
              Printable Sheets
            </Button>
          </Stack>
        }
      />
      <ScheduleTabs tabValue={tab} onTabChange={onTabChange} />
      <ScheduleSections
        tab={tab}
        event={event}
        unitTimezone={dataset.unitTimezone}
        allocations={dataset.allocations}
        positions={inventory.positions}
        signups={dataset.signups}
        sales={dataset.sales}
        catalogProducts={dataset.catalogProducts}
        unitPaymentMethods={dataset.unitPaymentMethods}
        dataset={dataset}
        roster={roster}
        refetchAll={refetchAll}
        onOpenPrintableSheets={openPrintableSheets}
      />
      <PrintableSheetsDialog open={printOpen} onClose={() => setPrintOpen(false)} dataset={dataset} />
    </Box>
  );
};

export const ShowAndSellDetailPage: React.FC = () => {
  const params = useParams<{ unitId?: string; unitCampaignId?: string; showAndSellId?: string; tab?: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const unitId = decodeUrlParam(params.unitId);
  // The route carries the bare campaign UUID; reconstruct the UC#<unitId>#<uuid>
  // database composite for every GraphQL query and the dataset route match, so
  // the internal prefix never appears in the URL.
  const unitCampaignId = ensureUnitCampaignId(unitId, decodeUrlParam(params.unitCampaignId));
  const showAndSellId = decodeUrlParam(params.showAndSellId);
  const tab = parseScheduleTab(params.tab);

  const unitQuery = useQuery<{ unit: GqlUnitFieldsFragment | null }>(GET_UNIT, {
    variables: { unitId },
    fetchPolicy: 'network-only',
  });
  const inventoryQuery = useQuery<GqlUnitCampaignInventoryQuery>(UNIT_CAMPAIGN_INVENTORY, {
    variables: { unitCampaignId },
    fetchPolicy: 'network-only',
  });
  const datasetQuery = useQuery<GqlShowAndSellDatasetQuery>(SHOW_AND_SELL_DATASET, {
    variables: { showAndSellId },
    fetchPolicy: 'network-only',
  });

  // Legacy bookmarks keep working: redirect once, silently, into the
  // canonical clean path (replace, so Back does not bounce between the two
  // spellings) — `?tab=` links AND `UC%23<unitId>#<uuid>` composite campaign
  // segments, which would otherwise linger in the address bar until a tab is
  // clicked. Pure URL normalization — independent of the query results.
  const canonicalRedirect = canonicalBookmarkRedirect(unitId, unitCampaignId, showAndSellId, params.unitCampaignId, params.tab, searchParams);
  if (canonicalRedirect !== null) {
    return <Navigate to={canonicalRedirect} replace />;
  }

  const unit = queriedUnit(unitQuery.data);
  const campaign = findUnitCampaign(unit, unitCampaignId);
  const inventory = queriedInventory(inventoryQuery.data);
  const dataset = queriedDataset(datasetQuery.data);
  const queryError = firstQueryError(unitQuery.error, inventoryQuery.error, datasetQuery.error);
  const pieces = resolveDetailView(unit, campaign, inventory, dataset, unitId, unitCampaignId);

  const refetchAll = async (): Promise<void> => {
    await Promise.allSettled([datasetQuery.refetch(), inventoryQuery.refetch()]);
  };

  if (pieces === null) {
    if (anyQueryLoading(unitQuery.loading, inventoryQuery.loading, datasetQuery.loading)) {
      return <LoadingState />;
    }

    if (queryError !== undefined) {
      return <ErrorAlert message={`Failed to load Show & Sell schedule: ${queryError.message}`} />;
    }

    return (
      <EmptyState
        title="Show & Sell Not Found"
        message={getNotFoundMessage(unit, campaign, inventory, dataset, unitId, unitCampaignId, showAndSellId)}
        actionLabel="Back to Campaign"
        onAction={() => {
          void navigate(campaignPath(unitId, unitCampaignId));
        }}
      />
    );
  }

  return (
    <EventDetailView
      unit={pieces.unit}
      campaign={pieces.campaign}
      inventory={pieces.inventory}
      dataset={pieces.dataset}
      tab={tab}
      // The tab lives in the URL as a clean path segment, so refreshes and
      // links preserve it — zero query strings. The campaign segment is the
      // bare UUID (toUnitCampaignUrlId strips any composite prefix), never
      // the UC# form.
      onTabChange={(_event: SyntheticEvent, newValue: string) => {
        void navigate(
          `/units/${unitId}/campaigns/${encodeURIComponent(toUnitCampaignUrlId(unitCampaignId))}/show-sells/${encodeURIComponent(showAndSellId)}/${newValue}`,
          { replace: true },
        );
      }}
      onBackToUnits={() => {
        void navigate('/units');
      }}
      onBackToUnit={() => {
        void navigate(`/units/${unitId}`);
      }}
      onBackToCampaign={() => {
        void navigate(campaignPath(unitId, unitCampaignId));
      }}
      refetchAll={refetchAll}
    />
  );
};
