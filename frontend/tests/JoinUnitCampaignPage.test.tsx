/**
 * JoinUnitCampaignPage tests
 *
 * Two layers:
 * 1. Pure-helper unit tests — every exported helper's branches, including the
 *    defensive ones (non-Error values, missing catalogs, empty responses) that
 *    are hard to reach through the component alone.
 * 2. Component tests through MockedProvider + MemoryRouter — auto-lookup via
 *    ?code=, manual lookup, not-found/inactive/error lookups, read-only
 *    profile filtering, the full join flow with an exact idempotency-key
 *    assertion, and the join/profiles/campaigns error paths.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route, Link } from 'react-router-dom';

// Fixed idempotency key so the join mutation mock can match variables exactly.
const mockCreateIdempotencyKey = vi.fn(() => 'test-idempotency-key');
const mockNavigate = vi.fn();

vi.mock('../src/lib/idempotency', () => ({
  createIdempotencyKey: () => mockCreateIdempotencyKey(),
}));

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => mockNavigate };
});

import { CombinedGraphQLErrors } from '@apollo/client/errors';
import {
  JoinUnitCampaignPage,
  trimCode,
  isCodeEmpty,
  getErrorMessage,
  canJoinWithProfile,
  accessibleProfiles,
  mergeProfiles,
  resolveLookupOutcome,
  hasActiveCampaign,
  isSelectionReady,
  isJoinDisabled,
  isLookupDisabled,
  describeUnitLine,
  describeCampaignLine,
  describeProfileOption,
  describeCampaignOption,
  describeStatusLine,
  getLookupButtonText,
  getLookupIcon,
  getJoinButtonText,
  getJoinIcon,
  extractCampaigns,
  buildJoinSuccessMessage,
  normalizeCatalogId,
  isCampaignCatalogMatch,
  hasNoMatchingCampaigns,
  noMatchingCatalogMessage,
  selectedCampaignMatchesCatalog,
  type JoinInfo,
} from '../src/pages/JoinUnitCampaignPage';
import { LIST_MY_PROFILES, LIST_MY_SHARES, LIST_CAMPAIGNS_BY_PROFILE } from '../src/lib/graphql';
import { UNIT_CAMPAIGN_JOIN_INFO, JOIN_UNIT_CAMPAIGN } from '../src/lib/unitGraphql';
import type { GqlListCampaignsByProfileQuery } from '../src/types/graphql-generated';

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

describe('JoinUnitCampaignPage helpers', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('trimCode trims whitespace and isCodeEmpty sees through it', () => {
    expect(trimCode('  JOIN123  ')).toBe('JOIN123');
    expect(isCodeEmpty('   ')).toBe(true);
    expect(isCodeEmpty('JOIN123')).toBe(false);
  });

  test('getErrorMessage prefers the message, falls back for empty messages and non-Errors', () => {
    expect(getErrorMessage(new Error('boom'), 'fallback')).toBe('boom');
    expect(getErrorMessage(new Error(''), 'fallback')).toBe('fallback');
    expect(getErrorMessage('not-an-error', 'fallback')).toBe('fallback');
  });

  test('canJoinWithProfile keeps owners and WRITE shares, drops read-only', () => {
    expect(canJoinWithProfile(ownedProfile)).toBe(true);
    expect(canJoinWithProfile(writeSharedProfile)).toBe(true);
    expect(canJoinWithProfile(readOnlyProfile)).toBe(false);
    expect(canJoinWithProfile({ ...readOnlyProfile, permissions: undefined })).toBe(false);
  });

  test('accessibleProfiles filters out read-only shares', () => {
    const accessible = accessibleProfiles([ownedProfile, writeSharedProfile, readOnlyProfile]);
    expect(accessible).toHaveLength(2);
    expect(accessible.map((p) => p.sellerName)).toEqual(['Scout Alpha', 'Scout Beta']);
  });

  test('mergeProfiles combines owned and shared profiles and gives owned precedence', () => {
    const merged = mergeProfiles([ownedProfile], [
      {
        __typename: 'SharedProfile',
        profileId: ownedProfile.profileId,
        ownerAccountId: 'other',
        sellerName: 'Duplicate Shared Name',
        createdAt: TIMESTAMP,
        updatedAt: TIMESTAMP,
        isOwner: false,
        permissions: ['READ'],
      },
      {
        __typename: 'SharedProfile',
        profileId: 'PROFILE#s1',
        ownerAccountId: 'acct-9',
        sellerName: 'Shared Write',
        createdAt: TIMESTAMP,
        updatedAt: TIMESTAMP,
        isOwner: false,
        permissions: ['WRITE'],
      },
    ]);
    expect(merged).toHaveLength(2);
    expect(merged[0].sellerName).toBe('Scout Alpha');
    expect(merged[1]).toMatchObject({ profileId: 'PROFILE#s1', isOwner: false });
  });

  test('resolveLookupOutcome surfaces errors, NOT_FOUND errors, not-found data, and found campaigns', () => {
    const errored = resolveLookupOutcome(undefined, new Error('Lookup service unavailable'));
    expect(errored).toEqual({ info: null, message: 'Lookup service unavailable' });

    const notFoundErr = new CombinedGraphQLErrors({
      errors: [{ message: 'Unit campaign not found', extensions: { errorCode: 'NOT_FOUND' } }],
    });
    const notFoundFromErr = resolveLookupOutcome(undefined, notFoundErr);
    expect(notFoundFromErr.info).toBeNull();
    expect(notFoundFromErr.message).toMatch(/couldn't find/i);

    const notFound = resolveLookupOutcome({ unitCampaignJoinInfo: null }, undefined);
    expect(notFound.info).toBeNull();
    expect(notFound.message).toMatch(/couldn't find/i);

    // No data at all (query never ran) also reads as not-found, never a crash.
    const empty = resolveLookupOutcome(undefined, undefined);
    expect(empty.info).toBeNull();

    const found = resolveLookupOutcome({ unitCampaignJoinInfo: baseJoinInfo }, undefined);
    expect(found).toEqual({ info: baseJoinInfo, message: '' });
  });

  test('hasActiveCampaign and isSelectionReady gate the join button', () => {
    expect(hasActiveCampaign(null)).toBe(false);
    expect(hasActiveCampaign(baseJoinInfo)).toBe(true);
    expect(hasActiveCampaign({ ...baseJoinInfo, isActive: false })).toBe(false);

    expect(isSelectionReady(baseJoinInfo, 'p1', 'c1')).toBe(true);
    expect(isSelectionReady(null, 'p1', 'c1')).toBe(false);
    expect(isSelectionReady(baseJoinInfo, '', 'c1')).toBe(false);
    expect(isSelectionReady(baseJoinInfo, 'p1', '')).toBe(false);
    expect(isSelectionReady({ ...baseJoinInfo, isActive: false }, 'p1', 'c1')).toBe(false);
  });

  test('isJoinDisabled waits for idle state and a complete selection', () => {
    expect(isJoinDisabled(false, false, true)).toBe(false);
    expect(isJoinDisabled(true, false, true)).toBe(true);
    expect(isJoinDisabled(false, true, true)).toBe(true);
    expect(isJoinDisabled(false, false, false)).toBe(true);
  });

  test('isLookupDisabled waits for idle state and a non-empty code', () => {
    expect(isLookupDisabled(false, 'JOIN123')).toBe(false);
    expect(isLookupDisabled(true, 'JOIN123')).toBe(true);
    expect(isLookupDisabled(false, '   ')).toBe(true);
  });

  test('describe helpers format the unit, campaign, profile, and status lines', () => {
    expect(describeUnitLine(baseJoinInfo)).toBe('Pack 124 · Springfield, IL');
    expect(describeCampaignLine(baseJoinInfo)).toBe("Fall 2026 (2026) · 2026 Trail's End");
    expect(describeCampaignLine({ ...baseJoinInfo, catalogName: null })).toBe('Fall 2026 (2026)');
    expect(describeProfileOption(ownedProfile)).toBe('Scout Alpha (Owner)');
    expect(describeProfileOption(writeSharedProfile)).toBe('Scout Beta (Shared)');
    expect(describeCampaignOption(profileCampaign)).toBe('Fall Fundraiser (2026)');
    expect(describeStatusLine(baseJoinInfo)).toBe('Status: Active');
    expect(describeStatusLine({ ...baseJoinInfo, isActive: false })).toBe('Status: Inactive');
  });

  test('getLookupIcon and getJoinIcon only spin while in flight', () => {
    expect(getLookupIcon(false)).toBeUndefined();
    expect(getLookupIcon(true)).toBeDefined();
    expect(getJoinIcon(false)).toBeUndefined();
    expect(getJoinIcon(true)).toBeDefined();
  });

  test('button labels reflect the in-flight state', () => {
    expect(getLookupButtonText(false)).toBe('Look Up');
    expect(getLookupButtonText(true)).toBe('Looking Up...');
    expect(getJoinButtonText(false)).toBe('Join Campaign');
    expect(getJoinButtonText(true)).toBe('Joining...');
  });

  test('extractCampaigns tolerates missing responses and returns the list', () => {
    expect(extractCampaigns(undefined)).toEqual([]);
    expect(extractCampaigns(null)).toEqual([]);
    const response: GqlListCampaignsByProfileQuery = {
      __typename: 'Query',
      listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [profileCampaign], nextToken: null },
    };
    expect(extractCampaigns(response)).toEqual([profileCampaign]);
  });

  test('buildJoinSuccessMessage names the campaign when echoed back', () => {
    expect(buildJoinSuccessMessage('Fall 2026')).toBe('Successfully joined Fall 2026!');
    expect(buildJoinSuccessMessage(null)).toBe('Successfully joined the unit campaign!');
    expect(buildJoinSuccessMessage(undefined)).toBe('Successfully joined the unit campaign!');
  });

  test('catalog matching helpers normalize IDs and detect mismatches', () => {
    const otherCatalogCampaign = { ...profileCampaign, catalogId: 'CATALOG#cat-other' };
    const unprefixedMatchCampaign = { ...profileCampaign, catalogId: 'cat1' };

    expect(normalizeCatalogId('cat1')).toBe('CATALOG#cat1');
    expect(normalizeCatalogId('  CATALOG#cat1  ')).toBe('CATALOG#cat1');
    expect(normalizeCatalogId(null)).toBe('');

    expect(isCampaignCatalogMatch(profileCampaign, baseJoinInfo)).toBe(true);
    expect(isCampaignCatalogMatch(unprefixedMatchCampaign, baseJoinInfo)).toBe(true);
    expect(isCampaignCatalogMatch(otherCatalogCampaign, baseJoinInfo)).toBe(false);
    expect(isCampaignCatalogMatch(otherCatalogCampaign, null)).toBe(true);
    expect(isCampaignCatalogMatch(otherCatalogCampaign, { ...baseJoinInfo, catalogId: '' })).toBe(true);

    expect(describeCampaignOption(otherCatalogCampaign, false)).toBe('Fall Fundraiser (2026) (different catalog)');
    expect(hasNoMatchingCampaigns([], baseJoinInfo)).toBe(false);
    expect(hasNoMatchingCampaigns([profileCampaign, otherCatalogCampaign], baseJoinInfo)).toBe(false);
    expect(hasNoMatchingCampaigns([otherCatalogCampaign], baseJoinInfo)).toBe(true);

    expect(noMatchingCatalogMessage(baseJoinInfo)).toContain("2026 Trail's End");
    expect(noMatchingCatalogMessage({ ...baseJoinInfo, catalogName: null })).toContain('CATALOG#cat1');

    expect(selectedCampaignMatchesCatalog([profileCampaign], profileCampaign.campaignId, baseJoinInfo)).toBe(true);
    expect(selectedCampaignMatchesCatalog([otherCatalogCampaign], otherCatalogCampaign.campaignId, baseJoinInfo)).toBe(false);
    expect(selectedCampaignMatchesCatalog([profileCampaign], 'missing', baseJoinInfo)).toBe(false);
  });
});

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

    fireEvent.click(screen.getByText('View My Scouts'));
    expect(mockNavigate).toHaveBeenCalledWith('/scouts');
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
});
