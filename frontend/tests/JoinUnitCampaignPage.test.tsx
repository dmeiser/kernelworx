/**
 * JoinUnitCampaignPage tests
 *
 * The page is a thin host for the shared `UnitCampaignJoinFlow` workflow; the
 * pure decision helpers live in `src/lib/unitCampaignJoin.ts` and are covered
 * by `tests/lib/unitCampaignJoin.test.ts`. These are the component tests,
 * through MockedProvider + MemoryRouter: auto-lookup via ?code=, manual
 * lookup, not-found/inactive/error lookups, read-only profile filtering, the
 * full join flow with an exact idempotency-key assertion, the join/profiles/
 * campaigns error paths, and the no-compatible-campaign path — the create
 * dialog that creates the required seller campaign on the unit campaign's
 * catalog and joins with it. Also covered: the create-after-bound secondary
 * action, stale join-outcome reset across replacement creation, the
 * lagging-refresh union preservation, and the keyboard-focusable router links
 * to /scouts (FUNC-1, FUNC-4).
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route, Link } from 'react-router-dom';

// Fixed idempotency key so the join mutation mock can match variables exactly.
const mockCreateIdempotencyKey = vi.fn(() => 'test-idempotency-key');

vi.mock('../src/lib/idempotency', () => ({
  createIdempotencyKey: () => mockCreateIdempotencyKey(),
}));

import { JoinUnitCampaignPage } from '../src/pages/JoinUnitCampaignPage';
import type { JoinInfo } from '../src/lib/unitCampaignJoin';
import { LIST_MY_PROFILES, LIST_MY_SHARES, LIST_CAMPAIGNS_BY_PROFILE, CREATE_CAMPAIGN } from '../src/lib/graphql';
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

const profileCampaign = {
  __typename: 'Campaign' as const,
  campaignId: 'CAMPAIGN#c1',
  profileId: 'PROFILE#p1',
  campaignName: 'Fall Fundraiser',
  campaignYear: 2026,
  isActive: true,
  catalogId: 'CATALOG#cat1',
  createdAt: TIMESTAMP,
  updatedAt: TIMESTAMP,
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

const campaignsMock: MockedResponse = {
  request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
  result: {
    data: {
      listCampaignsByProfile: {
        __typename: 'CampaignConnection',
        campaigns: [profileCampaign],
        nextToken: null,
      },
    },
  },
};

const joinInput = {
  joinCode: 'JOIN123',
  profileId: 'PROFILE#p1',
  campaignId: 'CAMPAIGN#c1',
  idempotencyKey: 'test-idempotency-key',
};

// --- Create-after-bound fixtures (FUNC-1) ---

// A replacement campaign created through the create dialog after a matching
// campaign already existed (the secondary outlined action's path).
const replacementCampaign = {
  ...profileCampaign,
  campaignId: 'CAMPAIGN#new2',
  campaignName: 'Replacement Campaign',
  catalogId: 'CATALOG#cat1',
};

// The create dialog submits the unit campaign's defaults (name "Fall 2026",
// year 2026) with the catalog locked to the unit campaign's.
const createReplacementMock: MockedResponse = {
  request: {
    query: CREATE_CAMPAIGN,
    variables: {
      input: {
        profileId: 'PROFILE#p1',
        campaignName: 'Fall 2026',
        campaignYear: 2026,
        catalogId: 'CATALOG#cat1',
      },
    },
  },
  result: { data: { createCampaign: replacementCampaign } },
};

// The background refresh after creation once the list query catches up.
// `delay` widens the eventual-consistency lag window for the tests that need
// to observe the refresh landing.
const campaignsWithReplacementMock = (delay: number): MockedResponse => ({
  request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
  delay,
  result: {
    data: {
      listCampaignsByProfile: {
        __typename: 'CampaignConnection',
        campaigns: [profileCampaign, replacementCampaign],
        nextToken: null,
      },
    },
  },
});

// The join mutation's success payload, parameterized by the bound campaign.
const joinSuccessResult = (campaignId: string) => ({
  data: {
    joinUnitCampaign: {
      __typename: 'UnitCampaignMembership',
      unitCampaignId: 'UNITCAMPAIGN#uc1',
      unitId: 'UNIT#u1',
      profileId: 'PROFILE#p1',
      campaignId,
      sellerName: 'Scout Alpha',
      campaignName: 'Fall 2026',
      status: 'ACTIVE',
      joinedByAccountId: 'acct-1',
      joinedAt: TIMESTAMP,
      version: 1,
    },
  },
});

const joinMockForCampaign = (campaignId: string): MockedResponse => ({
  request: { query: JOIN_UNIT_CAMPAIGN, variables: { input: { ...joinInput, campaignId } } },
  result: joinSuccessResult(campaignId),
});

const joinSuccessMock: MockedResponse = {
  request: { query: JOIN_UNIT_CAMPAIGN, variables: { input: joinInput } },
  result: {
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
  },
};

const renderPage = (initialEntry: string, mocks: MockedResponse[]) =>
  render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/join" element={<JoinUnitCampaignPage />} />
          {/* Destination for the join flow's "Go to / View My Scouts" router links. */}
          <Route path="/scouts" element={<div>Scouts Page Destination</div>} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );

// Opens the profile dropdown and picks the option whose text matches.
const selectProfile = async (pattern: RegExp) => {
  const combobox = await screen.findByRole('combobox', { name: /Scout Profile/i });
  await userEvent.click(combobox);
  const option = await screen.findByRole('option', { name: pattern });
  await userEvent.click(option);
};

// Full path to a joinable state: lookup done, profile + campaign selected.
const selectProfileAndCampaign = async () => {
  await selectProfile(/Scout Alpha/i);
  const campaignCombobox = await screen.findByRole('combobox', { name: /^Campaign$/i });
  await userEvent.click(campaignCombobox);
  const option = await screen.findByRole('option', { name: /Fall Fundraiser/i });
  await userEvent.click(option);
};

describe('JoinUnitCampaignPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('auto-looks-up the campaign when the URL carries ?code=', async () => {
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock]);

    // The code field is pre-filled and the lookup runs without a click.
    const codeInput = await screen.findByLabelText(/Join Code/i);
    expect((codeInput as HTMLInputElement).value).toBe('JOIN123');

    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();
    expect(screen.getByText('Pack 124 · Springfield, IL')).toBeInTheDocument();
    expect(screen.getByText("Fall 2026 (2026) · 2026 Trail's End")).toBeInTheDocument();
    expect(screen.getByText('Status: Active')).toBeInTheDocument();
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
    renderPage('/join?code=MISSING1', [profilesMock, emptySharesMock, notFoundMock]);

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
    renderPage('/join?code=OLD123', [profilesMock, emptySharesMock, inactiveMock]);

    expect(await screen.findByText('Status: Inactive')).toBeInTheDocument();
    expect(screen.getByText(/no longer active/i)).toBeInTheDocument();

    const joinButton = screen.getByRole('button', { name: /Join Campaign/i });
    expect(joinButton).toBeDisabled();
  });

  test('surfaces a lookup error through the error alert', async () => {
    const errorMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'FAILED1' } },
      error: new Error('Lookup service unavailable'),
    };
    renderPage('/join?code=FAILED1', [profilesMock, emptySharesMock, errorMock]);

    expect(await screen.findByText(/Lookup service unavailable/i)).toBeInTheDocument();
  });

  test('merges LIST_MY_SHARES WRITE profiles and filters out READ shares', async () => {
    renderPage('/join?code=JOIN123', [profilesMock, sharesMock, joinInfoMock]);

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
    renderPage('/join?code=JOIN123', [readOnlyOnlyMock, emptySharesMock, joinInfoMock]);

    expect(await screen.findByText(/don't have any Scout profiles with write access/i)).toBeInTheDocument();
  });

  test('surfaces a profiles load error', async () => {
    const profilesErrorMock: MockedResponse = {
      request: { query: LIST_MY_PROFILES },
      error: new Error('Profiles unavailable'),
    };
    renderPage('/join?code=JOIN123', [profilesErrorMock, emptySharesMock, joinInfoMock]);

    expect(await screen.findByText(/Profiles unavailable/i)).toBeInTheDocument();
  });

  test('joins successfully with an idempotency key, shows unit campaignName, and links to /scouts', async () => {
    const differentNameJoinMock: MockedResponse = {
      request: { query: JOIN_UNIT_CAMPAIGN, variables: { input: joinInput } },
      result: {
        data: {
          joinUnitCampaign: {
            __typename: 'UnitCampaignMembership',
            unitCampaignId: 'UNITCAMPAIGN#uc1',
            unitId: 'UNIT#u1',
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#c1',
            sellerName: 'Scout Alpha',
            campaignName: 'Personal Campaign Name',
            status: 'ACTIVE',
            joinedByAccountId: 'acct-1',
            joinedAt: TIMESTAMP,
            version: 1,
          },
        },
      },
    };
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, campaignsMock, differentNameJoinMock]);

    await screen.findByText('Springfield Pack');
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();

    await selectProfileAndCampaign();

    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await userEvent.click(joinButton);

    // Displays joinInfo.campaignName ("Fall 2026"), not the seller's personal campaign name.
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

    renderPage('/join?code=JOIN123', [
      profilesMock,
      emptySharesMock,
      joinInfoMock,
      campaignsMock,
      makeJoinErrorMock(),
      makeJoinErrorMock(),
    ]);

    await screen.findByText('Springfield Pack');
    await selectProfileAndCampaign();

    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);
    expect(await screen.findByText(/Join refused by the unit/i)).toBeInTheDocument();

    await user.click(joinButton);
    await waitFor(() => expect(capturedKeys).toHaveLength(2));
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

  test('surfaces a campaigns load error distinctly from an empty campaigns state', async () => {
    const campaignsErrorMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      error: new Error('Campaigns unavailable'),
    };
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, campaignsErrorMock]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);

    expect(await screen.findByText(/Campaigns unavailable/i)).toBeInTheDocument();
    expect(screen.getByText(/Campaigns could not be loaded/i)).toBeInTheDocument();
    expect(screen.queryByText(/This profile has no campaigns yet/i)).not.toBeInTheDocument();
  });

  test('shows the no-campaigns message for a profile without campaigns', async () => {
    const emptyCampaignsMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: [],
            nextToken: null,
          },
        },
      },
    };
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, emptyCampaignsMock]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);

    expect(await screen.findByText(/This profile has no campaigns yet/i)).toBeInTheDocument();
  });

  test('renders the unit info panel without a catalog name', async () => {
    const noCatalogMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'NOCAT1' } },
      result: {
        data: {
          unitCampaignJoinInfo: { ...baseJoinInfo, catalogName: null },
        },
      },
    };
    renderPage('/join?code=NOCAT1', [profilesMock, emptySharesMock, noCatalogMock]);

    expect(await screen.findByText('Fall 2026 (2026)')).toBeInTheDocument();
  });

  test('ignores stale loadCampaigns responses when switching profiles quickly', async () => {
    const slowP1Mock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      delay: 80,
      result: {
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: [{ ...profileCampaign, campaignName: 'Stale Alpha Campaign' }],
            nextToken: null,
          },
        },
      },
    };
    const fastP2Mock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p2' } },
      delay: 0,
      result: {
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: [{ ...profileCampaign, profileId: 'PROFILE#p2', campaignId: 'CAMPAIGN#c2', campaignName: 'Beta Campaign' }],
            nextToken: null,
          },
        },
      },
    };

    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, slowP1Mock, fastP2Mock]);
    await screen.findByText('Springfield Pack');

    await selectProfile(/Scout Alpha/i);
    await selectProfile(/Scout Beta/i);

    const campaignCombobox = await screen.findByRole('combobox', { name: /^Campaign$/i });
    await userEvent.click(campaignCombobox);
    expect(await screen.findByRole('option', { name: /Beta Campaign/i })).toBeInTheDocument();

    // Wait past the delayed stale profile #1 response; Beta Campaign must remain.
    await new Promise((r) => setTimeout(r, 120));
    expect(screen.queryByRole('option', { name: /Stale Alpha Campaign/i })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: /Beta Campaign/i })).toBeInTheDocument();
  });

  test('syncs joinCode and re-looks up when ?code= search param changes', async () => {
    const user = userEvent.setup();
    const secondJoinMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'SECOND9' } },
      result: { data: { unitCampaignJoinInfo: { ...baseJoinInfo, unitDisplayName: 'Shelbyville Troop' } } },
    };
    render(
      <MockedProvider mocks={[profilesMock, emptySharesMock, joinInfoMock, secondJoinMock]}>
        <MemoryRouter initialEntries={['/join?code=JOIN123']}>
          <Link to="/join?code=SECOND9">Switch Code</Link>
          <Routes>
            <Route path="/join" element={<JoinUnitCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );
    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();

    await user.click(screen.getByRole('link', { name: 'Switch Code' }));

    expect(await screen.findByText('Shelbyville Troop')).toBeInTheDocument();
    expect((screen.getByLabelText(/Join Code/i) as HTMLInputElement).value).toBe('SECOND9');
    expect(joinSuccessMock).toBeDefined();
  });

  test('disables mismatched-catalog campaign options and allows normalized matching IDs', async () => {
    const mixedCampaignsMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: [
              { ...profileCampaign, campaignId: 'CAMPAIGN#match', campaignName: 'Matching Campaign', catalogId: 'cat1' },
              { ...profileCampaign, campaignId: 'CAMPAIGN#mismatch', campaignName: 'Other Catalog Campaign', catalogId: 'CATALOG#cat2' },
            ],
            nextToken: null,
          },
        },
      },
    };
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, mixedCampaignsMock]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);
    const campaignCombobox = await screen.findByRole('combobox', { name: /^Campaign$/i });
    await userEvent.click(campaignCombobox);

    const matchingOption = await screen.findByRole('option', { name: /Matching Campaign \(2026\)$/i });
    const mismatchedOption = screen.getByRole('option', { name: /Other Catalog Campaign \(2026\) \(different catalog\)/i });
    expect(matchingOption).not.toHaveAttribute('aria-disabled', 'true');
    expect(mismatchedOption).toHaveAttribute('aria-disabled', 'true');
    expect(screen.queryByText(/No campaigns on this profile use the required catalog/i)).not.toBeInTheDocument();

    await userEvent.click(matchingOption);
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeEnabled());
  });

  test('shows an info alert when no campaigns on the profile match the unit campaign catalog', async () => {
    const mismatchedOnlyMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: [{ ...profileCampaign, catalogId: 'CATALOG#cat-other' }],
            nextToken: null,
          },
        },
      },
    };
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, mismatchedOnlyMock]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);

    expect(await screen.findByText(/No campaigns on this profile use the required catalog \(2026 Trail's End\)/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();
  });

  test('blocks submit when switching join code to a campaign with a different catalog', async () => {
    const user = userEvent.setup();
    const otherCatalogJoinMock: MockedResponse = {
      request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'OTHER2' } },
      result: {
        data: {
          unitCampaignJoinInfo: {
            ...baseJoinInfo,
            catalogId: 'CATALOG#cat-other',
            catalogName: null,
          },
        },
      },
    };
    render(
      <MockedProvider mocks={[profilesMock, emptySharesMock, joinInfoMock, campaignsMock, otherCatalogJoinMock]}>
        <MemoryRouter initialEntries={['/join?code=JOIN123']}>
          <Link to="/join?code=OTHER2">Switch Catalog</Link>
          <Routes>
            <Route path="/join" element={<JoinUnitCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    await screen.findByText('Springfield Pack');
    await selectProfileAndCampaign();
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeEnabled());

    await user.click(screen.getByRole('link', { name: 'Switch Catalog' }));
    expect(await screen.findByText(/No campaigns on this profile use the required catalog \(CATALOG#cat-other\)/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();
  });

  test('offers to create the required campaign when the profile has none, then joins with it', async () => {
    const user = userEvent.setup();
    const emptyCampaignsMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: {
          listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [], nextToken: null },
        },
      },
    };
    const createdCampaign = {
      ...profileCampaign,
      campaignId: 'CAMPAIGN#new1',
      campaignName: 'Fall 2026',
      catalogId: 'CATALOG#cat1',
    };
    // The refetch after creation must return the new campaign (second use of
    // the same request consumes the next matching mock, in order).
    const campaignsWithNewMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: [createdCampaign],
            nextToken: null,
          },
        },
      },
    };
    const createCampaignMock: MockedResponse = {
      request: {
        query: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: 'PROFILE#p1',
            campaignName: 'Fall 2026',
            campaignYear: 2026,
            catalogId: 'CATALOG#cat1',
          },
        },
      },
      result: { data: { createCampaign: createdCampaign } },
    };
    const joinNewMock: MockedResponse = {
      request: {
        query: JOIN_UNIT_CAMPAIGN,
        variables: { input: { ...joinInput, campaignId: 'CAMPAIGN#new1' } },
      },
      result: {
        data: {
          joinUnitCampaign: {
            __typename: 'UnitCampaignMembership',
            unitCampaignId: 'UNITCAMPAIGN#uc1',
            unitId: 'UNIT#u1',
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#new1',
            sellerName: 'Scout Alpha',
            campaignName: 'Fall 2026',
            status: 'ACTIVE',
            joinedByAccountId: 'acct-1',
            joinedAt: TIMESTAMP,
            version: 1,
          },
        },
      },
    };

    renderPage('/join?code=JOIN123', [
      profilesMock,
      emptySharesMock,
      joinInfoMock,
      emptyCampaignsMock,
      createCampaignMock,
      campaignsWithNewMock,
      joinNewMock,
    ]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);

    // The reported dead end is now an obvious path: the no-campaigns state
    // offers Create Campaign, and Join stays disabled until it exists.
    expect(await screen.findByText(/This profile has no campaigns yet/i)).toBeInTheDocument();
    const promptButton = screen.getByRole('button', { name: /Create Campaign/i });
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();

    await user.click(promptButton);
    const dialog = await screen.findByRole('dialog');
    // Defaults come from the unit campaign; the catalog is locked to it.
    const nameInput = (await within(dialog).findByLabelText(/Campaign Name/i)) as HTMLInputElement;
    expect(nameInput.value).toBe('Fall 2026');
    const yearInput = within(dialog).getByLabelText(/Campaign Year/i) as HTMLInputElement;
    expect(yearInput.value).toBe('2026');
    expect(within(dialog).getByText(/Catalog \(locked to the unit campaign\)/i)).toBeInTheDocument();
    expect(within(dialog).getByText(/2026 Trail's End/)).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Create Campaign' }));

    // The dialog closes, the new campaign is selected automatically, and the
    // join unlocks — the exact variables prove catalog + profile + name landed.
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);

    expect(await screen.findByText(/Successfully joined Fall 2026!/i)).toBeInTheDocument();
  });

  test('create dialog validates an empty name and surfaces a create failure', async () => {
    const user = userEvent.setup();
    const emptyCampaignsMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: {
          listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [], nextToken: null },
        },
      },
    };
    const createErrorMock: MockedResponse = {
      request: {
        query: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: 'PROFILE#p1',
            campaignName: 'My Campaign',
            campaignYear: 2026,
            catalogId: 'CATALOG#cat1',
          },
        },
      },
      error: new Error('Catalog not available to this Scout'),
    };

    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, emptyCampaignsMock, createErrorMock]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);
    await user.click(await screen.findByRole('button', { name: /Create Campaign/i }));
    const dialog = await screen.findByRole('dialog');

    // An empty name is blocked client-side before any mutation runs.
    const nameInput = within(dialog).getByLabelText(/Campaign Name/i) as HTMLInputElement;
    await user.clear(nameInput);
    await user.click(within(dialog).getByRole('button', { name: 'Create Campaign' }));
    expect(await within(dialog).findByText('Campaign name is required')).toBeInTheDocument();

    // A named retry reaches the server, and its refusal surfaces in the dialog.
    await user.type(nameInput, 'My Campaign');
    await user.click(within(dialog).getByRole('button', { name: 'Create Campaign' }));
    expect(await within(dialog).findByText('Catalog not available to this Scout')).toBeInTheDocument();
    // The dialog stays open so the user can correct and retry.
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  test('offers the create path when every campaign is on a different catalog', async () => {
    const mismatchedOnlyMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: [{ ...profileCampaign, catalogId: 'CATALOG#cat-other' }],
            nextToken: null,
          },
        },
      },
    };

    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, mismatchedOnlyMock]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);

    expect(await screen.findByText(/No campaigns on this profile use the required catalog/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Create Campaign/i }));

    const dialog = await screen.findByRole('dialog');
    // The locked catalog is the unit campaign's, not the mismatched one.
    expect(within(dialog).getByText(/2026 Trail's End/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();
  });

  // --- FUNC-7: neutral pre-selection copy, zero-profile escape, Create availability ---

  test('shows neutral select-profile copy before a profile is chosen, not "no campaigns yet"', async () => {
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock]);

    await screen.findByText('Springfield Pack');
    // No profile is selected yet, so claiming "this profile has no campaigns" would
    // be misleading (there is no profile). The neutral prompt stands in instead.
    expect(screen.getByText(/Select a Scout profile to see its campaigns/i)).toBeInTheDocument();
    expect(screen.queryByText(/This profile has no campaigns yet/i)).not.toBeInTheDocument();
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
    renderPage('/join?code=JOIN123', [readOnlyOnlyMock, emptySharesMock, joinInfoMock]);

    expect(await screen.findByText(/don't have any Scout profiles with write access/i)).toBeInTheDocument();
    // Zero joinable profiles is a dead end without a way out: the link to the Scout
    // profiles page (where one can be created) must be present. FUNC-4 (a11y): it is
    // a real router link — role=link, an href, and keyboard-focusable — not a
    // click-only anchor, and activating it navigates to /scouts.
    const scoutsLink = screen.getByRole('link', { name: /Go to My Scouts/i });
    expect(scoutsLink).toHaveAttribute('href', '/scouts');
    scoutsLink.focus();
    expect(scoutsLink).toHaveFocus();
    await userEvent.click(scoutsLink);
    expect(await screen.findByText('Scouts Page Destination')).toBeInTheDocument();
  });

  test('offers a secondary Create New Campaign action when a matching campaign already exists', async () => {
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, campaignsMock]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);

    // The matching campaign is selectable and the contained primary prompt is gone
    // (creation is not genuinely needed) — but the create-after-bound option
    // survives as a secondary outlined action below the select, because that
    // campaign may already be bound to another unit campaign and refuse the join.
    expect(await screen.findByRole('combobox', { name: /^Campaign$/i })).toBeInTheDocument();
    expect(screen.queryByText(/Create a campaign for this profile/i)).not.toBeInTheDocument();
    const secondaryAction = screen.getByRole('button', { name: /Create New Campaign/i });
    expect(secondaryAction.className).toContain('MuiButton-outlined');
    await userEvent.click(secondaryAction);
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  // --- FUNC-1: replacement creation resets the stale join outcome; the
  // post-create refresh union-preserves the created campaign through the
  // listCampaignsByProfile eventual-consistency lag.

  test('clears a stale join success and re-enables Join when a replacement campaign is created after a successful join', async () => {
    const user = userEvent.setup();
    renderPage('/join?code=JOIN123', [
      profilesMock,
      emptySharesMock,
      joinInfoMock,
      campaignsMock,
      joinSuccessMock,
      createReplacementMock,
      campaignsWithReplacementMock(80),
      joinMockForCampaign('CAMPAIGN#new2'),
    ]);

    await screen.findByText('Springfield Pack');
    await selectProfileAndCampaign();
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: /Join Campaign/i }));
    expect(await screen.findByText(/Successfully joined Fall 2026!/i)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled());

    // A matching campaign exists, so the secondary outlined action is the create
    // path. Creating a replacement must clear the stale success — which would
    // otherwise keep Join disabled for the old selection — so the replacement is
    // coherent: selected, joinable, and free of the prior outcome.
    await user.click(screen.getByRole('button', { name: /Create New Campaign/i }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Create Campaign' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByText(/Successfully joined/i)).not.toBeInTheDocument();

    // The catching-up refresh already contains the replacement: the union must
    // not duplicate it (exactly two campaign options). Wait past the refresh delay.
    const campaignCombobox = screen.getByRole('combobox', { name: /^Campaign$/i });
    await user.click(campaignCombobox);
    await new Promise((r) => setTimeout(r, 150));
    expect(await screen.findAllByRole('option')).toHaveLength(2);
    await user.click(screen.getByRole('option', { name: /Replacement Campaign/i }));

    // Join is enabled for the replacement selection and completes the cycle.
    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);
    expect(await screen.findByText(/Successfully joined Fall 2026!/i)).toBeInTheDocument();
  });

  test('clears a stale join error when a replacement campaign is created after a refused join', async () => {
    const user = userEvent.setup();
    const conflictMock: MockedResponse = {
      request: { query: JOIN_UNIT_CAMPAIGN, variables: { input: { ...joinInput, campaignId: 'CAMPAIGN#c1' } } },
      error: new Error('This campaign is already bound to another unit campaign.'),
    };
    renderPage('/join?code=JOIN123', [
      profilesMock,
      emptySharesMock,
      joinInfoMock,
      campaignsMock,
      conflictMock,
      createReplacementMock,
      campaignsWithReplacementMock(0),
      joinMockForCampaign('CAMPAIGN#new2'),
    ]);

    await screen.findByText('Springfield Pack');
    await selectProfileAndCampaign();
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: /Join Campaign/i }));
    expect(await screen.findByText(/already bound to another unit campaign/i)).toBeInTheDocument();

    // The creation is a transition: the stale CONFLICT-style error must clear so
    // the replacement campaign joins coherently.
    await user.click(screen.getByRole('button', { name: /Create New Campaign/i }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Create Campaign' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() =>
      expect(screen.queryByText(/already bound to another unit campaign/i)).not.toBeInTheDocument(),
    );

    // Join is enabled for the replacement and completes.
    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);
    expect(await screen.findByText(/Successfully joined Fall 2026!/i)).toBeInTheDocument();
  });

  test('preserves the just-created campaign when the post-create refresh lags behind the write', async () => {
    const user = userEvent.setup();
    const emptyCampaignsMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [], nextToken: null } },
      },
    };
    const createdCampaign = {
      ...profileCampaign,
      campaignId: 'CAMPAIGN#new1',
      campaignName: 'Fall 2026',
      catalogId: 'CATALOG#cat1',
    };
    const createCampaignMock: MockedResponse = {
      request: {
        query: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: 'PROFILE#p1',
            campaignName: 'Fall 2026',
            campaignYear: 2026,
            catalogId: 'CATALOG#cat1',
          },
        },
      },
      result: { data: { createCampaign: createdCampaign } },
    };
    // The lagging refresh: the list query has not projected the write yet, so the
    // fresh fetch comes back without the just-created campaign.
    const laggingRefreshMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      delay: 80,
      result: {
        data: {
          listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [], nextToken: null },
        },
      },
    };
    const joinNewMock: MockedResponse = {
      request: {
        query: JOIN_UNIT_CAMPAIGN,
        variables: { input: { ...joinInput, campaignId: 'CAMPAIGN#new1' } },
      },
      result: joinSuccessResult('CAMPAIGN#new1'),
    };

    renderPage('/join?code=JOIN123', [
      profilesMock,
      emptySharesMock,
      joinInfoMock,
      emptyCampaignsMock,
      createCampaignMock,
      laggingRefreshMock,
      joinNewMock,
    ]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);
    await user.click(await screen.findByRole('button', { name: /Create Campaign/i }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Create Campaign' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    // Wait past the lagging refresh: the just-created campaign must survive it —
    // present exactly once (no duplicate row), still selected, join unblocked.
    await new Promise((r) => setTimeout(r, 150));
    const campaignCombobox = screen.getByRole('combobox', { name: /^Campaign$/i });
    expect(campaignCombobox).toHaveTextContent('Fall 2026');
    await user.click(campaignCombobox);
    const options = await screen.findAllByRole('option');
    expect(options).toHaveLength(1);
    expect(options[0]).toHaveTextContent('Fall 2026 (2026)');
    await user.click(options[0]);

    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);
    expect(await screen.findByText(/Successfully joined Fall 2026!/i)).toBeInTheDocument();
  });

  // --- FUNC-8: stale join outcome cleared on transitions; Join disabled after success ---

  test('clears the join success message when the join code changes', async () => {
    const user = userEvent.setup();
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, campaignsMock, joinSuccessMock]);

    await screen.findByText('Springfield Pack');
    await selectProfileAndCampaign();
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeEnabled());
    await user.click(screen.getByRole('button', { name: /Join Campaign/i }));
    expect(await screen.findByText(/Successfully joined/i)).toBeInTheDocument();

    // A code edit is a transition: the stale success must clear with it.
    await user.type(screen.getByLabelText(/Join Code/i), 'X');
    await waitFor(() => expect(screen.queryByText(/Successfully joined/i)).not.toBeInTheDocument());
  });

  test('disables Join after a successful join so the selection cannot double-submit', async () => {
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, campaignsMock, joinSuccessMock]);

    await screen.findByText('Springfield Pack');
    await selectProfileAndCampaign();
    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await userEvent.click(joinButton);

    expect(await screen.findByText(/Successfully joined/i)).toBeInTheDocument();
    // The current selection has joined: Join is disabled so a second click cannot
    // mint a fresh idempotency key and pair a conflict with the success alert.
    await waitFor(() => expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled());
  });

  // --- ARCH-1: Retry on campaign-load failure; created campaign survives a failed refetch ---

  test('offers Retry when the campaign list fails to load, and it recovers', async () => {
    const campaignsErrorMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      error: new Error('Campaigns unavailable'),
    };
    const campaignsOkMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: {
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns: [profileCampaign],
            nextToken: null,
          },
        },
      },
    };
    renderPage('/join?code=JOIN123', [profilesMock, emptySharesMock, joinInfoMock, campaignsErrorMock, campaignsOkMock]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);
    expect(await screen.findByText(/Campaigns could not be loaded/i)).toBeInTheDocument();

    // Retry re-issues the load; the campaign list then appears.
    await userEvent.click(screen.getByRole('button', { name: /^Retry$/i }));
    expect(await screen.findByRole('combobox', { name: /^Campaign$/i })).toBeInTheDocument();
  });

  test('keeps the created campaign selected when the post-create refetch fails', async () => {
    const user = userEvent.setup();
    const emptyCampaignsMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      result: {
        data: { listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [], nextToken: null } },
      },
    };
    const createdCampaign = {
      ...profileCampaign,
      campaignId: 'CAMPAIGN#new1',
      campaignName: 'Fall 2026',
      catalogId: 'CATALOG#cat1',
    };
    const createCampaignMock: MockedResponse = {
      request: {
        query: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: 'PROFILE#p1',
            campaignName: 'Fall 2026',
            campaignYear: 2026,
            catalogId: 'CATALOG#cat1',
          },
        },
      },
      result: { data: { createCampaign: createdCampaign } },
    };
    // The background refresh after creation fails; the merged + selected campaign
    // must survive it so the join stays unblocked (the old code cleared the list
    // first, so a failed refetch wiped the campaign the user just made).
    const refetchErrorMock: MockedResponse = {
      request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#p1' } },
      error: new Error('refetch failed'),
    };
    const joinNewMock: MockedResponse = {
      request: {
        query: JOIN_UNIT_CAMPAIGN,
        variables: { input: { ...joinInput, campaignId: 'CAMPAIGN#new1' } },
      },
      result: {
        data: {
          joinUnitCampaign: {
            __typename: 'UnitCampaignMembership',
            unitCampaignId: 'UNITCAMPAIGN#uc1',
            unitId: 'UNIT#u1',
            profileId: 'PROFILE#p1',
            campaignId: 'CAMPAIGN#new1',
            sellerName: 'Scout Alpha',
            campaignName: 'Fall 2026',
            status: 'ACTIVE',
            joinedByAccountId: 'acct-1',
            joinedAt: TIMESTAMP,
            version: 1,
          },
        },
      },
    };

    renderPage('/join?code=JOIN123', [
      profilesMock,
      emptySharesMock,
      joinInfoMock,
      emptyCampaignsMock,
      createCampaignMock,
      refetchErrorMock,
      joinNewMock,
    ]);

    await screen.findByText('Springfield Pack');
    await selectProfile(/Scout Alpha/i);
    await user.click(await screen.findByRole('button', { name: /Create Campaign/i }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Create Campaign' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await user.click(joinButton);
    expect(await screen.findByText(/Successfully joined/i)).toBeInTheDocument();
  });
});
