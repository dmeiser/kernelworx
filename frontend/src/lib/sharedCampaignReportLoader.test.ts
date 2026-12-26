import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  SharedCampaignAccessRevokedError,
  SharedCampaignAccessRecheckMissingError,
  SharedCampaignIncompleteRowError,
  campaignMatchesScope,
  sharedCampaignFetcher,
  sharedCampaignOrderFetcher,
  loadSharedCampaigns,
  loadSharedCampaignOrders,
  normalizeSharedCampaignOrder,
  selectableSharedCampaignScopes,
  toCents,
  unitCampaignKeyOf,
  type SharedCampaignAccessRecheck,
  type SharedCampaignLoadOptions,
  type SharedCampaignRow,
  type SharedCampaignOrderRow,
} from './sharedCampaignReportLoader';
import { tokenConnectionFetcher } from './tokenConnection';

const grantAll: SharedCampaignAccessRecheck = async (profileIds) => new Set(profileIds);

const opts = (over: Partial<SharedCampaignLoadOptions> = {}): SharedCampaignLoadOptions => ({ revalidateAccess: grantAll, ...over });
import { ReportLoadError } from './reportLoader';
import { assembleSharedCampaignUnitSummary } from './sharedCampaignUnitSummary';
import { sharedCampaignOrderRows } from './sharedCampaignReportTables';
import { foldSharedCampaignScouts } from './sharedCampaignScoutDiscovery';
import { failingConnection, pagesOf, scriptedPages } from '../../tests/reportFixtures/legacyPages';
import { REPORT_FOLLOWUP_CONCURRENCY, type ReportPageFetcher } from './reportLoader';
import {
  inactiveOnlyScope,
  legacyAnswer,
  legacyCampaignsByProfile,
  legacyCrossTenantCampaign,
  legacyOtherCatalogCampaign,
  legacyOrdersByCampaign,
  legacyUnauthorizedOrders,
  legacyProfileRows,
  legacyScope,
  legacyShareRows,
  legacyUnauthorizedCampaigns,
  legacyMultiCampaignOrders,
  legacyMultiCampaigns,
  legacyMultiCampaignScout,
} from '../../tests/reportFixtures/legacyDatasets';

const scouts = foldSharedCampaignScouts(legacyProfileRows, legacyShareRows).scouts;

function fixtureCampaignFetcher(profileId: string) {
  return scriptedPages(pagesOf(legacyCampaignsByProfile[profileId] ?? [], 2)).fetch;
}

function fixtureCampaignFetcherFor(profileId: string) {
  const rows = legacyCampaignsByProfile[profileId] ?? [
    {
      campaignId: `CAMPAIGN#${profileId}`,
      profileId,
      campaignName: 'Popcorn Sale',
      campaignYear: 2025,
      catalogId: 'CATALOG#popcorn-2025',
      unitType: 'Pack',
      unitNumber: 42,
      city: 'Springfield',
      state: 'IL',
      isActive: true,
    },
  ];
  return scriptedPages(pagesOf(rows, 2)).fetch;
}

function queuedClient(responses: Record<string, unknown>[]) {
  let index = 0;
  return {
    query: async () => {
      const response = responses[Math.min(index, responses.length - 1)] ?? {};
      index += 1;
      return { data: response };
    },
  } as never;
}

function queuedRead(rootField: string, rowsField: string, responses: Record<string, unknown>[]) {
  let index = 0;
  const client = {
    query: async () => {
      const response = responses[Math.min(index, responses.length - 1)] ?? {};
      index += 1;
      return { data: response };
    },
  };
  return <T>(): ReportPageFetcher<T> =>
    tokenConnectionFetcher<T>({
      client: client as never,
      query: {} as never,
      rootField,
      rowsField,
    });
}

function scoutOf(profileId: string) {
  return scouts.filter((scout) => scout.profileId === profileId);
}

function fixtureOrderFetcher(campaignId: string) {
  return scriptedPages(legacyOrdersByCampaign[campaignId] ?? [[]]).fetch;
}

export function loadsThatDoNotCompile(
  readScouts: readonly (typeof scouts)[number][],
  campaignFetcher: (profileId: string) => ReportPageFetcher<SharedCampaignRow>,
  readCampaigns: readonly { campaignId: string; profileId: string }[],
): void {
  /* v8 ignore start -- these calls exist for tsc, which reads the two directives
   below as the proof; running them would be a report with no recheck at all */
  // @ts-expect-error no recheck means no revocation guard, so this does not compile.
  void loadSharedCampaigns(readScouts, campaignFetcher, legacyScope);
  // @ts-expect-error the Order load requires the same re-read.
  void loadSharedCampaignOrders(readCampaigns, fixtureOrderFetcher, {});
  /* v8 ignore stop */
}

describe('the unit/campaign key that decides scope', () => {
  it('builds the key the campaign write path writes and the resolver queries', () => {
    expect(unitCampaignKeyOf(legacyScope)).toBe('Pack#42#Springfield#IL#Popcorn Sale#2025');
  });

  it('leaves the season open when no year is set yet, as the write path does', () => {
    const noYear = { ...legacyScope, campaignYear: undefined };
    expect(unitCampaignKeyOf(noYear as never)).toBe('Pack#42#Springfield#IL#Popcorn Sale#');
  });

  it('a campaign with no unit fields has no key, so it is in no unit report', () => {
    const noUnit = legacyCampaignsByProfile['PROFILE#ada'].find((row) => row.campaignId === 'CAMPAIGN#ada-nounit');
    expect(unitCampaignKeyOf(noUnit ?? ({} as SharedCampaignRow))).toBeNull();
    expect(campaignMatchesScope(noUnit ?? ({} as SharedCampaignRow), legacyScope)).toBe(false);
  });

  it('a different season, unit, or catalog is out of scope', () => {
    const campaigns = Object.values(legacyCampaignsByProfile).flat();
    const inScope = campaigns.filter((campaign) => campaignMatchesScope(campaign, legacyScope));
    expect(inScope.map((campaign) => campaign.campaignId).sort()).toEqual([
      'CAMPAIGN#ada-fall',
      'CAMPAIGN#beth-fall',
      'CAMPAIGN#cai-fall',
      'CAMPAIGN#dana-fall',
      'CAMPAIGN#erin-fall',
    ]);
    expect(campaignMatchesScope(legacyCrossTenantCampaign, legacyScope)).toBe(false);
    expect(unitCampaignKeyOf(legacyOtherCatalogCampaign)).toBe(unitCampaignKeyOf(legacyScope));
    expect(campaignMatchesScope(legacyOtherCatalogCampaign, legacyScope)).toBe(false);
  });

  it('an inactive campaign of the unit stays in scope, as the index read keeps it', () => {
    const inactive = legacyCampaignsByProfile['PROFILE#erin'].find((row) => row.campaignId === 'CAMPAIGN#erin-fall');
    expect(inactive?.isActive).toBe(false);
    expect(campaignMatchesScope(inactive as SharedCampaignRow, legacyScope)).toBe(true);
  });
});

describe('the scopes the report offers', () => {
  it('lists each unit/season/catalog once, from active campaigns only', () => {
    const campaigns = Object.values(legacyCampaignsByProfile).flat();
    const options = selectableSharedCampaignScopes(campaigns);
    expect(options.map((option) => `${option.unitType} ${option.unitNumber} ${option.campaignYear}`)).toEqual([
      'Pack 42 2025',
      'Pack 42 2026',
    ]);
    expect(options.find((option) => option.unitType === 'Pack' && option.campaignYear === 2025)?.campaignCount).toBe(4);
  });

  it('a unit whose only campaign is inactive is not offered at all', () => {
    const campaigns = Object.values(legacyCampaignsByProfile).flat();
    const options = selectableSharedCampaignScopes(campaigns);
    expect(
      options.some(
        (option) =>
          `${option.unitType} ${option.unitNumber}` === `${inactiveOnlyScope.unitType} ${inactiveOnlyScope.unitNumber}`,
      ),
    ).toBe(false);
  });
});

describe('loading every Campaign page of every readable scout', () => {
  it('reads every scout and every page, and counts what it read', async () => {
    const asked: string[] = [];
    const dataset = await loadSharedCampaigns(
      scouts,
      (profileId) => {
        asked.push(profileId);
        return fixtureCampaignFetcher(profileId);
      },
      legacyScope,
      opts(),
    );
    expect(asked.sort()).toEqual(['PROFILE#ada', 'PROFILE#beth', 'PROFILE#cai', 'PROFILE#dana', 'PROFILE#erin']);
    expect(dataset.source).toEqual({ scouts: 5, campaignRows: 8, pages: 6 });
    expect(dataset.inScope.map((campaign) => campaign.campaignId).sort()).toEqual([
      'CAMPAIGN#ada-fall',
      'CAMPAIGN#beth-fall',
      'CAMPAIGN#cai-fall',
      'CAMPAIGN#dana-fall',
      'CAMPAIGN#erin-fall',
    ]);
  });

  it('a scout whose Campaign read is refused stops the load, instead of dropping the scout', async () => {
    const refused = failingConnection<SharedCampaignRow>('FORBIDDEN');
    await expect(
      loadSharedCampaigns(
        scouts,
        (profileId) => (profileId === 'PROFILE#cai' ? refused.fetch : fixtureCampaignFetcher(profileId)),
        legacyScope,
        opts(),
      ),
    ).rejects.toBeInstanceOf(ReportLoadError);
    expect(refused.asked).toEqual([null]);
  });

  it('a scout that stopped appearing in discovery is never asked for again after revocation', async () => {
    const before = foldSharedCampaignScouts(legacyProfileRows, legacyShareRows).scouts;
    const afterRevocation = foldSharedCampaignScouts(
      legacyProfileRows,
      legacyShareRows.filter((row) => row.profileId !== 'PROFILE#erin'),
    ).scouts;
    const askedBefore: string[] = [];
    const askedAfter: string[] = [];
    const capture = (sink: string[]) => (profileId: string) => {
      sink.push(profileId);
      return fixtureCampaignFetcher(profileId);
    };
    await loadSharedCampaigns(before, capture(askedBefore), legacyScope, opts());
    const afterDataset = await loadSharedCampaigns(afterRevocation, capture(askedAfter), legacyScope, opts());
    expect(askedBefore).toContain('PROFILE#erin');
    expect(askedAfter).not.toContain('PROFILE#erin');
    expect(afterDataset.inScope.map((campaign) => campaign.campaignId)).not.toContain('CAMPAIGN#erin-fall');
    expect(legacyUnauthorizedCampaigns['PROFILE#faye'][0].campaignId).toBe('CAMPAIGN#faye-fall');
    expect(afterDataset.inScope.map((campaign) => campaign.campaignId)).not.toContain('CAMPAIGN#faye-fall');
    const orderReads: string[] = [];
    const loaded = await loadSharedCampaignOrders(
      afterDataset.inScope,
      (campaignId) => {
        orderReads.push(campaignId);
        return campaignId === 'CAMPAIGN#faye-fall'
          ? scriptedPages(legacyUnauthorizedOrders).fetch
          : fixtureOrderFetcher(campaignId);
      },
      opts(),
    );
    expect(orderReads).not.toContain('CAMPAIGN#faye-fall');
    expect(loaded.orders.map((order) => order.orderId)).not.toContain('ORDER#faye-1');
  });
});

describe('loading every Order page of every scoped Campaign', () => {
  it('walks every campaign and page, and keeps the row fields the reports print', async () => {
    const campaigns = Object.values(legacyCampaignsByProfile)
      .flat()
      .filter((campaign) => campaignMatchesScope(campaign, legacyScope));
    const dataset = await loadSharedCampaignOrders(campaigns, fixtureOrderFetcher, opts());
    expect(dataset.source).toEqual({ campaigns: 5, orderRows: 6, pages: 6 });
    const ada = dataset.orders.find((order) => order.orderId === 'ORDER#ada-1');
    expect(ada).toMatchObject({
      profileId: 'PROFILE#ada',
      campaignId: 'CAMPAIGN#ada-fall',
      customerName: 'Nina Park',
      customerPhone: '555-0100',
      orderDate: '2025-09-04T10:00:00Z',
      paymentMethod: 'CASH',
      status: 'NEW',
      totalCents: 4200,
    });
    expect(ada?.customerAddress).toMatchObject({ street: '1 Main St', zipCode: '62701' });
    expect(ada?.lineItems).toEqual([
      {
        productId: 'PRODUCT#kettle-corn',
        productName: 'Kettle Corn',
        quantity: 2,
        pricePerUnitCents: 1200,
        subtotalCents: 2400,
      },
      {
        productId: 'PRODUCT#caramel',
        productName: 'Caramel',
        quantity: 1,
        pricePerUnitCents: 1800,
        subtotalCents: 1800,
      },
    ]);
  });

  it('carries money as exact cents, including a cent that a float sum would lose', () => {
    expect(toCents(0.07)).toBe(7);
    expect(toCents(24.99)).toBe(2499);
    expect([0.1, 0.2].reduce((sum, value) => sum + toCents(value), 0)).toBe(30);
  });

  it('reports progress as one load, never restarting the count per scout', async () => {
    const reported: { pages: number; rows: number }[] = [];
    await loadSharedCampaigns(
      scouts,
      fixtureCampaignFetcher,
      legacyScope,
      opts({
        onProgress: (progress) => reported.push({ pages: progress.pages, rows: progress.rows }),
      }),
    );
    expect(reported).toHaveLength(5);
    const pages = reported.map((each) => each.pages);
    const rows = reported.map((each) => each.rows);
    expect(pages).toEqual([...pages].sort((a, b) => a - b));
    expect(rows).toEqual([...rows].sort((a, b) => a - b));
    expect(pages[4]).toBe(6);
    expect(rows[4]).toBe(8);
  });

  it('refuses progress from a walk that finishes after the load failed', async () => {
    const reported: number[] = [];
    const base = fixtureCampaignFetcherFor('PROFILE#slow');
    const slow: ReportPageFetcher<SharedCampaignRow> = async (cursor, limit) => {
      await new Promise((resolve) => setTimeout(resolve, 40));
      return base(cursor, limit);
    };
    const two = [
      { ...scouts[0], profileId: 'PROFILE#slow' },
      { ...scouts[0], profileId: 'PROFILE#denied' },
    ];
    const failure = await loadSharedCampaigns(
      two,
      (profileId) => (profileId === 'PROFILE#denied' ? failingConnection<SharedCampaignRow>('FORBIDDEN').fetch : slow),
      legacyScope,
      opts({ onProgress: (progress) => reported.push(progress.pages) }),
    ).then(
      () => null,
      (error: unknown) => error,
    );
    expect((failure as ReportLoadError).failure).toBe('failed-page');
    const afterFailure = reported.length;
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(reported).toHaveLength(afterFailure);
  });

  it('reads independent scouts concurrently, and campaigns too, in bounded lanes', async () => {
    const inflight = { now: 0, max: 0 };
    const counting =
      <T>(fetch: ReportPageFetcher<T>): ReportPageFetcher<T> =>
      async (cursor, limit) => {
        inflight.now += 1;
        inflight.max = Math.max(inflight.max, inflight.now);
        const page = await fetch(cursor, limit);
        inflight.now -= 1;
        return page;
      };
    const many = Array.from({ length: 8 }, (_unused, index) => ({
      ...scouts[0],
      profileId: `PROFILE#scout-${index}`,
    }));
    await loadSharedCampaigns(many, (profileId) => counting(fixtureCampaignFetcherFor(profileId)), legacyScope, opts());
    expect(inflight.max).toBeGreaterThan(1);
    expect(inflight.max).toBeLessThanOrEqual(REPORT_FOLLOWUP_CONCURRENCY);
  });

  it('reads two campaigns of one seller in the order the read answered them', async () => {
    const multi = foldSharedCampaignScouts([legacyMultiCampaignScout], []).scouts;
    const loaded = await loadSharedCampaigns(
      multi,
      () => scriptedPages(pagesOf(legacyMultiCampaigns['PROFILE#multi'], 2)).fetch,
      legacyScope,
      opts(),
    );
    expect(loaded.inScope.map((campaign) => campaign.campaignId)).toEqual(['CAMPAIGN#multi-a', 'CAMPAIGN#multi-b']);
    const orders = await loadSharedCampaignOrders(
      loaded.inScope,
      (campaignId) => scriptedPages(legacyMultiCampaignOrders[campaignId] ?? [[]]).fetch,
      opts(),
    );
    expect(orders.orders.map((order) => order.orderId)).toEqual(['ORDER#multi-a-1', 'ORDER#multi-b-1']);
    const summary = assembleSharedCampaignUnitSummary({
      scope: legacyScope,
      scouts: multi,
      campaigns: loaded.inScope,
      orders: orders.orders,
    });
    expect(sharedCampaignOrderRows(summary).map((row) => `${row.sellerName}/${row.orderId}`)).toEqual([
      'Mia Multi/ORDER#multi-a-1',
      'Mia Multi/ORDER#multi-b-1',
    ]);
  });

  it('loads every row when the row count lands exactly on the page size', async () => {
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const client = queuedClient([
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(0, 2), nextToken: 'trailing' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const loaded = await loadSharedCampaigns(
      scoutOf('PROFILE#ada'),
      (profileId) => sharedCampaignFetcher(client, profileId),
      legacyScope,
      opts({ limit: 2 }),
    );
    expect(loaded.campaigns.map((campaign) => campaign.campaignId)).toEqual([
      'CAMPAIGN#ada-fall',
      'CAMPAIGN#ada-spring',
    ]);
  });

  it('loads every Order when their count lands exactly on the page size', async () => {
    const campaign = (legacyCampaignsByProfile['PROFILE#ada'] ?? [])[0];
    const pages = legacyOrdersByCampaign[campaign.campaignId] ?? [];
    const flat = pages.flat();
    const client = queuedClient([
      { listOrdersByCampaign: { orders: flat.slice(0, 2), nextToken: 'trailing' } },
      { listOrdersByCampaign: { orders: [], nextToken: null } },
    ]);
    const loaded = await loadSharedCampaignOrders(
      [campaign],
      (campaignId) => sharedCampaignOrderFetcher(client, campaignId),
      opts({ limit: 2 }),
    );
    expect(loaded.orders.map((order) => order.orderId)).toEqual(flat.slice(0, 2).map((row) => String(row.orderId)));
  });

  it('names the profiles whose access went away before the rows were published', async () => {
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const fetch = queuedRead('listCampaignsByProfile', 'campaigns', [
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(0, 2), nextToken: 'trailing' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const failure = await loadSharedCampaigns(
      scoutOf('PROFILE#ada'),
      () => fetch(),
      legacyScope,
      opts({
        limit: 2,
        revalidateAccess: async () => new Set<string>(['PROFILE#someone-else']),
      }),
    ).then(
      () => null,
      (error: unknown) => error,
    );
    expect(failure).toBeInstanceOf(SharedCampaignAccessRevokedError);
    expect((failure as SharedCampaignAccessRevokedError).revokedProfileIds).toEqual(['PROFILE#ada']);
  });

  it('publishes the Campaign rows when the re-read still grants them', async () => {
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const fetch = queuedRead('listCampaignsByProfile', 'campaigns', [
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(0, 2), nextToken: 'trailing' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const askedBack: string[][] = [];
    const loaded = await loadSharedCampaigns(
      scoutOf('PROFILE#ada'),
      () => fetch(),
      legacyScope,
      opts({
        limit: 2,
        revalidateAccess: async (profileIds) => {
          askedBack.push([...profileIds]);
          return new Set(profileIds);
        },
      }),
    );
    expect(askedBack).toEqual([['PROFILE#ada']]);
    expect(loaded.inScope).toHaveLength(1);
  });

  it('refuses an Order load whose campaign owner is no longer readable', async () => {
    const campaign = (legacyCampaignsByProfile['PROFILE#ada'] ?? [])[0];
    const fetch = queuedRead('listOrdersByCampaign', 'orders', [
      { listOrdersByCampaign: { orders: (legacyOrdersByCampaign[campaign.campaignId] ?? []).flat(), nextToken: null } },
    ]);
    await expect(
      loadSharedCampaignOrders([campaign], () => fetch(), opts({ revalidateAccess: async () => new Set<string>() })),
    ).rejects.toThrow(SharedCampaignAccessRevokedError);
  });

  it('rechecks the scouts whose reads answered nothing, which are exactly the revoked ones', async () => {
    const askedBack: string[][] = [];
    const answeredNothing = scriptedPages([[]]).fetch;
    const failure = await loadSharedCampaigns(
      scouts,
      (profileId) => (profileId === 'PROFILE#cai' ? answeredNothing : fixtureCampaignFetcher(profileId)),
      legacyScope,
      opts({
        revalidateAccess: async (profileIds) => {
          askedBack.push([...profileIds]);
          return new Set(profileIds.filter((profileId) => profileId !== 'PROFILE#cai'));
        },
      }),
    ).then(
      () => null,
      (error: unknown) => error,
    );
    expect(failure).toBeInstanceOf(SharedCampaignAccessRevokedError);
    expect((failure as SharedCampaignAccessRevokedError).revokedProfileIds).toEqual(['PROFILE#cai']);
    expect((failure as SharedCampaignAccessRevokedError).extensions.code).toBe('FORBIDDEN');
    expect(askedBack[0]).toContain('PROFILE#cai');
    expect(askedBack[0]).toHaveLength(scouts.length);
  });

  it('rechecks a scout whose campaigns are all out of scope for this report', async () => {
    const failure = await loadSharedCampaigns(
      scouts,
      fixtureCampaignFetcher,
      inactiveOnlyScope,
      opts({
        revalidateAccess: async (profileIds) => new Set(profileIds.filter((profileId) => profileId !== 'PROFILE#cai')),
      }),
    ).then(
      () => null,
      (error: unknown) => error,
    );
    expect(failure).toBeInstanceOf(SharedCampaignAccessRevokedError);
    expect((failure as SharedCampaignAccessRevokedError).revokedProfileIds).toEqual(['PROFILE#cai']);
  });

  it('reports a unit with no readable scouts without asking the recheck for anyone', async () => {
    const askedBack: string[][] = [];
    const loaded = await loadSharedCampaigns(
      [],
      fixtureCampaignFetcher,
      legacyScope,
      opts({
        revalidateAccess: async (profileIds) => {
          askedBack.push([...profileIds]);
          return new Set(profileIds);
        },
      }),
    );
    expect(loaded.inScope).toEqual([]);
    expect(loaded.source).toEqual({ scouts: 0, campaignRows: 0, pages: 0 });
    expect(askedBack).toEqual([]);
  });

  it('refuses the rows of a caller that passed no recheck at all', async () => {
    const noOptions = undefined as unknown as SharedCampaignLoadOptions;
    const campaignFailure = await loadSharedCampaigns(scouts, fixtureCampaignFetcher, legacyScope, noOptions).then(
      () => null,
      (error: unknown) => error,
    );
    expect(campaignFailure).toBeInstanceOf(SharedCampaignAccessRecheckMissingError);
    const orderFailure = await loadSharedCampaignOrders(
      legacyCampaignsByProfile['PROFILE#ada'] ?? [],
      fixtureOrderFetcher,
      noOptions,
    ).then(
      () => null,
      (error: unknown) => error,
    );
    expect(orderFailure).toBeInstanceOf(SharedCampaignAccessRecheckMissingError);
  });

  it('publishes nothing once the load is cancelled, even when the walk had nothing to do', async () => {
    const controller = new AbortController();
    controller.abort();
    let rechecks = 0;
    const failure = await loadSharedCampaigns(
      [],
      fixtureCampaignFetcher,
      legacyScope,
      opts({
        signal: controller.signal,
        revalidateAccess: async () => {
          rechecks += 1;
          return new Set<string>();
        },
      }),
    ).then(
      () => null,
      (error: unknown) => error,
    );
    expect((failure as Error).message).toBe('The report was cancelled.');
    expect(rechecks).toBe(0);
  });

  it('carries the load cancellation into the recheck read', async () => {
    const controller = new AbortController();
    const signals: (AbortSignal | undefined)[] = [];
    await loadSharedCampaigns(
      scoutOf('PROFILE#ada'),
      fixtureCampaignFetcher,
      legacyScope,
      opts({
        signal: controller.signal,
        revalidateAccess: async (profileIds, signal) => {
          signals.push(signal);
          return new Set(profileIds);
        },
      }),
    );
    expect(signals).toEqual([controller.signal]);
  });

  it('assembles nothing when a profile went unreadable during the load, not the rows it had read', async () => {
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const campaignFetch = queuedRead('listCampaignsByProfile', 'campaigns', [
      { listCampaignsByProfile: { campaigns: adaCampaigns, nextToken: null } },
    ]);
    const orderFetch = queuedRead('listOrdersByCampaign', 'orders', [
      { listOrdersByCampaign: { orders: (legacyOrdersByCampaign['CAMPAIGN#ada-fall'] ?? []).flat(), nextToken: null } },
    ]);
    let assembled: unknown = null;
    await expect(
      (async () => {
        const campaigns = await loadSharedCampaigns(
          scoutOf('PROFILE#ada'),
          () => campaignFetch(),
          legacyScope,
          opts({
            revalidateAccess: async () => new Set<string>(['PROFILE#ada']),
          }),
        );
        const orders = await loadSharedCampaignOrders(
          campaigns.inScope,
          () => orderFetch(),
          opts({
            revalidateAccess: async () => new Set<string>(),
          }),
        );
        assembled = assembleSharedCampaignUnitSummary({
          scope: legacyScope,
          scouts: scoutOf('PROFILE#ada'),
          campaigns: campaigns.inScope,
          orders: orders.orders,
        });
        return assembled;
      })(),
    ).rejects.toThrow(SharedCampaignAccessRevokedError);
    expect(assembled).toBeNull();
  });

  it('refuses a Campaign page that answered rows but omitted the selected token', async () => {
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const fetch = queuedRead('listCampaignsByProfile', 'campaigns', [
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(0, 2), nextToken: 't2' } },
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(2) } },
    ]);
    await expect(loadSharedCampaigns(scoutOf('PROFILE#ada'), () => fetch(), legacyScope, opts())).rejects.toMatchObject({
      failure: 'failed-page',
      message: 'Could not load the report. Please reload and try again.',
      cause: expect.objectContaining({ message: expect.stringContaining('answered a page with no nextToken field') }),
    });
  });

  it('refuses an Order page that answered rows but omitted the selected token', async () => {
    const campaign = (legacyCampaignsByProfile['PROFILE#ada'] ?? [])[0];
    const pages = legacyOrdersByCampaign[campaign.campaignId] ?? [];
    const fetch = queuedRead('listOrdersByCampaign', 'orders', [
      { listOrdersByCampaign: { orders: pages[0] ?? [], nextToken: 't2' } },
      { listOrdersByCampaign: { orders: pages[1] ?? [] } },
    ]);
    await expect(loadSharedCampaignOrders([campaign], () => fetch(), opts())).rejects.toMatchObject({
      failure: 'failed-page',
      message: 'Could not load the report. Please reload and try again.',
      cause: expect.objectContaining({ message: expect.stringContaining('answered a page with no nextToken field') }),
    });
  });

  it('an Order page that answers no rows for a campaign ends the load', async () => {
    await expect(
      loadSharedCampaignOrders(
        [{ campaignId: 'CAMPAIGN#ada-fall', profileId: 'PROFILE#ada' }],
        () => failingConnection<SharedCampaignOrderRow>('FORBIDDEN').fetch,
        opts(),
      ),
    ).rejects.toBeInstanceOf(ReportLoadError);
  });
});

describe('failing visibly on an incomplete row', () => {
  const whole: SharedCampaignOrderRow = {
    orderId: 'ORDER#x',
    profileId: 'PROFILE#x',
    campaignId: 'CAMPAIGN#x',
    customerName: 'Nina Park',
    orderDate: '2025-09-04T10:00:00Z',
    paymentMethod: 'CASH',
    totalAmount: 12.0,
    lineItems: [
      { productId: 'PRODUCT#k', productName: 'Kettle Corn', quantity: 1, pricePerUnit: 12.0, subtotal: 12.0 },
    ],
  };

  it('refuses an Order missing a field a report column prints', () => {
    for (const field of ['orderId', 'customerName', 'orderDate', 'paymentMethod'] as const) {
      const broken = { ...whole, [field]: null } as SharedCampaignOrderRow;
      expect(() => normalizeSharedCampaignOrder(broken)).toThrow(new SharedCampaignIncompleteRowError('An Order', field));
    }
  });

  it('refuses an Order with no line items, and one whose total is not a number', () => {
    expect(() => normalizeSharedCampaignOrder({ ...whole, lineItems: null })).toThrow('has no line items');
    expect(() => normalizeSharedCampaignOrder({ ...whole, totalAmount: null })).toThrow('has no totalAmount');
  });

  it('refuses a null line item and a line item missing its product name or quantity', () => {
    expect(() => normalizeSharedCampaignOrder({ ...whole, lineItems: [null] })).toThrow('line 1 has no line item');
    const noName = { ...whole, lineItems: [{ ...whole.lineItems?.[0], productName: null }] } as SharedCampaignOrderRow;
    expect(() => normalizeSharedCampaignOrder(noName)).toThrow('has no productName');
    const noQuantity = { ...whole, lineItems: [{ ...whole.lineItems?.[0], quantity: null }] } as SharedCampaignOrderRow;
    expect(() => normalizeSharedCampaignOrder(noQuantity)).toThrow('has no quantity');
    const noPrice = { ...whole, lineItems: [{ ...whole.lineItems?.[0], pricePerUnit: null }] } as SharedCampaignOrderRow;
    expect(() => normalizeSharedCampaignOrder(noPrice)).toThrow('has no pricePerUnit');
    const noSubtotal = {
      ...whole,
      lineItems: [{ ...whole.lineItems?.[0], subtotal: 'nope' }],
    } as unknown as SharedCampaignOrderRow;
    expect(() => normalizeSharedCampaignOrder(noSubtotal)).toThrow('has no subtotal');
  });

  it('keeps a line item whose product ID is absent, naming it by product name instead', () => {
    const noId = { ...whole, lineItems: [{ ...whole.lineItems?.[0], productId: null }] } as SharedCampaignOrderRow;
    expect(normalizeSharedCampaignOrder(noId).lineItems[0].productId).toBe('Kettle Corn');
  });
});

describe('the shipped reads behind the loader', () => {
  function capturingClient(answer: Record<string, unknown>) {
    const asked: { name: string; variables: Record<string, unknown>; context: Record<string, unknown> }[] = [];
    const client = {
      query: async ({
        query,
        variables,
        context,
      }: {
        query: { definitions: readonly { operation?: string; name?: { value?: string } }[] };
        variables: Record<string, unknown>;
        context?: Record<string, unknown>;
      }) => {
        const operation = query.definitions.find((definition) => definition.operation !== undefined);
        asked.push({ name: String(operation?.name?.value ?? ''), variables, context: context ?? {} });
        return { data: answer };
      },
    };
    return { client: client as never, asked };
  }

  it('issues only `listCampaignsByProfile` and `listOrdersByCampaign`, never `getUnitReport`', async () => {
    const campaigns = capturingClient({ listCampaignsByProfile: { campaigns: [], nextToken: null } });
    const orders = capturingClient({ listOrdersByCampaign: { orders: [], nextToken: null } });
    await loadSharedCampaigns(
      scouts.slice(0, 1),
      () => sharedCampaignFetcher(campaigns.client, 'PROFILE#ada'),
      legacyScope,
      opts(),
    );
    await loadSharedCampaignOrders(
      [{ campaignId: 'CAMPAIGN#ada-fall', profileId: 'PROFILE#ada' }],
      () => sharedCampaignOrderFetcher(orders.client, 'CAMPAIGN#ada-fall'),
      opts(),
    );
    expect(campaigns.asked.map((read) => read.name)).toEqual(['ListCampaignsByProfile']);
    expect(campaigns.asked[0].variables).toMatchObject({ profileId: 'PROFILE#ada', limit: 100 });
    expect(orders.asked.map((read) => read.name)).toEqual(['ListOrdersByCampaign']);
    expect(orders.asked[0].variables).toMatchObject({ campaignId: 'CAMPAIGN#ada-fall' });
  });

  it('carries a cancellation into the HTTP request, not only into the walk', async () => {
    const controller = new AbortController();
    const campaigns = capturingClient({ listCampaignsByProfile: { campaigns: [], nextToken: null } });
    const orders = capturingClient({ listOrdersByCampaign: { orders: [], nextToken: null } });
    await sharedCampaignFetcher(campaigns.client, 'PROFILE#ada', controller.signal)(null, 50);
    await sharedCampaignOrderFetcher(orders.client, 'CAMPAIGN#ada-fall', controller.signal)(null, 50);
    expect((campaigns.asked[0].context as { fetchOptions: { signal: AbortSignal } }).fetchOptions.signal).toBe(
      controller.signal,
    );
    expect((orders.asked[0].context as { fetchOptions: { signal: AbortSignal } }).fetchOptions.signal).toBe(
      controller.signal,
    );
    const plain = capturingClient({ listOrdersByCampaign: { orders: [], nextToken: null } });
    await sharedCampaignOrderFetcher(plain.client, 'CAMPAIGN#ada-fall')(null, 50);
    expect(plain.asked[0].context).toEqual({});
  });

  it('no legacy reporting module names a report endpoint at all', () => {
    const sources = [
      'sharedCampaignScoutDiscovery.ts',
      'sharedCampaignReportLoader.ts',
      'tokenConnection.ts',
      'sharedCampaignUnitSummary.ts',
      'sharedCampaignReportTables.ts',
    ];
    const offenders = sources
      .map((file) => join('src', 'lib', file))
      .filter((file) =>
        /GET_UNIT_REPORT|REQUEST_CAMPAIGN_REPORT|getUnitReport\(|requestCampaignReport\(/.test(
          readFileSync(file, 'utf8'),
        ),
      );
    expect(offenders).toEqual([]);
  });
});

describe('the fixture report and its answer', () => {
  it('is a fixture whose stated totals are the totals its rows carry', () => {
    const sales = legacyAnswer.sellers.reduce((sum, seller) => sum + seller.totalSales, 0);
    expect(sales).toBe(legacyAnswer.totalSales);
    expect(legacyAnswer.sellers.reduce((sum, seller) => sum + seller.orderCount, 0)).toBe(legacyAnswer.totalOrders);
    expect(legacyAnswer.sellers.map((seller) => seller.totalSales)).toEqual(
      [...legacyAnswer.sellers.map((seller) => seller.totalSales)].sort((a, b) => b - a),
    );
  });
});

describe('active reporting and pagination modules do not carry legacy* prefixes', () => {
  const retiredModules = [
    'legacyConnection',
    'legacyUnitReport',
    'legacyReportLoader',
    'legacyReportTables',
    'legacyScoutDiscovery',
    'legacyUnitSummary',
    'legacyCampaignRecheck',
    'legacyParityManifest',
  ];
  const renamedModules = [
    'tokenConnection.ts',
    'sharedCampaignUnitReport.ts',
    'sharedCampaignReportLoader.ts',
    'sharedCampaignReportTables.ts',
    'sharedCampaignScoutDiscovery.ts',
    'sharedCampaignUnitSummary.ts',
    'sharedCampaignAccessRecheck.ts',
    'sharedCampaignReportManifest.ts',
  ];

  const listSourceFiles = (dir: string): string[] =>
    readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const fullPath = join(dir, entry.name);
      if (entry.isDirectory()) return listSourceFiles(fullPath);
      return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [fullPath] : [];
    });

  it('replaces every retired legacy* module with its domain-named module', () => {
    for (const moduleName of retiredModules) {
      expect(existsSync(join('src', 'lib', `${moduleName}.ts`))).toBe(false);
      expect(existsSync(join('src', 'lib', `${moduleName}.test.ts`))).toBe(false);
    }
    for (const fileName of renamedModules) {
      expect(existsSync(join('src', 'lib', fileName))).toBe(true);
    }
  });

  it('exports no legacy*-prefixed symbols from the renamed modules', () => {
    const legacyExportRe = /\bexport\s+(?:declare\s+)?(?:async\s+)?(?:function|const|let|var|class|interface|type|enum)\s+(?:legacy|Legacy|LEGACY_)/;
    const offenders = renamedModules.filter((fileName) =>
      legacyExportRe.test(readFileSync(join('src', 'lib', fileName), 'utf8')),
    );
    expect(offenders).toEqual([]);
  });

  it('imports no retired legacy* module path anywhere in frontend source', () => {
    const retiredImportRe = new RegExp(`['"]\\.\\.?/(?:lib/)?(?:${retiredModules.join('|')})['"]`);
    const scanned = ['src/lib', 'src/pages', 'src/hooks', 'src/components'].flatMap(listSourceFiles);
    expect(scanned.length).toBeGreaterThan(0);
    const offenders = scanned.filter((file) => retiredImportRe.test(readFileSync(file, 'utf8')));
    expect(offenders).toEqual([]);
  });
});
