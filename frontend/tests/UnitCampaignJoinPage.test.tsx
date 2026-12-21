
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
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
} from '../src/lib/graphql';
import { joinPreviewFixture, membershipFixture, scoutProfileFixture } from './helpers/unitFixtures';
import { chooseOption, typeInto } from './helpers/unitUi';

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

function joinContextQuery(overrides: Record<string, unknown> = {}) {
  return {
    request: { query: GET_UNIT_CAMPAIGN_JOIN_CONTEXT, variables: { joinCode: JOIN_CODE, profileId: 'PROFILE#no-campaign' } },
    result: {
      data: {
        unitCampaignJoinContext: {
          __typename: 'UnitCampaignJoinContext',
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

function renderPage(mocks: unknown[]) {
  const withShares = [...mocks, sharesQuery([])] as never[];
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
    expect(preview.textContent).not.toContain('PROFILE#');
    expect(preview.textContent).not.toContain('ACCOUNT#');
  });

  it('Devon joins Avery’s Unit Campaign with his own Scout profile', async () => {
    const joined = membershipFixture({ status: 'ACTIVE' });
    const mocks = [
      profilesQuery([devon, emery]),
      joinInfoQuery,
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
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent(
      'Joined Fall Popcorn. Your Unit admin can now add you to events.',
    );
    expect(screen.queryByTestId('join-success-signups')).not.toBeInTheDocument();
    expect(screen.queryByTestId('join-success-report')).not.toBeInTheDocument();
  });

  it('enrols one Scout campaign and makes no claim about any other Scout', async () => {
    const joined = membershipFixture({ status: 'ACTIVE' });
    const mocks = [
      profilesQuery([devon, emery]),
      joinInfoQuery,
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
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByText('That campaign is closed to new joins.')).toBeInTheDocument();
    expect(screen.queryByTestId('join-success')).not.toBeInTheDocument();
  });

  it('a membership that lands in any other state is named as that state', async () => {
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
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
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent('Your membership in Fall Popcorn is REMOVED.');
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
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('mints a fresh idempotency key when enrolling a sibling with the same code after a successful join', async () => {
    const mocks = [
      profilesQuery([devon, emery]),
      sharesQuery([]),
      joinInfoQuery,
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
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();

    await user.click(await screen.findByTestId('lookup-join-code'));
    await chooseOption('join-profile', 'Emery Scout · Emery 2026', user);
    await user.click(await screen.findByTestId('submit-join'));

    expect(await screen.findByTestId('join-success')).toHaveTextContent(
      'Joined Fall Popcorn. Your Unit admin can now add you to events.',
    );
  });

  it('reuses the idempotency key when retrying a failed join with the same code and campaign', async () => {
    const mocks = [
      profilesQuery([devon]),
      joinInfoQuery,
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
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByText('Network error')).toBeInTheDocument();

    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByTestId('join-success')).toBeInTheDocument();
  });

  it('mints a fresh idempotency key when switching campaigns after a failed join', async () => {
    const mocks = [
      profilesQuery([devon, emery]),
      joinInfoQuery,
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
    await user.click(await screen.findByTestId('submit-join'));
    expect(await screen.findByText('Network error')).toBeInTheDocument();

    await chooseOption('join-profile', 'Emery Scout · Emery 2026', user);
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
      {
        request: { query: JOIN_UNIT_CAMPAIGN, variables: secondJoinVariables },
        error: new GraphQLError('Second join also unavailable.', { extensions: { code: 'UNAVAILABLE' } }),
      },
      profilesQuery([profileWithCreated, devon]),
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
    await user.click(screen.getByTestId('submit-join'));
    expect(await screen.findByText('Second join also unavailable.')).toBeInTheDocument();

    await chooseOption('join-profile', 'No Campaign Scout · Fall Popcorn', user);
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
  });
});
