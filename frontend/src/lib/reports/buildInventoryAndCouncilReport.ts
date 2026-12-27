/**
 * The inventory & council report builder (Slice 6A).
 *
 * Pure function over the unit campaign's inventory snapshot: one row per
 * product preserving EVERY integer field of its `InventoryPosition` plus the
 * `primaryCouncilNeed` the unit's council-need basis selects (the backend's
 * `compute_inventory_position` derives both readings —
 * `physicalStockCouncilNeed = max(0, demand - sellable)` and
 * `afterAssignmentsCouncilNeed = max(0, demand - unassigned)` — and this
 * builder only chooses which one the unit's basis highlights), plus one
 * custody group per scout. Quantities are integers throughout; no money
 * cells appear here because inventory positions carry none.
 */

import type {
  CouncilNeedBasis,
  CustodyItem,
  InventoryAndCouncilReport,
  InventoryPositionInput,
  InventoryProductRow,
  InventoryScoutCustodyGroup,
  ReportTable,
  ScoutCustodyInput,
  UnitCampaignDatasetInput,
  WorkbookSheet,
} from './types';

const INVENTORY_HEADERS = [
  'Product ID',
  'Product',
  'Kernel Physical',
  'Sold In Possession',
  'Sellable Kernel',
  'Assigned Open',
  'Unassigned Kernel',
  'Assignment Overage',
  'With Scout',
  'Total Unit Owned Undelivered',
  'Council On Order',
  'Unfulfilled Individual',
  'Uncovered We-Owe',
  'Actual Council Demand',
  'Physical Stock Council Need',
  'After Assignments Council Need',
  'Version',
  'Primary Council Need',
];

const CUSTODY_HEADERS = ['Scout', 'Campaign', 'Product', 'In Custody'];

/**
 * The council-need reading the unit's basis highlights: the PHYSICAL_STOCK
 * basis reads `physicalStockCouncilNeed`, AFTER_ASSIGNMENTS reads
 * `afterAssignmentsCouncilNeed`. Both readings arrive on the position; this
 * only selects.
 */
function primaryCouncilNeed(position: InventoryPositionInput, basis: CouncilNeedBasis): number {
  return basis === 'PHYSICAL_STOCK' ? position.physicalStockCouncilNeed : position.afterAssignmentsCouncilNeed;
}

/** One product row: every position field preserved, plus the primary council need. */
function buildProductRow(position: InventoryPositionInput, basis: CouncilNeedBasis): InventoryProductRow {
  return { ...position, primaryCouncilNeed: primaryCouncilNeed(position, basis) };
}

/** One product row as a CSV/XLSX row: every integer field, then the primary need. */
function inventoryTableRow(row: InventoryProductRow): (string | number)[] {
  return [
    row.productId,
    row.productName,
    row.kernelPhysicalQty,
    row.soldInPossessionQty,
    row.sellableKernelQty,
    row.assignedOpenQty,
    row.unassignedKernelQty,
    row.assignmentOverageQty,
    row.withScoutQty,
    row.totalUnitOwnedUndeliveredQty,
    row.councilOnOrderQty,
    row.unfulfilledIndividualQty,
    row.uncoveredWeOweQty,
    row.actualCouncilDemandQty,
    row.physicalStockCouncilNeed,
    row.afterAssignmentsCouncilNeed,
    row.version,
    row.primaryCouncilNeed,
  ];
}

/** One custody balance as a flat CSV/XLSX row. */
function custodyTableRow(balance: ScoutCustodyInput): (string | number)[] {
  return [balance.sellerName ?? '', balance.campaignId, balance.productName, balance.withScoutQty];
}

/**
 * Groups custody balances by `profileId` (first-seen order). Each group
 * carries the scout's display name and campaign from its first balance and
 * the sum of the stock the scout holds in custody.
 */
function groupCustody(balances: ScoutCustodyInput[]): InventoryScoutCustodyGroup[] {
  const groups = new Map<string, InventoryScoutCustodyGroup>();
  for (const balance of balances) {
    const existing = groups.get(balance.profileId);
    const item: CustodyItem = { productId: balance.productId, productName: balance.productName, withScoutQty: balance.withScoutQty };
    if (existing === undefined) {
      groups.set(balance.profileId, {
        profileId: balance.profileId,
        sellerName: balance.sellerName ?? '',
        campaignId: balance.campaignId,
        totalQty: balance.withScoutQty,
        items: [item],
      });
    } else {
      existing.items.push(item);
      existing.totalQty += balance.withScoutQty;
    }
  }
  return Array.from(groups.values());
}

/**
 * Builds the inventory & council report: the unit's primary council-need
 * basis, every product row with its primary need, per-scout custody groups,
 * and the CSV/XLSX tables.
 */
export function buildInventoryAndCouncilReport(dataset: UnitCampaignDatasetInput): InventoryAndCouncilReport {
  const primaryBasis = dataset.councilNeedBasis;
  const products = dataset.inventoryPositions.map((position) => buildProductRow(position, primaryBasis));
  const custody = groupCustody(dataset.scoutCustody);
  const inventoryTable: ReportTable = { headers: INVENTORY_HEADERS, rows: products.map(inventoryTableRow) };
  const custodyTable: ReportTable = { headers: CUSTODY_HEADERS, rows: dataset.scoutCustody.map(custodyTableRow) };
  const sheets: WorkbookSheet[] = [
    { name: 'Inventory & Council', headers: inventoryTable.headers, rows: inventoryTable.rows },
    { name: 'Scout Custody', headers: custodyTable.headers, rows: custodyTable.rows },
  ];
  return { primaryBasis, products, custody, inventoryTable, custodyTable, sheets };
}
