/**
 * Legacy Campaign and Order loading tests (delivery checklist §8.1.2).
 *
 * The work order names the checks: multi-profile pagination, Campaign pagination,
 * Order pagination, source counts, no `getUnitReport`, and post-revocation. The
 * load's own promise — that an incomplete page stops the report instead of
 * shortening it — is tested row by page, because that is where a wrong total
 * would otherwise come from.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  LegacyAccessRevokedError,
  LegacyAccessRecheckMissingError,
  LegacyIncompleteRowError,
  campaignMatchesScope,
  legacyCampaignFetcher,
  legacyOrderFetcher,
  loadLegacyCampaigns,
  loadLegacyOrders,
  normalizeLegacyOrder,
  selectableLegacyScopes,
  toCents,
  unitCampaignKeyOf,
  type LegacyAccessRecheck,
  type LegacyLoadOptions,
  type LegacyCampaignRow,
  type LegacyOrderRow,
} from './legacyReportLoader';
import { legacyConnectionFetcher } from './legacyConnection';

/**
 * Every legacy load must re-read access before it publishes, so every call names a
 * recheck. The happy path grants everything it is asked about; the revocation tests
 * pass one that does not.
 */
const grantAll: LegacyAccessRecheck = async (profileIds) => new Set(profileIds);

/** The options a load requires, with whatever else that test is checking. */
const opts = (over: Partial<LegacyLoadOptions> = {}): LegacyLoadOptions => ({ revalidateAccess: grantAll, ...over });
import { ReportLoadError } from './reportLoader';
import { assembleLegacyUnitSummary } from './legacyUnitSummary';
import { legacyOrderRows } from './legacyReportTables';
import { foldLegacyScouts } from './legacyScoutDiscovery';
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

/** The scouts the fixture discovers, without running the discovery reads again. */
const scouts = foldLegacyScouts(legacyProfileRows, legacyShareRows).scouts;

/** Every campaign page of every fixture scout, one connection per profile. */
function fixtureCampaignFetcher(profileId: string) {
  return scriptedPages(pagesOf(legacyCampaignsByProfile[profileId] ?? [], 2)).fetch;
}

/** The same, for scouts the fixture does not know: they answer no campaigns. */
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

/**
 * A client answering queued legacy pages, so a load can be walked into the shapes a
 * real read answers mid-flight: a refusal after the first page, a page that omitted
 * the selected token.
 */
function queuedClient(responses: Record<string, unknown>[]) {
  let index = 0;
  return {
    query: async () => {
      // A read that answers this way answers this way again: the walker retries a
      // page it cannot read, and a fixture that ran out of answers would otherwise
      // turn one bad page into a different fault on the retry.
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
      // A read that answers this way answers this way again: the walker retries a
      // page it cannot read, and a fixture that ran out of answers would otherwise
      // turn one bad page into a different fault on the retry.
      const response = responses[Math.min(index, responses.length - 1)] ?? {};
      index += 1;
      return { data: response };
    },
  };
  return <T,>(): ReportPageFetcher<T> =>
    legacyConnectionFetcher<T>({
      client: client as never,
      query: {} as never,
      rootField,
      rowsField,
    });
}

/** One scout of the fixture set, for a load that walks only that scout. */
function scoutOf(profileId: string) {
  return scouts.filter((scout) => scout.profileId === profileId);
}

/** Every order page of every fixture campaign: the fixture already stores them as pages. */
function fixtureOrderFetcher(campaignId: string) {
  return scriptedPages(legacyOrdersByCampaign[campaignId] ?? [[]]).fetch;
}

/**
 * Proof by typecheck rather than by runtime: the access recheck is required, so a
 * load that forgets it is a compile error and not a silently unguarded report.
 */
export function loadsThatDoNotCompile(
  readScouts: readonly (typeof scouts)[number][],
  campaignFetcher: (profileId: string) => ReportPageFetcher<LegacyCampaignRow>,
  readCampaigns: readonly { campaignId: string; profileId: string }[],
): void {
  /* v8 ignore start -- these calls exist for tsc, which reads the two directives
   below as the proof; running them would be a report with no recheck at all */
  // @ts-expect-error no recheck means no revocation guard, so this does not compile.
  void loadLegacyCampaigns(readScouts, campaignFetcher, legacyScope);
  // @ts-expect-error the Order load requires the same re-read.
  void loadLegacyOrders(readCampaigns, fixtureOrderFetcher, {});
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
    expect(unitCampaignKeyOf(noUnit ?? ({} as LegacyCampaignRow))).toBeNull();
    expect(campaignMatchesScope(noUnit ?? ({} as LegacyCampaignRow), legacyScope)).toBe(false);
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
    // Same unit key, different catalog: the resolver's `catalogId` filter is what
    // keeps one tenant's sales out of another tenant's report.
    expect(unitCampaignKeyOf(legacyOtherCatalogCampaign)).toBe(unitCampaignKeyOf(legacyScope));
    expect(campaignMatchesScope(legacyOtherCatalogCampaign, legacyScope)).toBe(false);
  });

  it('an inactive campaign of the unit stays in scope, as the index read keeps it', () => {
    const inactive = legacyCampaignsByProfile['PROFILE#erin'].find((row) => row.campaignId === 'CAMPAIGN#erin-fall');
    expect(inactive?.isActive).toBe(false);
    expect(campaignMatchesScope(inactive as LegacyCampaignRow, legacyScope)).toBe(true);
  });
});

describe('the scopes the report offers', () => {
  it('lists each unit/season/catalog once, from active campaigns only', () => {
    const campaigns = Object.values(legacyCampaignsByProfile).flat();
    const options = selectableLegacyScopes(campaigns);
    expect(options.map((option) => `${option.unitType} ${option.unitNumber} ${option.campaignYear}`)).toEqual([
      'Pack 42 2025',
      'Pack 42 2026',
    ]);
    expect(options.find((option) => option.unitType === 'Pack' && option.campaignYear === 2025)?.campaignCount).toBe(4);
  });

  it('a unit whose only campaign is inactive is not offered at all', () => {
    const campaigns = Object.values(legacyCampaignsByProfile).flat();
    const options = selectableLegacyScopes(campaigns);
    expect(
      options.some((option) => `${option.unitType} ${option.unitNumber}` === `${inactiveOnlyScope.unitType} ${inactiveOnlyScope.unitNumber}`),
    ).toBe(false);
  });
});

describe('loading every Campaign page of every readable scout', () => {
  it('reads every scout and every page, and counts what it read', async () => {
    const asked: string[] = [];
    const dataset = await loadLegacyCampaigns(
      scouts,
      (profileId) => {
        asked.push(profileId);
        return fixtureCampaignFetcher(profileId);
      },
      legacyScope, opts());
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
    const refused = failingConnection<LegacyCampaignRow>('FORBIDDEN');
    await expect(loadLegacyCampaigns(scouts, (profileId) => (profileId === 'PROFILE#cai' ? refused.fetch : fixtureCampaignFetcher(profileId)), legacyScope,
      opts())).rejects.toBeInstanceOf(
      ReportLoadError,
    );
    expect(refused.asked).toEqual([null]);
  });

  it('a scout that stopped appearing in discovery is never asked for again after revocation', async () => {
    const before = foldLegacyScouts(legacyProfileRows, legacyShareRows).scouts;
    const afterRevocation = foldLegacyScouts(
      legacyProfileRows,
      legacyShareRows.filter((row) => row.profileId !== 'PROFILE#erin'),
    ).scouts;
    const askedBefore: string[] = [];
    const askedAfter: string[] = [];
    const capture = (sink: string[]) => (profileId: string) => {
      sink.push(profileId);
      return fixtureCampaignFetcher(profileId);
    };
    await loadLegacyCampaigns(before, capture(askedBefore), legacyScope,
      opts());
    const afterDataset = await loadLegacyCampaigns(afterRevocation, capture(askedAfter), legacyScope,
      opts());
    expect(askedBefore).toContain('PROFILE#erin');
    expect(askedAfter).not.toContain('PROFILE#erin');
    expect(afterDataset.inScope.map((campaign) => campaign.campaignId)).not.toContain('CAMPAIGN#erin-fall');
    // The revoked scout's campaign still exists in the unit; it simply is never read.
    expect(legacyUnauthorizedCampaigns['PROFILE#faye'][0].campaignId).toBe('CAMPAIGN#faye-fall');
    expect(afterDataset.inScope.map((campaign) => campaign.campaignId)).not.toContain('CAMPAIGN#faye-fall');
    // The revoked scout's orders are still in the table, and an Order read would
    // answer them. They reach no report because the Campaign read that would have
    // named their campaign was never authorized, so that read is never asked for.
    const orderReads: string[] = [];
    const loaded = await loadLegacyOrders(afterDataset.inScope, (campaignId) => {
      orderReads.push(campaignId);
      return campaignId === 'CAMPAIGN#faye-fall'
        ? scriptedPages(legacyUnauthorizedOrders).fetch
        : fixtureOrderFetcher(campaignId);
    },
      opts());
    expect(orderReads).not.toContain('CAMPAIGN#faye-fall');
    expect(loaded.orders.map((order) => order.orderId)).not.toContain('ORDER#faye-1');
  });
});

describe('loading every Order page of every scoped Campaign', () => {
  it('walks every campaign and page, and keeps the row fields the reports print', async () => {
    const campaigns = Object.values(legacyCampaignsByProfile).flat().filter((campaign) => campaignMatchesScope(campaign, legacyScope));
    const dataset = await loadLegacyOrders(campaigns, fixtureOrderFetcher,
      opts());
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
      { productId: 'PRODUCT#kettle-corn', productName: 'Kettle Corn', quantity: 2, pricePerUnitCents: 1200, subtotalCents: 2400 },
      { productId: 'PRODUCT#caramel', productName: 'Caramel', quantity: 1, pricePerUnitCents: 1800, subtotalCents: 1800 },
    ]);
  });

  it('carries money as exact cents, including a cent that a float sum would lose', () => {
    expect(toCents(0.07)).toBe(7);
    expect(toCents(24.99)).toBe(2499);
    expect([0.1, 0.2].reduce((sum, value) => sum + toCents(value), 0)).toBe(30);
  });

  it('reports progress as one load, never restarting the count per scout', async () => {
    const reported: { pages: number; rows: number }[] = [];
    await loadLegacyCampaigns(scouts, fixtureCampaignFetcher, legacyScope, opts({
      onProgress: (progress) => reported.push({ pages: progress.pages, rows: progress.rows }),
    }));
    expect(reported).toHaveLength(5);
    // Walks finish in whatever order the lanes free up, so the claim is about the
    // shape: cumulative, never restarted, and ending at the load's true totals.
    const pages = reported.map((each) => each.pages);
    const rows = reported.map((each) => each.rows);
    expect(pages).toEqual([...pages].sort((a, b) => a - b));
    expect(rows).toEqual([...rows].sort((a, b) => a - b));
    expect(pages[4]).toBe(6);
    expect(rows[4]).toBe(8);
  });

  it('refuses progress from a walk that finishes after the load failed', async () => {
    // One lane rejects while another is still paging. The late walk's rows belong
    // to a load nobody is waiting for, and its progress callback would put a
    // screen back into loading under its own error.
    const reported: number[] = [];
    const base = fixtureCampaignFetcherFor('PROFILE#slow');
    const slow: ReportPageFetcher<LegacyCampaignRow> = async (cursor, limit) => {
      await new Promise((resolve) => setTimeout(resolve, 40));
      return base(cursor, limit);
    };
    const two = [
      { ...scouts[0], profileId: 'PROFILE#slow' },
      { ...scouts[0], profileId: 'PROFILE#denied' },
    ];
    const failure = await loadLegacyCampaigns(
      two,
      (profileId) => (profileId === 'PROFILE#denied' ? failingConnection<LegacyCampaignRow>('FORBIDDEN').fetch : slow),
      legacyScope,
      opts({ onProgress: (progress) => reported.push(progress.pages) }),
    ).then(() => null, (error: unknown) => error);
    expect((failure as ReportLoadError).failure).toBe('failed-page');
    const afterFailure = reported.length;
    await new Promise((resolve) => setTimeout(resolve, 120));
    expect(reported).toHaveLength(afterFailure);
  });

  it('reads independent scouts concurrently, and campaigns too, in bounded lanes', async () => {
    const inflight = { now: 0, max: 0 };
    const counting = <T,>(fetch: ReportPageFetcher<T>): ReportPageFetcher<T> => async (cursor, limit) => {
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
    await loadLegacyCampaigns(many, (profileId) => counting(fixtureCampaignFetcherFor(profileId)), legacyScope,
      opts());
    expect(inflight.max).toBeGreaterThan(1);
    expect(inflight.max).toBeLessThanOrEqual(REPORT_FOLLOWUP_CONCURRENCY);
  });

  it('reads two campaigns of one seller in the order the read answered them', async () => {
    // The legacy endpoint follows the `unitCampaignKey-index` response order, which
    // the browser cannot reproduce from parallel reads. What the browser can promise,
    // and what the layout depends on, is the order the Campaign read answered: the
    // base table orders a profile's campaigns by campaignId.
    const multi = foldLegacyScouts([legacyMultiCampaignScout], []).scouts;
    const loaded = await loadLegacyCampaigns(multi, () => scriptedPages(pagesOf(legacyMultiCampaigns['PROFILE#multi'], 2)).fetch, legacyScope,
      opts());
    expect(loaded.inScope.map((campaign) => campaign.campaignId)).toEqual(['CAMPAIGN#multi-a', 'CAMPAIGN#multi-b']);
    const orders = await loadLegacyOrders(loaded.inScope, (campaignId) => scriptedPages(legacyMultiCampaignOrders[campaignId] ?? [[]]).fetch,
      opts());
    expect(orders.orders.map((order) => order.orderId)).toEqual(['ORDER#multi-a-1', 'ORDER#multi-b-1']);
    const summary = assembleLegacyUnitSummary({
      scope: legacyScope,
      scouts: multi,
      campaigns: loaded.inScope,
      orders: orders.orders,
    });
    expect(legacyOrderRows(summary).map((row) => `${row.sellerName}/${row.orderId}`)).toEqual([
      'Mia Multi/ORDER#multi-a-1',
      'Mia Multi/ORDER#multi-b-1',
    ]);
  });

  it('loads every row when the row count lands exactly on the page size', async () => {
    // The QA failure at c94ea6cf. Two campaigns fetched two at a time: page one is
    // full and carries a token, and the follow-up query answers `[]` with no token
    // because DynamoDB did not know the partition had ended. A load that reads that
    // as a fault fails the report of any unit whose counts land on a page boundary.
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const client = queuedClient([
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(0, 2), nextToken: 'trailing' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    // The shipped read, not a hand-built fetcher: this is the wiring the report page uses.
    const loaded = await loadLegacyCampaigns(
      scoutOf('PROFILE#ada'),
      (profileId) => legacyCampaignFetcher(client, profileId),
      legacyScope,
      opts({ limit: 2 }),
    );
    expect(loaded.campaigns.map((campaign) => campaign.campaignId)).toEqual(['CAMPAIGN#ada-fall', 'CAMPAIGN#ada-spring']);
  });

  it('loads every Order when their count lands exactly on the page size', async () => {
    const campaign = (legacyCampaignsByProfile['PROFILE#ada'] ?? [])[0];
    const pages = legacyOrdersByCampaign[campaign.campaignId] ?? [];
    const flat = pages.flat();
    const client = queuedClient([
      { listOrdersByCampaign: { orders: flat.slice(0, 2), nextToken: 'trailing' } },
      { listOrdersByCampaign: { orders: [], nextToken: null } },
    ]);
    const loaded = await loadLegacyOrders([campaign], (campaignId) => legacyOrderFetcher(client, campaignId), opts({ limit: 2 }));
    expect(loaded.orders.map((order) => order.orderId)).toEqual(flat.slice(0, 2).map((row) => String(row.orderId)));
  });

  it('names the profiles whose access went away before the rows were published', async () => {
    // The question a page boundary cannot answer is asked here instead: after the
    // walk and before the assembly, is this still a profile the caller can read?
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const fetch = queuedRead('listCampaignsByProfile', 'campaigns', [
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(0, 2), nextToken: 'trailing' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const failure = await loadLegacyCampaigns(scoutOf('PROFILE#ada'), () => fetch(), legacyScope, opts({
      limit: 2,
      revalidateAccess: async () => new Set<string>(['PROFILE#someone-else']),
    })).then(() => null, (error: unknown) => error);
    expect(failure).toBeInstanceOf(LegacyAccessRevokedError);
    expect((failure as LegacyAccessRevokedError).revokedProfileIds).toEqual(['PROFILE#ada']);
  });

  it('publishes the Campaign rows when the re-read still grants them', async () => {
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const fetch = queuedRead('listCampaignsByProfile', 'campaigns', [
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(0, 2), nextToken: 'trailing' } },
      { listCampaignsByProfile: { campaigns: [], nextToken: null } },
    ]);
    const askedBack: string[][] = [];
    const loaded = await loadLegacyCampaigns(scoutOf('PROFILE#ada'), () => fetch(), legacyScope, opts({
      limit: 2,
      revalidateAccess: async (profileIds) => {
        askedBack.push([...profileIds]);
        return new Set(profileIds);
      },
    }));
    expect(askedBack).toEqual([['PROFILE#ada']]);
    expect(loaded.inScope).toHaveLength(1);
  });

  it('refuses an Order load whose campaign owner is no longer readable', async () => {
    const campaign = (legacyCampaignsByProfile['PROFILE#ada'] ?? [])[0];
    const fetch = queuedRead('listOrdersByCampaign', 'orders', [
      { listOrdersByCampaign: { orders: (legacyOrdersByCampaign[campaign.campaignId] ?? []).flat(), nextToken: null } },
    ]);
    await expect(
      loadLegacyOrders([campaign], () => fetch(), opts({ revalidateAccess: async () => new Set<string>() })),
    ).rejects.toThrow(LegacyAccessRevokedError);
  });

  it('rechecks the scouts whose reads answered nothing, which are exactly the revoked ones', async () => {
    // The finding at 4b44a70a: a recheck set built from the rows that came back is
    // silent about the revocation it exists to catch, because a revoked scout answers
    // an empty connection and contributes no rows at all. The set is the reads that
    // were attempted.
    const askedBack: string[][] = [];
    const answeredNothing = scriptedPages([[]]).fetch;
    const failure = await loadLegacyCampaigns(
      scouts,
      (profileId) => (profileId === 'PROFILE#cai' ? answeredNothing : fixtureCampaignFetcher(profileId)),
      legacyScope,
      opts({
        revalidateAccess: async (profileIds) => {
          askedBack.push([...profileIds]);
          return new Set(profileIds.filter((profileId) => profileId !== 'PROFILE#cai'));
        },
      }),
    ).then(() => null, (error: unknown) => error);
    expect(failure).toBeInstanceOf(LegacyAccessRevokedError);
    expect((failure as LegacyAccessRevokedError).revokedProfileIds).toEqual(['PROFILE#cai']);
    expect((failure as LegacyAccessRevokedError).extensions.code).toBe('FORBIDDEN');
    expect(askedBack[0]).toContain('PROFILE#cai');
    expect(askedBack[0]).toHaveLength(scouts.length);
  });

  it('rechecks a scout whose campaigns are all out of scope for this report', async () => {
    // Out of scope for the report is not out of scope for access: those rows are
    // still read, still published on the dataset, and a scout who lost them while
    // this load ran is a hole in the report the caller will not see.
    const failure = await loadLegacyCampaigns(
      scouts,
      fixtureCampaignFetcher,
      inactiveOnlyScope,
      opts({ revalidateAccess: async (profileIds) => new Set(profileIds.filter((profileId) => profileId !== 'PROFILE#cai')) }),
    ).then(() => null, (error: unknown) => error);
    expect(failure).toBeInstanceOf(LegacyAccessRevokedError);
    expect((failure as LegacyAccessRevokedError).revokedProfileIds).toEqual(['PROFILE#cai']);
  });

  it('reports a unit with no readable scouts without asking the recheck for anyone', async () => {
    const askedBack: string[][] = [];
    const loaded = await loadLegacyCampaigns([], fixtureCampaignFetcher, legacyScope, opts({
      revalidateAccess: async (profileIds) => {
        askedBack.push([...profileIds]);
        return new Set(profileIds);
      },
    }));
    expect(loaded.inScope).toEqual([]);
    expect(loaded.source).toEqual({ scouts: 0, campaignRows: 0, pages: 0 });
    expect(askedBack).toEqual([]);
  });

  it('refuses the rows of a caller that passed no recheck at all', async () => {
    // The type makes the omission a compile error; a caller outside the type system
    // meets this named failure instead of a TypeError, and still gets no rows.
    const noOptions = undefined as unknown as LegacyLoadOptions;
    const campaignFailure = await loadLegacyCampaigns(scouts, fixtureCampaignFetcher, legacyScope, noOptions).then(
      () => null,
      (error: unknown) => error,
    );
    expect(campaignFailure).toBeInstanceOf(LegacyAccessRecheckMissingError);
    const orderFailure = await loadLegacyOrders(legacyCampaignsByProfile['PROFILE#ada'] ?? [], fixtureOrderFetcher, noOptions).then(
      () => null,
      (error: unknown) => error,
    );
    expect(orderFailure).toBeInstanceOf(LegacyAccessRecheckMissingError);
  });

  it('publishes nothing once the load is cancelled, even when the walk had nothing to do', async () => {
    // The window between the last page and the recheck is where a cancelled load
    // would otherwise start a read it has no use for and publish rows nobody asked
    // for. With no scouts to walk, the walk's own abort checks never run, so this is
    // that guard alone.
    const controller = new AbortController();
    controller.abort();
    let rechecks = 0;
    const failure = await loadLegacyCampaigns([], fixtureCampaignFetcher, legacyScope, opts({
      signal: controller.signal,
      revalidateAccess: async () => {
        rechecks += 1;
        return new Set<string>();
      },
    })).then(() => null, (error: unknown) => error);
    expect((failure as Error).message).toBe('The report was cancelled.');
    expect(rechecks).toBe(0);
  });

  it('carries the load cancellation into the recheck read', async () => {
    const controller = new AbortController();
    const signals: (AbortSignal | undefined)[] = [];
    await loadLegacyCampaigns(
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
    // The report's whole promise: a report is either the unit's complete sales or no
    // report at all, and a revoked seller's customer rows never reach an assembly.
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
        const campaigns = await loadLegacyCampaigns(scoutOf('PROFILE#ada'), () => campaignFetch(), legacyScope, opts({
          revalidateAccess: async () => new Set<string>(['PROFILE#ada']),
        }));
        const orders = await loadLegacyOrders(campaigns.inScope, () => orderFetch(), opts({
          revalidateAccess: async () => new Set<string>(),
        }));
        assembled = assembleLegacyUnitSummary({
          scope: legacyScope,
          scouts: scoutOf('PROFILE#ada'),
          campaigns: campaigns.inScope,
          orders: orders.orders,
        });
        return assembled;
      })(),
    ).rejects.toThrow(LegacyAccessRevokedError);
    expect(assembled).toBeNull();
  });

  it('refuses a Campaign page that answered rows but omitted the selected token', async () => {
    const adaCampaigns = legacyCampaignsByProfile['PROFILE#ada'] ?? [];
    const fetch = queuedRead('listCampaignsByProfile', 'campaigns', [
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(0, 2), nextToken: 't2' } },
      // A page of rows with no nextToken field at all: an incomplete answer, not the end.
      { listCampaignsByProfile: { campaigns: adaCampaigns.slice(2) } },
    ]);
    await expect(loadLegacyCampaigns(scoutOf('PROFILE#ada'), () => fetch(), legacyScope,
      opts())).rejects.toThrow(
      'answered a page with no nextToken field',
    );
  });

  it('refuses an Order page that answered rows but omitted the selected token', async () => {
    const campaign = (legacyCampaignsByProfile['PROFILE#ada'] ?? [])[0];
    const pages = legacyOrdersByCampaign[campaign.campaignId] ?? [];
    const fetch = queuedRead('listOrdersByCampaign', 'orders', [
      { listOrdersByCampaign: { orders: pages[0] ?? [], nextToken: 't2' } },
      { listOrdersByCampaign: { orders: pages[1] ?? [] } },
    ]);
    await expect(loadLegacyOrders([campaign], () => fetch(),
      opts())).rejects.toThrow('answered a page with no nextToken field');
  });

  it('an Order page that answers no rows for a campaign ends the load', async () => {
    await expect(
      loadLegacyOrders([{ campaignId: 'CAMPAIGN#ada-fall', profileId: 'PROFILE#ada' }], () => failingConnection<LegacyOrderRow>('FORBIDDEN').fetch,
      opts()),
    ).rejects.toBeInstanceOf(ReportLoadError);
  });
});

describe('failing visibly on an incomplete row', () => {
  const whole: LegacyOrderRow = {
    orderId: 'ORDER#x',
    profileId: 'PROFILE#x',
    campaignId: 'CAMPAIGN#x',
    customerName: 'Nina Park',
    orderDate: '2025-09-04T10:00:00Z',
    paymentMethod: 'CASH',
    totalAmount: 12.0,
    lineItems: [{ productId: 'PRODUCT#k', productName: 'Kettle Corn', quantity: 1, pricePerUnit: 12.0, subtotal: 12.0 }],
  };

  it('refuses an Order missing a field a report column prints', () => {
    for (const field of ['orderId', 'customerName', 'orderDate', 'paymentMethod'] as const) {
      const broken = { ...whole, [field]: null } as LegacyOrderRow;
      expect(() => normalizeLegacyOrder(broken)).toThrow(new LegacyIncompleteRowError('An Order', field));
    }
  });

  it('refuses an Order with no line items, and one whose total is not a number', () => {
    expect(() => normalizeLegacyOrder({ ...whole, lineItems: null })).toThrow('has no line items');
    expect(() => normalizeLegacyOrder({ ...whole, totalAmount: null })).toThrow('has no totalAmount');
  });

  it('refuses a null line item and a line item missing its product name or quantity', () => {
    expect(() => normalizeLegacyOrder({ ...whole, lineItems: [null] })).toThrow('line 1 has no line item');
    const noName = { ...whole, lineItems: [{ ...whole.lineItems?.[0], productName: null }] } as LegacyOrderRow;
    expect(() => normalizeLegacyOrder(noName)).toThrow('has no productName');
    const noQuantity = { ...whole, lineItems: [{ ...whole.lineItems?.[0], quantity: null }] } as LegacyOrderRow;
    expect(() => normalizeLegacyOrder(noQuantity)).toThrow('has no quantity');
    const noPrice = { ...whole, lineItems: [{ ...whole.lineItems?.[0], pricePerUnit: null }] } as LegacyOrderRow;
    expect(() => normalizeLegacyOrder(noPrice)).toThrow('has no pricePerUnit');
    const noSubtotal = { ...whole, lineItems: [{ ...whole.lineItems?.[0], subtotal: 'nope' }] } as unknown as LegacyOrderRow;
    expect(() => normalizeLegacyOrder(noSubtotal)).toThrow('has no subtotal');
  });

  it('keeps a line item whose product ID is absent, naming it by product name instead', () => {
    const noId = { ...whole, lineItems: [{ ...whole.lineItems?.[0], productId: null }] } as LegacyOrderRow;
    expect(normalizeLegacyOrder(noId).lineItems[0].productId).toBe('Kettle Corn');
  });
});

describe('the shipped reads behind the loader', () => {
  /** A client that answers the two legacy connections and records what it was sent. */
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
    await loadLegacyCampaigns(scouts.slice(0, 1), () => legacyCampaignFetcher(campaigns.client, 'PROFILE#ada'), legacyScope,
      opts());
    await loadLegacyOrders([{ campaignId: 'CAMPAIGN#ada-fall', profileId: 'PROFILE#ada' }], () =>
      legacyOrderFetcher(orders.client, 'CAMPAIGN#ada-fall'), opts());
    expect(campaigns.asked.map((read) => read.name)).toEqual(['ListCampaignsByProfile']);
    expect(campaigns.asked[0].variables).toMatchObject({ profileId: 'PROFILE#ada', limit: 50 });
    expect(orders.asked.map((read) => read.name)).toEqual(['ListOrdersByCampaign']);
    expect(orders.asked[0].variables).toMatchObject({ campaignId: 'CAMPAIGN#ada-fall' });
  });

  it('carries a cancellation into the HTTP request, not only into the walk', async () => {
    const controller = new AbortController();
    const campaigns = capturingClient({ listCampaignsByProfile: { campaigns: [], nextToken: null } });
    const orders = capturingClient({ listOrdersByCampaign: { orders: [], nextToken: null } });
    await legacyCampaignFetcher(campaigns.client, 'PROFILE#ada', controller.signal)(null, 50);
    await legacyOrderFetcher(orders.client, 'CAMPAIGN#ada-fall', controller.signal)(null, 50);
    expect((campaigns.asked[0].context as { fetchOptions: { signal: AbortSignal } }).fetchOptions.signal).toBe(controller.signal);
    expect((orders.asked[0].context as { fetchOptions: { signal: AbortSignal } }).fetchOptions.signal).toBe(controller.signal);
    // Built without one, the read carries no signal at all.
    const plain = capturingClient({ listOrdersByCampaign: { orders: [], nextToken: null } });
    await legacyOrderFetcher(plain.client, 'CAMPAIGN#ada-fall')(null, 50);
    expect(plain.asked[0].context).toEqual({});
  });

  it('no legacy reporting module names a report endpoint at all', () => {
    const sources = ['legacyScoutDiscovery.ts', 'legacyReportLoader.ts', 'legacyConnection.ts', 'legacyUnitSummary.ts', 'legacyReportTables.ts'];
    // Call-shaped references only: the modules explain what they replace in prose,
    // and the point of the check is that none of them *calls* it.
    const offenders = sources
      .map((file) => join('src', 'lib', file))
      .filter((file) => /GET_UNIT_REPORT|REQUEST_CAMPAIGN_REPORT|getUnitReport\(|requestCampaignReport\(/.test(readFileSync(file, 'utf8')));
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
