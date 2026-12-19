/**
 * The admin click path into Show & Sell (WORK-549).
 *
 * Uses the real router and the real workspace, event list, event detail, and
 * event report screens with bare UUID route ids (never a mocked `useNavigate`
 * or an href carrying a `#` fixture id, which a browser reads as a fragment).
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { configure, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { UnitCampaignWorkspacePage } from '../src/pages/UnitCampaignWorkspacePage';
import { ShowSellEventListPage } from '../src/pages/ShowSellEventListPage';
import { ShowSellEventDetailPage } from '../src/pages/ShowSellEventDetailPage';
import { ShowSellReportPage } from '../src/pages/ShowSellReportPage';
import {
  GET_SHOW_AND_SELL,
  GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
  GET_UNIT,
  GET_UNIT_CAMPAIGN,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  LIST_SHOW_AND_SELL_SALES,
  LIST_SHOW_AND_SELL_SIGNUPS,
  LIST_SHOW_AND_SELLS,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_UNIT_PAYMENT_METHODS,
  LIST_WE_OWE_OBLIGATIONS,
} from '../src/lib/graphql';
import { SHOW_AND_SELL_PAGE_SIZE } from '../src/lib/showSell';
import { SHOW_SELL_BASE, UNIT_PAGE_SIZE } from '../src/lib/units';
import { REPORT_DEFAULT_PAGE_SIZE } from '../src/lib/reportLoader';
import { campaignFixture, unitFixture } from './helpers/unitFixtures';

configure({ asyncUtilTimeout: 15000 });

const UNIT_ID = '7c9e6679-7425-40de-944b-e07fc1f90ae7';
const CAMPAIGN_ID = 'f47ac10b-58cc-4372-a567-0e02b2c3d479';
const EVENT_ID = '550e8400-e29b-41d4-a716-446655440000';
const CAMPAIGN_PATH = `${SHOW_SELL_BASE}/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}`;
const REPORT_PAGE = { limit: REPORT_DEFAULT_PAGE_SIZE };

beforeEach(() => {
  vi.stubGlobal('crypto', { randomUUID: () => 'test-idem' });
});

const unit = unitFixture({ unitId: UNIT_ID });
const campaign = campaignFixture({ unitId: UNIT_ID, unitCampaignId: CAMPAIGN_ID, campaignName: 'Fall Popcorn' });

const event = {
  __typename: 'ShowAndSellAdmin',
  showAndSellId: EVENT_ID,
  unitId: UNIT_ID,
  unitCampaignId: CAMPAIGN_ID,
  locationName: 'Firehouse',
  address: '12 Main St',
  startAt: '2026-03-07T18:00:00.000Z',
  endAt: '2026-03-07T21:00:00.000Z',
  status: 'ENDED',
  splitMethod: 'TIME_WORKED',
  weOweEnabled: true,
  productIds: ['PROD#corn'],
  allocations: [],
  slots: [],
  version: 4,
  createdAt: '2026-03-01T15:00:00.000Z',
  updatedAt: '2026-03-07T18:00:00.000Z',
  createdByAccountId: 'account#admin',
  updatedByAccountId: 'account#admin',
  cancelledByAccountId: null,
  cancelledAt: null,
  cancellationReason: null,
};

const preview = {
  __typename: 'FinalizationPreview',
  wholePoolCents: 15000,
  unassignedCents: 0,
  eventVersion: 4,
  baseAllocations: [
    {
      __typename: 'FinalizationBaseAllocation',
      profileId: 'PROFILE#devon',
      campaignId: 'CAMPAIGN#pack',
      actualMinutes: 90,
      baseAmountCents: 15000,
      roundingCreditCents: 0,
      amountCents: 15000,
    },
  ],
  returnLines: [],
  cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 15000 },
  issues: [],
};

function connection(typename: string, field: string, items: readonly unknown[]) {
  return {
    [field]: {
      __typename: typename,
      items,
      pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
    },
  };
}

function mocks() {
  const campaignRead = { request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } }, result: { data: { unitCampaign: campaign } } };
  return [
    campaignRead,
    campaignRead,
    {
      request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: UNIT_PAGE_SIZE } } },
      result: { data: connection('UnitCampaignMembershipConnection', 'unitCampaignRoster', []) },
    },
    { request: { query: GET_UNIT, variables: { unitId: UNIT_ID } }, result: { data: { unit } } },
    {
      request: {
        query: LIST_SHOW_AND_SELLS,
        variables: { unitCampaignId: CAMPAIGN_ID, status: undefined, dateRange: undefined, page: { limit: SHOW_AND_SELL_PAGE_SIZE } },
      },
      result: { data: connection('ShowAndSellAdminConnection', 'showAndSells', [event]) },
    },
    { request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: EVENT_ID } }, result: { data: { showAndSell: event } }, maxUsageCount: 3 },
    {
      request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: CAMPAIGN_ID } },
      result: { data: { unitCampaignCatalog: null } },
    },
    {
      request: { query: LIST_UNIT_PAYMENT_METHODS, variables: { unitId: UNIT_ID, includeInactive: true } },
      result: { data: { unitPaymentMethods: [] } },
    },
    {
      request: { query: LIST_SHOW_AND_SELL_SALES, variables: { showAndSellId: EVENT_ID, status: undefined, page: { limit: SHOW_AND_SELL_PAGE_SIZE } } },
      result: { data: connection('ShowAndSellSaleConnection', 'showAndSellSales', []) },
    },
    {
      request: {
        query: LIST_WE_OWE_OBLIGATIONS,
        variables: { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: { limit: SHOW_AND_SELL_PAGE_SIZE } },
      },
      result: { data: connection('WeOweObligationConnection', 'weOweObligations', []) },
    },
    {
      request: { query: GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, variables: { showAndSellId: EVENT_ID } },
      result: { data: { showAndSellFinalizationPreview: preview } },
      maxUsageCount: 2,
    },
    {
      request: { query: LIST_SHOW_AND_SELL_FINALIZATIONS, variables: { showAndSellId: EVENT_ID, page: { limit: SHOW_AND_SELL_PAGE_SIZE } } },
      result: { data: connection('ShowAndSellFinalizationSummaryConnection', 'showAndSellFinalizations', []) },
    },
    {
      request: { query: LIST_SHOW_AND_SELL_FINALIZATIONS, variables: { showAndSellId: EVENT_ID, page: { limit: 50 } } },
      result: { data: connection('ShowAndSellFinalizationSummaryConnection', 'showAndSellFinalizations', []) },
    },
    {
      request: { query: LIST_SHOW_AND_SELL_SALES, variables: { showAndSellId: EVENT_ID, status: undefined, page: REPORT_PAGE } },
      result: { data: connection('ShowAndSellSaleConnection', 'showAndSellSales', []) },
    },
    {
      request: { query: LIST_SHOW_AND_SELL_SIGNUPS, variables: { showAndSellId: EVENT_ID, status: undefined, page: REPORT_PAGE } },
      result: { data: connection('ShowAndSellSignupConnection', 'showAndSellSignups', []) },
    },
    {
      request: { query: LIST_EVENT_INVENTORY_ALLOCATIONS, variables: { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: REPORT_PAGE } },
      result: { data: connection('EventInventoryAllocationConnection', 'eventInventoryAllocations', []) },
    },
  ];
}

describe('Show & Sell admin entry point', () => {
  it('clicks from the campaign workspace through an event into Sales, Finalization, and the event report', async () => {
    render(
      <MockedProvider mocks={mocks() as never}>
        <MemoryRouter initialEntries={[CAMPAIGN_PATH]}>
          <Routes>
            <Route path={`${SHOW_SELL_BASE}/units/:unitId/campaigns/:unitCampaignId`} element={<UnitCampaignWorkspacePage />} />
            <Route path={`${SHOW_SELL_BASE}/units/:unitId/campaigns/:unitCampaignId/show-sell`} element={<ShowSellEventListPage />} />
            <Route
              path={`${SHOW_SELL_BASE}/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId`}
              element={<ShowSellEventDetailPage />}
            />
            <Route
              path={`${SHOW_SELL_BASE}/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report`}
              element={<ShowSellReportPage />}
            />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('tab-show-sell'));
    await user.click(screen.getByTestId('open-show-sell-events'));

    // The campaign's event list opens under the router.
    const eventRow = await screen.findByTestId(`event-row-${EVENT_ID}`);
    await user.click(within(eventRow).getByTestId(`open-event-${EVENT_ID}`));

    // The event detail screen opens; Sales and Finalization are its tabs.
    await user.click(await screen.findByTestId('tab-sales'));
    expect(await screen.findByTestId('sale-desk-note')).toBeInTheDocument();

    await user.click(screen.getByTestId('tab-finalization'));
    expect(await screen.findByTestId('finalization-preview')).toBeInTheDocument();

    // The event's report opens from the event header.
    await user.click(screen.getByTestId('show-sell-report-link'));
    expect(await screen.findByRole('heading', { name: 'Show & Sell — Firehouse' })).toBeInTheDocument();
    expect(screen.queryByText(/This campaign is not yours/)).not.toBeInTheDocument();
  });
});
