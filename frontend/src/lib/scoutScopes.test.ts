import { describe, expect, it } from 'vitest';
import {
  discoverScopes,
  readOwnProfiles,
  readProfileCampaigns,
  scopesForIdentity,
  scoutIdentities,
  type ScoutIdentity,
} from './scoutScopes';
import { ReportLoadError } from './reportLoader';

const identity: ScoutIdentity = {
  profileId: 'PROFILE#ana',
  scoutName: 'Ana Scout',
  access: 'OWNER',
  latestCampaignId: 'CAMPAIGN#newest',
};

function clientWith(
  campaigns: readonly { campaignId: string; campaignName: string; unitCampaignId?: string | null }[],
) {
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

    expect(scopes).toEqual([
      { campaignId: 'CAMPAIGN#shop', campaignName: 'Camp Shop', unitCampaignId: null, ...identity },
    ]);
  });

  it('carries the campaign’s joined Unit Campaign into the scope, even with no sales or credit', async () => {
    const scopes = await scopesForIdentity(
      clientWith([{ campaignId: 'CAMPAIGN#shop', campaignName: 'Camp Shop', unitCampaignId: 'UNITCAMP-1' }]),
      identity,
    );

    expect(scopes).toEqual([
      { campaignId: 'CAMPAIGN#shop', campaignName: 'Camp Shop', unitCampaignId: 'UNITCAMP-1', ...identity },
    ]);
  });

  it('falls back to the profile’s newest campaign when the campaign list answers nothing', async () => {
    const scopes = await scopesForIdentity(clientWith([]), identity);

    expect(scopes).toEqual([{ campaignId: 'CAMPAIGN#newest', campaignName: null, unitCampaignId: null, ...identity }]);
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
      { campaignId: 'CAMPAIGN#one', campaignName: 'One', unitCampaignId: null },
      { campaignId: 'CAMPAIGN#two', campaignName: 'Two', unitCampaignId: null },
    ]);
  });

  it('refuses a campaign read whose first page answers no connection at all', async () => {
    const client = { query: async () => ({ data: {} }) } as never;

    await expect(readProfileCampaigns(client, identity.profileId)).rejects.toMatchObject({ failure: 'malformed-page' });
  });

  it('sends the cancel where Apollo reads it, on the page request too', async () => {
    const abort = new AbortController();
    const asked: Record<string, unknown>[] = [];
    const client = {
      query: async (options: Record<string, unknown>) => {
        asked.push(options);
        return { data: { listCampaignsByProfile: { campaigns: [], nextToken: 'p2' } } };
      },
    } as never;

    await readProfileCampaigns(client, identity.profileId, abort.signal).catch(() => undefined);

    expect(asked).toHaveLength(2);
    for (const options of asked) {
      expect((options.context as { fetchOptions: { signal: AbortSignal } }).fetchOptions.signal).toBe(abort.signal);
      expect(options.fetchOptions).toBeUndefined();
    }
  });

  it('refuses a list whose cursor answers the same page twice, instead of asking forever', async () => {
    const client = {
      query: async () => ({
        data: {
          listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#one', campaignName: 'One' }], nextToken: 'p2' },
        },
      }),
    } as never;

    await expect(readProfileCampaigns(client, identity.profileId)).rejects.toBeInstanceOf(ReportLoadError);
    await expect(readProfileCampaigns(client, identity.profileId)).rejects.toMatchObject({ failure: 'stalled-cursor' });
  });

  it('refuses a continuation page that answers no connection at all', async () => {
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
          : { data: {} };
      },
    } as never;

    await expect(readProfileCampaigns(client, identity.profileId)).rejects.toMatchObject({ failure: 'malformed-page' });
  });

  it('stops between pages when the reader left the screen', async () => {
    const abort = new AbortController();
    abort.abort();
    const client = {
      query: async () => ({ data: { listCampaignsByProfile: { campaigns: [], nextToken: 'p2' } } }),
    } as never;

    await expect(readProfileCampaigns(client, identity.profileId, abort.signal)).rejects.toMatchObject({
      failure: 'aborted',
    });
  });

  it('rejects an empty nextToken cursor via shared claimNextCursor validation', async () => {
    const client = {
      query: async () => ({
        data: {
          listCampaignsByProfile: { campaigns: [{ campaignId: 'CAMPAIGN#one', campaignName: 'One' }], nextToken: '' },
        },
      }),
    } as never;

    await expect(readProfileCampaigns(client, identity.profileId)).rejects.toMatchObject({
      failure: 'no-cursor',
    });
  });

  it('drains own-profile continuation pages and rejects an empty first-page cursor', async () => {
    const client = {
      query: async () => ({
        data: {
          listMyProfiles: {
            profiles: [{ profileId: 'PROFILE#two', sellerName: 'Two', isOwner: true, permissions: [], latestCampaign: null }],
            nextToken: null,
          },
        },
      }),
    } as never;

    const profiles = await readOwnProfiles(client, {
      listMyProfiles: {
        profiles: [{ profileId: 'PROFILE#one', sellerName: 'One', isOwner: true, permissions: [], latestCampaign: null }],
        nextToken: 'p2',
      },
    } as never);
    expect(profiles.map((profile) => profile.profileId)).toEqual(['PROFILE#one', 'PROFILE#two']);

    await expect(
      readOwnProfiles(client, {
        listMyProfiles: {
          profiles: [{ profileId: 'PROFILE#one', sellerName: 'One', isOwner: true, permissions: [], latestCampaign: null }],
          nextToken: '',
        },
      } as never),
    ).rejects.toMatchObject({ failure: 'no-cursor' });
  });
});

describe('scoutIdentities', () => {
  const own = [
    {
      profileId: 'PROFILE#ana',
      sellerName: 'Ana Scout',
      isOwner: true,
      permissions: [],
      latestCampaign: { campaignId: 'CAMPAIGN#newest' },
    },
  ];
  const shareData = {
    listMyShares: [
      {
        profileId: 'PROFILE#ana',
        sellerName: 'Ana Scout',
        permissions: ['READ'],
        latestCampaign: { campaignId: 'CAMPAIGN#newest' },
      },
      { profileId: 'PROFILE#bo', sellerName: 'Bo Scout', permissions: ['WRITE'], latestCampaign: null },
    ],
  } as never;

  it('names each profile once, keeping the stronger grant when both reads list it', () => {
    const identities = scoutIdentities(own as never, shareData);

    expect(identities.map((entry) => entry.profileId)).toEqual(['PROFILE#ana', 'PROFILE#bo']);
    expect(identities[0].access).toBe('OWNER');
  });

  it('keeps the newest campaign either answer named when it merges a profile', async () => {
    const ownWithoutCampaign = [
      {
        profileId: 'PROFILE#ana',
        sellerName: 'Ana Scout',
        isOwner: false,
        permissions: ['WRITE'],
        latestCampaign: null,
      },
    ];
    const sharedAsOwner = {
      listMyShares: [
        {
          profileId: 'PROFILE#ana',
          sellerName: 'Ana Scout',
          permissions: ['READ'],
          latestCampaign: { campaignId: 'CAMPAIGN#newest' },
        },
      ],
    } as never;

    const client = {
      query: async () => ({ data: { listCampaignsByProfile: { campaigns: [], nextToken: null } } }),
    } as never;
    const scopes = await discoverScopes(
      client,
      { listMyProfiles: { profiles: ownWithoutCampaign, nextToken: null } } as never,
      sharedAsOwner,
    );

    expect(scopes).toMatchObject([{ campaignId: 'CAMPAIGN#newest', profileId: 'PROFILE#ana', access: 'WRITE' }]);
  });

  it('reads one profile’s campaigns once, whatever the identity reads answered', async () => {
    let campaignReads = 0;
    const client = {
      query: async () => {
        campaignReads += 1;
        return {
          data: {
            listCampaignsByProfile: {
              campaigns: [{ campaignId: 'CAMPAIGN#shop', campaignName: 'Shop' }],
              nextToken: null,
            },
          },
        };
      },
    } as never;

    const scopes = await discoverScopes(
      client,
      { listMyProfiles: { profiles: own, nextToken: null } } as never,
      shareData,
    );

    expect(campaignReads).toBe(2);
    expect(scopes).toMatchObject([
      {
        campaignId: 'CAMPAIGN#shop',
        campaignName: 'Shop',
        profileId: 'PROFILE#ana',
        scoutName: 'Ana Scout',
        access: 'OWNER',
      },
      {
        campaignId: 'CAMPAIGN#shop',
        campaignName: 'Shop',
        profileId: 'PROFILE#bo',
        scoutName: 'Bo Scout',
        access: 'WRITE',
      },
    ]);
  });
});
