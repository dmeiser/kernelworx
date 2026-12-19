/** The figure this Unit asked to lead with; a Unit that never chose one leads with physical stock, as the server's default does. */
function unitBasis(unit?: GqlUnit | null): 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS' {
  return unit?.councilNeedBasis ?? 'PHYSICAL_STOCK';
}

/**
 * The administrative inventory and Council Needs report (§7.4.1, RPT-01–RPT-08).
 *
 * One screen answers "what do we have, what do we still need, and who is holding
 * what". It is a report, not the Stock panel: five connections are walked to their
 * end and validated before a figure is drawn, and the tables the screen renders are
 * the assembler's own — the same rows the CSV, the workbook, and the print come out
 * of, so a screen total and a file total are one number by construction.
 *
 * What the screen deliberately does not do:
 *
 * - **No total computed twice.** The totals are read off the assembler's `totals`;
 *   the screen only formats them.
 * - **No report over a partial walk.** A failed page, an out-of-scope row, or a
 *   record that moved mid-walk stops the report and says so; the download controls
 *   stay shut until the walk passes (see `ReportControls`).
 * - **No re-deciding the Unit's Council Needs basis.** The Unit's preference names
 *   which figure leads; both are always printed (RPT-07).
 */

import React, { useCallback, useMemo, useState } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { Button, MenuItem, TextField, Typography } from '@mui/material';
import {
  GET_INVENTORY_POSITIONS,
  GET_SCOUT_CUSTODY_BALANCES,
  GET_UNIT,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ORDER_LINES,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_WE_OWE_OBLIGATIONS,
} from '../lib/graphql';
import {
  custodyBalanceSource,
  inventoryAllocationSource,
  inventoryBalanceSource,
  obligationSource,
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
import { reportRead, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
import { useReportScreen } from '../hooks/useReportScreen';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import { ReportScreenView, type ReportScreenSection } from '../components/ReportScreenView';
import { ReportAccessGate } from '../components/ReportAccessGate';
import { ErrorAlert } from '../components/ErrorAlert';
import { getErrorMessage } from '../lib/api-utils';
import { LoadingState } from '../components/LoadingState';
import { useReportParams } from '../lib/reportScope';
import { SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlAdminOrderLineFact,
  GqlGetUnitCampaignCatalogQuery,
  GqlUnit,
  GqlUnitCampaignAdmin,
  GqlGetUnitQuery,
  GqlScoutCustodyBalance,
  GqlShowAndSellAllocation,
  GqlUnitCampaignMembership,
  GqlListUnitCampaignRosterQuery,
  GqlWeOweObligation,
  GqlInventoryPosition,
} from '../types/graphql-generated';

/** Page size the roster read asks for; the server caps at 100. */
const ROSTER_PAGE_SIZE = 100;

/**
 * The five reads a Council Needs figure is made of.
 *
 * The product filter is applied to the reads that answer for it and to the order
 * lines by the server; the walk still has to reach the end of each connection, and
 * the report's filters line prints whatever was in force.
 */
function inventoryReads(unitCampaignId: string, productId: string): ReportRead[] {
  const product = productId === '' ? undefined : productId;
  const byProduct = { unitCampaignId, productId: product };
  return [
    reportRead<GqlInventoryPosition>({
      label: 'Stock balances',
      query: GET_INVENTORY_POSITIONS,
      field: 'inventoryPositions',
      variables: { unitCampaignId, productIds: product === undefined ? undefined : [product] },
      identity: (row) => `balance:${row.unitCampaignId}:${row.productId}`,
      versions: inventoryBalanceSource,
    }),
    reportRead<GqlScoutCustodyBalance>({
      label: 'Scout custody',
      query: GET_SCOUT_CUSTODY_BALANCES,
      field: 'scoutCustodyBalances',
      variables: byProduct,
      identity: (row) => `custody:${row.unitCampaignId}:${row.productId}:${row.profileId}`,
      versions: custodyBalanceSource,
    }),
    reportRead<GqlShowAndSellAllocation>({
      label: 'Event allocations',
      query: LIST_EVENT_INVENTORY_ALLOCATIONS,
      field: 'eventInventoryAllocations',
      variables: byProduct,
      identity: (row) => `allocation:${row.unitCampaignId}:${row.productId}:${row.showAndSellId}`,
      versions: inventoryAllocationSource,
    }),
    reportRead<GqlWeOweObligation>({
      label: 'We Owe obligations',
      query: LIST_WE_OWE_OBLIGATIONS,
      field: 'weOweObligations',
      variables: byProduct,
      identity: (row) => `obligation:${row.weOweId}`,
      versions: obligationSource,
    }),
    reportRead<GqlAdminOrderLineFact>({
      label: 'Order lines',
      query: LIST_UNIT_CAMPAIGN_ORDER_LINES,
      field: 'unitCampaignOrderLines',
      variables: byProduct,
      // A pre-Wave-3 line carries no lineItemId; its walk position keeps two lines for the same product distinct.
      identity: (row, position) => (row.lineItemId ? `${row.orderId}:${row.lineItemId}` : `${row.orderId}:${row.productId}:${position}`),
    }),
  ];
}

/**
 * The Unit Campaign an Order line names.
 *
 * The schema keeps the field nullable because rows written before the sale-origin
 * capture (API-FIX-05) carry no origin — but `unitCampaignOrderLines` filters the Orders
 * it flattens by that origin, so a line naming none is never in the answer. A row
 * arriving without one is a resolver or schema regression, and inventing an origin for
 * it would count a sale whose tenant cannot be named. The walk's scope guard refuses the
 * row (`unitCampaignId=missing`); this is the same refusal where the type asks for a
 * value.
 */
function lineOrigin(row: GqlAdminOrderLineFact): string {
  if (row.unitCampaignId == null) throw new Error(`An Order line (${row.orderId}) names no Unit Campaign, so this report cannot attribute it.`);
  return row.unitCampaignId;
}

/** The five fact lists the assembler takes, in the order the reads were asked for. */
function inventoryInput(
  walk: ReportWalkResult,
  unitCampaignId: string,
  names: {
    productNames: Readonly<Record<string, string>>;
    scoutNames: Readonly<Record<string, string>>;
    basis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS';
  },
) {
  const [balances, custody, allocations, obligations, orderLines] = walk.reads.map((read) => read.rows);
  return {
    unitCampaignId,
    balances: (balances as readonly GqlInventoryPosition[]).map((row): InventoryBalanceFact => ({
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      kernelPhysicalQty: row.kernelPhysicalQty,
      councilOnOrderQty: row.councilOnOrderQty,
    })),
    custody: (custody as readonly GqlScoutCustodyBalance[]).map((row): CustodyFact => ({
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      profileId: row.profileId,
      withScoutQty: row.withScoutQty,
    })),
    allocations: (allocations as readonly GqlShowAndSellAllocation[]).map((row): EventAllocationFact => ({
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      showAndSellId: row.showAndSellId,
      status: row.status,
      allocatedQty: row.allocatedQty,
      soldQty: row.soldQty,
      releasedQty: row.releasedQty,
      remainingQty: row.remainingQty,
    })),
    obligations: (obligations as readonly GqlWeOweObligation[]).map((row): WeOweQuantityFact => ({
      unitCampaignId: row.unitCampaignId,
      productId: row.productId,
      status: row.status,
      originalQty: row.originalQty,
      fulfilledQty: row.fulfilledQty,
      cancelledQty: row.cancelledQty,
      reservedQty: row.reservedQty,
      remainingQty: row.remainingQty,
    })),
    orderLines: (orderLines as readonly GqlAdminOrderLineFact[]).map((row): OrderLineDemandFact => ({
      unitCampaignId: lineOrigin(row),
      productId: row.productId,
      quantity: row.quantity,
      fulfilledQuantity: row.fulfilledQuantity,
    })),
    primaryBasis: names.basis,
    productNames: names.productNames,
    scoutNames: names.scoutNames,
  };
}

/**
 * The display names the report prints, read from the campaign's catalog and roster.
 *
 * `no-cache` on both: the products and the roster rows a report prints by name are part of
 * its scenario, and leaving them in the shared store after the screen closes is what the
 * cleanup gate refuses (§7.5.6).
 */
function useCampaignNames(unitCampaignId: string, basis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS') {
  const catalogQuery = useQuery<GqlGetUnitCampaignCatalogQuery>(GET_UNIT_CAMPAIGN_CATALOG, {
    variables: { unitCampaignId },
    fetchPolicy: 'no-cache',
  });
  const rosterQuery = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, {
    variables: { unitCampaignId, status: undefined, page: { limit: ROSTER_PAGE_SIZE } },
    fetchPolicy: 'no-cache',
  });
  const roster = useCompleteConnection<GqlUnitCampaignMembership>(rosterQuery.data?.unitCampaignRoster, {
    query: LIST_UNIT_CAMPAIGN_ROSTER,
    field: 'unitCampaignRoster',
    limit: ROSTER_PAGE_SIZE,
    variables: { unitCampaignId, status: undefined },
    fetchPolicy: 'no-cache',
  });
  const products = useMemo(() => catalogQuery.data?.unitCampaignCatalog?.products ?? [], [catalogQuery.data]);
  // The names are part of the report, not decoration beside it: the assembler puts
  // them in the rows the CSV and the print are made of, so the walk waits for them.
  // Waiting is not the same as giving up quietly, though. A catalog that failed, a
  // first roster page that failed, or a roster the loader could not finish would all
  // produce a report that prints fewer names and no filter options and reads like a
  // smaller campaign, so the failure is reported instead of walked over.
  const blockers = [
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
      basis,
    }),
    [basis, products, roster.items],
  );
  return {
    names,
    products,
    ready,
    namesFailure,
    retry: () => {
      // Both halves: the first page (whose failure this reports) and the drain this hook
      // owns. `refetch()` rejects when the retry fails again — the query's own error
      // state already renders the failure, so the rejection has nowhere useful to go.
      void catalogQuery.refetch().catch(() => undefined);
      void rosterQuery.refetch().catch(() => undefined);
      roster.retry();
    },
  };
}

/** Why the display names are unavailable, or nothing when they are. */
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

/** A Scout's name on the report, falling back to the Profile id when the roster names none. */
function scoutLabel(row: GqlUnitCampaignMembership): string {
  const name = row.scoutName?.trim() ?? '';
  return name === '' ? row.profileId : name;
}

export const InventoryReportPage: React.FC = () => {
  const { unitId, unitCampaignId } = useReportParams();
  return (
    <ReportAccessGate unitCampaignId={unitCampaignId} unitId={unitId}>
      {(campaign) => <UnitBasisGate unitId={unitId} unitCampaignId={unitCampaignId} campaign={campaign} />}
    </ReportAccessGate>
  );
};

/**
 * The Unit's Council Needs basis, settled before the report is walked.
 *
 * Which of the two needs figures leads is a fact the assembled report carries (RPT-07),
 * so it cannot be discovered after the walk: a report built on the wrong basis would
 * print the wrong lead figure in the CSV, the workbook, and the sheet alike.
 */
const UnitBasisGate: React.FC<{
  unitId: string;
  unitCampaignId: string;
  campaign: GqlUnitCampaignAdmin;
}> = ({ unitId, unitCampaignId, campaign }) => {
  const unitQuery = useQuery<GqlGetUnitQuery>(GET_UNIT, { variables: { unitId }, fetchPolicy: 'no-cache' });
  if (unitQuery.error !== undefined) return <ErrorAlert message={unitQuery.error.message} />;
  if (unitQuery.loading) return <LoadingState />;
  return (
    <InventoryReportBody
      unitId={unitId}
      unitCampaignId={unitCampaignId}
      campaign={campaign}
      basis={unitBasis(unitQuery.data?.unit)}
    />
  );
};

/** The report itself, once the campaign behind it is known to be the caller's. */
const InventoryReportBody: React.FC<{
  unitId: string;
  unitCampaignId: string;
  campaign: GqlUnitCampaignAdmin;
  basis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS';
}> = ({ unitId, unitCampaignId, campaign, basis }) => {
  const client = useApolloClient();
  const [productId, setProductId] = useState('');
  const { names, products, ready, namesFailure, retry } = useCampaignNames(unitCampaignId, basis);

  const reads = useMemo(() => inventoryReads(unitCampaignId, productId), [unitCampaignId, productId]);
  const assemble = useCallback(
    (walk: ReportWalkResult, generatedAt: string): InventoryReportResult =>
      assembleInventoryReport(inventoryInput(walk, unitCampaignId, names), {
        filters: productId === '' ? [] : [`product ${productId}`],
        generatedAt,
        sourceVersions: walk.versions,
      }),
    [names, productId, unitCampaignId],
  );

  const screen = useReportScreen<InventoryReportResult>({
    client,
    scope: { unitCampaignId },
    reads,
    walkKey: `${unitCampaignId}|${productId}`,
    enabled: ready,
    assemble,
  });

  const report = screen.state.report;
  if (namesFailure !== null) {
    return (
      <>
        <ErrorAlert
          message={`The report cannot be assembled yet. ${namesFailure}`}
          data-testid="report-names-failure"
        />
        <Button onClick={retry} data-testid="report-names-retry" sx={{ minHeight: 44 }}>
          Try again
        </Button>
      </>
    );
  }
  return (
    <ReportScreenView<InventoryReportResult>
      title="Inventory and Council Needs"
      subtitle={`${campaign.campaignName} — stock, allocations, custody, We Owe coverage, and what is still needed`}
      backTo={{ to: `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${unitCampaignId}`, label: 'Campaign' }}
      filters={<ProductFilter products={products} value={productId} onChange={setProductId} />}
      offered={['csv', 'xlsx', 'print']}
      note={<CouncilNeedBasisLine basis={leadingBasis(report, basis)} />}
      load={screen.state}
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

/** The product filter, offered from the campaign's own catalog. */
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

/** Which figure leads: the assembled report names it, and until one exists the Unit's own preference speaks. */
function leadingBasis(
  report: InventoryReportResult | undefined,
  unitBasis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS',
): 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS' {
  return report?.councilNeedBasis ?? unitBasis;
}

/** Which Council Needs figure this Unit asked to lead with; both are always in the table (RPT-07). */
const CouncilNeedBasisLine: React.FC<{ basis: 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS' }> = ({ basis }) => (
  <Typography variant="body2" color="text.secondary" data-testid="report-council-need-basis">
    Leading figure: {basis === 'PHYSICAL_STOCK' ? 'physical-stock need' : 'after-assignments need'}. Both are printed in
    the table.
  </Typography>
);

/** The tables the report has: the product rows first, then who is holding what. */
function screenSections(report: InventoryReportResult): readonly ReportScreenSection[] {
  return [
    { testId: 'inventory', caption: 'Inventory and Council Needs by product', table: report.table },
    { testId: 'custody', caption: 'Quantity held by each Scout', table: report.custody },
  ];
}
