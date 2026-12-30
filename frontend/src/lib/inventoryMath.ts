/**
 * Pure helpers for the Show & Sell inventory & fulfillment UI (slice 3).
 *
 * Zero React/Apollo dependencies: every function takes plain data shaped
 * like the `Gql*` fragments in `lib/inventoryGraphql.ts` and returns plain
 * data, so `tests/lib/inventoryMath.test.ts` can cover the arithmetic and
 * grouping without a GraphQL runtime. The input interfaces are structural
 * subsets of the schema types, so the generated fragment types assign to
 * them without casts.
 */

/** The council-need quantities one ledger position carries (see `InventoryPosition`). */
export interface CouncilNeedPosition {
  physicalStockCouncilNeed: number;
  afterAssignmentsCouncilNeed: number;
}

/** The basis a unit uses to determine its council need (see `CouncilNeedBasis`). */
export type CouncilNeedBasis = 'PHYSICAL_STOCK' | 'AFTER_ASSIGNMENTS';

/**
 * The two council-need readings, primary first per the unit's basis: the
 * basis's own reading is the primary highlight, the other reading the
 * secondary one. Labels match the unit settings' Council Need Basis options.
 */
export interface CouncilNeedsSummary {
  primaryLabel: string;
  primaryQty: number;
  secondaryLabel: string;
  secondaryQty: number;
}

const PHYSICAL_STOCK_LABEL = 'Physical Stock';
const AFTER_ASSIGNMENTS_LABEL = 'After Assignments';

/**
 * Summarizes a position's council need for the unit's basis: the basis's
 * reading becomes the primary highlight and the other reading the secondary.
 */
export function getCouncilNeedsSummary(
  position: CouncilNeedPosition,
  basis: CouncilNeedBasis,
): CouncilNeedsSummary {
  const physical = { label: PHYSICAL_STOCK_LABEL, qty: position.physicalStockCouncilNeed };
  const afterAssignments = { label: AFTER_ASSIGNMENTS_LABEL, qty: position.afterAssignmentsCouncilNeed };
  const primary = basis === 'PHYSICAL_STOCK' ? physical : afterAssignments;
  const secondary = basis === 'PHYSICAL_STOCK' ? afterAssignments : physical;
  return {
    primaryLabel: primary.label,
    primaryQty: primary.qty,
    secondaryLabel: secondary.label,
    secondaryQty: secondary.qty,
  };
}

/** One order line's quantities (see `LineItem` / `UnitOrderLine`). */
export interface OrderLineQty {
  quantity: number;
  fulfilledQuantity?: number | null;
}

/** Units of a line still to fulfill; an absent or null `fulfilledQuantity` counts as 0. */
export function getLineRemainingQty(line: OrderLineQty): number {
  return Math.max(0, line.quantity - (line.fulfilledQuantity ?? 0));
}

/** One fulfillment record's reversal linkage (see `OrderFulfillment`). */
export interface FulfillmentRecord {
  fulfillmentId: string;
  recordType: 'FULFILLMENT' | 'REVERSAL';
  reversalOfFulfillmentId?: string | null;
}

/** True when a REVERSAL record in `fulfillments` reverses `fulfillmentId`. */
export function isFulfillmentReversed(fulfillmentId: string, fulfillments: FulfillmentRecord[]): boolean {
  return fulfillments.some(
    (record) =>
      record.recordType === 'REVERSAL' && record.reversalOfFulfillmentId === fulfillmentId,
  );
}

/** One scout's custody balance row (see `ScoutCustodyBalance`). */
export interface ScoutCustodyRow {
  profileId: string;
  sellerName: string | null;
  campaignId: string;
  productId: string;
  productName: string;
  withScoutQty: number;
  version: number;
}

/** Custody balances grouped per scout profile, carrying the group's stock total. */
export interface ScoutCustodyGroup {
  profileId: string;
  sellerName: string | null;
  campaignId: string;
  totalQty: number;
  items: ScoutCustodyRow[];
}

/**
 * Groups custody balances by `profileId`, preserving first-seen order. Each
 * group carries the scout's display name and campaign from its first balance
 * (balances for one profile on one campaign share them) and the sum of the
 * stock the scout holds in custody.
 */
export function groupCustodyByScout(balances: ScoutCustodyRow[]): ScoutCustodyGroup[] {
  const groups = new Map<string, ScoutCustodyGroup>();
  for (const balance of balances) {
    const existing = groups.get(balance.profileId);
    if (existing === undefined) {
      groups.set(balance.profileId, {
        profileId: balance.profileId,
        sellerName: balance.sellerName,
        campaignId: balance.campaignId,
        totalQty: balance.withScoutQty,
        items: [balance],
      });
    } else {
      existing.items.push(balance);
      existing.totalQty += balance.withScoutQty;
    }
  }
  return Array.from(groups.values());
}

/** One product line of a `returnStockFromScout` request (see `ReturnStockItemInput`). */
export interface ReturnStockItem {
  productId: string;
  quantity: number;
  expectedCustodyVersion: number;
}

/** The validated return batch, or the reason it cannot be submitted. */
export interface ReturnStockDraftResult {
  items: ReturnStockItem[];
  error: string | null;
}

/** Maximum products per scout-return batch (matches the backend ledger cap). */
export const MAX_RETURN_PRODUCTS = 29;

/** Parses a typed draft quantity; null unless it is a positive whole number. */
function parseDraftQuantity(raw: string): number | null {
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const qty = Number(trimmed);
  return qty > 0 ? qty : null;
}

/**
 * Builds one return item from a draft quantity — or, when the line is not
 * returnable, the reason why: not a strictly positive whole number, no
 * custody balance for the product, or more than the scout holds in custody.
 */
function buildReturnLine(productId: string, raw: string, balances: ScoutCustodyRow[]): ReturnStockItem | string {
  const quantity = parseDraftQuantity(raw);
  if (quantity === null) {
    return `Enter a positive whole number for product ${productId}.`;
  }
  const balance = balances.find((row) => row.productId === productId);
  if (balance === undefined) {
    return `No custody balance found for product ${productId}.`;
  }
  if (quantity > balance.withScoutQty) {
    return `Cannot return ${quantity} of product ${productId}: only ${balance.withScoutQty} in custody.`;
  }
  return { productId, quantity, expectedCustodyVersion: balance.version };
}

/**
 * Converts a product-id-to-typed-quantity draft map into `returnStockFromScout`
 * item lines, each carrying the custody balance version it was drafted
 * against. Entries whose field was left blank are dropped (they are not part
 * of the batch); the first entry that is not returnable rejects the whole
 * batch with a clean error instead of submitting partial items.
 */
export function buildReturnStockItems(
  draftQuantities: Record<string, string>,
  balances: ScoutCustodyRow[],
): ReturnStockDraftResult {
  const items: ReturnStockItem[] = [];
  for (const [productId, raw] of Object.entries(draftQuantities)) {
    if (raw.trim() === '') {
      continue;
    }
    const line = buildReturnLine(productId, raw, balances);
    if (typeof line === 'string') {
      return { items: [], error: line };
    }
    items.push(line);
  }
  if (items.length > MAX_RETURN_PRODUCTS) {
    return { items: [], error: `A return batch is limited to ${MAX_RETURN_PRODUCTS} products.` };
  }
  return { items, error: null };
}

/** Maximum units one product may carry in a receipt batch (matches the backend ledger cap). */
export const MAX_RECEIPT_QTY = 100_000;

/** Maximum products per receipt batch (matches the backend ledger cap). */
export const MAX_RECEIPT_PRODUCTS = 45;

/** Maximum products per scout-issue batch (matches the backend ledger cap). */
export const MAX_ISSUE_PRODUCTS = 29;

/** One product row of a batch receipt draft (see `RecordInventoryReceiptsInput`). */
export interface ReceiptBatchProduct {
  productId: string;
  productName: string;
}

/** One product line of a `recordInventoryReceipts` request (see `RecordInventoryReceiptItemInput`). */
export interface ReceiptBatchItem {
  productId: string;
  quantity: number;
}

/** The validated receipt batch, its live unit total, or the reason it cannot be submitted. */
export interface ReceiptBatchDraftResult {
  items: ReceiptBatchItem[];
  totalUnits: number;
  error: string | null;
}

/** One product row of a batch scout-issue draft (see `IssueStockBatchToScoutInput`). */
export interface IssueBatchProduct {
  productId: string;
  productName: string;
  /** Unassigned kernel stock available to issue; omitted when unknown. */
  availableQty?: number;
}

/** One product line of a `issueStockBatchToScout` request (see `IssueStockBatchItemInput`). */
export interface IssueBatchItem {
  productId: string;
  quantity: number;
}

/** The validated issue batch, its live unit total, or the reason it cannot be submitted. */
export interface IssueBatchDraftResult {
  items: IssueBatchItem[];
  totalUnits: number;
  error: string | null;
}

/**
 * Parses one batch draft quantity into its three outcomes: `undefined` when
 * the field is blank or exactly zero (the row is skipped, not an error — a
 * user may clear a row or type 0 to leave it out of the batch), `null` when
 * the input is not a whole number (rejects the whole batch), or the quantity
 * itself.
 */
function parseBatchQuantity(raw: string | undefined): number | null | undefined {
  const trimmed = (raw ?? '').trim();
  if (trimmed === '') {
    return undefined;
  }
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  const quantity = Number(trimmed);
  return quantity === 0 ? undefined : quantity;
}

/** Sums the unit quantities of a validated batch. */
function sumBatchUnits(items: { quantity: number }[]): number {
  return items.reduce((total, item) => total + item.quantity, 0);
}

/** Applies the receipt batch product cap, then reports the validated batch. */
function finalizeReceiptBatch(items: ReceiptBatchItem[]): ReceiptBatchDraftResult {
  if (items.length > MAX_RECEIPT_PRODUCTS) {
    return { items: [], totalUnits: 0, error: `A receipt batch is limited to ${MAX_RECEIPT_PRODUCTS} products.` };
  }
  return { items, totalUnits: sumBatchUnits(items), error: null };
}

/**
 * Converts a product-id-to-typed-quantity draft map into `recordInventoryReceipts`
 * item lines. Rows iterate the product table in order (so the batch matches
 * the on-screen order); blank or exactly-zero rows are skipped; the first
 * row that is not a whole number or exceeds `MAX_RECEIPT_QTY` rejects the
 * whole batch with a clean error instead of submitting partial items. An all-
 * blank draft yields an empty, error-free batch so the dialog can show live
 * totals while typing and gate submission itself.
 */
export function buildReceiptBatchItems(
  draftQuantities: Record<string, string>,
  products: ReceiptBatchProduct[],
): ReceiptBatchDraftResult {
  const items: ReceiptBatchItem[] = [];
  for (const product of products) {
    const quantity = parseBatchQuantity(draftQuantities[product.productId]);
    if (quantity === undefined) {
      continue;
    }
    if (quantity === null) {
      return { items: [], totalUnits: 0, error: `Enter a whole number for ${product.productName}.` };
    }
    if (quantity > MAX_RECEIPT_QTY) {
      return {
        items: [],
        totalUnits: 0,
        error: `Quantity for ${product.productName} cannot exceed ${MAX_RECEIPT_QTY.toLocaleString('en-US')}.`,
      };
    }
    items.push({ productId: product.productId, quantity });
  }
  return finalizeReceiptBatch(items);
}

/** The over-availability error for one issue line, or null when the line is issuable. */
function issueAvailabilityError(product: IssueBatchProduct, quantity: number): string | null {
  if (product.availableQty === undefined) {
    return null;
  }
  if (quantity > product.availableQty) {
    return `Cannot issue ${quantity} of ${product.productName}: only ${product.availableQty} available.`;
  }
  return null;
}

/** Applies the issue batch product cap, then reports the validated batch. */
function finalizeIssueBatch(items: IssueBatchItem[]): IssueBatchDraftResult {
  if (items.length > MAX_ISSUE_PRODUCTS) {
    return { items: [], totalUnits: 0, error: `An issue batch is limited to ${MAX_ISSUE_PRODUCTS} products.` };
  }
  return { items, totalUnits: sumBatchUnits(items), error: null };
}

/**
 * Converts a product-id-to-typed-quantity draft map into `issueStockBatchToScout`
 * item lines. Rows iterate the product table in order; blank or exactly-zero
 * rows are skipped; the first row that is not a whole number, or that exceeds
 * the product's unassigned kernel stock when `availableQty` is known, rejects
 * the whole batch. An all-blank draft yields an empty, error-free batch (same
 * convention as `buildReceiptBatchItems`).
 */
export function buildIssueBatchItems(
  draftQuantities: Record<string, string>,
  products: IssueBatchProduct[],
): IssueBatchDraftResult {
  const items: IssueBatchItem[] = [];
  for (const product of products) {
    const quantity = parseBatchQuantity(draftQuantities[product.productId]);
    if (quantity === undefined) {
      continue;
    }
    if (quantity === null) {
      return { items: [], totalUnits: 0, error: `Enter a whole number for ${product.productName}.` };
    }
    const availabilityError = issueAvailabilityError(product, quantity);
    if (availabilityError !== null) {
      return { items: [], totalUnits: 0, error: availabilityError };
    }
    items.push({ productId: product.productId, quantity });
  }
  return finalizeIssueBatch(items);
}

/** The signed stock deltas one ledger movement carries (see `InventoryMovement`). */
export interface MovementDeltas {
  physicalDelta: number;
  soldInPossessionDelta: number;
  councilOnOrderDelta: number;
  custodyDelta: number;
}

/** Renders one signed delta as `Label ±N`, or null when the delta is zero. */
function formatDeltaPart(label: string, delta: number): string | null {
  if (delta === 0) {
    return null;
  }
  return `${label} ${delta > 0 ? '+' : ''}${delta}`;
}

/**
 * A concise human-readable summary of a movement's non-zero stock deltas,
 * e.g. `Physical +4, On Order -1, Custody +2`. All-zero deltas summarize as
 * `No stock changes`.
 */
export function formatMovementDelta(movement: MovementDeltas): string {
  const parts = [
    formatDeltaPart('Physical', movement.physicalDelta),
    formatDeltaPart('In Possession', movement.soldInPossessionDelta),
    formatDeltaPart('On Order', movement.councilOnOrderDelta),
    formatDeltaPart('Custody', movement.custodyDelta),
  ].filter((part): part is string => part !== null);
  return parts.length === 0 ? 'No stock changes' : parts.join(', ');
}
