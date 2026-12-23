function unitBasis(unit?: GqlUnit | null): 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS' {
  return unit?.councilNeedBasis ?? 'PHYSICAL_STOCK';
}

import React, { useCallback, useMemo, useState } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Button, MenuItem, Stack, TextField, Typography } from '@mui/material';
import {
  GET_INVENTORY_POSITION_WATERMARKS,
  GET_INVENTORY_POSITIONS,
  GET_SCOUT_CUSTODY_BALANCE_WATERMARKS,
  GET_SCOUT_CUSTODY_BALANCES,
  GET_UNIT,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS,
  LIST_UNIT_CAMPAIGN_ORDER_LINES,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_WE_OWE_OBLIGATION_WATERMARKS,
  LIST_WE_OWE_OBLIGATIONS,
} from '../lib/graphql';
import {
  custodyBalanceSource,
  inventoryAllocationSource,
  inventoryBalanceSource,
  obligationSource,
  orderLineSource,
  type VersionSource,
} from '../lib/reportValidation';
import {
  assembleInventoryReport,
  type CustodyFact,
  type EventAllocationFact,
  type InventoryBalanceFact,
  type InventoryReportResult,
  type OrderLineDemandFact,
  type WeOweQuantityFact,
} from '../lib/inventoryReport';
import { orderLineIdentity, reportRead, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
import { useReportScreen, type ReportScreenPhase, type ReportScreenState } from '../hooks/useReportScreen';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import { ReportScreenView, type ReportScreenSection } from '../components/ReportScreenView';
import { useReportAccess } from '../components/ReportAccessGate';
import { UnitCampaignGateView } from '../components/UnitCampaignAccessGate';
import { ErrorAlert } from '../components/ErrorAlert';
import { getErrorMessage } from '../lib/api-utils';
import { LoadingState } from '../components/LoadingState';
import { useReportParams } from '../lib/reportScope';
import { SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlAdminOrderLineFact,
  GqlGetUnitCampaignCatalogQuery,
  GqlUnit,
  GqlGetUnitQuery,
  GqlScoutCustodyBalance,
  GqlShowAndSellAllocation,
  GqlUnitCampaignMembership,
  GqlListUnitCampaignRosterQuery,
  GqlWeOweObligation,
  GqlInventoryPosition,
} from '../types/graphql-generated';

const ROSTER_PAGE_SIZE = 100;

type InventoryReadKind = 'balances' | 'custody' | 'allocations' | 'obligations' | 'orderLines';

function isStoredBalance(row: GqlInventoryPosition): boolean {
  return row.version > 0;
}

const storedBalanceSource: VersionSource<GqlInventoryPosition> = {
  ...inventoryBalanceSource,
  include: isStoredBalance,
};

function inventoryReads(unitCampaignId: string, productId: string): ReportRead<InventoryReadKind>[] {
  const product = productId === '' ? undefined : productId;
  const byProduct = { unitCampaignId, productId: product };
  // WORK-789 scope reconciliation: productIds is intentionally undefined in
  // all-products mode. The campaign catalog is not the product universe
  // (updateCatalog has no in-use guard), so filtering to catalog IDs would
  // silently drop stored balances for removed-catalog products. WORK-732
  // re-keyed InventoryMovement under MOVEMENT#, bounding this unfiltered read
  // to state rows; it never scans movement history.
  const productIds = product === undefined ? undefined : [product];
  return [
    reportRead<GqlInventoryPosition, InventoryReadKind>({
      kind: 'balances',
      label: 'Stock balances',
      query: GET_INVENTORY_POSITIONS,
      watermarkQuery: GET_INVENTORY_POSITION_WATERMARKS,
      field: 'inventoryPositions',
      variables: { unitCampaignId, productIds },
      identity: (row) => `balance:${row.unitCampaignId}:${row.productId}`,
      versions: storedBalanceSource,
    }),
    reportRead<GqlScoutCustodyBalance, InventoryReadKind>({
      kind: 'custody',
      label: 'Stock with Scouts',
      query: GET_SCOUT_CUSTODY_BALANCES,
      watermarkQuery: GET_SCOUT_CUSTODY_BALANCE_WATERMARKS,
      field: 'scoutCustodyBalances',
      variables: byProduct,
      identity: (row) => `custody:${row.unitCampaignId}:${row.productId}:${row.profileId}`,
      versions: custodyBalanceSource,
    }),
    reportRead<GqlShowAndSellAllocation, InventoryReadKind>({
      kind: 'allocations',
      label: 'Event allocations',
      query: LIST_EVENT_INVENTORY_ALLOCATIONS,
      watermarkQuery: LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS,
      field: 'eventInventoryAllocations',
      variables: byProduct,
      identity: (row) => `allocation:${row.unitCampaignId}:${row.productId}:${row.showAndSellId}`,
      versions: inventoryAllocationSource,
    }),
    reportRead<GqlWeOweObligation, InventoryReadKind>({
      kind: 'obligations',
      label: 'We Owe obligations',
      query: LIST_WE_OWE_OBLIGATIONS,
      watermarkQuery: LIST_WE_OWE_OBLIGATION_WATERMARKS,
      field: 'weOweObligations',
      variables: byProduct,
      identity: (row) => `obligation:${row.weOweId}`,
      versions: obligationSource,
    }),
    reportRead<GqlAdminOrderLineFact, InventoryReadKind>({
      kind: 'orderLines',
      label: 'Order lines',
      query: LIST_UNIT_CAMPAIGN_ORDER_LINES,
      watermarkQuery: LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS,
      field: 'unitCampaignOrderLines',
      variables: byProduct,
      createIdentity: () => orderLineIdentity(''),
      versions: orderLineSource,
    }),
  ];
}

function rowsOf<T>(walk: ReportWalkResult, kind: InventoryReadKind): T[] {
  return walk.reads.filter((read) => read.kind === kind).flatMap((read) => read.rows as T[]);
}

function lineOrigin(row: GqlAdminOrderLineFact): string {
  if (row.unitCampaignId == null)
    throw new Error(`An Order line (${row.orderId}) names no Unit Campaign, so this report cannot attribute it.`);
  return row.unitCampaignId;
}

interface RawInventoryRows {
  balances: InventoryBalanceFact[];
  custody: CustodyFact[];
  allocations: EventAllocationFact[];
  obligations: WeOweQuantityFact[];
  orderLines: OrderLineDemandFact[];
}

interface RawInventoryWalk {
  walkKey: string;
  rows: RawInventoryRows;
  versions: Record<string, number>;
  generatedAt: string;
}

function extractInventoryRows(walk: ReportWalkResult): RawInventoryRows {
  const balances = rowsOf<GqlInventoryPosition>(walk, 'balances').filter(isStoredBalance);
  const custody = rowsOf<GqlScoutCustodyBalance>(walk, 'custody');
  const allocations = rowsOf<GqlShowAndSellAllocation>(walk, 'allocations');
  const obligations = rowsOf<GqlWeOweObligation>(walk, 'obligations');
  const orderLines = rowsOf<GqlAdminOrderLineFact>(walk, 'orderLines');
  return {
    balances: balances.map((row): InventoryBalanceFact => ({
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      kernelPhysicalQty: row.kernelPhysicalQty,
      councilOnOrderQty: row.councilOnOrderQty,
    })),
    custody: custody.map((row): CustodyFact => ({
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      profileId: row.profileId,
      withScoutQty: row.withScoutQty,
    })),
    allocations: allocations.map((row): EventAllocationFact => ({
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      showAndSellId: row.showAndSellId,
      status: row.status,
      allocatedQty: row.allocatedQty,
      soldQty: row.soldQty,
      releasedQty: row.releasedQty,
      remainingQty: row.remainingQty,
    })),
    obligations: obligations.map((row): WeOweQuantityFact => ({
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      status: row.status,
      originalQty: row.originalQty,
      fulfilledQty: row.fulfilledQty,
      cancelledQty: row.cancelledQty,
      reservedQty: row.reservedQty,
      remainingQty: row.remainingQty,
    })),
    orderLines: orderLines.map((row): OrderLineDemandFact => ({
      unitCampaignId: lineOrigin(row),
      productId: row.productId,
      quantity: row.quantity,
      fulfilledQuantity: row.fulfilledQuantity,
    })),
  };
}

function useCampaignNames(unitCampaignId: string) {
  const skip = unitCampaignId === '';
  const catalogQuery = useQuery<GqlGetUnitCampaignCatalogQuery>(GET_UNIT_CAMPAIGN_CATALOG, {
    variables: { unitCampaignId },
    fetchPolicy: 'no-cache',
    skip,
  });
  const rosterQuery = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, {
    variables: { unitCampaignId, status: undefined, page: { limit: ROSTER_PAGE_SIZE } },
    fetchPolicy: 'no-cache',
    skip,
  });
  const roster = useCompleteConnection<GqlUnitCampaignMembership>(rosterQuery.data?.unitCampaignRoster, {
    query: LIST_UNIT_CAMPAIGN_ROSTER,
    field: 'unitCampaignRoster',
    limit: ROSTER_PAGE_SIZE,
    variables: { unitCampaignId, status: undefined },
    fetchPolicy: 'no-cache',
  });
  const products = useMemo(() => catalogQuery.data?.unitCampaignCatalog?.products ?? [], [catalogQuery.data]);
  const blockers = [
    skip,
    catalogQuery.loading,
    catalogQuery.error !== undefined,
    rosterQuery.loading,
    rosterQuery.error !== undefined,
    roster.loadingRest,
    roster.failedRest,
  ];
  const ready = !blockers.some(Boolean);
  const namesFailure = namesFailureOf(catalogQuery.error, rosterQuery.error, roster.failedRest);
  const names = useMemo(
    () => ({
      productNames: Object.fromEntries(products.map((product) => [product.productId, product.productName])),
      scoutNames: Object.fromEntries(roster.items.map((row) => [row.profileId, scoutLabel(row)])),
    }),
    [products, roster.items],
  );
  return {
    names,
    products,
    ready,
    namesFailure,
    retry: () => {
      void catalogQuery.refetch().catch(() => undefined);
      void rosterQuery.refetch().catch(() => undefined);
      roster.retry();
    },
  };
}

function namesFailureOf(
  catalogError: Error | undefined,
  rosterError: Error | undefined,
  rosterIncomplete: boolean,
): string | null {
  if (catalogError !== undefined)
    return `The campaign's products could not be read: ${getErrorMessage(catalogError, 'the product catalog is not answering.')}`;
  if (rosterError !== undefined)
    return `The campaign's roster could not be read: ${getErrorMessage(rosterError, 'the roster is not answering.')}`;
  if (rosterIncomplete)
    return 'The roster could not be read to its end, so the Scout names in this report would be incomplete.';
  return null;
}

function scoutLabel(row: GqlUnitCampaignMembership): string {
  const name = row.scoutName?.trim() ?? '';
  return name === '' ? row.profileId : name;
}

const STILL_LOADING: ReportScreenState<InventoryReportResult> = { phase: 'loading' };
const RETRYABLE_WALK_PHASES: readonly ReportScreenPhase[] = ['failed', 'incomplete', 'cancelled'];

function pendingLoadOf(
  screenState: ReportScreenState<RawInventoryWalk>,
  raw: RawInventoryWalk | undefined,
  currentWalkKey: string,
): ReportScreenState<InventoryReportResult> {
  if (raw !== undefined && raw.walkKey !== currentWalkKey) return STILL_LOADING;
  return {
    phase: screenState.phase,
    progress: screenState.progress,
    message: screenState.message,
    versions: screenState.versions,
  };
}

function assembledReportOf(
  screenState: ReportScreenState<RawInventoryWalk>,
  namesReady: boolean,
  unitCampaignId: string,
  productId: string,
  basis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS',
  names: { productNames: Readonly<Record<string, string>>; scoutNames: Readonly<Record<string, string>> },
): { load: ReportScreenState<InventoryReportResult>; report: InventoryReportResult | undefined } {
  const raw = screenState.report;
  const currentWalkKey = `${unitCampaignId}|${productId}`;
  if (screenState.phase !== 'ready' || raw === undefined || raw.walkKey !== currentWalkKey) {
    return { load: pendingLoadOf(screenState, raw, currentWalkKey), report: undefined };
  }
  if (!namesReady) {
    return { load: STILL_LOADING, report: undefined };
  }
  return buildInventoryReport(raw, unitCampaignId, productId, basis, names);
}

function buildInventoryReport(
  raw: RawInventoryWalk,
  unitCampaignId: string,
  productId: string,
  basis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS',
  names: { productNames: Readonly<Record<string, string>>; scoutNames: Readonly<Record<string, string>> },
): { load: ReportScreenState<InventoryReportResult>; report: InventoryReportResult | undefined } {
  try {
    const report = assembleInventoryReport(
      { ...raw.rows, unitCampaignId, primaryBasis: basis, productNames: names.productNames, scoutNames: names.scoutNames },
      {
        filters: productId === '' ? [] : [`product ${productId}`],
        generatedAt: raw.generatedAt,
        sourceVersions: raw.versions,
      },
    );
    return { load: { phase: 'ready', report, versions: raw.versions }, report };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return { load: { phase: 'failed', message }, report: undefined };
  }
}

const NamesFailureAlert: React.FC<{ message: string; onRetry: () => void }> = ({ message, onRetry }) => (
  <>
    <ErrorAlert message={`The report cannot be assembled yet. ${message}`} data-testid="report-names-failure" />
    <Button onClick={onRetry} data-testid="report-names-retry" sx={{ minHeight: 44 }}>
      Try again
    </Button>
  </>
);

export const InventoryReportPage: React.FC = () => {
  const { unitId, unitCampaignId } = useReportParams();
  return <InventoryReportRoute key={`${unitId}:${unitCampaignId}`} unitId={unitId} unitCampaignId={unitCampaignId} />;
};

const InventoryReportRoute: React.FC<{ unitId: string; unitCampaignId: string }> = ({ unitId, unitCampaignId }) => {
  const client = useApolloClient();
  const [productId, setProductId] = useState('');
  const access = useReportAccess(unitCampaignId, unitId);
  const unitQuery = useQuery<GqlGetUnitQuery>(GET_UNIT, {
    variables: { unitId },
    fetchPolicy: 'no-cache',
    skip: unitId === '',
  });
  const { names, products, ready, namesFailure, retry } = useCampaignNames(unitCampaignId);
  const basis = unitBasis(unitQuery.data?.unit);
  const currentWalkKey = `${unitCampaignId}|${productId}`;

  const reads = useMemo(() => inventoryReads(unitCampaignId, productId), [unitCampaignId, productId]);
  const assemble = useCallback(
    (walk: ReportWalkResult, generatedAt: string): RawInventoryWalk => ({
      walkKey: currentWalkKey,
      rows: extractInventoryRows(walk),
      versions: walk.versions,
      generatedAt,
    }),
    [currentWalkKey],
  );

  const screen = useReportScreen<RawInventoryWalk>({
    client,
    scope: { unitCampaignId },
    reads,
    walkKey: currentWalkKey,
    enabled: unitCampaignId !== '',
    verifyConsistency: true,
    assemble,
  });

  const assembled = useMemo(
    () => assembledReportOf(screen.state, ready && !unitQuery.loading, unitCampaignId, productId, basis, names),
    [basis, names, productId, ready, screen.state, unitCampaignId, unitQuery.loading],
  );

  const retryGate = () => {
    access.retry();
    if (unitQuery.error !== undefined) void unitQuery.refetch().catch(() => undefined);
  };
  const retryUnit = () => {
    void unitQuery.refetch().catch(() => undefined);
  };
  const retryNames = () => {
    retry();
    if (RETRYABLE_WALK_PHASES.includes(screen.state.phase)) screen.reload();
  };

  if (access.gate.kind !== 'ready') {
    return (
      <UnitCampaignGateView gate={access.gate} copy={access.copy} onRetry={retryGate}>
        {() => null}
      </UnitCampaignGateView>
    );
  }
  const unitBlocker = unitGateOf(unitQuery, retryUnit);
  if (unitBlocker !== null) return unitBlocker;
  if (namesFailure !== null) return <NamesFailureAlert message={namesFailure} onRetry={retryNames} />;

  const report = assembled.report;
  return (
    <ReportScreenView<InventoryReportResult>
      title="Inventory and Council Needs"
      subtitle={`${access.gate.campaign.campaignName} — stock, allocations, custody, We Owe coverage, and what is still needed`}
      backTo={{ to: `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${unitCampaignId}?tab=reports`, label: 'Campaign' }}
      filters={<ProductFilter products={products} value={productId} onChange={setProductId} />}
      offered={['csv', 'xlsx', 'print']}
      note={<CouncilNeedBasisLine basis={leadingBasis(report, basis)} />}
      load={assembled.load}
      onRetry={screen.reload}
      onCancel={screen.cancel}
      report={report}
      versions={screen.state.versions}
      headerOf={(value) => value.header}
      envelopeOf={(value) => value}
      sectionsOf={screenSections}
    />
  );
};

function unitGateOf(unitQuery: { error?: Error; loading: boolean }, onRetry: () => void): React.ReactElement | null {
  if (unitQuery.error !== undefined) {
    return (
      <Stack spacing={1.5}>
        <ErrorAlert message={unitQuery.error.message} />
        <Button onClick={onRetry} data-testid="report-unit-retry" sx={{ minHeight: 44, alignSelf: 'flex-start' }}>
          Try again
        </Button>
      </Stack>
    );
  }
  if (unitQuery.loading) return <LoadingState />;
  return null;
}

const ProductFilter: React.FC<{
  products: readonly { productId: string; productName: string }[];
  value: string;
  onChange: (productId: string) => void;
}> = ({ products, value, onChange }) => (
  <TextField
    select
    label="Product"
    value={value}
    onChange={(event) => onChange(event.target.value)}
    sx={{ minWidth: 240 }}
  >
    <MenuItem value="">All products</MenuItem>
    {products.map((product) => (
      <MenuItem key={product.productId} value={product.productId}>
        {product.productName}
      </MenuItem>
    ))}
  </TextField>
);

function leadingBasis(
  report: InventoryReportResult | undefined,
  unitBasis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS',
): 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS' {
  return report?.councilNeedBasis ?? unitBasis;
}

const CouncilNeedBasisLine: React.FC<{ basis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS' }> = ({ basis }) => (
  <Typography variant="body2" color="text.secondary" data-testid="report-council-need-basis">
    Leading figure: {basis === 'PHYSICAL_STOCK' ? 'physical-stock need' : 'after-assignments need'}. Both are printed in
    the table.
  </Typography>
);

function screenSections(report: InventoryReportResult): readonly ReportScreenSection[] {
  return [
    { testId: 'inventory', caption: 'Inventory and Council Needs by product', table: report.table },
    { testId: 'custody', caption: 'Quantity held by each Scout', table: report.custody },
  ];
}
