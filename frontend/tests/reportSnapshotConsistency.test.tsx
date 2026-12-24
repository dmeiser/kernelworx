import { beforeEach, describe, expect, it, vi } from 'vitest';
import { configure, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { InventoryReportPage } from '../src/pages/InventoryReportPage';
import { ScoutReportPage } from '../src/pages/ScoutReportPage';
import { SellerReportPage } from '../src/pages/SellerReportPage';
import { ShowSellReportPage } from '../src/pages/ShowSellReportPage';
import { WeOweReportPage } from '../src/pages/WeOweReportPage';
import {
  GET_INVENTORY_POSITION_WATERMARKS,
  GET_INVENTORY_POSITIONS,
  GET_SCOUT_CUSTODY_BALANCE_WATERMARKS,
  GET_SCOUT_CUSTODY_BALANCES,
  GET_SHOW_AND_SELL,
  GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
  GET_UNIT,
  GET_UNIT_CAMPAIGN,
  GET_UNIT_CAMPAIGN_CATALOG,
  GET_WE_OWE_OBLIGATION,
  LIST_CAMPAIGNS_BY_PROFILE,
  LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_ORDER_LINES,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
  LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  LIST_SHOW_AND_SELL_SALE_WATERMARKS,
  LIST_SHOW_AND_SELL_SALES,
  LIST_SHOW_AND_SELL_SIGNUP_WATERMARKS,
  LIST_SHOW_AND_SELL_SIGNUPS,
  LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS,
  LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS,
  LIST_UNIT_CAMPAIGN_ORDER_LINES,
  LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS,
  LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS,
  LIST_WE_OWE_OBLIGATION_WATERMARKS,
  LIST_WE_OWE_OBLIGATIONS,
  MY_SCOUT_CUSTODY,
  MY_SCOUT_CUSTODY_SCOPES,
} from '../src/lib/graphql';
import { REPORT_DEFAULT_PAGE_SIZE, REPORT_MAX_PAGE_SIZE } from '../src/lib/reportLoader';
import { reportRead, verifyVersionPicture } from '../src/lib/reportScreen';
import {
  ReportValidationError,
  assertVersionMatch,
  assertVersionPictureUnchanged,
  collectVersions,
  participantCreditSource,
  sellerCreditSource,
} from '../src/lib/reportValidation';
import { campaignFixture, catalogViewFixture, membershipFixture, unitFixture } from './helpers/unitFixtures';

const UNIT_ID = 'UNIT-3149';
const CAMPAIGN_ID = 'UNITCAMP-fall';
const SCOUT_CAMPAIGN_ID = 'CAMPAIGN#devon';
const PROFILE_ID = 'PROFILE#devon';
const EVENT_ID = 'SS-fall';
const PAGE = { limit: REPORT_DEFAULT_PAGE_SIZE };
const WATERMARK_PAGE = { limit: REPORT_MAX_PAGE_SIZE };

configure({ asyncUtilTimeout: 10000 });

beforeEach(() => {
  vi.stubGlobal('crypto', { randomUUID: () => 'test-idem' });
});

function connection(field: string, items: readonly unknown[]) {
  return { [field]: { items, pageInfo: { endCursor: null, hasNextPage: false } } };
}

function read(query: unknown, variables: Record<string, unknown>, data: unknown) {
  return { request: { query, variables }, result: { data } };
}

function expectArtifactsDisabled() {
  for (const kind of ['csv', 'xlsx', 'print']) {
    expect(screen.getByTestId(`report-${kind}`)).toBeDisabled();
  }
  expect(screen.getByTestId('report-retry')).toBeInTheDocument();
}

describe('snapshot version helpers (ARCH-1)', () => {
  it('detects added, removed, and changed keys', () => {
    expect(() => assertVersionPictureUnchanged({ 'balance:a': 1 }, { 'balance:a': 1 })).not.toThrow();
    expect(() => assertVersionPictureUnchanged({ 'balance:a': 1 }, { 'balance:a': 2 })).toThrow(ReportValidationError);
    expect(() => assertVersionPictureUnchanged({ 'balance:a': 1 }, {})).toThrow(/disappeared/);
    expect(() => assertVersionPictureUnchanged({}, { 'participant-credit:e': 2 })).toThrow(/appeared/);
    expect(() => assertVersionMatch('obligation:o1', 1, 2)).toThrow(/moved from version 1 to 2/);
    expect(() => assertVersionMatch('obligation:o1', 1, undefined)).toThrow(/disappeared/);
  });

  it('detects reopen status flips even when versionNumber and eventVersion are unchanged', () => {
    const sellerBefore = collectVersions([{ allocationId: 'A1', versionNumber: 1, status: 'APPROVED' }], sellerCreditSource);
    const sellerAfter = collectVersions([{ allocationId: 'A1', versionNumber: 1, status: 'SUSPENDED' }], sellerCreditSource);
    expect(() => assertVersionPictureUnchanged(sellerBefore, sellerAfter)).toThrow(/disappeared/);

    const scoutBefore = collectVersions(
      [{ showAndSellId: 'SS-1', campaignId: 'C1', profileId: 'P1', unitCampaignId: 'UC-1', eventVersion: 4, creditState: 'APPROVED' }],
      participantCreditSource,
    );
    const scoutAfter = collectVersions(
      [{ showAndSellId: 'SS-1', campaignId: 'C1', profileId: 'P1', unitCampaignId: 'UC-1', eventVersion: 4, creditState: 'SUSPENDED' }],
      participantCreditSource,
    );
    expect(() => assertVersionPictureUnchanged(scoutBefore, scoutAfter)).toThrow(/disappeared/);
  });

  it('fails explicitly when verifyVersionPicture receives unversioned reads', async () => {
    const unversioned = reportRead({ label: 'Unversioned', query: LIST_WE_OWE_OBLIGATIONS, field: 'weOweObligations' });
    await expect(verifyVersionPicture({} as never, [unversioned], {}, { scope: {} })).rejects.toThrow(/missing on: Unversioned/);
  });
});

describe('cross-connection snapshot consistency refusal (ARCH-1)', () => {
  it('refuses InventoryReportPage when a stock transfer commits between balance and custody reads', async () => {
    const balance = (version: number, kernelPhysicalQty: number) => ({
      __typename: 'InventoryPosition',
      unitCampaignId: CAMPAIGN_ID,
      productId: 'PROD#cheese',
      kernelPhysicalQty,
      soldInPossessionQty: 0,
      councilOnOrderQty: 0,
      version,
      createdAt: '2026-01-05T15:00:00Z',
      updatedAt: '2026-01-05T15:00:00Z',
      sellableKernelQty: kernelPhysicalQty,
      assignedOpenQty: 0,
      unassignedKernelQty: kernelPhysicalQty,
      assignmentOverageQty: 0,
      withScoutQty: 0,
      totalUnitOwnedUndeliveredQty: kernelPhysicalQty,
    });
    const custody = (version: number, withScoutQty: number) => ({
      __typename: 'ScoutCustodyBalance',
      unitCampaignId: CAMPAIGN_ID,
      productId: 'PROD#cheese',
      profileId: PROFILE_ID,
      campaignId: SCOUT_CAMPAIGN_ID,
      withScoutQty,
      version,
      createdAt: '2026-01-05T15:00:00Z',
      updatedAt: '2026-01-05T15:00:00Z',
    });
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_UNIT, { unitId: UNIT_ID }, { unit: unitFixture({ unitId: UNIT_ID, councilNeedBasis: 'PHYSICAL_STOCK' }) }),
      read(GET_UNIT_CAMPAIGN_CATALOG, { unitCampaignId: CAMPAIGN_ID }, { unitCampaignCatalog: catalogViewFixture() }),
      read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100 } }, connection('unitCampaignRoster', [])),
      // Pass 1: balance v1 (30 physical) before transfer, custody v2 (10 with scout) after transfer.
      read(GET_INVENTORY_POSITIONS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: PAGE }, connection('inventoryPositions', [balance(1, 30)])),
      read(GET_SCOUT_CUSTODY_BALANCES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('scoutCustodyBalances', [custody(2, 10)])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: PAGE }, connection('unitCampaignOrderLines', [])),
      // Pass 2 verification: balance is now v2 (20 physical).
      read(GET_INVENTORY_POSITION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productIds: undefined, page: WATERMARK_PAGE }, connection('inventoryPositions', [balance(2, 20)])),
      read(GET_SCOUT_CUSTODY_BALANCE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('scoutCustodyBalances', [custody(2, 10)])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('weOweObligations', [])),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, productId: undefined, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/inventory`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/inventory" element={<InventoryReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/moved from version 1 to 2/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('inventory-table')).toBeNull();
  });

  it('refuses ScoutReportPage when finalization commits between credit and pending reads (zero rows in both)', async () => {
    const creditRow = {
      __typename: 'ParticipantSalesCredit',
      showAndSellId: EVENT_ID,
      unitCampaignId: CAMPAIGN_ID,
      campaignId: SCOUT_CAMPAIGN_ID,
      profileId: PROFILE_ID,
      actualMinutes: 60,
      amountCents: 1500,
      creditState: 'APPROVED',
      eventVersion: 5,
      updatedAt: '2026-03-07T22:00:00Z',
    };
    const mocks = [
      read(LIST_MY_PROFILES, { limit: 100 }, { listMyProfiles: { __typename: 'ProfileConnection', profiles: [{ __typename: 'SellerProfile', profileId: PROFILE_ID, sellerName: 'Devon', ownerAccountId: 'acct-1', isOwner: true, permissions: ['READ', 'WRITE'], latestCampaign: null, createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' }], nextToken: null } }),
      read(LIST_MY_SHARES, {}, { listMyShares: [] }),
      read(LIST_CAMPAIGNS_BY_PROFILE, { profileId: PROFILE_ID, limit: 100, nextToken: null }, { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [{ __typename: 'Campaign', campaignId: SCOUT_CAMPAIGN_ID, profileId: PROFILE_ID, campaignName: 'Devon Fall', campaignYear: 2026, startDate: '2026-03-01', endDate: '2026-03-31', catalogId: 'CAT-1', unitType: 'Unit', unitNumber: '12', city: 'X', state: 'OR', sharedCampaignCode: 'CODE-1', isActive: true, unitCampaignId: CAMPAIGN_ID }], nextToken: null } }),
      { ...read(MY_SCOUT_CUSTODY_SCOPES, { profileId: PROFILE_ID }, { myScoutCustodyScopes: [] }), maxUsageCount: Number.POSITIVE_INFINITY },
      { ...read(MY_SCOUT_CUSTODY, { profileId: PROFILE_ID, unitCampaignId: CAMPAIGN_ID }, { myScoutCustody: [] }), maxUsageCount: Number.POSITIVE_INFINITY },
      // Pass 1: event absent from both credit and pending.
      read(LIST_SCOUT_CAMPAIGN_ORDER_LINES, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, productId: undefined, fulfilled: undefined, page: PAGE }, connection('scoutCampaignOrderLines', [])),
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, creditState: undefined, page: PAGE }, connection('scoutCampaignCreditAllocations', [])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('scoutCampaignPendingAllocations', [])),
      // Pass 2 verification: finalized event now appears in credit!
      read(LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, productId: undefined, fulfilled: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignOrderLines', [])),
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, creditState: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignCreditAllocations', [creditRow])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('scoutCampaignPendingAllocations', [])),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/show-sell/campaigns/${CAMPAIGN_ID}/scout-report/${encodeURIComponent(PROFILE_ID)}`]}>
          <Routes>
            <Route path="/show-sell/campaigns/:unitCampaignId/scout-report/:profileId" element={<ScoutReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/appeared at version 5/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('credit-table')).toBeNull();
  });

  it('refuses SellerReportPage when finalization commits between credit and pending reads', async () => {
    const roster = [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: PROFILE_ID, campaignId: SCOUT_CAMPAIGN_ID, scoutName: 'Devon', campaignName: 'Devon Fall', status: 'ACTIVE', version: 2 })];
    const newCredit = {
      __typename: 'ScoutSalesAllocation',
      allocationId: 'ALLOC-new',
      finalizationId: 'FINAL-1',
      versionNumber: 1,
      showAndSellId: EVENT_ID,
      unitCampaignId: CAMPAIGN_ID,
      campaignId: SCOUT_CAMPAIGN_ID,
      profileId: PROFILE_ID,
      actualMinutes: 60,
      baseAmountCents: 1500,
      roundingCreditCents: 0,
      amountCents: 1500,
      status: 'APPROVED',
    };
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      // Pass 1: credit and pending empty.
      read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: PAGE }, connection('unitCampaignRoster', roster)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignOrderLines', [])),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignCreditAllocations', [])),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignPendingAllocations', [])),
      // Pass 2 verification: new credit row appeared!
      read(LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: WATERMARK_PAGE }, connection('unitCampaignRoster', roster)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignCreditAllocations', [newCredit])),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignPendingAllocations', [])),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/sellers`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/sellers" element={<SellerReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/appeared at version 1/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('sellers-table')).toBeNull();
  });

  it('refuses SellerReportPage when a pending allocation changes after the first pending read', async () => {
    const roster = [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, profileId: PROFILE_ID, campaignId: SCOUT_CAMPAIGN_ID, scoutName: 'Devon', campaignName: 'Devon Fall', status: 'ACTIVE', version: 2 })];
    const pending = (eventVersion: number, pendingAmountCents: number) => ({
      __typename: 'ParticipantPendingAllocation',
      showAndSellId: EVENT_ID,
      unitCampaignId: CAMPAIGN_ID,
      campaignId: SCOUT_CAMPAIGN_ID,
      profileId: PROFILE_ID,
      pendingAmountCents,
      eventVersion,
      computedAt: '2026-03-05T15:00:00Z',
    });
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(LIST_UNIT_CAMPAIGN_ROSTER, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: PAGE }, connection('unitCampaignRoster', roster)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINES, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignOrderLines', [])),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignCreditAllocations', [])),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('unitCampaignPendingAllocations', [pending(3, 500)])),
      read(LIST_UNIT_CAMPAIGN_ROSTER_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, status: undefined, page: WATERMARK_PAGE }, connection('unitCampaignRoster', roster)),
      read(LIST_UNIT_CAMPAIGN_ORDER_LINE_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignOrderLines', [])),
      read(LIST_UNIT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignCreditAllocations', [])),
      read(LIST_UNIT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('unitCampaignPendingAllocations', [pending(4, 700)])),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/sellers`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/sellers" element={<SellerReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/moved from version 3 to 4/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('sellers-table')).toBeNull();
  });

  it('refuses ScoutReportPage when custody changes after walk verification', async () => {
    const custody = (version: number, withScoutQty: number) => ({
      __typename: 'ScoutCustodyBalance',
      unitCampaignId: CAMPAIGN_ID,
      productId: 'PROD#cheese',
      profileId: PROFILE_ID,
      campaignId: SCOUT_CAMPAIGN_ID,
      withScoutQty,
      version,
    });
    const mocks = [
      read(LIST_MY_PROFILES, { limit: 100 }, { listMyProfiles: { __typename: 'ProfileConnection', profiles: [{ __typename: 'SellerProfile', profileId: PROFILE_ID, sellerName: 'Devon', ownerAccountId: 'acct-1', isOwner: true, permissions: ['READ', 'WRITE'], latestCampaign: null, createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' }], nextToken: null } }),
      read(LIST_MY_SHARES, {}, { listMyShares: [] }),
      read(LIST_CAMPAIGNS_BY_PROFILE, { profileId: PROFILE_ID, limit: 100, nextToken: null }, { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [{ __typename: 'Campaign', campaignId: SCOUT_CAMPAIGN_ID, profileId: PROFILE_ID, campaignName: 'Devon Fall', campaignYear: 2026, startDate: '2026-03-01', endDate: '2026-03-31', catalogId: 'CAT-1', unitType: 'Unit', unitNumber: '12', city: 'X', state: 'OR', sharedCampaignCode: 'CODE-1', isActive: true, unitCampaignId: CAMPAIGN_ID }], nextToken: null } }),
      { ...read(MY_SCOUT_CUSTODY_SCOPES, { profileId: PROFILE_ID }, { myScoutCustodyScopes: [{ __typename: 'ScoutCustodyScope', unitCampaignId: CAMPAIGN_ID, profileId: PROFILE_ID, campaignId: SCOUT_CAMPAIGN_ID }] }), maxUsageCount: Number.POSITIVE_INFINITY },
      read(LIST_SCOUT_CAMPAIGN_ORDER_LINES, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, productId: undefined, fulfilled: undefined, page: PAGE }, connection('scoutCampaignOrderLines', [])),
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, creditState: undefined, page: PAGE }, connection('scoutCampaignCreditAllocations', [])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('scoutCampaignPendingAllocations', [])),
      read(MY_SCOUT_CUSTODY, { profileId: PROFILE_ID, unitCampaignId: CAMPAIGN_ID }, { myScoutCustody: [custody(1, 5)] }),
      read(LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, productId: undefined, fulfilled: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignOrderLines', [])),
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, creditState: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignCreditAllocations', [])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('scoutCampaignPendingAllocations', [])),
      read(MY_SCOUT_CUSTODY, { profileId: PROFILE_ID, unitCampaignId: CAMPAIGN_ID }, { myScoutCustody: [custody(2, 8)] }),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/show-sell/campaigns/${CAMPAIGN_ID}/scout-report/${encodeURIComponent(PROFILE_ID)}`]}>
          <Routes>
            <Route path="/show-sell/campaigns/:unitCampaignId/scout-report/:profileId" element={<ScoutReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/moved from version 1 to 2/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('custody-table')).toBeNull();
  });

  it('refuses WeOweReportPage when a new obligation appears between list and detail reads', async () => {
    const obligation = (weOweId: string, version: number) => ({
      __typename: 'WeOweObligation',
      weOweId,
      unitCampaignId: CAMPAIGN_ID,
      showAndSellId: EVENT_ID,
      saleId: `SALE-${weOweId}`,
      lineItemId: `LINE-${weOweId}`,
      buyerName: 'Rosa Buyer',
      buyerPhone: null,
      buyerEmail: null,
      productId: 'PROD#cheese',
      productNameSnapshot: 'Cheese',
      originalQty: 5,
      fulfilledQty: 1,
      cancelledQty: 0,
      reservedQty: 0,
      remainingQty: 4,
      valueCentsSnapshot: 5000,
      status: 'OPEN',
      closeReason: null,
      version,
      createdAt: '2026-03-01T15:00:00Z',
      updatedAt: '2026-03-02T15:00:00Z',
    });
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_UNIT_CAMPAIGN_CATALOG, { unitCampaignId: CAMPAIGN_ID }, { unitCampaignCatalog: catalogViewFixture() }),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('weOweObligations', [obligation('OWE-1', 1)])),
      read(GET_WE_OWE_OBLIGATION, { weOweId: 'OWE-1' }, { weOweObligation: { __typename: 'WeOweObligationDetail', obligation: obligation('OWE-1', 1), fulfillments: [] } }),
      read(LIST_WE_OWE_OBLIGATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('weOweObligations', [obligation('OWE-1', 1), obligation('OWE-2', 1)])),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/we-owe`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/we-owe" element={<WeOweReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/appeared at version 1/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('weowe-table')).toBeNull();
  });

  it('refuses WeOweReportPage when a delivery update commits between list and fulfillment detail reads', async () => {
    const obligation = (version: number, fulfilledQty: number) => ({
      __typename: 'WeOweObligation',
      weOweId: 'OWE-1',
      unitCampaignId: CAMPAIGN_ID,
      showAndSellId: EVENT_ID,
      saleId: 'SALE-1',
      lineItemId: 'LINE-1',
      buyerName: 'Rosa Buyer',
      buyerPhone: null,
      buyerEmail: null,
      productId: 'PROD#cheese',
      productNameSnapshot: 'Cheese',
      originalQty: 5,
      fulfilledQty,
      cancelledQty: 0,
      reservedQty: 0,
      remainingQty: 5 - fulfilledQty,
      valueCentsSnapshot: 5000,
      status: 'OPEN',
      closeReason: null,
      version,
      createdAt: '2026-03-01T15:00:00Z',
      updatedAt: '2026-03-02T15:00:00Z',
    });
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_UNIT_CAMPAIGN_CATALOG, { unitCampaignId: CAMPAIGN_ID }, { unitCampaignCatalog: catalogViewFixture() }),
      read(LIST_WE_OWE_OBLIGATIONS, { unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('weOweObligations', [obligation(1, 1)])),
      read(GET_WE_OWE_OBLIGATION, { weOweId: 'OWE-1' }, { weOweObligation: { __typename: 'WeOweObligationDetail', obligation: obligation(2, 3), fulfillments: [] } }),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/reports/we-owe`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/reports/we-owe" element={<WeOweReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/moved from version 1 to 2/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('weowe-table')).toBeNull();
  });

  it('refuses ShowSellReportPage when finalization preview eventVersion disagrees with the event read', async () => {
    const eventRow = {
      __typename: 'ShowAndSellAdmin',
      showAndSellId: EVENT_ID,
      unitId: UNIT_ID,
      unitCampaignId: CAMPAIGN_ID,
      locationName: 'Firehouse',
      address: null,
      startAt: '2026-03-07T18:00:00Z',
      endAt: '2026-03-07T21:00:00Z',
      status: 'ENDED',
      splitMethod: 'TIME_WORKED',
      weOweEnabled: true,
      productIds: ['PROD#corn'],
      allocations: [],
      slots: [],
      version: 4,
      createdAt: '2026-03-01T15:00:00Z',
      updatedAt: '2026-03-07T18:00:00Z',
      createdByAccountId: 'acct-1',
      updatedByAccountId: 'acct-1',
      cancelledByAccountId: null,
      cancelledAt: null,
      cancellationReason: null,
    };
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow }),
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 100 } }, connection('showAndSellFinalizations', [])),
      read(LIST_SHOW_AND_SELL_SALES, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSales', [])),
      read(LIST_SHOW_AND_SELL_SIGNUPS, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSignups', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, { showAndSellId: EVENT_ID }, { showAndSellFinalizationPreview: { __typename: 'FinalizationPreview', wholePoolCents: 0, unassignedCents: 0, eventVersion: 5, baseAllocations: [], returnLines: [], cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 0 }, issues: [] } }),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/show-sell/${EVENT_ID}/report`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report" element={<ShowSellReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/moved from version 4 to 5/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('sales-table')).toBeNull();
  });

  it('refuses ShowSellReportPage when the event changes after preview verification', async () => {
    const eventRow = (version: number, status: string) => ({
      __typename: 'ShowAndSellAdmin',
      showAndSellId: EVENT_ID,
      unitId: UNIT_ID,
      unitCampaignId: CAMPAIGN_ID,
      locationName: 'Firehouse',
      address: null,
      startAt: '2026-03-07T18:00:00Z',
      endAt: '2026-03-07T21:00:00Z',
      status,
      splitMethod: 'TIME_WORKED',
      weOweEnabled: true,
      productIds: ['PROD#corn'],
      allocations: [],
      slots: [],
      version,
      createdAt: '2026-03-01T15:00:00Z',
      updatedAt: '2026-03-07T18:00:00Z',
      createdByAccountId: 'acct-1',
      updatedByAccountId: 'acct-1',
      cancelledByAccountId: null,
      cancelledAt: null,
      cancellationReason: null,
    });
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow(4, 'ENDED') }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow(4, 'ENDED') }),
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 100 } }, connection('showAndSellFinalizations', [])),
      read(LIST_SHOW_AND_SELL_SALES, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSales', [])),
      read(LIST_SHOW_AND_SELL_SIGNUPS, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSignups', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, { showAndSellId: EVENT_ID }, { showAndSellFinalizationPreview: { __typename: 'FinalizationPreview', wholePoolCents: 0, unassignedCents: 0, eventVersion: 4, baseAllocations: [], returnLines: [], cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 0 }, issues: [] } }),
      read(LIST_SHOW_AND_SELL_SALE_WATERMARKS, { showAndSellId: EVENT_ID, status: undefined, page: WATERMARK_PAGE }, connection('showAndSellSales', [])),
      read(LIST_SHOW_AND_SELL_SIGNUP_WATERMARKS, { showAndSellId: EVENT_ID, status: undefined, page: WATERMARK_PAGE }, connection('showAndSellSignups', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow(5, 'FINALIZED') }),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/show-sell/${EVENT_ID}/report`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report" element={<ShowSellReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/moved from version 4 to 5/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('sales-table')).toBeNull();
  });

  it('refuses ShowSellReportPage when the finalization preview disappears for a live event', async () => {
    const eventRow = {
      __typename: 'ShowAndSellAdmin',
      showAndSellId: EVENT_ID,
      unitId: UNIT_ID,
      unitCampaignId: CAMPAIGN_ID,
      locationName: 'Firehouse',
      address: null,
      startAt: '2026-03-07T18:00:00Z',
      endAt: '2026-03-07T21:00:00Z',
      status: 'ENDED',
      splitMethod: 'TIME_WORKED',
      weOweEnabled: true,
      productIds: ['PROD#corn'],
      allocations: [],
      slots: [],
      version: 4,
      createdAt: '2026-03-01T15:00:00Z',
      updatedAt: '2026-03-07T18:00:00Z',
      createdByAccountId: 'acct-1',
      updatedByAccountId: 'acct-1',
      cancelledByAccountId: null,
      cancelledAt: null,
      cancellationReason: null,
    };
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow }),
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 100 } }, connection('showAndSellFinalizations', [])),
      read(LIST_SHOW_AND_SELL_SALES, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSales', [])),
      read(LIST_SHOW_AND_SELL_SIGNUPS, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSignups', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, { showAndSellId: EVENT_ID }, { showAndSellFinalizationPreview: null }),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/show-sell/${EVENT_ID}/report`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report" element={<ShowSellReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const status = await waitFor(() => {
      const el = screen.getByTestId('report-status');
      expect(el.textContent ?? '').toMatch(/disappeared while this report was being read/i);
      return el;
    });
    expect(status.textContent).toMatch(/reload/i);
    expectArtifactsDisabled();
    expect(screen.queryByTestId('sales-table')).toBeNull();
  });

  it('does not refuse ShowSellReportPage when only the clock-derived status flips at the same version', async () => {
    const eventRow = (status: string) => ({
      __typename: 'ShowAndSellAdmin',
      showAndSellId: EVENT_ID,
      unitId: UNIT_ID,
      unitCampaignId: CAMPAIGN_ID,
      locationName: 'Firehouse',
      address: null,
      startAt: '2026-03-07T18:00:00Z',
      endAt: '2026-03-07T21:00:00Z',
      status,
      splitMethod: 'TIME_WORKED',
      weOweEnabled: true,
      productIds: ['PROD#corn'],
      allocations: [],
      slots: [],
      version: 4,
      createdAt: '2026-03-01T15:00:00Z',
      updatedAt: '2026-03-07T18:00:00Z',
      createdByAccountId: 'acct-1',
      updatedByAccountId: 'acct-1',
      cancelledByAccountId: null,
      cancelledAt: null,
      cancellationReason: null,
    });
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow('ENDED') }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow('ENDED') }),
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 100 } }, connection('showAndSellFinalizations', [])),
      read(LIST_SHOW_AND_SELL_SALES, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSales', [])),
      read(LIST_SHOW_AND_SELL_SIGNUPS, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSignups', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: PAGE }, connection('eventInventoryAllocations', [])),
      read(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, { showAndSellId: EVENT_ID }, { showAndSellFinalizationPreview: { __typename: 'FinalizationPreview', wholePoolCents: 0, unassignedCents: 0, eventVersion: 4, baseAllocations: [], returnLines: [], cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 0 }, issues: [] } }),
      read(LIST_SHOW_AND_SELL_SALE_WATERMARKS, { showAndSellId: EVENT_ID, status: undefined, page: WATERMARK_PAGE }, connection('showAndSellSales', [])),
      read(LIST_SHOW_AND_SELL_SIGNUP_WATERMARKS, { showAndSellId: EVENT_ID, status: undefined, page: WATERMARK_PAGE }, connection('showAndSellSignups', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow('ACTIVE') }),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/show-sell/${EVENT_ID}/report`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report" element={<ShowSellReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    expect(await screen.findByTestId('sales-table')).toBeInTheDocument();
  });

  it('recovers ScoutReportPage when report-retry re-discovers scopes after a version-mismatch refusal', async () => {
    const creditRow = {
      __typename: 'ParticipantSalesCredit',
      showAndSellId: EVENT_ID,
      unitCampaignId: CAMPAIGN_ID,
      campaignId: SCOUT_CAMPAIGN_ID,
      profileId: PROFILE_ID,
      actualMinutes: 60,
      amountCents: 1500,
      creditState: 'APPROVED',
      eventVersion: 5,
      updatedAt: '2026-03-07T22:00:00Z',
    };
    const profiles = read(LIST_MY_PROFILES, { limit: 100 }, { listMyProfiles: { __typename: 'ProfileConnection', profiles: [{ __typename: 'SellerProfile', profileId: PROFILE_ID, sellerName: 'Devon', ownerAccountId: 'acct-1', isOwner: true, permissions: ['READ', 'WRITE'], latestCampaign: null, createdAt: '2026-01-01T00:00:00Z', updatedAt: '2026-01-01T00:00:00Z' }], nextToken: null } });
    const shares = read(LIST_MY_SHARES, {}, { listMyShares: [] });
    const campaigns = read(LIST_CAMPAIGNS_BY_PROFILE, { profileId: PROFILE_ID, limit: 100, nextToken: null }, { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [{ __typename: 'Campaign', campaignId: SCOUT_CAMPAIGN_ID, profileId: PROFILE_ID, campaignName: 'Devon Fall', campaignYear: 2026, startDate: '2026-03-01', endDate: '2026-03-31', catalogId: 'CAT-1', unitType: 'Unit', unitNumber: '12', city: 'X', state: 'OR', sharedCampaignCode: 'CODE-1', isActive: true, unitCampaignId: CAMPAIGN_ID }], nextToken: null } });
    const emptyPass = () => [
      read(LIST_SCOUT_CAMPAIGN_ORDER_LINES, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, productId: undefined, fulfilled: undefined, page: PAGE }, connection('scoutCampaignOrderLines', [])),
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATIONS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, creditState: undefined, page: PAGE }, connection('scoutCampaignCreditAllocations', [])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATIONS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, page: PAGE }, connection('scoutCampaignPendingAllocations', [])),
    ];
    const mocks = [
      profiles,
      shares,
      campaigns,
      { ...read(MY_SCOUT_CUSTODY_SCOPES, { profileId: PROFILE_ID }, { myScoutCustodyScopes: [] }), maxUsageCount: Number.POSITIVE_INFINITY },
      { ...read(MY_SCOUT_CUSTODY, { profileId: PROFILE_ID, unitCampaignId: CAMPAIGN_ID }, { myScoutCustody: [] }), maxUsageCount: Number.POSITIVE_INFINITY },
      ...emptyPass(),
      // Verification pass: the finalized credit appeared between the walk and verification -> refused.
      read(LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, productId: undefined, fulfilled: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignOrderLines', [])),
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, creditState: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignCreditAllocations', [creditRow])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('scoutCampaignPendingAllocations', [])),
      // Retry re-reads both identity reads and re-discovers the scopes.
      profiles,
      shares,
      campaigns,
      ...emptyPass(),
      read(LIST_SCOUT_CAMPAIGN_ORDER_LINE_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, productId: undefined, fulfilled: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignOrderLines', [])),
      read(LIST_SCOUT_CAMPAIGN_CREDIT_ALLOCATION_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, creditState: undefined, page: WATERMARK_PAGE }, connection('scoutCampaignCreditAllocations', [])),
      read(LIST_SCOUT_CAMPAIGN_PENDING_ALLOCATION_WATERMARKS, { campaignId: SCOUT_CAMPAIGN_ID, unitCampaignId: CAMPAIGN_ID, page: WATERMARK_PAGE }, connection('scoutCampaignPendingAllocations', [])),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/show-sell/campaigns/${CAMPAIGN_ID}/scout-report/${encodeURIComponent(PROFILE_ID)}`]}>
          <Routes>
            <Route path="/show-sell/campaigns/:unitCampaignId/scout-report/:profileId" element={<ScoutReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('report-status').textContent ?? '').toMatch(/appeared at version 5/i);
    });
    fireEvent.click(screen.getByTestId('report-retry'));

    expect(await screen.findByTestId('scouts-table')).toBeInTheDocument();
  });

  it('recovers ShowSellReportPage when report-retry refetches a stale gate event, with exactly one clean walk', async () => {
    const eventRow = (version: number) => ({
      __typename: 'ShowAndSellAdmin',
      showAndSellId: EVENT_ID,
      unitId: UNIT_ID,
      unitCampaignId: CAMPAIGN_ID,
      locationName: 'Firehouse',
      address: null,
      startAt: '2026-03-07T18:00:00Z',
      endAt: '2026-03-07T21:00:00Z',
      status: 'ENDED',
      splitMethod: 'TIME_WORKED',
      weOweEnabled: true,
      productIds: ['PROD#corn'],
      allocations: [],
      slots: [],
      version,
      createdAt: '2026-03-01T15:00:00Z',
      updatedAt: '2026-03-07T18:00:00Z',
      createdByAccountId: 'acct-1',
      updatedByAccountId: 'acct-1',
      cancelledByAccountId: null,
      cancelledAt: null,
      cancellationReason: null,
    });
    const emptyWalk = () => [
      read(LIST_SHOW_AND_SELL_SALES, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSales', [])),
      read(LIST_SHOW_AND_SELL_SIGNUPS, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSignups', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: PAGE }, connection('eventInventoryAllocations', [])),
    ];
    const mocks = [
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow(4) }),
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 100 } }, connection('showAndSellFinalizations', [])),
      ...emptyWalk(),
      // The fresh event read in assemble sees the finalization that landed after the gate read -> refused.
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow(5) }),
      // Retry refetches the gate event (now v5); the walkKey change re-walks exactly once.
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow(5) }),
      ...emptyWalk(),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow(5) }),
      read(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, { showAndSellId: EVENT_ID }, { showAndSellFinalizationPreview: { __typename: 'FinalizationPreview', wholePoolCents: 0, unassignedCents: 0, eventVersion: 5, baseAllocations: [], returnLines: [], cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 0 }, issues: [] } }),
      read(LIST_SHOW_AND_SELL_SALE_WATERMARKS, { showAndSellId: EVENT_ID, status: undefined, page: WATERMARK_PAGE }, connection('showAndSellSales', [])),
      read(LIST_SHOW_AND_SELL_SIGNUP_WATERMARKS, { showAndSellId: EVENT_ID, status: undefined, page: WATERMARK_PAGE }, connection('showAndSellSignups', [])),
      read(LIST_EVENT_INVENTORY_ALLOCATION_WATERMARKS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: WATERMARK_PAGE }, connection('eventInventoryAllocations', [])),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow(5) }),
    ];

    render(
      <MockedProvider mocks={mocks as never}>
        <MemoryRouter initialEntries={[`/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/show-sell/${EVENT_ID}/report`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report" element={<ShowSellReportPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('report-status').textContent ?? '').toMatch(/moved from version 4 to 5/i);
    });
    fireEvent.click(screen.getByTestId('report-retry'));

    expect(await screen.findByTestId('sales-table')).toBeInTheDocument();
  });
});
