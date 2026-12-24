/**
 * The browser unit report end to end over the raw reads (§8.2.6, `WEB-MIG-01`).
 *
 * Every record here comes through the same three reads the page will issue —
 * `listMyProfiles` + `listMyShares`, `listCampaignsByProfile`, and
 * `listOrdersByCampaign` — and the assembled summary is held to the recorded
 * `getUnitReport` answer for the same records. Revoked and cross-tenant Scouts
 * prove the boundary: they are neither read nor reported.
 */

import { describe, it, expect } from 'vitest';
import { loadSharedCampaignUnitReport, sharedCampaignScopeOfCampaign } from './sharedCampaignUnitReport';
import { SharedCampaignAccessRevokedError } from './sharedCampaignReportLoader';
import { sharedCampaignDollars } from './sharedCampaignUnitSummary';
import {
  legacyAnswer,
  legacyCampaignsByProfile,
  legacyCrossTenantCampaign,
  legacyOrdersByCampaign,
  legacyProfileRows,
  legacyScope,
  legacyShareRows,
  legacyUnauthorizedCampaigns,
  legacyUnauthorizedOrders,
} from '../../tests/reportFixtures/legacyDatasets';

function operationNameOf(document: { definitions: readonly { operation?: string; name?: { value?: string } }[] }): string {
  return String(document.definitions.find((d) => d.operation === 'query')?.name?.value ?? '');
}

function orderPageAt(campaignId: string, nextToken: unknown): { orders: unknown[]; nextToken: string | null } {
  const pages = campaignId === 'CAMPAIGN#faye-fall' ? legacyUnauthorizedOrders : legacyOrdersByCampaign[campaignId];
  const rows = pages ?? [[]];
  const pageIndex = nextToken ? Number.parseInt(String(nextToken).slice(6), 10) : 0;
  return {
    orders: rows[pageIndex] ?? [],
    nextToken: nextTokenFor(rows.length, pageIndex),
  };
}

function nextTokenFor(total: number, pageIndex: number): string | null {
  return pageIndex + 1 < total ? `token-${pageIndex + 1}` : null;
}

function campaignRowsFor(profileId: string, deniedProfileIds?: readonly string[]) {
  if (deniedProfileIds?.includes(profileId)) return [];
  return [...(legacyCampaignsByProfile[profileId] ?? []), ...(legacyUnauthorizedCampaigns[profileId] ?? [])];
}

/** A fake Apollo client over the fixture records, recording which profiles were read. */
function fixtureClient(overrides: {
  shares?: typeof legacyShareRows;
  onOrderPage?: (campaignId: string) => void;
  onCampaignPage?: (profileId: string) => void;
  deniedProfileIds?: readonly string[];
} = {}) {
  const asked: { operation: string; profileId?: string; campaignId?: string }[] = [];
  const handlers: Record<string, (v: Record<string, unknown>) => unknown> = {
    ListMyProfiles: () => ({ listMyProfiles: { profiles: legacyProfileRows, nextToken: null } }),
    ListMySharesSummary: () => ({ listMyShares: overrides.shares ?? legacyShareRows }),
    ListCampaignsByProfile: (v) => {
      const profileId = String(v.profileId);
      asked.push({ operation: 'ListCampaignsByProfile', profileId });
      overrides.onCampaignPage?.(profileId);
      return { listCampaignsByProfile: { campaigns: campaignRowsFor(profileId, overrides.deniedProfileIds), nextToken: null } };
    },
    ListOrdersByCampaign: (v) => {
      const campaignId = String(v.campaignId);
      asked.push({ operation: 'ListOrdersByCampaign', campaignId });
      if (campaignId === legacyCrossTenantCampaign.campaignId) return { listOrdersByCampaign: { orders: [], nextToken: null } };
      overrides.onOrderPage?.(campaignId);
      return { listOrdersByCampaign: orderPageAt(campaignId, v.nextToken) };
    },
    GetCampaignAccess: (v) => ({
      getCampaign:
        Object.values(legacyCampaignsByProfile)
          .flat()
          .find((campaign) => campaign.campaignId === v.campaignId) ?? null,
    }),
    GetProfileAccess: (v) => ({
      getProfile: overrides.deniedProfileIds?.includes(String(v.profileId))
        ? null
        : { profileId: String(v.profileId) },
    }),
  };
  const client = {
    query: async (request: { query: Parameters<typeof operationNameOf>[0]; variables: Record<string, unknown> }) => {
      const name = operationNameOf(request.query);
      asked.push({ operation: name });
      const handler = handlers[name];
      if (!handler) throw new Error(`unexpected operation ${name}`);
      return { data: handler(request.variables) };
    },
  } as never;
  return { client, asked };
}

describe('loadSharedCampaignUnitReport', () => {
  it('assembles the endpoint answer from discovery, scoped campaigns, and orders', async () => {
    const { client, asked } = fixtureClient();
    const { summary, sellerTable, orderTable } = await loadSharedCampaignUnitReport(client, legacyScope);

    expect(summary.sellers.map((s) => s.profileId)).toEqual(legacyAnswer.sellers.map((s) => s.profileId));
    expect(sharedCampaignDollars(summary.totalSalesCents)).toBe(legacyAnswer.totalSales);
    expect(summary.totalOrders).toBe(legacyAnswer.totalOrders);
    // The duplicate Dana share is one Scout, and revoked/cross-tenant Faye is never read.
    expect(asked.filter((a) => a.operation === 'ListCampaignsByProfile' && a.profileId === 'PROFILE#dana').length).toBe(1);
    expect(asked.some((a) => a.profileId === 'PROFILE#faye' || a.campaignId === 'CAMPAIGN#faye-fall')).toBe(false);
    expect(asked.some((a) => a.operation === 'GetUnitReport')).toBe(false);

    // The two exports read the same summary: one row per seller in Seller Report,
    // and the same order count as the endpoint in Order Details.
    expect(sellerTable.rows.length).toBe(legacyAnswer.sellers.length);
    expect(orderTable.rows.length).toBe(legacyAnswer.totalOrders);
  });

  it('stops the load when a Scout is revoked while its Orders are being read', async () => {
    const { client } = fixtureClient();
    type FakeRequest = { query: Parameters<typeof operationNameOf>[0]; variables: Record<string, unknown> };
    const originalQuery = (client as { query: (r: FakeRequest) => Promise<unknown> }).query.bind(client);
    let shares = [...legacyShareRows];
    const revokingClient = {
      query: async (request: FakeRequest) => {
        const name = operationNameOf(request.query);
        if (name === 'ListOrdersByCampaign' && request.variables.campaignId === 'CAMPAIGN#ada-fall') {
          shares = shares.filter((share) => share.profileId !== 'PROFILE#beth');
        }
        if (name === 'ListMySharesSummary') return { data: { listMyShares: shares } };
        return originalQuery(request);
      },
    } as never;
    await expect(loadSharedCampaignUnitReport(revokingClient, legacyScope)).rejects.toBeInstanceOf(SharedCampaignAccessRevokedError);
  });

  it('keeps only active-or-inactive campaigns inside the selected unit and catalog scope', async () => {
    const { client } = fixtureClient();
    const { summary } = await loadSharedCampaignUnitReport(client, legacyScope);
    // Ada's spring campaign and Erin's Troop 7 campaign are outside Pack 42's Popcorn Sale.
    const ada = summary.sellers.find((seller) => seller.profileId === 'PROFILE#ada');
    expect(ada?.orders.map((order) => order.orderId)).toEqual(['ORDER#ada-1', 'ORDER#ada-2']);
    // Erin's inactive Pack 42 campaign is in scope (the resolver applies no isActive
    // filter); her Troop 7 campaign is not.
    const erin = summary.sellers.find((seller) => seller.profileId === 'PROFILE#erin');
    expect(erin?.orders.map((order) => order.campaignId)).toEqual(['CAMPAIGN#erin-fall']);
  });

  it('fails closed when a Scout is revoked mid-walk and her campaign read answers an empty page beside another Scout\'s valid rows', async () => {
    let revoked = false;
    const { client } = fixtureClient({
      onOrderPage: (campaignId) => {
        if (campaignId === 'CAMPAIGN#ada-fall') revoked = true;
      },
      onCampaignPage: (profileId) => {
        if (profileId === 'PROFILE#beth' && !revoked) return;
      },
    });
    const bethDenials: Record<string, unknown> = {
      ListCampaignsByProfile: { data: { listCampaignsByProfile: { campaigns: [], nextToken: null } } },
      GetProfileAccess: { data: { getProfile: null } },
    };
    const isBethCampaignCheck = (name: string, campaignId: unknown) =>
      name === 'GetCampaignAccess' && campaignId === 'CAMPAIGN#beth-fall';
    const deniedResponse = (name: string, variables: Record<string, unknown>) => {
      if (variables.profileId === 'PROFILE#beth') return bethDenials[name];
      return isBethCampaignCheck(name, variables.campaignId) ? { data: { getCampaign: null } } : undefined;
    };
    const midWalkDenied = (name: string, variables: Record<string, unknown> | undefined, isRevoked: boolean) =>
      isRevoked ? deniedResponse(name, variables ?? {}) : undefined;
    const originalQuery = (client as { query: (r: unknown) => Promise<unknown> }).query.bind(client);
    const midWalkRevokedClient = {
      query: async (request: { query: Parameters<typeof operationNameOf>[0]; variables: Record<string, unknown> }) =>
        // Beth's share is revoked while Ada's orders load; listMyShares lags behind,
        // and Beth's campaign/profile reads answer the deployed denial shapes.
        midWalkDenied(operationNameOf(request.query), request.variables, revoked) ?? originalQuery(request),
    } as never;
    await expect(loadSharedCampaignUnitReport(midWalkRevokedClient, legacyScope)).rejects.toBeInstanceOf(SharedCampaignAccessRevokedError);
  });

  it('still checks getProfile for a Scout whose campaign read returned an empty page', async () => {
    const profileProbes: string[] = [];
    const { client } = fixtureClient({ deniedProfileIds: ['PROFILE#beth'] });
    const originalQuery = (client as { query: (r: unknown) => Promise<unknown> }).query.bind(client);
    const spyingClient = {
      query: async (request: { query: Parameters<typeof operationNameOf>[0]; variables: Record<string, unknown> }) => {
        if (operationNameOf(request.query) === 'GetProfileAccess') {
          profileProbes.push(String(request.variables.profileId));
        }
        return originalQuery(request);
      },
    } as never;
    await expect(loadSharedCampaignUnitReport(spyingClient, legacyScope)).rejects.toBeInstanceOf(SharedCampaignAccessRevokedError);
    expect(profileProbes).toContain('PROFILE#beth');
  });

  it('fails closed through getCampaign even when the eventually consistent listMyShares index still lists the share', async () => {
    const { client } = fixtureClient();
    const originalQuery = (client as { query: (r: unknown) => Promise<unknown> }).query.bind(client);
    const laggingIndexClient = {
      query: async (request: { query: Parameters<typeof operationNameOf>[0]; variables: Record<string, unknown> }) => {
        if (operationNameOf(request.query) === 'GetCampaignAccess') return { data: { getCampaign: null } };
        return originalQuery(request);
      },
    } as never;
    await expect(loadSharedCampaignUnitReport(laggingIndexClient, legacyScope)).rejects.toBeInstanceOf(SharedCampaignAccessRevokedError);
  });

  it('reports one cumulative progress count across discovery, campaign, and order phases', async () => {
    const { client } = fixtureClient();
    const progress: { pages: number; rows: number }[] = [];
    await loadSharedCampaignUnitReport(client, legacyScope, { onProgress: (next) => progress.push(next) });
    expect(progress.length).toBeGreaterThan(1);
    const pages = progress.map((entry) => entry.pages);
    expect(pages).toEqual([...pages].sort((a, b) => a - b));
    expect(pages[0]).toBe(1);
  });

  it('maps a shared campaign to the exact legacy scope', () => {
    expect(
      sharedCampaignScopeOfCampaign({
        unitType: 'Pack',
        unitNumber: 42,
        city: 'Springfield',
        state: 'IL',
        campaignName: 'Popcorn Sale',
        campaignYear: 2025,
        catalogId: 'CATALOG#popcorn-2025',
      }),
    ).toEqual(legacyScope);
  });

  it('skips the intermediate discovery walk and redundant getProfile probes for covered Scouts', async () => {
    const scoutCount = 50;
    const profileIds = Array.from({ length: scoutCount }, (_, index) => `PROFILE#scout-${index}`);
    const campaigns = profileIds.map((profileId, index) => ({
      campaignId: `CAMPAIGN#scout-${index}`,
      profileId,
      campaignName: legacyScope.campaignName,
      campaignYear: legacyScope.campaignYear,
      catalogId: legacyScope.catalogId,
      unitType: legacyScope.unitType,
      unitNumber: legacyScope.unitNumber,
      city: legacyScope.city,
      state: legacyScope.state,
      isActive: true,
    }));
    const counts: Record<string, number> = {};
    const record = (name: string) => {
      counts[name] = (counts[name] ?? 0) + 1;
    };
    const handlers: Record<string, (variables: Record<string, unknown>) => unknown> = {
      ListMyProfiles: () => ({
        listMyProfiles: {
          profiles: profileIds.map((profileId) => ({
            profileId,
            ownerAccountId: 'ACCOUNT#me',
            sellerName: profileId,
            isOwner: true,
            permissions: ['READ', 'WRITE'],
          })),
          nextToken: null,
        },
      }),
      ListMySharesSummary: () => ({ listMyShares: [] }),
      ListCampaignsByProfile: (variables) => ({
        listCampaignsByProfile: {
          campaigns: campaigns.filter((c) => c.profileId === variables.profileId),
          nextToken: null,
        },
      }),
      ListOrdersByCampaign: () => ({ listOrdersByCampaign: { orders: [], nextToken: null } }),
      GetCampaignAccess: (variables) => ({ getCampaign: { campaignId: variables.campaignId } }),
      GetProfileAccess: (variables) => ({ getProfile: { profileId: variables.profileId } }),
    };
    const client = {
      query: async (request: { query: Parameters<typeof operationNameOf>[0]; variables: Record<string, unknown> }) => {
        const name = operationNameOf(request.query);
        record(name);
        const handler = handlers[name];
        if (!handler) throw new Error(`unexpected operation ${name}`);
        return { data: handler(request.variables) };
      },
    } as never;

    await loadSharedCampaignUnitReport(client, legacyScope);

    expect(counts.ListMyProfiles).toBe(2);
    expect(counts.ListMySharesSummary).toBe(2);
    expect(counts.GetProfileAccess ?? 0).toBe(0);
    expect(counts.GetCampaignAccess).toBe(scoutCount);
    expect(Object.values(counts).reduce((sum, n) => sum + n, 0)).toBe(154);
  });
});
