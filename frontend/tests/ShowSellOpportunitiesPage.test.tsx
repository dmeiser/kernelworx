
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { waitFor } from '@testing-library/react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloClient, InMemoryCache } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { MockedProvider } from '@apollo/client/testing/react';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { GraphQLError, print } from 'graphql';
import { ShowSellOpportunitiesPage } from '../src/pages/ShowSellOpportunitiesPage';
import {
  CANCEL_SHOW_AND_SELL_SIGNUP,
  GET_SHOW_AND_SELL_OPPORTUNITY,
  GET_SIGNUP_CALENDAR_DATA,
  LIST_MY_PROFILES,
  LIST_MY_SCOUT_COMMITMENTS,
  LIST_MY_SHARES_SUMMARY,
  LIST_SCOUT_CAMPAIGN_JOINS,
  LIST_UNIT_CAMPAIGN_OPPORTUNITIES,
  SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
} from '../src/lib/graphql';
import { apolloClient } from '../src/lib/apollo';
import { SHOW_AND_SELL_PAGE_SIZE } from '../src/lib/showSell';
import { findOption } from './helpers/unitUi';

const SSE = 'SSE#library';
const SSE_GROVE = 'SSE#grove';
const ZONE = 'America/Denver';
const AVERY = 'PROFILE#avery';
const SHARED = 'PROFILE#shared';
const NO_NAME = 'PROFILE#noname';
const CAMP_AVERY = 'CAMP#avery-fall';

let keySequence = 0;
let testSequence = 0;
const UC = () => `UNITCAMP#pack-3149-fall-${testSequence}`;
const UC_URL = () => encodeURIComponent(UC());

const STALE_SENTENCE =
  'That was refused because the event, a slot, or a signup has already moved. Reload this screen and try again with what it now shows.';
const NO_SHOW_AND_SELL = 'This campaign has no Show & Sell for you, or it is not one you can reach.';
const OPPORTUNITY_READ = (uc: string) => ({ unitCampaignId: uc, includePast: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } });

beforeEach(() => {
  testSequence += 1;
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

function profileFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'SellerProfile',
    profileId: AVERY,
    ownerAccountId: 'ACCOUNT#avery',
    sellerName: 'Avery Scout',
    createdAt: '2026-01-02T15:00:00Z',
    updatedAt: '2026-01-02T15:00:00Z',
    isOwner: true,
    permissions: [],
    latestCampaign: { __typename: 'Campaign', campaignId: CAMP_AVERY, campaignName: 'Avery 2026', campaignYear: 2026, isActive: true },
    ...overrides,
  };
}

function shareFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'SharedProfile',
    profileId: SHARED,
    ownerAccountId: 'ACCOUNT#other',
    sellerName: 'Shared Scout',
    unitType: 'Pack',
    unitNumber: 3149,
    createdAt: '2026-01-02T15:00:00Z',
    updatedAt: '2026-01-02T15:00:00Z',
    isOwner: false,
    permissions: ['WRITE'],
    ...overrides,
  };
}

function participantSignup(slotId: string, overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ParticipantSignup',
    showAndSellId: SSE,
    slotId,
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T16:30:00.000Z',
    status: 'ACTIVE',
    actualMinutes: 0,
    signupVersion: 1,
    ...overrides,
  };
}

function commitmentFixture(showAndSellId: string, slotId: string, overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ParticipantCommitment',
    showAndSellId,
    slotId,
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T18:00:00.000Z',
    status: 'ACTIVE',
    signupVersion: 2,
    ...overrides,
  };
}

function opportunitySlot(slotId: string, overrides: Record<string, unknown> = {}) {
  return {
    slotId,
    label: slotId,
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T16:30:00.000Z',
    capacity: 1,
    openCapacity: 1,
    ...overrides,
  };
}

function opportunityFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ShowAndSellOpportunity',
    showAndSellId: SSE,
    locationName: 'Library on Main',
    address: '200 Main St',
    startAt: '2026-03-28T15:00:00.000Z',
    endAt: '2026-03-28T18:30:00.000Z',
    status: 'SCHEDULED',
    splitMethod: 'TIME_WORKED',
    weOweEnabled: true,
    timezone: ZONE,
    eventVersion: 7,
    slots: [opportunitySlot('SLOT#first', { label: 'First Sales' })],
    mySignups: [] as unknown[],
    ...overrides,
  };
}

function profilesQuery(profiles: unknown[]) {
  return { request: { query: LIST_MY_PROFILES }, result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles, nextToken: null } } } };
}

function sharesQuery(shares: unknown[]) {
  return { request: { query: LIST_MY_SHARES_SUMMARY }, result: { data: { listMyShares: shares } } };
}

function joinsQuery(profileId: string, campaigns: unknown[]) {
  return {
    request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId } },
    result: { data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns, nextToken: null } } },
  };
}

function campaignJoin(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'Campaign',
    campaignId: CAMP_AVERY,
    campaignName: 'Avery 2026',
    campaignYear: 2026,
    isActive: true,
    unitCampaignId: UC(),
    ...overrides,
  };
}

function commitmentsQuery(profileId: string, items: unknown[]) {
  return {
    request: { query: LIST_MY_SCOUT_COMMITMENTS, variables: { profileId, includeCancelled: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } } },
    result: {
      data: {
        myScoutCommitments: {
          __typename: 'ParticipantCommitmentConnection',
          items,
          pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
        },
      },
    },
  };
}

function opportunitiesQuery(items: unknown[]) {
  return {
    request: { query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES, variables: { unitCampaignId: UC(), includePast: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } } },
    result: {
      data: {
        unitCampaignOpportunities: {
          __typename: 'ShowAndSellOpportunityConnection',
          items,
          pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
        },
      },
    },
  };
}

function signupMock(slotId: string, campaignId: string, profileId: string, signup: unknown) {
  return {
    request: {
      query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
      variables: { input: { showAndSellId: SSE, slotId, campaignId, profileId, idempotency: { idempotencyKey: 'test-idem-1' } } },
    },
    result: { data: { signupScoutForShowAndSellSlot: signup } },
  };
}

function calendarQuery(showAndSellId: string, slotId: string, profileId: string, data: unknown) {
  return {
    request: { query: GET_SIGNUP_CALENDAR_DATA, variables: { showAndSellId, slotId, profileId } },
    result: { data: { showAndSellSignupCalendarData: data } },
  };
}

const CALENDAR_DATA = {
  __typename: 'CalendarInviteData',
  unitId: 'UNIT#pack-3149',
  unitDisplayName: 'Pack 3149',
  unitCampaignId: UC(),
  unitCampaignName: 'Fall Popcorn 2026',
  showAndSellId: SSE,
  slotId: 'SLOT#first',
  profileId: AVERY,
  slotLabel: 'First Sales',
  locationName: 'Library on Main',
  address: null,
  timezone: ZONE,
  slotStartAt: '2026-03-28T15:00:00.000Z',
  slotEndAt: '2026-03-28T16:30:00.000Z',
};

type Mock = {
  request: { query: unknown; variables?: Record<string, unknown> };
  result?: { data?: Record<string, unknown> };
  error?: unknown;
};

function withScoutViews(mocks: Mock[]): Mock[] {
  const explicit = explicitViewKeys(mocks);
  const scouts = scoutIdsOf(mocks);
  const views: Mock[] = [];
  for (const mock of mocks) views.push(...viewMocksFor(mock, scouts, explicit));
  return [...views, ...mocks];
}

function viewMocksFor(mock: Mock, scouts: string[], explicit: Set<string>): Mock[] {
  const views: Mock[] = [];
  for (const event of eventsOf(mock)) {
    for (const profileId of scouts) {
      if (!explicit.has(viewKey(event.showAndSellId, profileId))) {
        views.push(scoutViewQuery(event.showAndSellId, profileId, event));
      }
    }
  }
  return views;
}

function eventsOf(mock: Mock): { showAndSellId: string }[] {
  if (mock.request.query !== LIST_UNIT_CAMPAIGN_OPPORTUNITIES) return [];
  const connection = dataOf(mock).unitCampaignOpportunities as { items?: { showAndSellId: string }[] };
  return connection?.items ?? [];
}

function dataOf(mock: Mock): Record<string, unknown> {
  return mock.result?.data ?? {};
}

function viewKey(showAndSellId: unknown, profileId: unknown): string {
  return `${String(showAndSellId)}|${String(profileId)}`;
}

function explicitViewKeys(mocks: Mock[]): Set<string> {
  const keys = new Set<string>();
  for (const mock of mocks) {
    if (mock.request.query === GET_SHOW_AND_SELL_OPPORTUNITY) {
      keys.add(viewKey(mock.request.variables?.showAndSellId, mock.request.variables?.profileId));
    }
  }
  return keys;
}

function scoutIdsOf(mocks: Mock[]): string[] {
  const ids: string[] = [];
  for (const mock of mocks) ids.push(...scoutIdsIn(mock));
  return [...new Set(ids)];
}

function scoutIdsIn(mock: Mock): string[] {
  const idsOf = SCOUT_READERS.get(mock.request.query);
  return idsOf === undefined ? [] : idsOf(dataOf(mock));
}

const SCOUT_READERS = new Map<unknown, (data: Record<string, unknown>) => string[]>([
  [LIST_MY_PROFILES, ownedScoutIds],
  [LIST_MY_SHARES_SUMMARY, sharedScoutIds],
]);

function ownedScoutIds(data: Record<string, unknown>): string[] {
  const connection = data.listMyProfiles as { profiles?: { profileId: string }[] };
  return (connection?.profiles ?? []).map((profile) => profile.profileId);
}

function sharedScoutIds(data: Record<string, unknown>): string[] {
  const shares = (data.listMyShares ?? []) as { profileId: string; permissions?: string[] }[];
  return shares
    .filter((share) => {
      const permissions = share.permissions ?? [];
      return permissions.includes('READ') || permissions.includes('WRITE');
    })
    .map((share) => share.profileId);
}

function scoutViewQuery(showAndSellId: string, profileId: string, event: unknown): Mock {
  return {
    request: { query: GET_SHOW_AND_SELL_OPPORTUNITY, variables: { showAndSellId, profileId } },
    result: { data: { showAndSellOpportunity: event } },
  };
}

function renderPage(mocks: unknown[], search = '') {
  render(
    <MockedProvider mocks={withScoutViews(mocks as Mock[]) as never}>
      <MemoryRouter initialEntries={[`/show-sell/${UC_URL()}${search}`]}>
        <Routes>
          <Route path="/show-sell/:unitCampaignId" element={<ShowSellOpportunitiesPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

function stubBrowserDownload() {
  const createObjectURL = vi.fn(() => 'blob:invite');
  const revokeObjectURL = vi.fn();
  const anchors: HTMLAnchorElement[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function capture(this: HTMLAnchorElement) {
    anchors.push(this);
  });
  vi.stubGlobal('URL', Object.assign(Object.create(URL), URL, { createObjectURL, revokeObjectURL }));
  return { anchors, createObjectURL, revokeObjectURL };
}

async function enabledTake(slotId: string) {
  const button = await screen.findByTestId(`take-${slotId}`);
  await waitFor(() => expect(button).toBeEnabled());
  return button;
}

async function scoutViewReady(showAndSellId: string) {
  await waitFor(() => expect(screen.queryByTestId(`scout-view-loading-${showAndSellId}`)).toBeNull());
}

describe('ShowSellOpportunitiesPage', () => {
  it('SEC-05 (SS-SM-06 step 3): the offer list renders the server’s openCapacity verbatim, not what capacity-minus-signups would say', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({
          slots: [
            opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 2, openCapacity: 0 }),
            opportunitySlot('SLOT#midday', { label: 'Midday', capacity: 1, openCapacity: 1 }),
            opportunitySlot('SLOT#booth', { label: 'Full Booth', startAt: '2026-03-28T15:00:00.000Z', endAt: '2026-03-28T18:00:00.000Z', capacity: 3, openCapacity: 2 }),
          ],
        }),
        opportunityFixture({ showAndSellId: 'SSE#grove', locationName: 'Grove Stand', address: null, weOweEnabled: false, slots: [] }),
      ]),
    ]);

    expect(await screen.findByText('Show & Sell signups')).toBeInTheDocument();
    expect(screen.getByText('Show & Sell shifts for your Scouts, and their current signups')).toBeInTheDocument();
    expect(
      screen.getByText(
        'Your own Scouts and Scouts shared with you. Read-only shares can view shifts and signups, but cannot sign up, cancel signups, or download calendar invites.',
      ),
    ).toBeInTheDocument();
    const library = await screen.findByTestId(`opportunity-${SSE}`);
    await scoutViewReady(SSE);
    expect(within(library).getByTestId(`opportunity-location-${SSE}`)).toHaveTextContent('Library on Main');
    expect(within(library).getByTestId(`opportunity-we-owe`)).toBeInTheDocument();
    expect(within(library).getByTestId('opportunity-address')).toHaveTextContent('200 Main St');

    expect(screen.getByTestId('slot-availability-SLOT#first')).toHaveTextContent('This slot is full');
    expect(screen.getByTestId('slot-availability-SLOT#midday')).toHaveTextContent('1 spot left');
    expect(screen.getByTestId('slot-availability-SLOT#booth')).toHaveTextContent('2 spots left');
    expect(screen.getByTestId('take-SLOT#first')).toBeDisabled();
    expect(screen.getByTestId('take-SLOT#midday')).toBeEnabled();
    expect(screen.getByTestId('take-SLOT#midday')).toHaveTextContent('Sign up');

    const grove = screen.getByTestId('opportunity-SSE#grove');
    expect(within(grove).getByTestId('no-slots-offered')).toHaveTextContent(
      'No working slots have been opened for this event yet.',
    );
    expect(within(grove).queryByTestId('opportunity-we-owe')).not.toBeInTheDocument();
    expect(screen.getAllByTestId('opportunity-address')).toHaveLength(1);

    expect(screen.getByTestId('commitment-panel')).toHaveTextContent('Your shifts');
    expect(screen.getByTestId('commitment-panel')).toHaveTextContent('No Show & Sell shifts right now.');
  });

  it('SLOT-04 (SS-SM-06 step 5): Full Booth against Avery’s two existing places is refused with the collision named', async () => {
    const user = userEvent.setup();
    const download = stubBrowserDownload();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, [
        commitmentFixture(SSE_GROVE, 'SLOT#grove-am'),
        commitmentFixture(SSE_GROVE, 'SLOT#grove-pm', { startAt: '2026-03-28T16:30:00.000Z', endAt: '2026-03-28T18:00:00.000Z' }),
      ]),
      opportunitiesQuery([
        opportunityFixture({
          status: 'ACTIVE',
          address: null,
          slots: [
            opportunitySlot('SLOT#first', { label: 'First Sales' }),
            opportunitySlot('SLOT#booth', { label: 'Full Booth', startAt: '2026-03-28T15:00:00.000Z', endAt: '2026-03-28T18:00:00.000Z', openCapacity: 1 }),
          ],
          mySignups: [participantSignup('SLOT#first', { signupVersion: 4, actualMinutes: 75 })],
        }),
      ]),
      calendarQuery(SSE_GROVE, 'SLOT#grove-am', AVERY, { ...CALENDAR_DATA, showAndSellId: SSE_GROVE, slotId: 'SLOT#grove-am' }),
    ]);

    expect(await screen.findByTestId(`commitment-${SSE_GROVE}-SLOT#grove-am`)).toBeInTheDocument();
    expect(screen.getByTestId(`commitment-${SSE_GROVE}-SLOT#grove-pm`)).toBeInTheDocument();

    await scoutViewReady(SSE);
    const booth = screen.getByTestId('slot-offer-SLOT#booth');
    expect(within(booth).getByTestId('slot-conflict-SLOT#booth')).toHaveTextContent(
      'This overlaps a shift you are already signed up for (2 commitments), at this or another Show & Sell.',
    );
    const first = screen.getByTestId('slot-offer-SLOT#first');
    expect(within(first).getByTestId('slot-conflict-SLOT#first')).toHaveTextContent('1 commitment');

    expect(screen.getByTestId('give-SLOT#first')).toBeDisabled();
    expect(screen.getByTestId('give-SLOT#first')).toHaveTextContent('Cancel signup');

    await user.click(screen.getByTestId('commitment-invite-SLOT#grove-am'));
    await waitFor(() => expect(download.anchors).toHaveLength(1));
    expect(download.anchors[0].href).toBe('blob:invite');
    expect(download.anchors[0].download).toBe('show-and-sell-SSE#grove-SLOT#grove-am.ics');
    expect(download.revokeObjectURL).toHaveBeenCalledWith('blob:invite');
    vi.unstubAllGlobals();
  });

  it('SLOT-02 (SS-SM-06 step 3): taking a capacity-1 place that is already gone answers CONFLICT, and the screen re-reads the count', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })] })]),
      {
        request: {
          query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
          variables: {
            input: { showAndSellId: SSE, slotId: 'SLOT#first', campaignId: CAMP_AVERY, profileId: AVERY, idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new GraphQLError('capacity: this slot is now full', { extensions: { code: 'CONFLICT' } }),
      },
      opportunitiesQuery([opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })] })]),
    ]);

    await scoutViewReady(SSE);
    await user.click(await enabledTake('SLOT#first'));

    expect(await screen.findByText('capacity: this slot is now full')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('slot-availability-SLOT#first')).toHaveTextContent('This slot is full'));
    expect(screen.getByTestId('take-SLOT#first')).toBeDisabled();
    expect(screen.queryByTestId('signup-notice')).not.toBeInTheDocument();
  });

  it('VER-01 (SS-SM-05): cancelling a place sends the signup version the last answer carried', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })], mySignups: [participantSignup('SLOT#first', { signupVersion: 4 })] }),
      ]),
      {
        request: {
          query: CANCEL_SHOW_AND_SELL_SIGNUP,
          variables: {
            input: { showAndSellId: SSE, slotId: 'SLOT#first', profileId: AVERY, version: { expectedVersion: 4 }, idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { cancelShowAndSellSignup: participantSignup('SLOT#first', { status: 'CANCELLED', signupVersion: 5 }) } },
      },
      {
        request: { query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES, variables: OPPORTUNITY_READ },
        result: { data: { unitCampaignOpportunities: { __typename: 'ShowAndSellOpportunityConnection', items: [opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })], mySignups: [participantSignup('SLOT#first', { status: 'CANCELLED', signupVersion: 5 })] })], pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false } } } },
      },
      {
        request: { query: LIST_MY_SCOUT_COMMITMENTS, variables: { profileId: AVERY, includeCancelled: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } } },
        result: { data: { myScoutCommitments: { __typename: 'ParticipantCommitmentConnection', items: [], pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false } } } },
      },
    ]);

    await scoutViewReady(SSE);
    await user.click(await screen.findByTestId('give-SLOT#first'));
    expect(await screen.findByText('Signup cancelled.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('slot-availability-SLOT#first')).toHaveTextContent('Signup cancelled'));
  });

  it('VER-01: a give-back the server refuses says why, keeps the place, and re-reads what it showed', async () => {
    const user = userEvent.setup();
    const held = opportunityFixture({
      slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })],
      mySignups: [participantSignup('SLOT#first', { signupVersion: 4 })],
    });
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([held]),
      {
        request: {
          query: CANCEL_SHOW_AND_SELL_SIGNUP,
          variables: {
            input: { showAndSellId: SSE, slotId: 'SLOT#first', profileId: AVERY, version: { expectedVersion: 4 }, idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new GraphQLError('the signup moved', {
          extensions: { code: 'CONFLICT', errorCode: 'CONFLICT', details: { subcode: 'VERSION_MISMATCH' } },
        }),
      },
      {
        request: { query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES, variables: OPPORTUNITY_READ },
        result: { data: { unitCampaignOpportunities: { __typename: 'ShowAndSellOpportunityConnection', items: [held], pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false } } } },
      },
      {
        request: { query: LIST_MY_SCOUT_COMMITMENTS, variables: { profileId: AVERY, includeCancelled: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } } },
        result: { data: { myScoutCommitments: { __typename: 'ParticipantCommitmentConnection', items: [commitmentFixture(SSE, 'SLOT#first', { signupVersion: 4 })], pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false } } } },
      },
    ]);

    await scoutViewReady(SSE);
    await user.click(await screen.findByTestId('give-SLOT#first'));

    expect(await screen.findByText(STALE_SENTENCE)).toBeInTheDocument();
    expect(screen.queryByTestId('signup-notice')).toBeNull();
    expect(await screen.findByTestId('give-SLOT#first')).toBeEnabled();
  });

  it('CAL-01/CAL-02: a place just taken offers an invite this browser built itself — no server URL anywhere', async () => {
    const user = userEvent.setup();
    const download = stubBrowserDownload();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })] })]),
      signupMock('SLOT#first', CAMP_AVERY, AVERY, participantSignup('SLOT#first', { signupVersion: 1 })),
      {
        request: { query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES, variables: OPPORTUNITY_READ },
        result: { data: { unitCampaignOpportunities: { __typename: 'ShowAndSellOpportunityConnection', items: [opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })] })], pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false } } } },
      },
      calendarQuery(SSE, 'SLOT#first', AVERY, CALENDAR_DATA),
    ]);

    await user.click(await enabledTake('SLOT#first'));
    expect(
      await screen.findByText('You are signed up for this shift. Download the calendar invite if you want it on your calendar.'),
    ).toBeInTheDocument();

    await user.click(await screen.findByTestId('invite-new-SLOT#first'));
    await waitFor(() => expect(download.anchors).toHaveLength(1));
    const anchor = download.anchors[0];
    expect(anchor.href).toBe('blob:invite');
    expect(anchor.download).toBe('show-and-sell-SSE#library-SLOT#first.ics');
    expect(download.createObjectURL).toHaveBeenCalledTimes(1);
    expect(download.revokeObjectURL).toHaveBeenCalledWith('blob:invite');
    expect(document.querySelector(`a[href="blob:invite"]`)).toBeNull();
    vi.unstubAllGlobals();
  });

  it('SEC-04: every document this page reads or writes selects only participant-safe Show & Sell fields', () => {
    const FORBIDDEN = [
      'ShowAndSellAdmin',
      'ShowAndSellAllocation',
      'fragment ShowAndSellSignupFields',
      'ShowAndSellWorkPreview',
      'allocations',
      'allocatedQty',
      'soldQty',
      'releasedQty',
      'remainingQty',
      'productIds',
      'activeSignupCount',
      'createdByAccountId',
      'updatedByAccountId',
      'cancelledByAccountId',
      'cancelledAt',
      'cancellationReason',
      'signedUpByAccountId',
      'confirmedByAccountId',
      'confirmedAt',
      'assignShowAndSellInventory',
      'upsertShowAndSellSlot',
      'deleteShowAndSellSlot',
      'ShowAndSellSlotFields',
      'ShowAndSellSlot }',
      'confirmShowAndSellWork',
      'showAndSellSignups',
      'eventInventoryAllocations',
    ];
    const documents = [
      LIST_UNIT_CAMPAIGN_OPPORTUNITIES,
      LIST_MY_SCOUT_COMMITMENTS,
      LIST_SCOUT_CAMPAIGN_JOINS,
      GET_SIGNUP_CALENDAR_DATA,
      SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
      CANCEL_SHOW_AND_SELL_SIGNUP,
    ];
    for (const document of documents) {
      const text = print(document);
      for (const field of FORBIDDEN) expect(text).not.toContain(field);
    }
    expect(print(LIST_UNIT_CAMPAIGN_OPPORTUNITIES)).toContain('ShowAndSellOpportunity');
    expect(print(LIST_UNIT_CAMPAIGN_OPPORTUNITIES)).toContain('ParticipantSignup');
    expect(print(LIST_MY_SCOUT_COMMITMENTS)).toContain('ParticipantCommitment');
    expect(print(GET_SIGNUP_CALENDAR_DATA)).toContain('showAndSellSignupCalendarData');
  });

  it('SEC-04: a slot another Scout holds shows the Scout nothing about that Scout', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({
          slots: [
            opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 }),
            opportunitySlot('SLOT#booth', { label: 'Full Booth', startAt: '2026-03-28T15:00:00.000Z', endAt: '2026-03-28T18:00:00.000Z', capacity: 1, openCapacity: 1 }),
          ],
          mySignups: [participantSignup('SLOT#first', { status: 'CANCELLED', signupVersion: 6 })],
        }),
      ]),
    ]);

    const first = await screen.findByTestId('slot-offer-SLOT#first');
    await scoutViewReady(SSE);
    expect(within(first).getByTestId('slot-availability-SLOT#first')).toHaveTextContent('Signup cancelled');
    expect(within(first).getByTestId('take-SLOT#first')).toBeDisabled();

    const library = screen.getByTestId(`opportunity-${SSE}`);
    expect(library.textContent).not.toContain('PROFILE#');
    expect(library.textContent).not.toContain('Charlie');
    expect(library.textContent).not.toContain('Blake');
  });

  it('§2.3.1: the scout-campaign join read is what names the Scout Campaign the write addresses', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin(), campaignJoin({ campaignId: 'CAMP#old', isActive: false }), campaignJoin({ campaignId: 'CAMP#beth', unitCampaignId: `${UC()}-not-me` })]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })] })]),
      signupMock('SLOT#first', CAMP_AVERY, AVERY, participantSignup('SLOT#first', { signupVersion: 1 })),
      {
        request: { query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES, variables: OPPORTUNITY_READ },
        result: { data: { unitCampaignOpportunities: { __typename: 'ShowAndSellOpportunityConnection', items: [opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })] })], pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false } } } },
      },
    ]);

    await user.click(await enabledTake('SLOT#first'));
    expect(
      await screen.findByText('You are signed up for this shift. Download the calendar invite if you want it on your calendar.'),
    ).toBeInTheDocument();
    await screen.findByTestId('invite-new-SLOT#first');
  });

  it('SS-SM-06 step 7: an unjoined Scout gets a sentence, not a blank page', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin({ campaignId: 'CAMP#elsewhere', unitCampaignId: `${UC()}-not-me` })]),
      commitmentsQuery(AVERY, []),
      {
        request: { query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES, variables: { unitCampaignId: UC(), includePast: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } } },
        error: new GraphQLError('this Scout is not on this campaign’s roster', { extensions: { code: 'FORBIDDEN' } }),
      },
    ]);

    expect(await screen.findByText(NO_SHOW_AND_SELL)).toBeInTheDocument();
    expect(await screen.findByTestId('not-on-roster')).toHaveTextContent(
      'This Scout is not on this campaign’s roster, so there is nothing to sign up for here. A Scout joins with the campaign’s join code.',
    );
    expect(screen.queryByTestId(`opportunity-${SSE}`)).not.toBeInTheDocument();
  });

  it('§3.5.3: the picker names owned, WRITE, and READ Scouts, and a WRITE share can take a place', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([
        shareFixture(),
        shareFixture({ profileId: 'PROFILE#readonly', sellerName: 'Read Only Scout', permissions: ['READ'] }),
        shareFixture({ profileId: NO_NAME, sellerName: null }),
      ]),
      joinsQuery(AVERY, [campaignJoin()]),
      joinsQuery(SHARED, [campaignJoin({ campaignId: 'CAMP#shared-fall', campaignName: 'Shared 2026' })]),
      commitmentsQuery(AVERY, []),
      commitmentsQuery(SHARED, []),
      opportunitiesQuery([opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })] })]),
      signupMock('SLOT#first', 'CAMP#shared-fall', SHARED, participantSignup('SLOT#first', { signupVersion: 1 })),
      {
        request: { query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES, variables: OPPORTUNITY_READ },
        result: { data: { unitCampaignOpportunities: { __typename: 'ShowAndSellOpportunityConnection', items: [opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })] })], pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false } } } },
      },
    ]);

    const picker = await screen.findByTestId('profile-picker');
    expect(picker.textContent).toContain('Avery Scout');

    const option = await findOption('profile-picker', 'Shared Scout', user);
    expect(screen.getByRole('option', { name: 'Read Only Scout' })).toBeInTheDocument();
    await user.click(option);
    await user.click(await enabledTake('SLOT#first'));
    expect(
      await screen.findByText('You are signed up for this shift. Download the calendar invite if you want it on your calendar.'),
    ).toBeInTheDocument();
    await screen.findByTestId('invite-new-SLOT#first');
  });

  it('CAL-01: a calendar read that answers nothing is a sentence, not a broken download', async () => {
    const user = userEvent.setup();
    const download = stubBrowserDownload();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })], mySignups: [participantSignup('SLOT#first', { signupVersion: 2 })] }),
      ]),
      calendarQuery(SSE, 'SLOT#first', AVERY, null),
    ]);

    await user.click(await screen.findByTestId('invite-SLOT#first'));
    expect(await screen.findByText('The server answered no calendar data for this shift.')).toBeInTheDocument();
    expect(download.anchors).toHaveLength(0);
    vi.unstubAllGlobals();
  });

  it('§3.5.3: an account with no Scout it can write as is told so, and no place can be taken', async () => {
    renderPage([
      profilesQuery([]),
      sharesQuery([]),
      opportunitiesQuery([opportunityFixture()]),
    ]);

    await screen.findByTestId('not-on-roster');
    const offer = await screen.findByTestId(`slot-offer-SLOT#first`);
    expect(within(offer).queryByTestId('take-SLOT#first')).toBeNull();
    expect(within(offer).queryByTestId('give-SLOT#first')).toBeNull();
    const picker = screen.getByTestId('profile-picker').querySelector('.MuiSelect-select') as HTMLElement;
    expect(picker).toHaveAttribute('aria-disabled', 'true');
  });

  it('§3.5.3: a campaign with nothing scheduled says so instead of an empty list', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([]),
    ]);

    await screen.findByText('No Show & Sell shifts open right now');
    expect(screen.queryByTestId(`opportunity-${SSE}`)).toBeNull();
  });

  it('§3.5.3: a slot the Kernel left unnamed is still offered, named by what it is', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({ slots: [opportunitySlot('SLOT#anon', { label: null, capacity: 2, openCapacity: 2 })] }),
      ]),
    ]);

    const offer = await screen.findByTestId('slot-offer-SLOT#anon');
    expect(within(offer).getByTestId('slot-offer-label-SLOT#anon')).toHaveTextContent('Slot');
    expect(await within(offer).findByTestId('take-SLOT#anon')).toBeEnabled();
  });

  it('§3.5.3: two Scouts on one roster — one Scout’s place does not decide the other’s controls', async () => {
    const user = userEvent.setup();
    const both = opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 2, openCapacity: 1 })] });
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([shareFixture()]),
      joinsQuery(AVERY, [campaignJoin()]),
      joinsQuery(SHARED, [campaignJoin({ campaignId: 'CAMP#shared-fall', campaignName: 'Shared 2026' })]),
      commitmentsQuery(AVERY, []),
      commitmentsQuery(SHARED, [commitmentFixture(SSE, 'SLOT#first', { signupVersion: 8 })]),
      opportunitiesQuery([
        {
          ...both,
          mySignups: [participantSignup('SLOT#first', { signupVersion: 8 })],
        },
      ]),
      scoutViewQuery(SSE, AVERY, { ...both, mySignups: [] }),
      scoutViewQuery(SSE, SHARED, { ...both, mySignups: [participantSignup('SLOT#first', { signupVersion: 8 })] }),
      scoutViewQuery(SSE, SHARED, {
        ...both,
        slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 2, openCapacity: 2 })],
        mySignups: [participantSignup('SLOT#first', { status: 'CANCELLED', signupVersion: 9 })],
      }),
      {
        request: {
          query: CANCEL_SHOW_AND_SELL_SIGNUP,
          variables: {
            input: { showAndSellId: SSE, slotId: 'SLOT#first', profileId: SHARED, version: { expectedVersion: 8 }, idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { cancelShowAndSellSignup: participantSignup('SLOT#first', { status: 'CANCELLED', signupVersion: 9 }) } },
      },
    ]);

    await screen.findByTestId('slot-offer-SLOT#first');
    await scoutViewReady(SSE);
    expect(screen.getByTestId('slot-availability-SLOT#first')).toHaveTextContent('1 spot left');
    expect(await screen.findByTestId('take-SLOT#first')).toBeEnabled();
    expect(screen.queryByTestId('give-SLOT#first')).toBeNull();

    await user.click(await findOption('profile-picker', 'Shared Scout', user));
    await scoutViewReady(SSE);
    expect(await screen.findByTestId('give-SLOT#first')).toBeEnabled();
    expect(screen.queryByTestId('take-SLOT#first')).toBeNull();

    await user.click(screen.getByTestId('give-SLOT#first'));
    expect(await screen.findByText('Signup cancelled.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('slot-availability-SLOT#first')).toHaveTextContent('Signup cancelled'));
  });

  it('§3.5.3: a Scout the campaign cannot be offered to gets a closed row, not another Scout’s actions', async () => {
    const user = userEvent.setup();
    const SIBLING = 'PROFILE#sibling';
    const offered = opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 2, openCapacity: 2 })] });
    renderPage([
      profilesQuery([profileFixture(), profileFixture({ profileId: SIBLING, sellerName: 'Sibling Scout' })]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      joinsQuery(SIBLING, []),
      commitmentsQuery(AVERY, []),
      commitmentsQuery(SIBLING, []),
      opportunitiesQuery([offered]),
      scoutViewQuery(SSE, AVERY, offered),
      {
        request: { query: GET_SHOW_AND_SELL_OPPORTUNITY, variables: { showAndSellId: SSE, profileId: SIBLING } },
        error: new GraphQLError('no standing here', { extensions: { code: 'NOT_FOUND', errorCode: 'NOT_FOUND' } }),
      },
    ]);

    await scoutViewReady(SSE);
    expect(await screen.findByTestId('take-SLOT#first')).toBeEnabled();

    await user.click(await findOption('profile-picker', 'Sibling Scout', user));
    expect(await screen.findByTestId(`scout-view-refused-${SSE}`)).toHaveTextContent(
      'This Scout cannot sign up for this Show & Sell, so signup actions are unavailable.',
    );
    expect(screen.queryByTestId('take-SLOT#first')).toBeNull();
    expect(screen.queryByTestId('give-SLOT#first')).toBeNull();
    expect(await screen.findByTestId('not-on-roster')).toBeInTheDocument();
  });

  it('SEC-16: a READ-only shared Scout can view opportunities and commitments with write and calendar buttons disabled', async () => {
    const user = userEvent.setup();
    const READ_ONLY = 'PROFILE#read-only';
    const offered = opportunityFixture({
      slots: [
        opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 2, openCapacity: 1 }),
        opportunitySlot('SLOT#open', { label: 'Open Shift', capacity: 2, openCapacity: 2 }),
      ],
      mySignups: [participantSignup('SLOT#first', { signupVersion: 3 })],
    });
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([shareFixture({ profileId: READ_ONLY, sellerName: 'Read-only Scout', permissions: ['READ'] })]),
      joinsQuery(AVERY, [campaignJoin()]),
      joinsQuery(READ_ONLY, [campaignJoin({ campaignId: 'CAMP#read-only-fall', campaignName: 'Read-only 2026' })]),
      commitmentsQuery(AVERY, []),
      commitmentsQuery(READ_ONLY, [commitmentFixture(SSE, 'SLOT#first', { signupVersion: 3 })]),
      opportunitiesQuery([offered]),
      scoutViewQuery(SSE, AVERY, { ...offered, mySignups: [] }),
      scoutViewQuery(SSE, READ_ONLY, offered),
    ]);

    const first = await screen.findByTestId('slot-offer-SLOT#first');
    await scoutViewReady(SSE);
    expect(within(first).getByTestId('slot-availability-SLOT#first')).toHaveTextContent('1 spot left');
    expect(await within(first).findByTestId('take-SLOT#first')).toBeEnabled();
    expect(screen.queryByTestId('give-SLOT#first')).toBeNull();
    expect(screen.queryByTestId('invite-new-SLOT#first')).toBeNull();

    await user.click(await findOption('profile-picker', 'Read-only Scout', user));
    await scoutViewReady(SSE);

    expect(await screen.findByTestId(`commitment-${SSE}-SLOT#first`)).toBeInTheDocument();
    expect(screen.getByTestId('commitment-invite-SLOT#first')).toBeDisabled();
    expect(screen.getByTestId('invite-SLOT#first')).toBeDisabled();
    expect(screen.getByTestId('give-SLOT#first')).toBeDisabled();
    expect(screen.getByTestId('take-SLOT#open')).toBeDisabled();
    expect(screen.getByTestId('scout-report-link')).not.toHaveAttribute('aria-disabled', 'true');
  });

  it('SEC-16: an account with only a READ-only share views opportunities and commitments without write access', async () => {
    const READ_ONLY = 'PROFILE#read-only';
    const offered = opportunityFixture({
      slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 2, openCapacity: 1 })],
      mySignups: [participantSignup('SLOT#first', { signupVersion: 3 })],
    });
    renderPage([
      profilesQuery([]),
      sharesQuery([shareFixture({ profileId: READ_ONLY, sellerName: 'Read-only Scout', permissions: ['READ'] })]),
      joinsQuery(READ_ONLY, [campaignJoin({ campaignId: 'CAMP#read-only-fall', campaignName: 'Read-only 2026' })]),
      commitmentsQuery(READ_ONLY, [commitmentFixture(SSE, 'SLOT#first', { signupVersion: 3 })]),
      opportunitiesQuery([offered]),
      scoutViewQuery(SSE, READ_ONLY, offered),
    ]);

    expect(await screen.findByTestId('profile-picker')).toHaveTextContent('Read-only Scout');
    await screen.findByTestId(`opportunity-${SSE}`);
    await scoutViewReady(SSE);
    expect(await screen.findByTestId(`commitment-${SSE}-SLOT#first`)).toBeInTheDocument();
    expect(screen.getByTestId('commitment-invite-SLOT#first')).toBeDisabled();
    expect(screen.getByTestId('invite-SLOT#first')).toBeDisabled();
    expect(screen.getByTestId('give-SLOT#first')).toBeDisabled();
  });

  it('SS-SM-06 step 5: the overlapping Take is really submitted, and the server’s refusal is what closes it', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, [commitmentFixture(SSE_GROVE, 'SLOT#grove-pm', { startAt: '2026-03-28T16:30:00.000Z', endAt: '2026-03-28T18:00:00.000Z' })]),
      opportunitiesQuery([
        opportunityFixture({
          slots: [opportunitySlot('SLOT#booth', { label: 'Full Booth', startAt: '2026-03-28T15:00:00.000Z', endAt: '2026-03-28T18:00:00.000Z', capacity: 3, openCapacity: 2 })],
        }),
      ]),
      {
        request: {
          query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
          variables: { input: { showAndSellId: SSE, slotId: 'SLOT#booth', campaignId: CAMP_AVERY, profileId: AVERY, idempotency: { idempotencyKey: 'test-idem-1' } } },
        },
        error: new GraphQLError('SLOT#grove-pm overlaps a signup this Scout already holds', {
          extensions: { code: 'CONFLICT', errorCode: 'CONFLICT' },
        }),
      },
    ]);

    await scoutViewReady(SSE);
    const take = await enabledTake('SLOT#booth');
    expect(screen.getByTestId('slot-conflict-SLOT#booth')).toHaveTextContent('This overlaps a shift you are already signed up for (1 commitment)');

    await user.click(take);

    expect(await screen.findByText('SLOT#grove-pm overlaps a signup this Scout already holds')).toBeInTheDocument();
    expect(screen.queryByTestId('signup-notice')).toBeNull();
    expect(screen.getByTestId('slot-conflict-SLOT#booth')).toBeInTheDocument();
  });

  it('FUNC-7: drains unitCampaignOpportunities beyond page 1 so events past 50 are visible and bookable', async () => {
    const user = userEvent.setup();
    const pageTwoEvent = opportunityFixture({
      showAndSellId: SSE_GROVE,
      locationName: 'Grove Stand Page 2',
      slots: [opportunitySlot('SLOT#grove-1', { label: 'Late Booth', capacity: 1, openCapacity: 1 })],
    });
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      {
        request: {
          query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES,
          variables: { unitCampaignId: UC(), includePast: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } },
        },
        result: {
          data: {
            unitCampaignOpportunities: {
              __typename: 'ShowAndSellOpportunityConnection',
              items: [opportunityFixture()],
              pageInfo: { __typename: 'PageInfo', endCursor: 'opp-cursor-2', hasNextPage: true },
            },
          },
        },
      },
      {
        request: {
          query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES,
          variables: {
            unitCampaignId: UC(),
            includePast: false,
            page: { limit: SHOW_AND_SELL_PAGE_SIZE, cursor: 'opp-cursor-2' },
          },
        },
        result: {
          data: {
            unitCampaignOpportunities: {
              __typename: 'ShowAndSellOpportunityConnection',
              items: [pageTwoEvent],
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        },
      },
      scoutViewQuery(SSE_GROVE, AVERY, pageTwoEvent),
      {
        request: {
          query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
          variables: {
            input: {
              showAndSellId: SSE_GROVE,
              slotId: 'SLOT#grove-1',
              campaignId: CAMP_AVERY,
              profileId: AVERY,
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: {
          data: {
            signupScoutForShowAndSellSlot: participantSignup('SLOT#grove-1', {
              showAndSellId: SSE_GROVE,
              signupVersion: 1,
            }),
          },
        },
      },
    ]);

    expect(await screen.findByTestId(`opportunity-${SSE}`)).toBeInTheDocument();
    expect(await screen.findByTestId(`opportunity-${SSE_GROVE}`)).toBeInTheDocument();
    expect(screen.getByTestId(`opportunity-location-${SSE_GROVE}`)).toHaveTextContent('Grove Stand Page 2');

    await scoutViewReady(SSE_GROVE);
    await user.click(await enabledTake('SLOT#grove-1'));
    expect(
      await screen.findByText('You are signed up for this shift. Download the calendar invite if you want it on your calendar.'),
    ).toBeInTheDocument();
  });

  it('FUNC-7: surfaces a failed unitCampaignOpportunities continuation page as an error', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      {
        request: {
          query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES,
          variables: { unitCampaignId: UC(), includePast: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } },
        },
        result: {
          data: {
            unitCampaignOpportunities: {
              __typename: 'ShowAndSellOpportunityConnection',
              items: [opportunityFixture()],
              pageInfo: { __typename: 'PageInfo', endCursor: 'opp-cursor-2', hasNextPage: true },
            },
          },
        },
      },
      {
        request: {
          query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES,
          variables: {
            unitCampaignId: UC(),
            includePast: false,
            page: { limit: SHOW_AND_SELL_PAGE_SIZE, cursor: 'opp-cursor-2' },
          },
        },
        error: new GraphQLError('continuation failed', { extensions: { code: 'INTERNAL_ERROR' } }),
      },
    ]);

    expect(await screen.findByTestId(`opportunity-${SSE}`)).toBeInTheDocument();
    expect(
      await screen.findByText('The rest of this list could not be loaded, so some rows are not shown.'),
    ).toBeInTheDocument();
  });

  it('FUNC-7: drains listCampaignsByProfile beyond page 1 so a join on page 2 enables booking', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: AVERY } },
        result: {
          data: {
            listCampaignsByProfile: {
              __typename: 'CampaignConnection',
              campaigns: [campaignJoin({ campaignId: 'CAMP#other-1', unitCampaignId: `${UC()}-other` })],
              nextToken: 'join-tok-2',
            },
          },
        },
      },
      {
        request: {
          query: LIST_SCOUT_CAMPAIGN_JOINS,
          variables: { profileId: AVERY, limit: SHOW_AND_SELL_PAGE_SIZE, nextToken: 'join-tok-2' },
        },
        result: {
          data: {
            listCampaignsByProfile: {
              __typename: 'CampaignConnection',
              campaigns: [campaignJoin({ campaignId: 'CAMP#page-2' })],
              nextToken: null,
            },
          },
        },
      },
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })] }),
      ]),
      signupMock('SLOT#first', 'CAMP#page-2', AVERY, participantSignup('SLOT#first', { signupVersion: 1 })),
    ]);

    await scoutViewReady(SSE);
    await user.click(await enabledTake('SLOT#first'));
    expect(
      await screen.findByText('You are signed up for this shift. Download the calendar invite if you want it on your calendar.'),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('not-on-roster')).not.toBeInTheDocument();
  });

  it('FUNC-7: surfaces a failed listCampaignsByProfile continuation page as an error instead of not-on-roster', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: AVERY } },
        result: {
          data: {
            listCampaignsByProfile: {
              __typename: 'CampaignConnection',
              campaigns: [campaignJoin({ campaignId: 'CAMP#other-1', unitCampaignId: `${UC()}-other` })],
              nextToken: 'join-tok-2',
            },
          },
        },
      },
      {
        request: {
          query: LIST_SCOUT_CAMPAIGN_JOINS,
          variables: { profileId: AVERY, limit: SHOW_AND_SELL_PAGE_SIZE, nextToken: 'join-tok-2' },
        },
        error: new GraphQLError('join continuation failed', { extensions: { code: 'INTERNAL_ERROR' } }),
      },
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })] }),
      ]),
    ]);

    expect(
      await screen.findByText('Could not load all campaigns for this Scout, so signup eligibility could not be checked.'),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('not-on-roster')).not.toBeInTheDocument();
  });

  it('seeds the Scout picker from a valid ?profile= query param and lets the user override it', async () => {
    const user = userEvent.setup();
    renderPage(
      [
        profilesQuery([profileFixture()]),
        sharesQuery([shareFixture({ profileId: SHARED, sellerName: 'Shared Scout', permissions: ['WRITE'] })]),
        joinsQuery(SHARED, [campaignJoin()]),
        joinsQuery(AVERY, [campaignJoin()]),
        commitmentsQuery(SHARED, []),
        commitmentsQuery(AVERY, []),
        opportunitiesQuery([]),
      ],
      `?profile=${encodeURIComponent(SHARED)}`,
    );

    const picker = await screen.findByTestId('profile-picker');
    expect(picker).toHaveTextContent('Shared Scout');
    expect(screen.getByTestId('scout-report-link')).toHaveAttribute(
      'href',
      `/show-sell/campaigns/${UC_URL()}/scout-report/${encodeURIComponent(SHARED)}`,
    );

    await user.click(await findOption('profile-picker', 'Avery Scout', user));
    expect(picker).toHaveTextContent('Avery Scout');
    expect(screen.getByTestId('scout-report-link')).toHaveAttribute(
      'href',
      `/show-sell/campaigns/${UC_URL()}/scout-report/${encodeURIComponent(AVERY)}`,
    );
  });

  it('follows a later ?profile= navigation after a manual picker change', async () => {
    const user = userEvent.setup();
    render(
      <MockedProvider
        mocks={
          withScoutViews([
            profilesQuery([profileFixture()]),
            sharesQuery([shareFixture({ profileId: SHARED, sellerName: 'Shared Scout', permissions: ['WRITE'] })]),
            joinsQuery(AVERY, [campaignJoin()]),
            joinsQuery(SHARED, [campaignJoin()]),
            commitmentsQuery(AVERY, []),
            commitmentsQuery(SHARED, []),
            opportunitiesQuery([]),
          ] as Mock[]) as never
        }
      >
        <MemoryRouter initialEntries={[`/show-sell/${UC_URL()}?profile=${encodeURIComponent(SHARED)}`]}>
          <Routes>
            <Route path="/show-sell/:unitCampaignId" element={<ShowSellOpportunitiesPage />} />
          </Routes>
          <Link to={`/show-sell/${UC_URL()}?profile=${encodeURIComponent(SHARED)}`} data-testid="nav-to-shared">
            go to shared
          </Link>
        </MemoryRouter>
      </MockedProvider>,
    );

    const picker = await screen.findByTestId('profile-picker');
    expect(picker).toHaveTextContent('Shared Scout');

    await user.click(await findOption('profile-picker', 'Avery Scout', user));
    expect(picker).toHaveTextContent('Avery Scout');

    await user.click(screen.getByTestId('nav-to-shared'));
    expect(picker).toHaveTextContent('Shared Scout');
  });

  it('shows a load failure instead of the roster workspace when identity reads error without data', async () => {
    renderPage([
      { request: { query: LIST_MY_PROFILES }, error: new Error('the profile service is down') },
      sharesQuery([]),
    ]);

    expect(await screen.findByText('Your Scout profiles could not be read, so signups cannot be shown yet.')).toBeInTheDocument();
    expect(screen.queryByTestId('profile-picker')).not.toBeInTheDocument();
    expect(screen.queryByTestId('not-on-roster')).not.toBeInTheDocument();
  });

  it('falls back to the first joinable profile when ?profile= does not match any option', async () => {
    renderPage(
      [
        profilesQuery([profileFixture()]),
        sharesQuery([shareFixture({ profileId: SHARED, sellerName: 'Shared Scout', permissions: ['WRITE'] })]),
        joinsQuery(AVERY, [campaignJoin()]),
        commitmentsQuery(AVERY, []),
        opportunitiesQuery([]),
      ],
      `?profile=${encodeURIComponent('PROFILE#unknown')}`,
    );

    const picker = await screen.findByTestId('profile-picker');
    expect(picker).toHaveTextContent('Avery Scout');
  });

  it('PERF-17: taking a slot refetches only the mutated event’s scout view, not sibling event cards', async () => {
    const user = userEvent.setup();
    const grove = opportunityFixture({
      showAndSellId: SSE_GROVE,
      locationName: 'Grove Stand',
      slots: [opportunitySlot('SLOT#grove-1', { label: 'Grove Morning', capacity: 2, openCapacity: 2 })],
    });
    const library = opportunityFixture({
      slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })],
    });
    const libraryAfter = opportunityFixture({
      slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })],
      mySignups: [participantSignup('SLOT#first', { signupVersion: 1 })],
    });
    let groveCalls = 0;
    let libraryCalls = 0;

    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      commitmentsQuery(AVERY, [commitmentFixture(SSE, 'SLOT#first', { signupVersion: 1 })]),
      // Place grove before library so a global token bump would hit grove before library finishes.
      opportunitiesQuery([grove, library]),
      opportunitiesQuery([grove, libraryAfter]),
      {
        request: { query: GET_SHOW_AND_SELL_OPPORTUNITY, variables: { showAndSellId: SSE_GROVE, profileId: AVERY } },
        maxUsageCount: 5,
        result: () => {
          groveCalls += 1;
          return { data: { showAndSellOpportunity: grove } };
        },
      },
      {
        request: { query: GET_SHOW_AND_SELL_OPPORTUNITY, variables: { showAndSellId: SSE, profileId: AVERY } },
        maxUsageCount: 5,
        result: () => {
          libraryCalls += 1;
          return { data: { showAndSellOpportunity: libraryCalls === 1 ? library : libraryAfter } };
        },
      },
      signupMock('SLOT#first', CAMP_AVERY, AVERY, participantSignup('SLOT#first', { signupVersion: 1 })),
    ]);

    await screen.findByTestId(`opportunity-${SSE_GROVE}`);
    await screen.findByTestId(`opportunity-${SSE}`);
    await scoutViewReady(SSE_GROVE);
    await scoutViewReady(SSE);
    expect(groveCalls).toBe(1);
    expect(libraryCalls).toBe(1);

    await user.click(await enabledTake('SLOT#first'));
    expect(
      await screen.findByText('You are signed up for this shift. Download the calendar invite if you want it on your calendar.'),
    ).toBeInTheDocument();
    await waitFor(() => expect(libraryCalls).toBe(2));
    await waitFor(() => expect(screen.getByTestId('give-SLOT#first')).toBeEnabled());
    expect(groveCalls).toBe(1);
  });

  it('PERF-17: giving a slot back refetches only the mutated event’s scout view, not sibling event cards', async () => {
    const user = userEvent.setup();
    const grove = opportunityFixture({
      showAndSellId: SSE_GROVE,
      locationName: 'Grove Stand',
      slots: [opportunitySlot('SLOT#grove-1', { label: 'Grove Morning', capacity: 2, openCapacity: 2 })],
    });
    const libraryHeld = opportunityFixture({
      slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 0 })],
      mySignups: [participantSignup('SLOT#first', { signupVersion: 4 })],
    });
    const libraryAfter = opportunityFixture({
      slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })],
      mySignups: [participantSignup('SLOT#first', { status: 'CANCELLED', signupVersion: 5 })],
    });
    let groveCalls = 0;
    let libraryCalls = 0;

    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, [commitmentFixture(SSE, 'SLOT#first', { signupVersion: 4 })]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([grove, libraryHeld]),
      opportunitiesQuery([grove, libraryAfter]),
      {
        request: { query: GET_SHOW_AND_SELL_OPPORTUNITY, variables: { showAndSellId: SSE_GROVE, profileId: AVERY } },
        maxUsageCount: 5,
        result: () => {
          groveCalls += 1;
          return { data: { showAndSellOpportunity: grove } };
        },
      },
      {
        request: { query: GET_SHOW_AND_SELL_OPPORTUNITY, variables: { showAndSellId: SSE, profileId: AVERY } },
        maxUsageCount: 5,
        result: () => {
          libraryCalls += 1;
          return { data: { showAndSellOpportunity: libraryCalls === 1 ? libraryHeld : libraryAfter } };
        },
      },
      {
        request: {
          query: CANCEL_SHOW_AND_SELL_SIGNUP,
          variables: {
            input: {
              showAndSellId: SSE,
              slotId: 'SLOT#first',
              profileId: AVERY,
              version: { expectedVersion: 4 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { cancelShowAndSellSignup: participantSignup('SLOT#first', { status: 'CANCELLED', signupVersion: 5 }) } },
      },
    ]);

    await screen.findByTestId(`opportunity-${SSE_GROVE}`);
    await screen.findByTestId(`opportunity-${SSE}`);
    await scoutViewReady(SSE_GROVE);
    await scoutViewReady(SSE);
    expect(groveCalls).toBe(1);
    expect(libraryCalls).toBe(1);

    await user.click(await screen.findByTestId('give-SLOT#first'));
    expect(await screen.findByText('Signup cancelled.')).toBeInTheDocument();
    await waitFor(() => expect(libraryCalls).toBe(2));
    await waitFor(() => expect(screen.getByTestId('slot-availability-SLOT#first')).toHaveTextContent('Signup cancelled'));
    expect(groveCalls).toBe(1);
  });

  it('shows participant-accurate FORBIDDEN copy on signup refusal instead of Unit-Admin-only wording', async () => {
    const user = userEvent.setup();
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })] }),
      ]),
      {
        request: {
          query: SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
          variables: {
            input: { showAndSellId: SSE, slotId: 'SLOT#first', campaignId: CAMP_AVERY, profileId: AVERY, idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new GraphQLError('forbidden', { extensions: { code: 'FORBIDDEN' } }),
      },
    ]);

    await scoutViewReady(SSE);
    await user.click(await enabledTake('SLOT#first'));

    const message = await screen.findByText(
      'Only a Unit Admin of this Unit or someone with write access to this Scout profile can make this change.',
    );
    expect(message).toBeInTheDocument();
    expect(screen.queryByText('Only a Unit Admin of this Unit can make this change.')).toBeNull();
  });

  it('normalizes a bare profile query parameter to the matching prefixed Scout option', async () => {
    renderPage(
      [
        profilesQuery([profileFixture(), profileFixture({ profileId: SHARED, sellerName: 'Shared Scout' })]),
        sharesQuery([]),
        joinsQuery(SHARED, [campaignJoin()]),
        commitmentsQuery(SHARED, []),
        opportunitiesQuery([opportunityFixture()]),
      ],
      '?profile=shared',
    );
    expect(await screen.findByTestId(`opportunity-${SSE}`)).toBeInTheDocument();
    const picker = screen.getByTestId('profile-picker');
    expect(picker).toHaveTextContent('Shared Scout');
  });

  it('FUNC-9: hides not-on-roster while the first page of listCampaignsByProfile is still loading', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      { ...joinsQuery(AVERY, [campaignJoin()]), delay: Infinity },
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([opportunityFixture()]),
    ]);

    expect(await screen.findByTestId(`opportunity-${SSE}`)).toBeInTheDocument();
    expect(screen.queryByTestId('not-on-roster')).not.toBeInTheDocument();
  });

  it('FUNC-9: surfaces first-page listCampaignsByProfile error instead of not-on-roster', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: AVERY } },
        error: new GraphQLError('joins unavailable', { extensions: { code: 'INTERNAL_ERROR' } }),
      },
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([opportunityFixture()]),
    ]);

    expect(
      await screen.findByText('Could not load all campaigns for this Scout, so signup eligibility could not be checked.'),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('not-on-roster')).not.toBeInTheDocument();
  });

  it('FUNC-9: drains listMyProfiles beyond page 1 so a Scout on page 2 is selectable and can sign up', async () => {
    const user = userEvent.setup();
    const PAGE2_SCOUT = 'PROFILE#page-2-scout';
    const page2Profile = profileFixture({
      profileId: PAGE2_SCOUT,
      sellerName: 'Page Two Scout',
      latestCampaign: { __typename: 'Campaign', campaignId: 'CAMP#page-2-scout', campaignName: 'Page 2 2026', campaignYear: 2026, isActive: true },
    });
    const offered = opportunityFixture({
      slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })],
    });
    renderPage([
      {
        request: { query: LIST_MY_PROFILES },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [profileFixture()], nextToken: 'prof-tok-2' } } },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [page2Profile], nextToken: null } } },
      },
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      joinsQuery(PAGE2_SCOUT, [campaignJoin({ campaignId: 'CAMP#page-2-scout', campaignName: 'Page 2 2026' })]),
      commitmentsQuery(AVERY, []),
      commitmentsQuery(PAGE2_SCOUT, []),
      opportunitiesQuery([offered]),
      opportunitiesQuery([offered]),
      scoutViewQuery(SSE, PAGE2_SCOUT, offered),
      signupMock('SLOT#first', 'CAMP#page-2-scout', PAGE2_SCOUT, participantSignup('SLOT#first', { signupVersion: 1 })),
    ]);

    const picker = await screen.findByTestId('profile-picker');
    expect(picker).toHaveTextContent('Avery Scout');

    await user.click(await findOption('profile-picker', 'Page Two Scout', user));
    await scoutViewReady(SSE);
    await user.click(await enabledTake('SLOT#first'));
    expect(
      await screen.findByText('You are signed up for this shift. Download the calendar invite if you want it on your calendar.'),
    ).toBeInTheDocument();
  });

  it('FUNC-9: surfaces a failed listMyProfiles continuation page as an identity load error', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [profileFixture()], nextToken: 'prof-tok-2' } } },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
        error: new GraphQLError('profiles page 2 failed', { extensions: { code: 'INTERNAL_ERROR' } }),
      },
      sharesQuery([]),
    ]);

    expect(await screen.findByText('Your Scout profiles could not be read, so signups cannot be shown yet.')).toBeInTheDocument();
    expect(screen.queryByTestId('profile-picker')).not.toBeInTheDocument();
  });

  it('FUNC-9: flags a collision with an active commitment at another event sharing the same slotId', async () => {
    renderPage([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, [
        commitmentFixture(SSE_GROVE, 'SLOT#shared', {
          startAt: '2026-03-28T15:00:00.000Z',
          endAt: '2026-03-28T16:30:00.000Z',
        }),
        commitmentFixture(SSE, 'SLOT#shared', {
          startAt: '2026-03-28T15:00:00.000Z',
          endAt: '2026-03-28T16:30:00.000Z',
        }),
      ]),
      opportunitiesQuery([
        opportunityFixture({
          slots: [opportunitySlot('SLOT#shared', { label: 'Shared ID Slot' })],
        }),
      ]),
    ]);

    expect(await screen.findByTestId(`opportunity-${SSE}`)).toBeInTheDocument();
    await scoutViewReady(SSE);
    expect(screen.getByTestId('slot-conflict-SLOT#shared')).toHaveTextContent(
      'This overlaps a shift you are already signed up for (1 commitment), at this or another Show & Sell.',
    );
  });

  it('FUNC-9 (OCR): keeps cached join eligibility instead of showing an error alert when joins returns error alongside data', async () => {
    const mocks = withScoutViews([
      profilesQuery([profileFixture()]),
      sharesQuery([]),
      {
        request: { query: LIST_SCOUT_CAMPAIGN_JOINS, variables: { profileId: AVERY } },
        result: {
          data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [campaignJoin()], nextToken: null } },
          errors: [new GraphQLError('revalidation failed', { extensions: { code: 'INTERNAL_ERROR' } })],
        },
      },
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([
        opportunityFixture({ slots: [opportunitySlot('SLOT#first', { label: 'First Sales', capacity: 1, openCapacity: 1 })] }),
      ]),
    ] as Mock[]);

    const client = new ApolloClient({
      link: new MockLink(mocks as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[`/show-sell/${UC_URL()}`]}>
          <Routes>
            <Route path="/show-sell/:unitCampaignId" element={<ShowSellOpportunitiesPage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await screen.findByTestId(`opportunity-${SSE}`);
    await scoutViewReady(SSE);
    expect(await enabledTake('SLOT#first')).toBeEnabled();
    expect(
      screen.queryByText('Could not load all campaigns for this Scout, so signup eligibility could not be checked.'),
    ).not.toBeInTheDocument();
    expect(screen.queryByTestId('not-on-roster')).not.toBeInTheDocument();
  });

  it('FUNC-9 (OCR r2): preserves ScoutWorkspace and shows a non-blocking alert when a background listMyProfiles re-drain fails', async () => {
    const PAGE2_SCOUT = 'PROFILE#page-2-scout';
    const page2Profile = profileFixture({
      profileId: PAGE2_SCOUT,
      sellerName: 'Page Two Scout',
    });
    let page2Calls = 0;
    const mocks = withScoutViews([
      {
        request: { query: LIST_MY_PROFILES },
        maxUsageCount: 5,
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [profileFixture()], nextToken: 'prof-tok-2' } } },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
        maxUsageCount: 5,
        result: () => {
          page2Calls += 1;
          if (page2Calls === 1) {
            return { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [page2Profile], nextToken: null } } };
          }
          return { errors: [new GraphQLError('profiles refresh failed', { extensions: { code: 'INTERNAL_ERROR' } })] };
        },
      },
      sharesQuery([]),
      joinsQuery(AVERY, [campaignJoin()]),
      commitmentsQuery(AVERY, []),
      opportunitiesQuery([opportunityFixture()]),
    ] as Mock[]);

    const client = new ApolloClient({
      link: new MockLink(mocks as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[`/show-sell/${UC_URL()}`]}>
          <Routes>
            <Route path="/show-sell/:unitCampaignId" element={<ShowSellOpportunitiesPage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('profile-picker')).toBeInTheDocument();
    expect(await screen.findByTestId(`opportunity-${SSE}`)).toBeInTheDocument();
    expect(page2Calls).toBe(1);

    // Trigger a background page-1 update so useCompleteMyProfiles re-drains page 2 and fails.
    client.cache.writeQuery({
      query: LIST_MY_PROFILES,
      data: {
        listMyProfiles: {
          __typename: 'ProfileConnection',
          profiles: [profileFixture({ sellerName: 'Avery Updated' })],
          nextToken: 'prof-tok-2',
        },
      },
    });

    expect(
      await screen.findByText('Could not refresh all of your Scout profiles, so previously loaded Scouts are shown.'),
    ).toBeInTheDocument();
    expect(screen.getByTestId('profile-picker')).toBeInTheDocument();
    expect(screen.getByTestId(`opportunity-${SSE}`)).toBeInTheDocument();
  });
});
