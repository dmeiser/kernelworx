/**
 * AcceptInvitePage tests
 *
 * Two layers:
 * 1. Pure-helper unit tests — every exported helper's branches, including the
 *    defensive ones (empty error messages, junk mode params) that are hard to
 *    reach through the component alone.
 * 2. Component tests through MockedProvider + MemoryRouter — default profile
 *    mode, :code path-segment pre-fill, the legacy ?mode=/?code= redirect into
 *    the canonical path, :mode=unit pre-selection, the three-way mode toggle
 *    (incl. the exclusive-deselect null guard, the clean-path navigation it
 *    performs — carrying a typed code across toggles — and error/success
 *    clearing), the profile-invite success +
 *    /scouts redirect, error paths for both invite kinds, the empty-code
 *    submit guard, the unmount redirect cleanup, and the Unit Campaign Invite
 *    mode — which renders the shared join workflow (the same component /join
 *    uses) and completes the one-click join end-to-end through MockedProvider,
 *    with no seller-campaign setup UI.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route, Link, useLocation } from 'react-router-dom';

// Fixed idempotency key so the unit mutation mock can match variables exactly.
const mockCreateIdempotencyKey = vi.fn(() => 'unit-test-idempotency-key');
// Mock navigate — records every call AND performs the real navigation, so the
// mode-toggle tests prove the clean /accept-invite/:mode path actually routes
// (and the scheduled-redirect tests still assert the exact navigate arguments).
const mockNavigate = vi.fn();

vi.mock('../src/lib/idempotency', () => ({
  createIdempotencyKey: () => mockCreateIdempotencyKey(),
}));

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => {
      const navigate = actual.useNavigate();
      return (to: unknown, options?: unknown) => {
        // Record the arguments exactly as the component passes them, so
        // one-arg calls stay one-arg and { replace: true } calls stay two-arg.
        if (options === undefined) {
          mockNavigate(to);
        } else {
          mockNavigate(to, options);
        }
        return navigate(to as string, options as { replace?: boolean } | undefined);
      };
    },
  };
});

import {
  AcceptInvitePage,
  normalizeCodeParam,
  resolveInviteMode,
  buildAcceptInvitePath,
  getInviteCopy,
  getInviteHelpText,
  isModeLoading,
  buildSuccessMessage,
  buildUnitSuccessMessage,
  buildUnitRedirectPath,
  getRedeemErrorMessage,
  isCodeEmpty,
  isInputDisabled,
  isSubmitDisabled,
  getSubmitButtonText,
} from '../src/pages/AcceptInvitePage';
import { REDEEM_PROFILE_INVITE, LIST_MY_PROFILES, LIST_MY_SHARES } from '../src/lib/graphql';
import { REDEEM_UNIT_INVITE, UNIT_CAMPAIGN_JOIN_INFO, JOIN_UNIT_CAMPAIGN } from '../src/lib/unitGraphql';

const TIMESTAMP = '2026-01-01T00:00:00Z';

const profileInviteCode = 'SHARE123';
const unitInviteCode = 'UNIT123456789012';

const profileSuccessMock: MockedResponse = {
  request: { query: REDEEM_PROFILE_INVITE, variables: { input: { inviteCode: profileInviteCode } } },
  result: {
    data: {
      redeemProfileInvite: {
        __typename: 'Share',
        shareId: 'SHARE#s1',
        profileId: 'PROFILE#p1',
        targetAccountId: 'acct-1',
        permissions: ['READ', 'WRITE'],
        createdAt: TIMESTAMP,
        createdByAccountId: 'acct-2',
      },
    },
  },
};

const profileErrorMock: MockedResponse = {
  request: { query: REDEEM_PROFILE_INVITE, variables: { input: { inviteCode: profileInviteCode } } },
  error: new Error('Invite code is invalid'),
};

const unitInviteInput = {
  inviteCode: unitInviteCode,
  idempotencyKey: 'unit-test-idempotency-key',
};

const unitErrorMock: MockedResponse = {
  request: { query: REDEEM_UNIT_INVITE, variables: { input: unitInviteInput } },
  error: new Error('Unit invite rejected'),
};

// The unit-invite success fixture below drives the un-skipped unit success
// test; src/lib/unitGraphql.ts interpolates ${UNIT_ACCESS_GRANT_FRAGMENT} into
// REDEEM_UNIT_INVITE, so the cache writer resolves the fragment normally.
const unitSuccessMock: MockedResponse = {
  request: { query: REDEEM_UNIT_INVITE, variables: { input: unitInviteInput } },
  result: {
    data: {
      redeemUnitInvite: {
        __typename: 'UnitAccessGrant',
        unitId: 'UNIT#u1',
        accountId: 'acct-1',
        role: 'UNIT_ADMIN',
        email: 'admin@kernelworx.test',
        displayName: 'Unit Admin',
        createdByAccountId: 'acct-2',
        createdAt: TIMESTAMP,
      },
    },
  },
};

const renderPage = (initialEntry: string, mocks: MockedResponse[]) =>
  render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/accept-invite" element={<AcceptInvitePage />} />
          <Route path="/accept-invite/:mode" element={<AcceptInvitePage />} />
          <Route path="/accept-invite/:mode/:code" element={<AcceptInvitePage />} />
        </Routes>
        <LocationProbe />
      </MemoryRouter>
    </MockedProvider>,
  );

/** Renders the current path+search so the legacy query redirect is assertable. */
const LocationProbe = () => {
  const location = useLocation();
  return <div data-testid="location-path">{`${location.pathname}${location.search}`}</div>;
};

const getInviteCodeInput = () => screen.getByLabelText(/Invite Code/i) as HTMLInputElement;

// ---------------------------------------------------------------------------
// Unit Campaign Invite mode fixtures — the embedded join workflow drives the
// same documents /join uses (UNIT_CAMPAIGN_JOIN_INFO lookup, LIST_MY_PROFILES +
// LIST_MY_SHARES profile load, JOIN_UNIT_CAMPAIGN — the one-click join input
// carries no campaignId).
// ---------------------------------------------------------------------------

const joinCampaignInfo = {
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

const ownedSellerProfile = {
  __typename: 'SellerProfile' as const,
  profileId: 'PROFILE#p1',
  sellerName: 'Scout Alpha',
  ownerAccountId: 'acct-1',
  createdAt: TIMESTAMP,
  updatedAt: TIMESTAMP,
  isOwner: true,
  permissions: [],
  latestCampaign: null,
};

const joinProfilesMock: MockedResponse = {
  request: { query: LIST_MY_PROFILES },
  result: { data: { listMyProfiles: { profiles: [ownedSellerProfile], nextToken: null } } },
};

const joinSharesMock: MockedResponse = {
  request: { query: LIST_MY_SHARES },
  result: { data: { listMyShares: [] } },
};

const joinInfoMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_JOIN_INFO, variables: { joinCode: 'JOIN123' } },
  result: { data: { unitCampaignJoinInfo: joinCampaignInfo } },
};

const joinSuccessMock: MockedResponse = {
  request: {
    query: JOIN_UNIT_CAMPAIGN,
    variables: {
      input: {
        joinCode: 'JOIN123',
        profileId: 'PROFILE#p1',
        idempotencyKey: 'unit-test-idempotency-key',
      },
    },
  },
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

// Picks an option in the embedded workflow's Scout Profile combobox.
const pickWorkflowOption = async (comboboxName: RegExp, optionName: RegExp) => {
  await userEvent.click(await screen.findByRole('combobox', { name: comboboxName }));
  await userEvent.click(await screen.findByRole('option', { name: optionName }));
};

describe('AcceptInvitePage helpers', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('normalizeCodeParam trims whitespace and converts to uppercase', () => {
    expect(normalizeCodeParam('  ab12cd  ')).toBe('AB12CD');
    expect(normalizeCodeParam(null)).toBe('');
  });

  test('resolveInviteMode resolves the documented modes and defaults everything else to the profile flow', () => {
    expect(resolveInviteMode('unit')).toBe('unit');
    expect(resolveInviteMode('unit-campaign')).toBe('unit-campaign');
    expect(resolveInviteMode('profile')).toBe('profile');
    expect(resolveInviteMode(null)).toBe('profile');
    expect(resolveInviteMode(undefined)).toBe('profile');
    expect(resolveInviteMode('junk')).toBe('profile');
    // The camelCase spelling is not a documented mode; it must not silently join.
    expect(resolveInviteMode('unitCampaign')).toBe('profile');
  });

  test('buildAcceptInvitePath builds the clean path for every mode/code combination', () => {
    // The bare form covers the default profile mode with no code; any code
    // rides the explicit :mode segment so it is never mistaken for a mode.
    expect(buildAcceptInvitePath('profile', '')).toBe('/accept-invite');
    expect(buildAcceptInvitePath('profile', profileInviteCode)).toBe(`/accept-invite/profile/${profileInviteCode}`);
    expect(buildAcceptInvitePath('unit', '')).toBe('/accept-invite/unit');
    expect(buildAcceptInvitePath('unit', unitInviteCode)).toBe(`/accept-invite/unit/${unitInviteCode}`);
    expect(buildAcceptInvitePath('unit-campaign', 'JOIN123')).toBe('/accept-invite/unit-campaign/JOIN123');
    // A code with URL-significant characters is percent-encoded into the segment.
    expect(buildAcceptInvitePath('profile', 'A B#1')).toBe('/accept-invite/profile/A%20B%231');
  });

  test('getInviteCopy swaps the header copy per mode', () => {
    expect(getInviteCopy('profile')).toEqual({
      title: 'Accept Scout Profile Invite',
      subtitle: 'Enter the invite code you received to gain access to a Scout Profile',
    });
    expect(getInviteCopy('unit')).toEqual({
      title: 'Accept Unit Admin Invite',
      subtitle: 'Enter the 16-character invite code your unit administrator shared',
    });
    expect(getInviteCopy('unit-campaign')).toEqual({
      title: 'Accept Unit Campaign Invite',
      subtitle: 'Enter the join code your unit administrator shared for the campaign, or scan its join QR code',
    });
  });

  test('getInviteHelpText swaps the missing-code guidance per mode', () => {
    expect(getInviteHelpText('profile')).toBe(
      'Ask the profile owner to send you one, or ask them to share the profile directly with your email address.',
    );
    expect(getInviteHelpText('unit')).toBe('Ask a Unit Admin of the scout unit to send you one.');
    expect(getInviteHelpText('unit-campaign')).toBe(
      "Ask a Unit Admin for the campaign's join code, or scan the campaign's join QR code.",
    );
  });

  test('isModeLoading only watches the mutation the current mode drives', () => {
    expect(isModeLoading('profile', true, false)).toBe(true);
    expect(isModeLoading('profile', false, true)).toBe(false);
    expect(isModeLoading('unit', true, false)).toBe(false);
    expect(isModeLoading('unit', false, true)).toBe(true);
    // The unit-campaign mode runs its own workflow; no page-level spinner.
    expect(isModeLoading('unit-campaign', true, true)).toBe(false);
  });

  test('buildSuccessMessage lists the granted permissions', () => {
    expect(buildSuccessMessage(['READ', 'WRITE'])).toBe('Successfully accepted! You now have READ and WRITE access.');
    expect(buildSuccessMessage(['WRITE'])).toBe('Successfully accepted! You now have WRITE access.');
  });

  test('buildUnitSuccessMessage and buildUnitRedirectPath', () => {
    expect(buildUnitSuccessMessage()).toBe('Successfully accepted! You are now a Unit Admin.');
    expect(buildUnitRedirectPath('UNIT#u1')).toBe('/units/UNIT#u1');
  });

  test('getRedeemErrorMessage falls back when the message is empty', () => {
    expect(getRedeemErrorMessage(new Error('boom'))).toBe('boom');
    expect(getRedeemErrorMessage(new Error(''))).toBe('Failed to accept invite. Please check the code and try again.');
  });

  test('isCodeEmpty sees through whitespace', () => {
    expect(isCodeEmpty('')).toBe(true);
    expect(isCodeEmpty('   ')).toBe(true);
    expect(isCodeEmpty(profileInviteCode)).toBe(false);
  });

  test('isInputDisabled locks the field while loading or after success', () => {
    expect(isInputDisabled(false, false)).toBe(false);
    expect(isInputDisabled(true, false)).toBe(true);
    expect(isInputDisabled(false, true)).toBe(true);
  });

  test('isSubmitDisabled waits for idle state, a code, and no success', () => {
    expect(isSubmitDisabled(false, profileInviteCode, false)).toBe(false);
    expect(isSubmitDisabled(true, profileInviteCode, false)).toBe(true);
    expect(isSubmitDisabled(false, '', false)).toBe(true);
    expect(isSubmitDisabled(false, profileInviteCode, true)).toBe(true);
  });

  test('getSubmitButtonText reflects the in-flight state', () => {
    expect(getSubmitButtonText(false)).toBe('Accept Invite');
    expect(getSubmitButtonText(true)).toBe('Accepting...');
  });
});

describe('AcceptInvitePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('defaults to the Scout Share Invite mode with the submit button disabled', async () => {
    const user = userEvent.setup();
    renderPage('/accept-invite', []);

    expect(await screen.findByRole('heading', { name: 'Accept Scout Profile Invite' })).toBeInTheDocument();

    const profileToggle = screen.getByRole('button', { name: 'Scout Share Invite' });
    const unitToggle = screen.getByRole('button', { name: 'Unit Admin Invite' });
    const unitCampaignToggle = screen.getByRole('button', { name: 'Unit Campaign Invite' });
    expect(profileToggle).toHaveAttribute('aria-pressed', 'true');
    expect(unitToggle).toHaveAttribute('aria-pressed', 'false');
    expect(unitCampaignToggle).toHaveAttribute('aria-pressed', 'false');

    // No code entered yet: the submit button stays disabled.
    expect(screen.getByRole('button', { name: 'Accept Invite' })).toBeDisabled();

    await user.type(getInviteCodeInput(), profileInviteCode);
    expect(screen.getByRole('button', { name: 'Accept Invite' })).toBeEnabled();
  });

  test('unit mode keeps the submit button disabled until a code is typed', async () => {
    const user = userEvent.setup();
    renderPage('/accept-invite/unit', []);

    await screen.findByRole('heading', { name: 'Accept Unit Admin Invite' });
    const submitButton = screen.getByRole('button', { name: 'Accept Invite' });
    // The e2e proof contract: the button is disabled for an empty code (the
    // isSubmitDisabled guard — an empty-code submit must never be one click
    // away) and becomes actionable once a code exists. Pinning the transition
    // here makes a future "always enabled" / "never enabled" regression fail
    // at the unit level, not only in the browser.
    expect(submitButton).toBeDisabled();

    await user.type(getInviteCodeInput(), unitInviteCode);
    expect(submitButton).toBeEnabled();
  });

  test('pre-fills the invite code from the :code path segment', async () => {
    renderPage(`/accept-invite/profile/${profileInviteCode}`, []);

    expect(getInviteCodeInput().value).toBe(profileInviteCode);
    expect(screen.getByRole('button', { name: 'Accept Invite' })).toBeEnabled();
  });

  test('legacy ?mode= and ?code= links redirect silently into the canonical path', async () => {
    // Links printed before the clean-URL rollout carry ?mode=/?code=; the page
    // replaces the entry with the canonical path (zero query strings) and the
    // mode/code arrive exactly as before.
    renderPage(`/accept-invite?mode=unit&code=${unitInviteCode}`, []);

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(`/accept-invite/unit/${unitInviteCode}`);
    });
    expect(screen.getByRole('heading', { name: 'Accept Unit Admin Invite' })).toBeInTheDocument();
    expect(getInviteCodeInput().value).toBe(unitInviteCode);
    expect(screen.getByRole('button', { name: 'Unit Admin Invite' })).toHaveAttribute('aria-pressed', 'true');
  });

  test('a legacy code-only link redirects to the explicit profile-mode path', async () => {
    // Without a mode segment, a code must never land on /accept-invite/:code
    // (the code would be misread as a mode): the redirect names the default
    // profile mode explicitly.
    renderPage(`/accept-invite?code=${profileInviteCode}`, []);

    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent(`/accept-invite/profile/${profileInviteCode}`);
    });
    expect(screen.getByRole('heading', { name: 'Accept Scout Profile Invite' })).toBeInTheDocument();
    expect(getInviteCodeInput().value).toBe(profileInviteCode);
  });

  test('redeems a profile invite, shows the permissions message, clears the code, and redirects to /scouts', async () => {
    const user = userEvent.setup();
    renderPage('/accept-invite', [profileSuccessMock]);

    await user.type(getInviteCodeInput(), profileInviteCode);
    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    expect(
      await screen.findByText('Successfully accepted! You now have READ and WRITE access.'),
    ).toBeInTheDocument();
    // The field is cleared and locked after the success.
    expect(getInviteCodeInput().value).toBe('');

    // The redirect rides a 2000ms timeout; real timers + a generous waitFor.
    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/scouts'), { timeout: 3500 });
  });

  test('surfaces a profile invite error through the error alert', async () => {
    const user = userEvent.setup();
    renderPage('/accept-invite', [profileErrorMock]);

    await user.type(getInviteCodeInput(), profileInviteCode);
    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    expect(await screen.findByText('Invite code is invalid')).toBeInTheDocument();
  });

  test('blocks an empty-code submit with a validation error', () => {
    const { container } = renderPage('/accept-invite', []);

    // The submit button is disabled for an empty code, but the form itself can
    // still be submitted — the guard must catch that path.
    fireEvent.submit(container.querySelector('form')!);

    expect(screen.getByText('Please enter an invite code')).toBeInTheDocument();
  });

  test('toggles between invite kinds via the clean path, clearing errors, and ignores the exclusive deselect', async () => {
    const user = userEvent.setup();
    renderPage('/accept-invite', []);

    // Generate an error first so the mode change has something to clear.
    fireEvent.submit(screen.getByRole('button', { name: 'Accept Invite' }).closest('form')!);
    expect(await screen.findByText('Please enter an invite code')).toBeInTheDocument();

    // Clicking the ALREADY-SELECTED toggle in an exclusive group fires
    // onChange with null — the guard must keep the current mode and error.
    await user.click(screen.getByRole('button', { name: 'Scout Share Invite' }));
    expect(screen.getByRole('heading', { name: 'Accept Scout Profile Invite' })).toBeInTheDocument();
    expect(screen.getByText('Please enter an invite code')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Scout Share Invite' })).toHaveAttribute('aria-pressed', 'true');

    // Switching to the unit flow swaps the copy and clears the stale error.
    await user.click(screen.getByRole('button', { name: 'Unit Admin Invite' }));
    // The selected mode lives in the path, so a hard refresh preserves it.
    expect(mockNavigate).toHaveBeenCalledWith('/accept-invite/unit', { replace: true });
    expect(screen.getByRole('heading', { name: 'Accept Unit Admin Invite' })).toBeInTheDocument();
    expect(screen.getByText('Ask a Unit Admin of the scout unit to send you one.')).toBeInTheDocument();
    expect(screen.queryByText('Please enter an invite code')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Unit Admin Invite' })).toHaveAttribute('aria-pressed', 'true');
  });

  test('preserves a typed code across mode toggles in both the URL and the input', async () => {
    const user = userEvent.setup();
    renderPage('/accept-invite', []);

    // Surrounding whitespace must be trimmed off when the code rides the path.
    await user.type(getInviteCodeInput(), '  share123  ');
    expect(getInviteCodeInput().value).toBe('  SHARE123  ');

    await user.click(screen.getByRole('button', { name: 'Unit Admin Invite' }));

    // The trimmed code rides the new mode's path segment.
    expect(mockNavigate).toHaveBeenCalledWith('/accept-invite/unit/SHARE123', { replace: true });
    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent('/accept-invite/unit/SHARE123');
    });
    expect(await screen.findByRole('heading', { name: 'Accept Unit Admin Invite' })).toBeInTheDocument();
    // The field keeps the normalized code instead of being cleared.
    expect(getInviteCodeInput().value).toBe('SHARE123');

    // Toggling back to profile mode carries the code along too.
    await user.click(screen.getByRole('button', { name: 'Scout Share Invite' }));
    expect(mockNavigate).toHaveBeenCalledWith('/accept-invite/profile/SHARE123', { replace: true });
    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent('/accept-invite/profile/SHARE123');
    });
    expect(getInviteCodeInput().value).toBe('SHARE123');
  });

  test('navigates to the bare mode path when toggling with a whitespace-only code', async () => {
    const user = userEvent.setup();
    renderPage('/accept-invite', []);

    await user.type(getInviteCodeInput(), '   ');
    await user.click(screen.getByRole('button', { name: 'Unit Admin Invite' }));

    // An empty/whitespace code never rides the path: the toggle lands on
    // /accept-invite/<mode> with no code segment, and the field clears.
    expect(mockNavigate).toHaveBeenCalledWith('/accept-invite/unit', { replace: true });
    await waitFor(() => {
      expect(screen.getByTestId('location-path')).toHaveTextContent('/accept-invite/unit');
      expect(getInviteCodeInput().value).toBe('');
    });
  });

  test('pre-selects the unit flow and pre-fills the code from the path segments', async () => {
    renderPage(`/accept-invite/unit/${unitInviteCode}`, []);

    expect(screen.getByRole('heading', { name: 'Accept Unit Admin Invite' })).toBeInTheDocument();
    expect(getInviteCodeInput().value).toBe(unitInviteCode);
    expect(screen.getByRole('button', { name: 'Unit Admin Invite' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Scout Share Invite' })).toHaveAttribute('aria-pressed', 'false');
  });

  test('surfaces a unit invite error and sends the idempotency key', async () => {
    const user = userEvent.setup();
    renderPage(`/accept-invite/unit/${unitInviteCode}`, [unitErrorMock]);

    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    expect(await screen.findByText('Unit invite rejected')).toBeInTheDocument();
    // Exact-variable mock match proves inviteCode AND the idempotency key landed.
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
  });

  test('redeems a unit invite, shows the Unit Admin message, and redirects to the unit page', async () => {
    const user = userEvent.setup();
    renderPage(`/accept-invite/unit/${unitInviteCode}`, [unitSuccessMock]);

    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    expect(await screen.findByText('Successfully accepted! You are now a Unit Admin.')).toBeInTheDocument();
    expect(getInviteCodeInput().value).toBe('');

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/units/UNIT#u1'), { timeout: 3500 });
  });

  test('syncs mode and normalized code when the path params change', async () => {
    const user = userEvent.setup();
    render(
      <MockedProvider mocks={[]}>
        <MemoryRouter initialEntries={['/accept-invite/profile/abc123']}>
          <Link to="/accept-invite/unit/%20unit999999999999%20">Switch to Unit</Link>
          <Routes>
            <Route path="/accept-invite" element={<AcceptInvitePage />} />
            <Route path="/accept-invite/:mode" element={<AcceptInvitePage />} />
            <Route path="/accept-invite/:mode/:code" element={<AcceptInvitePage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    expect(getInviteCodeInput().value).toBe('ABC123');
    expect(screen.getByRole('heading', { name: 'Accept Scout Profile Invite' })).toBeInTheDocument();

    await user.click(screen.getByRole('link', { name: 'Switch to Unit' }));

    expect(await screen.findByRole('heading', { name: 'Accept Unit Admin Invite' })).toBeInTheDocument();
    expect(getInviteCodeInput().value).toBe('UNIT999999999999');
  });

  test('reuses one idempotencyKey across retries of the same unit invite and rotates on code change', async () => {
    const user = userEvent.setup();
    const capturedKeys: string[] = [];
    let counter = 0;
    mockCreateIdempotencyKey.mockImplementation(() => `unit-key-${++counter}`);

    const makeCaptureErrorMock = (): MockedResponse => ({
      request: {
        query: REDEEM_UNIT_INVITE,
        variables: (vars: { input: { idempotencyKey: string } }) => {
          capturedKeys.push(vars.input.idempotencyKey);
          return true;
        },
      },
      error: new Error('Unit invite rejected'),
    });

    renderPage(`/accept-invite/unit/${unitInviteCode}`, [
      makeCaptureErrorMock(),
      makeCaptureErrorMock(),
      makeCaptureErrorMock(),
    ]);

    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));
    expect(await screen.findByText('Unit invite rejected')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));
    await waitFor(() => expect(capturedKeys).toHaveLength(2));
    expect(capturedKeys[0]).toBe('unit-key-1');
    expect(capturedKeys[1]).toBe('unit-key-1');
    await waitFor(() => expect(getInviteCodeInput()).toBeEnabled());

    await user.clear(getInviteCodeInput());
    await user.type(getInviteCodeInput(), 'UNIT999999999999');
    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));
    await waitFor(() => expect(capturedKeys).toHaveLength(3));
    expect(capturedKeys[2]).toBe('unit-key-2');
    mockCreateIdempotencyKey.mockImplementation(() => 'unit-test-idempotency-key');
  });

  test('cancels the pending redirect when the page unmounts before it fires', async () => {
    const user = userEvent.setup();
    const { unmount } = renderPage('/accept-invite', [profileSuccessMock]);

    await user.type(getInviteCodeInput(), profileInviteCode);
    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    // Success is up before the 2000ms redirect timeout fires; unmount first.
    await screen.findByText('Successfully accepted! You now have READ and WRITE access.');
    unmount();

    // Real timers: wait past the redirect window and prove nothing navigated.
    await new Promise((resolve) => setTimeout(resolve, 2300));
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  test('pre-selects the Unit Campaign Invite mode from the path segments and auto-looks-up the join code', async () => {
    renderPage('/accept-invite/unit-campaign/JOIN123', [joinProfilesMock, joinSharesMock, joinInfoMock]);

    expect(await screen.findByRole('heading', { name: 'Accept Unit Campaign Invite' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Unit Campaign Invite' })).toHaveAttribute('aria-pressed', 'true');

    // The join workflow replaces the invite-code form entirely.
    expect(screen.queryByLabelText(/Invite Code/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Accept Invite' })).not.toBeInTheDocument();
    const joinCodeInput = screen.getByLabelText(/Join Code/i) as HTMLInputElement;
    expect(joinCodeInput.value).toBe('JOIN123');

    // The prefilled code looked itself up on mount.
    expect(await screen.findByText('Springfield Pack')).toBeInTheDocument();
    expect(screen.getByText('Status: Active')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Join Campaign/i })).toBeDisabled();
  });

  test('completes the one-click unit campaign join from the Accept Invite page with the idempotency key', async () => {
    renderPage('/accept-invite/unit-campaign/JOIN123', [
      joinProfilesMock,
      joinSharesMock,
      joinInfoMock,
      joinSuccessMock,
    ]);

    await screen.findByText('Springfield Pack');
    // The one-click path: pick the profile, click Join. No campaign step, no
    // create-campaign prompt — the server provisions or selects the campaign.
    await pickWorkflowOption(/Scout Profile/i, /Scout Alpha \(Owner\)/i);
    expect(screen.queryByRole('combobox', { name: /^Campaign$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Create Campaign/i })).not.toBeInTheDocument();

    const joinButton = await screen.findByRole('button', { name: /Join Campaign/i });
    await waitFor(() => expect(joinButton).toBeEnabled());
    await userEvent.click(joinButton);

    expect(await screen.findByText('Successfully joined Fall 2026!')).toBeInTheDocument();
    // The exact-variable mock match proves the join carried the looked-up code,
    // the profile, and the idempotency key — and no campaignId.
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
  });

  test('switches to the Unit Campaign Invite mode from the toggle and shows the join workflow', async () => {
    renderPage('/accept-invite', [joinProfilesMock, joinSharesMock]);

    expect(screen.getByRole('heading', { name: 'Accept Scout Profile Invite' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Unit Campaign Invite' }));
    // The selected mode lives in the path, so a hard refresh preserves it.
    expect(mockNavigate).toHaveBeenCalledWith('/accept-invite/unit-campaign', { replace: true });

    expect(await screen.findByRole('heading', { name: 'Accept Unit Campaign Invite' })).toBeInTheDocument();
    expect(screen.getByLabelText(/Join Code/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Invite Code/i)).not.toBeInTheDocument();
    expect(screen.getByText("Ask a Unit Admin for the campaign's join code, or scan the campaign's join QR code.")).toBeInTheDocument();
  });
});
