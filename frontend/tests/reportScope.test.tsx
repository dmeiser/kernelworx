/**
 * The scope a report URL names (§7.4.1).
 *
 * A report is addressed by its URL so the link can be handed to another admin of
 * the same campaign; this reads that address. Where the URL names no Unit or no
 * campaign the answer is an empty string, which a read turns into its own refusal
 * rather than an `undefined` the request silently drops.
 */

import { describe, expect, it } from 'vitest';
import { reportParamsOf } from '../src/lib/reportScope';

describe('reportParamsOf', () => {
  it('reads the Unit and campaign a report link names', () => {
    expect(reportParamsOf({ unitId: 'UNIT-3149', unitCampaignId: 'UNITCAMP-fall' })).toEqual({
      unitId: 'UNIT-3149',
      unitCampaignId: 'UNITCAMP-fall',
    });
  });

  it('names nothing as an empty string, so a read cannot mistake a hole for a scope', () => {
    expect(reportParamsOf({})).toEqual({ unitId: '', unitCampaignId: '' });
  });
});
