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
import { loadLegacyUnitReport, legacyScopeOfCampaign } from './legacyUnitReport';
import { LegacyAccessRevokedError } from './legacyReportLoader';
import { legacyDollars } from './legacyUnitSummary';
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

/** A fake Apollo client over the fixture records, recording which profiles were read. */
function fixtureClient(overrides: {
  shares?: typeof legacyShareRows;
  onOrderPage?: (campaignId: string) => void;
} = {}) {
  const asked: { operation: string; profileId?: string; campaignId?: string }[] = [];
  const handlers: Record<string, (v: Record<string, unknown>) => unknown> = {
    ListMyProfiles: () => ({ listMyProfiles: { profiles: legacyProfileRows, nextToken: null } }),
    ListMyShares: () => ({ listMyShares: overrides.shares ?? legacyShareRows }),
    ListCampaignsByProfile: (v) => {
      const profileId = String(v.profileId);
      asked.push({ operation: 'ListCampaignsByProfile', profileId });
      const rows = [...(legacyCampaignsByProfile[profileId] ?? []), ...(legacyUnauthorizedCampaigns[profileId] ?? [])];
      return { listCampaignsByProfile: { campaigns: rows, nextToken: null } };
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

describe('loadLegacyUnitReport', () => {
  it('assembles the endpoint answer from discovery, scoped campaigns, and orders', async () => {
    const { client, asked } = fixtureClient();
    const { summary, sellerTable, orderTable } = await loadLegacyUnitReport(client, legacyScope);

    expect(summary.sellers.map((s) => s.profileId)).toEqual(legacyAnswer.sellers.map((s) => s.profileId));
    expect(legacyDollars(summary.totalSalesCents)).toBe(legacyAnswer.totalSales);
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
        if (name === 'ListMyShares') return { data: { listMyShares: shares } };
        return originalQuery(request);
      },
    } as never;
    await expect(loadLegacyUnitReport(revokingClient, legacyScope)).rejects.toBeInstanceOf(LegacyAccessRevokedError);
  });

  it('keeps only active-or-inactive campaigns inside the selected unit and catalog scope', async () => {
    const { client } = fixtureClient();
    const { summary } = await loadLegacyUnitReport(client, legacyScope);
    // Ada's spring campaign and Erin's Troop 7 campaign are outside Pack 42's Popcorn Sale.
    const ada = summary.sellers.find((seller) => seller.profileId === 'PROFILE#ada');
    expect(ada?.orders.map((order) => order.orderId)).toEqual(['ORDER#ada-1', 'ORDER#ada-2']);
    // Erin's inactive Pack 42 campaign is in scope (the resolver applies no isActive
    // filter); her Troop 7 campaign is not.
    const erin = summary.sellers.find((seller) => seller.profileId === 'PROFILE#erin');
    expect(erin?.orders.map((order) => order.campaignId)).toEqual(['CAMPAIGN#erin-fall']);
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
    await expect(loadLegacyUnitReport(laggingIndexClient, legacyScope)).rejects.toBeInstanceOf(LegacyAccessRevokedError);
  });

  it('reports one cumulative progress count across discovery, campaign, and order phases', async () => {
    const { client } = fixtureClient();
    const progress: { pages: number; rows: number }[] = [];
    await loadLegacyUnitReport(client, legacyScope, { onProgress: (next) => progress.push(next) });
    expect(progress.length).toBeGreaterThan(1);
    const pages = progress.map((entry) => entry.pages);
    expect(pages).toEqual([...pages].sort((a, b) => a - b));
    expect(pages[0]).toBe(1);
  });

  it('maps a shared campaign to the exact legacy scope', () => {
    expect(
      legacyScopeOfCampaign({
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
});
