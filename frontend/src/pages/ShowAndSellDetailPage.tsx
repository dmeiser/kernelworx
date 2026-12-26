/**
 * ShowAndSellDetailPage - one Show & Sell event's admin schedule view
 * (Show & Sell, slice 3).
 *
 * Decodes the route's :unitId, :unitCampaignId, and :showAndSellId, fetches
 * GET_UNIT (for the unit's display name, the campaign's metadata, and its
 * active roster), UNIT_CAMPAIGN_INVENTORY (the positions the allocations
 * section edits against), and SHOW_AND_SELL_SCHEDULE (network-only, refetched
 * after event writes), and renders the event through three MUI tabs:
 * Allocations, Slots & Signups, and Work Confirmation. Breadcrumbs lead back
 * to /units, the unit, and the unit campaign; the header carries the event's
 * location name, its start-end window in the unit's timezone (plus the address
 * when set), a back button to the campaign, and the event's effective status
 * as a chip.
 */

import React, { useState, type SyntheticEvent } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Tabs, Tab, Chip } from '@mui/material';
import {
  Inventory as AllocationsIcon,
  Event as SlotsIcon,
  Assignment as WorkIcon,
} from '@mui/icons-material';

import { GET_UNIT } from '../lib/unitGraphql';
import { UNIT_CAMPAIGN_INVENTORY } from '../lib/inventoryGraphql';
import { SHOW_AND_SELL_SCHEDULE } from '../lib/showAndSellGraphql';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { NavBreadcrumbs } from '../components/NavBreadcrumbs';
import { EventAllocationsSection } from '../components/showSell/EventAllocationsSection';
import { EventSlotsAndSignupsSection, type RosterScout } from '../components/showSell/EventSlotsAndSignupsSection';
import { EventWorkSection } from '../components/showSell/EventWorkSection';
import type {
  GqlUnitFieldsFragment,
  GqlUnitCampaign,
  GqlUnitCampaignInventoryQuery,
  GqlShowAndSellScheduleQuery,
  GqlShowAndSellFieldsFragment,
  GqlEventInventoryAllocationFieldsFragment,
  GqlShowAndSellSignupFieldsFragment,
  GqlInventoryPositionFieldsFragment,
} from '../types';

/** The campaign inventory snapshot, as fetched by UNIT_CAMPAIGN_INVENTORY. */
type InventorySnapshot = GqlUnitCampaignInventoryQuery['unitCampaignInventory'];

/** The schedule snapshot, as fetched by SHOW_AND_SELL_SCHEDULE. */
type ScheduleSnapshot = GqlShowAndSellScheduleQuery['showAndSellSchedule'];

/** The three tab identifiers; the order here is the tab order on screen. */
type ScheduleTabValue = 'allocations' | 'slots' | 'work';

/** Decodes a route param, falling back to the empty string when absent. */
const decodeUrlParam = (encoded: string | undefined): string => (encoded ? decodeURIComponent(encoded) : '');

/** The unit campaign page this event's breadcrumbs and back button lead to. */
const campaignPath = (unitId: string, unitCampaignId: string): string =>
  `/units/${unitId}/campaigns/${encodeURIComponent(unitCampaignId)}`;

/** Friendly unit title: the displayName, or "Type Number". */
const getUnitDisplayName = (unit: GqlUnitFieldsFragment): string =>
  unit.displayName?.trim() || `${unit.unitType} ${unit.unitNumber}`;

/** The campaign's display title: name and year. */
const getCampaignTitle = (campaign: GqlUnitCampaign): string => `${campaign.campaignName} ${campaign.campaignYear}`;

/** Formats one instant in the unit's timezone for display. */
const formatInTimezone = (iso: string, timeZone: string): string =>
  new Intl.DateTimeFormat('en-US', {
    timeZone,
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(new Date(iso));

/** The event's start-end window formatted in the unit's timezone. */
const formatEventWindow = (event: GqlShowAndSellFieldsFragment, unitTimezone: string): string =>
  `${formatInTimezone(event.startAt, unitTimezone)} – ${formatInTimezone(event.endAt, unitTimezone)}`;

/** The header subtitle: the event window, the unit timezone, and the address when set. */
const getHeaderSubtitle = (event: GqlShowAndSellFieldsFragment, unitTimezone: string): string => {
  const windowAndZone = `${formatEventWindow(event, unitTimezone)} · ${unitTimezone}`;
  return event.address ? `${windowAndZone} · ${event.address}` : windowAndZone;
};

/** The unit from a GET_UNIT result (null when the query has no data yet). */
const queriedUnit = (data: { unit: GqlUnitFieldsFragment | null } | undefined): GqlUnitFieldsFragment | null | undefined =>
  data?.unit;

/** The inventory snapshot from the inventory query result (undefined when there is no data). */
const queriedInventory = (data: GqlUnitCampaignInventoryQuery | undefined): InventorySnapshot | undefined =>
  data?.unitCampaignInventory;

/** The schedule snapshot from the schedule query result (undefined when there is no data). */
const queriedSchedule = (data: GqlShowAndSellScheduleQuery | undefined): ScheduleSnapshot | undefined =>
  data?.showAndSellSchedule;

/** The campaign matching the route param within a unit's campaigns, if any. */
const findUnitCampaign = (
  unit: GqlUnitFieldsFragment | null | undefined,
  unitCampaignId: string,
): GqlUnitCampaign | undefined => unit?.campaigns.find((entry) => entry.unitCampaignId === unitCampaignId);

/** True while any of the page's three queries is still in flight. */
const anyQueryLoading = (unitLoading: boolean, inventoryLoading: boolean, scheduleLoading: boolean): boolean =>
  unitLoading || inventoryLoading || scheduleLoading;

/** The first of the three query errors, if any query failed. */
const firstQueryError = (
  unitError: Error | undefined,
  inventoryError: Error | undefined,
  scheduleError: Error | undefined,
): Error | undefined => unitError ?? inventoryError ?? scheduleError;

/** The campaign's ACTIVE memberships as the roster the slots section signs up. */
const getActiveRoster = (campaign: GqlUnitCampaign): RosterScout[] =>
  campaign.memberships
    .filter((membership) => membership.status === 'ACTIVE')
    .map((membership) => ({
      profileId: membership.profileId,
      campaignId: membership.campaignId,
      sellerName: membership.sellerName,
    }));

/** The four pieces of a resolved schedule view. */
interface ScheduleViewPieces {
  unit: GqlUnitFieldsFragment;
  campaign: GqlUnitCampaign;
  inventory: InventorySnapshot;
  schedule: ScheduleSnapshot;
}

/** The resolved view pieces, or null when any of the four is missing. */
const resolveScheduleView = (
  unit: GqlUnitFieldsFragment | null | undefined,
  campaign: GqlUnitCampaign | undefined,
  inventory: InventorySnapshot | undefined,
  schedule: ScheduleSnapshot | undefined,
): ScheduleViewPieces | null => {
  if (!unit || !campaign || !inventory || !schedule) {
    return null;
  }
  return { unit, campaign, inventory, schedule };
};

/** The not-found message for whichever piece of the schedule view is missing. */
const getNotFoundMessage = (
  unit: GqlUnitFieldsFragment | null | undefined,
  campaign: GqlUnitCampaign | undefined,
  inventory: InventorySnapshot | undefined,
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
  return `No Show & Sell schedule is available for event "${showAndSellId}".`;
};

interface ScheduleTabsProps {
  tabValue: ScheduleTabValue;
  onTabChange: (event: SyntheticEvent, newValue: string) => void;
}

/** The three Show & Sell tabs. */
const ScheduleTabs: React.FC<ScheduleTabsProps> = ({ tabValue, onTabChange }) => (
  <Box sx={{ borderBottom: 1, borderColor: 'divider', mb: 3 }}>
    <Tabs value={tabValue} onChange={onTabChange}>
      <Tab label="Allocations" value="allocations" icon={<AllocationsIcon />} iconPosition="start" />
      <Tab label="Slots & Signups" value="slots" icon={<SlotsIcon />} iconPosition="start" />
      <Tab label="Work Confirmation" value="work" icon={<WorkIcon />} iconPosition="start" />
    </Tabs>
  </Box>
);

interface ScheduleSectionsProps {
  tab: ScheduleTabValue;
  event: GqlShowAndSellFieldsFragment;
  unitTimezone: string;
  allocations: GqlEventInventoryAllocationFieldsFragment[];
  positions: GqlInventoryPositionFieldsFragment[];
  signups: GqlShowAndSellSignupFieldsFragment[];
  roster: RosterScout[];
  refetchAll: () => void;
}

/** The sections behind the active tab; event writes refetch the schedule and inventory. */
const ScheduleSections: React.FC<ScheduleSectionsProps> = ({
  tab,
  event,
  unitTimezone,
  allocations,
  positions,
  signups,
  roster,
  refetchAll,
}) => {
  if (tab === 'allocations') {
    return (
      <EventAllocationsSection
        event={event}
        allocations={allocations}
        positions={positions}
        onChanged={refetchAll}
      />
    );
  }
  if (tab === 'slots') {
    return (
      <EventSlotsAndSignupsSection
        event={event}
        unitTimezone={unitTimezone}
        signups={signups}
        roster={roster}
        onChanged={refetchAll}
      />
    );
  }
  return <EventWorkSection event={event} signups={signups} onChanged={refetchAll} />;
};

interface ScheduleDetailViewProps {
  unit: GqlUnitFieldsFragment;
  campaign: GqlUnitCampaign;
  inventory: InventorySnapshot;
  schedule: ScheduleSnapshot;
  onBackToUnits: () => void;
  onBackToUnit: () => void;
  onBackToCampaign: () => void;
  refetchAll: () => void;
}

/** The resolved schedule view: breadcrumbs, header, tabs, and the active sections. */
const ScheduleDetailView: React.FC<ScheduleDetailViewProps> = ({
  unit,
  campaign,
  inventory,
  schedule,
  onBackToUnits,
  onBackToUnit,
  onBackToCampaign,
  refetchAll,
}) => {
  const [tab, setTab] = useState<ScheduleTabValue>('allocations');

  const event = schedule.event;
  const roster = getActiveRoster(campaign);

  const handleTabChange = (_event: SyntheticEvent, newValue: string) => {
    setTab(newValue as ScheduleTabValue);
  };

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
        subtitle={getHeaderSubtitle(event, schedule.unitTimezone)}
        backButton={{
          onClick: onBackToCampaign,
          label: 'Back',
          'aria-label': 'Back to campaign',
        }}
        action={<Chip label={event.effectiveStatus} size="small" variant="outlined" />}
      />
      <ScheduleTabs tabValue={tab} onTabChange={handleTabChange} />
      <ScheduleSections
        tab={tab}
        event={event}
        unitTimezone={schedule.unitTimezone}
        allocations={schedule.allocations}
        positions={inventory.positions}
        signups={schedule.signups}
        roster={roster}
        refetchAll={refetchAll}
      />
    </Box>
  );
};

export const ShowAndSellDetailPage: React.FC = () => {
  const params = useParams<{ unitId?: string; unitCampaignId?: string; showAndSellId?: string }>();
  const navigate = useNavigate();
  const unitId = decodeUrlParam(params.unitId);
  const unitCampaignId = decodeUrlParam(params.unitCampaignId);
  const showAndSellId = decodeUrlParam(params.showAndSellId);

  const unitQuery = useQuery<{ unit: GqlUnitFieldsFragment | null }>(GET_UNIT, {
    variables: { unitId },
    fetchPolicy: 'network-only',
  });
  const inventoryQuery = useQuery<GqlUnitCampaignInventoryQuery>(UNIT_CAMPAIGN_INVENTORY, {
    variables: { unitCampaignId },
    fetchPolicy: 'network-only',
  });
  const scheduleQuery = useQuery<GqlShowAndSellScheduleQuery>(SHOW_AND_SELL_SCHEDULE, {
    variables: { showAndSellId },
    fetchPolicy: 'network-only',
  });

  const unit = queriedUnit(unitQuery.data);
  const campaign = findUnitCampaign(unit, unitCampaignId);
  const inventory = queriedInventory(inventoryQuery.data);
  const schedule = queriedSchedule(scheduleQuery.data);
  const queryError = firstQueryError(unitQuery.error, inventoryQuery.error, scheduleQuery.error);
  const pieces = resolveScheduleView(unit, campaign, inventory, schedule);

  if (anyQueryLoading(unitQuery.loading, inventoryQuery.loading, scheduleQuery.loading)) {
    return <LoadingState />;
  }

  if (queryError !== undefined) {
    return <ErrorAlert message={`Failed to load Show & Sell schedule: ${queryError.message}`} />;
  }

  if (pieces === null) {
    return (
      <EmptyState
        title="Show & Sell Not Found"
        message={getNotFoundMessage(unit, campaign, inventory, unitId, unitCampaignId, showAndSellId)}
        actionLabel="Back to Campaign"
        onAction={() => {
          void navigate(campaignPath(unitId, unitCampaignId));
        }}
      />
    );
  }

  return (
    <ScheduleDetailView
      unit={pieces.unit}
      campaign={pieces.campaign}
      inventory={pieces.inventory}
      schedule={pieces.schedule}
      onBackToUnits={() => {
        void navigate('/units');
      }}
      onBackToUnit={() => {
        void navigate(`/units/${unitId}`);
      }}
      onBackToCampaign={() => {
        void navigate(campaignPath(unitId, unitCampaignId));
      }}
      refetchAll={() => {
        void scheduleQuery.refetch();
        void inventoryQuery.refetch();
      }}
    />
  );
};
