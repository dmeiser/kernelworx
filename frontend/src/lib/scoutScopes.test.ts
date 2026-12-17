/**
 * What the Scout scope reads answer (checklist §7.4.2).
 *
 * The report screen builds its whole walk from these pairs, so the two quiet cases
 * belong here rather than in a screen test: a profile whose campaign list comes back
 * empty (the identity read knows its newest campaign, and that is the only scope worth
 * asking about), and a profile that belongs to no campaign at all.
 */

import { describe, expect, it } from 'vitest';
import { scopesForIdentity, readProfileCampaigns, type ScoutIdentity } from './scoutScopes';

const identity: ScoutIdentity = {
  profileId: 'PROFILE#ana',
  scoutName: 'Ana Scout',
  access: 'OWNER',
  latestCampaignId: 'CAMPAIGN#newest',
};

/** A client that answers one campaign page and nothing else. */
function clientWith(campaigns: readonly { campaignId: string; campaignName: string }[]) {
  return {
    query: async () => ({ data: { listCampaignsByProfile: { campaigns, nextToken: null } } }),
  } as never;
}

describe('scopesForIdentity', () => {
  it('uses the campaigns the profile sells in, named as the read named them', async () => {
    const scopes = await scopesForIdentity(
      clientWith([{ campaignId: 'CAMPAIGN#shop', campaignName: 'Camp Shop' }]),
      identity,
    );

    expect(scopes).toEqual([{ campaignId: 'CAMPAIGN#shop', campaignName: 'Camp Shop', ...identity }]);
  });

  it('falls back to the profile’s newest campaign when the campaign list answers nothing', async () => {
    const scopes = await scopesForIdentity(clientWith([]), identity);

    expect(scopes).toEqual([{ campaignId: 'CAMPAIGN#newest', campaignName: null, ...identity }]);
  });

  it('reports no scope for a profile that belongs to no campaign', async () => {
    const scopes = await scopesForIdentity(clientWith([]), { ...identity, latestCampaignId: null });

    expect(scopes).toEqual([]);
  });
});

describe('readProfileCampaigns', () => {
  it('follows the cursor to the end of a profile’s campaign list', async () => {
    let page = 0;
    const client = {
      query: async () => {
        page += 1;
        return page === 1
          ? {
              data: {
                listCampaignsByProfile: {
                  campaigns: [{ campaignId: 'CAMPAIGN#one', campaignName: 'One' }],
                  nextToken: 'p2',
                },
              },
            }
          : {
              data: {
                listCampaignsByProfile: {
                  campaigns: [{ campaignId: 'CAMPAIGN#two', campaignName: 'Two' }],
                  nextToken: null,
                },
              },
            };
      },
    } as never;

    expect(await readProfileCampaigns(client, identity.profileId)).toEqual([
      { campaignId: 'CAMPAIGN#one', campaignName: 'One' },
      { campaignId: 'CAMPAIGN#two', campaignName: 'Two' },
    ]);
  });

  it('treats a page that answers no payload as an empty one', async () => {
    const client = { query: async () => ({ data: {} }) } as never;

    expect(await readProfileCampaigns(client, identity.profileId)).toEqual([]);
  });
});
