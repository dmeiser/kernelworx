
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { GraphQLError } from 'graphql';
import { MemoryRouter } from 'react-router-dom';
import { UnitCampaignJoinPage } from '../src/pages/UnitCampaignJoinPage';
import {
  CREATE_CAMPAIGN,
  GET_UNIT_CAMPAIGN_JOIN_CONTEXT,
  GET_UNIT_CAMPAIGN_JOIN_INFO,
  JOIN_UNIT_CAMPAIGN,
  LIST_JOIN_CAMPAIGNS_BY_PROFILE,
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
} from '../src/lib/graphql';
import { joinPreviewFixture, membershipFixture, scoutProfileFixture } from './helpers/unitFixtures';
import { chooseOption, typeInto } from './helpers/unitUi';
import { SCOUT_CAMPAIGN_JOINS_CHANGED_EVENT } from '../src/lib/units';

const JOIN_CODE = 'JOIN1234CODE5678';
const PROFILES_PAGE = { limit: 100, nextToken: undefined };

let keySequence = 0;

beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

const devon = scoutProfileFixture();
const emery = scoutProfileFixture({
  profileId: 'PROFILE#emery',
  ownerAccountId: 'ACCOUNT#emery',
  sellerName: 'Emery Scout',
  isOwner: false,
  latestCampaign: {
    __typename: 'Campaign',
    campaignId: 'CAMPAIGN#emery',
    campaignName: 'Emery 2026',
    campaignYear: 2026,
    isActive: true,
  },
});

function profilesQuery(profiles: unknown[]) {
  return {
    request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
    result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles, nextToken: null } } },
  };
}

function scoutCampaignFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'Campaign',
    campaignId: 'CAMPAIGN#devon',
    campaignName: 'Devon 2026',
    campaignYear: 2026,
    createdAt: '2026-01-02T15:00:00Z',
    catalogId: 'CATALOG#popcorn-2026',
    catalog: { __typename: 'Catalog', catalogName: 'Popcorn 2026' },
    isActive: true,
    unitCampaignId: null,
    ...overrides,
  };
}

function campaignsQuery(profileId: string, campaigns: unknown[], nextToken: string | null = null, cursor?: string) {
  return {
    request: {
      query: LIST_JOIN_CAMPAIGNS_BY_PROFILE,
      variables: cursor ? { profileId, limit: 100, nextToken: cursor } : { profileId, limit: 100 },
    },
    result: {
      data: {
        listCampaignsByProfile: {
          __typename: 'CampaignConnection',
          campaigns,
          nextToken,
        },
      },
    },
  };
}

const devonCampaign = scoutCampaignFixture();
const emeryCampaign = scoutCampaignFixture({
  campaignId: 'CAMPAIGN#emery',
  campaignName: 'Emery 2026',
});
const sharedWriteCampaign = scoutCampaignFixture({
  campaignId: 'CAMPAIGN#shared-write',
  campaignName: 'Shared 2026',
});

function joinContextQuery(
  overrides: Record<string, unknown> = {},
  profileId = 'PROFILE#no-campaign',
  joinCode = JOIN_CODE,
) {
  return {
    request: { query: GET_UNIT_CAMPAIGN_JOIN_CONTEXT, variables: { joinCode, profileId } },
    result: {
      data: {
        unitCampaignJoinContext: {
          __typename: 'UnitCampaignJoinContext',
          unitCampaignId: 'UNIT_CAMPAIGN#uc-join-1',
          catalogId: 'CATALOG#popcorn-2026',
          unitType: 'Pack',
          unitNumber: 3149,
          city: 'Springfield',
          state: 'IL',
          ...overrides,
        },
      },
    },
  };
}

const joinInfoQuery = {
  request: { query: GET_UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: JOIN_CODE } },
  result: { data: { unitCampaignJoinInfo: joinPreviewFixture() } },
};

async function enterCode(user: ReturnType<typeof userEvent.setup>) {
  await typeInto('join-code-input', JOIN_CODE, user);
  await user.click(await screen.findByTestId('lookup-join-code'));
}

async function waitForCampaignPickerReady() {
  await waitFor(async () => {
    const select = await screen.findByTestId('join-campaign');
    expect(select.querySelector('.MuiSelect-select')).not.toHaveAttribute('aria-disabled', 'true');
  });
}

function sharesQuery(shares: unknown[]) {
  return { request: { query: LIST_MY_SHARES, variables: {} }, result: { data: { listMyShares: shares } } };
}

function sharedProfileFixture(overrides: Record<string, unknown> = {}) {
  return {
    __typename: 'SharedProfile',
    profileId: 'PROFILE#shared-write',
    ownerAccountId: 'ACCOUNT#another',
    sellerName: 'Shared Scout',
    unitType: 'Pack',
    unitNumber: 3149,
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-01T00:00:00Z',
    isOwner: false,
    permissions: ['WRITE'],
    latestCampaign: {
      __typename: 'Campaign',
      campaignId: 'CAMPAIGN#shared-write',
      campaignName: 'Shared 2026',
      campaignYear: 2026,
      isActive: true,
    },
    ...overrides,
  };
}

function matchesJoinContextVars(variables: { profileId?: string; joinCode?: string } | undefined, profileId: string): boolean {
  return variables?.joinCode === JOIN_CODE && variables?.profileId === profileId;
}

function isContextMockFor(mock: unknown, profileId: string): boolean {
  const req = (mock as { request?: { query?: unknown; variables?: { profileId?: string; joinCode?: string } } }).request;
  return req?.query === GET_UNIT_CAMPAIGN_JOIN_CONTEXT && matchesJoinContextVars(req.variables, profileId);
}

function hasContextMockFor(mocks: unknown[], profileId: string): boolean {
  return mocks.some((mock) => isContextMockFor(mock, profileId));
}

function renderPage(mocks: unknown[]) {
  const defaultContextMocks = ['PROFILE#devon', 'PROFILE#emery', 'PROFILE#shared-write']
    .filter((profileId) => !hasContextMockFor(mocks, profileId))
    .map((profileId) => joinContextQuery({}, profileId));
  const withShares = [...mocks, ...defaultContextMocks, sharesQuery([])] as never[];
  render(
    <MemoryRouter>
      <MockedProvider mocks={withShares}>
        <UnitCampaignJoinPage />
      </MockedProvider>
    </MemoryRouter>,
  );
}

describe('UnitCampaignJoinPage', () => {
  it('answers a join code with only the preview the server projects', async () => {
    renderPage([profilesQuery([devon, emery]), joinInfoQuery]);
    const user = userEvent.setup();

    await enterCode(user);

    const preview = await screen.findByTestId('join-preview');
    expect(within(preview).getByText('Pack 3149 (Springfield, IL) · 2026 · Popcorn 2026')).toBeInTheDocument();
    expect(within(preview).getByText('Active')).toBeInTheDocument();
    expect(within(preview).queryByText('Open')).not.toBeInTheDocument();
    expect(preview.textContent).not.toContain('PROFILE#');
    expect(preview.textContent).not.toContain('ACCOUNT#');
  });

  it('renders Closed on the join preview chip when the campaign is inactive', async () => {
    const closedPreviewQuery = {
      request: { query: GET_UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: JOIN_CODE } },
      result: { data: { unitCampaignJoinInfo: joinPreviewFixture({ isActive: false }) } },
    };
    renderPage([profilesQuery([devon, emery]), closedPreviewQuery]);
    const user = userEvent.setup();

    await enterCode(user);

    const preview = await screen.findByTestId('join-preview');
    expect(within(preview).getByText('Closed')).toBeInTheDocument();
    expect(within(preview).queryByText('Open')).not.toBeInTheDocument();
    // A Closed campaign cannot be joined (the backend refuses it), so the join
    // flow is never offered: wait out the mount window, then assert no controls.
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(screen.queryByTestId('join-profile')).not.toBeInTheDocument();
    expect(screen.queryByTestId('join-campaign')).not.toBeInTheDocument();
  });

  it('Devon joins Avery’s Unit Campaign with his own Scout profile', async () => {
    const joined = membershipFixture({ status: 'ACTIVE' });
    const mocks = [
      profilesQuery([devon, emery]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: joined } },
      },
      profilesQuery([devon, emery]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent(
      'Joined Fall Popcorn. Your Unit admin can now add you to events.',
    );
    expect(screen.getByTestId('join-success-signups')).toHaveAttribute(
      'href',
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/opportunities?profile=PROFILE%23devon',
    );
    expect(screen.getByTestId('join-success-report')).toHaveAttribute(
      'href',
      '/show-sell/campaigns/UNITCAMP%23pack-3149-fall/scout-report/PROFILE%23devon',
    );
  });

  it('omits post-join navigation links when the server returns no unitCampaignId', async () => {
    const joined = membershipFixture({ status: 'ACTIVE', unitCampaignId: undefined });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: joined } },
      },
      profilesQuery([devon]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent(
      'Joined Fall Popcorn. Your Unit admin can now add you to events.',
    );
    expect(screen.queryByTestId('join-success-signups')).not.toBeInTheDocument();
    expect(screen.queryByTestId('join-success-report')).not.toBeInTheDocument();
  });

  it('lets a Scout choose an older campaign instead of always submitting the latest campaign', async () => {
    const olderCampaign = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-2025',
      campaignName: 'Devon 2025',
      campaignYear: 2025,
      catalogId: 'CATALOG#popcorn-2026',
      catalog: { __typename: 'Catalog', catalogName: 'Popcorn 2026' },
    });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign, olderCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: {
              joinCode: JOIN_CODE,
              campaignId: 'CAMPAIGN#devon-2025',
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#devon-2025', status: 'ACTIVE' }) } },
      },
      profilesQuery([devon]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await chooseOption('join-campaign', 'Devon 2025 (2025) · Popcorn 2026', user);
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent(
      'Joined Fall Popcorn. Your Unit admin can now add you to events.',
    );
  });

  it('paginates through profile campaigns so an older active campaign beyond page 1 can be selected', async () => {
    const olderCampaign = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-2024',
      campaignName: 'Devon 2024',
      campaignYear: 2024,
      catalogId: 'CATALOG#popcorn-2026',
      catalog: { __typename: 'Catalog', catalogName: 'Popcorn 2026' },
      isActive: true,
    });
    const inactiveCampaign = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-2023',
      campaignName: 'Devon 2023',
      campaignYear: 2023,
      catalogId: 'CATALOG#popcorn-2026',
      catalog: { __typename: 'Catalog', catalogName: 'Popcorn 2026' },
      isActive: false,
    });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign], 'page-2'),
      campaignsQuery('PROFILE#devon', [olderCampaign, inactiveCampaign], null, 'page-2'),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: {
              joinCode: JOIN_CODE,
              campaignId: 'CAMPAIGN#devon-2024',
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#devon-2024', status: 'ACTIVE' }) } },
      },
      profilesQuery([devon]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-2023')).toHaveClass('Mui-disabled');
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-2023')).toHaveTextContent(
      'Devon 2023 (2023) · Popcorn 2026 · inactive',
    );
    await user.click(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-2024'));
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('keeps submit disabled while campaigns load and on first-page failure, then allows retry', async () => {
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      {
        request: {
          query: LIST_JOIN_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: 'PROFILE#devon', limit: 100 },
        },
        error: new Error('Campaign list unavailable'),
      },
      campaignsQuery('PROFILE#devon', [devonCampaign]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByText('Could not load all campaigns for this Scout.')).toBeInTheDocument();
    expect(screen.getByTestId('submit-join')).toBeDisabled();

    await user.click(screen.getByTestId('retry-load-campaigns'));
    await waitForCampaignPickerReady();
    expect(screen.getByTestId('submit-join')).toBeEnabled();
  });

  it('skips an empty first page and still offers campaigns from the next page', async () => {
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [], 'page-2'),
      campaignsQuery('PROFILE#devon', [devonCampaign], null, 'page-2'),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    expect(screen.getByTestId('submit-join')).toBeEnabled();
  });

  it('stops at the campaign page cap with a non-retryable error', async () => {
    const pageMocks = Array.from({ length: 20 }, (_, index) =>
      campaignsQuery(
        'PROFILE#devon',
        [scoutCampaignFixture({ campaignId: `CAMPAIGN#page-${index}`, campaignName: `Page ${index}` })],
        `cursor-${index}`,
        index === 0 ? undefined : `cursor-${index - 1}`,
      ),
    );
    renderPage([profilesQuery([devon]), joinInfoQuery, ...pageMocks]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(
      await screen.findByText('This Scout has more campaigns than can be listed here; not all campaigns could be loaded.'),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('retry-load-campaigns')).not.toBeInTheDocument();
  });

  it('surfaces the generic error when a campaigns page is malformed', async () => {
    const malformed = {
      request: {
        query: LIST_JOIN_CAMPAIGNS_BY_PROFILE,
        variables: { profileId: 'PROFILE#devon', limit: 100 },
      },
      result: {
        data: {
          listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: null, nextToken: null },
        },
      },
    };
    renderPage([profilesQuery([devon]), joinInfoQuery, malformed]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByText('Could not load all campaigns for this Scout.')).toBeInTheDocument();
  });

  it('surfaces a non-retryable error when a campaigns page omits nextToken', async () => {
    renderPage([
      profilesQuery([devon]),
      joinInfoQuery,
      {
        request: { query: LIST_JOIN_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#devon', limit: 100 } },
        result: {
          data: {
            listCampaignsByProfile: {
              __typename: 'CampaignConnection',
              campaigns: [devonCampaign],
            },
          },
        },
      },
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByText('Could not load all campaigns for this Scout.')).toBeInTheDocument();
    expect(screen.queryByTestId('retry-load-campaigns')).not.toBeInTheDocument();
  });

  it('surfaces the generic error when a campaigns page cursor is an empty string', async () => {
    renderPage([profilesQuery([devon]), joinInfoQuery, campaignsQuery('PROFILE#devon', [devonCampaign], '')]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByText('Could not load all campaigns for this Scout.')).toBeInTheDocument();
  });

  it('surfaces the generic error when a campaign item has an unparseable createdAt', async () => {
    const malformedItem = scoutCampaignFixture({ createdAt: 'not-a-date' });
    renderPage([profilesQuery([devon]), joinInfoQuery, campaignsQuery('PROFILE#devon', [malformedItem])]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByText('Could not load all campaigns for this Scout.')).toBeInTheDocument();
  });

  it('surfaces the generic error when a campaigns page cursor is not a string', async () => {
    renderPage([
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign], 7 as unknown as string),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByText('Could not load all campaigns for this Scout.')).toBeInTheDocument();
  });

  it('labels a campaign whose catalog has no name without a catalog suffix', async () => {
    const noCatalogName = scoutCampaignFixture({ catalog: null });
    renderPage([profilesQuery([devon]), joinInfoQuery, campaignsQuery('PROFILE#devon', [noCatalogName])]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon')).toHaveTextContent('Devon 2026 (2026)');
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon')).not.toHaveTextContent('Popcorn');
  });

  it('a join the server refuses without a reason still says the Scout could not join', async () => {
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new Error(''),
      },
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByText('You could not join this campaign.')).toBeInTheDocument();
  });

  it('retains loaded page 1 campaigns when page 2 fails but blocks submit until a campaign is chosen', async () => {
    const otherCampaign = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-2025',
      campaignName: 'Devon 2025',
      campaignYear: 2025,
      createdAt: '2025-01-02T15:00:00Z',
    });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign, otherCampaign], 'page-2'),
      {
        request: {
          query: LIST_JOIN_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: 'PROFILE#devon', limit: 100, nextToken: 'page-2' },
        },
        error: new Error('Page 2 failed'),
      },
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByText('Could not load all campaigns for this Scout.')).toBeInTheDocument();
    await waitForCampaignPickerReady();
    expect(screen.getByTestId('submit-join')).toBeDisabled();
    expect(screen.getByTestId('retry-load-campaigns')).toBeInTheDocument();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    await user.keyboard('{Escape}');
    expect(screen.getByTestId('submit-join')).toBeDisabled();
    await chooseOption('join-campaign', 'Devon 2025 (2025) · Popcorn 2026', user);
    expect(screen.getByTestId('submit-join')).toBeEnabled();
  });

  it('auto-selects a matching-catalog campaign when the latest campaign has the wrong catalog', async () => {
    const wrongCatalogLatest = scoutCampaignFixture({
      catalogId: 'CATALOG#other-2026',
      catalog: { __typename: 'Catalog', catalogName: 'Other Catalog' },
    });
    const matchingOlder = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-2025',
      campaignName: 'Devon 2025',
      campaignYear: 2025,
      createdAt: '2025-01-02T15:00:00Z',
      catalog: { __typename: 'Catalog', catalogName: 'Popcorn 2026' },
    });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [wrongCatalogLatest, matchingOlder]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: {
              joinCode: JOIN_CODE,
              campaignId: 'CAMPAIGN#devon-2025',
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#devon-2025', status: 'ACTIVE' }) } },
      },
      profilesQuery([devon]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    expect(screen.getByTestId('submit-join')).toBeEnabled();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon')).toHaveClass('Mui-disabled');
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-2025')).not.toHaveClass('Mui-disabled');
    await user.keyboard('{Escape}');
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('matches campaigns by authoritative catalogId even when two catalogs share the same display name or catalog is null', async () => {
    const sameNameWrongId = scoutCampaignFixture({
      catalogId: 'CATALOG#wrong-id',
      catalog: { __typename: 'Catalog', catalogName: 'Popcorn 2026' },
    });
    const matchingOlderNullCatalog = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-2025',
      campaignName: 'Devon 2025',
      campaignYear: 2025,
      createdAt: '2025-01-02T15:00:00Z',
      catalogId: 'CATALOG#popcorn-2026',
      catalog: null,
    });
    renderPage([
      profilesQuery([devon]),
      joinInfoQuery,
      joinContextQuery({ catalogId: 'CATALOG#popcorn-2026' }, 'PROFILE#devon'),
      campaignsQuery('PROFILE#devon', [sameNameWrongId, matchingOlderNullCatalog]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: {
              joinCode: JOIN_CODE,
              campaignId: 'CAMPAIGN#devon-2025',
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#devon-2025', status: 'ACTIVE' }) } },
      },
      profilesQuery([devon]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon')).toHaveClass('Mui-disabled');
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-2025')).not.toHaveClass('Mui-disabled');
    await user.keyboard('{Escape}');
    expect(screen.getByTestId('submit-join')).toBeEnabled();
    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('clears a manually chosen campaign when looking up a new join code with a different catalogId', async () => {
    const SECOND_CODE = 'CODE2345DIFF6789';
    const olderOtherCatalog = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-2025',
      campaignName: 'Devon 2025',
      campaignYear: 2025,
      createdAt: '2025-01-02T15:00:00Z',
      catalogId: 'CATALOG#other-2026',
      catalog: { __typename: 'Catalog', catalogName: 'Other 2026' },
    });
    renderPage([
      profilesQuery([devon]),
      joinInfoQuery,
      joinContextQuery({ catalogId: 'CATALOG#popcorn-2026' }, 'PROFILE#devon', JOIN_CODE),
      campaignsQuery('PROFILE#devon', [devonCampaign, olderOtherCatalog]),
      {
        request: { query: GET_UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: SECOND_CODE } },
        result: {
          data: {
            unitCampaignJoinInfo: joinPreviewFixture({
              campaignName: 'Different Catalog Event',
              catalogName: 'Different Catalog',
            }),
          },
        },
      },
      joinContextQuery({ catalogId: 'CATALOG#third-2026' }, 'PROFILE#devon', SECOND_CODE),
      campaignsQuery('PROFILE#devon', [devonCampaign, olderOtherCatalog]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await chooseOption('join-campaign', 'Devon 2026 (2026) · Popcorn 2026', user);
    expect(screen.getByTestId('submit-join')).toBeEnabled();

    await user.clear(screen.getByTestId('join-code-input'));
    await typeInto('join-code-input', SECOND_CODE, user);
    await user.click(await screen.findByTestId('lookup-join-code'));

    expect(await screen.findByText('Different Catalog Event')).toBeInTheDocument();
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    expect(screen.getByTestId('submit-join')).toBeDisabled();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon')).toHaveClass('Mui-disabled');
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-2025')).toHaveClass('Mui-disabled');
    await user.keyboard('{Escape}');
  });

  it('surfaces GraphQL errors returned alongside data and does not offer retry for FORBIDDEN', async () => {
    renderPage([
      profilesQuery([devon]),
      joinInfoQuery,
      {
        request: { query: LIST_JOIN_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#devon', limit: 100 } },
        result: {
          data: {
            listCampaignsByProfile: {
              __typename: 'CampaignConnection',
              campaigns: [devonCampaign],
              nextToken: null,
            },
          },
          errors: [new GraphQLError('Forbidden', { extensions: { code: 'FORBIDDEN' } })],
        },
      },
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByText('Could not load all campaigns for this Scout.')).toBeInTheDocument();
    expect(screen.queryByTestId('retry-load-campaigns')).not.toBeInTheDocument();
    expect(screen.getByTestId('submit-join')).toBeDisabled();
  });

  it('blocks submit and offers retry when join context fails for a profile with existing campaigns', async () => {
    renderPage([
      profilesQuery([devon]),
      joinInfoQuery,
      {
        request: { query: GET_UNIT_CAMPAIGN_JOIN_CONTEXT, variables: { joinCode: JOIN_CODE, profileId: 'PROFILE#devon' } },
        error: new GraphQLError('Context unavailable', { extensions: { code: 'UNAVAILABLE' } }),
      },
      joinContextQuery({ catalogId: 'CATALOG#popcorn-2026' }, 'PROFILE#devon'),
      campaignsQuery('PROFILE#devon', [devonCampaign]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByTestId('retry-join-context')).toBeInTheDocument();
    expect(screen.getByTestId('submit-join')).toBeDisabled();

    await user.click(screen.getByTestId('retry-join-context'));
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    expect(screen.queryByTestId('retry-join-context')).not.toBeInTheDocument();
  });

  it('preserves previously loaded page 1 campaigns when a retry fails on page 1', async () => {
    renderPage([
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign], 'page-2'),
      {
        request: {
          query: LIST_JOIN_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: 'PROFILE#devon', limit: 100, nextToken: 'page-2' },
        },
        error: new Error('Page 2 failed'),
      },
      {
        request: {
          query: LIST_JOIN_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: 'PROFILE#devon', limit: 100 },
        },
        error: new Error('Page 1 failed on retry'),
      },
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(await screen.findByTestId('retry-load-campaigns')).toBeInTheDocument();
    await waitForCampaignPickerReady();

    await user.click(screen.getByTestId('retry-load-campaigns'));
    expect(await screen.findByTestId('retry-load-campaigns')).toBeInTheDocument();
    await waitForCampaignPickerReady();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon')).toBeInTheDocument();
  });

  it('surfaces a non-retryable error on repeated pagination cursor and deduplicates overlapping campaigns', async () => {
    const duplicate = scoutCampaignFixture({ unitCampaignId: 'UNITCAMP#other' });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign], 'stuck'),
      campaignsQuery('PROFILE#devon', [duplicate], 'stuck', 'stuck'),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);

    expect(
      await screen.findByText('Campaign pagination repeated a page; not all campaigns could be loaded for this Scout.'),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('retry-load-campaigns')).not.toBeInTheDocument();
    await waitForCampaignPickerReady();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    expect(screen.getAllByTestId('join-campaign-option-CAMPAIGN#devon')).toHaveLength(1);
  });

  it('does not auto-select the already-joined latest campaign (matching older campaign is selected instead)', async () => {
    const alreadyJoinedLatest = scoutCampaignFixture({
      unitCampaignId: 'UNITCAMP#existing',
      catalog: { __typename: 'Catalog', catalogName: 'Catalog A' },
    });
    const olderB = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-b',
      campaignName: 'Devon 2026',
      campaignYear: 2026,
      catalogId: 'CATALOG#popcorn-2026',
      catalog: { __typename: 'Catalog', catalogName: 'Popcorn 2026' },
    });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [alreadyJoinedLatest, olderB]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();

    expect(screen.getByTestId('submit-join')).toBeEnabled();
    const select = screen.getByTestId('join-campaign');
    await user.click(select.querySelector('.MuiSelect-select') as HTMLElement);
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon')).toHaveTextContent(
      'Devon 2026 (2026) · Catalog A · already joined',
    );
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-b')).toHaveTextContent(
      'Devon 2026 (2026) · Popcorn 2026',
    );
    expect(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-b')).not.toHaveTextContent('999e8400');
    await user.click(screen.getByTestId('join-campaign-option-CAMPAIGN#devon-b'));
    expect(screen.getByTestId('submit-join')).toBeEnabled();
  });

  it('clears the previous join error when the Scout chooses a different campaign', async () => {
    const otherCampaign = scoutCampaignFixture({
      campaignId: 'CAMPAIGN#devon-2025',
      campaignName: 'Devon 2025',
      campaignYear: 2025,
      catalogId: 'CATALOG#popcorn-2026',
      catalog: { __typename: 'Catalog', catalogName: 'Popcorn 2026' },
    });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign, otherCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new GraphQLError('Catalog mismatch.', { extensions: { code: 'INVALID_INPUT' } }),
      },
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByText('Catalog mismatch.')).toBeInTheDocument();

    await chooseOption('join-campaign', 'Devon 2025 (2025) · Popcorn 2026', user);
    expect(screen.queryByText('Catalog mismatch.')).not.toBeInTheDocument();
  });

  it('enrols one Scout campaign and makes no claim about any other Scout', async () => {
    const joined = membershipFixture({ status: 'ACTIVE' });
    const mocks = [
      profilesQuery([devon, emery]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: joined } },
      },
      profilesQuery([devon, emery]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    const picker = await screen.findByTestId('join-profile');
    await user.click(picker.querySelector('.MuiSelect-select') as HTMLElement);
    expect(await screen.findByTestId('join-profile-option-PROFILE#emery')).toBeEnabled();
    await user.click(await screen.findByRole('option', { name: 'Devon Scout · Devon 2026' }));
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
    expect(screen.queryByTestId('roster-row-PROFILE#emery')).not.toBeInTheDocument();
    expect(screen.queryByText(/Emery/)).not.toBeInTheDocument();
  });

  it('a code that is unknown, expired, or points at a closed campaign says the same thing', async () => {
    const mocks = [
      profilesQuery([devon]),
      {
        request: { query: GET_UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'GONE1234CODE5678' } },
        error: new GraphQLError('That code does not match an open campaign.', { extensions: { code: 'NOT_FOUND' } }),
      },
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await typeInto('join-code-input', 'GONE1234CODE5678', user);
    await user.click(await screen.findByTestId('lookup-join-code'));

    expect(await screen.findByText('That code does not match an open campaign.')).toBeInTheDocument();
    expect(screen.queryByTestId('join-preview')).not.toBeInTheDocument();
  });

  it('asks for a code before anything is sent', async () => {
    renderPage([profilesQuery([devon])]);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('lookup-join-code'));

    expect(await screen.findByText('Enter the join code your Unit admin gave you.')).toBeInTheDocument();
    expect(screen.queryByTestId('join-preview')).not.toBeInTheDocument();
  });

  it('lists a profile with no campaign of its own as selectable so it can create and join', async () => {
    const noCampaign = scoutProfileFixture({
      profileId: 'PROFILE#no-campaign',
      sellerName: 'No Campaign Scout',
      latestCampaign: null,
    });
    renderPage([profilesQuery([devon, noCampaign]), joinInfoQuery]);
    const user = userEvent.setup();

    await enterCode(user);
    const picker = await screen.findByTestId('join-profile');
    await user.click(picker.querySelector('.MuiSelect-select') as HTMLElement);

    const listed = await screen.findByTestId('join-profile-option-PROFILE#no-campaign');
    expect(listed).toHaveTextContent('No Campaign Scout · no campaign yet');
    expect(listed).not.toHaveClass('Mui-disabled');
    expect(await screen.findByTestId('join-profile-option-PROFILE#devon')).toBeEnabled();
  });

  it('a join the server refuses says why, and no membership is claimed', async () => {
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new GraphQLError('That campaign is closed to new joins.', { extensions: { code: 'CONFLICT' } }),
      },
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByText('That campaign is closed to new joins.')).toBeInTheDocument();
    expect(screen.queryByTestId('join-success')).not.toBeInTheDocument();
  });

  it('a membership that lands in any other state is named as that state', async () => {
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ status: 'REMOVED' }) } },
      },
      profilesQuery([devon]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent('Your membership in Fall Popcorn is removed.');
    expect(screen.queryByTestId('join-success-signups')).not.toBeInTheDocument();
    expect(screen.queryByTestId('join-success-report')).not.toBeInTheDocument();
  });

  it('says so when the account has no Scout profile to enrol', async () => {
    renderPage([profilesQuery([]), joinInfoQuery]);
    const user = userEvent.setup();

    await enterCode(user);
    const picker = await screen.findByTestId('join-profile');
    await user.click(picker.querySelector('.MuiSelect-select') as HTMLElement);

    expect(await screen.findByTestId('join-profile-empty')).toBeInTheDocument();
  });

  it('a join that answers without a status is still reported as a membership', async () => {
    const joined = membershipFixture({ status: undefined });
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: joined } },
      },
      profilesQuery([devon]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent('Joined Fall Popcorn.');
  });

  it('a lookup that fails without a reason still says what the caller can do', async () => {
    renderPage([
      profilesQuery([devon]),
      { request: { query: GET_UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: JOIN_CODE } }, error: new Error('') },
    ]);
    const user = userEvent.setup();

    await enterCode(user);

    expect(await screen.findByText('That code does not match an open campaign.')).toBeInTheDocument();
  });

  it('offers a profile shared with WRITE, and joins through it', async () => {
    const shared = sharedProfileFixture();
    const readOnly = sharedProfileFixture({
      profileId: 'PROFILE#shared-read',
      permissions: ['READ'],
      latestCampaign: { ...sharedProfileFixture().latestCampaign, campaignId: 'CAMPAIGN#shared-read' },
    });
    const mocks = [
      profilesQuery([devon]),
      sharesQuery([shared, readOnly]),
      joinInfoQuery,
      campaignsQuery('PROFILE#shared-write', [sharedWriteCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#shared-write', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture() } },
      },
      profilesQuery([devon]),
      sharesQuery([shared, readOnly]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    const picker = await screen.findByTestId('join-profile');
    await user.click(picker.querySelector('.MuiSelect-select') as HTMLElement);

    expect(await screen.findByTestId('join-profile-option-PROFILE#shared-write')).toBeInTheDocument();
    expect(screen.queryByTestId('join-profile-option-PROFILE#shared-read')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('join-profile-option-PROFILE#shared-write'));
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('mints a fresh idempotency key when enrolling a sibling with the same code after a successful join', async () => {
    const mocks = [
      profilesQuery([devon, emery]),
      sharesQuery([]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ status: 'ACTIVE' }) } },
      },
      profilesQuery([devon, emery]),
      sharesQuery([]),
      campaignsQuery('PROFILE#emery', [emeryCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#emery', idempotency: { idempotencyKey: 'test-idem-2' } },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ status: 'ACTIVE' }) } },
      },
      profilesQuery([devon, emery]),
      sharesQuery([]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();

    await user.click(await screen.findByTestId('lookup-join-code'));
    await chooseOption('join-profile', 'Emery Scout · Emery 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent(
      'Joined Fall Popcorn. Your Unit admin can now add you to events.',
    );
  });

  it('reuses the idempotency key when retrying a failed join with the same code and campaign', async () => {
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new Error('Network error'),
      },
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ status: 'ACTIVE' }) } },
      },
      profilesQuery([devon]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByText('Network error')).toBeInTheDocument();

    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('mints a fresh idempotency key when switching campaigns after a failed join', async () => {
    const mocks = [
      profilesQuery([devon, emery]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new Error('Network error'),
      },
      campaignsQuery('PROFILE#emery', [emeryCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#emery', idempotency: { idempotencyKey: 'test-idem-2' } },
          },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ status: 'ACTIVE' }) } },
      },
      profilesQuery([devon, emery]),
    ];
    renderPage(mocks);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByText('Network error')).toBeInTheDocument();

    await chooseOption('join-profile', 'Emery Scout · Emery 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });
});

describe('UnitCampaignJoinPage create-and-join (WORK-572)', () => {
  const noCampaign = scoutProfileFixture({
    profileId: 'PROFILE#no-campaign',
    sellerName: 'No Campaign Scout',
    latestCampaign: null,
  });
  const createVariables = {
    input: {
      profileId: 'PROFILE#no-campaign',
      campaignName: 'Fall Popcorn',
      campaignYear: 2026,
      catalogId: 'CATALOG#popcorn-2026',
      unitType: 'Pack',
      unitNumber: 3149,
      city: 'Springfield',
      state: 'IL',
      idempotencyKey: 'test-idem-1',
      unitCampaignJoinCode: JOIN_CODE,
      unitCampaignJoinId: 'UNIT_CAMPAIGN#uc-join-1',
    },
  };
  const createdCampaign = {
    __typename: 'Campaign',
    campaignId: 'CAMPAIGN#created-no-campaign',
    profileId: 'PROFILE#no-campaign',
    campaignName: 'Fall Popcorn',
    campaignYear: 2026,
    startDate: null,
    endDate: null,
    catalogId: 'CATALOG#popcorn-2026',
    unitType: 'Pack',
    unitNumber: 3149,
    city: 'Springfield',
    state: 'IL',
    sharedCampaignCode: null,
    isActive: true,
    createdAt: '2026-01-07T15:00:00Z',
    updatedAt: '2026-01-07T15:00:00Z',
    totalOrders: 0,
    totalRevenue: 0,
  };
  const joinVariables = {
    input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#created-no-campaign', idempotency: { idempotencyKey: 'test-idem-2' } },
  };

  it('creates a campaign from the shared creation form and joins it in one pass', async () => {
    renderPage([
      profilesQuery([noCampaign, devon]),
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, result: { data: { createCampaign: createdCampaign } } },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#created-no-campaign', profileId: 'PROFILE#no-campaign' }) } },
      },
      profilesQuery([noCampaign, devon]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);

    expect(await screen.findByTestId('join-create-campaign')).toBeInTheDocument();
    expect(screen.getByTestId('join-create-campaign-name')).toHaveValue('Fall Popcorn');
    expect(screen.getByTestId('join-create-catalog')).toHaveTextContent('Popcorn 2026');
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent(
      'Joined Fall Popcorn. Your Unit admin can now add you to events.',
    );
    expect(screen.queryByTestId('join-create-campaign')).not.toBeInTheDocument();
  });

  it('resolves the exact catalog and Unit defaults in one submit even with same-name catalogs and a custom Unit name', async () => {
    const customPreview = { ...joinPreviewFixture(), unitDisplayName: 'Pack 3149 Fall Popcorn Season' };
    const customJoinInfo = { request: { query: GET_UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: JOIN_CODE } }, result: { data: { unitCampaignJoinInfo: customPreview } } };
    renderPage([
      profilesQuery([noCampaign]),
      customJoinInfo,
      { ...joinContextQuery({ catalogId: 'CATALOG#popcorn-b', city: 'Peoria', state: 'IL' }), delay: 1000 },
      {
        request: { query: CREATE_CAMPAIGN, variables: { input: { ...createVariables.input, catalogId: 'CATALOG#popcorn-b', city: 'Peoria' } } },
        result: { data: { createCampaign: { ...createdCampaign, catalogId: 'CATALOG#popcorn-b', city: 'Peoria' } } },
      },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#created-no-campaign', profileId: 'PROFILE#no-campaign' }) } },
      },
      profilesQuery([noCampaign]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);

    expect(screen.getByTestId('submit-join')).toBeDisabled();
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('keeps an existing campaign untouched when a join fails on catalog mismatch', async () => {
    renderPage([
      profilesQuery([devon]),
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        error: new GraphQLError("The Scout Campaign's catalog must match the Unit Campaign's catalog before joining.", { extensions: { code: 'INVALID_INPUT' } }),
      },
      profilesQuery([devon]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(screen.getByTestId('submit-join'));

    expect(await screen.findByText(/catalog must match the Unit Campaign's catalog/)).toBeInTheDocument();
    expect(screen.queryByTestId('join-create-campaign')).not.toBeInTheDocument();
    expect(screen.getByTestId('submit-join')).toHaveTextContent('Join campaign');
  });

  it('refetches profiles after the join fails post-create so a retry joins the new campaign without recreating it', async () => {
    const profileWithCreated = {
      ...noCampaign,
      latestCampaign: {
        __typename: 'Campaign',
        campaignId: 'CAMPAIGN#created-no-campaign',
        campaignName: 'Fall Popcorn',
        campaignYear: 2026,
        isActive: true,
      },
    };
    renderPage([
      profilesQuery([noCampaign]),
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, result: { data: { createCampaign: createdCampaign } } },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        error: new GraphQLError('Join temporarily unavailable.', { extensions: { code: 'UNAVAILABLE' } }),
      },
      profilesQuery([profileWithCreated]),
      campaignsQuery('PROFILE#no-campaign', [
        scoutCampaignFixture({
          campaignId: 'CAMPAIGN#created-no-campaign',
          campaignName: 'Fall Popcorn',
          campaignYear: 2026,
          createdAt: '2026-06-01T15:00:00Z',
        }),
      ]),
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#created-no-campaign', profileId: 'PROFILE#no-campaign' }) } },
      },
      profilesQuery([profileWithCreated]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));

    expect(await screen.findByText('Join temporarily unavailable.')).toBeInTheDocument();
    expect(await screen.findByText('No Campaign Scout · Fall Popcorn')).toBeInTheDocument();
    expect(screen.queryByTestId('join-create-campaign')).not.toBeInTheDocument();
    expect(screen.getByTestId('submit-join')).toHaveTextContent('Join campaign');
    await waitForCampaignPickerReady();

    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('replays a create with the same idempotency key after a lost response instead of minting a new one', async () => {
    renderPage([
      profilesQuery([noCampaign]),
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, error: new Error('Network request failed after commit') },
      profilesQuery([noCampaign]),
      {
        // The resolver replays the deterministic keyed create and returns the original campaign.
        request: { query: CREATE_CAMPAIGN, variables: createVariables },
        result: { data: { createCampaign: createdCampaign } },
      },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#created-no-campaign', profileId: 'PROFILE#no-campaign' }) } },
      },
      profilesQuery([noCampaign]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByText('Network request failed after commit')).toBeInTheDocument();

    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('clears a failed attempt on profile change and mints a fresh idempotency key for another campaign', async () => {
    const firstJoinVariables = joinVariables;
    const secondJoinVariables = {
      input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-3' } },
    };
    const profileWithCreated = {
      ...noCampaign,
      latestCampaign: {
        __typename: 'Campaign',
        campaignId: 'CAMPAIGN#created-no-campaign',
        campaignName: 'Fall Popcorn',
        campaignYear: 2026,
        isActive: true,
      },
    };
    renderPage([
      profilesQuery([noCampaign, devon]),
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, result: { data: { createCampaign: createdCampaign } } },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: firstJoinVariables },
        error: new GraphQLError('Join temporarily unavailable.', { extensions: { code: 'UNAVAILABLE' } }),
      },
      profilesQuery([profileWithCreated, devon]),
      joinContextQuery({}, 'PROFILE#no-campaign'),
      campaignsQuery('PROFILE#no-campaign', [
        scoutCampaignFixture({
          campaignId: 'CAMPAIGN#created-no-campaign',
          campaignName: 'Fall Popcorn',
          campaignYear: 2026,
          createdAt: '2026-06-01T15:00:00Z',
        }),
      ]),
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: secondJoinVariables },
        result: { data: { joinUnitCampaign: membershipFixture({ status: 'ACTIVE' }) } },
      },
      profilesQuery([profileWithCreated, devon]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByText('Join temporarily unavailable.')).toBeInTheDocument();

    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    expect(screen.queryByText('Join temporarily unavailable.')).not.toBeInTheDocument();
    expect(screen.getByTestId('submit-join')).toHaveTextContent('Join campaign');
    await waitForCampaignPickerReady();

    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('does not mutate or refetch on local validation failure, and replays profile A’s key after trying B', async () => {
    const retryAVariables = joinVariables;
    const secondJoinVariables = {
      input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#devon', idempotency: { idempotencyKey: 'test-idem-3' } },
    };
    const profileWithCreated = {
      ...noCampaign,
      latestCampaign: {
        __typename: 'Campaign',
        campaignId: 'CAMPAIGN#created-no-campaign',
        campaignName: 'Fall Popcorn',
        campaignYear: 2026,
        isActive: true,
      },
    };
    renderPage([
      profilesQuery([noCampaign, devon]),
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, result: { data: { createCampaign: createdCampaign } } },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        error: new GraphQLError('Join temporarily unavailable.', { extensions: { code: 'UNAVAILABLE' } }),
      },
      profilesQuery([noCampaign, devon]),
      campaignsQuery('PROFILE#devon', [devonCampaign]),
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: secondJoinVariables },
        error: new GraphQLError('Second join also unavailable.', { extensions: { code: 'UNAVAILABLE' } }),
      },
      profilesQuery([profileWithCreated, devon]),
      joinContextQuery({}, 'PROFILE#no-campaign'),
      campaignsQuery('PROFILE#no-campaign', [
        scoutCampaignFixture({
          campaignId: 'CAMPAIGN#created-no-campaign',
          campaignName: 'Fall Popcorn',
          campaignYear: 2026,
          createdAt: '2026-06-01T15:00:00Z',
        }),
      ]),
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: retryAVariables },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#created-no-campaign' }) } },
      },
      profilesQuery([profileWithCreated, devon]),
      sharesQuery([]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByText('Join temporarily unavailable.')).toBeInTheDocument();

    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByText('Second join also unavailable.')).toBeInTheDocument();

    await chooseOption('join-profile', 'No Campaign Scout · Fall Popcorn', user);
    await waitForCampaignPickerReady();
    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('mints a fresh create key when the draft is edited after a lost create response', async () => {
    renderPage([
      profilesQuery([noCampaign]),
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, error: new Error('Network request failed after commit') },
      profilesQuery([noCampaign]),
      {
        request: { query: CREATE_CAMPAIGN, variables: { input: { ...createVariables.input, campaignName: 'Winter Popcorn', idempotencyKey: 'test-idem-2' } } },
        result: { data: { createCampaign: { ...createdCampaign, campaignName: 'Winter Popcorn' } } },
      },
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: { input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#created-no-campaign', idempotency: { idempotencyKey: 'test-idem-3' } } },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#created-no-campaign' }) } },
      },
      profilesQuery([noCampaign]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByText('Network request failed after commit')).toBeInTheDocument();

    const nameInput = screen.getByTestId('join-create-campaign-name');
    await user.clear(nameInput);
    await user.type(nameInput, 'Winter Popcorn');
    await user.click(screen.getByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('surfaces a retryable error when the join context fails to load instead of a permanent spinner', async () => {
    renderPage([
      profilesQuery([noCampaign]),
      joinInfoQuery,
      { request: { query: GET_UNIT_CAMPAIGN_JOIN_CONTEXT, variables: { joinCode: JOIN_CODE, profileId: 'PROFILE#no-campaign' } }, error: new Error('Context unavailable') },
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, result: { data: { createCampaign: createdCampaign } } },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#created-no-campaign' }) } },
      },
      profilesQuery([noCampaign]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);

    expect(await screen.findByTestId('join-context-error')).toBeInTheDocument();
    expect(screen.getByTestId('submit-join')).toBeDisabled();
    expect(screen.queryByText('Loading catalogs...')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('retry-join-context'));
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    expect(screen.queryByTestId('join-context-error')).not.toBeInTheDocument();
  });

  it('resets the catalog and unit draft when switching between two no-campaign profiles', async () => {
    const secondScout = scoutProfileFixture({
      profileId: 'PROFILE#second-no-campaign',
      sellerName: 'Second Scout',
      latestCampaign: null,
    });
    renderPage([
      profilesQuery([noCampaign, secondScout]),
      joinInfoQuery,
      joinContextQuery(),
      {
        request: { query: GET_UNIT_CAMPAIGN_JOIN_CONTEXT, variables: { joinCode: JOIN_CODE, profileId: 'PROFILE#second-no-campaign' } },
        result: {
          data: {
            unitCampaignJoinContext: {
              __typename: 'UnitCampaignJoinContext',
              unitCampaignId: 'UNIT_CAMPAIGN#uc-join-1',
              catalogId: 'CATALOG#second',
              unitType: 'Troop',
              unitNumber: 77,
              city: 'Denver',
              state: 'CO',
            },
          },
        },
      },
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    expect(screen.getByTestId('join-create-catalog')).toHaveTextContent('Popcorn 2026');

    await chooseOption('join-profile', 'Second Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('join-create-catalog')).toHaveTextContent('Popcorn 2026'));
    // The second context replaces the first rather than keeping stale unit values.
    expect(screen.getByLabelText('Unit Number')).toHaveValue(77);
  });

  it('re-applies defaults and keeps profile A create idempotency key across an A -> B -> A round-trip', async () => {
    const secondScout = scoutProfileFixture({
      profileId: 'PROFILE#second-no-campaign',
      sellerName: 'Second Scout',
      latestCampaign: null,
    });
    const secondCreateVariables = {
      input: {
        profileId: 'PROFILE#second-no-campaign',
        campaignName: 'Fall Popcorn',
        campaignYear: 2026,
        catalogId: 'CATALOG#popcorn-2026',
        unitType: 'Troop',
        unitNumber: 77,
        city: 'Denver',
        state: 'CO',
        idempotencyKey: 'test-idem-2',
        unitCampaignJoinCode: JOIN_CODE,
        unitCampaignJoinId: 'UNIT_CAMPAIGN#uc-join-1',
      },
    };
    renderPage([
      profilesQuery([noCampaign, secondScout]),
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, error: new Error('Lost create response for A') },
      profilesQuery([noCampaign, secondScout]),
      {
        request: { query: GET_UNIT_CAMPAIGN_JOIN_CONTEXT, variables: { joinCode: JOIN_CODE, profileId: 'PROFILE#second-no-campaign' } },
        result: {
          data: {
            unitCampaignJoinContext: {
              __typename: 'UnitCampaignJoinContext',
              unitCampaignId: 'UNIT_CAMPAIGN#uc-join-1',
              catalogId: 'CATALOG#popcorn-2026',
              unitType: 'Troop',
              unitNumber: 77,
              city: 'Denver',
              state: 'CO',
            },
          },
        },
      },
      { request: { query: CREATE_CAMPAIGN, variables: secondCreateVariables }, error: new Error('Lost create response for B') },
      profilesQuery([noCampaign, secondScout]),
      joinContextQuery(),
      {
        // Returning to A must re-apply A's defaults and reuse test-idem-1.
        request: { query: CREATE_CAMPAIGN, variables: createVariables },
        result: { data: { createCampaign: createdCampaign } },
      },
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: { input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#created-no-campaign', idempotency: { idempotencyKey: 'test-idem-3' } } },
        },
        result: { data: { joinUnitCampaign: membershipFixture({ campaignId: 'CAMPAIGN#created-no-campaign', profileId: 'PROFILE#no-campaign' }) } },
      },
      profilesQuery([noCampaign, secondScout]),
    ]);
    const user = userEvent.setup();
    const onJoinsChanged = vi.fn();
    window.addEventListener(SCOUT_CAMPAIGN_JOINS_CHANGED_EVENT, onJoinsChanged);
    try {
      await enterCode(user);
      await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
      await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
      await user.click(screen.getByTestId('submit-join'));
      expect(await screen.findByText('Lost create response for A')).toBeInTheDocument();

      await chooseOption('join-profile', 'Second Scout · no campaign yet', user);
      await waitFor(() => expect(screen.getByLabelText('Unit Number')).toHaveValue(77));
      await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
      await user.click(screen.getByTestId('submit-join'));
      expect(await screen.findByText('Lost create response for B')).toBeInTheDocument();

      await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
      await waitFor(() => expect(screen.getByLabelText('Unit Number')).toHaveValue(3149));
      expect(screen.getByTestId('join-create-catalog')).toHaveTextContent('Popcorn 2026');
      await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
      await user.click(screen.getByTestId('submit-join'));

      expect(await screen.findByTestId('join-success')).toBeInTheDocument();
      expect(onJoinsChanged).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(SCOUT_CAMPAIGN_JOINS_CHANGED_EVENT, onJoinsChanged);
    }
  });

  it('FUNC-9: drains listMyProfiles beyond page 1 so a Scout on page 2 can be chosen to join', async () => {
    const joined = membershipFixture({ campaignId: 'CAMPAIGN#emery', profileId: 'PROFILE#emery', status: 'ACTIVE' });
    renderPage([
      {
        request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [devon], nextToken: 'prof-tok-2' } } },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [emery], nextToken: null } } },
      },
      joinInfoQuery,
      campaignsQuery('PROFILE#emery', [emeryCampaign]),
      {
        request: {
          query: JOIN_UNIT_CAMPAIGN,
          variables: {
            input: { joinCode: JOIN_CODE, campaignId: 'CAMPAIGN#emery', idempotency: { idempotencyKey: 'test-idem-1' } },
          },
        },
        result: { data: { joinUnitCampaign: joined } },
      },
      profilesQuery([devon, emery]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'Emery Scout · Emery 2026', user);
    await waitForCampaignPickerReady();
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('FUNC-9: warns when listMyProfiles page 2 fails while keeping page 1 profiles selectable', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [devon], nextToken: 'prof-tok-2' } } },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
        error: new Error('profiles page 2 failed'),
      },
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);

    expect(
      await screen.findByText('Could not load all of your Scout profiles, so some Scouts may not appear here.'),
    ).toBeInTheDocument();
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    expect(screen.getByTestId('submit-join')).toBeEnabled();
  });

  it('FUNC-9: warns on an empty-string listMyProfiles cursor while keeping page 1 profiles selectable', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [devon], nextToken: '' } } },
      },
      joinInfoQuery,
      campaignsQuery('PROFILE#devon', [devonCampaign]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);

    expect(
      await screen.findByText('Could not load all of your Scout profiles, so some Scouts may not appear here.'),
    ).toBeInTheDocument();
    await chooseOption('join-profile', 'Devon Scout · Devon 2026', user);
    await waitForCampaignPickerReady();
    expect(screen.getByTestId('submit-join')).toBeEnabled();
  });

  it('FUNC-9 (OCR): hides the profile picker behind a loading state while initial listMyProfiles page 2 is still loading', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [], nextToken: 'prof-tok-2' } } },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [devon], nextToken: null } } },
        delay: Infinity,
      },
      joinInfoQuery,
    ]);
    const user = userEvent.setup();

    await enterCode(user);

    expect(await screen.findByTestId('join-preview')).toBeInTheDocument();
    expect(screen.queryByTestId('join-profile')).not.toBeInTheDocument();
    expect(screen.queryByText(/No Scout profiles/i)).not.toBeInTheDocument();
  });

  it('FUNC-9 (OCR): re-drains listMyProfiles page 2 after onProfileUsed even when page 1 is unchanged', async () => {
    let page2Calls = 0;
    const page2ProfileWithCreated = {
      ...noCampaign,
      latestCampaign: {
        __typename: 'Campaign',
        campaignId: 'CAMPAIGN#created-no-campaign',
        campaignName: 'Fall Popcorn',
        campaignYear: 2026,
        isActive: true,
      },
    };
    const page1Mock = {
      request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
      maxUsageCount: 5,
      result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [devon], nextToken: 'prof-tok-2' } } },
    };
    const page2Mock = {
      request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
      maxUsageCount: 5,
      result: () => {
        page2Calls += 1;
        return {
          data: {
            listMyProfiles: {
              __typename: 'ProfileConnection',
              profiles: [page2Calls === 1 ? noCampaign : page2ProfileWithCreated],
              nextToken: null,
            },
          },
        };
      },
    };
    renderPage([
      page1Mock,
      page2Mock,
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, result: { data: { createCampaign: createdCampaign } } },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        error: new GraphQLError('Join temporarily unavailable.', { extensions: { code: 'UNAVAILABLE' } }),
      },
      campaignsQuery('PROFILE#no-campaign', [
        scoutCampaignFixture({
          campaignId: 'CAMPAIGN#created-no-campaign',
          campaignName: 'Fall Popcorn',
          campaignYear: 2026,
          createdAt: '2026-06-01T15:00:00Z',
        }),
      ]),
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));

    expect(await screen.findByText('Join temporarily unavailable.')).toBeInTheDocument();
    await waitFor(() => expect(page2Calls).toBe(2));
    expect(await screen.findByText('No Campaign Scout · Fall Popcorn')).toBeInTheDocument();
    expect(screen.queryByTestId('join-create-campaign')).not.toBeInTheDocument();
    expect(screen.getByTestId('submit-join')).toHaveTextContent('Join campaign');
  });

  it('FUNC-9 (OCR r2): shows loading state during initial first-page LIST_MY_PROFILES load and error alert on failure', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [devon], nextToken: null } } },
        delay: Infinity,
      },
      joinInfoQuery,
    ]);
    const user = userEvent.setup();

    await enterCode(user);

    expect(await screen.findByTestId('join-preview')).toBeInTheDocument();
    expect(screen.queryByTestId('join-profile')).not.toBeInTheDocument();
    expect(screen.queryByTestId('join-profile-empty')).not.toBeInTheDocument();
  });

  it('FUNC-9 (OCR r2): shows an error alert instead of empty picker when first-page LIST_MY_PROFILES fails', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
        error: new Error('profiles service down'),
      },
      joinInfoQuery,
    ]);
    const user = userEvent.setup();

    await enterCode(user);

    expect(
      await screen.findByText('Your Scout profiles could not be read, so some Scouts may not appear here.'),
    ).toBeInTheDocument();
    expect(screen.queryByTestId('join-profile-empty')).not.toBeInTheDocument();
  });

  it('FUNC-9 (OCR r2): keeps JoinProfileCard mounted across onProfileUsed re-drain after initial page-2 failure', async () => {
    renderPage([
      {
        request: { query: LIST_MY_PROFILES, variables: PROFILES_PAGE },
        maxUsageCount: 5,
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [noCampaign], nextToken: 'prof-tok-2' } } },
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
        error: new Error('initial page 2 failure'),
      },
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'prof-tok-2' } },
        result: { data: { listMyProfiles: { __typename: 'ProfileConnection', profiles: [], nextToken: null } } },
        delay: Infinity,
      },
      joinInfoQuery,
      joinContextQuery(),
      { request: { query: CREATE_CAMPAIGN, variables: createVariables }, result: { data: { createCampaign: createdCampaign } } },
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: joinVariables },
        error: new GraphQLError('Join temporarily unavailable.', { extensions: { code: 'UNAVAILABLE' } }),
      },
    ]);
    const user = userEvent.setup();

    await enterCode(user);
    expect(
      await screen.findByText('Could not load all of your Scout profiles, so some Scouts may not appear here.'),
    ).toBeInTheDocument();
    await chooseOption('join-profile', 'No Campaign Scout · no campaign yet', user);
    await waitFor(() => expect(screen.getByTestId('submit-join')).toBeEnabled());
    await user.click(screen.getByTestId('submit-join'));

    // While the post-failure page-2 re-drain is still pending, JoinProfileCard must stay mounted
    // (preserving the error banner and local state) instead of being replaced by LoadingState.
    expect(await screen.findByText('Join temporarily unavailable.')).toBeInTheDocument();
    expect(await screen.findByTestId('connection-rest-loading')).toBeInTheDocument();
    expect(screen.getByTestId('join-profile')).toBeInTheDocument();
  });
});
