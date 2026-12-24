
import { afterEach, describe, expect, it, vi } from 'vitest';
import { GraphQLError } from 'graphql';
import {
  UNIT_PAGE_SIZE,
  createWriteIntent,
  drainConnection,
  isDuplicateUnitError,
  isStaleVersionError,
  joinableProfiles,
  newIdempotencyKey,
  readableProfiles,
  refreshQuery,
  unitCampaignStatusLabel,
  unitDisplayName,
} from '../src/lib/units';
import { unitFixture } from './helpers/unitFixtures';

describe('UNIT_PAGE_SIZE', () => {
  it('requests the backend maximum page size of 100 for full-dataset drains', () => {
    expect(UNIT_PAGE_SIZE).toBe(100);
  });
});

describe('idempotency keys', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('falls back to a local key when the browser has no UUID source', () => {
    vi.stubGlobal('crypto', {});

    const key = newIdempotencyKey();

    expect(key).toMatch(/^idem-[a-z0-9]+-[a-z0-9]+$/);
    expect(newIdempotencyKey()).not.toBe(key);
  });

  it('uses the browser UUID when one is available', () => {
    vi.stubGlobal('crypto', { randomUUID: () => 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee' });

    expect(newIdempotencyKey()).toBe('aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee');
  });
});

describe('reading a refused write', () => {
  it('recognizes the duplicate warning from the subcode when one is forwarded', () => {
    const error = new GraphQLError('These details match another Unit', {
      extensions: { errorCode: 'INVALID_INPUT', details: { subcode: 'DUPLICATE_UNIT_METADATA' } },
    });

    expect(isDuplicateUnitError(error)).toBe(true);
  });

  it('recognizes the duplicate warning from the message when no subcode arrives', () => {
    const error = new GraphQLError('A Unit with this type, number, city, and state already exists', {
      extensions: { code: 'INVALID_INPUT' },
    });

    expect(isDuplicateUnitError(error)).toBe(true);
  });

  it('keeps a stale version a separate answer from a duplicate', () => {
    const stale = new GraphQLError('The row changed underneath this write', {
      extensions: { code: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
    });

    expect(isStaleVersionError(stale)).toBe(true);
    expect(isDuplicateUnitError(stale)).toBe(false);

    const bareConflict = new GraphQLError('Business rule refused this write', { extensions: { code: 'CONFLICT' } });
    expect(isStaleVersionError(bareConflict)).toBe(false);
  });

  it('treats an error with no codes as neither', () => {
    expect(isDuplicateUnitError(new Error('network'))).toBe(false);
    expect(isStaleVersionError(new Error('network'))).toBe(false);
  });
});

describe('naming', () => {
  it('calls a closed campaign closed', () => {
    expect(unitCampaignStatusLabel(true)).toBe('Active');
    expect(unitCampaignStatusLabel(false)).toBe('Closed');
  });

  it('shows the stored display name when there is one, and the generated name when there is not', () => {
    expect(unitDisplayName(unitFixture())).toBe('Pack 3149 (Springfield, IL)');
    expect(unitDisplayName(unitFixture({ displayName: 'Troop 12 Hall' }))).toBe('Troop 12 Hall');
  });

  it('reads a refusal that carries no GraphQL error at all', () => {
    expect(isDuplicateUnitError(undefined)).toBe(false);
    expect(isStaleVersionError(null)).toBe(false);
    expect(isDuplicateUnitError({})).toBe(false);
  });

  it('settles a background refresh so a torn-down screen cannot reject unhandled', async () => {
    await expect(refreshQuery(() => Promise.reject(new Error('The operation was aborted.')))).resolves.toBeUndefined();

    let refreshed = false;
    await refreshQuery(async () => {
      refreshed = true;
    });
    expect(refreshed).toBe(true);
  });

  it('keys a write by its payload, so a retry replays and a new edit does not', () => {
    const intent = createWriteIntent();
    const first = { city: 'Fairfield', version: { expectedVersion: 3 } };

    expect(intent.keyFor(first)).toBe(intent.keyFor({ city: 'Fairfield', version: { expectedVersion: 3 } }));
    expect(intent.keyFor({ city: 'Fairfield', version: { expectedVersion: 4 } })).not.toBe(intent.keyFor(first));
  });

  it('spends a write intent on reset so an identical body sent again mints a new key', () => {
    const intent = createWriteIntent();
    const body = { unitCampaignId: 'UNITCAMP#pack-3149-fall', productId: 'PROD#caramel', quantity: 14 };
    const first = intent.keyFor(body);

    expect(intent.keyFor(body)).toBe(first);

    intent.reset();

    const second = intent.keyFor(body);
    expect(second).not.toBe(first);
    expect(intent.keyFor(body)).toBe(second);
  });

  it('lists the profiles a Scout may join with: owned, plus WRITE shares once', () => {
    const owned = [{ profileId: 'PROFILE#devon' }];
    const write = { profileId: 'PROFILE#shared', permissions: ['WRITE'] };
    const read = { profileId: 'PROFILE#reader', permissions: ['READ'] };
    const duplicate = { profileId: 'PROFILE#devon', permissions: ['WRITE'] };

    expect(joinableProfiles(owned, [write, read, duplicate]).map((profile) => profile.profileId)).toEqual([
      'PROFILE#devon',
      'PROFILE#shared',
    ]);
    expect(joinableProfiles(undefined, undefined)).toEqual([]);
  });

  it('reads every continuation page with the policy its caller asked for, defaulting to no-cache', async () => {
    const policies: unknown[] = [];
    const client = {
      query: async (options: { fetchPolicy?: unknown; variables: { page: { cursor: string } } }) => {
        policies.push(options.fetchPolicy);
        const cursor = options.variables.page.cursor;
        return {
          data: {
            myUnits: {
              items: [cursor],
              pageInfo: cursor === 'cursor-1' ? { endCursor: 'cursor-2', hasNextPage: true } : { endCursor: null, hasNextPage: false },
            },
          },
        };
      },
    };

    await drainConnection(client as never, { query: {} as never, field: 'myUnits', limit: 50, fetchPolicy: 'network-only' }, 'cursor-1');
    await drainConnection(client as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1');

    expect(policies).toEqual(['network-only', 'network-only', 'no-cache', 'no-cache']);
  });

  it('treats a share with no permission list as not joinable', () => {
    const owned = [{ profileId: 'PROFILE#own', displayName: 'Owned' }];
    expect(
      joinableProfiles(owned, [{ profileId: 'PROFILE#share', displayName: 'Shared', permissions: null }]),
    ).toEqual(owned);
    // @ts-expect-error shared profile must satisfy T (missing displayName)
    expect(joinableProfiles(owned, [{ profileId: 'PROFILE#share', permissions: null }])).toEqual(owned);
  });

  it('lists readable profiles: owned plus READ and WRITE shares once, excluding empty permissions', () => {
    const owned = [{ profileId: 'PROFILE#devon' }];
    const write = { profileId: 'PROFILE#writer', permissions: ['WRITE'] };
    const read = { profileId: 'PROFILE#reader', permissions: ['READ'] };
    const none = { profileId: 'PROFILE#none', permissions: [] as string[] };
    const missing = { profileId: 'PROFILE#missing', permissions: null };
    const duplicate = { profileId: 'PROFILE#devon', permissions: ['READ'] };

    expect(readableProfiles(owned, [write, read, none, missing, duplicate]).map((profile) => profile.profileId)).toEqual([
      'PROFILE#devon',
      'PROFILE#writer',
      'PROFILE#reader',
    ]);
    expect(readableProfiles(undefined, undefined)).toEqual([]);
  });

  it('rejects incompatible owned and shared profile shapes unless a shared supertype is requested', () => {
    const owned = [{ profileId: 'PROFILE#own', sellerName: 'Devon', __typename: 'SellerProfile' as const }];
    const shared = [
      {
        profileId: 'PROFILE#shared',
        sellerName: 'Avery',
        __typename: 'SharedProfile' as const,
        permissions: ['WRITE'],
      },
    ];
    // @ts-expect-error SharedProfile cannot be coerced into SellerProfile
    joinableProfiles(owned, shared);

    expect(
      joinableProfiles<{ profileId: string; sellerName: string }>(owned, shared).map((profile) => profile.profileId),
    ).toEqual(['PROFILE#own', 'PROFILE#shared']);
  });

  it('walks a connection by cursor until the server stops handing one out', async () => {
    const reads: unknown[] = [];
    const pages: Record<string, unknown> = {
      'cursor-1': { items: ['a'], pageInfo: { endCursor: 'cursor-2', hasNextPage: true } },
      'cursor-2': { items: ['b'], pageInfo: { endCursor: null, hasNextPage: false } },
    };
    const client = {
      query: async (options: { variables: unknown }) => {
        reads.push(options.variables);
        const cursor = (options.variables as { page: { cursor: string } }).page.cursor;
        return { data: { myUnits: pages[cursor] } };
      },
    };

    const items = await drainConnection(client as never, { query: {} as never, field: 'myUnits', limit: 50, variables: { unitId: 'UNIT#x' } }, 'cursor-1');

    expect(items).toEqual(['a', 'b']);
    expect(reads).toEqual([
      { unitId: 'UNIT#x', page: { limit: 50, cursor: 'cursor-1' } },
      { unitId: 'UNIT#x', page: { limit: 50, cursor: 'cursor-2' } },
    ]);
  });

  it('refuses every way a cursor walk can present a partial list as complete', async () => {
    const cursorless = {
      query: async () => ({ data: { myUnits: { items: ['a'], pageInfo: { hasNextPage: true } } } }),
    };
    await expect(
      drainConnection(cursorless as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).rejects.toThrow('reports a next page with no cursor');

    const stuck = {
      query: async () => ({ data: { myUnits: { items: ['a'], pageInfo: { endCursor: 'cursor-1', hasNextPage: true } } } }),
    };
    await expect(
      drainConnection(stuck as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).rejects.toThrow('cursor did not advance');

    const missing = { query: async () => ({ data: {} }) };
    await expect(
      drainConnection(missing as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).rejects.toThrow('returned no myUnits payload');

    const noData = { query: async () => ({}) };
    await expect(
      drainConnection(noData as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).rejects.toThrow('returned no myUnits payload');

    const noItems = { query: async () => ({ data: { myUnits: { pageInfo: { hasNextPage: false } } } }) };
    await expect(
      drainConnection(noItems as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).resolves.toEqual([]);

    const noPageInfo = { query: async () => ({ data: { myUnits: { items: ['a'] } } }) };
    await expect(
      drainConnection(noPageInfo as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).resolves.toEqual(['a']);
    await expect(
      drainConnection(
        noPageInfo as never,
        { query: {} as never, field: 'myUnits', limit: 50, strictPageInfo: true },
        'cursor-1',
      ),
    ).rejects.toThrow('returned no pageInfo');

    const failed = { query: async () => ({ error: new Error('offline') }) };
    await expect(
      drainConnection(failed as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).rejects.toThrow('offline');
  });

  it('refuses an empty continuation cursor instead of truncating the walk', async () => {
    const emptyContinuation = {
      query: async () => ({ data: { myUnits: { items: ['a'], pageInfo: { endCursor: '', hasNextPage: true } } } }),
    };
    await expect(
      drainConnection(emptyContinuation as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).rejects.toThrow('reports a next page with no cursor');
  });

  it('refuses an empty initial cursor instead of returning an empty list', async () => {
    const client = {
      query: async () => ({ data: { myUnits: { items: ['a'], pageInfo: { hasNextPage: false } } } }),
    };
    await expect(
      drainConnection(client as never, { query: {} as never, field: 'myUnits', limit: 50 }, ''),
    ).rejects.toThrow('reports a next page with no cursor');
  });

  it('refuses a multi-step cyclic cursor instead of looping', async () => {
    let cycleCalls = 0;
    const cycle = {
      query: async () => {
        cycleCalls += 1;
        if (cycleCalls > 5) throw new Error('infinite cycle');
        const next = cycleCalls % 2 === 1 ? 'cursor-2' : 'cursor-1';
        return { data: { myUnits: { items: [`p${cycleCalls}`], pageInfo: { endCursor: next, hasNextPage: true } } } };
      },
    };
    await expect(
      drainConnection(cycle as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1'),
    ).rejects.toThrow('cursor did not advance');
    expect(cycleCalls).toBe(2);
  });

  it('passes an abort signal to client.query and omits context when no signal is given', async () => {
    const contexts: unknown[] = [];
    const client = {
      query: async (options: { context?: unknown }) => {
        contexts.push(options.context);
        return { data: { myUnits: { items: ['a'], pageInfo: { endCursor: null, hasNextPage: false } } } };
      },
    };
    const controller = new AbortController();

    await drainConnection(client as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1', controller.signal);
    await drainConnection(client as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1');

    expect(contexts).toEqual([{ fetchOptions: { signal: controller.signal } }, undefined]);
  });

  it('rejects immediately without issuing a query when signal is already aborted', async () => {
    let calls = 0;
    const client = {
      query: async () => {
        calls += 1;
        return { data: { myUnits: { items: ['a'], pageInfo: { endCursor: null, hasNextPage: false } } } };
      },
    };
    const controller = new AbortController();
    controller.abort();

    await expect(
      drainConnection(client as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1', controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(calls).toBe(0);
  });

  it('stops issuing further page requests when signal aborts during an in-flight read', async () => {
    const cursors: string[] = [];
    const controller = new AbortController();
    const client = {
      query: async (options: { variables: { page: { cursor: string } } }) => {
        const cursor = options.variables.page.cursor;
        cursors.push(cursor);
        if (cursor === 'cursor-1') controller.abort();
        return {
          data: {
            myUnits: {
              items: [cursor],
              pageInfo: { endCursor: 'cursor-2', hasNextPage: true },
            },
          },
        };
      },
    };

    await expect(
      drainConnection(client as never, { query: {} as never, field: 'myUnits', limit: 50 }, 'cursor-1', controller.signal),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(cursors).toEqual(['cursor-1']);
  });

  it('enforces maxPages when finishing on maxPages passes and continuing past it rejects', async () => {
    let calls = 0;
    const exact = {
      query: async () => {
        calls += 1;
        return {
          data: {
            myUnits: {
              items: [calls],
              pageInfo: calls === 2 ? { endCursor: null, hasNextPage: false } : { endCursor: `c${calls}`, hasNextPage: true },
            },
          },
        };
      },
    };
    await expect(
      drainConnection(exact as never, { query: {} as never, field: 'myUnits', limit: 50, maxPages: 2 }, null),
    ).resolves.toEqual([1, 2]);
    expect(calls).toBe(2);

    calls = 0;
    const endless = {
      query: async () => {
        calls += 1;
        return {
          data: {
            myUnits: {
              items: [calls],
              pageInfo: { endCursor: `c${calls}`, hasNextPage: true },
            },
          },
        };
      },
    };
    await expect(
      drainConnection(endless as never, { query: {} as never, field: 'myUnits', limit: 50, maxPages: 2 }, null),
    ).rejects.toThrow('did not finish within the page limit');
    expect(calls).toBe(2);
  });
});
