import { formatCents, formatPhone } from './reportExport';
import type {
  ReportBalance,
  ReportCashSummary,
  ReportCell,
  ReportCreditSummary,
  ReportEvent,
  ReportFinalization,
  ReportFinalizationCredit,
  ReportMember,
  ReportOrder,
  ReportOrderLineItem,
  ReportProduct,
  ReportReturnLine,
  ReportSale,
  ReportSignup,
  ReportSaleLine,
  ReportSummaryMetric,
  ReportTableModel,
  ReportWeOwe,
  ScoutCampaignDataset,
  ShowAndSellDataset,
  UnitCampaignDataset,
  UnitCampaignOrderLine,
} from '../types/reports';

const ALIGN_LEFT = 'left' as const;
const ALIGN_CENTER = 'center' as const;
const ALIGN_RIGHT = 'right' as const;

function n(value: number | undefined): number {
  return value ?? 0;
}

function txt(value: string | undefined | null, fallback: string): string {
  return value ? value : fallback;
}

function arrOf<T>(items: T[] | undefined): T[] {
  return items ?? [];
}

function sum(values: number[]): number {
  return values.reduce((acc, value) => acc + value, 0);
}

function firstNum(primary: number | undefined, fallback: number | undefined): number {
  return n(primary !== undefined ? primary : fallback);
}

function addToMap(map: Map<string, number>, key: string, value: number): void {
  map.set(key, (map.get(key) ?? 0) + value);
}

function mapValue(map: Map<string, number>, key: string): number {
  return map.get(key) ?? 0;
}

function isActiveSale(sale: ReportSale): boolean {
  return sale.status !== 'VOIDED';
}

function orderTotalCents(order: ReportOrder): number {
  if (typeof order.totalAmountCents === 'number') return order.totalAmountCents;
  return Math.round((order.totalAmount ?? 0) * 100);
}

function lineItemCents(item: ReportOrderLineItem): number {
  if (typeof item.subtotalCents === 'number') return item.subtotalCents;
  return n(item.pricePerUnitCents) * item.quantity;
}

function formatReportAddress(order: ReportOrder): string {
  const address = order.customerAddress;
  if (!address) return '';
  const cityStateZip = [address.city, address.state, address.zipCode].filter(Boolean).join(' ');
  return [address.street, cityStateZip].filter(Boolean).join(', ');
}

function productQtyInOrder(order: ReportOrder, product: string): number {
  return sum(order.lineItems.filter((item) => item.productName === product).map((item) => item.quantity));
}

export function buildIndividualCampaignOrderReport(orders: ReportOrder[], campaignId: string): ReportTableModel {
  const allProducts = Array.from(
    new Set(orders.flatMap((order) => order.lineItems.map((item) => item.productName))),
  ).sort();
  const headers = ['Name', 'Phone', 'Address', ...allProducts, 'Total'];
  const rows = orders.map((order) => [
    order.customerName,
    formatPhone(txt(order.customerPhone, '')),
    formatReportAddress(order),
    ...allProducts.map((product) => {
      const qty = productQtyInOrder(order, product);
      return qty > 0 ? qty : '';
    }),
    formatCents(orderTotalCents(order)),
  ]);
  return {
    id: 'campaign-orders',
    title: 'All Orders',
    fileName: `campaign-${campaignId}`,
    headers,
    rows,
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ...allProducts.map(() => ALIGN_CENTER), ALIGN_RIGHT],
    sheetName: 'Orders',
  };
}

function memberNameMap(members: ReportMember[]): Map<string, string> {
  return new Map(members.map((member) => [member.profileId, member.sellerName]));
}

function creditSellerLabel(credit: ReportFinalizationCredit, names: Map<string, string>): string {
  return txt(credit.sellerName, txt(names.get(credit.profileId), credit.profileId));
}

function productNameMap(products: ReportProduct[]): Map<string, string> {
  return new Map(products.map((product) => [product.productId, product.productName]));
}

function returnVariance(line: ReportReturnLine): number {
  if (typeof line.varianceQty === 'number') return line.varianceQty;
  return line.actualReturnQty - Math.max(0, line.allocatedQty - line.immediateSoldQty);
}

function buildCreditsTable(
  credits: ReportFinalizationCredit[],
  members: ReportMember[],
  fileName: string,
  title = 'Scout Credits',
): ReportTableModel {
  const names = memberNameMap(members);
  const rows = credits.map((credit) => [
    creditSellerLabel(credit, names),
    credit.actualMinutes,
    formatCents(credit.amountCents),
  ]);
  return {
    id: 'ss-credits',
    title,
    fileName: `${fileName}-credits`,
    headers: ['Scout', 'Actual Minutes', 'Credit'],
    rows,
    footer: [
      'Total',
      sum(credits.map((credit) => credit.actualMinutes)),
      formatCents(sum(credits.map((credit) => credit.amountCents))),
    ],
    align: [ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Scout Credits',
  };
}

function buildReturnLinesTable(lines: ReportReturnLine[], fileName: string): ReportTableModel {
  const rows = lines.map((line) => [
    txt(line.productName, line.productId),
    line.allocatedQty,
    line.immediateSoldQty,
    line.actualReturnQty,
    returnVariance(line),
  ]);
  return {
    id: 'ss-returns',
    title: 'Return Lines',
    fileName: `${fileName}-returns`,
    headers: ['Product', 'Allocated Qty', 'Immediate Sold Qty', 'Actual Return Qty', 'Variance'],
    rows,
    footer: [
      'Total',
      sum(lines.map((line) => line.allocatedQty)),
      sum(lines.map((line) => line.immediateSoldQty)),
      sum(lines.map((line) => line.actualReturnQty)),
      sum(lines.map((line) => returnVariance(line))),
    ],
    align: [ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Return Lines',
  };
}

function paymentLabel(sale: ReportSale): string {
  const base = txt(sale.paymentMethodSnapshot?.displayName, txt(sale.paymentMethod, 'Cash'));
  const details = sale.paymentMethodSnapshot?.otherDetails;
  return details ? `${base} (${details})` : base;
}

function saleItemSummary(item: ReportSaleLine): string {
  const name = txt(item.productNameSnapshot, txt(item.productName, item.productId));
  const immediateQty = n(item.immediateQty);
  const weOweQty = n(item.weOweQty);
  if (immediateQty > 0 && weOweQty > 0) return `${immediateQty}x + ${weOweQty} We Owe ${name}`;
  if (weOweQty > 0) return `${weOweQty}x (We Owe) ${name}`;
  return `${immediateQty}x ${name}`;
}

function saleItemsSummary(items: ReportSaleLine[]): string {
  return items.map(saleItemSummary).join(', ');
}

function buildActiveSalesTable(sales: ReportSale[], fileName: string): ReportTableModel {
  const rows = sales.map((sale) => [
    sale.saleAt,
    txt(sale.buyerName, '-'),
    paymentLabel(sale),
    saleItemsSummary(sale.lineItems),
    formatCents(sale.totalCents),
  ]);
  return {
    id: 'ss-sales',
    title: 'Active Sales',
    fileName: `${fileName}-sales`,
    headers: ['Sale Time', 'Buyer', 'Payment Method', 'Items', 'Total'],
    rows,
    footer: ['Total', '', '', `${sales.length}`, formatCents(sum(sales.map((sale) => sale.totalCents)))],
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT],
    sheetName: 'Active Sales',
  };
}

function cashFields(source: ReportCashSummary | undefined, poolCents: number): ReportCashSummary {
  if (!source) {
    return {
      calculatedExpectedCashCents: poolCents,
      manualAdjustmentCents: 0,
      adjustedExpectedCashCents: poolCents,
      actualCashCents: 0,
      discrepancyCents: -poolCents,
    };
  }
  return source;
}

function snapshotCredits(fin: ReportFinalization): ReportFinalizationCredit[] {
  return arrOf(fin.credits);
}

function mergeActiveSignupCredit(map: Map<string, ReportFinalizationCredit>, signup: ReportSignup): void {
  const profileId = txt(signup.profileId, '');
  const prev = map.get(profileId);
  if (!prev) {
    map.set(profileId, {
      profileId,
      sellerName: signup.sellerName,
      actualMinutes: n(signup.actualMinutes),
      amountCents: 0,
    });
    return;
  }
  prev.actualMinutes += n(signup.actualMinutes);
}

function liveCredits(dataset: ShowAndSellDataset): ReportFinalizationCredit[] {
  const byProfile = new Map<string, ReportFinalizationCredit>();
  for (const signup of arrOf(dataset.signups)) {
    if (signup.status !== 'ACTIVE') continue;
    mergeActiveSignupCredit(byProfile, signup);
  }
  return Array.from(byProfile.values());
}

function isCashSale(sale: ReportSale): boolean {
  const methodCode = sale.paymentMethodSnapshot?.methodCode;
  if (methodCode !== undefined) return methodCode === 'builtin:cash';
  return sale.paymentMethodSnapshot?.displayName === 'Cash' || sale.paymentMethod === 'Cash';
}

function expectedLiveCashCents(activeSales: ReportSale[]): number {
  return sum(activeSales.filter(isCashSale).map((sale) => sale.totalCents));
}

function sumImmediateSoldByProduct(sales: ReportSale[]): Map<string, number> {
  const totals = new Map<string, number>();
  for (const sale of sales) {
    for (const line of sale.lineItems) {
      addToMap(totals, line.productId, n(line.immediateQty));
    }
  }
  return totals;
}

function collectEventAllocatedQty(dataset: ShowAndSellDataset): Map<string, number> {
  const totals = new Map<string, number>();
  for (const alloc of arrOf(dataset.allocations)) {
    if (alloc.showAndSellId !== dataset.event.showAndSellId) continue;
    addToMap(totals, alloc.productId, alloc.allocatedQty);
  }
  return totals;
}

function mapNumber(map: Map<string, number>, key: string, fallback: number): number {
  return map.get(key) ?? fallback;
}

function liveReturnLines(
  dataset: ShowAndSellDataset,
  activeSales: ReportSale[],
  suspendedFin: ReportFinalization | undefined,
): ReportReturnLine[] {
  const allocatedByProduct = collectEventAllocatedQty(dataset);
  const priorLines = arrOf(suspendedFin?.returnLines);
  const priorAllocated = new Map(priorLines.map((line) => [line.productId, line.allocatedQty]));
  const priorActual = new Map(priorLines.map((line) => [line.productId, line.actualReturnQty]));
  const soldByProduct = sumImmediateSoldByProduct(activeSales);
  const productNames = productNameMap(arrOf(dataset.products));
  const priorNames = new Map(
    priorLines.filter((line) => line.productName).map((line) => [line.productId, line.productName as string]),
  );
  const productIds = Array.from(
    new Set([...allocatedByProduct.keys(), ...priorLines.map((line) => line.productId), ...soldByProduct.keys()]),
  );
  return productIds.map((productId) => {
    const allocatedQty = mapNumber(allocatedByProduct, productId, mapNumber(priorAllocated, productId, 0));
    const immediateSoldQty = mapNumber(soldByProduct, productId, 0);
    const fallbackActual = Math.max(0, allocatedQty - immediateSoldQty);
    const fallbackName = txt(productNames.get(productId), productId);
    return {
      productId,
      productName: txt(priorNames.get(productId), fallbackName),
      allocatedQty,
      immediateSoldQty,
      actualReturnQty: mapNumber(priorActual, productId, fallbackActual),
    };
  });
}

function buildShowAndSellSummary(
  dataset: ShowAndSellDataset,
  statusVersion: string,
  poolCents: number,
  cash: ReportCashSummary,
): ReportSummaryMetric[] {
  return [
    { label: 'Event Status / Version', value: statusVersion, detail: dataset.event.locationName },
    { label: 'Whole Pool', value: formatCents(poolCents), emphasis: true },
    { label: 'Calculated Expected Cash', value: formatCents(cash.calculatedExpectedCashCents) },
    { label: 'Manual Adjustment', value: formatCents(cash.manualAdjustmentCents) },
    { label: 'Adjusted Expected Cash', value: formatCents(cash.adjustedExpectedCashCents), emphasis: true },
    { label: 'Actual Cash', value: formatCents(cash.actualCashCents), emphasis: true },
    { label: 'Discrepancy', value: formatCents(cash.discrepancyCents), emphasis: true },
  ];
}

function buildSnapshotShowAndSell(
  dataset: ShowAndSellDataset,
  snap: ReportFinalization,
): { summary: ReportSummaryMetric[]; tables: ReportTableModel[] } {
  const pool = snap.wholePoolCents;
  const fileName = `show-and-sell-${dataset.event.showAndSellId}`;
  return {
    summary: buildShowAndSellSummary(
      dataset,
      `${snap.status} / v${snap.versionNumber}`,
      pool,
      cashFields(snap.cash, pool),
    ),
    tables: [
      buildCreditsTable(snapshotCredits(snap), dataset.members, fileName),
      buildReturnLinesTable(arrOf(snap.returnLines), fileName),
      buildActiveSalesTable(arrOf(snap.saleSnapshots), fileName),
    ],
  };
}

function usesApprovedFinalization(dataset: ShowAndSellDataset, fin: ReportFinalization | undefined): boolean {
  return dataset.event.status === 'FINALIZED' && fin?.status === 'APPROVED';
}

function buildLiveShowAndSell(dataset: ShowAndSellDataset): {
  summary: ReportSummaryMetric[];
  tables: ReportTableModel[];
} {
  const activeSales = arrOf(dataset.sales).filter(isActiveSale);
  const fileName = `show-and-sell-${dataset.event.showAndSellId}`;
  const fin = arrOf(dataset.finalizations)[0];
  if (usesApprovedFinalization(dataset, fin) && fin) {
    return {
      summary: buildShowAndSellSummary(
        dataset,
        `${dataset.event.status} / v${n(dataset.event.version)}`,
        fin.wholePoolCents,
        cashFields(fin.cash, fin.wholePoolCents),
      ),
      tables: [
        buildCreditsTable(arrOf(fin.credits), dataset.members, fileName),
        buildReturnLinesTable(arrOf(fin.returnLines), fileName),
        buildActiveSalesTable(activeSales, fileName),
      ],
    };
  }

  const pool = sum(activeSales.map((sale) => sale.totalCents));
  const cash = cashFields(undefined, expectedLiveCashCents(activeSales));
  const returns = liveReturnLines(dataset, activeSales, fin?.status === 'SUSPENDED' ? fin : undefined);
  return {
    summary: buildShowAndSellSummary(dataset, `${dataset.event.status} / v${n(dataset.event.version)}`, pool, cash),
    tables: [
      buildCreditsTable(liveCredits(dataset), dataset.members, fileName),
      buildReturnLinesTable(returns, fileName),
      buildActiveSalesTable(activeSales, fileName),
    ],
  };
}

export function buildShowAndSellReport(dataset: ShowAndSellDataset): {
  summary: ReportSummaryMetric[];
  tables: ReportTableModel[];
} {
  if (dataset.mode === 'snapshot' && dataset.selectedFinalization) {
    return buildSnapshotShowAndSell(dataset, dataset.selectedFinalization);
  }
  return buildLiveShowAndSell(dataset);
}

type SellerTotals = { qty: number; cents: number; orders: number };

const EMPTY_SELLER_TOTALS: SellerTotals = { qty: 0, cents: 0, orders: 0 };

function doorTotalsFor(map: Map<string, SellerTotals>, profileId: string): SellerTotals {
  return map.get(profileId) ?? EMPTY_SELLER_TOTALS;
}

function orderTotalForSeller(order: UnitCampaignOrderLine): number {
  if (typeof order.totalAmountCents === 'number') return order.totalAmountCents;
  return sum(order.lineItems.map(lineItemCents));
}

function collectDoorTotals(orderLines: UnitCampaignOrderLine[]): Map<string, SellerTotals> {
  const map = new Map<string, SellerTotals>();
  for (const order of orderLines) {
    const prev = doorTotalsFor(map, order.profileId);
    map.set(order.profileId, {
      qty: prev.qty + sum(order.lineItems.map((item) => item.quantity)),
      cents: prev.cents + orderTotalForSeller(order),
      orders: prev.orders + 1,
    });
  }
  return map;
}

function collectCustodyTotals(custody: UnitCampaignDataset['custody']): Map<string, number> {
  const map = new Map<string, number>();
  for (const row of custody) addToMap(map, row.profileId, row.withScoutQty);
  return map;
}

function collectCreditTotals(summaries: UnitCampaignDataset['creditSummaries']): Map<string, number> {
  const map = new Map<string, number>();
  for (const summary of summaries) {
    if (summary.profileId) addToMap(map, summary.profileId, summary.approvedAmountCents);
  }
  return map;
}

function sellerRoster(
  members: ReportMember[],
  doorTotals: Map<string, SellerTotals>,
  custodyTotals: Map<string, number>,
  creditTotals: Map<string, number>,
  ordersByProfile: Map<string, string>,
): ReportMember[] {
  const seen = new Set(members.map((member) => member.profileId));
  const extra: ReportMember[] = [];
  const allIds = new Set([...doorTotals.keys(), ...custodyTotals.keys(), ...creditTotals.keys()]);
  for (const profileId of allIds) {
    if (seen.has(profileId)) continue;
    seen.add(profileId);
    extra.push({ profileId, sellerName: txt(ordersByProfile.get(profileId), profileId), status: 'ACTIVE' });
  }
  const rank = (member: ReportMember): number => (member.status === 'ACTIVE' ? 0 : 1);
  return [...members, ...extra].sort((a, b) => rank(a) - rank(b) || a.sellerName.localeCompare(b.sellerName));
}

export function buildSellerReport(
  ucDataset: UnitCampaignDataset,
  orderLines: UnitCampaignOrderLine[],
): ReportTableModel {
  const doorTotals = collectDoorTotals(orderLines);
  const custodyTotals = collectCustodyTotals(ucDataset.custody);
  const creditTotals = collectCreditTotals(ucDataset.creditSummaries);
  const namesFromOrders = new Map(orderLines.map((order) => [order.profileId, order.sellerName]));
  const roster = sellerRoster(ucDataset.members, doorTotals, custodyTotals, creditTotals, namesFromOrders);

  const rows = roster.map((member) => {
    const door = doorTotalsFor(doorTotals, member.profileId);
    const custodyQty = mapValue(custodyTotals, member.profileId);
    const creditCents = mapValue(creditTotals, member.profileId);
    return [
      member.sellerName,
      member.status,
      door.qty,
      formatCents(door.cents),
      custodyQty,
      formatCents(creditCents),
      formatCents(door.cents + creditCents),
    ];
  });

  const doorQtySum = sum(roster.map((m) => doorTotalsFor(doorTotals, m.profileId).qty));
  const doorCentsSum = sum(roster.map((m) => doorTotalsFor(doorTotals, m.profileId).cents));
  const custodySum = sum(roster.map((m) => mapValue(custodyTotals, m.profileId)));
  const creditSum = sum(roster.map((m) => mapValue(creditTotals, m.profileId)));

  return {
    id: 'seller-report',
    title: 'Sellers',
    fileName: 'sellers-report',
    headers: [
      'Seller',
      'Status',
      'Door-to-Door Qty',
      'Door-to-Door Sales',
      'With Scouts',
      'Approved Show & Sell Credits',
      'Grand Total',
    ],
    rows,
    footer: [
      'Total (Door-to-Door + Approved Show & Sell Credits)',
      '',
      doorQtySum,
      formatCents(doorCentsSum),
      custodySum,
      formatCents(creditSum),
      formatCents(doorCentsSum + creditSum),
    ],
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Sellers',
  };
}

const EMPTY_WE_OWE_SUM = { rem: 0, res: 0 };
const EMPTY_BALANCE: ReportBalance = { productId: '' };
const EMPTY_PRODUCT: ReportProduct = { productId: '', productName: '' };

function openWeOweFor(map: Map<string, { rem: number; res: number }>, key: string): { rem: number; res: number } {
  return map.get(key) ?? EMPTY_WE_OWE_SUM;
}

function balanceFor(map: Map<string, ReportBalance>, key: string): ReportBalance {
  return map.get(key) ?? EMPTY_BALANCE;
}

function productFor(map: Map<string, ReportProduct>, key: string): ReportProduct {
  return map.get(key) ?? EMPTY_PRODUCT;
}

type InventoryInputMaps = {
  balances: Map<string, ReportBalance>;
  assignedOpen: Map<string, number>;
  withScout: Map<string, number>;
  unfulfilledOrders: Map<string, number>;
  openWeOwe: Map<string, { rem: number; res: number }>;
};

function buildAssignedOpenMap(allocations: UnitCampaignDataset['allocations']): Map<string, number> {
  const map = new Map<string, number>();
  for (const alloc of allocations) {
    if (alloc.status === 'OPEN') addToMap(map, alloc.productId, alloc.remainingQty);
  }
  return map;
}

function buildCustodyQtyMap(custody: UnitCampaignDataset['custody']): Map<string, number> {
  const map = new Map<string, number>();
  for (const row of custody) addToMap(map, row.productId, row.withScoutQty);
  return map;
}

function collectOrderUnfulfilled(order: UnitCampaignOrderLine, map: Map<string, number>): void {
  for (const line of order.lineItems) {
    const unfulfilled = Math.max(0, line.quantity - n(line.fulfilledQuantity));
    if (unfulfilled > 0 && line.productId) addToMap(map, line.productId, unfulfilled);
  }
}

function buildUnfulfilledOrderMap(orderLines: UnitCampaignOrderLine[]): Map<string, number> {
  const map = new Map<string, number>();
  for (const order of orderLines) collectOrderUnfulfilled(order, map);
  return map;
}

function buildOpenWeOweMap(weOwe: UnitCampaignDataset['weOwe']): Map<string, { rem: number; res: number }> {
  const map = new Map<string, { rem: number; res: number }>();
  for (const owe of weOwe) {
    if (owe.status !== 'OPEN') continue;
    const prev = openWeOweFor(map, owe.productId);
    map.set(owe.productId, { rem: prev.rem + owe.remainingQty, res: prev.res + owe.reservedQty });
  }
  return map;
}

function buildInventoryMaps(dataset: UnitCampaignDataset, orderLines: UnitCampaignOrderLine[]): InventoryInputMaps {
  return {
    balances: new Map(dataset.balances.map((bal) => [bal.productId, bal])),
    assignedOpen: buildAssignedOpenMap(dataset.allocations),
    withScout: buildCustodyQtyMap(dataset.custody),
    unfulfilledOrders: buildUnfulfilledOrderMap(orderLines),
    openWeOwe: buildOpenWeOweMap(dataset.weOwe),
  };
}

function buildInventoryRow(
  productId: string,
  name: string,
  productsById: Map<string, ReportProduct>,
  maps: InventoryInputMaps,
): ReportCell[] {
  const bal = balanceFor(maps.balances, productId);
  const prod = productFor(productsById, productId);
  const kernelPhysical = firstNum(bal.kernelPhysicalQty, prod.kernelPhysicalQty);
  const soldInPossession = firstNum(bal.soldInPossessionQty, prod.soldInPossessionQty);
  const councilOnOrder = firstNum(bal.councilOnOrderQty, prod.councilOnOrderQty);
  const sellableKernel = kernelPhysical - soldInPossession;
  const assignedOpen = mapValue(maps.assignedOpen, productId);
  const unassignedKernel = Math.max(0, sellableKernel - assignedOpen);
  const assignmentOverage = Math.max(0, assignedOpen - sellableKernel);
  const withScout = mapValue(maps.withScout, productId);
  const totalUndelivered = kernelPhysical + withScout;
  const unfulfilled = mapValue(maps.unfulfilledOrders, productId);
  const openWeOwe = openWeOweFor(maps.openWeOwe, productId);
  const actualDemand = unfulfilled + Math.max(0, openWeOwe.rem - openWeOwe.res);
  const physicalNeed = Math.max(0, actualDemand - sellableKernel);
  const afterNeed = Math.max(0, actualDemand - unassignedKernel);
  return [
    name,
    kernelPhysical,
    soldInPossession,
    sellableKernel,
    assignedOpen,
    unassignedKernel,
    assignmentOverage,
    withScout,
    totalUndelivered,
    unfulfilled,
    actualDemand,
    physicalNeed,
    afterNeed,
    councilOnOrder,
  ];
}

export function buildInventoryAndCouncilReport(
  ucDataset: UnitCampaignDataset,
  orderLines: UnitCampaignOrderLine[],
): ReportTableModel {
  const maps = buildInventoryMaps(ucDataset, orderLines);
  const productsById = new Map(ucDataset.products.map((product) => [product.productId, product]));
  const extraIds = [
    ...maps.balances.keys(),
    ...maps.withScout.keys(),
    ...maps.assignedOpen.keys(),
    ...maps.openWeOwe.keys(),
    ...maps.unfulfilledOrders.keys(),
  ].sort();
  const baseIds = ucDataset.products.map((product) => product.productId);
  const orderedIds = Array.from(new Set([...baseIds, ...extraIds]));
  const names = productNameMap(ucDataset.products);
  const built = orderedIds.map((pid) => buildInventoryRow(pid, txt(names.get(pid), pid), productsById, maps));
  const basisLabel =
    ucDataset.unit.councilNeedBasis === 'AFTER_ASSIGNMENTS'
      ? 'Council Need (After Assignments)'
      : 'Council Need (Physical Stock)';
  const colCount = 14;
  return {
    id: 'inventory-council',
    title: `Inventory & Council Needs (Primary emphasis: ${basisLabel})`,
    fileName: 'inventory-and-council-needs',
    headers: [
      'Product',
      'Kernel Physical',
      'Sold In Possession',
      'Sellable Kernel',
      'Assigned Open',
      'Unassigned Kernel',
      'Assignment Overage',
      'With Scouts',
      'Unit Owned Undelivered',
      'Unfulfilled Orders',
      'Actual Council Demand',
      'Council Need (Physical Stock)',
      'Council Need (After Assignments)',
      'Council On Order',
    ],
    rows: built,
    footer: [
      'Total',
      ...Array.from({ length: colCount - 1 }, (_, idx) => sum(built.map((row) => Number(row[idx + 1])))),
    ],
    align: [ALIGN_LEFT, ...Array.from({ length: colCount - 1 }, () => ALIGN_RIGHT)],
    sheetName: 'Inventory & Council',
  };
}

function weOweTotalCents(owe: ReportWeOwe): number {
  if (typeof owe.totalValueCents === 'number') return owe.totalValueCents;
  return Math.max(0, owe.originalQty - owe.cancelledQty) * n(owe.unitPriceCentsSnapshot);
}

function uncoveredWeOweQty(owe: ReportWeOwe): number {
  if (typeof owe.uncoveredQty === 'number') return owe.uncoveredQty;
  return Math.max(0, owe.remainingQty - owe.reservedQty);
}

function eventLabelsFromEvents(events: ReportEvent[]): Map<string, string> {
  return new Map(events.map((event) => [event.showAndSellId, event.locationName]));
}

export function buildWeOweReport(ucDataset: UnitCampaignDataset): ReportTableModel {
  const eventNames = eventLabelsFromEvents(ucDataset.events);
  const productNames = productNameMap(ucDataset.products);
  const list = ucDataset.weOwe;
  const rows = list.map((owe) => [
    txt(owe.locationName, txt(eventNames.get(owe.showAndSellId), owe.showAndSellId)),
    owe.buyerName,
    formatPhone(txt(owe.buyerPhone, '')),
    txt(owe.buyerEmail, ''),
    txt(owe.productNameSnapshot, txt(productNames.get(owe.productId), owe.productId)),
    owe.originalQty,
    owe.fulfilledQty,
    owe.cancelledQty,
    owe.remainingQty,
    owe.reservedQty,
    uncoveredWeOweQty(owe),
    owe.status,
    formatCents(weOweTotalCents(owe)),
  ]);
  return {
    id: 'we-owe',
    title: 'We Owe',
    fileName: 'we-owe',
    headers: [
      'Event',
      'Buyer',
      'Phone',
      'Email',
      'Product',
      'Original Qty',
      'Fulfilled Qty',
      'Cancelled Qty',
      'Remaining Qty',
      'Reserved Qty',
      'Uncovered Qty',
      'Status',
      'Total',
    ],
    rows,
    footer: [
      'Total',
      '',
      '',
      '',
      '',
      sum(list.map((w) => w.originalQty)),
      sum(list.map((w) => w.fulfilledQty)),
      sum(list.map((w) => w.cancelledQty)),
      sum(list.map((w) => w.remainingQty)),
      sum(list.map((w) => w.reservedQty)),
      sum(list.map(uncoveredWeOweQty)),
      '',
      formatCents(sum(list.map(weOweTotalCents))),
    ],
    align: [
      ALIGN_LEFT,
      ALIGN_LEFT,
      ALIGN_LEFT,
      ALIGN_LEFT,
      ALIGN_LEFT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_LEFT,
      ALIGN_RIGHT,
    ],
    sheetName: 'We Owe',
  };
}

type CreditTableRow = { label: string; minutes: number; amountCents: number };

function signupLocationMap(mySignups: ReportSignup[]): Map<string, string> {
  const map = new Map<string, string>();
  for (const signup of mySignups) {
    if (signup.locationName) map.set(signup.showAndSellId, signup.locationName);
  }
  return map;
}

function scoutCreditRows(cs: ReportCreditSummary | null | undefined, mySignups: ReportSignup[]): CreditTableRow[] {
  if (!cs) return [];
  if (cs.byShowAndSellId) {
    const locations = signupLocationMap(mySignups);
    return Object.entries(cs.byShowAndSellId).map(([eventId, entry]) => ({
      label: txt(entry.locationName, txt(locations.get(eventId), eventId)),
      minutes: n(entry.actualMinutes),
      amountCents: entry.amountCents,
    }));
  }
  if (cs.entries) {
    return cs.entries.map((entry) => ({
      label: txt(entry.locationName, 'Show & Sell'),
      minutes: n(entry.actualMinutes),
      amountCents: entry.amountCents,
    }));
  }
  return arrOf(cs.credits).map((credit) => ({
    label: 'Show & Sell Credit',
    minutes: credit.actualMinutes,
    amountCents: credit.amountCents,
  }));
}

export function buildScoutCampaignReport(scoutDataset: ScoutCampaignDataset): {
  ordersTable: ReportTableModel;
  creditsTable: ReportTableModel;
  custodyTable: ReportTableModel;
  shiftsTable: ReportTableModel;
} {
  const baseOrders = buildIndividualCampaignOrderReport(scoutDataset.orders, scoutDataset.campaign.campaignId);
  const ordersTable: ReportTableModel = {
    ...baseOrders,
    id: 'scout-orders',
    title: 'My Orders',
    fileName: `scout-${scoutDataset.campaign.campaignId}-orders`,
    sheetName: 'My Orders',
  };

  const creditRows = scoutCreditRows(scoutDataset.creditSummary, scoutDataset.mySignups);
  const creditsTable: ReportTableModel = {
    id: 'scout-credits',
    title: 'Show & Sell Credits',
    fileName: 'scout-show-and-sell-credits',
    headers: ['Show & Sell Event', 'Actual Minutes', 'Credit'],
    rows: creditRows.map((row) => [row.label, row.minutes, formatCents(row.amountCents)]),
    footer: [
      'Total',
      sum(creditRows.map((row) => row.minutes)),
      formatCents(sum(creditRows.map((row) => row.amountCents))),
    ],
    align: [ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Credits',
  };

  const custody = scoutDataset.custody;
  const productNames = productNameMap(scoutDataset.products);
  const custodyTable: ReportTableModel = {
    id: 'scout-custody',
    title: 'Custody',
    fileName: 'scout-custody',
    headers: ['Product', 'With Scouts'],
    rows: custody.map((row) => [
      txt(row.productName, txt(productNames.get(row.productId), row.productId)),
      row.withScoutQty,
    ]),
    footer: ['Total', sum(custody.map((row) => row.withScoutQty))],
    align: [ALIGN_LEFT, ALIGN_RIGHT],
    sheetName: 'Custody',
  };

  const signups = scoutDataset.mySignups;
  const shiftsTable: ReportTableModel = {
    id: 'scout-shifts',
    title: 'My Show & Sell Shifts',
    fileName: 'scout-shifts',
    headers: ['Show & Sell', 'Start', 'End', 'Status', 'Actual Minutes'],
    rows: signups.map((signup) => [
      txt(signup.locationName, txt(signup.slotLabel, signup.showAndSellId)),
      txt(signup.startAt, ''),
      txt(signup.endAt, ''),
      signup.status,
      signup.actualMinutes,
    ]),
    footer: ['Total', '', '', '', sum(signups.map((row) => row.actualMinutes))],
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT],
    sheetName: 'Shifts',
  };

  return { ordersTable, creditsTable, custodyTable, shiftsTable };
}

function eventSalesTotals(
  map: Map<string, { count: number; cents: number }>,
  eventId: string,
): { count: number; cents: number } {
  return map.get(eventId) ?? { count: 0, cents: 0 };
}

export function buildUnitShowAndSellSummaryReport(ucDataset: UnitCampaignDataset): ReportTableModel {
  const salesByEvent = new Map<string, { count: number; cents: number }>();
  for (const sale of ucDataset.sales) {
    if (!isActiveSale(sale)) continue;
    const key = txt(sale.showAndSellId, '');
    const prev = eventSalesTotals(salesByEvent, key);
    salesByEvent.set(key, { count: prev.count + 1, cents: prev.cents + sale.totalCents });
  }
  const events = ucDataset.events;
  const rows = events.map((event) => {
    const totals = eventSalesTotals(salesByEvent, event.showAndSellId);
    return [event.locationName, event.startAt, event.endAt, event.status, totals.count, formatCents(totals.cents)];
  });
  return {
    id: 'unit-show-and-sells',
    title: 'Show & Sells',
    fileName: 'unit-show-and-sells',
    headers: ['Show & Sell', 'Start', 'End', 'Status', 'Active Sales', 'Sales Total'],
    rows,
    footer: [
      'Total',
      '',
      '',
      '',
      sum(events.map((event) => eventSalesTotals(salesByEvent, event.showAndSellId).count)),
      formatCents(sum(events.map((event) => eventSalesTotals(salesByEvent, event.showAndSellId).cents))),
    ],
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Show & Sells',
  };
}
