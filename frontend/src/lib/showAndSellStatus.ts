/** Display constants shared by the Show & Sell event surfaces.
 *
 * ``STATUS_LABELS`` maps the effective-status enum to the friendly spelling
 * that BOTH the campaign tab's event cards (ShowAndSellsSection.tsx) and the
 * event page's header chip (ShowAndSellDetailPage.tsx) render — the two
 * surfaces must never drift into one showing ``ACTIVE`` while the other
 * shows ``Active``. (The chip-normalization follow-up on the lane-1 branch
 * aligned them; the proof locators in tests/e2e depend on the friendly
 * spelling on both surfaces.)
 */

import type { GqlShowAndSellStatus } from '../types/graphql-generated';

/** Friendly labels for an event's effective status. */
export const STATUS_LABELS: Record<GqlShowAndSellStatus, string> = {
  SCHEDULED: 'Scheduled',
  ACTIVE: 'Active',
  ENDED: 'Ended',
  FINALIZED: 'Finalized',
  CANCELLED: 'Cancelled',
  REOPENED: 'Reopened',
};
