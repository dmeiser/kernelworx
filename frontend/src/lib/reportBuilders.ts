import { formatCents, formatPhone } from './reportExport';
import { formatTimestampInTimezone, formatWindowInTimezone } from './timezone';
import type {
  ReportBalance,
  ReportCashSummary,
  ReportCell,
  ReportCreditSummary,
  ReportCreditSummaryEntry,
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

const EMPTY_NOTE = {
  events: 'No Show & Sell events recorded yet.',
  sellers: 'No sellers recorded yet.',
  orderDetails: 'No order details recorded yet.',
  inventory: 'No product inventory recorded yet.',
  scoutCustody: 'No Scouts currently hold stock in custody.',
  weOwe: 'No We Owe obligations match this filter.',
  orders: 'No individual orders recorded yet.',
  approvedCredits: 'No approved Show & Sell credits yet.',
  pendingHours: 'No pending Show & Sell hours.',
  productCustody: 'No products currently held in custody.',
  shifts: 'No Show & Sell shifts signed up yet.',
  credits: 'No Scout credits recorded yet.',
  returns: 'No return lines recorded yet.',
  activeSales: 'No active sales recorded yet.',
} as const;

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
    emptyNote: EMPTY_NOTE.orders,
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
    emptyNote: EMPTY_NOTE.credits,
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
    emptyNote: EMPTY_NOTE.returns,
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

function formatSaleAt(raw: string, timezone?: string): string {
  if (!timezone) return raw;
  const formatted = formatTimestampInTimezone(new Date(raw), timezone);
  return formatted || raw;
}

function buildActiveSalesTable(sales: ReportSale[], fileName: string, timezone?: string): ReportTableModel {
  const sorted = [...sales].sort((a, b) => Date.parse(b.saleAt) - Date.parse(a.saleAt));
  const rows = sorted.map((sale) => [
    formatSaleAt(sale.saleAt, timezone),
    txt(sale.buyerName, 'Walk-up'),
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
    footer: [
      'Total',
      '',
      '',
      `${sales.length} ${sales.length === 1 ? 'sale' : 'sales'}`,
      formatCents(sum(sales.map((sale) => sale.totalCents))),
    ],
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT],
    sheetName: 'Active Sales',
    emptyNote: EMPTY_NOTE.activeSales,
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
  isPending = false,
): ReportSummaryMetric[] {
  return [
    { label: 'Event Status', value: statusVersion, detail: dataset.event.locationName },
    { label: 'Whole Pool', value: formatCents(poolCents), emphasis: true },
    { label: 'Calculated Expected Cash', value: formatCents(cash.calculatedExpectedCashCents) },
    { label: 'Manual Adjustment', value: formatCents(cash.manualAdjustmentCents) },
    { label: 'Adjusted Expected Cash', value: formatCents(cash.adjustedExpectedCashCents), emphasis: true },
    { label: 'Actual Cash', value: isPending ? 'Pending' : formatCents(cash.actualCashCents), emphasis: true },
    { label: 'Discrepancy', value: isPending ? 'Pending' : formatCents(cash.discrepancyCents), emphasis: true },
  ];
}

function datasetTimezone(dataset: ShowAndSellDataset): string | undefined {
  return dataset.event.timezone ?? dataset.unit.timezone;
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
      `${titleCaseStatus(snap.status)} (Snapshot v${snap.versionNumber})`,
      pool,
      cashFields(snap.cash, pool),
    ),
    tables: [
      buildCreditsTable(snapshotCredits(snap), dataset.members, fileName),
      buildReturnLinesTable(arrOf(snap.returnLines), fileName),
      buildActiveSalesTable(arrOf(snap.saleSnapshots), fileName, datasetTimezone(dataset)),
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
  const tz = datasetTimezone(dataset);
  const fin = arrOf(dataset.finalizations)[0];
  if (usesApprovedFinalization(dataset, fin) && fin) {
    return {
      summary: buildShowAndSellSummary(
        dataset,
        `Finalized (Snapshot v${fin.versionNumber})`,
        fin.wholePoolCents,
        cashFields(fin.cash, fin.wholePoolCents),
      ),
      tables: [
        buildCreditsTable(arrOf(fin.credits), dataset.members, fileName),
        buildReturnLinesTable(arrOf(fin.returnLines), fileName),
        buildActiveSalesTable(activeSales, fileName, tz),
      ],
    };
  }

  const pool = sum(activeSales.map((sale) => sale.totalCents));
  const cash = cashFields(undefined, expectedLiveCashCents(activeSales));
  const returns = liveReturnLines(dataset, activeSales, fin?.status === 'SUSPENDED' ? fin : undefined);
  return {
    summary: buildShowAndSellSummary(
      dataset,
      `${titleCaseStatus(txt(dataset.event.effectiveStatus, dataset.event.status))} (Live)`,
      pool,
      cash,
      true,
    ),
    tables: [
      buildCreditsTable(liveCredits(dataset), dataset.members, fileName),
      buildReturnLinesTable(returns, fileName),
      buildActiveSalesTable(activeSales, fileName, tz),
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
  for (const row of custody) {
    if (row.withScoutQty > 0) addToMap(map, row.profileId, row.withScoutQty);
  }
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
      titleCaseStatus(member.status),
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
    emptyNote: EMPTY_NOTE.sellers,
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
  for (const row of custody) {
    if (row.withScoutQty > 0) addToMap(map, row.productId, row.withScoutQty);
  }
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
    emptyNote: EMPTY_NOTE.inventory,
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
    emptyNote: EMPTY_NOTE.weOwe,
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
    emptyNote: EMPTY_NOTE.orders,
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
    emptyNote: EMPTY_NOTE.credits,
  };

  const custody = scoutDataset.custody.filter((row) => row.withScoutQty > 0);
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
    emptyNote: EMPTY_NOTE.productCustody,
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
    emptyNote: EMPTY_NOTE.shifts,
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
    emptyNote: EMPTY_NOTE.events,
  };
}

export type WeOweFilterValue = 'All' | 'Open' | 'Closed';

export interface UnitShowSellTabModel {
  summary: ReportSummaryMetric[];
  screenTable: ReportTableModel;
  csvTable: ReportTableModel;
  xlsxTables: ReportTableModel[];
  fileName: string;
}

export interface UnitSellerTabModel {
  summary: ReportSummaryMetric[];
  summaryTable: ReportTableModel;
  summaryCsvTable: ReportTableModel;
  orderDetailsTable: ReportTableModel;
  xlsxTables: ReportTableModel[];
  fileName: string;
}

export interface UnitInventoryTabModel {
  basisLabel: string;
  basisShortLabel: string;
  inventoryTable: ReportTableModel;
  inventoryCsvTable: ReportTableModel;
  custodyTable: ReportTableModel;
  xlsxTables: ReportTableModel[];
  fileName: string;
}

export interface UnitWeOweTabModel {
  filter: WeOweFilterValue;
  summary: ReportSummaryMetric[];
  screenTable: ReportTableModel;
  csvTable: ReportTableModel;
  xlsxTables: ReportTableModel[];
  fileName: string;
}

export interface ShiftScreenRow {
  cells: ReportCell[];
  icsAttrs: Record<string, string> | null;
}

export interface ScoutReportTablesModel {
  summary: ReportSummaryMetric[];
  individualSalesTable: ReportTableModel;
  approvedCreditsTable: ReportTableModel;
  pendingHoursTable: ReportTableModel;
  custodyTable: ReportTableModel;
  shiftsTable: ReportTableModel;
  shiftRows: ShiftScreenRow[];
  csvTables: ReportTableModel[];
  xlsxTables: ReportTableModel[];
  fileName: string;
}

export function formatReportTitle(name: string | undefined, year: number | undefined, fallback: string): string {
  const base = txt(name, fallback);
  const yearText = year === undefined ? '' : String(year);
  if (!yearText || new RegExp(`\\b${yearText}\\b`).test(base)) return base;
  return [base, yearText].filter(Boolean).join(' ');
}

export function councilNeedBasisLabel(basis: string): string {
  return basis === 'AFTER_ASSIGNMENTS' ? 'Council Need (After Assignments)' : 'Council Need (Physical Stock)';
}

function councilNeedBasisShortLabel(basis: string): string {
  return basis === 'AFTER_ASSIGNMENTS' ? 'After Assignments' : 'Physical Stock';
}

const ISO_DATE_PREFIX_RE = /^(\d{4})-(\d{2})-(\d{2})/;
const REPORT_DATE_FORMAT: Intl.DateTimeFormatOptions = {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  timeZone: 'UTC',
};

function parseIsoDatePrefix(raw: string): Date | null {
  const match = ISO_DATE_PREFIX_RE.exec(raw);
  if (!match) return null;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  return date.toISOString().slice(0, 10) === `${match[1]}-${match[2]}-${match[3]}` ? date : null;
}

export function formatReportDate(raw?: string | null): string {
  if (!raw || !raw.trim()) return '';
  const trimmed = raw.trim();
  const date = parseIsoDatePrefix(trimmed) ?? new Date(trimmed);
  if (Number.isNaN(date.getTime())) return raw;
  return date.toLocaleDateString('en-US', REPORT_DATE_FORMAT);
}

export function titleCaseStatus(raw: string): string {
  return raw
    .toLowerCase()
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
}

function approvedFinalizationForEvent(
  finals: ReportFinalization[],
  event: ReportEvent,
): ReportFinalization | undefined {
  if (txt(event.effectiveStatus, event.status) !== 'FINALIZED') return undefined;
  return finals.find((fin) => fin.showAndSellId === event.showAndSellId && fin.status === 'APPROVED');
}

function paymentBreakdownForSales(sales: ReportSale[]): string {
  const totals = new Map<string, number>();
  for (const sale of sales) {
    addToMap(totals, paymentLabel(sale), sale.totalCents);
  }
  return Array.from(totals.keys())
    .sort((a, b) => a.localeCompare(b))
    .map((label) => `${label} ${formatCents(mapValue(totals, label))}`)
    .join(', ');
}

function confirmedMinutesForEvent(signups: ReportSignup[], eventId: string): number {
  return sum(signups.filter((s) => s.showAndSellId === eventId && s.status !== 'CANCELLED').map((s) => n(s.actualMinutes)));
}

type EventSalesRowStats = {
  row: ReportCell[];
  csvExtra: ReportCell[];
  saleCount: number;
  poolCents: number;
  confirmedMin: number;
};

function approvedConfirmedMinutes(
  fin: ReportFinalization | undefined,
  signups: ReportSignup[],
  eventId: string,
): number {
  if (!fin) return 0;
  if (typeof fin.totalConfirmedMinutes === 'number') return fin.totalConfirmedMinutes;
  if (Array.isArray(fin.credits)) return sum(fin.credits.map((c) => n(c.actualMinutes)));
  return confirmedMinutesForEvent(signups, eventId);
}

function pendingEventCellValue(saleCount: number): string {
  return saleCount === 0 ? '—' : 'Pending';
}

function eventCashDisplayCells(fin: ReportFinalization | undefined, cash: ReportCashSummary, saleCount: number): ReportCell[] {
  if (!fin) {
    const value = pendingEventCellValue(saleCount);
    return [value, value, value, value];
  }
  return [
    formatCents(fin.wholePoolCents),
    formatCents(cash.adjustedExpectedCashCents),
    formatCents(cash.actualCashCents),
    formatCents(cash.discrepancyCents),
  ];
}

function buildEventSalesRowStats(ds: UnitCampaignDataset, event: ReportEvent): EventSalesRowStats {
  const activeSales = ds.sales.filter((sale) => isActiveSale(sale) && sale.showAndSellId === event.showAndSellId);
  const fin = approvedFinalizationForEvent(arrOf(ds.finalizations), event);
  const saleCount = activeSales.length;
  const poolCents = fin ? fin.wholePoolCents : 0;
  const cash = fin ? cashFields(fin.cash, 0) : cashFields(undefined, 0);
  const confirmedMin = approvedConfirmedMinutes(fin, arrOf(ds.signups), event.showAndSellId);
  const status = titleCaseStatus(txt(event.effectiveStatus, event.status));
  return {
    row: [
      event.locationName,
      status,
      saleCount,
      ...eventCashDisplayCells(fin, cash, saleCount),
      confirmedMin,
      paymentBreakdownForSales(activeSales),
    ],
    csvExtra: [event.startAt, event.endAt, txt(event.splitMethod, ''), formatCents(cash.manualAdjustmentCents)],
    saleCount,
    poolCents,
    confirmedMin,
  };
}

function totalsMetricTable(
  id: string,
  sheetName: string,
  summary: ReportSummaryMetric[],
  emptyNote: string,
): ReportTableModel {
  return {
    id,
    title: sheetName,
    fileName: id,
    headers: ['Metric', 'Value'],
    rows: summary.map((metric) => [metric.label, metric.value]),
    align: [ALIGN_LEFT, ALIGN_RIGHT],
    sheetName,
    emptyNote,
  };
}

export function buildUnitShowSellTabReport(ds: UnitCampaignDataset): UnitShowSellTabModel {
  const stats = ds.events.map((event) => buildEventSalesRowStats(ds, event));
  const summary: ReportSummaryMetric[] = [
    { label: 'Approved Pool', value: formatCents(sum(stats.map((s) => s.poolCents))), emphasis: true },
    { label: 'Recorded Sales', value: String(sum(stats.map((s) => s.saleCount))) },
    { label: 'Confirmed Minutes', value: String(sum(stats.map((s) => s.confirmedMin))) },
  ];
  const headers = [
    'Location',
    'Status',
    'Sale Count',
    'Pool',
    'Expected Cash',
    'Actual Cash',
    'Discrepancy',
    'Confirmed Min',
    'Payment Methods',
  ];
  const screenTable: ReportTableModel = {
    id: 'unit-show-sell-summary',
    title: 'Show & Sell',
    fileName: 'unit-show-sell',
    headers,
    rows: stats.map((s) => s.row),
    align: [
      ALIGN_LEFT,
      ALIGN_LEFT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_LEFT,
    ],
    sheetName: 'Show & Sell Summary',
    emptyNote: EMPTY_NOTE.events,
  };
  const csvTable: ReportTableModel = {
    id: 'unit-show-sell-csv',
    title: 'Show & Sell CSV',
    fileName: 'unit-show-sell',
    headers: [...headers, 'Start', 'End', 'Split Method', 'Manual Adjustment'],
    rows: stats.map((s) => [...s.row, ...s.csvExtra]),
    sheetName: 'Show & Sell Summary',
    emptyNote: EMPTY_NOTE.events,
  };
  return {
    summary,
    screenTable,
    csvTable,
    xlsxTables: [
      screenTable,
      totalsMetricTable('unit-show-sell-totals', 'Event Totals', summary, EMPTY_NOTE.events),
    ],
    fileName: 'unit-show-sell',
  };
}

function collectSellerProductQuantities(orderLines: UnitCampaignOrderLine[]): Map<string, Map<string, number>> {
  const map = new Map<string, Map<string, number>>();
  for (const order of orderLines) {
    let prodMap = map.get(order.profileId);
    if (!prodMap) {
      prodMap = new Map<string, number>();
      map.set(order.profileId, prodMap);
    }
    for (const item of order.lineItems) {
      addToMap(prodMap, item.productName, item.quantity);
    }
  }
  return map;
}

function formatProductQuantities(map: Map<string, number> | undefined): string {
  if (!map || map.size === 0) return '';
  return Array.from(map.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, qty]) => `${name}: ${qty}`)
    .join(', ');
}

function sellerCampaignLabel(member: ReportMember, orderLines: UnitCampaignOrderLine[]): string {
  const fromOrders = Array.from(
    new Set(orderLines.filter((o) => o.profileId === member.profileId).map((o) => o.campaignId).filter(Boolean)),
  ).join(', ');
  return txt(member.campaignName, fromOrders);
}

function unitPriceCentsForLine(item: ReportOrderLineItem): number {
  if (typeof item.pricePerUnitCents === 'number') return item.pricePerUnitCents;
  return item.quantity > 0 ? Math.round(lineItemCents(item) / item.quantity) : 0;
}

function compareStringsDesc(a: string, b: string): number {
  if (a === b) return 0;
  return a > b ? -1 : 1;
}

function orderLineSortKey(order: UnitCampaignOrderLine): string {
  return order.orderSortKey || order.orderDate || '';
}

function compareOrderLinesNewestFirst(a: UnitCampaignOrderLine, b: UnitCampaignOrderLine): number {
  const bySortKey = compareStringsDesc(orderLineSortKey(a), orderLineSortKey(b));
  if (bySortKey !== 0) return bySortKey;
  return compareStringsDesc(txt(a.orderId, ''), txt(b.orderId, ''));
}

function buildOrderDetailRows(orderLines: UnitCampaignOrderLine[]): ReportCell[][] {
  const sorted = [...orderLines].sort(compareOrderLinesNewestFirst);
  const orderNumbers = new Map<string, number>();
  for (const [index, order] of sorted.entries()) {
    const key = order.orderId ? order.orderId : `row:${index}`;
    if (!orderNumbers.has(key)) orderNumbers.set(key, orderNumbers.size + 1);
  }
  return sorted.flatMap((order, index) => {
    const key = order.orderId ? order.orderId : `row:${index}`;
    const orderLabel = `#${orderNumbers.get(key)}`;
    return order.lineItems.map((item) => [
      orderLabel,
      formatReportDate(order.orderDate),
      order.sellerName,
      item.productName,
      item.quantity,
      n(item.fulfilledQuantity),
      formatCents(unitPriceCentsForLine(item)),
      formatCents(lineItemCents(item)),
    ]);
  });
}

export function buildUnitSellerTabReport(
  ds: UnitCampaignDataset,
  orderLines: UnitCampaignOrderLine[],
): UnitSellerTabModel {
  const doorTotals = collectDoorTotals(orderLines);
  const custodyTotals = collectCustodyTotals(ds.custody);
  const creditTotals = collectCreditTotals(ds.creditSummaries);
  const namesFromOrders = new Map(orderLines.map((order) => [order.profileId, order.sellerName]));
  const roster = sellerRoster(ds.members, doorTotals, custodyTotals, creditTotals, namesFromOrders);
  const prodQtyMap = collectSellerProductQuantities(orderLines);

  const rows: ReportCell[][] = [];
  const csvRows: ReportCell[][] = [];
  for (const member of roster) {
    const door = doorTotalsFor(doorTotals, member.profileId);
    const creditCents = mapValue(creditTotals, member.profileId);
    const row: ReportCell[] = [
      member.sellerName,
      door.orders,
      door.qty,
      formatCents(door.cents),
      formatCents(creditCents),
      formatCents(door.cents + creditCents),
    ];
    rows.push(row);
    csvRows.push([
      ...row,
      sellerCampaignLabel(member, orderLines),
      formatProductQuantities(prodQtyMap.get(member.profileId)),
    ]);
  }

  const doorCentsSum = sum(roster.map((m) => doorTotalsFor(doorTotals, m.profileId).cents));
  const creditCentsSum = sum(roster.map((m) => mapValue(creditTotals, m.profileId)));
  const summary: ReportSummaryMetric[] = [
    { label: 'Individual Sales', value: formatCents(doorCentsSum) },
    { label: 'Show & Sell Approved', value: formatCents(creditCentsSum) },
    { label: 'Grand Total', value: formatCents(doorCentsSum + creditCentsSum), emphasis: true },
  ];

  const summaryHeaders = [
    'Seller',
    'Orders',
    'Qty',
    'Individual Sales',
    'Show & Sell Approved',
    'Combined Total',
  ];
  const summaryTable: ReportTableModel = {
    id: 'unit-seller-summaries',
    title: 'Seller summaries',
    fileName: 'seller-report',
    headers: summaryHeaders,
    rows,
    align: [ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Seller Summary',
    emptyNote: EMPTY_NOTE.sellers,
  };
  const summaryCsvTable: ReportTableModel = {
    id: 'unit-seller-summaries-csv',
    title: 'Seller summaries CSV',
    fileName: 'seller-report',
    headers: [...summaryHeaders, 'Campaign', 'Product Quantities'],
    rows: csvRows,
    sheetName: 'Seller Summary',
    emptyNote: EMPTY_NOTE.sellers,
  };
  const orderDetailsTable: ReportTableModel = {
    id: 'unit-order-details',
    title: 'Order details',
    fileName: 'order-details',
    headers: ['Order', 'Order Date', 'Seller', 'Product', 'Qty', 'Fulfilled Qty', 'Unit Price', 'Subtotal'],
    rows: buildOrderDetailRows(orderLines),
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Order Details',
    emptyNote: EMPTY_NOTE.orderDetails,
  };

  return {
    summary,
    summaryTable,
    summaryCsvTable,
    orderDetailsTable,
    xlsxTables: [
      summaryTable,
      orderDetailsTable,
      totalsMetricTable('unit-seller-totals', 'Seller Totals', summary, EMPTY_NOTE.sellers),
    ],
    fileName: 'seller-report',
  };
}

type InventoryNumbers = {
  kernelPhysical: number;
  soldInPossession: number;
  sellableKernel: number;
  assignedOpen: number;
  unassignedKernel: number;
  overage: number;
  withScout: number;
  totalUnitOwned: number;
  unfulfilled: number;
  uncoveredWeOwe: number;
  demand: number;
  physicalNeed: number;
  afterNeed: number;
  councilOnOrder: number;
};

function buildInventoryNumbers(
  productId: string,
  productsById: Map<string, ReportProduct>,
  maps: InventoryInputMaps,
): InventoryNumbers {
  const bal = balanceFor(maps.balances, productId);
  const prod = productFor(productsById, productId);
  const kernelPhysical = firstNum(bal.kernelPhysicalQty, prod.kernelPhysicalQty);
  const soldInPossession = firstNum(bal.soldInPossessionQty, prod.soldInPossessionQty);
  const sellableKernel = kernelPhysical - soldInPossession;
  const assignedOpen = mapValue(maps.assignedOpen, productId);
  const unassignedKernel = Math.max(0, sellableKernel - assignedOpen);
  const overage = Math.max(0, assignedOpen - sellableKernel);
  const withScout = mapValue(maps.withScout, productId);
  const totalUnitOwned = kernelPhysical + withScout;
  const unfulfilled = mapValue(maps.unfulfilledOrders, productId);
  const owe = openWeOweFor(maps.openWeOwe, productId);
  const uncoveredWeOwe = Math.max(0, owe.rem - owe.res);
  const demand = unfulfilled + uncoveredWeOwe;
  return {
    kernelPhysical,
    soldInPossession,
    sellableKernel,
    assignedOpen,
    unassignedKernel,
    overage,
    withScout,
    totalUnitOwned,
    unfulfilled,
    uncoveredWeOwe,
    demand,
    physicalNeed: Math.max(0, demand - sellableKernel),
    afterNeed: Math.max(0, demand - unassignedKernel),
    councilOnOrder: firstNum(bal.councilOnOrderQty, prod.councilOnOrderQty),
  };
}

function inventoryScreenHeaders(basis: string): string[] {
  const physical =
    basis === 'PHYSICAL_STOCK' ? 'Council Need (Physical Stock) (Primary)' : 'Council Need (Physical Stock)';
  const after =
    basis === 'AFTER_ASSIGNMENTS' ? 'Council Need (After Assignments) (Primary)' : 'Council Need (After Assignments)';
  return [
    'Product',
    'Kernel Physical',
    'Sold In Possession',
    'Sellable Kernel',
    'Assigned Open',
    'Unassigned Kernel',
    'With Scouts',
    'Total Unit-Owned',
    'Unfulfilled Orders',
    'Uncovered We Owe',
    'Actual Demand',
    physical,
    after,
    'Council On Order',
  ];
}

function inventoryScreenRow(name: string, n: InventoryNumbers): ReportCell[] {
  return [
    name,
    n.kernelPhysical,
    n.soldInPossession,
    n.sellableKernel,
    n.assignedOpen,
    n.unassignedKernel,
    n.withScout,
    n.totalUnitOwned,
    n.unfulfilled,
    n.uncoveredWeOwe,
    n.demand,
    n.physicalNeed,
    n.afterNeed,
    n.councilOnOrder,
  ];
}

function memberCampaignNames(members: ReportMember[]): Map<string, string> {
  const map = new Map<string, string>();
  for (const member of members) {
    if (member.campaignName) map.set(member.profileId, member.campaignName);
  }
  return map;
}

export function buildUnitInventoryTabReport(
  ds: UnitCampaignDataset,
  orderLines: UnitCampaignOrderLine[],
): UnitInventoryTabModel {
  const maps = buildInventoryMaps(ds, orderLines);
  const productsById = new Map(ds.products.map((product) => [product.productId, product]));
  const names = productNameMap(ds.products);
  const extraIds = [
    ...maps.balances.keys(),
    ...maps.withScout.keys(),
    ...maps.assignedOpen.keys(),
    ...maps.openWeOwe.keys(),
    ...maps.unfulfilledOrders.keys(),
  ].sort();
  const baseIds = ds.products.map((product) => product.productId);
  const orderedIds = Array.from(new Set([...baseIds, ...extraIds]));
  const basisLabel = councilNeedBasisLabel(ds.unit.councilNeedBasis);

  const screenRows: ReportCell[][] = [];
  const csvRows: ReportCell[][] = [];
  const screenHeaders = inventoryScreenHeaders(ds.unit.councilNeedBasis);
  for (const pid of orderedIds) {
    const name = txt(names.get(pid), pid);
    const nums = buildInventoryNumbers(pid, productsById, maps);
    screenRows.push(inventoryScreenRow(name, nums));
    csvRows.push([
      ...inventoryScreenRow(name, nums),
      nums.overage,
      ds.unit.councilNeedBasis,
      nums.sellableKernel - nums.demand,
      nums.overage > 0 ? 'Over-assigned' : '',
    ]);
  }

  const memberNames = memberNameMap(ds.members);
  const memberCampaigns = memberCampaignNames(ds.members);
  const custodyTable: ReportTableModel = {
    id: 'unit-scout-custody',
    title: 'Scout custody',
    fileName: 'scout-custody',
    headers: ['Scout', 'Campaign', 'Product', 'In Custody'],
    rows: ds.custody
      .filter((row) => row.withScoutQty > 0)
      .map((row) => [
        txt(row.sellerName, txt(memberNames.get(row.profileId), row.profileId)),
        txt(memberCampaigns.get(row.profileId), txt(row.unitCampaignId, txt(row.campaignId, ''))),
        txt(row.productName, txt(names.get(row.productId), row.productId)),
        row.withScoutQty,
      ]),
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT],
    sheetName: 'Scout Custody',
    emptyNote: EMPTY_NOTE.scoutCustody,
  };

  const inventoryTable: ReportTableModel = {
    id: 'unit-inventory-council',
    title: 'Product inventory and council needs',
    fileName: 'inventory-and-council',
    headers: screenHeaders,
    rows: screenRows,
    align: [ALIGN_LEFT, ...screenHeaders.slice(1).map(() => ALIGN_RIGHT)],
    sheetName: 'Inventory & Council',
    emptyNote: EMPTY_NOTE.inventory,
  };
  const inventoryCsvTable: ReportTableModel = {
    id: 'unit-inventory-council-csv',
    title: 'Product inventory and council needs CSV',
    fileName: 'inventory-and-council',
    headers: [...screenHeaders, 'Assignment Overage', 'Primary Basis', 'Stock Difference', 'Notes'],
    rows: csvRows,
    sheetName: 'Inventory & Council',
    emptyNote: EMPTY_NOTE.inventory,
  };

  return {
    basisLabel,
    basisShortLabel: councilNeedBasisShortLabel(ds.unit.councilNeedBasis),
    inventoryTable,
    inventoryCsvTable,
    custodyTable,
    xlsxTables: [inventoryTable, custodyTable],
    fileName: 'inventory-and-council',
  };
}

function matchesWeOweFilter(status: string, filter: WeOweFilterValue): boolean {
  return filter === 'All' || status === filter.toUpperCase();
}

export function buildUnitWeOweTabReport(
  ds: UnitCampaignDataset,
  filter: WeOweFilterValue = 'All',
): UnitWeOweTabModel {
  const eventNames = eventLabelsFromEvents(ds.events);
  const productNames = productNameMap(ds.products);
  const filtered = ds.weOwe.filter((owe) => matchesWeOweFilter(owe.status, filter));
  const openCount = filtered.filter((w) => w.status === 'OPEN').length;
  const closedCount = filtered.filter((w) => w.status === 'CLOSED').length;

  const summary: ReportSummaryMetric[] = [
    { label: 'Open', value: String(openCount) },
    { label: 'Closed', value: String(closedCount) },
    { label: 'Total Remaining', value: String(sum(filtered.map((w) => w.remainingQty))) },
    { label: 'Total Uncovered', value: String(sum(filtered.map(uncoveredWeOweQty))) },
    { label: 'Total Value', value: formatCents(sum(filtered.map(weOweTotalCents))) },
  ];

  const headers = [
    'Event',
    'Buyer',
    'Product',
    'Original',
    'Fulfilled',
    'Remaining',
    'Reserved',
    'Uncovered',
    'Status',
    'Total',
  ];
  const screenTable: ReportTableModel = {
    id: 'unit-we-owe',
    title: 'We Owe',
    fileName: 'we-owe',
    headers,
    rows: filtered.map((owe) => [
      txt(owe.locationName, txt(eventNames.get(owe.showAndSellId), owe.showAndSellId)),
      owe.buyerName,
      txt(owe.productNameSnapshot, txt(productNames.get(owe.productId), owe.productId)),
      owe.originalQty,
      owe.fulfilledQty,
      owe.remainingQty,
      owe.reservedQty,
      uncoveredWeOweQty(owe),
      titleCaseStatus(owe.status),
      formatCents(weOweTotalCents(owe)),
    ]),
    align: [
      ALIGN_LEFT,
      ALIGN_LEFT,
      ALIGN_LEFT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_RIGHT,
      ALIGN_LEFT,
      ALIGN_RIGHT,
    ],
    sheetName: 'We-Owe Obligations',
    emptyNote: EMPTY_NOTE.weOwe,
  };
  const csvTable: ReportTableModel = {
    id: 'unit-we-owe-csv',
    title: 'We Owe CSV',
    fileName: 'we-owe',
    headers: [...headers, 'We-Owe ID', 'Close Reason'],
    rows: filtered.map((owe) => [
      txt(owe.locationName, txt(eventNames.get(owe.showAndSellId), owe.showAndSellId)),
      owe.buyerName,
      txt(owe.productNameSnapshot, txt(productNames.get(owe.productId), owe.productId)),
      owe.originalQty,
      owe.fulfilledQty,
      owe.remainingQty,
      owe.reservedQty,
      uncoveredWeOweQty(owe),
      titleCaseStatus(owe.status),
      formatCents(weOweTotalCents(owe)),
      owe.weOweId,
      txt(owe.closeReason, txt(owe.closeCategory, '')),
    ]),
    sheetName: 'We-Owe Obligations',
    emptyNote: EMPTY_NOTE.weOwe,
  };

  return {
    filter,
    summary,
    screenTable,
    csvTable,
    xlsxTables: [
      screenTable,
      totalsMetricTable('unit-we-owe-totals', 'We-Owe Totals', summary, EMPTY_NOTE.weOwe),
    ],
    fileName: 'we-owe',
  };
}

type ProductSaleAcc = { orderIds: Set<string>; qty: number; cents: number };

function productSaleAccFor(map: Map<string, ProductSaleAcc>, name: string): ProductSaleAcc {
  const existing = map.get(name);
  if (existing) return existing;
  const created: ProductSaleAcc = { orderIds: new Set<string>(), qty: 0, cents: 0 };
  map.set(name, created);
  return created;
}

function collectScoutProductSales(orders: ReportOrder[]): Array<{ name: string; acc: ProductSaleAcc }> {
  const map = new Map<string, ProductSaleAcc>();
  for (const [idx, order] of orders.entries()) {
    const orderKey = txt(order.orderId, `order-${idx}`);
    for (const item of order.lineItems) {
      const acc = productSaleAccFor(map, item.productName);
      acc.orderIds.add(orderKey);
      acc.qty += item.quantity;
      acc.cents += lineItemCents(item);
    }
  }
  return Array.from(map.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, acc]) => ({ name, acc }));
}

function formatScoutSlotWindow(startAt: string | undefined, endAt: string | undefined, tz: string): string {
  const start = txt(startAt, '');
  const end = txt(endAt, '');
  if (!start) return '';
  const windowText = end ? formatWindowInTimezone(start, end, tz) : '';
  if (windowText) return windowText;
  return txt(formatTimestampInTimezone(new Date(start), tz), start);
}

type CreditEntryPair = { eventId: string; entry: ReportCreditSummaryEntry };

type ApprovedCreditItem = {
  label: string;
  date: string;
  minutes: number;
  amountCents: number;
};

function creditEntryPairs(cs: ReportCreditSummary | null | undefined): CreditEntryPair[] {
  if (!cs) return [];
  if (cs.byShowAndSellId) {
    return Object.entries(cs.byShowAndSellId).map(([eventId, entry]) => ({ eventId, entry }));
  }
  if (cs.entries) {
    return cs.entries.map((entry) => ({ eventId: txt(entry.showAndSellId, ''), entry }));
  }
  return arrOf(cs.credits).map((credit) => ({
    eventId: '',
    entry: { amountCents: credit.amountCents, actualMinutes: credit.actualMinutes },
  }));
}

function toApprovedCreditItem(
  pair: CreditEntryPair,
  mySignups: ReportSignup[],
  tz: string,
): ApprovedCreditItem {
  const { eventId, entry } = pair;
  const signup = mySignups.find((s) => s.showAndSellId === eventId);
  const location = txt(entry.locationName, txt(signup?.locationName, ''));
  const startAt = txt(entry.startAt, txt(signup?.startAt, ''));
  const endAt = txt(entry.endAt, txt(signup?.endAt, ''));
  return {
    label: txt(location, txt(eventId, 'Show & Sell')),
    date: formatScoutSlotWindow(startAt, endAt, tz),
    minutes: n(entry.actualMinutes),
    amountCents: entry.amountCents,
  };
}

const EXCLUDED_PENDING_EVENT_STATUSES = new Set(['FINALIZED', 'CANCELLED']);

function isPendingHoursSignup(s: ReportSignup): boolean {
  return (
    s.status === 'ACTIVE' &&
    s.actualMinutes > 0 &&
    !EXCLUDED_PENDING_EVENT_STATUSES.has(s.eventStatus ?? '')
  );
}

function buildShiftIcsAttrs(
  s: ReportSignup,
  ds: ScoutCampaignDataset,
  tz: string,
  slotWindow: string,
): Record<string, string> {
  return {
    'data-label': 'Download .ics',
    'data-show-and-sell-id': s.showAndSellId,
    'data-slot-id': txt(s.slotId, 'shift'),
    'data-profile-id': txt(s.profileId, txt(ds.campaign.profileId, '')),
    'data-summary': `Show & Sell - ${txt(s.locationName, 'Shift')}`,
    'data-location': txt(s.locationName, ''),
    'data-address': txt(s.address, ''),
    'data-start-at': txt(s.startAt, ''),
    'data-end-at': txt(s.endAt, ''),
    'data-timezone': txt(s.timezone, tz),
    'data-unit-name': txt(s.unitDisplayName, txt(ds.campaign.unitDisplayName, '')),
    'data-campaign-name': txt(s.campaignName, txt(ds.campaign.campaignName, '')),
    'data-slot-label': txt(s.slotLabel, ''),
    'data-slot-window': slotWindow,
  };
}

function canExportShiftIcs(s: ReportSignup): boolean {
  return s.status === 'ACTIVE' && s.eventStatus !== 'CANCELLED' && Boolean(s.startAt) && Boolean(s.endAt);
}

function buildShiftScreenRow(s: ReportSignup, ds: ScoutCampaignDataset, tz: string): ShiftScreenRow {
  const slotWindow = formatScoutSlotWindow(s.startAt, s.endAt, tz);
  const slotLabel = txt(s.slotLabel, '');
  const shiftCell = slotLabel ? `${slotLabel} · ${slotWindow}` : slotWindow;
  return {
    cells: [txt(s.locationName, s.showAndSellId), shiftCell, titleCaseStatus(s.status), s.actualMinutes],
    icsAttrs: canExportShiftIcs(s) ? buildShiftIcsAttrs(s, ds, tz, slotWindow) : null,
  };
}

export function buildScoutReportTables(ds: ScoutCampaignDataset): ScoutReportTablesModel {
  const unitTz = txt(ds.campaign.timezone, 'UTC');
  const productSales = collectScoutProductSales(ds.orders);
  const individualSalesCents = sum(ds.orders.map(orderTotalCents));
  const creditItems = creditEntryPairs(ds.creditSummary).map((pair) =>
    toApprovedCreditItem(pair, ds.mySignups, unitTz),
  );
  const approvedCreditsCents = ds.creditSummary ? ds.creditSummary.approvedAmountCents : 0;

  const summary: ReportSummaryMetric[] = [
    { label: 'Individual Sales', value: formatCents(individualSalesCents) },
    { label: 'Approved Show & Sell Credits', value: formatCents(approvedCreditsCents) },
    { label: 'Combined Total', value: formatCents(individualSalesCents + approvedCreditsCents), emphasis: true },
  ];

  const individualSalesTable: ReportTableModel = {
    id: 'scout-individual-sales-summary',
    title: 'Individual Sales Summary',
    fileName: `scout-${ds.campaign.campaignId}-individual-sales`,
    headers: ['Product', 'Orders', 'Qty', 'Sales Total'],
    rows: productSales.map(({ name, acc }) => [name, acc.orderIds.size, acc.qty, formatCents(acc.cents)]),
    align: [ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Individual Sales',
    emptyNote: EMPTY_NOTE.orders,
  };
  const approvedCreditsTable: ReportTableModel = {
    id: 'scout-approved-credits',
    title: 'Approved Show & Sell Credits',
    fileName: `scout-${ds.campaign.campaignId}-approved-credits`,
    headers: ['Event', 'Date', 'Confirmed Min', 'Credit'],
    rows: creditItems.map((item) => [item.label, item.date, item.minutes, formatCents(item.amountCents)]),
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT, ALIGN_RIGHT],
    sheetName: 'Approved Credits',
    emptyNote: EMPTY_NOTE.approvedCredits,
  };
  const pendingHours = ds.mySignups.filter(isPendingHoursSignup);
  const pendingHoursTable: ReportTableModel = {
    id: 'scout-pending-hours',
    title: 'Pending Show & Sell Hours',
    fileName: `scout-${ds.campaign.campaignId}-pending-hours`,
    headers: ['Event', 'Date', 'Status', 'Confirmed Min'],
    rows: pendingHours.map((s) => [
      txt(s.locationName, s.showAndSellId),
      formatScoutSlotWindow(s.startAt, s.endAt, unitTz),
      titleCaseStatus(s.status),
      s.actualMinutes,
    ]),
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT],
    sheetName: 'Pending Hours',
    emptyNote: EMPTY_NOTE.pendingHours,
  };
  const productNames = productNameMap(ds.products);
  const custodyTable: ReportTableModel = {
    id: 'scout-report-custody',
    title: 'Scout Custody',
    fileName: `scout-${ds.campaign.campaignId}-custody`,
    headers: ['Product', 'In Custody'],
    rows: ds.custody
      .filter((row) => row.withScoutQty > 0)
      .map((row) => [
        txt(row.productName, txt(productNames.get(row.productId), row.productId)),
        row.withScoutQty,
      ]),
    align: [ALIGN_LEFT, ALIGN_RIGHT],
    sheetName: 'Scout Custody',
    emptyNote: EMPTY_NOTE.productCustody,
  };
  const shiftRows = ds.mySignups.map((s) => buildShiftScreenRow(s, ds, unitTz));
  const shiftsTable: ReportTableModel = {
    id: 'scout-report-shifts',
    title: 'My Show & Sell Shifts',
    fileName: `scout-${ds.campaign.campaignId}-shifts`,
    headers: ['Event', 'Shift', 'Status', 'Confirmed Min'],
    rows: shiftRows.map((row) => row.cells),
    align: [ALIGN_LEFT, ALIGN_LEFT, ALIGN_LEFT, ALIGN_RIGHT],
    sheetName: 'Show & Sell Shifts',
    emptyNote: EMPTY_NOTE.shifts,
  };

  const csvTables = [
    individualSalesTable,
    approvedCreditsTable,
    pendingHoursTable,
    custodyTable,
    shiftsTable,
  ];
  return {
    summary,
    individualSalesTable,
    approvedCreditsTable,
    pendingHoursTable,
    custodyTable,
    shiftsTable,
    shiftRows,
    csvTables,
    xlsxTables: csvTables,
    fileName: `scout-${ds.campaign.campaignId}-report`,
  };
}
