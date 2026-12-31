/**
 * Pure math helpers for the Show & Sell Sales Desk quick-entry panel
 * (Tallied Totals + Spreadsheet Entry).
 *
 * The spreadsheet row draft field is named `qtys` (per the Sales Desk UX
 * spec); it is not a dictionary word.
 * cspell:ignore qtys
 *
 * Zero React/Apollo dependencies: every function takes plain data shaped
 * like the `Gql*` dataset fragments and returns plain data, so
 * `tests/lib/salesDeskMath.test.ts` can cover the arithmetic and the
 * pre-validation without a GraphQL runtime. The input interfaces are
 * structural subsets of the schema types, so the generated dataset types
 * assign to them without casts.
 *
 * The two entry modes share one plan pipeline:
 * - Tallied Totals lays quantities out in a Product x Payment Method grid
 *   and saves one walk-up sale per payment column that carries units.
 * - Spreadsheet Entry lays quantities out in ledger rows and saves one
 *   walk-up sale per non-empty row.
 *
 * Both plans pre-validate the WHOLE batch before the first mutation goes
 * out: every quantity must be a whole number within 0..1,000,000 (blank
 * and 0 cells are accepted and simply sell nothing), the Other method
 * must carry non-blank details within 500 characters (the backend's
 * MAX_REASON_LEN), no planned sale may carry more than 50 lines (the
 * backend's MAX_SALE_LINES), and - while the event is pre-finalized - the
 * aggregate quantity per product across the whole batch must fit that
 * product's open allocation `remainingQty`. A batch of N sales then commits sequentially because
 * `createShowAndSellSale` advances `event.version` by one per sale and
 * checks `expectedEventVersion`; the panel owns that advancing version.
 *
 * `sales` always lists the entries the valid cells produce (even when
 * `error` is non-null, so the panel can still show live totals and the
 * conditional Other-details field); a non-null `error` means the batch
 * must not be submitted regardless of what `sales` holds.
 */

import type { GqlShowAndSellSaleLineInput } from '../types';

/** The largest quantity a quick-entry cell accepts (mirrors the backend MAX_SALE_QTY). */
export const MAX_DESK_SALE_QTY = 1_000_000;

/** The longest Other Payment Details text a quick-entry sale accepts (mirrors the backend MAX_REASON_LEN). */
export const MAX_OTHER_DETAILS_LENGTH = 500;

/** The most line items one quick-entry sale may carry (mirrors the backend MAX_SALE_LINES). */
export const MAX_DESK_SALE_LINES = 50;

/** The refusal for a planned sale carrying more lines than the backend accepts per sale. */
export const DESK_SALE_LINES_EXCEEDED_MESSAGE = `A sale is limited to ${MAX_DESK_SALE_LINES} lines.`;

/** The payment code of the free-text "Other" built-in method; always the last option/column. */
export const OTHER_PAYMENT_CODE = 'OTHER';

/** The refusal for a batch that holds no sale with at least one unit. */
export const EMPTY_DESK_BATCH_MESSAGE = 'Enter a quantity of at least 1 for at least one product.';

const QUANTITY_PATTERN = /^\d+$/;

/** One catalog product as the quick-entry grid sees it (structural subset of `Product`). */
export interface DeskProduct {
  productId: string;
  productName: string;
  priceCents: number;
}

/** One of the unit's payment methods as the dataset summarizes it (structural subset). */
export interface DeskPaymentMethod {
  paymentMethodId: string;
  displayName: string;
  isBuiltIn: boolean;
  isActive: boolean;
}

/** One selectable payment option: the submitted `paymentMethodCode` and its grid label. */
export interface DeskPaymentOption {
  code: string;
  label: string;
}

/** One planned walk-up sale: a payment column (tally) or a ledger row (spreadsheet). */
export interface DeskSaleEntry {
  /** The draft group the sale came from: a payment code (tally) or a row id (spreadsheet). */
  groupKey: string;
  paymentCode: string;
  otherDetails: string | null;
  lineItems: GqlShowAndSellSaleLineInput[];
}

/** The live per-product and per-method sums of a draft, in units and cents. */
export interface DeskTotals {
  /** Units entered per productId across the whole draft. */
  totalsByProduct: Record<string, number>;
  /** Dollars (cents) per payment code across the whole draft. */
  totalsByMethod: Record<string, number>;
  /** The cents sum of every payment column/row. */
  grandTotalCents: number;
  /** The unit sum of every product. */
  totalUnits: number;
}

/** What a plan builder returns: the planned sales, the live totals, and the first refusal. */
export interface DeskSalesPlan extends DeskTotals {
  sales: DeskSaleEntry[];
  error: string | null;
}

/** The Tallied Totals draft: payment code -> product id -> raw quantity text. */
export type DeskQuantityGrid = Record<string, Record<string, string>>;

/** One Spreadsheet Entry row's raw draft (the panel adds its idempotency key on top). */
export interface DeskSpreadsheetRowDraft {
  rowId: string;
  paymentCode: string;
  otherDetails: string;
  qtys: Record<string, string>;
}

/**
 * The payment options in Booth-Sheet order: Cash, Check, the unit's active
 * custom methods in dataset order, and Other LAST. Inactive custom methods
 * are not selectable for new sales.
 */
export const orderSalesPaymentOptions = (methods: DeskPaymentMethod[]): DeskPaymentOption[] => {
  const customs = methods
    .filter((method) => !method.isBuiltIn && method.isActive)
    .map((method) => ({ code: method.paymentMethodId, label: method.displayName }));
  return [
    { code: 'CASH', label: 'Cash' },
    { code: 'CHECK', label: 'Check' },
    ...customs,
    { code: OTHER_PAYMENT_CODE, label: 'Other' },
  ];
};

/**
 * Parses a raw quantity cell: 0 when blank (a blank cell sells nothing),
 * null when the text is not a whole number within 0..MAX_DESK_SALE_QTY,
 * and the number otherwise. "0" itself parses to 0 and sells nothing.
 */
export const parseDeskQuantity = (raw: string): number | null => {
  const text = raw.trim();
  if (text === '') {
    return 0;
  }
  if (!QUANTITY_PATTERN.test(text)) {
    return null;
  }
  const value = Number(text);
  if (!Number.isSafeInteger(value) || value > MAX_DESK_SALE_QTY) {
    return null;
  }
  return value;
};

/** One grid/row cell as parsed: its draft group, and its quantity (null when invalid). */
interface DeskParsedCell {
  groupKey: string;
  paymentCode: string;
  productId: string;
  qty: number | null;
}

/** One parsed cell that carries units: blank, zero, and invalid cells are filtered out. */
interface DeskPositiveCell {
  groupKey: string;
  paymentCode: string;
  productId: string;
  qty: number;
}

/** One draft group's parsed state: its payment code and the units entered per product. */
interface DeskParsedGroup {
  paymentCode: string;
  byProduct: Map<string, number>;
}

/** The raw text of one tally cell; a missing column or product cell reads as blank. */
const readGridCell = (grid: DeskQuantityGrid, paymentCode: string, productId: string): string => {
  const column = grid[paymentCode];
  return column === undefined ? '' : column[productId] ?? '';
};

/** Flattens the tally grid into parsed cells, in payment-option then product order. */
const parseTallyCells = (
  grid: DeskQuantityGrid,
  products: DeskProduct[],
  options: DeskPaymentOption[],
): DeskParsedCell[] =>
  options.flatMap((option) =>
    products.map((product) => ({
      groupKey: option.code,
      paymentCode: option.code,
      productId: product.productId,
      qty: parseDeskQuantity(readGridCell(grid, option.code, product.productId)),
    })),
  );

/** Flattens the spreadsheet rows into parsed cells, in row then product order. */
const parseSpreadsheetCells = (rows: DeskSpreadsheetRowDraft[], products: DeskProduct[]): DeskParsedCell[] =>
  rows.flatMap((row) =>
    products.map((product) => ({
      groupKey: row.rowId,
      paymentCode: row.paymentCode,
      productId: product.productId,
      qty: parseDeskQuantity(row.qtys[product.productId] ?? ''),
    })),
  );

/** The quantity refusal naming the first invalid cell's product, or null when every cell parses. */
const invalidQuantityError = (cells: DeskParsedCell[], products: DeskProduct[]): string | null => {
  const invalid = cells.find((cell) => cell.qty === null);
  if (invalid === undefined) {
    return null;
  }
  const product = products.find((candidate) => candidate.productId === invalid.productId);
  const name = product === undefined ? invalid.productId : product.productName;
  return `Quantity for ${name} must be a whole number from 0 to ${MAX_DESK_SALE_QTY.toLocaleString('en-US')}.`;
};

/** The Other-details refusal for one raw details text: blank, or over the 500-char cap. */
const otherDetailsProblem = (raw: string): string | null => {
  const trimmed = raw.trim();
  if (trimmed === '') {
    return 'Other Payment Details must be non-blank text.';
  }
  if (trimmed.length > MAX_OTHER_DETAILS_LENGTH) {
    return `Other Payment Details must be at most ${MAX_OTHER_DETAILS_LENGTH} characters.`;
  }
  return null;
};

/** The trimmed text to submit, or null when blank. */
const trimOrNull = (raw: string): string | null => {
  const trimmed = raw.trim();
  return trimmed === '' ? null : trimmed;
};

/** The parsed cells that carry units, with the quantity narrowed to a number. */
const positiveCells = (cells: DeskParsedCell[]): DeskPositiveCell[] => {
  const positive: DeskPositiveCell[] = [];
  for (const cell of cells) {
    const qty = cell.qty;
    if (qty !== null && qty > 0) {
      positive.push({ groupKey: cell.groupKey, paymentCode: cell.paymentCode, productId: cell.productId, qty });
    }
  }
  return positive;
};

/** Adds one positive cell's units to its group, creating the group on first sight. */
const addToGroup = (groups: Map<string, DeskParsedGroup>, cell: DeskPositiveCell): void => {
  let group = groups.get(cell.groupKey);
  if (group === undefined) {
    group = { paymentCode: cell.paymentCode, byProduct: new Map<string, number>() };
    groups.set(cell.groupKey, group);
  }
  group.byProduct.set(cell.productId, (group.byProduct.get(cell.productId) ?? 0) + cell.qty);
};

/** Groups the positive cells by draft group, preserving first-sight (render) order. */
const groupCells = (cells: DeskPositiveCell[]): Map<string, DeskParsedGroup> => {
  const groups = new Map<string, DeskParsedGroup>();
  for (const cell of cells) {
    addToGroup(groups, cell);
  }
  return groups;
};

/** One group's units as sale line items, in catalog product order; we-owe is always 0 here. */
const toLineItems = (byProduct: Map<string, number>, products: DeskProduct[]): GqlShowAndSellSaleLineInput[] =>
  products.flatMap((product) => {
    const qty = byProduct.get(product.productId);
    return qty !== undefined && qty > 0 ? [{ productId: product.productId, immediateQty: qty, weOweQty: 0 }] : [];
  });

/** Builds one planned sale per group, resolving each entry's Other details via `detailsFor`. */
const buildEntries = (
  groups: Map<string, DeskParsedGroup>,
  products: DeskProduct[],
  detailsFor: (groupKey: string, paymentCode: string) => string | null,
): DeskSaleEntry[] => {
  const entries: DeskSaleEntry[] = [];
  for (const [groupKey, group] of groups) {
    entries.push({
      groupKey,
      paymentCode: group.paymentCode,
      otherDetails: detailsFor(groupKey, group.paymentCode),
      lineItems: toLineItems(group.byProduct, products),
    });
  }
  return entries;
};

/** The units entered per product across the draft. */
const sumByProduct = (cells: DeskPositiveCell[]): Record<string, number> => {
  const totals: Record<string, number> = {};
  for (const cell of cells) {
    totals[cell.productId] = (totals[cell.productId] ?? 0) + cell.qty;
  }
  return totals;
};

/** One product's unit price, or 0 when the product is not in the catalog. */
const centsFor = (products: DeskProduct[], productId: string): number => {
  const product = products.find((candidate) => candidate.productId === productId);
  return product === undefined ? 0 : product.priceCents;
};

/** The cents sum per payment code across the draft (rows sharing a code merge). */
const sumByMethod = (cells: DeskPositiveCell[], products: DeskProduct[]): Record<string, number> => {
  const totals: Record<string, number> = {};
  for (const cell of cells) {
    totals[cell.paymentCode] = (totals[cell.paymentCode] ?? 0) + cell.qty * centsFor(products, cell.productId);
  }
  return totals;
};

/** The numeric sum of one record's values. */
const sumValues = (record: Record<string, number>): number =>
  Object.values(record).reduce((sum, value) => sum + value, 0);

/** The live totals of the draft: per product, per method, grand total cents, and units. */
const totalsFor = (cells: DeskPositiveCell[], products: DeskProduct[]): DeskTotals => {
  const byProduct = sumByProduct(cells);
  const byMethod = sumByMethod(cells, products);
  return {
    totalsByProduct: byProduct,
    totalsByMethod: byMethod,
    grandTotalCents: sumValues(byMethod),
    totalUnits: sumValues(byProduct),
  };
};

/** One product's open-allocation remainingQty; a product with no entry has 0 remaining. */
const remainingFor = (remainingByProduct: Record<string, number>, productId: string): number => {
  const remaining = remainingByProduct[productId];
  return remaining === undefined ? 0 : remaining;
};

/** The aggregate-overflow refusal: the product, the units entered, and the allocation left. */
const allocationOverflowMessage = (productName: string, entered: number, remaining: number): string =>
  `${productName}: entered ${entered} ${entered === 1 ? 'unit' : 'units'} but only ${remaining} remain in the open allocation.`;

/** The first product whose batch-wide aggregate quantity exceeds its open allocation. */
const allocationOverflow = (
  totalsByProduct: Record<string, number>,
  remainingByProduct: Record<string, number>,
  products: DeskProduct[],
): string | null => {
  for (const product of products) {
    const entered = totalsByProduct[product.productId] ?? 0;
    const remaining = remainingFor(remainingByProduct, product.productId);
    if (entered > remaining) {
      return allocationOverflowMessage(product.productName, entered, remaining);
    }
  }
  return null;
};

/** The line-count refusal: the backend caps one sale at MAX_DESK_SALE_LINES lines. */
const saleLinesRefusal = (entries: DeskSaleEntry[]): string | null =>
  entries.some((entry) => entry.lineItems.length > MAX_DESK_SALE_LINES) ? DESK_SALE_LINES_EXCEEDED_MESSAGE : null;

/** The tally refusal: the single Other field must carry details when the Other column has units. */
const tallyOtherDetailsError = (entries: DeskSaleEntry[]): string | null => {
  const otherEntry = entries.find((entry) => entry.paymentCode === OTHER_PAYMENT_CODE);
  return otherEntry === undefined ? null : otherDetailsProblem(otherEntry.otherDetails ?? '');
};

/** The spreadsheet refusal: every Other row must carry its own non-blank details. */
const spreadsheetOtherDetailsError = (entries: DeskSaleEntry[]): string | null => {
  for (const entry of entries) {
    if (entry.paymentCode !== OTHER_PAYMENT_CODE) {
      continue;
    }
    const problem = otherDetailsProblem(entry.otherDetails ?? '');
    if (problem !== null) {
      return problem;
    }
  }
  return null;
};

/** The first non-null refusal, or null when the batch passes every gate. */
const firstRefusal = (refusals: (string | null)[]): string | null =>
  refusals.find((refusal) => refusal !== null) ?? null;

/** The plan inputs every cell source shares: the catalog, the allocations, and the gate. */
interface DeskPlanContext {
  products: DeskProduct[];
  remainingByProduct: Record<string, number>;
  checkAllocations: boolean;
}

/** The allocation refusal while the event is pre-finalized; post-finalized events bypass it. */
const allocationRefusal = (totals: DeskTotals, context: DeskPlanContext): string | null =>
  context.checkAllocations
    ? allocationOverflow(totals.totalsByProduct, context.remainingByProduct, context.products)
    : null;

/**
 * The shared plan pipeline: parse-validated cells -> positive cells -> groups ->
 * entries -> totals, with the first refusal of (invalid quantity, Other
 * details, sale line cap, allocation overflow, empty batch). `sales` keeps
 * the valid entries even under a refusal so the panel can render live
 * totals; the panel must gate submission on `error === null`.
 */
const planFromCells = (
  cells: DeskParsedCell[],
  context: DeskPlanContext,
  detailsFor: (groupKey: string, paymentCode: string) => string | null,
  otherDetailsError: (entries: DeskSaleEntry[]) => string | null,
): DeskSalesPlan => {
  const positive = positiveCells(cells);
  const entries = buildEntries(groupCells(positive), context.products, detailsFor);
  const totals = totalsFor(positive, context.products);
  const refusal = firstRefusal([
    invalidQuantityError(cells, context.products),
    otherDetailsError(entries),
    saleLinesRefusal(entries),
    allocationRefusal(totals, context),
    entries.length === 0 ? EMPTY_DESK_BATCH_MESSAGE : null,
  ]);
  return { sales: entries, ...totals, error: refusal };
};

/**
 * Plans the Tallied Totals batch: one walk-up sale per payment column (in
 * option order) that carries at least one unit. The single `otherDetails`
 * text serves the Other column; every other column submits null details.
 */
export const buildTalliedSalesPlan = (
  grid: DeskQuantityGrid,
  products: DeskProduct[],
  options: DeskPaymentOption[],
  otherDetails: string,
  remainingByProduct: Record<string, number>,
  checkAllocations: boolean,
): DeskSalesPlan =>
  planFromCells(
    parseTallyCells(grid, products, options),
    { products, remainingByProduct, checkAllocations },
    (_groupKey, paymentCode) => (paymentCode === OTHER_PAYMENT_CODE ? trimOrNull(otherDetails) : null),
    tallyOtherDetailsError,
  );

/** The spreadsheet details resolver: the row's own trimmed Other details, null elsewhere. */
const spreadsheetDetailsFor = (rows: DeskSpreadsheetRowDraft[]) =>
  (groupKey: string, paymentCode: string): string | null => {
    const row = rows.find((candidate) => candidate.rowId === groupKey);
    if (row === undefined || paymentCode !== OTHER_PAYMENT_CODE) {
      return null;
    }
    return trimOrNull(row.otherDetails);
  };

/**
 * Plans the Spreadsheet Entry batch: one walk-up sale per non-empty row (in
 * row order), even when two rows share a payment code. Each row's Other
 * details are validated independently.
 */
export const buildSpreadsheetSalesPlan = (
  rows: DeskSpreadsheetRowDraft[],
  products: DeskProduct[],
  remainingByProduct: Record<string, number>,
  checkAllocations: boolean,
): DeskSalesPlan =>
  planFromCells(
    parseSpreadsheetCells(rows, products),
    { products, remainingByProduct, checkAllocations },
    spreadsheetDetailsFor(rows),
    spreadsheetOtherDetailsError,
  );
