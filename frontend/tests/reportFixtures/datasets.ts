
import type {
  GqlAdminOrderLineFact,
  GqlAllocationStatus,
  GqlCalendarInviteData,
  GqlParticipantCreditState,
  GqlParticipantOrderLineFact,
  GqlParticipantPendingAllocation,
  GqlParticipantSalesCredit,
  GqlScoutSalesAllocation,
  GqlShowAndSellAllocation,
} from '../../src/types/graphql-generated';
import type { ReportConnection, ReportPageFetcher } from '../../src/lib/reportLoader';
import type { PrintEventIdentity } from '../../src/lib/printDocuments';

export const FIXTURE_SCOPE = {
  unitId: 'UNIT#pack-3149-fixture',
  unitDisplayName: 'Pack 3149 Fixture',
  unitCampaignId: 'UNITCAMP#fall-2026-fixture',
  unitCampaignName: 'Fall Popcorn 2026 Fixture',
  showAndSellId: 'SSE#library-fixture',
  otherShowAndSellId: 'SSE#market-fixture',
  scoutCampaignId: 'CAMPAIGN#scout-camp-fixture',
  timezone: 'America/Denver',
} as const;

export const FIXTURE_SCOUTS = [
  { profileId: 'PROFILE#scout-a-fixture', sellerName: 'Scout A Fixture', phone: '303-555-0142' },
  { profileId: 'PROFILE#scout-b-fixture', sellerName: 'Scout B Fixture', phone: '720-555-0177' },
] as const;

export function adminOrderLine(index: number, overrides: Partial<GqlAdminOrderLineFact> = {}): GqlAdminOrderLineFact {
  const scout = FIXTURE_SCOUTS[index % FIXTURE_SCOUTS.length];
  return {
    __typename: 'AdminOrderLineFact',
    orderId: `ORDER#line-${String(index).padStart(3, '0')}-fixture`,
    campaignId: FIXTURE_SCOPE.scoutCampaignId,
    profileId: scout.profileId,
    unitId: FIXTURE_SCOPE.unitId,
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    customerName: `Customer ${String(index).padStart(3, '0')} Fixture`,
    customerPhone: scout.phone,
    customerAddress: {
      __typename: 'Address',
      street: `${100 + index} Example Ave`,
      city: 'Aurora',
      state: 'CO',
      zipCode: '80010',
    },
    productId: 'PRODUCT#quart-fixture',
    productName: 'Quart Jar',
    lineItemId: `LINE#line-${String(index).padStart(3, '0')}-fixture`,
    quantity: 1 + (index % 3),
    fulfilledQuantity: index % 2,
    pricePerUnitCents: 600,
    subtotalCents: 600 * (1 + (index % 3)),
    orderTotalCents: 600 * (1 + (index % 3)),
    paymentMethod: 'Cash',
    orderDate: moment(2026, 11, 14, 18, 0, index),
    fulfillmentVersion: 1,
    ...overrides,
  };
}

export function adminOrderLines(count: number): GqlAdminOrderLineFact[] {
  return Array.from({ length: count }, (_unused, index) => adminOrderLine(index));
}

export function participantOrderLines(count: number): GqlParticipantOrderLineFact[] {
  return adminOrderLines(count).map((row) => ({
    __typename: 'ParticipantOrderLineFact' as const,
    orderId: row.orderId,
    campaignId: row.campaignId,
    profileId: row.profileId,
    unitId: row.unitId ?? null,
    unitCampaignId: row.unitCampaignId ?? null,
    productId: row.productId,
    productName: row.productName,
    lineItemId: row.lineItemId ?? null,
    quantity: row.quantity,
    fulfilledQuantity: row.fulfilledQuantity,
    pricePerUnitCents: row.pricePerUnitCents,
    subtotalCents: row.subtotalCents,
    orderTotalCents: row.orderTotalCents,
    orderDate: row.orderDate,
    fulfillmentVersion: row.fulfillmentVersion,
  }));
}

export function inventoryAllocation(
  showAndSellId: string,
  productId: string,
  quantities: { allocated: number; sold?: number; released?: number; status?: GqlAllocationStatus; version?: number },
): GqlShowAndSellAllocation {
  const sold = quantities.sold ?? 0;
  const released = quantities.released ?? 0;
  return {
    __typename: 'ShowAndSellAllocation',
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    productId,
    showAndSellId,
    startAt: '2026-11-14T13:00:00.000Z',
    endAt: '2026-11-14T16:30:00.000Z',
    status: quantities.status ?? 'OPEN',
    allocatedQty: quantities.allocated,
    soldQty: sold,
    releasedQty: released,
    remainingQty: quantities.allocated - sold - released,
    version: quantities.version ?? 1,
    createdAt: '2026-11-10T12:00:00.000Z',
    updatedAt: '2026-11-13T09:00:00.000Z',
  };
}

export function councilNeedsAllocations(): GqlShowAndSellAllocation[] {
  return [
    inventoryAllocation(FIXTURE_SCOPE.showAndSellId, 'PRODUCT#quart-fixture', { allocated: 4 }),
    inventoryAllocation(FIXTURE_SCOPE.otherShowAndSellId, 'PRODUCT#quart-fixture', { allocated: 4 }),
  ];
}

export function adminCreditRows(): GqlScoutSalesAllocation[] {
  return FIXTURE_SCOUTS.map((scout, index) => ({
    __typename: 'ScoutSalesAllocation' as const,
    allocationId: `ALLOC#fin-first-${index}-fixture`,
    finalizationId: 'FIN#library-first-fixture',
    versionNumber: 1,
    showAndSellId: FIXTURE_SCOPE.showAndSellId,
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    campaignId: FIXTURE_SCOPE.scoutCampaignId,
    profileId: scout.profileId,
    actualMinutes: 120 + index * 30,
    baseAmountCents: 1500 + index * 250,
    roundingCreditCents: index,
    amountCents: 1500 + index * 250 + index,
    status: 'APPROVED',
    createdAt: '2026-11-15T02:00:00.000Z',
    updatedAt: '2026-11-15T02:00:00.000Z',
  }));
}

export function participantCreditRows(
  creditState: GqlParticipantCreditState = 'APPROVED',
): GqlParticipantSalesCredit[] {
  return adminCreditRows().map((row) => ({
    __typename: 'ParticipantSalesCredit' as const,
    showAndSellId: row.showAndSellId,
    unitCampaignId: row.unitCampaignId,
    campaignId: row.campaignId,
    profileId: row.profileId,
    actualMinutes: row.actualMinutes,
    amountCents: row.amountCents,
    creditState,
    eventVersion: 4,
    updatedAt: row.updatedAt,
  }));
}

export function pendingAllocationRows(): GqlParticipantPendingAllocation[] {
  return FIXTURE_SCOUTS.map((scout, index) => ({
    __typename: 'ParticipantPendingAllocation' as const,
    showAndSellId: FIXTURE_SCOPE.showAndSellId,
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    campaignId: FIXTURE_SCOPE.scoutCampaignId,
    profileId: scout.profileId,
    pendingAmountCents: 1500 + index * 250,
    eventVersion: 7,
    computedAt: '2026-11-16T04:00:00.000Z',
  }));
}

export const FORMULA_INJECTION_VALUES: readonly string[] = [
  '=1+1',
  '+1+1',
  '-2+3',
  '@SUM(A1:A2)',
  '\t=cmd|"/C calc"!',
  '\r=1+1',
  '=HYPERLINK("http://example.invalid","click")',
];

export const UNICODE_VALUES: readonly string[] = [
  'Café',
  'cafe\u0301',
  '\u05DC\u05B6\u05DB \u05E9\u05B8\u05DC\u05D5\u05DD',
  '\u6771\u4EAC \u30DD\u30B3\u30B3\u30FC\u30F3',
  '\u2014 em dash \u00A0 kept',
  '\uD83D\uDFE2\uFE0F badge',
  'null\u0000byte',
];

export function noSalesEvent(): PrintEventIdentity {
  return {
    unitId: FIXTURE_SCOPE.unitId,
    unitDisplayName: FIXTURE_SCOPE.unitDisplayName,
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    unitCampaignName: FIXTURE_SCOPE.unitCampaignName,
    showAndSellId: FIXTURE_SCOPE.showAndSellId,
    locationName: 'Library on Main',
    address: '123 Example Ave, Aurora, CO',
    startAt: '2026-11-14T13:00:00.000Z',
    endAt: '2026-11-14T16:30:00.000Z',
    timezone: FIXTURE_SCOPE.timezone,
    splitMethod: 'TIME_WORKED' as const,
    weOweEnabled: true,
  };
}

export function denverDstInvites(): GqlCalendarInviteData[] {
  return [
    invite('slot-dst-spring', '2026-03-08T08:30:00.000Z', '2026-03-08T10:30:00.000Z', 'Spring Fixture'),
    invite('slot-dst-fall', '2026-11-01T07:00:00.000Z', '2026-11-01T09:00:00.000Z', 'Fall Fixture'),
  ];
}

export function invite(
  slotId: string,
  slotStartAt: string,
  slotEndAt: string,
  slotLabel: string | null = 'Morning door',
  overrides: Partial<GqlCalendarInviteData> = {},
): GqlCalendarInviteData {
  return {
    __typename: 'CalendarInviteData',
    unitId: FIXTURE_SCOPE.unitId,
    unitDisplayName: FIXTURE_SCOPE.unitDisplayName,
    unitCampaignId: FIXTURE_SCOPE.unitCampaignId,
    unitCampaignName: FIXTURE_SCOPE.unitCampaignName,
    showAndSellId: FIXTURE_SCOPE.showAndSellId,
    slotId,
    profileId: FIXTURE_SCOUTS[0].profileId,
    slotLabel,
    locationName: 'Library on Main',
    address: '123 Example Ave, Aurora, CO',
    timezone: FIXTURE_SCOPE.timezone,
    slotStartAt,
    slotEndAt,
    ...overrides,
  };
}

export const QR_IMAGE_DATA_URL =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

export function qrImageResponder(outcome: 'ok' | 'expired' | 'denied' | 'offline' = 'ok'): typeof fetch {
  return async () => {
    if (outcome === 'offline') throw new TypeError('Failed to fetch');
    if (outcome === 'expired') return new Response('', { status: 404 });
    if (outcome === 'denied') return new Response('', { status: 403 });
    return new Response(qrImageBytes(), {
      status: 200,
      headers: { 'content-type': 'image/png' },
    });
  };
}

function qrImageBytes(): Uint8Array<ArrayBuffer> {
  const decoded = atob(QR_IMAGE_DATA_URL.split(',')[1]);
  const bytes = new Uint8Array(decoded.length);
  for (let index = 0; index < decoded.length; index += 1) bytes[index] = decoded.charCodeAt(index);
  return bytes;
}

function connection<T>(items: readonly T[], endCursor: string | null, hasNextPage: boolean): ReportConnection<T> {
  return { items: [...items], pageInfo: { endCursor, hasNextPage } };
}

export function pagedFetcher<T>(rows: readonly T[]): ReportPageFetcher<T> {
  const issued = new Set<string>();
  return async (cursor, limit) => {
    requireIssued(issued, cursor);
    const start = cursor === null ? 0 : Number(cursor.slice(1));
    const window = rows.slice(start, start + limit);
    const end = start + window.length;
    const next = end < rows.length ? `p${end}` : null;
    if (next !== null) issued.add(next);
    return connection(window, next, next !== null);
  };
}

function requireIssued(issued: ReadonlySet<string>, cursor: string | null): void {
  if (cursor !== null && !issued.has(cursor)) {
    throw new Error(`pagedFetcher: unexpected cursor ${String(cursor)}`);
  }
}

export function forgedCursorFetcher<T>(
  rows: readonly T[],
  forge: (firstCursor: string) => string,
): ReportPageFetcher<T> {
  const inner = pagedFetcher(rows);
  let firstCursor = '';
  return async (cursor, requested) => {
    if (cursor === null) {
      const first = await inner(null, requested);
      firstCursor = first?.pageInfo?.endCursor ?? '';
      return first;
    }
    return inner(forge(firstCursor), requested);
  };
}

export function forbiddenPageFetcher<T>(
  rows: readonly T[],
  afterPages: number,
  message = 'not authorized',
): ReportPageFetcher<T> {
  const inner = pagedFetcher(rows);
  let served = 0;
  return async (cursor, limit) => {
    if (served >= afterPages) throw new Error(message);
    served += 1;
    return inner(cursor, limit);
  };
}

export function missingCursorFetcher<T>(rows: readonly T[], limit: number): ReportPageFetcher<T> {
  return async () => connection(rows.slice(0, limit), null, true);
}

export function repeatingPageFetcher<T>(rows: readonly T[], limit: number): ReportPageFetcher<T> {
  return async () => connection(rows.slice(0, limit), 'p0', true);
}

export function versionMismatchOrderLines(versions: readonly number[]): GqlAdminOrderLineFact[] {
  return versions.map((version, index) =>
    adminOrderLine(0, {
      orderId: 'ORDER#line-000-fixture',
      lineItemId: `LINE#stale-${String(index)}-fixture`,
      fulfillmentVersion: version,
    }),
  );
}

function moment(year: number, month: number, day: number, hour: number, minute: number, minutesBack: number): string {
  const stamp = new Date(Date.UTC(year, month - 1, day, hour, minute));
  stamp.setUTCMinutes(stamp.getUTCMinutes() - minutesBack);
  return `${stamp.toISOString().slice(0, 19)}.${String(stamp.getUTCMilliseconds()).padStart(3, '0')}Z`;
}
