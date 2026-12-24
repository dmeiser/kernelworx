
import type { ComponentProps } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { ApolloClient, ApolloLink, InMemoryCache, Observable, type FetchResult } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { GraphQLError } from 'graphql';
import {
  CANCEL_SHOW_AND_SELL,
  GET_SHOW_AND_SELL,
  GET_UNIT,
  GET_UNIT_CAMPAIGN,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_SHOW_AND_SELL_SALES,
  LIST_SHOW_AND_SELL_SIGNUPS,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_UNIT_PAYMENT_METHODS,
  LIST_WE_OWE_OBLIGATIONS,
} from '../src/lib/graphql';
import { ShowSellEventDetailPage } from '../src/pages/ShowSellEventDetailPage';
import type { EventUnitContext } from '../src/components/showSell/EventDialogs';
import { SHOW_AND_SELL_PAGE_SIZE } from '../src/lib/showSell';
import { UNIT_PAGE_SIZE } from '../src/lib/units';
import { findOption, typeInto } from './helpers/unitUi';

const dialogContexts = vi.hoisted(() => [] as EventUnitContext[]);

vi.mock('../src/components/showSell/EventDialogs', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/components/showSell/EventDialogs')>();
  return {
    ...actual,
    EventActionDialogs: (props: ComponentProps<typeof actual.EventActionDialogs>) => {
      dialogContexts.push(props.context);
      return <actual.EventActionDialogs {...props} />;
    },
  };
});

const UNIT = 'pack-3149';
const UC = 'pack-3149-fall';
const SSE = 'library';
const ZONE = 'America/Denver';
const CARAMEL = 'PROD#caramel';
const BUTTER = 'PROD#butter';
const RETIRED = 'PROD#retired';
const FIRST = 'SLOT#first';
const AVERY = 'PROFILE#avery';

const START = '2026-03-28T15:00:00.000Z';
const END = '2026-03-28T18:30:00.000Z';

const DETAIL_PATH = '/show-sell/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId';
const DETAIL_ROUTE = `/show-sell/units/${UNIT}/campaigns/${UC}/show-sell/${SSE}`;
const LIST_ROUTE = `/show-sell/units/${UNIT}/campaigns/${UC}/show-sell`;

const READ_LIMIT = 8;

const EVENT_SENTENCE = 'This event is not yours, or it no longer exists.';
const CAMPAIGN_SENTENCE = 'This campaign is not yours, or it no longer exists.';
const SCOPE_MISMATCH = 'This campaign is not part of that Unit.';

const ALLOCATION_VARIABLES = {
  unitCampaignId: UC,
  productId: undefined,
  showAndSellId: undefined,
  status: undefined,
  page: { limit: SHOW_AND_SELL_PAGE_SIZE },
};
const SIGNUP_VARIABLES = { showAndSellId: SSE, status: undefined, page: { limit: SHOW_AND_SELL_PAGE_SIZE } };
const ROSTER_VARIABLES = { unitCampaignId: UC, status: undefined, page: { limit: UNIT_PAGE_SIZE } };

let keySequence = 0;
let sent: Record<string, unknown[]>;

beforeEach(() => {
  keySequence = 0;
  dialogContexts.length = 0;
  sent = { event: [], unit: [], catalog: [], allocations: [], signups: [], roster: [], sales: [], methods: [], obligations: [] };
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

const unitRow = {
  __typename: 'Unit',
  unitId: UNIT,
  unitType: 'Pack',
  unitNumber: '3149',
  city: 'Monroe',
  state: 'MI',
  displayName: 'Pack 3149',
  timezone: ZONE,
  splitDefault: 'EQUAL',
  councilNeedBasis: 'FLAT',
  adminCount: 2,
  version: 4,
  createdAt: '2026-01-01T15:00:00.000Z',
  updatedAt: '2026-02-01T15:00:00.000Z',
  createdByAccountId: 'ACCOUNT#casey',
};

function allocationFixture(productId: string, overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ShowAndSellAllocation',
    unitCampaignId: UC,
    productId,
    showAndSellId: SSE,
    startAt: START,
    endAt: END,
    status: 'OPEN',
    allocatedQty: 24,
    soldQty: 0,
    releasedQty: 0,
    remainingQty: 24,
    version: 1,
    createdAt: '2026-03-10T15:00:00.000Z',
    updatedAt: '2026-03-10T15:00:00.000Z',
    ...overrides,
  };
}

function slotFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ShowAndSellSlot',
    showAndSellId: SSE,
    slotId: FIRST,
    label: 'First Sales',
    startAt: START,
    endAt: '2026-03-28T16:30:00.000Z',
    capacity: 4,
    activeSignupCount: 1,
    version: 1,
    createdAt: '2026-03-10T15:00:00.000Z',
    updatedAt: '2026-03-10T15:00:00.000Z',
    ...overrides,
  };
}

function signupFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ShowAndSellSignup',
    showAndSellId: SSE,
    slotId: FIRST,
    profileId: AVERY,
    unitCampaignId: UC,
    campaignId: 'CAMP#avery-fall',
    status: 'ACTIVE',
    actualMinutes: 0,
    signedUpByAccountId: 'ACCOUNT#avery',
    confirmedByAccountId: null,
    confirmedAt: null,
    version: 2,
    createdAt: '2026-03-25T15:00:00.000Z',
    updatedAt: '2026-03-25T15:00:00.000Z',
    ...overrides,
  };
}

function rosterFixture() {
  return {
    __typename: 'UnitCampaignMembership',
    unitCampaignId: UC,
    unitId: UNIT,
    campaignId: 'CAMP#avery-fall',
    profileId: AVERY,
    scoutName: 'Avery Scout',
    campaignName: 'Avery Fall Campaign',
    scoutCampaignCatalogId: 'CATALOG#popcorn-2026',
    status: 'ACTIVE',
    joinedByAccountId: 'ACCOUNT#avery',
    joinedAt: '2026-01-06T15:00:00.000Z',
    removedByAccountId: null,
    removedAt: null,
    version: 1,
    guardVersion: 1,
  };
}

function eventFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'ShowAndSellAdmin',
    showAndSellId: SSE,
    unitId: UNIT,
    unitCampaignId: UC,
    locationName: 'Library on Main',
    address: '200 Main St',
    startAt: START,
    endAt: END,
    status: 'SCHEDULED',
    splitMethod: 'TIME_WORKED',
    weOweEnabled: true,
    productIds: [CARAMEL, BUTTER, RETIRED],
    allocations: [allocationFixture(CARAMEL), allocationFixture(BUTTER)],
    slots: [slotFixture()],
    version: 7,
    createdAt: '2026-03-01T15:00:00.000Z',
    updatedAt: '2026-03-20T15:00:00.000Z',
    createdByAccountId: 'ACCOUNT#casey',
    updatedByAccountId: 'ACCOUNT#casey',
    cancelledByAccountId: null,
    cancelledAt: null,
    cancellationReason: null,
    ...overrides,
  } as never;
}

function eventRead(event: unknown = eventFixture()) {
  return {
    request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: SSE } },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.event.push(variables);
      return { data: { showAndSell: event } };
    },
  };
}

function eventRefusal(error: Error) {
  return {
    request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: SSE } },
    maxUsageCount: READ_LIMIT,
    error,
  };
}

function unitRead() {
  return {
    request: { query: GET_UNIT, variables: { unitId: UNIT } },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.unit.push(variables);
      return { data: { unit: unitRow } };
    },
  };
}

function unitRefusal(maxUsageCount = READ_LIMIT) {
  return {
    request: { query: GET_UNIT, variables: { unitId: UNIT } },
    maxUsageCount,
    error: new GraphQLError('not yours', { extensions: { errorCode: 'FORBIDDEN' } }),
  };
}

function campaignFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'UnitCampaignAdmin',
    unitCampaignId: UC,
    unitId: UNIT,
    campaignName: 'Fall Popcorn 2026',
    campaignYear: 2026,
    catalogId: 'CATALOG#popcorn-2026',
    joinCode: 'MAPLE-3149',
    isActive: true,
    version: 2,
    createdAt: '2026-01-01T15:00:00.000Z',
    updatedAt: '2026-01-01T15:00:00.000Z',
    createdByAccountId: 'ACCOUNT#casey',
    updatedByAccountId: 'ACCOUNT#casey',
    ...overrides,
  };
}

function campaignRead(overrides: Record<string, unknown> = {}) {
  return {
    request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: UC } },
    maxUsageCount: READ_LIMIT,
    result: { data: { unitCampaign: campaignFixture(overrides) } },
  };
}

function catalogRead() {
  return {
    request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: UC } },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.catalog.push(variables);
      return {
        data: {
          unitCampaignCatalog: {
            __typename: 'UnitCampaignCatalog',
            catalogId: 'CATALOG#popcorn-2026',
            catalogName: 'Popcorn 2026',
            products: [
              { __typename: 'CatalogProduct', productId: CARAMEL, productName: 'Caramel Corn', description: null, price: 6, sortOrder: 1 },
              { __typename: 'CatalogProduct', productId: BUTTER, productName: 'Butter Popcorn', description: null, price: 6, sortOrder: 2 },
            ],
          },
        },
      };
    },
  };
}

function allocationsRead() {
  return {
    request: { query: LIST_EVENT_INVENTORY_ALLOCATIONS, variables: ALLOCATION_VARIABLES },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.allocations.push(variables);
      return {
        data: {
          eventInventoryAllocations: {
            __typename: 'EventInventoryAllocationConnection',
            items: [
              allocationFixture(CARAMEL),
              allocationFixture(CARAMEL, { showAndSellId: 'grove' }),
              allocationFixture(BUTTER, { status: 'RELEASED', releasedQty: 24, remainingQty: 0 }),
            ],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      };
    },
  };
}

function signupsRead() {
  return {
    request: { query: LIST_SHOW_AND_SELL_SIGNUPS, variables: SIGNUP_VARIABLES },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.signups.push(variables);
      return {
        data: {
          showAndSellSignups: {
            __typename: 'ShowAndSellSignupConnection',
            items: [signupFixture()],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      };
    },
  };
}

function rosterRead() {
  return {
    request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: ROSTER_VARIABLES },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.roster.push(variables);
      return {
        data: {
          unitCampaignRoster: {
            __typename: 'UnitCampaignMembershipConnection',
            items: [rosterFixture()],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      };
    },
  };
}

const DESK_SALES_VARIABLES = { showAndSellId: SSE, status: undefined, page: { limit: SHOW_AND_SELL_PAGE_SIZE } };
const METHODS_VARIABLES = { unitId: UNIT, includeInactive: true };
const OBLIGATIONS_VARIABLES = { unitCampaignId: UC, showAndSellId: SSE, status: undefined, page: { limit: SHOW_AND_SELL_PAGE_SIZE } };

function salesRead() {
  return {
    request: { query: LIST_SHOW_AND_SELL_SALES, variables: DESK_SALES_VARIABLES },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.sales.push(variables);
      return {
        data: {
          showAndSellSales: {
            __typename: 'ShowAndSellSaleConnection',
            items: [],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      };
    },
  };
}

function methodsRead() {
  return {
    request: { query: LIST_UNIT_PAYMENT_METHODS, variables: METHODS_VARIABLES },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.methods.push(variables);
      return {
        data: {
          unitPaymentMethods: [
            { __typename: 'UnitPaymentMethod', paymentMethodId: 'CASH', unitId: UNIT, displayName: 'Cash', isActive: true, qrCodeS3Key: null, createdAt: null, version: 0 },
            { __typename: 'UnitPaymentMethod', paymentMethodId: 'OTHER', unitId: UNIT, displayName: 'Other', isActive: true, qrCodeS3Key: null, createdAt: null, version: 0 },
          ],
        },
      };
    },
  };
}

function obligationsRead() {
  return {
    request: { query: LIST_WE_OWE_OBLIGATIONS, variables: OBLIGATIONS_VARIABLES },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.obligations.push(variables);
      return {
        data: {
          weOweObligations: {
            __typename: 'WeOweObligationConnection',
            items: [],
            pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
          },
        },
      };
    },
  };
}

function moneyPageReads() {
  return [...pageReads(eventFixture({ status: 'ACTIVE' })), salesRead(), methodsRead(), obligationsRead()];
}

function pageReads(event: unknown = eventFixture()) {
  return [campaignRead(), eventRead(event), unitRead(), catalogRead(), allocationsRead(), signupsRead(), rosterRead()];
}

function cancelWrite(reason: string, idempotencyKey: string, released: unknown[], signups: unknown[]) {
  return {
    request: {
      query: CANCEL_SHOW_AND_SELL,
      variables: {
        input: {
          showAndSellId: SSE,
          reason,
          version: { expectedVersion: 7 },
          idempotency: { idempotencyKey },
        },
      },
    },
    result: {
      data: {
        cancelShowAndSell: {
          __typename: 'CancelShowAndSellResult',
          event: eventFixture({
            status: 'CANCELLED',
            cancellationReason: reason,
            cancelledByAccountId: 'ACCOUNT#casey',
            cancelledAt: '2026-03-21T15:00:00.000Z',
          }),
          releasedAllocations: released,
          cancelledSignups: signups,
        },
      },
    },
  };
}

function addressedBy(read: unknown[]): unknown[] {
  return read.map((variables) => (variables as { showAndSellId?: string }).showAndSellId);
}

function checkboxInside(switchElement: HTMLElement): HTMLInputElement {
  return switchElement.tagName === 'INPUT' ? (switchElement as HTMLInputElement) : (switchElement.querySelector('input') as HTMLInputElement);
}

function LandedOnEvents() {
  const location = useLocation();
  return <div data-testid="landed-on-events">{location.pathname}</div>;
}

function renderPage(mocks: unknown[] = []) {
  render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[DETAIL_ROUTE]}>
        <Routes>
          <Route path={DETAIL_PATH} element={<ShowSellEventDetailPage />} />
          <Route path="/show-sell/units/:unitId/campaigns/:unitCampaignId/show-sell" element={<LandedOnEvents />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

function renderPageWithoutIds(mocks: unknown[] = []) {
  render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={['/show-sell/show-sell']}>
        <Routes>
          <Route path="/show-sell/show-sell" element={<ShowSellEventDetailPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

function emptyIdReads() {
  const campaignReadMock = {
    request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: '' } },
    maxUsageCount: READ_LIMIT,
    result: { data: { unitCampaign: null } },
  };
  const eventReadMock = {
    request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: '' } },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.event.push(variables);
      return { data: { showAndSell: null } };
    },
  };
  const unitReadMock = {
    request: { query: GET_UNIT, variables: { unitId: '' } },
    maxUsageCount: READ_LIMIT,
    result: (variables: Record<string, unknown>) => {
      sent.unit.push(variables);
      return { data: { unit: null } };
    },
  };
  return [campaignReadMock, eventReadMock, unitReadMock];
}

describe('EVT-M-01: the header is the read, stated in the Unit’s own zone', () => {
  it('EVT-M-01: the event, the Unit and each board’s read are addressed by the route’s ids', async () => {
    renderPage(pageReads());

    expect(await screen.findByTestId('event-status')).toHaveTextContent('Scheduled');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Library on Main');
    expect(sent.event[0]).toEqual({ showAndSellId: SSE });
    expect(sent.unit[0]).toEqual({ unitId: UNIT });
    expect(addressedBy(sent.event)).toEqual([SSE]);
    await screen.findByTestId('allocation-note');
    expect(sent.catalog[0]).toEqual({ unitCampaignId: UC });
    expect(sent.allocations[0]).toEqual(ALLOCATION_VARIABLES);
  });

  it('EVT-M-01: the interval is the Unit’s wall clock, not the browser’s', async () => {
    renderPage(pageReads());

    const interval = await screen.findByTestId('event-interval');
    expect(interval.textContent).toContain('9:00 AM');
    expect(interval.textContent).toContain('12:30 PM');
    expect(interval.textContent).toContain('3 hours 30 minutes');
    expect(screen.queryAllByText(/11:00/)).toHaveLength(0);
  });

  it('EVT-M-01: the state chip, the split and the We Owe state are the server’s answers', async () => {
    renderPage(pageReads(eventFixture({ splitMethod: 'TIME_WORKED', weOweEnabled: true })));

    expect(await screen.findByTestId('event-status')).toHaveTextContent('Scheduled');
    const settings = screen.getByTestId('event-settings');
    expect(settings.textContent).toContain('Split by worked time');
    expect(settings.textContent).toContain('We Owe on');
    expect(screen.getByTestId('event-version').textContent).toContain('Event version 7');
    expect(screen.getByTestId('event-address').textContent).toContain('200 Main St');
  });

  it('EVT-M-01: an event with no address and We Owe off says both, and shows no empty address line', async () => {
    renderPage(pageReads(eventFixture({ address: null, weOweEnabled: false })));

    await screen.findByTestId('event-status');
    expect(screen.queryByTestId('event-address')).toBeNull();
    expect(screen.getByTestId('event-settings').textContent).toContain('We Owe off');
  });

  it('EVT-M-01: a Unit read that fails still names the event, with its times read in UTC, and offers a retry', async () => {
    const user = userEvent.setup();
    renderPage([
      campaignRead(),
      eventRead(),
      unitRefusal(1),
      unitRead(),
      catalogRead(),
      allocationsRead(),
    ]);

    const interval = await screen.findByTestId('event-interval');
    expect(interval.textContent).toContain('3:00 PM');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Library on Main');
    const unitError = screen.getByTestId('event-unit-load-error');
    expect(unitError).toHaveTextContent('Times are shown in UTC');

    await user.click(screen.getByTestId('event-unit-retry'));

    await waitFor(() => {
      expect(screen.getByTestId('event-interval').textContent).toContain('9:00 AM');
    });
    expect(screen.queryByTestId('event-unit-load-error')).toBeNull();
  });

  it('the back link returns to the campaign’s event list', async () => {
    const user = userEvent.setup();
    renderPage(pageReads());

    await screen.findByTestId('event-status');
    await user.click(screen.getByRole('button', { name: 'Back to events' }));

    expect((await screen.findByTestId('landed-on-events')).textContent).toBe(LIST_ROUTE);
  });

  it('the page waits on the event read rather than showing an empty page', async () => {
    renderPage(pageReads());

    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(screen.queryByTestId('event-status')).toBeNull();
    await screen.findByTestId('event-status');
  });
});

describe('EVT-M-02, EVT-M-03: the four actions follow the event’s state', () => {
  it('EVT-M-02: a scheduled event offers Edit and Cancel, and no replacement', async () => {
    renderPage(pageReads());

    await screen.findByTestId('edit-event');
    expect(screen.getByTestId('edit-event')).toBeEnabled();
    expect(screen.getByTestId('cancel-event')).toBeEnabled();
    expect(screen.getByTestId('recreate-event')).toBeDisabled();
    expect(screen.queryByTestId('cancel-refusal-note')).toBeNull();
    expect(screen.getByTestId('show-sell-report-link')).toHaveAttribute(
      'href',
      `/show-sell/units/${UNIT}/campaigns/${UC}/show-sell/${SSE}/report`,
    );
  });

  it('SSE-06: a running event offers no Cancel and says why where the button is', async () => {
    renderPage(pageReads(eventFixture({ status: 'ACTIVE' })));

    await screen.findByTestId('cancel-event');
    expect(screen.getByTestId('cancel-event')).toBeDisabled();
    expect(screen.getByTestId('recreate-event')).toBeDisabled();
    expect(screen.getByTestId('edit-event')).toBeEnabled();
    expect(screen.getByTestId('cancel-refusal-note').textContent).toContain('already started');
    expect(screen.getByTestId('event-status')).toHaveTextContent('Running');
  });

  it('SSE-06: an ended event offers no Cancel, and finalizing is what closes it', async () => {
    renderPage(pageReads(eventFixture({ status: 'ENDED' })));

    await screen.findByTestId('cancel-event');
    expect(screen.getByTestId('cancel-event')).toBeDisabled();
    expect(screen.getByTestId('recreate-event')).toBeDisabled();
    expect(screen.getByTestId('cancel-refusal-note').textContent).toContain('finalizing');
    expect(screen.getByTestId('event-status')).toHaveTextContent('Ended, awaiting finalization');
  });

  it('EVT-M-03: a cancelled event keeps its reason in view and offers a replacement, not a cancel', async () => {
    renderPage(pageReads(eventFixture({
      status: 'CANCELLED',
      cancelledByAccountId: 'ACCOUNT#casey',
      cancelledAt: '2026-03-21T15:00:00.000Z',
      cancellationReason: 'Store closed for the holiday',
    })));

    expect(await screen.findByTestId('event-status')).toHaveTextContent('Cancelled');
    expect(screen.getByTestId('cancellation-reason').textContent).toContain('Cancelled: Store closed for the holiday');
    expect(screen.getByTestId('cancel-event')).toBeDisabled();
    expect(screen.getByTestId('edit-event')).toBeDisabled();
    expect(screen.getByTestId('recreate-event')).toBeEnabled();
    expect(screen.queryByTestId('cancel-refusal-note')).toBeNull();
  });

  it('EVT-M-03: a cancelled row with no stored reason shows no reason line', async () => {
    renderPage(pageReads(eventFixture({ status: 'CANCELLED', cancellationReason: null })));

    await screen.findByTestId('event-status');
    expect(screen.queryByTestId('cancellation-reason')).toBeNull();
  });

  it('EVT-M-03: the notice after a cancel counts what the write released', async () => {
    const user = userEvent.setup();
    renderPage([
      ...pageReads(),
      cancelWrite('Store closed for the holiday', 'test-idem-1', [allocationFixture(CARAMEL), allocationFixture(BUTTER)], [signupFixture()]),
      cancelWrite('Road work on Main St', 'test-idem-2', [allocationFixture(CARAMEL)], []),
    ]);

    await screen.findByTestId('cancel-event');
    await user.click(screen.getByTestId('cancel-event'));
    await typeInto('cancellation-reason-input', 'Store closed for the holiday', user);
    await user.click(screen.getByTestId('submit-cancel-event'));

    expect((await screen.findByTestId('event-action-notice-text')).textContent).toBe(
      'Cancelled: 2 product allocations released back to the campaign, 1 Scout signup cancelled.',
    );
    await user.click(screen.getByTestId('dismiss-event-action-notice'));
    expect(screen.queryByTestId('event-action-notice')).toBeNull();

    await user.click(screen.getByTestId('cancel-event'));
    await typeInto('cancellation-reason-input', 'Road work on Main St', user);
    await user.click(screen.getByTestId('submit-cancel-event'));

    expect((await screen.findByTestId('event-action-notice-text')).textContent).toBe(
      'Cancelled: 1 product allocation released back to the campaign, 0 Scout signups cancelled.',
    );
  });
});

describe('SSE-07, §6.1: the dialogs the header opens', () => {
  it('EVT-M-02, SSE-07: Edit opens with the interval shown, locked, and named as unchangeable', async () => {
    const user = userEvent.setup();
    renderPage(pageReads());

    await screen.findByTestId('edit-event');
    await user.click(screen.getByTestId('edit-event'));

    expect(await screen.findByTestId('edit-event-title')).toHaveTextContent('Edit this Show & Sell');
    expect(screen.getByTestId('times-immutable-note').textContent).toContain('read-only');
    expect(screen.getByTestId('edit-event-times').textContent).toContain('9:00 AM');
    expect(screen.getByTestId('event-start-input')).toHaveValue('2026-03-28T09:00');
    expect(screen.getByTestId('event-end-input')).toHaveValue('2026-03-28T12:30');
    expect(screen.getByTestId('event-start-input')).toBeDisabled();
    expect(screen.getByTestId('event-end-input')).toBeDisabled();
    expect(screen.getByTestId('event-location-input')).toHaveValue('Library on Main');
    const eventSplit = await findOption('event-split-select', 'Split by worked time', user);
    expect(eventSplit.getAttribute('aria-selected')).toBe('true');
  });

  it('§6.1: Create another carries the cancelled event’s words and none of its times', async () => {
    const user = userEvent.setup();
    renderPage(pageReads(eventFixture({
      status: 'CANCELLED',
      cancelledByAccountId: 'ACCOUNT#casey',
      cancelledAt: '2026-03-21T15:00:00.000Z',
      cancellationReason: 'Store closed for the holiday',
    })));

    await screen.findByTestId('recreate-event');
    await user.click(screen.getByTestId('recreate-event'));

    expect(await screen.findByTestId('create-event-title')).toHaveTextContent('Create the replacement event');
    expect(screen.getByTestId('recreate-note').textContent).toContain('Library on Main');
    expect(screen.getByTestId('recreate-note').textContent).toContain('stays cancelled');
    expect(screen.getByTestId('event-location-input')).toHaveValue('Library on Main');
    expect(screen.getByTestId('event-address-input')).toHaveValue('200 Main St');
    expect(checkboxInside(screen.getByTestId('event-we-owe-switch'))).not.toBeChecked();
    expect(screen.getByTestId('event-start-input')).toHaveValue('');
    expect(screen.getByTestId('event-end-input')).toHaveValue('');
    expect(screen.getByTestId('event-start-input')).toBeEnabled();
    expect(screen.queryByTestId('times-immutable-note')).toBeNull();
  });

  it('passes EventUnitContext without a campaignName field', async () => {
    renderPage(pageReads());

    await screen.findByTestId('event-status');
    expect(dialogContexts.length).toBeGreaterThan(0);
    expect(dialogContexts.at(-1)).not.toHaveProperty('campaignName');
  });
});

describe('§3.5.2-§3.5.4: the boards under the header belong to this event', () => {
  it('each board is mounted for this event, and its read carries this event’s ids', async () => {
    const user = userEvent.setup();
    renderPage(pageReads());

    await screen.findByTestId(`allocation-row-${CARAMEL}`);
    expect(screen.getByTestId(`allocation-row-${RETIRED}`)).toBeInTheDocument();
    expect(sent.allocations[0]).toEqual(ALLOCATION_VARIABLES);

    await user.click(screen.getByTestId('tab-slots'));
    const slotRow = await screen.findByTestId(`slot-row-${FIRST}`);
    expect(within(slotRow).getByTestId(`slot-interval-${FIRST}`).textContent).toContain('9:00 AM');
    expect(screen.queryByTestId('no-slots')).toBeNull();

    await user.click(screen.getByTestId('tab-signups'));
    await screen.findByTestId(`signup-row-${FIRST}#${AVERY}`);
    expect(sent.signups[0]).toEqual(SIGNUP_VARIABLES);
    expect(await screen.findByTestId(`signup-scout-${FIRST}#${AVERY}`)).toHaveTextContent('Avery Scout');
    expect(sent.roster[0]).toEqual(ROSTER_VARIABLES);
    expect(new Set(addressedBy(sent.signups))).toEqual(new Set([SSE]));
    expect(addressedBy(sent.event)).toEqual([SSE]);
  });

  it('the Sales desk and the We Owe board mount for this event, and read by its ids', async () => {
    const user = userEvent.setup();
    renderPage(moneyPageReads());

    await screen.findByTestId(`allocation-row-${CARAMEL}`);

    await user.click(screen.getByTestId('tab-sales'));
    await screen.findByTestId('sale-entry-form');
    expect(await screen.findByTestId('sale-list-empty')).toHaveTextContent('No sales');
    expect(sent.sales[0]).toEqual(DESK_SALES_VARIABLES);
    await waitFor(() => expect(sent.methods.length).toBeGreaterThan(0));
    await waitFor(() => expect(sent.obligations.length).toBeGreaterThan(0));
    expect(sent.methods[0]).toEqual(METHODS_VARIABLES);
    expect(sent.obligations[0]).toEqual(OBLIGATIONS_VARIABLES);

    await user.click(screen.getByTestId('tab-weowe'));
    await screen.findByTestId('we-owe-empty');
    expect(new Set(addressedBy(sent.obligations))).toEqual(new Set([SSE]));
    expect(
      new Set(sent.obligations.map((variables) => (variables as { unitCampaignId?: string }).unitCampaignId)),
    ).toEqual(new Set([UC]));
  });
});

describe('the read the page is standing on', () => {
  it('FORBIDDEN answers a sentence, not a blank page', async () => {
    renderPage([campaignRead(), eventRefusal(new GraphQLError('not yours', { extensions: { errorCode: 'FORBIDDEN' } })), unitRead()]);

    await screen.findByText(EVENT_SENTENCE);
    expect(screen.queryByTestId('tab-allocations')).toBeNull();
    expect(screen.queryByRole('progressbar')).toBeNull();
  });

  it('NOT_FOUND answers the same sentence, so an id is never confirmed real', async () => {
    renderPage([campaignRead(), eventRefusal(new GraphQLError('no such event', { extensions: { errorCode: 'NOT_FOUND' } })), unitRead()]);

    await screen.findByText(EVENT_SENTENCE);
    expect(screen.queryByTestId('event-status')).toBeNull();
  });

  it('a transport failure answers the same sentence rather than a spinner forever', async () => {
    renderPage([campaignRead(), eventRefusal(new Error('network is unreachable')), unitRead()]);

    await screen.findByText(EVENT_SENTENCE);
    expect(screen.queryByRole('progressbar')).toBeNull();
  });

  it('an event id under another campaign answers like one that does not exist', async () => {
    renderPage(pageReads(eventFixture({ unitCampaignId: 'pack-3149-winter' })));

    await screen.findByText(EVENT_SENTENCE);
    expect(screen.queryByTestId('event-status')).toBeNull();
    expect(sent.event[0]).toEqual({ showAndSellId: SSE });
  });

  it('an event id under another Unit answers like one that does not exist and mounts no write controls', async () => {
    renderPage(pageReads(eventFixture({ unitId: 'pack-9999' })));

    await screen.findByText(EVENT_SENTENCE);
    expect(screen.queryByTestId('event-status')).toBeNull();
    expect(screen.queryByTestId('edit-event')).toBeNull();
    expect(screen.queryByTestId('cancel-event')).toBeNull();
    expect(screen.queryByTestId('tab-allocations')).toBeNull();
  });

  it('a mismatched URL unitId/unitCampaignId shows a neutral scope error and mounts no write controls', async () => {
    renderPage([campaignRead({ unitId: 'pack-9999' }), eventRead(), unitRead()]);

    await screen.findByText(SCOPE_MISMATCH);
    expect(screen.queryByText(/nothing to report on/i)).toBeNull();
    expect(screen.queryByTestId('event-status')).toBeNull();
    expect(screen.queryByTestId('edit-event')).toBeNull();
    expect(screen.queryByTestId('cancel-event')).toBeNull();
    expect(screen.queryByTestId('tab-allocations')).toBeNull();
  });

  it('shows neutral load-failure copy instead of report wording on a campaign transport failure', async () => {
    renderPage([
      {
        request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: UC } },
        error: new TypeError('Failed to fetch'),
      },
      eventRead(),
      unitRead(),
    ]);

    const failure = await screen.findByTestId('unit-campaign-gate-failure');
    expect(failure.textContent).toContain('This campaign could not be loaded.');
    expect(failure.textContent).not.toMatch(/nothing to report on/i);
    expect(screen.queryByTestId('event-status')).toBeNull();
  });

  it('starts event and unit reads concurrently while the campaign access check is still pending', async () => {
    const started = new Map<string, { variables: Record<string, unknown>; context: Record<string, unknown> }>();
    let releaseCampaign!: (result: FetchResult) => void;
    const gateLink = new ApolloLink((operation, forward) => {
      started.set(operation.operationName ?? '', {
        variables: operation.variables as Record<string, unknown>,
        context: operation.getContext() as Record<string, unknown>,
      });
      if (operation.operationName === 'GetUnitCampaign') {
        return new Observable<FetchResult>((observer) => {
          releaseCampaign = (result) => {
            observer.next(result);
            observer.complete();
          };
        });
      }
      return forward(operation);
    });
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: gateLink.concat(new MockLink([eventRead(), unitRead(), catalogRead(), allocationsRead()] as never)),
    });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[DETAIL_ROUTE]}>
          <Routes>
            <Route path={DETAIL_PATH} element={<ShowSellEventDetailPage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await waitFor(() => {
      expect(started.has('GetUnitCampaign')).toBe(true);
      expect(started.has('GetShowAndSell')).toBe(true);
      expect(started.has('GetUnit')).toBe(true);
    });
    expect(started.get('GetShowAndSell')?.variables).toEqual({ showAndSellId: SSE });
    expect(started.get('GetUnit')?.variables).toEqual({ unitId: UNIT });
    expect(started.get('GetShowAndSell')?.context.suppressErrorToast).toBe(true);
    expect(started.get('GetUnit')?.context.suppressErrorToast).toBe(true);
    expect(screen.queryByTestId('event-status')).toBeNull();

    releaseCampaign({ data: { unitCampaign: campaignFixture({ unitId: 'pack-9999' }) } });

    await screen.findByText(SCOPE_MISMATCH);
    expect(screen.queryByTestId('event-status')).toBeNull();
    expect(screen.queryByTestId('edit-event')).toBeNull();
    expect(screen.queryByTestId('tab-allocations')).toBeNull();
  });

  it('resets EventDetailBody tab and dialog state when navigating between cached campaign event routes', async () => {
    const otherCampaign = 'pack-3149-winter';
    const otherEvent = 'school';
    const user = userEvent.setup();
    const otherEventFixture = eventFixture({
      showAndSellId: otherEvent,
      unitCampaignId: otherCampaign,
      locationName: 'School Gym',
    });
    const otherMocks = [
      ...pageReads(),
      {
        request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: otherCampaign } },
        maxUsageCount: READ_LIMIT,
        result: { data: { unitCampaign: campaignFixture({ unitCampaignId: otherCampaign, campaignName: 'Winter Popcorn 2026' }) } },
      },
      {
        request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: otherEvent } },
        maxUsageCount: READ_LIMIT,
        result: { data: { showAndSell: otherEventFixture } },
      },
      {
        request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: otherCampaign } },
        maxUsageCount: READ_LIMIT,
        result: {
          data: {
            unitCampaignCatalog: {
              __typename: 'UnitCampaignCatalog',
              catalogId: 'CATALOG#popcorn-2026',
              catalogName: 'Popcorn 2026',
              products: [],
            },
          },
        },
      },
      {
        request: { query: LIST_EVENT_INVENTORY_ALLOCATIONS, variables: { ...ALLOCATION_VARIABLES, unitCampaignId: otherCampaign } },
        maxUsageCount: READ_LIMIT,
        result: {
          data: {
            eventInventoryAllocations: {
              __typename: 'EventInventoryAllocationConnection',
              items: [],
              pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
            },
          },
        },
      },
    ];
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: new MockLink(otherMocks as never),
    });
    function RouteSwitcher() {
      const navigate = useNavigate();
      return (
        <>
          <button
            type="button"
            data-testid="switch-event"
            onClick={() => void navigate(`/show-sell/units/${UNIT}/campaigns/${otherCampaign}/show-sell/${otherEvent}`)}
          >
            Switch
          </button>
          <ShowSellEventDetailPage />
        </>
      );
    }
    // Pre-warm cache for the second event route so navigation renders synchronously.
    await client.query({ query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: otherCampaign } });
    await client.query({ query: GET_SHOW_AND_SELL, variables: { showAndSellId: otherEvent } });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[DETAIL_ROUTE]}>
          <Routes>
            <Route path={DETAIL_PATH} element={<RouteSwitcher />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    await screen.findByTestId('event-status');
    await user.click(screen.getByTestId('tab-slots'));
    expect(screen.getByTestId('tab-slots')).toHaveAttribute('aria-selected', 'true');
    await user.click(screen.getByTestId('edit-event'));
    expect(await screen.findByTestId('edit-event-title')).toBeInTheDocument();

    await user.click(screen.getByTestId('switch-event'));
    expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent('School Gym');
    expect(screen.getByTestId('tab-allocations')).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByTestId('edit-event-title')).toBeNull();
  });

  it('refetches failed event and unit queries when retrying a failed campaign gate', async () => {
    const user = userEvent.setup();
    const calls = { campaign: 0, event: 0, unit: 0 };
    const countingLink = new ApolloLink((operation, forward) => {
      if (operation.operationName === 'GetUnitCampaign') calls.campaign += 1;
      if (operation.operationName === 'GetShowAndSell') calls.event += 1;
      if (operation.operationName === 'GetUnit') calls.unit += 1;
      return forward(operation);
    });
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: countingLink.concat(
        new MockLink([
          {
            request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: UC } },
            maxUsageCount: 1,
            error: new TypeError('Failed to fetch'),
          },
          {
            request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: SSE } },
            maxUsageCount: 1,
            error: new TypeError('Failed to fetch'),
          },
          {
            request: { query: GET_UNIT, variables: { unitId: UNIT } },
            maxUsageCount: 1,
            error: new TypeError('Failed to fetch'),
          },
          campaignRead(),
          eventRead(),
          unitRead(),
          catalogRead(),
          allocationsRead(),
        ] as never),
      ),
    });

    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[DETAIL_ROUTE]}>
          <Routes>
            <Route path={DETAIL_PATH} element={<ShowSellEventDetailPage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    const failure = await screen.findByTestId('unit-campaign-gate-failure');
    expect(failure.textContent).toContain('This campaign could not be loaded.');
    await waitFor(() => {
      expect(calls.campaign).toBe(1);
      expect(calls.event).toBe(1);
      expect(calls.unit).toBe(1);
    });

    await user.click(screen.getByTestId('unit-campaign-gate-retry'));

    expect(await screen.findByTestId('event-status')).toHaveTextContent('Scheduled');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Library on Main');
    expect(screen.getByTestId('event-interval').textContent).toContain('9:00 AM');
    expect(screen.queryByText(EVENT_SENTENCE)).toBeNull();
    expect(screen.queryByTestId('event-unit-load-error')).toBeNull();
    expect(calls).toEqual({ campaign: 2, event: 2, unit: 2 });
  });

  it('a route that names no id reads nothing and answers the same sentence', async () => {
    renderPageWithoutIds(emptyIdReads());

    await screen.findByText(CAMPAIGN_SENTENCE);
    expect(sent.event).toHaveLength(0);
    expect(sent.unit).toHaveLength(0);
    expect(screen.queryByTestId('event-status')).toBeNull();
    expect(screen.queryByTestId('tab-allocations')).toBeNull();
  });
});
