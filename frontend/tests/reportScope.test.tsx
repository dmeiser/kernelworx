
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
