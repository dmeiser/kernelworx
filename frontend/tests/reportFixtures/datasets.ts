/**
 * Synthetic reporting datasets (delivery checklist §7.4.7).
 *
 * The reporting UI (§7.4.1-3), the loaders (§7.1), the assemblers (§7.2) and the
 * artifact writers (§7.3) all need the same handful of datasets, and each of them
 * needs the awkward one: a walk that spans pages, a finalization that is historical
 * rather than current, a value that a spreadsheet would evaluate, text outside the
 * Latin alphabet, an event nobody sold anything at, a slot that crosses a Denver
 * daylight-saving boundary, a page that comes back forbidden, and rows whose
 * versions no longer agree with the picture the report was assembled against.
 * Written inline in each suite those shapes drift apart, and a report suite that
 * disagrees with a loader suite about what "multi-page" means proves nothing.
 *
 * Nothing here is a real person's record. Every name, phone number, address, email
 * and id is invented; email-ish values use the reserved `example` domains
 * (RFC 2606); phone numbers use the reserved 555 exchange; and the one image is a
 * generated 1×1 PNG rather than a photograph. `reportFixtureHygiene.test.ts`
 * re-checks that claim against the committed bytes, so a fixture that later grows a
 * real customer record or a credential fails CI instead of shipping.
 */

import type {
  GqlAdminOrderLineFact,
  GqlAllocationStatus,
  GqlCalendarInviteData,
  GqlParticipantOrderLineFact,
  GqlParticipantPendingAllocation,
  GqlParticipantSalesCredit,
  GqlScoutSalesAllocation,
  GqlShowAndSellAllocation,
} from '../../src/types/graphql-generated';
import type { ReportConnection, ReportPageFetcher } from '../../src/lib/reportLoader';
import type { PrintEventIdentity } from '../../src/lib/printDocuments';

/** The scope every fixture here belongs to: one Unit, one Unit Campaign, two events. */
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

/** The synthetic Scout identities. Every one is invented, with a `FIXTURE` marker in the id. */
export const FIXTURE_SCOUTS = [
  { profileId: 'PROFILE#scout-a-fixture', sellerName: 'Scout A Fixture', phone: '303-555-0142' },
  { profileId: 'PROFILE#scout-b-fixture', sellerName: 'Scout B Fixture', phone: '720-555-0177' },
] as const;

/** A Scout's Order line, newest first, with `index` as its position in that order. */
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

/** A multi-page current dataset: `count` Order lines, newest first. */
export function adminOrderLines(count: number): GqlAdminOrderLineFact[] {
  return Array.from({ length: count }, (_unused, index) => adminOrderLine(index));
}

/** The participant projection of the same sale — no buyer contact, no payment method. */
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

/** One event's allocation row, in the shape `eventInventoryAllocations` answers. */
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

/** The Council Needs shape the checklist names: two events holding 4 of 8 each, still unreconciled. */
export function councilNeedsAllocations(): GqlShowAndSellAllocation[] {
  return [
    inventoryAllocation(FIXTURE_SCOPE.showAndSellId, 'PRODUCT#quart-fixture', { allocated: 4 }),
    inventoryAllocation(FIXTURE_SCOPE.otherShowAndSellId, 'PRODUCT#quart-fixture', { allocated: 4 }),
  ];
}

/**
 * One Scout's credit under one historical finalization.
 *
 * The admin type carries the finalization identity, the version number, and both
 * money halves; the participant type carries neither the finalization nor the actor
 * fields. A historical report is assembled from these rows and the version's
 * snapshots, never from the event's current numbers, which a reopen has already moved.
 */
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

export function participantCreditRows(creditState = 'APPROVED'): GqlParticipantSalesCredit[] {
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

// --- The awkward values -------------------------------------------------------

/**
 * Every formula trigger the CSV writer neutralizes (§7.3.1), plus the ones a
 * spreadsheet evaluates without a leading `=`. The leading carriage return is one of
 * them: the writer's trigger set is `[=+-@\t\r]`, and a fixture that stops short of the
 * last two lets a writer that forgets them pass.
 */
export const FORMULA_INJECTION_VALUES: readonly string[] = [
  '=1+1',
  '+1+1',
  '-2+3',
  '@SUM(A1:A2)',
  '\t=cmd|"/C calc"!',
  '\r=1+1',
  '=HYPERLINK("http://example.invalid","click")',
];

/**
 * Text outside the Latin alphabet, in the shapes a spreadsheet or a print sheet
 * gets wrong: combining marks, a right-to-left run, a non-breaking space, an
 * em dash, CJK, and an emoji with a variation selector.
 */
export const UNICODE_VALUES: readonly string[] = [
  'Café', // the composed and the decomposed form of one word
  'cafe\u0301',
  '\u05DC\u05B6\u05DB \u05E9\u05B8\u05DC\u05D5\u05DD',
  '\u6771\u4EAC \u30DD\u30B3\u30B3\u30FC\u30F3',
  '\u2014 em dash \u00A0 kept',
  '\uD83D\uDFE2\uFE0F badge',
  'null\u0000byte',
];

/** A Unit Campaign event with no sales yet: the print sheet still prints its catalog. */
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

/**
 * Two Denver slots that straddle a daylight-saving boundary.
 *
 * Spring forward: 2026-03-08 at 09:00Z is 02:00 MST, and the instant after it is
 * 03:00 MDT — the wall clock jumps an hour. The slot runs 08:30Z–10:30Z, so it opens at
 * 01:30 MST and closes at 04:30 MDT: 120 minutes of UTC that read as three hours of
 * local time, which a writer carrying bare local stamps would turn into an hour or a
 * negative duration.
 * Fall back: 2026-11-01 at 08:00Z is 02:00 MDT, and the instant after it is 01:00 MST.
 * The slot runs 07:00Z–09:00Z, so it opens at 01:00 MDT and closes at 02:00 MST: the
 * wall-clock hour 01:00–02:00 happens twice that morning, and only the offset (or the
 * `Z` form) says which one the Scout holds.
 */
export function denverDstInvites(): GqlCalendarInviteData[] {
  return [
    invite('slot-dst-spring', '2026-03-08T08:30:00.000Z', '2026-03-08T10:30:00.000Z', 'Spring Fixture'),
    invite('slot-dst-fall', '2026-11-01T07:00:00.000Z', '2026-11-01T09:00:00.000Z', 'Fall Fixture'),
  ];
}

/** One calendar-data fixture; `slotId` and `profileId` are the stable UID identity. */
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

/**
 * A generated 1×1 PNG as the data URL an embedded QR would arrive in.
 *
 * It is a fixture image, not a photograph of a real payment QR: the bytes are the
 * shortest valid PNG, so an embedding test can assert the sheet carries an image
 * without a customer's payment code sitting in the repository.
 */
export const QR_IMAGE_DATA_URL =
  'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

/** A `fetch` that answers the QR image, or refuses it, the way the short-lived URL does. */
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

/** The fixture image as the bytes the short-lived URL actually serves. */
function qrImageBytes(): Uint8Array<ArrayBuffer> {
  const decoded = atob(QR_IMAGE_DATA_URL.split(',')[1]);
  const bytes = new Uint8Array(decoded.length);
  for (let index = 0; index < decoded.length; index += 1) bytes[index] = decoded.charCodeAt(index);
  return bytes;
}

// --- Pagination fixtures ------------------------------------------------------

/** One connection page in the shape every reporting read answers. */
function connection<T>(items: readonly T[], endCursor: string | null, hasNextPage: boolean): ReportConnection<T> {
  return { items: [...items], pageInfo: { endCursor, hasNextPage } };
}

/**
 * A fetcher that walks `rows` at the requested page size.
 *
 * The cursor is `p<index>`, which is opaque to the caller and positional here, and the
 * last page names no cursor — the shape the loader accepts as the end of a walk. Every
 * other cursor is refused: `p1` would skip a row and `p999` would answer an empty
 * terminal page, and the loader would certify either as a complete dataset. Tracking the
 * cursors this fetcher actually issued is what makes "unknown cursor" mean unknown, not
 * merely malformed.
 */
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

/** A cursor this fetcher never handed out is not a continuation, it is a new question. */
function requireIssued(issued: ReadonlySet<string>, cursor: string | null): void {
  if (cursor !== null && !issued.has(cursor)) {
    throw new Error(`pagedFetcher: unexpected cursor ${String(cursor)}`);
  }
}

/**
 * A fetcher that continues from a cursor no page ever handed out.
 *
 * This is what a mangled cursor looks like from the loader's side: the first page is
 * honest, and the second request is a number nobody issued.
 */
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

/**
 * A fetcher that answers `afterPages` pages and then comes back forbidden.
 *
 * The dataset behind a report is only complete when every page arrived, so the
 * loader has to stop rather than assemble the prefix it has. This is that page, and
 * `afterPages` is exactly how many arrive first — a test that pins the prefix the
 * loader stopped on has to be able to name its length.
 */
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

/** A fetcher that claims more rows exist but never names where they start. */
export function missingCursorFetcher<T>(rows: readonly T[], limit: number): ReportPageFetcher<T> {
  return async () => connection(rows.slice(0, limit), null, true);
}

/** A fetcher that answers the same page twice — the duplicate a report would double-count. */
export function repeatingPageFetcher<T>(rows: readonly T[], limit: number): ReportPageFetcher<T> {
  return async () => connection(rows.slice(0, limit), 'p0', true);
}

/**
 * One Order read twice, its lines answering different `fulfillmentVersion`s.
 *
 * This is the stale dataset a report has to refuse: the same source appearing at two
 * versions means the pages came from two different pictures, and the totals a browser
 * adds over them describe an event that never existed.
 */
export function versionMismatchOrderLines(versions: readonly number[]): GqlAdminOrderLineFact[] {
  return versions.map((version, index) =>
    adminOrderLine(0, {
      orderId: 'ORDER#line-000-fixture',
      lineItemId: `LINE#stale-${String(index)}-fixture`,
      fulfillmentVersion: version,
    }),
  );
}

/** `YYYY-MM-DDTHH:MM:SS.000Z` shifted back `minutes` — the newest-first order a read answers in. */
function moment(year: number, month: number, day: number, hour: number, minute: number, minutesBack: number): string {
  const stamp = new Date(Date.UTC(year, month - 1, day, hour, minute));
  stamp.setUTCMinutes(stamp.getUTCMinutes() - minutesBack);
  return `${stamp.toISOString().slice(0, 19)}.${String(stamp.getUTCMilliseconds()).padStart(3, '0')}Z`;
}
