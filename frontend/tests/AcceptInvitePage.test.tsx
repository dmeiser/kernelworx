/**
 * AcceptInvitePage tests
 *
 * Two layers:
 * 1. Pure-helper unit tests — every exported helper's branches, including the
 *    defensive ones (empty error messages, junk mode params) that are hard to
 *    reach through the component alone.
 * 2. Component tests through MockedProvider + MemoryRouter — default profile
 *    mode, ?code= pre-fill, ?mode=unit pre-selection, the mode toggle (incl.
 *    the exclusive-deselect null guard and error/success clearing), the
 *    profile-invite success + /scouts redirect, error paths for both invite
 *    kinds, the empty-code submit guard, and the unmount redirect cleanup.
 *
 * NOTE: the unit-invite SUCCESS test is skipped — it is blocked by a defect in
 * src/lib/unitGraphql.ts (REDEEM_UNIT_INVITE spreads `...UnitAccessGrantFields`
 * but never interpolates the fragment definition, so Apollo's cache writer
 * throws "No fragment named UnitAccessGrantFields"). That file is off-limits
 * for this slice; the fixtures here are ready to un-skip the moment the lib
 * interpolates its fragments.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { MemoryRouter, Routes, Route, Link } from 'react-router-dom';

// Fixed idempotency key so the unit mutation mock can match variables exactly.
const mockCreateIdempotencyKey = vi.fn(() => 'unit-test-idempotency-key');
const mockNavigate = vi.fn();

vi.mock('../src/lib/idempotency', () => ({
  createIdempotencyKey: () => mockCreateIdempotencyKey(),
}));

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => mockNavigate };
});

import {
  AcceptInvitePage,
  normalizeCodeParam,
  resolveInviteMode,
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
import { REDEEM_PROFILE_INVITE } from '../src/lib/graphql';
import { REDEEM_UNIT_INVITE } from '../src/lib/unitGraphql';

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

// SKIP-BLOCKED fixture: un-skip the unit success test as soon as
// src/lib/unitGraphql.ts interpolates ${UNIT_ACCESS_GRANT_FRAGMENT} into
// REDEEM_UNIT_INVITE (same pattern lib/graphql.ts uses for ${CAMPAIGN_FRAGMENT}).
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
          <Route path="/accept" element={<AcceptInvitePage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );

const getInviteCodeInput = () => screen.getByLabelText(/Invite Code/i) as HTMLInputElement;

describe('AcceptInvitePage helpers', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  test('normalizeCodeParam trims whitespace and converts to uppercase', () => {
    expect(normalizeCodeParam('  ab12cd  ')).toBe('AB12CD');
    expect(normalizeCodeParam(null)).toBe('');
  });

  test('resolveInviteMode defaults everything except an exact "unit" to the profile flow', () => {
    expect(resolveInviteMode('unit')).toBe('unit');
    expect(resolveInviteMode('profile')).toBe('profile');
    expect(resolveInviteMode(null)).toBe('profile');
    expect(resolveInviteMode('junk')).toBe('profile');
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
  });

  test('getInviteHelpText swaps the missing-code guidance per mode', () => {
    expect(getInviteHelpText('profile')).toBe(
      'Ask the profile owner to send you one, or ask them to share the profile directly with your email address.',
    );
    expect(getInviteHelpText('unit')).toBe('Ask a Unit Admin of the scout unit to send you one.');
  });

  test('isModeLoading only watches the mutation the current mode drives', () => {
    expect(isModeLoading('profile', true, false)).toBe(true);
    expect(isModeLoading('profile', false, true)).toBe(false);
    expect(isModeLoading('unit', true, false)).toBe(false);
    expect(isModeLoading('unit', false, true)).toBe(true);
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
    renderPage('/accept', []);

    expect(await screen.findByRole('heading', { name: 'Accept Scout Profile Invite' })).toBeInTheDocument();

    const profileToggle = screen.getByRole('button', { name: 'Scout Share Invite' });
    const unitToggle = screen.getByRole('button', { name: 'Unit Admin Invite' });
    expect(profileToggle).toHaveAttribute('aria-pressed', 'true');
    expect(unitToggle).toHaveAttribute('aria-pressed', 'false');

    // No code entered yet: the submit button stays disabled.
    expect(screen.getByRole('button', { name: 'Accept Invite' })).toBeDisabled();

    await user.type(getInviteCodeInput(), profileInviteCode);
    expect(screen.getByRole('button', { name: 'Accept Invite' })).toBeEnabled();
  });

  test('pre-fills the invite code from ?code=', async () => {
    renderPage(`/accept?code=${profileInviteCode}`, []);

    expect(getInviteCodeInput().value).toBe(profileInviteCode);
    expect(screen.getByRole('button', { name: 'Accept Invite' })).toBeEnabled();
  });

  test('redeems a profile invite, shows the permissions message, clears the code, and redirects to /scouts', async () => {
    const user = userEvent.setup();
    renderPage('/accept', [profileSuccessMock]);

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
    renderPage('/accept', [profileErrorMock]);

    await user.type(getInviteCodeInput(), profileInviteCode);
    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    expect(await screen.findByText('Invite code is invalid')).toBeInTheDocument();
  });

  test('blocks an empty-code submit with a validation error', () => {
    const { container } = renderPage('/accept', []);

    // The submit button is disabled for an empty code, but the form itself can
    // still be submitted — the guard must catch that path.
    fireEvent.submit(container.querySelector('form')!);

    expect(screen.getByText('Please enter an invite code')).toBeInTheDocument();
  });

  test('toggles between invite kinds, clearing errors, and ignores the exclusive deselect', async () => {
    const user = userEvent.setup();
    renderPage('/accept', []);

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
    expect(screen.getByRole('heading', { name: 'Accept Unit Admin Invite' })).toBeInTheDocument();
    expect(screen.getByText('Ask a Unit Admin of the scout unit to send you one.')).toBeInTheDocument();
    expect(screen.queryByText('Please enter an invite code')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Unit Admin Invite' })).toHaveAttribute('aria-pressed', 'true');
  });

  test('pre-selects the unit flow and pre-fills the code from ?mode=unit&code=', async () => {
    renderPage(`/accept?mode=unit&code=${unitInviteCode}`, []);

    expect(screen.getByRole('heading', { name: 'Accept Unit Admin Invite' })).toBeInTheDocument();
    expect(getInviteCodeInput().value).toBe(unitInviteCode);
    expect(screen.getByRole('button', { name: 'Unit Admin Invite' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Scout Share Invite' })).toHaveAttribute('aria-pressed', 'false');
  });

  test('surfaces a unit invite error and sends the idempotency key', async () => {
    const user = userEvent.setup();
    renderPage(`/accept?mode=unit&code=${unitInviteCode}`, [unitErrorMock]);

    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    expect(await screen.findByText('Unit invite rejected')).toBeInTheDocument();
    // Exact-variable mock match proves inviteCode AND the idempotency key landed.
    expect(mockCreateIdempotencyKey).toHaveBeenCalledTimes(1);
  });

  test('redeems a unit invite, shows the Unit Admin message, and redirects to the unit page', async () => {
    const user = userEvent.setup();
    renderPage(`/accept?mode=unit&code=${unitInviteCode}`, [unitSuccessMock]);

    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    expect(await screen.findByText('Successfully accepted! You are now a Unit Admin.')).toBeInTheDocument();
    expect(getInviteCodeInput().value).toBe('');

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/units/UNIT#u1'), { timeout: 3500 });
  });

  test('syncs mode and normalized code when searchParams change', async () => {
    const user = userEvent.setup();
    render(
      <MockedProvider mocks={[]}>
        <MemoryRouter initialEntries={['/accept?code=abc123']}>
          <Link to="/accept?mode=unit&code=%20unit999999999999%20">Switch to Unit</Link>
          <Routes>
            <Route path="/accept" element={<AcceptInvitePage />} />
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

    renderPage(`/accept?mode=unit&code=${unitInviteCode}`, [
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
    const { unmount } = renderPage('/accept', [profileSuccessMock]);

    await user.type(getInviteCodeInput(), profileInviteCode);
    await user.click(screen.getByRole('button', { name: 'Accept Invite' }));

    // Success is up before the 2000ms redirect timeout fires; unmount first.
    await screen.findByText('Successfully accepted! You now have READ and WRITE access.');
    unmount();

    // Real timers: wait past the redirect window and prove nothing navigated.
    await new Promise((resolve) => setTimeout(resolve, 2300));
    expect(mockNavigate).not.toHaveBeenCalled();
  });
});
