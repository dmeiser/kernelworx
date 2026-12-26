
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { GraphQLError } from 'graphql';
import {
  CANCEL_SHOW_AND_SELL,
  GET_UNIT,
  GET_UNIT_CAMPAIGN,
  LIST_SHOW_AND_SELLS,
} from '../src/lib/graphql';
import { ShowSellEventListPage } from '../src/pages/ShowSellEventListPage';
import { typeInto } from './helpers/unitUi';

const UNIT = 'pack-3149';
const UC = 'pack-3149-fall';
const ROUTE = `/show-sell/units/${UNIT}/campaigns/${UC}/show-sell`;

let keySequence = 0;

beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

const unitMock = {
  request: { query: GET_UNIT, variables: { unitId: UNIT } },
  result: {
    data: {
      unit: {
        __typename: 'Unit',
        unitId: UNIT,
        unitType: 'Pack',
        unitNumber: '3149',
        city: 'Monroe',
        state: 'MI',
        displayName: 'Pack 3149',
        timezone: 'America/Denver',
        splitDefault: 'EQUAL',
        councilNeedBasis: 'FLAT',
        adminCount: 2,
        version: 4,
        createdAt: '2026-01-01T15:00:00.000Z',
        updatedAt: '2026-02-01T15:00:00.000Z',
        createdByAccountId: 'ACCOUNT#admin',
      },
    },
  },
};

const campaignMock = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: UC } },
  result: {
    data: {
      unitCampaign: {
        __typename: 'UnitCampaignAdmin',
        unitCampaignId: UC,
        unitId: UNIT,
        campaignName: 'Fall Popcorn 2026',
        campaignYear: 2026,
        catalogId: 'CATALOG#fall',
        joinCode: 'MAPLE-3149',
        isActive: true,
        version: 2,
        createdAt: '2026-01-01T15:00:00.000Z',
        updatedAt: '2026-01-01T15:00:00.000Z',
        createdByAccountId: 'ACCOUNT#admin',
        updatedByAccountId: 'ACCOUNT#admin',
      },
    },
  },
};

function eventFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ShowAndSellAdmin',
    showAndSellId: 'library',
    unitId: UNIT,
    unitCampaignId: UC,
    locationName: 'Library on Main',
    address: '200 Main St',
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T18:30:00.000Z',
    status: 'SCHEDULED',
    splitMethod: 'EQUAL',
    weOweEnabled: true,
    productIds: ['PROD#caramel'],
    openAllocationCount: 1,
    slotCount: 1,
    allocations: [
      {
        __typename: 'ShowAndSellAllocation',
        unitCampaignId: UC,
        productId: 'PROD#caramel',
        showAndSellId: 'library',
        startAt: '2026-03-28T15:00:00.000Z',
        endAt: '2026-03-28T18:30:00.000Z',
        status: 'OPEN',
        allocatedQty: 24,
        soldQty: 0,
        releasedQty: 0,
        remainingQty: 24,
        version: 1,
        createdAt: '2026-03-10T15:00:00.000Z',
        updatedAt: '2026-03-10T15:00:00.000Z',
      },
    ],
    slots: [
      {
        __typename: 'ShowAndSellSlot',
        showAndSellId: 'library',
        slotId: 'SLOT#first',
        label: 'First Sales',
        startAt: '2026-03-28T15:00:00.000Z',
        endAt: '2026-03-28T16:30:00.000Z',
        capacity: 2,
        activeSignupCount: 1,
        version: 1,
        createdAt: '2026-03-10T15:00:00.000Z',
        updatedAt: '2026-03-10T15:00:00.000Z',
      },
    ],
    version: 3,
    createdAt: '2026-03-01T15:00:00.000Z',
    updatedAt: '2026-03-20T15:00:00.000Z',
    createdByAccountId: 'ACCOUNT#admin',
    updatedByAccountId: 'ACCOUNT#admin',
    cancelledByAccountId: null,
    cancelledAt: null,
    cancellationReason: null,
    ...overrides,
  } as never;
}

const listMock = (events: unknown[], status?: string) => ({
  request: {
    query: LIST_SHOW_AND_SELLS,
    variables: {
      unitCampaignId: UC,
      status,
      dateRange: undefined,
      page: { limit: 100 },
    },
  },
  result: {
    data: {
      showAndSells: {
        __typename: 'ShowAndSellAdminConnection',
        items: events,
        nextToken: null,
        totalCount: events.length,
      },
    },
  },
});

function renderPage(mocks: unknown[] = [], path: string = ROUTE) {
  render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/show-sell/units/:unitId/campaigns/:unitCampaignId/show-sell" element={<ShowSellEventListPage />} />
          <Route path="/show-sell/show-sell" element={<ShowSellEventListPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

describe('§3.5.1: the list reads as the server answered it', () => {
  it('names the place, the interval in the Unit zone, the slots and the stock', async () => {
    renderPage([unitMock, campaignMock, listMock([eventFixture()])]);

    const row = await screen.findByTestId('event-row-library');
    expect(screen.getByRole('heading', { name: 'Show & Sell — Fall Popcorn 2026' })).toBeInTheDocument();
    expect(within(row).getByText('Library on Main')).toBeTruthy();
    expect(within(row).getByTestId('event-interval-library').textContent).toContain('9:00 AM');
    expect(within(row).getByTestId('event-slots-library').textContent).toBe('1');
    expect(within(row).getByTestId('event-stock-library').textContent).toBe('1 products');
    expect(within(row).getByTestId('event-address-library').textContent).toContain('200 Main St');
  });

  it('shows the derived status the read answered, not one the screen worked out', async () => {
    const running = eventFixture({ showAndSellId: 'store', status: 'ACTIVE' });
    renderPage([unitMock, campaignMock, listMock([running])]);

    const chip = await screen.findByTestId('event-status-store');
    expect(chip).toHaveTextContent('Running');
    expect(screen.queryByTestId('event-countdown-store')).toBeNull();
  });

  it('counts down a scheduled event so the admin knows how long it has left', async () => {
    renderPage([unitMock, campaignMock, listMock([eventFixture({ startAt: '2027-03-28T15:00:00.000Z', endAt: '2027-03-28T18:30:00.000Z' })])]);

    const countdown = await screen.findByTestId('event-countdown-library');
    expect(countdown.textContent).toContain('in ');
  });

  it('filters by the state tab, which is the server’s filter and not a local hide', async () => {
    const user = userEvent.setup();
    renderPage([
      unitMock,
      campaignMock,
      listMock([eventFixture()]),
      listMock([eventFixture({ showAndSellId: 'run', status: 'ACTIVE' })], 'ACTIVE'),
    ]);

    await screen.findByTestId('event-row-library');
    await user.click(screen.getByTestId('filter-active'));

    const running = await screen.findByTestId('event-row-run');
    expect(screen.queryByTestId('event-row-library')).toBeNull();
    expect(within(running).getByTestId('event-status-run')).toHaveTextContent('Running');
  });

  it('reaches the Scout view of the same campaign and each event’s own screen', async () => {
    renderPage([unitMock, campaignMock, listMock([eventFixture()])]);

    const scoutView = await screen.findByTestId('open-scout-view');
    expect(scoutView.getAttribute('href')).toBe(`/show-sell/campaigns/${UC}/opportunities`);
    const detail = await screen.findByTestId('open-event-library');
    expect(detail.getAttribute('href')).toBe(`${ROUTE}/library`);
  });
});

describe('SSE-05, SSE-06: only a pre-start event can be cancelled', () => {
  it('offers cancel and edit while the event is scheduled', async () => {
    renderPage([unitMock, campaignMock, listMock([eventFixture()])]);

    await screen.findByTestId('cancel-event-library');
    expect(screen.queryByTestId('no-cancel-library')).toBeNull();
    expect(screen.queryByTestId('recreate-event-library')).toBeNull();
  });

  it('offers no cancel on an event that is running, and says why', async () => {
    renderPage([unitMock, campaignMock, listMock([eventFixture({ status: 'ACTIVE' })])]);

    const why = await screen.findByTestId('no-cancel-library');
    expect(why.textContent).toContain('cancel');
    expect(screen.queryByTestId('cancel-event-library')).toBeNull();
  });

  it('offers no cancel on an event that has ended or been finalized', async () => {
    renderPage([
      unitMock,
      campaignMock,
      listMock([
        eventFixture({ showAndSellId: 'ended', status: 'ENDED' }),
        eventFixture({ showAndSellId: 'final', status: 'FINALIZED' }),
      ]),
    ]);

    await screen.findByTestId('no-cancel-ended');
    await screen.findByTestId('no-cancel-final');
    expect(screen.queryByTestId('cancel-event-ended')).toBeNull();
    expect(screen.queryByTestId('cancel-event-final')).toBeNull();
  });

  it('offers create-another on a cancelled event, and reports what the cancel released', async () => {
    const user = userEvent.setup();
    renderPage([
      unitMock,
      campaignMock,
      listMock([eventFixture()]),
      {
        request: {
          query: CANCEL_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: 'library',
              reason: 'Store closed for the holiday',
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: {
          data: {
            cancelShowAndSell: {
              __typename: 'CancelShowAndSellResult',
              event: eventFixture({ status: 'CANCELLED' }),
              releasedAllocations: [{ __typename: 'ShowAndSellAllocation', productId: 'PROD#caramel' }],
              cancelledSignups: [{ __typename: 'ShowAndSellSignup', profileId: 'PROFILE#avery' }],
            },
          },
        },
      },
      listMock([eventFixture({ status: 'CANCELLED' })]),
    ]);

    await screen.findByTestId('cancel-event-library');
    await user.click(screen.getByTestId('cancel-event-library'));
    await screen.findByTestId('cancel-consequence');

    await typeInto('cancellation-reason-input', 'Store closed for the holiday', user);
    await user.click(screen.getByTestId('submit-cancel-event'));

    const summary = await screen.findByTestId('cancelled-summary');
    expect(within(summary).getByTestId('cancelled-summary-text').textContent).toContain('Library on Main');
    expect(within(summary).getByTestId('cancelled-summary-text').textContent).toMatch(/1 product|product/);

    await user.click(screen.getByTestId('dismiss-cancelled-summary'));
    await waitFor(() => expect(screen.queryByTestId('cancelled-summary')).toBeNull());

    await screen.findByTestId('recreate-event-library');
    expect(screen.queryByTestId('cancel-event-library')).toBeNull();
  });

  it('counts a released product in the plural and a released Scout in the singular', async () => {
    const user = userEvent.setup();
    renderPage([
      unitMock,
      campaignMock,
      listMock([eventFixture()]),
      {
        request: {
          query: CANCEL_SHOW_AND_SELL,
          variables: {
            input: {
              showAndSellId: 'library',
              reason: 'Weather closure',
              version: { expectedVersion: 3 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: {
          data: {
            cancelShowAndSell: {
              __typename: 'CancelShowAndSellResult',
              event: eventFixture({ status: 'CANCELLED' }),
              releasedAllocations: [
                { __typename: 'ShowAndSellAllocation', productId: 'PROD#caramel' },
                { __typename: 'ShowAndSellAllocation', productId: 'PROD#peanut-butter' },
              ],
              cancelledSignups: [{ __typename: 'ShowAndSellSignup', profileId: 'PROFILE#avery' }],
            },
          },
        },
      },
      listMock([eventFixture({ status: 'CANCELLED' })]),
    ]);

    await screen.findByTestId('cancel-event-library');
    await user.click(screen.getByTestId('cancel-event-library'));
    await screen.findByTestId('cancel-consequence');
    await typeInto('cancellation-reason-input', 'Weather closure', user);
    await user.click(screen.getByTestId('submit-cancel-event'));

    const summary = await screen.findByTestId('cancelled-summary-text');
    expect(summary.textContent).toContain('2 product allocations');
    expect(summary.textContent).toContain('1 Scout signup');
  });
});

describe('the read the page is standing on', () => {
  it('says so when the Unit is not the caller’s, rather than an empty list', async () => {
    renderPage([
      { request: { query: GET_UNIT, variables: { unitId: UNIT } }, error: new GraphQLError('not found', { extensions: { errorCode: 'FORBIDDEN' } }) },
      campaignMock,
      listMock([]),
    ]);

    await screen.findByText('This Unit is not yours, or it no longer exists.');
    expect(screen.queryByTestId('show-sell-landing')).toBeNull();
  });

  it('says so when the campaign has no events, instead of a blank table', async () => {
    renderPage([unitMock, campaignMock, listMock([])]);

    await screen.findByText('No Show & Sell events yet');
    expect(screen.queryByRole('row')).toBeNull();
  });

  it('names the split and the We Owe state, and prints no address line when there is no address', async () => {
    renderPage([
      unitMock,
      campaignMock,
      listMock([eventFixture({ address: null, weOweEnabled: false, splitMethod: 'TIME_WORKED' })]),
    ]);

    const row = await screen.findByTestId('event-row-library');
    expect(within(row).getByTestId('event-split-library').textContent).toContain('Split by worked time');
    expect(within(row).getByTestId('event-split-library').textContent).toContain('We Owe off');
    expect(within(row).queryByTestId('event-address-library')).toBeNull();
  });

  it('a mismatched URL unitId/unitCampaignId shows a scope error and offers no write controls', async () => {
    renderPage([
      {
        request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: UC } },
        result: {
          data: {
            unitCampaign: {
              ...campaignMock.result.data.unitCampaign,
              unitId: 'pack-9999',
            },
          },
        },
      },
      unitMock,
      listMock([eventFixture()]),
    ]);

    await screen.findByText('This campaign is not part of that Unit.');
    expect(screen.queryByText(/nothing to report on/i)).toBeNull();
    expect(screen.queryByTestId('new-show-and-sell')).toBeNull();
    expect(screen.queryByTestId('show-sell-landing')).toBeNull();
    expect(screen.queryByTestId('event-row-library')).toBeNull();
  });

  it('shows neutral load-failure copy instead of report wording on a campaign transport failure', async () => {
    renderPage([
      {
        request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: UC } },
        error: new TypeError('Failed to fetch'),
      },
      unitMock,
      listMock([]),
    ]);

    const failure = await screen.findByTestId('unit-campaign-gate-failure');
    expect(failure.textContent).toContain('This campaign could not be loaded.');
    expect(failure.textContent).not.toMatch(/nothing to report on/i);
    expect(screen.queryByTestId('new-show-and-sell')).toBeNull();
  });

  it('reads nothing and answers a sentence when the route names no ids', async () => {
    renderPage(
      [
        {
          request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: '' } },
          result: { data: { unitCampaign: null } },
        },
      ],
      '/show-sell/show-sell',
    );

    await screen.findByText('This campaign is not yours, or it no longer exists.');
    expect(screen.queryByTestId('show-sell-landing')).toBeNull();
  });
});
