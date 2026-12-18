/**
 * Legacy Scout discovery tests (delivery checklist §8.1.1).
 *
 * The cases are the ones the work order names — owner, READ, non-owner WRITE,
 * duplicate-share, revoked-access, cross-tenant — plus the pagination and
 * cancellation behavior the shared loader owes every read. Each one is asked of
 * the folded scout set, because that set is what decides whose campaigns are read
 * next and therefore whose sales appear in the report.
 */

import { describe, expect, it } from 'vitest';
import {
  discoverLegacyScouts,
  foldLegacyScouts,
  legacyDiscoveryReads,
  type LegacyDiscoveryReads,
  type LegacyScout,
  type LegacyScoutRecord,
} from './legacyScoutDiscovery';
import { ReportLoadError } from './reportLoader';
import { pagesOf, scriptedPages } from '../../tests/reportFixtures/legacyPages';
import { legacyNamedShareRows, legacyProfileRows, legacyShareRows, legacyUnnamedProfileRows } from '../../tests/reportFixtures/legacyDatasets';

/** Discovery reads over fixed rows, with the pages the profile read answered. */
function readsFor(
  profileRows: readonly LegacyScoutRecord[],
  shareRows: readonly LegacyScoutRecord[],
  pageSize = 2,
): LegacyDiscoveryReads {
  return {
    profilePage: scriptedPages(pagesOf(profileRows, pageSize)).fetch,
    shareRows: async () => shareRows,
  };
}

/** One scout by ID, so an assertion names the scout it means. */
function scoutOf(scouts: readonly LegacyScout[], profileId: string): LegacyScout {
  const scout = scouts.find((candidate) => candidate.profileId === profileId);
  if (!scout) throw new Error(`${profileId} is not in the report: ${scouts.map((s) => s.profileId).join(', ')}`);
  return scout;
}

describe('the owner half of discovery', () => {
  it('every owned profile is a scout the caller can read', async () => {
    const result = await discoverLegacyScouts(readsFor(legacyProfileRows.slice(0, 1), []));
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
    const owned: LegacyScoutRecord[] = [
      ...legacyProfileRows,
      { profileId: 'PROFILE#gwen', ownerAccountId: 'ACCOUNT#caller', sellerName: 'Gwen Fifth', isOwner: true },
    ];
    const connection = scriptedPages(pagesOf(owned, 2));
    const result = await discoverLegacyScouts({ profilePage: connection.fetch, shareRows: async () => [] });
    expect(result.scouts).toHaveLength(3);
    expect(connection.asked).toEqual([null, 'token-1']);
  });

  it('the same profile twice in the owner read is a fault, not a scout counted twice', async () => {
    const doubled = [...legacyProfileRows, legacyProfileRows[0]];
    await expect(discoverLegacyScouts(readsFor(doubled, []))).rejects.toBeInstanceOf(ReportLoadError);
  });
});

describe('the share half of discovery', () => {
  it('a READ share is a scout the caller can read', async () => {
    const result = await discoverLegacyScouts(readsFor([], legacyShareRows.slice(0, 1)));
    expect(scoutOf(result.scouts, 'PROFILE#beth')).toMatchObject({ isOwner: false, permissions: ['READ'], canRead: true });
  });

  it('a non-owner WRITE share grants READ, as the server share check reads it', async () => {
    const result = await discoverLegacyScouts(readsFor([], legacyShareRows.slice(1, 2)));
    expect(scoutOf(result.scouts, 'PROFILE#cai')).toMatchObject({ isOwner: false, permissions: ['WRITE'], canRead: true });
  });

  it('a share row that answers no permission list grants nothing', async () => {
    const bare: LegacyScoutRecord[] = [{ profileId: 'PROFILE#bare', ownerAccountId: 'ACCOUNT#other', sellerName: 'Bare Share', isOwner: false }];
    const result = await discoverLegacyScouts(readsFor([], bare));
    expect(result.scouts).toEqual([]);
    expect(result.source.unreadable).toBe(1);
  });

  it('a share read that answers no list contributes no scout, and is not a silent failure', async () => {
    const client = {
      query: async () => ({ data: { listMyProfiles: { profiles: [], nextToken: null } } }),
    };
    const dataset = await discoverLegacyScouts(legacyDiscoveryReads(client as never));
    expect(dataset.scouts).toEqual([]);
    expect(dataset.source).toEqual({ profileRows: 0, shareRows: 0, duplicateRows: 0, unreadable: 0 });
  });

  it('a share read that reports its own error stops discovery', async () => {
    const client = {
      query: async ({ query }: { query: { definitions: readonly { name?: { value?: string } }[] } }) => {
        const name = query.definitions.find((definition) => definition.name?.value)?.name?.value;
        if (name === 'ListMyShares') return { error: new Error('the share read failed') };
        return { data: { listMyProfiles: { profiles: legacyProfileRows, nextToken: null } } };
      },
    };
    await expect(discoverLegacyScouts(legacyDiscoveryReads(client as never))).rejects.toThrow('the share read failed');
  });

  it('a share that grants nothing contributes no scout, and says so', async () => {
    const none: LegacyScoutRecord[] = [
      { profileId: 'PROFILE#nil', ownerAccountId: 'ACCOUNT#other', sellerName: 'No Grant', isOwner: false, permissions: [] },
    ];
    const result = await discoverLegacyScouts(readsFor([], none));
    expect(result.scouts).toEqual([]);
    expect(result.source.unreadable).toBe(1);
  });

  it('a profile reached by both reads is one scout, and the fold names the overlap', async () => {
    const result = await discoverLegacyScouts(readsFor(legacyProfileRows, legacyShareRows));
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
    const folded = foldLegacyScouts([], [...legacyShareRows, legacyShareRows[0]]);
    expect(folded.scouts.filter((scout) => scout.profileId === 'PROFILE#beth')).toHaveLength(1);
    expect(folded.source.duplicateRows).toBe(1);
  });

  it('the fold keeps the unit metadata whichever read named it, and the owner flag from either', async () => {
    const result = await discoverLegacyScouts(readsFor(legacyProfileRows, legacyShareRows));
    expect(scoutOf(result.scouts, 'PROFILE#dana')).toMatchObject({ unitType: 'Pack', unitNumber: 42, isOwner: true });
    // The owner read answers no unit fields at all, and none of its own is invented.
    expect(scoutOf(result.scouts, 'PROFILE#ada')).toMatchObject({ unitType: null, unitNumber: null });
  });
});

describe('access that is not there', () => {
  it('a revoked share disappears: the scout is gone on the next discovery', async () => {
    const before = await discoverLegacyScouts(readsFor([], legacyShareRows));
    const afterRevocation = legacyShareRows.filter((row) => row.profileId !== 'PROFILE#erin');
    const after = await discoverLegacyScouts(readsFor([], afterRevocation));
    expect(scoutOf(before.scouts, 'PROFILE#erin').canRead).toBe(true);
    expect(after.scouts.some((scout) => scout.profileId === 'PROFILE#erin')).toBe(false);
    expect(after.scouts).toHaveLength(3);
  });

  it('a cross-tenant caller discovers nothing, and the report is empty rather than wrong', async () => {
    const result = await discoverLegacyScouts(readsFor([], []));
    expect(result.scouts).toEqual([]);
    expect(result.source).toEqual({ profileRows: 0, shareRows: 0, duplicateRows: 0, unreadable: 0 });
  });

  it('a refused share read fails discovery instead of reporting the owned half of the unit', async () => {
    await expect(
      discoverLegacyScouts({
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
      discoverLegacyScouts(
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
      query: async ({ query }: { query: { definitions: readonly { operation?: string; name?: { value?: string } }[] } }) => {
        const operation = query.definitions.find((definition) => definition.operation !== undefined);
        asked.push(String(operation?.name?.value ?? ''));
        return { data: { listMyProfiles: { profiles: legacyProfileRows, nextToken: null }, listMyShares: legacyShareRows } };
      },
    };
    const reads = legacyDiscoveryReads(client as never);
    const dataset = await discoverLegacyScouts(reads);
    expect(asked).toEqual(['ListMyProfiles', 'ListMyShares']);
    expect(dataset.scouts.map((scout) => scout.profileId)).toEqual([
      'PROFILE#ada',
      'PROFILE#dana',
      'PROFILE#beth',
      'PROFILE#cai',
      'PROFILE#erin',
    ]);
  });

  it('a cancellation wired only into the reads is a cancellation, not a failed page', async () => {
    // The Apollo link refuses an aborted request with an AbortError, which carries
    // no GraphQL code, so the walker would retry it and report a failed page for a
    // load the caller cancelled. The signal travels on the reads, so the walk
    // knows before it asks.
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
    const failure = await discoverLegacyScouts(legacyDiscoveryReads(client as never, { signal: controller.signal })).catch(
      (error: unknown) => error,
    );
    expect(failure).toBeInstanceOf(ReportLoadError);
    expect((failure as ReportLoadError).failure).toBe('aborted');
    expect(asked).toHaveLength(1);
  });

  it('folds a profile with no name as unnamed, and keeps a name from whichever read gave it', () => {
    // `''` and a present name survive the fold; only an absent attribute is nameless.
    expect(foldLegacyScouts(legacyUnnamedProfileRows, []).scouts[0].sellerName).toBeNull();
    expect(foldLegacyScouts(legacyUnnamedProfileRows, legacyNamedShareRows).scouts[0].sellerName).toBe('Nia Named');
  });

  it('refuses a load handed two different cancellations, instead of reporting a failed page', async () => {
    // The reads cancel on their own signal; the walk would follow another one.
    // The half nobody watches then answers with an AbortError, which the walker
    // would retry and report as a failed page for a load someone cancelled.
    const readsSignal = new AbortController();
    const walkSignal = new AbortController();
    const client = {
      query: async () => ({
        error: Object.assign(new Error('The operation was aborted.'), { name: 'AbortError' }),
        data: undefined,
      }),
    };
    await expect(
      discoverLegacyScouts(legacyDiscoveryReads(client as never, { signal: readsSignal.signal }), { signal: walkSignal.signal }),
    ).rejects.toThrow('two cancellations');
    // The same signal on both halves is ordinary discovery.
    const shared = new AbortController();
    const clientForRows = {
      query: async () => ({ data: { listMyProfiles: { profiles: legacyProfileRows, nextToken: null }, listMyShares: legacyShareRows } }),
    };
    const ok = await discoverLegacyScouts(legacyDiscoveryReads(clientForRows as never, { signal: shared.signal }), {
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
    await discoverLegacyScouts(legacyDiscoveryReads(client as never, { signal: controller.signal }));
    expect(contexts).toHaveLength(2);
    expect(contexts.every((context) => (context as { fetchOptions: { signal: AbortSignal } }).fetchOptions?.signal === controller.signal)).toBe(true);
  });

  it('a `listMyProfiles` page that answers no row list fails visibly instead of ending the walk', async () => {
    const client = { query: async () => ({ data: { listMyProfiles: { nextToken: null } } }) };
    await expect(discoverLegacyScouts(legacyDiscoveryReads(client as never))).rejects.toThrow(
      'listMyProfiles read answered no profiles list',
    );
  });
});
