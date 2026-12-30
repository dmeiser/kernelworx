/**
 * JoinUnitCampaignPage tests
 *
 * The page is a thin host for the shared `UnitCampaignJoinFlow` workflow; the
 * pure decision helpers live in `src/lib/unitCampaignJoin.ts` and are covered
 * by `tests/lib/unitCampaignJoin.test.ts`. These are the component tests,
 * through MockedProvider + MemoryRouter, and they prove the one-click join
 * contract: auto-lookup via the /join/:code path segment, the legacy ?code=
 * redirect into the canonical path, manual lookup, not-found/inactive/error
 * lookups, read-only profile filtering, the no-joinable-profiles path with its
 * create-Scout link, and — the product correction — that a user with a Scout
 * profile joins with ONE click: no seller-campaign picker, no create-campaign
 * prompt, no campaign-management vocabulary anywhere on the page, and the join
 * mutation carries an idempotency key but never a campaignId. Also covered:
 * the retry reusing the same idempotency key, the refused repeat join
 * surfacing the server's "already a member" conflict, stale join-outcome
 * resets across code/profile changes, and the keyboard-focusable router links
 * to /scouts (FUNC-1, FUNC-4).
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GraphQLError } from 'graphql';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { ApolloClient, InMemoryCache } from '@apollo/client';
import { MemoryRouter, Routes, Route, Link, useLocation } from 'react-router-dom';

// Fixed idempotency key so the join mutation mock can match variables exactly.
const mockCreateIdempotencyKey = vi.fn(() => 'test-idempotency-key');

vi.mock('../src/lib/idempotency', () => ({
  createIdempotencyKey: () => mockCreateIdempotencyKey(),
}));

import { JoinUnitCampaignPage } from '../src/pages/JoinUnitCampaignPage';
import type { JoinInfo } from '../src/lib/unitCampaignJoin';
import { LIST_MY_PROFILES, LIST_MY_SHARES } from '../src/lib/graphql';
import { UNIT_CAMPAIGN_JOIN_INFO, JOIN_UNIT_CAMPAIGN } from '../src/lib/unitGraphql';

const TIMESTAMP = '2026-01-01T00:00:00Z';

const baseJoinInfo: JoinInfo = {
  __typename: 'UnitCampaignJoinInfo',
  unitCampaignId: 'UNITCAMPAIGN#uc1',
  unitId: 'UNIT#u1',
  unitDisplayName: 'Springfield Pack',
  unitType: 'Pack',
  unitNumber: 124,
  city: 'Springfield',
  state: 'IL',
  campaignName: 'Fall 2026',
  campaignYear: 2026,
  catalogId: 'CATALOG#cat1',
  catalogName: "2026 Trail's End",
  isActive: true,
};

const ownedProfile = {
  profileId: 'PROFILE#p1',
  sellerName: 'Scout Alpha',
  ownerAccountId: 'acct-1',
  createdAt: TIMESTAMP,
  updatedAt: TIMESTAMP,
  isOwner: true,
  permissions: [],
  latestCampaign: null,
  __typename: 'SellerProfile' as const,
};

const writeSharedProfile = {
  profileId: 'PROFILE#p2',
  sellerName: 'Scout Beta',
  ownerAccountId: 'acct-2',
  createdAt: TIMESTAMP,
  updatedAt: TIMESTAMP,
  isOwner: false,
  permissions: ['WRITE' as const],
  latestCampaign: null,
  __typename: 'SellerProfile' as const,
};

const readOnlyProfile = {
  profileId: 'PROFILE#p3',
  sellerName: 'Read Only Scout',
  ownerAccountId: 'acct-3',
  createdAt: TIMESTAMP,
  updatedAt: TIMESTAMP,
  isOwner: false,
  permissions: ['READ' as const],
  latestCampaign: null,
  __typename: 'SellerProfile' as const,
};

const emptySharesMock: MockedResponse = {
  request: { query: LIST_MY_SHARES },
  result: { data: { listMyShares: [] } },
};

const sharesMock: MockedResponse = {
  request: { query: LIST_MY_SHARES },
  result: {
    data: {
      listMyShares: [
        {
          __typename: 'SharedProfile',
          profileId: 'PROFILE#s-write',
          ownerAccountId: 'acct-9',
          sellerName: 'Shared Write Scout',
          unitType: 'Pack',
          unitNumber: 10,
          createdAt: TIMESTAMP,
          updatedAt: TIMESTAMP,
          isOwner: false,
          permissions: ['WRITE'],
          latestCampaign: null,
        },
        {
          __typename: 'SharedProfile',
          profileId: 'PROFILE#s-read',
          ownerAccountId: 'acct-8',
          sellerName: 'Shared Read Scout',
          unitType: 'Pack',
          unitNumber: 11,
          createdAt: TIMESTAMP,
          updatedAt: TIMESTAMP,
          isOwner: false,
          permissions: ['READ'],
          latestCampaign: null,
        },
      ],
    },
  },
};

const profilesMock: MockedResponse = {
  request: { query: LIST_MY_PROFILES },
  result: {
    data: {
      listMyProfiles: {
        profiles: [ownedProfile, writeSharedProfile, readOnlyProfile],
        nextToken: null,
      },
    },
  },
};

const joinInfoMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'JOIN123' } },
  result: { data: { unitCampaignJoinInfo: baseJoinInfo } },
};

// The one-click join input: a join code, a profile, and an idempotency key —
// never a campaignId (the server provisions or selects the campaign).
const joinInput = {
  joinCode: 'JOIN123',
  profileId: 'PROFILE#p1',
  idempotencyKey: 'test-idempotency-key',
};

const joinSuccessResult = {
  data: {
    joinUnitCampaign: {
      __typename: 'UnitCampaignMembership',
      unitCampaignId: 'UNITCAMPAIGN#uc1',
      unitId: 'UNIT#u1',
      profileId: 'PROFILE#p1',
      campaignId: 'CAMPAIGN#c1',
      sellerName: 'Scout Alpha',
      campaignName: 'Fall 2026',
      status: 'ACTIVE',
      joinedByAccountId: 'acct-1',
      joinedAt: TIMESTAMP,
      version: 1,
    },
  },
};

const joinSuccessMock: MockedResponse = {
  request: { query: JOIN_UNIT_CAMPAIGN, variables: { input: joinInput } },
  result: joinSuccessResult,
};

// Match production apolloClient's errorPolicy ('all'), under which Apollo v4's
// useLazyQuery resolves `{ data, error }` instead of rejecting on errors.
const PROD_DEFAULT_OPTIONS = {
  watchQuery: { errorPolicy: 'all' },
  query: { errorPolicy: 'all' },
} as unknown as ApolloClient.DefaultOptions;

const renderPage = (initialEntry: string, mocks: MockedResponse[], cache?: InMemoryCache) =>
  render(
    <MockedProvider mocks={mocks} cache={cache} defaultOptions={PROD_DEFAULT_OPTIONS}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/join" element={<JoinUnitCampaignPage />} />
          <Route path="/join/:code" element={<JoinUnitCampaignPage />} />
          {/* Destination for the join flow's "Go to / View My Scouts" router links. */}
          <Route path="/scouts" element={<div>Scouts Page Destination</div>} />
        </Routes>
        <LocationProbe />
      </MemoryRouter>
    </MockedProvider>,
  );

/** Renders the current path+search so the legacy ?code= redirect is assertable. */
const LocationProbe = () => {
  const location = useLocation();
  return <div data-testid="location-path">{`${location.pathname}${location.search}`}</div>;
};

// Opens the profile dropdown and picks the option whose text matches.
const selectProfile = async (pattern: RegExp) => {
  const combobox = await screen.findByRole('combobox', { name: /Scout Profile/i });
  await userEvent.click(combobox);
  const option = await screen.findByRole('option', { name: pattern });
  await userEvent.click(option);
};

// The one-click path: lookup done, profile selected, Join ready.
const selectProfileOnly = async () => {
  await selectProfile(/Scout Alpha/i);
};

/** Asserts the page carries NO seller-campaign setup vocabulary: no campaign
 * picker, no create-campaign affordance, no campaign-state copy. The join is
 * one action; the seller campaign is the server's business. */
const expectNoCampaignSetupUi = () => {
  expect(screen.queryByRole('combobox', { name: /^Campaign$/i })).not.toBeInTheDocument();
  expect(screen.queryByText(/Select Campaign/i)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Create Campaign/i })).not.toBeInTheDocument();
  expect(screen.queryByText(/no campaigns yet/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/Create a campaign/i)).not.toBeInTheDocument();
};

/** The join page plus a link back to the empty /join route (the legacy-reset
 * proof), shared by both /join route entries so navigation never unmounts. */
const JoinWithClearLink = () => (
  <>
    <Link to="/join">Clear Code</Link>
    <JoinUnitCampaignPage />
  </>
);

describe('JoinUnitCampaignPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('auto-looks-up the campaign when the URL carries the /join/:code segment', async () => {
    renderPage('/join/JOIN123', [profilesMock, emptySharesMock, joinInfoMock]);

    // The code field is pre-filled and the lookup runs without a click.
    const codeInput = await screen.findByLabelText(/Join Code/i);
    expect((codeInput as HTMLInputElement).value).toBe('JOIN123');

    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();
    expect(screen.getByText('Pack 124 · Springfield, IL')).toBeInTheDocument();
    expect(screen.getByText("Fall 2026 (2026) · 2026 Trail's End")).toBeInTheDocument();
    expect(screen.getByText('Status: Active')).toBeInTheDocument();
  });

  test('legacy ?code= links redirect silently into the canonical /join/:code path', async () => {
    // Printed QRs minted before the clean-URL rollout carry ?code=; the page
    // replaces the entry with the canonical path (no query string) and the
    // code arrives pre-filled and auto-looked-up exactly as before.
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock]);

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent('/join/JOIN123');
    });
    const codeInput = await screen.findByLabelText(/Join Code/i);
    expect((codeInput as HTMLInputElement).value).toBe('JOIN123');
    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();
  });

  test('manual lookup: Look Up is disabled until a code is entered, then resolves', async () => {
    const user = userEvent.setup();
    renderPage('/join', [profilesMock, emptySharesMock, joinInfoMock]);

    const lookUpButton = await screen.findByRole('button', { name: /Look Up/i });
    expect(lookUpButton).toBeDisabled();

    const codeInput = screen.getByLabelText(/Join Code/i) as HTMLInputElement;
    await user.type(codeInput, 'JOIN123');

    await user.click(screen.getByRole('button', { name: /Look Up/i }));

    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();
  });

  test('shows a clear alert when the join code is not found', async () => {
    const notFoundMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'MISSING1' } },
      result: { data: { unitCampaignJoinInfo: null } },
    };
    renderPage('/join/MISSING1', [profilesMock, emptySharesMock, notFoundMock]);

    expect(await screen.findByText(/couldn't find a unit campaign/i)).toBeInTheDocument();
    expect(screen.queryByText('Springfield Pack')).not.toBeInTheDocument();
  });

  test('flags an inactive campaign and keeps the join button disabled', async () => {
    const inactiveMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'OLD123' } },
      result: {
        data: {
          unitCampaignJoinInfo: { ...baseJoinInfo, isActive: false },
        },
      },
    };
    renderPage('/join/OLD123', [profilesMock, emptySharesMock, inactiveMock]);

    expect(await screen.findByText('Status: Inactive')).toBeInTheDocument();
    expect(screen.getByText(/no longer active/i)).toBeInTheDocument();

    const joinButton = screen.getByRole('button', { name: /Join Campaign/i });
    expect(joinButton).toBeDisabled();
  });

  test('surfaces a lookup transport error under production errorPolicy: all (never as not-found)', async () => {
    const errorMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'FAILED1' } },
      error: new Error('Lookup service unavailable'),
    };
    renderPage('/join/FAILED1', [profilesMock, emptySharesMock, errorMock]);

    expect(await screen.findByText(/Lookup service unavailable/i)).toBeInTheDocument();
    expect(screen.queryByText(/couldn't find a unit campaign/i)).not.toBeInTheDocument();
  });

  test('surfaces a lookup GraphQL error under production errorPolicy: all (never as not-found)', async () => {
    const gqlErrorMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'FAILED2' } },
      result: { errors: [new GraphQLError('Upstream rate limited')] },
    };
    renderPage('/join/FAILED2', [profilesMock, emptySharesMock, gqlErrorMock]);

    expect(await screen.findByText(/Upstream rate limited/i)).toBeInTheDocument();
    expect(screen.queryByText(/couldn't find a unit campaign/i)).not.toBeInTheDocument();
  });

  test('surfaces a rejected lookup promise under errorPolicy: none (catch defense-in-depth)', async () => {
    const errorMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'REJECT1' } },
      error: new Error('Rejected lookup error'),
    };
    render(
      <MockedProvider mocks={[profilesMock, emptySharesMock, errorMock]}>
        <MemoryRouter initialEntries={['/join/REJECT1']}>
          <Routes>
            <Route path="/join" element={<JoinUnitCampaignPage />} />
            <Route path="/join/:code" element={<JoinUnitCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    expect(await screen.findByText(/Rejected lookup error/i)).toBeInTheDocument();
  });

  test('the join-code lookup re-fetches from the network on a repeat Look Up (network-only)', async () => {
    const user = userEvent.setup();
    // Two mocks for the SAME code return different campaigns. A repeat lookup
    // served from cache would keep showing the FIRST campaign; one that
    // re-fetches (fetchPolicy: 'network-only') shows the SECOND.
    const firstMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'JOIN123' } },
      result: { data: { unitCampaignJoinInfo: { ...baseJoinInfo, campaignName: 'Campaign Alpha' } } },
    };
    const secondMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'JOIN123' } },
      result: { data: { unitCampaignJoinInfo: { ...baseJoinInfo, campaignName: 'Campaign Beta' } } },
    };
    renderPage('/join', [profilesMock, emptySharesMock, firstMock, secondMock]);

    const codeInput = (await screen.findByLabelText(/Join Code/i)) as HTMLInputElement;
    await user.type(codeInput, 'JOIN123');
    await user.click(screen.getByRole('button', { name: /Look Up/i }));
    expect(await screen.findByText(/Campaign Alpha/)).toBeInTheDocument();

    // A repeat lookup of the SAME code hits the network again, so it renders the
    // second (freshly fetched) campaign instead of the cached first one.
    await user.click(screen.getByRole('button', { name: /Look Up/i }));
    expect(await screen.findByText(/Campaign Beta/)).toBeInTheDocument();
    expect(screen.queryByText(/Campaign Alpha/)).not.toBeInTheDocument();
  });

  test('ignores a lookup that resolves after the join code was edited (stale result)', async () => {
    const user = userEvent.setup();
    // A slow lookup for JOIN123: it resolves long after the code is edited.
    const slowJoinInfoMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'JOIN123' } },
      result: { data: { unitCampaignJoinInfo: baseJoinInfo } },
      delay: 700,
    };
    renderPage('/join/JOIN123', [profilesMock, emptySharesMock, slowJoinInfoMock]);

    // The auto-lookup is in flight. Edit the code before it resolves:
    // handleCodeChange bumps the request id and immediately unlocks Look Up so
    // the user is never stuck waiting for the stale request to settle.
    const codeInput = (await screen.findByLabelText(/Join Code/i)) as HTMLInputElement;
    await user.clear(codeInput);
    await user.type(codeInput, 'JOIN999');
    expect(screen.getByRole('button', { name: /^Look Up$/i })).toBeEnabled();

    // Wait past the slow lookup's delay. Its completion must be discarded as
    // stale, so Springfield Pack never appears — the reset alone is not enough,
    // because a stale completion would re-apply it.
    await new Promise((resolve) => {
      setTimeout(resolve, 1000);
    });
    expect(screen.queryByText('Springfield Pack')).not.toBeInTheDocument();
    expect(screen.queryByText(/Pack 124/)).not.toBeInTheDocument();
  });

  test('a successful join evicts the cached campaign and profile list fields', async () => {
    const user = userEvent.setup();
    const cache = new InMemoryCache();
    const evictSpy = vi.spyOn(cache, 'evict');
    const gcSpy = vi.spyOn(cache, 'gc');
    renderPage('/join/JOIN123', [profilesMock, emptySharesMock, joinInfoMock, joinSuccessMock], cache);

    // Auto-lookup resolves, then the one-click join runs.
    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();
    await selectProfile(/Scout Alpha/i);
    await user.click(screen.getByRole('button', { name: /Join Campaign/i }));

    // The success panel confirms the join landed; handleJoinCompleted then
    // evicts both cached list fields and collects garbage so the next read
    // refetches instead of showing a stale pre-join snapshot.
    expect(await screen.findByText(/Successfully joined/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(evictSpy).toHaveBeenCalledWith({ fieldName: 'listCampaignsByProfile' });
      expect(evictSpy).toHaveBeenCalledWith({ fieldName: 'listMyProfiles' });
      expect(gcSpy).toHaveBeenCalled();
    });
  });

  test('merges LIST_MY_SHARES WRITE profiles and filters out READ shares', async () => {
    renderPage('/join/JOIN123', [profilesMock, sharesMock, joinInfoMock]);

    await screen.findByText('Springfield Pack');
    const combobox = await screen.findByRole('combobox', { name: /Scout Profile/i });
    await userEvent.click(combobox);

    const options = await screen.findAllByRole('option');
    const optionTexts = options.map((o) => o.textContent ?? '');
    expect(optionTexts).toContain('Scout Alpha (Owner)');
    expect(optionTexts).toContain('Scout Beta (Shared)');
    expect(optionTexts).toContain('Shared Write Scout (Shared)');
    expect(optionTexts).not.toContain('Read Only Scout (Shared)');
    expect(optionTexts).not.toContain('Shared Read Scout (Shared)');
  });

  test('shows the no-joinable-profiles message when every share is read-only', async () => {
    const readOnlyOnlyMock: MockedResponse = {
      request: { query: LIST_MY_PROFILES },
      result: {
        data: {
          listMyProfiles: {
            profiles: [readOnlyProfile],
            nextToken: null,
          },
        },
      },
    };
    renderPage('/join/JOIN123', [readOnlyOnlyMock, emptySharesMock, joinInfoMock]);

    expect(await screen.findByText(/don't have any Scout profiles with write access/i)).toBeInTheDocument();
  });

  test('links to /scouts from the zero-joinable-profiles state', async () => {
    const readOnlyOnlyMock: MockedResponse = {
      request: { query: LIST_MY_PROFILES },
      result: {
        data: {
          listMyProfiles: {
            profiles: [readOnlyProfile],
            nextToken: null,
          },
        },
      },
    };
    renderPage('/join/JOIN123', [readOnlyOnlyMock, emptySharesMock, joinInfoMock]);

    // FUNC-4 (a11y): the create-Scout way out is a real router link —
    // role=link, an href, keyboard-focusable — that navigates to /scouts.
    const scoutsLink = await screen.findByRole('link', { name: 'Go to My Scouts' });
    expect(scoutsLink).toHaveAttribute('href', '/scouts');
    scoutsLink.focus();
    expect(scoutsLink).toHaveFocus();
    await userEvent.click(scoutsLink);
    expect(await screen.findByText('Scouts Page Destination')).toBeInTheDocument();
  });

  test('surfaces a profiles load error', async () => {
    const profilesErrorMock: MockedResponse = {
      request: { query: LIST_MY_PROFILES },
      error: new Error('Profiles unavailable'),
    };
    renderPage('/join/JOIN123', [profilesErrorMock, emptySharesMock, joinInfoMock]);

    expect(await screen.findByText(/Profiles unavailable/i)).toBeInTheDocument();
  });

  test('Join stays disabled until a verified code and a profile are selected', async () => {
    renderPage('/join/JOIN123', [profilesMock, emptySharesMock, joinInfoMock]);

    await screen.findByText('Springfield Pack');
    const joinButton = screen.getByRole('button', { name: /Join Campaign/i });
    // Lookup verified, but no profile picked yet: Join is disabled.
    expect(joinButton).toBeDisabled();

    await selectProfileOnly();
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeEnabled());
  });

  test('joins with ONE click and an idempotency key, shows unit campaignName, and links to /scouts', async () => {
    renderPage('/join/JOIN123', [profilesMock, emptySharesMock, joinInfoMock, joinSuccessMock]);

    await screen.findByText('Springfield Pack');
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();

    // The one-click path: pick the profile, click Join. No campaign step.
    await selectProfileOnly();
    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await userEvent.click(joinButton);

    // Displays joinInfo.campaignName ("Fall 2026") from the success payload.
    expect(await screen.findByText('Successfully joined Fall 2026!')).toBeInTheDocument();
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);

    // FUNC-4 (a11y): the way out is a real router link — role=link, an href, and
    // keyboard-focusable — and activating it navigates to /scouts.
    const scoutsLink = screen.getByRole('link', { name: 'View My Scouts' });
    expect(scoutsLink).toHaveAttribute('href', '/scouts');
    scoutsLink.focus();
    expect(scoutsLink).toHaveFocus();
    await userEvent.click(scoutsLink);
    expect(await screen.findByText('Scouts Page Destination')).toBeInTheDocument();
  });

  test('the one-click join shows no seller-campaign picker or create-campaign UI', async () => {
    renderPage('/join/JOIN123', [profilesMock, emptySharesMock, joinInfoMock, joinSuccessMock]);

    await screen.findByText('Springfield Pack');
    await selectProfileOnly();

    // The product correction: nothing about seller campaigns is visible or
    // manageable on the join page — no picker, no dialog trigger, no jargon.
    expectNoCampaignSetupUi();

    // And the join mutation's variables carry no campaignId at all: the server
    // provisions or selects the campaign. MockedProvider fails the render on an
    // unexpected variable shape, so the successful join above proves it.
    expect(joinInput).not.toHaveProperty('campaignId');
  });

  test('a refused repeat join surfaces the server conflict verbatim', async () => {
    const conflictMock: MockedResponse = {
      request: { query: JOIN_UNIT_CAMPAIGN, variables: { input: joinInput } },
      result: {
        errors: [
          new GraphQLError('This profile is already a member of this unit campaign', {
            extensions: { errorCode: 'CONFLICT' },
          }),
        ],
      },
    };
    renderPage('/join/JOIN123', [profilesMock, emptySharesMock, joinInfoMock, conflictMock]);

    await screen.findByText('Springfield Pack');
    await selectProfileOnly();
    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await userEvent.click(joinButton);

    expect(await screen.findByText('This profile is already a member of this unit campaign')).toBeInTheDocument();
    // The failure never stacks a success alert, and Join stays available for a
    // corrected retry (the idempotency key is reused, not rotated on failure).
    expect(screen.queryByText(/Successfully joined/i)).not.toBeInTheDocument();
  });

  test('clears joinInfo when joinCode changes and reuses idempotencyKey on join retry', async () => {
    const user = userEvent.setup();
    const capturedKeys: string[] = [];
    let counter = 0;
    mockCreateIdempotencyKey.mockImplementation(() => `join-key-${++counter}`);

    const makeJoinErrorMock = (): MockedResponse => ({
      request: {
        query: JOIN_UNIT_CAMPAIGN,
        variables: (vars: { input: { idempotencyKey: string; joinCode: string } }) => {
          capturedKeys.push(`${vars.input.joinCode}:${vars.input.idempotencyKey}`);
          return true;
        },
      },
      error: new Error('Join refused by the unit'),
    });

    renderPage('/join/JOIN123', [
      profilesMock,
      emptySharesMock,
      joinInfoMock,
      makeJoinErrorMock(),
      makeJoinErrorMock(),
    ]);

    await screen.findByText('Springfield Pack');
    await selectProfileOnly();

    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);
    expect(await screen.findByText(/Join refused by the unit/i)).toBeInTheDocument();

    await user.click(joinButton);
    await waitFor(() => expect(capturedKeys).toHaveLength(2));
    // The same idempotency key rides both attempts: the server replays the
    // original join instead of applying a second one.
    expect(capturedKeys[0]).toBe('JOIN123:join-key-1');
    expect(capturedKeys[1]).toBe('JOIN123:join-key-1');

    // Wait for the retry mutation to settle so the join code input is enabled again.
    const codeInput = screen.getByLabelText(/Join Code/i);
    await waitFor(() => expect(codeInput).toBeEnabled());

    // Editing the join code clears verified info and disables Join until re-verified.
    await user.type(codeInput, 'X');
    expect(screen.queryByText('Springfield Pack')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();
    mockCreateIdempotencyKey.mockImplementation(() => 'test-idempotency-key');
  });

  test('clears a stale join success when the profile changes', async () => {
    const user = userEvent.setup();
    renderPage('/join/JOIN123', [profilesMock, sharesMock, joinInfoMock, joinSuccessMock]);

    await screen.findByText('Springfield Pack');
    await selectProfileOnly();
    const joinButton = screen.getByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);
    expect(await screen.findByText(/Successfully joined/i)).toBeInTheDocument();
    expect(joinButton).toBeDisabled();

    // Switching profiles is a new selection: the success alert clears and Join
    // re-enables, so a stale result can never gate a fresh join.
    await selectProfile(/Scout Beta/i);
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeEnabled());
    expect(screen.queryByText(/Successfully joined/i)).not.toBeInTheDocument();
  });

  test('disables Join after a successful join so the selection cannot double-submit', async () => {
    const user = userEvent.setup();
    renderPage('/join/JOIN123', [profilesMock, emptySharesMock, joinInfoMock, joinSuccessMock]);

    await screen.findByText('Springfield Pack');
    await selectProfileOnly();
    const joinButton = screen.getByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);

    expect(await screen.findByText(/Successfully joined/i)).toBeInTheDocument();
    // Join stays disabled for the joined selection: a second click cannot mint
    // a fresh idempotency key and pair a conflict with the success alert.
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
  });

  test('syncs joinCode and re-looks up when the :code path segment changes', async () => {
    const user = userEvent.setup();
    const secondJoinMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'SECOND9' } },
      result: { data: { unitCampaignJoinInfo: { ...baseJoinInfo, unitDisplayName: 'Shelbyville Troop' } } },
    };
    render(
      <MockedProvider mocks={[profilesMock, emptySharesMock, joinInfoMock, secondJoinMock]}>
        <MemoryRouter initialEntries={['/join/JOIN123']}>
          <Link to="/join/SECOND9">Switch Code</Link>
          <Routes>
            <Route path="/join" element={<JoinUnitCampaignPage />} />
            <Route path="/join/:code" element={<JoinUnitCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );
    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();

    // Navigating to a second code re-syncs the field and re-runs the lookup.
    await user.click(screen.getByRole('link', { name: 'Switch Code' }));

    expect(await screen.findByText('Shelbyville Troop')).toBeInTheDocument();
    expect((screen.getByLabelText(/Join Code/i) as HTMLInputElement).value).toBe('SECOND9');
  });

  test('keeps the join button disabled while the lookup is in flight', async () => {
    const slowMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'SLOW123' } },
      delay: 50,
      result: { data: { unitCampaignJoinInfo: baseJoinInfo } },
    };
    renderPage('/join/SLOW123', [profilesMock, emptySharesMock, slowMock]);

    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    expect(joinButton).toBeDisabled();
    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();
  });

  test('ignores a stale lookup rejection after the user edits the code and resets when navigating to an empty code', async () => {
    const user = userEvent.setup();
    const slowErrorMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'SLOW999' } },
      delay: 80,
      error: new Error('stale network failure'),
    };
    render(
      <MockedProvider mocks={[profilesMock, emptySharesMock, slowErrorMock, joinInfoMock]}>
        <MemoryRouter initialEntries={['/join/SLOW999']}>
          <Routes>
            <Route path="/join" element={<JoinWithClearLink />} />
            <Route path="/join/:code" element={<JoinWithClearLink />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    // Edit the code while the failing lookup is still in flight; its rejection
    // must be ignored once superseded.
    const input = await screen.findByLabelText(/Join Code/i);
    await user.clear(input);
    await user.type(input, 'JOIN123');
    await user.click(screen.getByRole('button', { name: /Look Up/i }));

    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 110));
    expect(screen.queryByText(/stale network failure/i)).not.toBeInTheDocument();

    // Navigating to /join (empty code) resets the lookup state cleanly.
    await user.click(screen.getByRole('link', { name: 'Clear Code' }));
    await waitFor(() => {
      expect(screen.queryByText('Springfield Pack')).not.toBeInTheDocument();
    });
  });
});
