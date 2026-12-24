import { canReverse, fulfillmentSourceLabel, productLabel, unfulfilledQuantity } from '../lib/inventory';
import type { ParticipantFulfillmentRow, UnitOrderRow } from '../lib/inventory';
import { formatDisplayDate } from '../lib/date-utils';
import { PHONE_ERROR_MESSAGE, isValidPhoneNumber } from '../lib/orderEntry';
import type { AddressInput, ValidationResult } from '../lib/orderEntry';
import { MAX_QUANTITY } from '../lib/inventory';
import type { OrderFormState } from '../hooks/useOrderForm';
import type { GqlGetUnitCampaignCatalogQuery, GqlMembershipStatus, GqlOrderFulfillmentFieldsFragment } from '../types/graphql-generated';

export type CatalogProduct = NonNullable<GqlGetUnitCampaignCatalogQuery['unitCampaignCatalog']>['products'][number];

export type OrderLine = UnitOrderRow['lineItems'][number];

export type ProductNames = ReadonlyMap<string, string>;

export interface ScoutCampaign {
  campaignId: string;
  profileId: string;
  scoutName: string;
  campaignName: string;
  scoutCampaignCatalogId?: string | null;
  status: GqlMembershipStatus;
}

export const ORDER_NOTE =
  'A door-to-door sale consumes the stock this Scout is holding first. What it cannot consume is not an error: it stays unfulfilled on the line until Unit stock or a direct Council supply covers it.';

const CATALOG_MISMATCH_NOTE =
  "This Scout Campaign uses a different catalog than this campaign's stock, so sales recorded here cannot draw from it. The Scout's campaign must use this campaign's catalog to fulfill from this stock.";

const REMOVED_ROSTER_NOTE =
  'This Scout has been removed from the roster, so the stock they hold can no longer be sold through this Unit Campaign.';

function catalogsDiffer(scoutCatalogId: string | null | undefined, unitCatalogId: string): boolean {
  return scoutCatalogId !== null && scoutCatalogId !== undefined && scoutCatalogId !== unitCatalogId;
}

export function saleOffer(
  campaign: ScoutCampaign | undefined,
  unitCatalogId: string | undefined,
): { available: boolean; note: string } {
  if (!campaign || unitCatalogId === undefined) return { available: false, note: '' };
  if (campaign.status !== 'ACTIVE') return { available: false, note: REMOVED_ROSTER_NOTE };
  if (catalogsDiffer(campaign.scoutCampaignCatalogId, unitCatalogId)) {
    return { available: false, note: CATALOG_MISMATCH_NOTE };
  }
  return { available: true, note: '' };
}

export function currentOrder(orders: readonly UnitOrderRow[], orderId: string, fallback: UnitOrderRow): UnitOrderRow {
  return orders.find((order) => order.orderId === orderId) ?? fallback;
}

export function campaignOf(campaigns: readonly ScoutCampaign[], campaignId: string): ScoutCampaign {
  return campaigns.find((campaign) => campaign.campaignId === campaignId) as ScoutCampaign;
}

export type PendingAction =
  | { kind: 'sale' }
  | { kind: 'fulfill'; order: UnitOrderRow; line: OrderLine; version: number }
  | { kind: 'history'; orderId: string; order: UnitOrderRow };

export function lineIdentity(order: UnitOrderRow, line: OrderLine): string {
  return line.lineItemId ?? `${order.orderId}#${line.productId}`;
}

export function noFulfillLabel(line: OrderLine, version: number | null): string {
  if (!line.lineItemId) return 'Older order line; cannot be fulfilled individually';
  if (version === null) return 'Individual fulfillment is not available for this order';
  return 'Nothing owed';
}

export function orderFulfillmentSummary(order: UnitOrderRow): string {
  const ordered = order.lineItems.reduce((sum, line) => sum + line.quantity, 0);
  const fulfilled = order.lineItems.reduce((sum, line) => sum + (line.fulfilledQuantity ?? 0), 0);
  const owed = order.lineItems.reduce((sum, line) => sum + unfulfilledQuantity(line.quantity, line.fulfilledQuantity), 0);
  if (ordered === 0) return 'No items';
  if (owed === 0) return `Fulfilled (${fulfilled}/${ordered})`;
  return `${fulfilled} of ${ordered} fulfilled`;
}

export function formatOrderDate(orderDate: string): string {
  return formatDisplayDate(orderDate) || orderDate;
}

export function localToday(): string {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export interface SaleDraft {
  customerName: string;
  customerPhone: string | null;
  customerAddress: AddressInput | null;
  notes: string | null;
  orderDate: string;
  paymentMethod: string;
  lineItems: { productId: string; quantity: number }[];
}

export function custodySaleInput(campaign: ScoutCampaign, orderDraft: SaleDraft) {
  return {
    profileId: campaign.profileId,
    campaignId: campaign.campaignId,
    customerName: orderDraft.customerName,
    ...(orderDraft.customerPhone ? { customerPhone: orderDraft.customerPhone } : {}),
    ...(orderDraft.customerAddress ? { customerAddress: orderDraft.customerAddress } : {}),
    ...(orderDraft.notes ? { notes: orderDraft.notes } : {}),
    orderDate: orderDraft.orderDate,
    paymentMethod: orderDraft.paymentMethod,
    lineItems: orderDraft.lineItems,
    fulfillmentMode: 'CONSUME_SCOUT_CUSTODY',
  };
}

export function saleHeaderError(formState: OrderFormState): string | null {
  if (!formState.customerName.trim()) return 'Enter the customer name.';
  if (!isValidPhoneNumber(formState.customerPhone)) return PHONE_ERROR_MESSAGE;
  if (!formState.paymentMethod.trim()) return 'Enter how the customer paid.';
  return null;
}

export function saleDraftError(formState: OrderFormState, orderDate: string, validation: ValidationResult): string | null {
  if (!orderDate.trim()) return 'Enter the order date.';
  if (Number.isNaN(new Date(`${orderDate}T00:00:00Z`).getTime())) return 'Enter the order date as YYYY-MM-DD.';
  return saleLineError(formState.lineItems, validation);
}

function saleLineError(lineItems: OrderFormState['lineItems'], validation: ValidationResult): string | null {
  if (lineItems.some((item) => item.productId && item.quantity <= 0))
    return `Enter a whole number quantity between 1 and ${MAX_QUANTITY.toLocaleString('en-US')}.`;
  if (!validation.isValid) return 'Add at least one product line with a quantity above zero.';
  if (validation.validLineItems.length !== lineItems.length)
    return 'Choose a product and quantity for every line, or remove the empty line.';
  return null;
}

export function participantRowLabel(names: ProductNames, record: ParticipantFulfillmentRow): string {
  const kind = record.recordType === 'REVERSAL' ? 'Reversal' : 'Fulfilled';
  return `${kind} · ${productLabel(names, record.productId)} · ${record.quantity} · ${fulfillmentSourceLabel(record.source)}`;
}

const READING_ORDER_LABEL = 'Reading the Order again before the next reversal';

function reversalLabel(record: Pick<GqlOrderFulfillmentFieldsFragment, 'recordType'>, version: number | null): string {
  if (record.recordType === 'REVERSAL') return 'Reversal record';
  if (version === null) return 'Reversals are not available for this order';
  return 'Already reversed';
}

export function reversalControl(
  record: GqlOrderFulfillmentFieldsFragment,
  reversed: ReadonlySet<string>,
  version: number | null,
  refreshing: boolean,
): { reversible: boolean; stateLabel: string } {
  if (!canReverse(record, reversed) || version === null) {
    return { reversible: false, stateLabel: reversalLabel(record, version) };
  }
  if (refreshing) return { reversible: false, stateLabel: READING_ORDER_LABEL };
  return { reversible: true, stateLabel: '' };
}
