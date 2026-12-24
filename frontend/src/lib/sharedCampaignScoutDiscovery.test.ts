import { describe, expect, it } from 'vitest';
import { print, type DocumentNode } from 'graphql';
import {
  discoverSharedCampaignScouts,
  foldSharedCampaignScouts,
  sharedCampaignDiscoveryReads,
  type SharedCampaignDiscoveryReads,
  type SharedCampaignScout,
  type SharedCampaignScoutRecord,
} from './sharedCampaignScoutDiscovery';
import { LIST_MY_SHARES, LIST_MY_SHARES_SUMMARY } from './graphql';
import { ReportLoadError } from './reportLoader';
import { pagesOf, scriptedPages } from '../../tests/reportFixtures/legacyPages';
import {
  legacyEmptyNameProfileRows,
  legacyProfileRows,
  legacyShareRows,
} from '../../tests/reportFixtures/legacyDatasets';

function readsFor(
  profileRows: readonly SharedCampaignScoutRecord[],
  shareRows: readonly SharedCampaignScoutRecord[],
  pageSize = 2,
): SharedCampaignDiscoveryReads {
  return {
    profilePage: scriptedPages(pagesOf(profileRows, pageSize)).fetch,
    shareRows: async () => shareRows,
  };
}

function scoutOf(scouts: readonly SharedCampaignScout[], profileId: string): SharedCampaignScout {
  const scout = scouts.find((candidate) => candidate.profileId === profileId);
  if (!scout) throw new Error(`${profileId} is not in the report: ${scouts.map((s) => s.profileId).join(', ')}`);
  return scout;
}

describe('the owner half of discovery', () => {
  it('every owned profile is a scout the caller can read', async () => {
    const result = await discoverSharedCampaignScouts(readsFor(legacyProfileRows.slice(0, 1), []));
    expect(result.scouts.map((scout) => scout.profileId)).toEqual(['PROFILE#ada']);
    expect(scoutOf(result.scouts, 'PROFILE#ada')).toMatchObject({
      isOwner: true,
      permissions: ['READ', 'WRITE'],
      canRead: true,
      sellerName: 'Ada Owned',
    });
    expect(result.source).toEqual({ profileRows: 1, shareRows: 0, duplicateRows: 0, unreadable: 0 });
  });

  it('every page of the owner read is walked, so no scout is missing from the unit', async () => {
    const owned: SharedCampaignScoutRecord[] = [
      ...legacyProfileRows,
      { profileId: 'PROFILE#gwen', ownerAccountId: 'ACCOUNT#caller', sellerName: 'Gwen Fifth', isOwner: true },
    ];
    const connection = scriptedPages(pagesOf(owned, 2));
    const result = await discoverSharedCampaignScouts({ profilePage: connection.fetch, shareRows: async () => [] });
    expect(result.scouts).toHaveLength(3);
    expect(connection.asked).toEqual([null, 'token-1']);
  });

  it('the same profile twice in the owner read is a fault, not a scout counted twice', async () => {
    const doubled = [...legacyProfileRows, legacyProfileRows[0]];
    await expect(discoverSharedCampaignScouts(readsFor(doubled, []))).rejects.toBeInstanceOf(ReportLoadError);
  });
});

describe('the share half of discovery', () => {
  it('a READ share is a scout the caller can read', async () => {
    const result = await discoverSharedCampaignScouts(readsFor([], legacyShareRows.slice(0, 1)));
    expect(scoutOf(result.scouts, 'PROFILE#beth')).toMatchObject({
      isOwner: false,
      permissions: ['READ'],
      canRead: true,
    });
  });

  it('a non-owner WRITE share grants READ, as the server share check reads it', async () => {
    const result = await discoverSharedCampaignScouts(readsFor([], legacyShareRows.slice(1, 2)));
    expect(scoutOf(result.scouts, 'PROFILE#cai')).toMatchObject({
      isOwner: false,
      permissions: ['WRITE'],
      canRead: true,
    });
  });

  it('a share row that answers no permission list grants nothing', async () => {
    const bare: SharedCampaignScoutRecord[] = [
      { profileId: 'PROFILE#bare', ownerAccountId: 'ACCOUNT#other', sellerName: 'Bare Share', isOwner: false },
    ];
    const result = await discoverSharedCampaignScouts(readsFor([], bare));
    expect(result.scouts).toEqual([]);
    expect(result.source.unreadable).toBe(1);
  });

  it('a share read that answers no list contributes no scout, and is not a silent failure', async () => {
    const client = {
      query: async () => ({ data: { listMyProfiles: { profiles: [], nextToken: null } } }),
    };
    const dataset = await discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(client as never));
    expect(dataset.scouts).toEqual([]);
    expect(dataset.source).toEqual({ profileRows: 0, shareRows: 0, duplicateRows: 0, unreadable: 0 });
  });

  it('a share read that reports its own error stops discovery', async () => {
    const client = {
      query: async ({ query }: { query: { definitions: readonly { name?: { value?: string } }[] } }) => {
        const name = query.definitions.find((definition) => definition.name?.value)?.name?.value;
        if (name === 'ListMySharesSummary') return { error: new Error('the share read failed') };
        return { data: { listMyProfiles: { profiles: legacyProfileRows, nextToken: null } } };
      },
    };
    await expect(discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(client as never))).rejects.toThrow('the share read failed');
  });

  it('a share that grants nothing contributes no scout, and says so', async () => {
    const none: SharedCampaignScoutRecord[] = [
      {
        profileId: 'PROFILE#nil',
        ownerAccountId: 'ACCOUNT#other',
        sellerName: 'No Grant',
        isOwner: false,
        permissions: [],
      },
    ];
    const result = await discoverSharedCampaignScouts(readsFor([], none));
    expect(result.scouts).toEqual([]);
    expect(result.source.unreadable).toBe(1);
  });

  it('a profile reached by both reads is one scout, and the fold names the overlap', async () => {
    const result = await discoverSharedCampaignScouts(readsFor(legacyProfileRows, legacyShareRows));
    expect(result.scouts.map((scout) => scout.profileId)).toEqual([
      'PROFILE#ada',
      'PROFILE#dana',
      'PROFILE#beth',
      'PROFILE#cai',
      'PROFILE#erin',
    ]);
    expect(result.source).toEqual({ profileRows: 2, shareRows: 4, duplicateRows: 1, unreadable: 0 });
  });

  it('a share row that repeats inside `listMyShares` is folded too', () => {
    const folded = foldSharedCampaignScouts([], [...legacyShareRows, legacyShareRows[0]]);
    expect(folded.scouts.filter((scout) => scout.profileId === 'PROFILE#beth')).toHaveLength(1);
    expect(folded.source.duplicateRows).toBe(1);
  });

  it('the fold keeps the unit metadata whichever read named it, and the owner flag from either', async () => {
    const result = await discoverSharedCampaignScouts(readsFor(legacyProfileRows, legacyShareRows));
    expect(scoutOf(result.scouts, 'PROFILE#dana')).toMatchObject({ unitType: 'Pack', unitNumber: 42, isOwner: true });
    expect(scoutOf(result.scouts, 'PROFILE#ada')).toMatchObject({ unitType: null, unitNumber: null });
  });
});

describe('access that is not there', () => {
  it('a revoked share disappears: the scout is gone on the next discovery', async () => {
    const before = await discoverSharedCampaignScouts(readsFor([], legacyShareRows));
    const afterRevocation = legacyShareRows.filter((row) => row.profileId !== 'PROFILE#erin');
    const after = await discoverSharedCampaignScouts(readsFor([], afterRevocation));
    expect(scoutOf(before.scouts, 'PROFILE#erin').canRead).toBe(true);
    expect(after.scouts.some((scout) => scout.profileId === 'PROFILE#erin')).toBe(false);
    expect(after.scouts).toHaveLength(3);
  });

  it('a cross-tenant caller discovers nothing, and the report is empty rather than wrong', async () => {
    const result = await discoverSharedCampaignScouts(readsFor([], []));
    expect(result.scouts).toEqual([]);
    expect(result.source).toEqual({ profileRows: 0, shareRows: 0, duplicateRows: 0, unreadable: 0 });
  });

  it('a refused share read fails discovery instead of reporting the owned half of the unit', async () => {
    await expect(
      discoverSharedCampaignScouts({
        profilePage: scriptedPages(pagesOf(legacyProfileRows, 2)).fetch,
        shareRows: async () => {
          throw Object.assign(new Error('FORBIDDEN'), { extensions: { code: 'FORBIDDEN' } });
        },
      }),
    ).rejects.toThrow('FORBIDDEN');
  });
});

describe('cancellation', () => {
  it('a cancel during the profile read stops before the share read runs', async () => {
    const controller = new AbortController();
    controller.abort();
    let sharesAsked = false;
    await expect(
      discoverSharedCampaignScouts(
        {
          profilePage: scriptedPages(pagesOf(legacyProfileRows, 2)).fetch,
          shareRows: async () => {
            sharesAsked = true;
            return [];
          },
        },
        { signal: controller.signal },
      ),
    ).rejects.toThrow();
    expect(sharesAsked).toBe(false);
  });
});

describe('the shipped reads behind discovery', () => {
  it('uses only `listMyProfiles` and `listMyShares`, and no report endpoint', async () => {
    const asked: string[] = [];
    const client = {
      query: async ({
        query,
      }: {
        query: { definitions: readonly { operation?: string; name?: { value?: string } }[] };
      }) => {
        const operation = query.definitions.find((definition) => definition.operation !== undefined);
        asked.push(String(operation?.name?.value ?? ''));
        return {
          data: { listMyProfiles: { profiles: legacyProfileRows, nextToken: null }, listMyShares: legacyShareRows },
        };
      },
    };
    const reads = sharedCampaignDiscoveryReads(client as never);
    const dataset = await discoverSharedCampaignScouts(reads);
    expect(asked).toEqual(['ListMyProfiles', 'ListMySharesSummary']);
    expect(dataset.scouts.map((scout) => scout.profileId)).toEqual([
      'PROFILE#ada',
      'PROFILE#dana',
      'PROFILE#beth',
      'PROFILE#cai',
      'PROFILE#erin',
    ]);
  });

  it('a cancellation wired only into the reads is a cancellation, not a failed page', async () => {
    const controller = new AbortController();
    const asked: number[] = [];
    const client = {
      query: async () => {
        asked.push(1);
        controller.abort();
        return {
          error: Object.assign(new Error('The operation was aborted.'), { name: 'AbortError' }),
          data: undefined,
        };
      },
    };
    const failure = await discoverSharedCampaignScouts(
      sharedCampaignDiscoveryReads(client as never, { signal: controller.signal }),
    ).catch((error: unknown) => error);
    expect(failure).toBeInstanceOf(ReportLoadError);
    expect((failure as ReportLoadError).failure).toBe('aborted');
    expect(asked).toHaveLength(1);
  });

  it('keeps an empty seller name through the fold, because the read cannot answer an absent one', () => {
    expect(foldSharedCampaignScouts(legacyEmptyNameProfileRows, []).scouts[0].sellerName).toBe('');
  });

  it('refuses a load handed two different cancellations, instead of reporting a failed page', async () => {
    const readsSignal = new AbortController();
    const walkSignal = new AbortController();
    const client = {
      query: async () => ({
        error: Object.assign(new Error('The operation was aborted.'), { name: 'AbortError' }),
        data: undefined,
      }),
    };
    await expect(
      discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(client as never, { signal: readsSignal.signal }), {
        signal: walkSignal.signal,
      }),
    ).rejects.toThrow('two cancellations');
    const shared = new AbortController();
    const clientForRows = {
      query: async () => ({
        data: { listMyProfiles: { profiles: legacyProfileRows, nextToken: null }, listMyShares: legacyShareRows },
      }),
    };
    const ok = await discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(clientForRows as never, { signal: shared.signal }), {
      signal: shared.signal,
    });
    expect(ok.source.profileRows).toBe(legacyProfileRows.length);
  });

  it('carries a cancellation into the share request and the profile pages', async () => {
    const controller = new AbortController();
    const contexts: Record<string, unknown>[] = [];
    const client = {
      query: async ({ context }: { context?: Record<string, unknown> }) => {
        contexts.push(context ?? {});
        return { data: { listMyProfiles: { profiles: [], nextToken: null }, listMyShares: [] } };
      },
    };
    await discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(client as never, { signal: controller.signal }));
    expect(contexts).toHaveLength(2);
    expect(
      contexts.every(
        (context) => (context as { fetchOptions: { signal: AbortSignal } }).fetchOptions?.signal === controller.signal,
      ),
    ).toBe(true);
  });

  it('a `listMyProfiles` page that answers no row list fails visibly instead of ending the walk', async () => {
    const client = { query: async () => ({ data: { listMyProfiles: { nextToken: null } } }) };
    await expect(discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(client as never))).rejects.toMatchObject({
      failure: 'failed-page',
      message: 'Could not load the report. Please reload and try again.',
      cause: expect.objectContaining({ message: expect.stringContaining('listMyProfiles read answered no profiles list') }),
    });
  });

  it('requests LIST_MY_SHARES_SUMMARY without selecting latestCampaign', async () => {
    expect(print(LIST_MY_SHARES)).toContain('latestCampaign');
    expect(print(LIST_MY_SHARES_SUMMARY)).not.toContain('latestCampaign');

    let capturedShareQuery: DocumentNode | undefined;
    const client = {
      query: async ({ query }: { query: DocumentNode }) => {
        const name = query.definitions.find((d) => d.kind === 'OperationDefinition')?.name?.value;
        if (name === 'ListMySharesSummary') capturedShareQuery = query;
        return { data: { listMyProfiles: { profiles: [], nextToken: null }, listMyShares: [] } };
      },
    };
    await discoverSharedCampaignScouts(sharedCampaignDiscoveryReads(client as never));
    expect(capturedShareQuery).toBe(LIST_MY_SHARES_SUMMARY);
  });
});
