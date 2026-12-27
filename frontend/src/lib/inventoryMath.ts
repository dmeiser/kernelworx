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
