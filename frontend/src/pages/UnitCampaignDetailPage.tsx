/**
 * UnitCampaignDetailPage - one unit campaign's inventory ledger, movement
 * history, order fulfillment, and Show & Sell follow-through (Show & Sell,
 * slice 3 plus the OWE-06/credits slices).
 *
 * Decodes the route's :unitId and :unitCampaignId (the bare campaign UUID —
 * the UC#<unitId>#<campaignUuid> database composite is reconstructed with
 * `ensureUnitCampaignId`, so no internal prefix ever reaches the URL), fetches
 * GET_UNIT (for the unit's display name, the campaign's metadata, and its
 * active roster) and UNIT_CAMPAIGN_INVENTORY (network-only, refetched after
 * inventory writes), UNIT_CAMPAIGN_SHOW_AND_SELLS (the campaign's event list,
 * one input to We Owe tab visibility), and renders the campaign through MUI
 * tabs in workflow priority: Stock and Show & Sells lead, then Scout Custody,
 * Order Fulfillment, Scout Credits, Movement History, and — only when the
 * campaign opted into it or its inventory carries We Owe activity — We Owe.
 * The active tab is persisted in the URL as a clean kebab-case path segment
 * (/units/:unitId/campaigns/:unitCampaignId/:tab — zero query strings; the
 * retired 'inventory', 'showSells', and 'weOwe' spellings are accepted as
 * legacy aliases), so a hard refresh or a shared link lands on the exact
 * tab. Legacy `?tab=` links are silently redirected into the canonical
 * kebab-case path (retired aliases map onto their canonical spellings).
 * ShowAndSellsSection refetches the event list after its writes, and the
 * shared cache feeds this page's watcher, so enabling We Owe on an event
 * reveals the tab without a reload. Breadcrumbs lead back to /units and the
 * unit; the header carries the campaign name and year, the unit's display
 * name, the unit's council-need basis as a chip, and an Open Reports button
 * that leads to /campaign-reports/unit/:unitId/:unitCampaignId for this unit
 * and campaign — zero query params, zero UC# prefixes.
 */

import React, { type SyntheticEvent } from 'react';
import { useParams, useNavigate, useSearchParams, Navigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Tabs, Tab, Chip, Stack, Button } from '@mui/material';
import {
  Inventory as InventoryIcon,
  History as MovementIcon,
  Assignment as FulfillmentIcon,
  Event as EventIcon,
  People as PeopleIcon,
  ReceiptLong as WeOweIcon,
  Star as CreditsIcon,
} from '@mui/icons-material';

import { GET_UNIT } from '../lib/unitGraphql';
import { UNIT_CAMPAIGN_INVENTORY } from '../lib/inventoryGraphql';
import { UNIT_CAMPAIGN_SHOW_AND_SELLS } from '../lib/showAndSellGraphql';
import { ensureUnitCampaignId, toUnitCampaignUrlId } from '../lib/ids';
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
  GqlUnitCampaignShowAndSellsQuery,
  GqlShowAndSellFieldsFragment,
  GqlSplitMethod,
} from '../types';

/** The campaign inventory snapshot, as fetched by UNIT_CAMPAIGN_INVENTORY. */
type InventorySnapshot = GqlUnitCampaignInventoryQuery['unitCampaignInventory'];

/** One Show & Sell event row, as fetched by UNIT_CAMPAIGN_SHOW_AND_SELLS. */
type ShowAndSellEventRow = GqlShowAndSellFieldsFragment;

/** The seven tab identifiers (kebab-case path segments); the order here is
 * the tab order on screen. */
type CampaignTabValue = 'stock' | 'show-sells' | 'custody' | 'orders' | 'credits' | 'movements' | 'we-owe';

/** The valid :tab path segments; Stock and Show & Sells lead as the primary workflows. */
const CAMPAIGN_TAB_VALUES = ['stock', 'show-sells', 'custody', 'orders', 'credits', 'movements', 'we-owe'] as const;

/** Retired camelCase/legacy tab spellings accepted as path-segment aliases. */
const LEGACY_CAMPAIGN_TAB_ALIASES: Record<string, CampaignTabValue | undefined> = {
  inventory: 'stock',
  showSells: 'show-sells',
  weOwe: 'we-owe',
};

/**
 * The tab from the URL: 'inventory' is the retired legacy alias of 'stock'
 * (the two sections it once stacked are now separate tabs), 'showSells' and
 * 'weOwe' are the retired camelCase spellings of the kebab-case segments, and
 * anything invalid or missing falls back to 'stock'.
 */
const parseCampaignTab = (raw: string | undefined): CampaignTabValue =>
  LEGACY_CAMPAIGN_TAB_ALIASES[raw ?? ''] ?? CAMPAIGN_TAB_VALUES.find((value) => value === raw) ?? 'stock';

/** The clean canonical tab segment for a legacy ?tab= URL value: the retired
 * camelCase aliases map onto their canonical kebab-case spellings. Returns
 * null when the path already names a tab (path wins) or none is present. */
const legacyTabSegment = (searchParams: URLSearchParams, tabParam: string | undefined): string | null => {
  if (tabParam !== undefined) {
    return null;
  }
  const legacyTab = (searchParams.get('tab') ?? '').trim();
  return legacyTab === '' ? null : LEGACY_CAMPAIGN_TAB_ALIASES[legacyTab] ?? legacyTab;
};

/** Decodes a route param, falling back to the empty string when absent. */
const decodeUrlParam = (encoded: string | undefined): string => (encoded ? decodeURIComponent(encoded) : '');

/**
 * The canonical detail URL a legacy bookmark redirects to, or null when the
 * URL is already canonical: both `?tab=` links (retired aliases mapped onto
 * their canonical spellings) and `UC%23<unitId>#<uuid>` composite campaign
 * bookmarks land on the bare-UUID path, keeping the active tab as the `:tab`
 * segment when one is present (the path segment wins over the legacy `?tab=`
 * query, and no segment is invented when neither is present). Pure URL
 * normalization — the redirect target never depends on query results.
 */
const canonicalBookmarkRedirect = (
  unitId: string,
  unitCampaignId: string,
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
  return `/units/${encodeURIComponent(unitId)}/campaigns/${encodeURIComponent(toUnitCampaignUrlId(unitCampaignId))}${suffix}`;
};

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

/** The Show & Sell event list from the event-list query result: an empty list
 * while loading or on error, so the event-driven half of the We Owe gate
 * stays closed until the list arrives. */
const queriedShowAndSells = (data: GqlUnitCampaignShowAndSellsQuery | undefined): ShowAndSellEventRow[] =>
  data?.unitCampaignShowAndSells ?? [];

/** True when the We Owe tab should render: the tab is directly open, an event
 * has enabled We Owe, or any position carries We Owe activity (sold-in-
 * possession or uncovered quantity). The position check backstops the tab's
 * visibility immediately from the inventory snapshot even while the event list
 * is still loading or if its query fails. */
const hasWeOweActivity = (
  showAndSells: ShowAndSellEventRow[],
  positions: InventorySnapshot['positions'],
  tab: CampaignTabValue,
): boolean =>
  tab === 'we-owe' ||
  showAndSells.some((event) => event.weOweEnabled) ||
  positions.some((position) => position.soldInPossessionQty > 0 || position.uncoveredWeOweQty > 0);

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
  showWeOweTab: boolean;
}

/** The campaign tabs; the two primary workflows lead, and the scrollable
 * bar never overflows or wraps awkwardly on narrow viewports. We Owe is an
 * opt-in workflow, so its tab only renders for opted-in campaigns. */
const CampaignTabs: React.FC<CampaignTabsProps> = ({ tabValue, onTabChange, showWeOweTab }) => (
  <Box sx={{ borderBottom: 1, borderColor: 'divider', mb: 2 }}>
    <Tabs value={tabValue} onChange={onTabChange} variant="scrollable" scrollButtons="auto">
      <Tab label="Stock" value="stock" icon={<InventoryIcon />} iconPosition="start" />
      <Tab label="Show & Sells" value="show-sells" icon={<EventIcon />} iconPosition="start" />
      <Tab label="Scout Custody" value="custody" icon={<PeopleIcon />} iconPosition="start" />
      <Tab label="Order Fulfillment" value="orders" icon={<FulfillmentIcon />} iconPosition="start" />
      <Tab label="Scout Credits" value="credits" icon={<CreditsIcon />} iconPosition="start" />
      <Tab label="Movement History" value="movements" icon={<MovementIcon />} iconPosition="start" />
      {showWeOweTab && (
        <Tab label="We Owe" value="we-owe" icon={<WeOweIcon />} iconPosition="start" />
      )}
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
 * The sections behind the non-stock, non-custody tabs: Movement History, Order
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
  if (tab === 'show-sells') {
    return (
      <ShowAndSellsSection
        unitId={unitId}
        unitCampaignId={unitCampaignId}
        unitTimezone={unitTimezone}
        defaultSplitMethod={splitDefault}
        onInventoryChanged={refetchInventory}
      />
    );
  }
  if (tab === 'we-owe') {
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

/** The sections behind the active tab; inventory writes refetch the snapshot.
 * Stock and Scout Custody are their own tabs now (they used to stack on one
 * page), so each renders its section alone. */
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
  if (tab === 'stock') {
    return (
      <InventoryPositionsSection
        unitCampaignId={unitCampaignId}
        positions={inventory.positions}
        councilNeedBasis={inventory.councilNeedBasis}
        onChanged={refetchInventory}
      />
    );
  }
  if (tab === 'custody') {
    return (
      <ScoutCustodySection
        unitCampaignId={unitCampaignId}
        scoutCustody={inventory.scoutCustody}
        products={products}
        roster={roster}
        onChanged={refetchInventory}
      />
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
  tab: CampaignTabValue;
  onTabChange: (event: SyntheticEvent, newValue: string) => void;
  showAndSells: ShowAndSellEventRow[];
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
  tab,
  onTabChange,
  showAndSells,
  onBackToUnits,
  onBackToUnit,
  onOpenReports,
  refetchInventory,
}) => {
  // We Owe is opt-in: the tab shows once a campaign event has enabled it, or
  // once inventory carries We Owe activity (the position backstop keeps the
  // tab reachable while the event list loads or if its query fails). A
  // directly-opened /we-owe path segment keeps the tab visible, and
  // ShowAndSellsSection's list refetch flows through the shared cache, so
  // enabling We Owe on an event reveals the tab without a reload.
  const hasWeOwe = hasWeOweActivity(showAndSells, inventory.positions, tab);

  const products = inventory.positions.map((position) => ({
    productId: position.productId,
    productName: position.productName,
    // The issue dialog caps client-side issuance at each product's unassigned kernel stock.
    availableQty: position.unassignedKernelQty,
  }));
  const roster = campaign.memberships
    .filter((membership) => membership.status === 'ACTIVE')
    .map((membership) => ({
      profileId: membership.profileId,
      campaignId: membership.campaignId,
      sellerName: membership.sellerName,
    }));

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
      <CampaignTabs tabValue={tab} onTabChange={onTabChange} showWeOweTab={hasWeOwe} />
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
  const params = useParams<{ unitId?: string; unitCampaignId?: string; tab?: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const unitId = decodeUrlParam(params.unitId);
  // The route carries the bare campaign UUID; reconstruct the UC#<unitId>#<uuid>
  // database composite for every GraphQL query and child component, so the
  // internal prefix never appears in the URL.
  const unitCampaignId = ensureUnitCampaignId(unitId, decodeUrlParam(params.unitCampaignId));
  const tab = parseCampaignTab(params.tab);

  const unitQuery = useQuery<{ unit: GqlUnitFieldsFragment | null }>(GET_UNIT, {
    variables: { unitId },
    fetchPolicy: 'network-only',
  });
  const inventoryQuery = useQuery<GqlUnitCampaignInventoryQuery>(UNIT_CAMPAIGN_INVENTORY, {
    variables: { unitCampaignId },
    fetchPolicy: 'network-only',
  });
  // The event list is one input to We Owe tab visibility (positions backstop
  // the other). This query is auxiliary: its failure never blocks the page, and
  // with no event opted in and no inventory activity the tab stays hidden (the
  // safe default). cache-and-network shares the cache with ShowAndSellsSection
  // (same query + variables): its post-write refetches feed this watcher, so
  // the tab appears the moment an event enables We Owe without redundant
  // blocking network fetches.
  const showAndSellsQuery = useQuery<GqlUnitCampaignShowAndSellsQuery>(UNIT_CAMPAIGN_SHOW_AND_SELLS, {
    variables: { unitCampaignId },
    skip: !unitCampaignId,
    fetchPolicy: 'cache-and-network',
  });

  // Legacy bookmarks keep working: redirect once, silently, into the
  // canonical clean path (replace, so Back does not bounce between the two
  // spellings) — `?tab=` links AND `UC%23<unitId>#<uuid>` composite campaign
  // segments, which would otherwise linger in the address bar until a tab is
  // clicked. Pure URL normalization — independent of the query results.
  const canonicalRedirect = canonicalBookmarkRedirect(unitId, unitCampaignId, params.unitCampaignId, params.tab, searchParams);
  if (canonicalRedirect !== null) {
    return <Navigate to={canonicalRedirect} replace />;
  }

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
      tab={tab}
      // The tab lives in the URL as a clean kebab-case path segment, so
      // refreshes and links preserve it — zero query strings. The campaign
      // segment is the bare UUID (toUnitCampaignUrlId strips any composite
      // prefix), never the UC# form.
      onTabChange={(_event: SyntheticEvent, newValue: string) => {
        void navigate(
          `/units/${unitId}/campaigns/${encodeURIComponent(toUnitCampaignUrlId(unitCampaignId))}/${newValue}`,
          { replace: true },
        );
      }}
      showAndSells={queriedShowAndSells(showAndSellsQuery.data)}
      onBackToUnits={() => {
        void navigate('/units');
      }}
      onBackToUnit={() => {
        void navigate(`/units/${unitId}`);
      }}
      onOpenReports={() => {
        void navigate(`/campaign-reports/unit/${unitId}/${encodeURIComponent(toUnitCampaignUrlId(unitCampaignId))}`);
      }}
      refetchInventory={() => {
        void inventoryQuery.refetch().catch(() => undefined);
      }}
    />
  );
};
