/**
 * UnitCampaignDetailPage - one unit campaign's inventory ledger, movement
 * history, order fulfillment, and Show & Sell follow-through (Show & Sell,
 * slice 3 plus the OWE-06/credits slices).
 *
 * Decodes the route's :unitId and :unitCampaignId, fetches GET_UNIT (for the
 * unit's display name, the campaign's metadata, and its active roster) and
 * UNIT_CAMPAIGN_INVENTORY (network-only, refetched after inventory writes),
 * and renders the campaign through MUI tabs: Inventory & Custody, Movement
 * History, Order Fulfillment, Show & Sells, We Owe, and Scout Credits.
 * Breadcrumbs lead back to /units and the unit; the header carries the
 * campaign name and year, the unit's display name, the unit's council-need
 * basis as a chip, and an Open Reports button that leads to the campaign
 * reports page for this unit and campaign.
 */

import React, { useState, type SyntheticEvent } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Tabs, Tab, Chip, Stack, Button } from '@mui/material';
import {
  Inventory as InventoryIcon,
  History as MovementIcon,
  Assignment as FulfillmentIcon,
  Event as EventIcon,
  ReceiptLong as WeOweIcon,
  Star as CreditsIcon,
} from '@mui/icons-material';

import { GET_UNIT } from '../lib/unitGraphql';
import { UNIT_CAMPAIGN_INVENTORY } from '../lib/inventoryGraphql';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { NavBreadcrumbs } from '../components/NavBreadcrumbs';
import { InventoryPositionsSection } from '../components/inventory/InventoryPositionsSection';
import { ScoutCustodySection, type ProductOption, type RosterMember } from '../components/inventory/ScoutCustodySection';
import { InventoryMovementsSection } from '../components/inventory/InventoryMovementsSection';
import { OrderFulfillmentSection } from '../components/inventory/OrderFulfillmentSection';
import { ShowAndSellsSection } from '../components/showSell/ShowAndSellsSection';
import { WeOweSection } from '../components/showSell/WeOweSection';
import { ScoutCreditsSection } from '../components/showSell/ScoutCreditsSection';
import type {
  GqlUnitFieldsFragment,
  GqlUnitCampaign,
  GqlCouncilNeedBasis,
  GqlUnitCampaignInventoryQuery,
  GqlSplitMethod,
} from '../types';

/** The campaign inventory snapshot, as fetched by UNIT_CAMPAIGN_INVENTORY. */
type InventorySnapshot = GqlUnitCampaignInventoryQuery['unitCampaignInventory'];

/** The six tab identifiers; the order here is the tab order on screen. */
type CampaignTabValue = 'inventory' | 'movements' | 'orders' | 'showSells' | 'weOwe' | 'credits';

/** Decodes a route param, falling back to the empty string when absent. */
const decodeUrlParam = (encoded: string | undefined): string => (encoded ? decodeURIComponent(encoded) : '');

/** The chip label for a unit's council-need basis. */
const getCouncilNeedBasisLabel = (basis: GqlCouncilNeedBasis): string =>
  basis === 'PHYSICAL_STOCK' ? 'Physical Stock' : 'After Assignments';

/** Friendly unit title: the displayName, or "Type Number". */
const getUnitDisplayName = (unit: GqlUnitFieldsFragment): string =>
  unit.displayName?.trim() || `${unit.unitType} ${unit.unitNumber}`;

/** The campaign's display title: name and year. */
const getCampaignTitle = (campaign: GqlUnitCampaign): string => `${campaign.campaignName} ${campaign.campaignYear}`;

/** The unit from a GET_UNIT result (null when the query has no data yet). */
const queriedUnit = (data: { unit: GqlUnitFieldsFragment | null } | undefined): GqlUnitFieldsFragment | null | undefined =>
  data?.unit;

/** The inventory snapshot from the inventory query result (undefined when there is no data). */
const queriedInventory = (data: GqlUnitCampaignInventoryQuery | undefined): InventorySnapshot | undefined =>
  data?.unitCampaignInventory;

/** The campaign matching the route param within a unit's campaigns, if any. */
const findUnitCampaign = (
  unit: GqlUnitFieldsFragment | null | undefined,
  unitCampaignId: string,
): GqlUnitCampaign | undefined => unit?.campaigns.find((entry) => entry.unitCampaignId === unitCampaignId);

/** True only on initial load, before a unit and inventory snapshot exist. */
const isInitialLoadPending = (
  unitLoading: boolean,
  inventoryLoading: boolean,
  unit: GqlUnitFieldsFragment | null | undefined,
  inventory: InventorySnapshot | undefined,
): boolean => (unitLoading || inventoryLoading) && (!unit || !inventory);

/** The first of the two query errors, if either query failed. */
const firstQueryError = (unitError: Error | undefined, inventoryError: Error | undefined): Error | undefined =>
  unitError ?? inventoryError;

/** The three pieces of a resolved campaign view. */
interface CampaignViewPieces {
  unit: GqlUnitFieldsFragment;
  inventory: InventorySnapshot;
  campaign: GqlUnitCampaign;
}

/** The resolved view pieces, or null when any of the three is missing. */
const resolveCampaignView = (
  unit: GqlUnitFieldsFragment | null | undefined,
  inventory: InventorySnapshot | undefined,
  campaign: GqlUnitCampaign | undefined,
): CampaignViewPieces | null => {
  if (!unit || !inventory || !campaign) {
    return null;
  }
  return { unit, inventory, campaign };
};

/** The not-found message for whichever piece of the campaign view is missing. */
const getNotFoundMessage = (
  unit: GqlUnitFieldsFragment | null | undefined,
  inventory: InventorySnapshot | undefined,
  unitId: string,
  unitCampaignId: string,
): string => {
  if (!unit) {
    return `No unit with ID "${unitId}" exists, or you do not have access to it.`;
  }
  if (!inventory) {
    return `No inventory snapshot is available for unit campaign "${unitCampaignId}".`;
  }
  return `Campaign "${unitCampaignId}" is not one of unit "${unitId}"'s campaigns.`;
};

interface CampaignTabsProps {
  tabValue: CampaignTabValue;
  onTabChange: (event: SyntheticEvent, newValue: string) => void;
}

/** The six campaign tabs. */
const CampaignTabs: React.FC<CampaignTabsProps> = ({ tabValue, onTabChange }) => (
  <Box sx={{ borderBottom: 1, borderColor: 'divider', mb: 3 }}>
    <Tabs value={tabValue} onChange={onTabChange}>
      <Tab label="Inventory & Custody" value="inventory" icon={<InventoryIcon />} iconPosition="start" />
      <Tab label="Movement History" value="movements" icon={<MovementIcon />} iconPosition="start" />
      <Tab label="Order Fulfillment" value="orders" icon={<FulfillmentIcon />} iconPosition="start" />
      <Tab label="Show & Sells" value="showSells" icon={<EventIcon />} iconPosition="start" />
      <Tab label="We Owe" value="weOwe" icon={<WeOweIcon />} iconPosition="start" />
      <Tab label="Scout Credits" value="credits" icon={<CreditsIcon />} iconPosition="start" />
    </Tabs>
  </Box>
);

interface SecondaryTabSectionsProps {
  tab: CampaignTabValue;
  unitId: string;
  unitCampaignId: string;
  unitTimezone: string;
  splitDefault: GqlSplitMethod;
  products: ProductOption[];
  refetchInventory: () => void;
}

/**
 * The sections behind the non-inventory tabs: Movement History, Order
 * Fulfillment, Show & Sells, We Owe, and Scout Credits. Keeping this split
 * keeps every function on the page within the CC 5 complexity gate.
 */
const SecondaryTabSections: React.FC<SecondaryTabSectionsProps> = ({
  tab,
  unitId,
  unitCampaignId,
  unitTimezone,
  splitDefault,
  products,
  refetchInventory,
}) => {
  if (tab === 'movements') {
    return <InventoryMovementsSection unitCampaignId={unitCampaignId} products={products} />;
  }
  if (tab === 'orders') {
    return <OrderFulfillmentSection unitCampaignId={unitCampaignId} onInventoryChanged={refetchInventory} />;
  }
  if (tab === 'showSells') {
    return (
      <ShowAndSellsSection
        unitId={unitId}
        unitCampaignId={unitCampaignId}
        unitTimezone={unitTimezone}
        defaultSplitMethod={splitDefault}
      />
    );
  }
  if (tab === 'weOwe') {
    return <WeOweSection unitCampaignId={unitCampaignId} onInventoryChanged={refetchInventory} />;
  }
  return <ScoutCreditsSection unitCampaignId={unitCampaignId} />;
};

interface TabSectionsProps {
  tab: CampaignTabValue;
  unitId: string;
  unitCampaignId: string;
  unitTimezone: string;
  splitDefault: GqlSplitMethod;
  inventory: InventorySnapshot;
  products: ProductOption[];
  roster: RosterMember[];
  refetchInventory: () => void;
}

/** The sections behind the active tab; inventory writes refetch the snapshot. */
const TabSections: React.FC<TabSectionsProps> = ({
  tab,
  unitId,
  unitCampaignId,
  unitTimezone,
  splitDefault,
  inventory,
  products,
  roster,
  refetchInventory,
}) => {
  if (tab === 'inventory') {
    return (
      <Stack spacing={2}>
        <InventoryPositionsSection
          unitCampaignId={unitCampaignId}
          positions={inventory.positions}
          councilNeedBasis={inventory.councilNeedBasis}
          onChanged={refetchInventory}
        />
        <ScoutCustodySection
          unitCampaignId={unitCampaignId}
          scoutCustody={inventory.scoutCustody}
          products={products}
          roster={roster}
          onChanged={refetchInventory}
        />
      </Stack>
    );
  }
  return (
    <SecondaryTabSections
      tab={tab}
      unitId={unitId}
      unitCampaignId={unitCampaignId}
      unitTimezone={unitTimezone}
      splitDefault={splitDefault}
      products={products}
      refetchInventory={refetchInventory}
    />
  );
};

interface CampaignDetailViewProps {
  unit: GqlUnitFieldsFragment;
  inventory: InventorySnapshot;
  campaign: GqlUnitCampaign;
  unitCampaignId: string;
  onBackToUnits: () => void;
  onBackToUnit: () => void;
  onOpenReports: () => void;
  refetchInventory: () => void;
}

/** The resolved campaign view: breadcrumbs, header, tabs, and the active sections. */
const CampaignDetailView: React.FC<CampaignDetailViewProps> = ({
  unit,
  inventory,
  campaign,
  unitCampaignId,
  onBackToUnits,
  onBackToUnit,
  onOpenReports,
  refetchInventory,
}) => {
  const [tab, setTab] = useState<CampaignTabValue>('inventory');

  const products = inventory.positions.map((position) => ({
    productId: position.productId,
    productName: position.productName,
  }));
  const roster = campaign.memberships
    .filter((membership) => membership.status === 'ACTIVE')
    .map((membership) => ({
      profileId: membership.profileId,
      campaignId: membership.campaignId,
      sellerName: membership.sellerName,
    }));

  const handleTabChange = (_event: SyntheticEvent, newValue: string) => {
    setTab(newValue as CampaignTabValue);
  };

  return (
    <Box>
      <NavBreadcrumbs
        items={[
          { label: 'Units', onClick: onBackToUnits },
          { label: getUnitDisplayName(unit), onClick: onBackToUnit },
          { label: getCampaignTitle(campaign) },
        ]}
      />
      <PageHeader
        title={getCampaignTitle(campaign)}
        subtitle={getUnitDisplayName(unit)}
        backButton={{
          onClick: onBackToUnit,
          label: 'Back',
          'aria-label': 'Back to unit',
        }}
        action={
          <Stack direction="row" spacing={1} alignItems="center">
            <Chip label={getCouncilNeedBasisLabel(inventory.councilNeedBasis)} size="small" variant="outlined" />
            <Button size="small" variant="outlined" onClick={onOpenReports} data-testid="open-unit-campaign-reports-button">
              Open Reports
            </Button>
          </Stack>
        }
      />
      <CampaignTabs tabValue={tab} onTabChange={handleTabChange} />
      <TabSections
        tab={tab}
        unitId={unit.unitId}
        unitCampaignId={unitCampaignId}
        unitTimezone={unit.timezone}
        splitDefault={unit.splitDefault}
        inventory={inventory}
        products={products}
        roster={roster}
        refetchInventory={refetchInventory}
      />
    </Box>
  );
};

/** A query error blocks the page only before the campaign view has resolved. */
const blockingQueryError = (
  error: Error | undefined,
  pieces: CampaignViewPieces | null,
): Error | undefined => (pieces === null ? error : undefined);

export const UnitCampaignDetailPage: React.FC = () => {
  const params = useParams<{ unitId?: string; unitCampaignId?: string }>();
  const navigate = useNavigate();
  const unitId = decodeUrlParam(params.unitId);
  const unitCampaignId = decodeUrlParam(params.unitCampaignId);

  const unitQuery = useQuery<{ unit: GqlUnitFieldsFragment | null }>(GET_UNIT, {
    variables: { unitId },
    fetchPolicy: 'network-only',
  });
  const inventoryQuery = useQuery<GqlUnitCampaignInventoryQuery>(UNIT_CAMPAIGN_INVENTORY, {
    variables: { unitCampaignId },
    fetchPolicy: 'network-only',
  });

  const unit = queriedUnit(unitQuery.data);
  const inventory = queriedInventory(inventoryQuery.data);
  const campaign = findUnitCampaign(unit, unitCampaignId);
  const queryError = firstQueryError(unitQuery.error, inventoryQuery.error);
  const pieces = resolveCampaignView(unit, inventory, campaign);

  if (isInitialLoadPending(unitQuery.loading, inventoryQuery.loading, unit, inventory)) {
    return <LoadingState />;
  }

  const blockingError = blockingQueryError(queryError, pieces);
  if (blockingError !== undefined) {
    return <ErrorAlert message={`Failed to load campaign inventory: ${blockingError.message}`} />;
  }

  if (pieces === null) {
    return (
      <EmptyState
        title="Campaign Inventory Not Found"
        message={getNotFoundMessage(unit, inventory, unitId, unitCampaignId)}
        actionLabel="Back to Unit"
        onAction={() => {
          void navigate(`/units/${unitId}`);
        }}
      />
    );
  }

  return (
    <CampaignDetailView
      unit={pieces.unit}
      inventory={pieces.inventory}
      campaign={pieces.campaign}
      unitCampaignId={unitCampaignId}
      onBackToUnits={() => {
        void navigate('/units');
      }}
      onBackToUnit={() => {
        void navigate(`/units/${unitId}`);
      }}
      onOpenReports={() => {
        void navigate(
          `/campaign-reports?unitId=${encodeURIComponent(unitId)}&unitCampaignId=${encodeURIComponent(unitCampaignId)}`,
        );
      }}
      refetchInventory={() => {
        void inventoryQuery.refetch().catch(() => undefined);
      }}
    />
  );
};
