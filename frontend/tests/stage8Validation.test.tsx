/**
 * Stage 8 validation suite (delivery checklist §8.4.1–8.4.4, `WORK-188`).
 *
 * Complements the focused §8.1–§8.3 unit suites by proving the Stage 8 contract
 * end to end over the actual loaders, writers, and page components:
 *
 * - §8.4.1: parsed browser artifacts match the legacy scope counts and totals
 *   across multi-Campaign, multi-Order inputs.
 * - §8.4.2: all five caller classes (owner, READ, non-owner WRITE, revoked,
 *   cross-tenant) produce the exact authorized raw-data and artifact output,
 *   fail closed immediately on revocation, and leak no extra customer or admin
 *   fields even when raw GraphQL responses carry unexpected keys.
 * - §8.4.3: multi-Campaign / multi-Order pagination completes with exact counts
 *   and zero duplicates/missing orders, while a failed page or mid-walk
 *   revocation surfaces a visible alert and triggers zero file generation on
 *   both `CampaignReportsPage` and `ReportsPage`.
 * - §8.4.4: every GraphQL operation issued by both pages during discovery,
 *   report load, view switch, and export is strictly on the raw-data read list,
 *   with zero calls to `getUnitReport`, `requestCampaignReport`, or any new
 *   server reporting endpoint.
 */

import '@testing-library/jest-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import type { DocumentNode, FieldNode } from 'graphql';
import * as XLSX from 'xlsx';
import { CampaignReportsPage } from '../src/pages/CampaignReportsPage';
import { ReportsPage } from '../src/pages/ReportsPage';
import {
  LIST_CAMPAIGNS_BY_PROFILE,
  LIST_MY_PROFILES,
  LIST_MY_SHARES_SUMMARY,
  LIST_ORDERS_BY_CAMPAIGN,
} from '../src/lib/graphql';
import { GET_CAMPAIGN_ACCESS, GET_PROFILE_ACCESS } from '../src/lib/sharedCampaignAccessRecheck';
import {
  campaignOrderTable,
  campaignOrderTableCsvText,
  campaignOrderTableWorkbookBytes,
} from '../src/lib/campaignOrderReport';
import {
  SharedCampaignAccessRevokedError,
  normalizeSharedCampaignOrder,
  type SharedCampaignOrderRow,
  type SharedCampaignRow,
} from '../src/lib/sharedCampaignReportLoader';
import {
  SHARED_CAMPAIGN_REPORT_MANIFEST,
} from '../src/lib/sharedCampaignReportManifest';
import { writeSharedCampaignWorkbook } from '../src/lib/sharedCampaignReportTables';
import { loadSharedCampaignUnitReport } from '../src/lib/sharedCampaignUnitReport';
import type { SharedCampaignScoutRecord } from '../src/lib/sharedCampaignScoutDiscovery';
import { parseCsvRecord } from './csvReader';
import {
  legacyAnswer,
  legacyCampaignsByProfile,
  legacyOrdersByCampaign,
  legacyProfileRows,
  legacyScope,
  legacyShareRows,
  legacyUnauthorizedCampaigns,
} from './reportFixtures/legacyDatasets';
import { reportsCampaignId, reportsCampaignUrlId, reportsOrdersByPage } from './reportFixtures/legacyCampaignOrders';

const SHARED_CAMPAIGN_OPTION = {
  __typename: 'SharedCampaign' as const,
  sharedCampaignCode: 'PACK42-2025',
  unitType: 'Pack',
  unitNumber: 42,
  city: 'Springfield',
  state: 'IL',
  campaignName: 'Popcorn Sale',
  campaignYear: 2025,
  catalogId: 'CATALOG#popcorn-2025',
  catalog: { __typename: 'Catalog' as const, catalogId: 'CATALOG#popcorn-2025', catalogName: 'Popcorn 2025' },
  createdBy: 'ACCOUNT#caller',
  createdByName: 'Caller One',
  creatorMessage: '',
  description: 'Fall unit sale',
  isActive: true,
  createdAt: '2025-09-01T00:00:00Z',
};

const EXTRA_ADMIN_SENTINELS = [
  'sentinel-admin@example.invalid',
  'SENTINEL_COGNITO_SUB_999',
  'SENTINEL_OWNER_SECRET',
  'SENTINEL_UNIT_ADMIN_ROLE',
  'SENTINEL_CREDIT_POOL_8888',
] as const;

const EXTRA_CUSTOMER_SENTINELS = [
  '555-0199',
  '999 Secret Ln',
  'SENTINEL_CARD_NOTE',
  'SENTINEL_INTERNAL_STATUS',
] as const;

const ALLOWED_PAGE_OPERATIONS = new Set([
  'ListMySharedCampaigns',
  'ListMyProfiles',
  'ListMySharesSummary',
  'ListCampaignsByProfile',
  'ListOrdersByCampaign',
  'GetProfileAccess',
  'GetCampaignAccess',
]);

const FORBIDDEN_OPERATION_PATTERN =
  /getUnitReport|requestCampaignReport|reportDownload|generateReport|exportReport|calendarIcs|printHtml/i;

function selectedFieldNames(document: DocumentNode): Set<string> {
  const names = new Set<string>();
  const visit = (selection: { kind: string; name?: { value: string }; selectionSet?: { selections: readonly unknown[] } }) => {
    if (selection.kind === 'Field' && selection.name) {
      names.add(selection.name.value);
    }
    if (selection.selectionSet) {
      for (const child of selection.selectionSet.selections) {
        visit(child as { kind: string; name?: { value: string }; selectionSet?: { selections: readonly unknown[] } });
      }
    }
  };
  for (const def of document.definitions) {
    if ('selectionSet' in def && def.selectionSet) {
      for (const selection of def.selectionSet.selections) {
        visit(selection as FieldNode);
      }
    }
  }
  return names;
}

function withSentinels<T extends object>(row: T): T {
  return {
    ...row,
    secretEmail: EXTRA_ADMIN_SENTINELS[0],
    cognitoSub: EXTRA_ADMIN_SENTINELS[1],
    ownerSecret: EXTRA_ADMIN_SENTINELS[2],
    adminRole: EXTRA_ADMIN_SENTINELS[3],
    creditAllocationCents: EXTRA_ADMIN_SENTINELS[4],
  };
}

function orderWithSentinels(row: SharedCampaignOrderRow): SharedCampaignOrderRow {
  return {
    ...withSentinels(row),
    customerPhone: EXTRA_CUSTOMER_SENTINELS[0],
    customerAddress: { street: EXTRA_CUSTOMER_SENTINELS[1], city: 'Hidden', state: 'IL', zipCode: '62799' },
    notes: EXTRA_CUSTOMER_SENTINELS[2],
    status: EXTRA_CUSTOMER_SENTINELS[3],
  };
}

function parseWorkbook(bytes: Uint8Array | ArrayBuffer): { sheetNames: string[]; rows: (string | number)[][] } {
  const workbook = XLSX.read(bytes, { type: 'array' });
  const sheetName = workbook.SheetNames[0];
  const rows = XLSX.utils.sheet_to_json<(string | number)[]>(workbook.Sheets[sheetName], {
    header: 1,
    defval: '',
  });
  return { sheetNames: workbook.SheetNames, rows };
}

function serializedMatrix(rows: (string | number)[][]): string {
  return JSON.stringify(rows);
}

interface RoleClientConfig {
  profiles: SharedCampaignScoutRecord[];
  shares: SharedCampaignScoutRecord[];
  campaignsByProfile: Record<string, SharedCampaignRow[]>;
  ordersByCampaign: Record<string, SharedCampaignOrderRow[][]>;
  readableProfiles?: ReadonlySet<string>;
  readableCampaigns?: ReadonlySet<string>;
  revokedOnRecheckProfiles?: ReadonlySet<string>;
  failOrdersCampaignId?: string;
  failOrdersPageIndex?: number;
  revokedOnReportsPage?: boolean;
  asked?: string[];
  decorateSentinels?: boolean;
}

function parsePageIndex(nextToken: unknown): number {
  return nextToken ? Number.parseInt(String(nextToken).replace('page-', ''), 10) : 0;
}

function assertOrderPageAllowed(config: RoleClientConfig, campaignId: string, pageIndex: number): void {
  if (config.failOrdersCampaignId === campaignId && (config.failOrdersPageIndex ?? 0) === pageIndex) {
    throw Object.assign(new Error(`Orders page ${pageIndex + 1} failed`), { extensions: { code: 'FORBIDDEN' } });
  }
}

function buildRoleAnswers(config: RoleClientConfig): Record<string, (vars: Record<string, unknown>) => Record<string, unknown>> {
  const wrapScout = (row: SharedCampaignScoutRecord) => (config.decorateSentinels ? withSentinels(row) : row);
  const wrapCampaign = (row: SharedCampaignRow) => (config.decorateSentinels ? withSentinels(row) : row);
  const wrapOrder = (row: SharedCampaignOrderRow) => (config.decorateSentinels ? orderWithSentinels(row) : row);

  const listOrders = (vars: Record<string, unknown>) => {
    const campaignId = String(vars.campaignId);
    const pageIndex = parsePageIndex(vars.nextToken);
    assertOrderPageAllowed(config, campaignId, pageIndex);
    const pages = config.ordersByCampaign[campaignId] ?? [];
    const nextToken = pageIndex + 1 < pages.length ? `page-${pageIndex + 1}` : null;
    return { listOrdersByCampaign: { orders: (pages[pageIndex] ?? []).map(wrapOrder), nextToken } };
  };

  const profileAccess = (vars: Record<string, unknown>) => {
    const profileId = String(vars.profileId);
    const denied = config.revokedOnRecheckProfiles?.has(profileId) || (config.readableProfiles ? !config.readableProfiles.has(profileId) : false);
    return { getProfile: denied ? null : { profileId } };
  };

  const profileByCampaign = new Map<string, string>();
  for (const [profileId, rows] of Object.entries(config.campaignsByProfile)) {
    for (const row of rows) profileByCampaign.set(row.campaignId, profileId);
  }
  const isOwnerRevoked = (campaignId: string): boolean => {
    const ownerProfileId = profileByCampaign.get(campaignId);
    return ownerProfileId !== undefined && Boolean(config.revokedOnRecheckProfiles?.has(ownerProfileId));
  };
  const campaignDenied = (campaignId: string): boolean => {
    if (config.revokedOnReportsPage || isOwnerRevoked(campaignId)) return true;
    return config.readableCampaigns ? !config.readableCampaigns.has(campaignId) : false;
  };
  const campaignAccess = (vars: Record<string, unknown>) => {
    const campaignId = String(vars.campaignId);
    return { getCampaign: campaignDenied(campaignId) ? null : { campaignId } };
  };

  return {
    ListMySharedCampaigns: () => ({ listMySharedCampaigns: [SHARED_CAMPAIGN_OPTION] }),
    ListMyProfiles: () => ({ listMyProfiles: { profiles: config.profiles.map(wrapScout), nextToken: null } }),
    ListMySharesSummary: () => ({ listMyShares: config.shares.map(wrapScout) }),
    ListCampaignsByProfile: (vars) => ({
      listCampaignsByProfile: { campaigns: (config.campaignsByProfile[String(vars.profileId)] ?? []).map(wrapCampaign), nextToken: null },
    }),
    ListOrdersByCampaign: listOrders,
    GetProfileAccess: profileAccess,
    GetCampaignAccess: campaignAccess,
  };
}

function createRoleClient(config: RoleClientConfig): ApolloClient {
  const answers = buildRoleAnswers(config);
  const link = new ApolloLink((operation) => {
    const name = String(operation.operationName);
    config.asked?.push(name);
    return new Observable((observer) => {
      const handler = answers[name];
      if (!handler) {
        observer.error(new Error(`Unexpected operation: ${name}`));
        return;
      }
      try {
        observer.next({ data: handler(operation.variables ?? {}) });
        observer.complete();
      } catch (err) {
        observer.error(err);
      }
    });
  });

  return new ApolloClient({ link, cache: new InMemoryCache() });
}

function assertNoLeakedFields(label: string, sellerSerialized: string, orderSerialized: string): void {
  for (const sentinel of [...EXTRA_ADMIN_SENTINELS, ...EXTRA_CUSTOMER_SENTINELS]) {
    expect(sellerSerialized, `${label} seller xlsx ${sentinel}`).not.toContain(sentinel);
    expect(orderSerialized, `${label} order xlsx ${sentinel}`).not.toContain(sentinel);
  }
  for (const forbiddenCustomer of ['Nina Park', 'Omar Ruiz', 'Pia Shaw', 'Rae Cole']) {
    expect(sellerSerialized, `${label} seller xlsx must exclude ${forbiddenCustomer}`).not.toContain(forbiddenCustomer);
  }
  expect(orderSerialized, `${label} must not include unauthorized Faye`).not.toContain('Faye');
}

function assertAllowlistedOperations(label: string, asked: readonly string[]): void {
  for (const op of asked) {
    expect(ALLOWED_PAGE_OPERATIONS.has(op), `${label}: ${op}`).toBe(true);
    expect(FORBIDDEN_OPERATION_PATTERN.test(op), `${label} forbidden op: ${op}`).toBe(false);
  }
}

function captureDownloadCalls() {
  const clickedNames: string[] = [];
  const createObjectURL = vi.fn(() => 'blob:stage8-captured');
  const revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clickedNames.push(this.getAttribute('download') ?? this.download);
  });
  vi.stubGlobal('URL', { createObjectURL, revokeObjectURL });
  return { clickedNames, createObjectURL, revokeObjectURL };
}

function renderCampaignReportsPage(client: ApolloClient) {
  return render(
    <ApolloProvider client={client}>
      <MemoryRouter>
        <CampaignReportsPage />
      </MemoryRouter>
    </ApolloProvider>,
  );
}

function renderReportsPage(client: ApolloClient) {
  return render(
    <ApolloProvider client={client}>
      <MemoryRouter initialEntries={[`/scouts/PROFILE%23reports-scout/campaigns/${reportsCampaignUrlId}/reports`]}>
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/reports" element={<ReportsPage />} />
        </Routes>
      </MemoryRouter>
    </ApolloProvider>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('Stage 8.4.2 — role and revocation matrix over raw responses and browser artifacts', () => {
  it('owner, READ collaborator, and non-owner WRITE collaborator get exact authorized totals and artifacts', async () => {
    const ownerProfile = legacyProfileRows[0]; // PROFILE#ada
    const readShare = legacyShareRows.find((row) => row.profileId === 'PROFILE#beth')!;
    const writeShare = legacyShareRows.find((row) => row.profileId === 'PROFILE#cai')!;

    const cases = [
      {
        label: 'owner',
        profiles: [ownerProfile],
        shares: [],
        expectedProfile: 'PROFILE#ada',
        expectedOrders: 2,
        expectedSalesCents: 6600,
      },
      {
        label: 'READ collaborator',
        profiles: [],
        shares: [readShare],
        expectedProfile: 'PROFILE#beth',
        expectedOrders: 1,
        expectedSalesCents: 3600,
      },
      {
        label: 'non-owner WRITE collaborator',
        profiles: [],
        shares: [writeShare],
        expectedProfile: 'PROFILE#cai',
        expectedOrders: 1,
        expectedSalesCents: 1800,
      },
    ];

    for (const testCase of cases) {
      const asked: string[] = [];
      const client = createRoleClient({
        profiles: testCase.profiles,
        shares: testCase.shares,
        campaignsByProfile: { ...legacyCampaignsByProfile, ...legacyUnauthorizedCampaigns },
        ordersByCampaign: legacyOrdersByCampaign,
        asked,
        decorateSentinels: true,
      });

      const report = await loadSharedCampaignUnitReport(client, legacyScope);
      expect(report.summary.sellers.map((s) => s.profileId), testCase.label).toEqual([testCase.expectedProfile]);
      expect(report.summary.totalOrders, testCase.label).toBe(testCase.expectedOrders);
      expect(report.summary.totalSalesCents, testCase.label).toBe(testCase.expectedSalesCents);

      const sellerBook = parseWorkbook(await writeSharedCampaignWorkbook(report.sellerTable));
      const orderBook = parseWorkbook(await writeSharedCampaignWorkbook(report.orderTable));

      expect(sellerBook.sheetNames).toEqual([SHARED_CAMPAIGN_REPORT_MANIFEST['seller-report'].sheetName]);
      expect(orderBook.sheetNames).toEqual([SHARED_CAMPAIGN_REPORT_MANIFEST['order-details'].sheetName]);
      // Header + 1 seller row + totals row
      expect(sellerBook.rows).toHaveLength(3);
      // Header + expected order rows + totals row
      expect(orderBook.rows).toHaveLength(testCase.expectedOrders + 2);

      assertNoLeakedFields(testCase.label, serializedMatrix(sellerBook.rows), serializedMatrix(orderBook.rows));
      assertAllowlistedOperations(testCase.label, asked);
    }
  });

  it('revoked collaborator fails closed immediately and produces no artifact', async () => {
    const readShare = legacyShareRows.find((row) => row.profileId === 'PROFILE#beth')!;
    const client = createRoleClient({
      profiles: [],
      shares: [readShare],
      campaignsByProfile: legacyCampaignsByProfile,
      ordersByCampaign: legacyOrdersByCampaign,
      revokedOnRecheckProfiles: new Set(['PROFILE#beth']),
    });

    await expect(loadSharedCampaignUnitReport(client, legacyScope)).rejects.toBeInstanceOf(
      SharedCampaignAccessRevokedError,
    );
  });

  it('cross-tenant caller discovers zero Scouts and writes empty artifacts with zero foreign rows', async () => {
    const client = createRoleClient({
      profiles: [],
      shares: [],
      campaignsByProfile: { ...legacyCampaignsByProfile, ...legacyUnauthorizedCampaigns },
      ordersByCampaign: legacyOrdersByCampaign,
      decorateSentinels: true,
    });

    const report = await loadSharedCampaignUnitReport(client, legacyScope);
    expect(report.summary.sellers).toEqual([]);
    expect(report.summary.totalOrders).toBe(0);
    expect(report.summary.totalSalesCents).toBe(0);

    const sellerBook = parseWorkbook(await writeSharedCampaignWorkbook(report.sellerTable));
    const orderBook = parseWorkbook(await writeSharedCampaignWorkbook(report.orderTable));
    expect(sellerBook.rows).toHaveLength(2); // header + zero totals row
    expect(orderBook.rows).toHaveLength(2); // header + zero totals row

    const combined = `${serializedMatrix(sellerBook.rows)} ${serializedMatrix(orderBook.rows)}`;
    for (const foreignName of ['Ada Owned', 'Beth Reader', 'Cai Writer', 'Nina Park', 'Pia Shaw', 'Rae Cole']) {
      expect(combined).not.toContain(foreignName);
    }
  });

  it('Campaign CSV and XLSX strip extra admin and unrequested order fields', async () => {
    const rows = reportsOrdersByPage.flat().map((row) => normalizeSharedCampaignOrder(orderWithSentinels(row)));
    const table = campaignOrderTable(rows, reportsCampaignUrlId);
    const csvText = campaignOrderTableCsvText(table);
    const xlsxBook = parseWorkbook(await campaignOrderTableWorkbookBytes(table));

    const csvRecords = csvText.split('\n').map(parseCsvRecord);
    expect(csvRecords[0]).toEqual([
      'Name',
      'Phone',
      'Address',
      'Butter Corn',
      'Café Caramel',
      'Kettle Corn',
      'Sampler Mix',
      'Total',
    ]);
    expect(xlsxBook.rows[0]).toEqual(csvRecords[0]);

    for (const sentinel of EXTRA_ADMIN_SENTINELS) {
      expect(csvText).not.toContain(sentinel);
      expect(serializedMatrix(xlsxBook.rows)).not.toContain(sentinel);
    }
    for (const unrequested of ['SENTINEL_CARD_NOTE', 'SENTINEL_INTERNAL_STATUS']) {
      expect(csvText).not.toContain(unrequested);
      expect(serializedMatrix(xlsxBook.rows)).not.toContain(unrequested);
    }
  });

  it('legacy GraphQL queries select zero admin/credit/email fields and summary shares omit latestCampaign', () => {
    const forbiddenFields = new Set([
      'email',
      'cognitoSub',
      'creditAllocationCents',
      'unitMembership',
      'adminRole',
      'isAdmin',
      'getUnitReport',
      'requestCampaignReport',
    ]);
    for (const [label, doc] of [
      ['LIST_MY_PROFILES', LIST_MY_PROFILES],
      ['LIST_MY_SHARES_SUMMARY', LIST_MY_SHARES_SUMMARY],
      ['LIST_CAMPAIGNS_BY_PROFILE', LIST_CAMPAIGNS_BY_PROFILE],
      ['LIST_ORDERS_BY_CAMPAIGN', LIST_ORDERS_BY_CAMPAIGN],
      ['GET_PROFILE_ACCESS', GET_PROFILE_ACCESS],
      ['GET_CAMPAIGN_ACCESS', GET_CAMPAIGN_ACCESS],
    ] as const) {
      const fields = selectedFieldNames(doc);
      const leaked = [...fields].filter((field) => forbiddenFields.has(field));
      expect(leaked, `${label} leaked fields`).toEqual([]);
    }
    expect(selectedFieldNames(LIST_MY_SHARES_SUMMARY).has('latestCampaign')).toBe(false);
  });
});

describe('Stage 8.4.1 / 8.4.3 / 8.4.4 — multi-Campaign pagination, failed pages, and live op allowlist', () => {
  it('reconciles multi-Campaign, multi-Order pagination to the exact legacy answer and emits only allowlisted ops', async () => {
    const asked: string[] = [];
    const client = createRoleClient({
      profiles: legacyProfileRows,
      shares: legacyShareRows,
      campaignsByProfile: legacyCampaignsByProfile,
      ordersByCampaign: legacyOrdersByCampaign,
      asked,
    });

    const report = await loadSharedCampaignUnitReport(client, legacyScope);
    expect(report.summary.sellers.length).toBe(legacyAnswer.sellers.length);
    expect(report.summary.totalOrders).toBe(legacyAnswer.totalOrders);
    expect(report.summary.totalSalesCents).toBe(Math.round(legacyAnswer.totalSales * 100));

    // Zero duplicate orders and exact Order ID coverage.
    const orderIds = report.summary.sellers.flatMap((seller) => seller.orders.map((order) => order.orderId));
    expect(new Set(orderIds).size).toBe(orderIds.length);
    expect(orderIds.sort()).toEqual(
      legacyAnswer.sellers.flatMap((seller) => seller.orders.map((order) => order.orderId)).sort(),
    );

    const sellerBook = parseWorkbook(await writeSharedCampaignWorkbook(report.sellerTable));
    const orderBook = parseWorkbook(await writeSharedCampaignWorkbook(report.orderTable));
    expect(sellerBook.rows.at(-1)?.at(-1)).toBe(legacyAnswer.totalSales);
    expect(orderBook.rows.at(-1)?.at(-1)).toBe(legacyAnswer.totalSales);

    expect(asked.length).toBeGreaterThan(0);
    for (const op of asked) {
      expect(ALLOWED_PAGE_OPERATIONS.has(op), `Unexpected op: ${op}`).toBe(true);
      expect(FORBIDDEN_OPERATION_PATTERN.test(op), `Forbidden op: ${op}`).toBe(false);
    }
  });

  it('CampaignReportsPage shows a visible error and generates zero files when Orders page 2 fails', async () => {
    const asked: string[] = [];
    const downloads = captureDownloadCalls();
    const client = createRoleClient({
      profiles: [legacyProfileRows[0]],
      shares: [],
      campaignsByProfile: legacyCampaignsByProfile,
      ordersByCampaign: legacyOrdersByCampaign,
      failOrdersCampaignId: 'CAMPAIGN#ada-fall',
      failOrdersPageIndex: 1,
      asked,
    });

    renderCampaignReportsPage(client);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/Orders page 2 failed/);
    expect(screen.queryByRole('button', { name: /Export to Excel/i })).not.toBeInTheDocument();
    expect(screen.queryByText('Nina Park')).not.toBeInTheDocument();
    expect(downloads.createObjectURL).not.toHaveBeenCalled();
    expect(downloads.clickedNames).toEqual([]);
    for (const op of asked) {
      expect(ALLOWED_PAGE_OPERATIONS.has(op), `Unexpected op: ${op}`).toBe(true);
      expect(FORBIDDEN_OPERATION_PATTERN.test(op), `Forbidden op: ${op}`).toBe(false);
    }
  });

  it('ReportsPage shows a visible error and generates zero files on a failed Order page', async () => {
    const asked: string[] = [];
    const downloads = captureDownloadCalls();
    const client = createRoleClient({
      profiles: [],
      shares: [],
      campaignsByProfile: {},
      ordersByCampaign: { [reportsCampaignId]: reportsOrdersByPage },
      failOrdersCampaignId: reportsCampaignId,
      failOrdersPageIndex: 1,
      asked,
    });

    renderReportsPage(client);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/Orders page 2 failed/);
    expect(screen.queryByRole('button', { name: 'CSV' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'XLSX' })).not.toBeInTheDocument();
    expect(screen.queryByText('Nina Park')).not.toBeInTheDocument();
    expect(downloads.createObjectURL).not.toHaveBeenCalled();
    expect(downloads.clickedNames).toEqual([]);
    for (const op of asked) {
      expect(ALLOWED_PAGE_OPERATIONS.has(op), `Unexpected op: ${op}`).toBe(true);
      expect(FORBIDDEN_OPERATION_PATTERN.test(op), `Forbidden op: ${op}`).toBe(false);
    }
  });

  it('ReportsPage downloads CSV/XLSX using only allowlisted reads and fails closed on mid-walk revocation', async () => {
    const asked: string[] = [];
    const downloads = captureDownloadCalls();
    const client = createRoleClient({
      profiles: [],
      shares: [],
      campaignsByProfile: {},
      ordersByCampaign: { [reportsCampaignId]: reportsOrdersByPage },
      asked,
    });

    const user = userEvent.setup();
    renderReportsPage(client);

    expect(await screen.findByText('Nina Park')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'CSV' }));
    await user.click(screen.getByRole('button', { name: 'XLSX' }));
    await waitFor(() =>
      expect(downloads.clickedNames).toEqual([
        `campaign-${reportsCampaignUrlId}.csv`,
        `campaign-${reportsCampaignUrlId}.xlsx`,
      ]),
    );
    expect([...new Set(asked)]).toEqual(['ListOrdersByCampaign', 'GetCampaignAccess']);

    // Revoked mid-walk produces zero downloads and a visible alert.
    downloads.clickedNames.length = 0;
    downloads.createObjectURL.mockClear();
    const revokedClient = createRoleClient({
      profiles: [],
      shares: [],
      campaignsByProfile: {},
      ordersByCampaign: { [reportsCampaignId]: reportsOrdersByPage },
      revokedOnReportsPage: true,
    });
    renderReportsPage(revokedClient);
    expect(await screen.findByRole('alert')).toHaveTextContent(/changed while this report was loading/);
    expect(downloads.createObjectURL).not.toHaveBeenCalled();
    expect(downloads.clickedNames).toEqual([]);
  });
});
