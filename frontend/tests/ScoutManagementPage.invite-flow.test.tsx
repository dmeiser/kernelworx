/**
 * ScoutManagementPage — invite permission flow regression tests.
 *
 * These cover the failure modes behind the "Create a share is broken — I
 * cannot select write and the button is always greyed out" report:
 *
 * 1. The empty-selection dead end: unchecking the only permission silently
 *    disabled *Generate New Invite* with no explanation. The controls must
 *    now explain themselves (hint) and READ/WRITE must toggle independently.
 * 2. The silent mutation failure: a rejected `createProfileInvite` escaped as
 *    an unhandled rejection with only a transient global toast. The failure
 *    must surface inline, keep the selection for retry, and re-enable the
 *    button.
 * 3. The success alert must show both the new code and the permissions the
 *    invite actually carries.
 *
 * Mocking follows tests/ScoutManagementPage.interactions.test.tsx (the shared
 * `@apollo/client/react` mock pattern).
 */

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

const RAW_ID = 'de0b0d9d-653c-41a7-bfad-70527801504c';
const DB_ID = `PROFILE#${RAW_ID}`;

const {
  updateProfileMock,
  deleteProfileMock,
  createInviteMock,
  deleteInviteMock,
  revokeShareMock,
  transferOwnershipMock,
} = vi.hoisted(() => ({
  updateProfileMock: vi.fn().mockResolvedValue({ data: {} }),
  deleteProfileMock: vi.fn().mockResolvedValue({ data: {} }),
  createInviteMock: vi.fn().mockResolvedValue({ data: { createProfileInvite: { inviteCode: 'TESTCODE' } } }),
  deleteInviteMock: vi.fn().mockResolvedValue({ data: {} }),
  revokeShareMock: vi.fn().mockResolvedValue({ data: {} }),
  transferOwnershipMock: vi.fn().mockResolvedValue({ data: {} }),
}));

let testInvites: any[] = [];
let testShares: any[] = [];
let testProfileData: any = {
  profileId: DB_ID,
  sellerName: 'Tom',
  ownerAccountId: 'ACCOUNT#abc',
  createdAt: new Date().toISOString(),
  isOwner: true,
  permissions: ['READ', 'WRITE'],
};
const testMutationLoadings: Record<string, boolean> = {};

vi.mock('@apollo/client/react', async () => {
  const actual = await vi.importActual('@apollo/client/react');

  const getOpName = (query: any): string | undefined =>
    query?.definitions?.find((d: any) => d?.kind === 'OperationDefinition')?.name?.value;

  const mockRefetch = vi.fn().mockResolvedValue(undefined);

  const useQuery = (query: any) => {
    const name = getOpName(query) ?? '';
    if (name === 'GetProfile') {
      return { data: { getProfile: testProfileData }, loading: false, refetch: mockRefetch };
    }
    if (name === 'ListInvitesByProfile') {
      return { data: { listInvitesByProfile: testInvites }, loading: false, refetch: mockRefetch };
    }
    if (name === 'ListSharesByProfile') {
      return { data: { listSharesByProfile: testShares }, loading: false };
    }
    return { data: null, loading: false };
  };

  const mutationHandlers: Record<string, (mockFn: any) => any> = {
    UpdateSellerProfile: updateProfileMock,
    DeleteSellerProfile: deleteProfileMock,
    CreateProfileInvite: createInviteMock,
    DeleteProfileInvite: deleteInviteMock,
    RevokeShare: revokeShareMock,
    TransferProfileOwnership: transferOwnershipMock,
  };

  const useMutation = (mutation: any, opts: any) => {
    const mockFn = mutationHandlers[getOpName(mutation) ?? ''];
    if (!mockFn) {
      return [vi.fn().mockResolvedValue({ data: {} }), { loading: false, data: null }];
    }
    const loading =
      testMutationLoadings[getOpName(mutation) ?? ''] ??
      false;
    return [
      async (optsVars: any) => {
        const res = await mockFn(optsVars);
        opts?.onCompleted?.(res?.data ?? {});
        return res;
      },
      { loading, data: null },
    ];
  };

  return { ...actual, useQuery, useMutation };
});

import { ScoutManagementPage } from '../src/pages/ScoutManagementPage';
import { getSharingErrorMessage } from '../src/pages/ScoutManagementPage';

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={[`/scouts/${encodeURIComponent(RAW_ID)}/manage`]}>
      <Routes>
        <Route path="/scouts/:profileId/manage" element={<ScoutManagementPage />} />
      </Routes>
    </MemoryRouter>,
  );

const readCheckbox = () => screen.findByLabelText('Read (view campaigns and orders)') as Promise<HTMLInputElement>;
const writeCheckbox = () => screen.findByLabelText('Write (edit campaigns and orders)') as Promise<HTMLInputElement>;
const generateButton = () => screen.findByRole('button', { name: /Generate New Invite|Creating/ });

// Unhandled-rejection watchdog: the fix must not let a rejected create/delete
// invite escape the component. Vitest surfaces unhandled rejections on its own,
// but an explicit counter makes the regression intent obvious in this file.
let unhandledRejections: unknown[] = [];
const onUnhandledRejection = (reason: unknown) => {
  unhandledRejections.push(reason);
};

beforeEach(() => {
  testInvites = [];
  testShares = [];
  testProfileData = {
    profileId: DB_ID,
    sellerName: 'Tom',
    ownerAccountId: 'ACCOUNT#abc',
    createdAt: new Date().toISOString(),
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  };
  for (const key of Object.keys(testMutationLoadings)) delete testMutationLoadings[key];
  updateProfileMock.mockClear();
  deleteProfileMock.mockClear();
  createInviteMock.mockClear();
  deleteInviteMock.mockClear();
  revokeShareMock.mockClear();
  transferOwnershipMock.mockClear();
  createInviteMock.mockResolvedValue({ data: { createProfileInvite: { inviteCode: 'TESTCODE' } } });
  deleteInviteMock.mockResolvedValue({ data: {} });
  unhandledRejections = [];
  process.on('unhandledRejection', onUnhandledRejection);
});

afterEach(() => {
  process.off('unhandledRejection', onUnhandledRejection);
});

describe('ScoutManagementPage — invite permission controls', () => {
  it('starts with READ checked, WRITE unchecked, and Generate enabled', async () => {
    renderPage();
    expect((await readCheckbox()).checked).toBe(true);
    expect((await writeCheckbox()).checked).toBe(false);
    await expect(generateButton()).resolves.toBeTruthy();
    expect(await generateButton()).toBeEnabled();
  });

  it('unchecking the last permission disables Generate and shows an explanatory hint', async () => {
    renderPage();
    const user = userEvent.setup();

    // The dead-end state from the bug report: both boxes unchecked, Generate
    // greyed out. It must now explain itself instead of failing silently.
    await user.click(await readCheckbox());

    const create = await generateButton();
    await waitFor(() => expect(create).toBeDisabled());
    expect(screen.getByTestId('invite-permissions-hint')).toBeInTheDocument();
  });

  it('toggles READ and WRITE independently and hides the hint once any permission is selected', async () => {
    renderPage();
    const user = userEvent.setup();

    // Empty selection -> hint visible, Generate disabled (the reported dead end).
    await user.click(await readCheckbox());
    await waitFor(() => expect(screen.getByTestId('invite-permissions-hint')).toBeInTheDocument());
    const createBtn = await generateButton();
    await waitFor(() => expect(createBtn).toBeDisabled());

    // WRITE alone re-enables Generate: READ is not a prerequisite for WRITE.
    await user.click(await writeCheckbox());
    expect((await writeCheckbox()).checked).toBe(true);
    expect((await readCheckbox()).checked).toBe(false);
    expect(await generateButton()).toBeEnabled();
    expect(screen.queryByTestId('invite-permissions-hint')).not.toBeInTheDocument();

    // Re-check READ: both selected again.
    await user.click(await readCheckbox());
    expect((await readCheckbox()).checked).toBe(true);
    expect((await writeCheckbox()).checked).toBe(true);
  });

  it('sends the default READ-only selection to createProfileInvite', async () => {
    renderPage();
    const user = userEvent.setup();

    // No checkbox interaction: the default ['READ'] selection is sent as-is.
    await user.click(await generateButton());

    await waitFor(() => expect(createInviteMock).toHaveBeenCalled());
    expect(createInviteMock).toHaveBeenCalledWith(
      expect.objectContaining({
        variables: expect.objectContaining({
          input: expect.objectContaining({ permissions: ['READ'] }),
        }),
      }),
    );
  });

  it('sends exactly the selected permissions to createProfileInvite (WRITE-only)', async () => {
    renderPage();
    const user = userEvent.setup();

    await user.click(await writeCheckbox()); // READ + WRITE
    await user.click(await readCheckbox()); // WRITE only
    await user.click(await generateButton());

    await waitFor(() => expect(createInviteMock).toHaveBeenCalled());
    expect(createInviteMock).toHaveBeenCalledWith(
      expect.objectContaining({
        variables: expect.objectContaining({
          input: expect.objectContaining({ permissions: ['WRITE'] }),
        }),
      }),
    );
  });

  it('sends READ+WRITE when both permissions are selected', async () => {
    renderPage();
    const user = userEvent.setup();

    await user.click(await writeCheckbox());
    await user.click(await generateButton());

    await waitFor(() => expect(createInviteMock).toHaveBeenCalled());
    expect(createInviteMock).toHaveBeenCalledWith(
      expect.objectContaining({
        variables: expect.objectContaining({
          input: expect.objectContaining({ permissions: ['READ', 'WRITE'] }),
        }),
      }),
    );
  });

  it('shows the new invite code and its permissions in the success alert', async () => {
    createInviteMock.mockResolvedValue({
      data: { createProfileInvite: { inviteCode: 'TESTCODE', permissions: ['READ', 'WRITE'] } },
    });
    renderPage();
    const user = userEvent.setup();

    await user.click(await writeCheckbox());
    await user.click(await generateButton());

    expect(await screen.findByText(/New Invite Code:/i)).toBeInTheDocument();
    expect(screen.getByText('TESTCODE')).toBeInTheDocument();
    // Code and permissions are both visible in the success alert.
    expect(screen.getByRole('alert')).toHaveTextContent('Permissions: READ, WRITE');
  });

  it('shows a visible pending state (Creating... + spinner) while the mutation is in flight', async () => {
    testMutationLoadings.CreateProfileInvite = true;
    renderPage();

    const button = await screen.findByRole('button', { name: /Creating\.\.\./i });
    expect(button).toBeDisabled();
    expect(button.querySelector('[role="progressbar"]')).toBeTruthy();
  });

  it('disables the READ/WRITE checkboxes while the mutation is in flight', async () => {
    // The permissions are already committed to the in-flight request; toggling
    // them mid-flight would leave the UI out of sync with what the server is creating.
    testMutationLoadings.CreateProfileInvite = true;
    renderPage();

    await expect(readCheckbox()).resolves.toBeDisabled();
    await expect(writeCheckbox()).resolves.toBeDisabled();
  });

  it('clears a prior success alert when a later attempt fails', async () => {
    createInviteMock.mockResolvedValue({
      data: { createProfileInvite: { inviteCode: 'TESTCODE', permissions: ['READ'] } },
    });
    renderPage();
    const user = userEvent.setup();

    // First attempt succeeds and shows the success alert with its code.
    await user.click(await generateButton());
    expect(await screen.findByText(/New Invite Code:/i)).toBeInTheDocument();
    expect(screen.getByText('TESTCODE')).toBeInTheDocument();

    // A later attempt fails: the stale success must not linger beside the error.
    createInviteMock.mockRejectedValueOnce(new Error('second attempt failed'));
    await user.click(await generateButton());

    await waitFor(() => expect(screen.getByText(/second attempt failed/i)).toBeInTheDocument());
    expect(screen.queryByText('TESTCODE')).not.toBeInTheDocument();
    expect(screen.queryByText(/New Invite Code:/i)).not.toBeInTheDocument();
  });
});

describe('ScoutManagementPage — invite mutation failure surfacing', () => {
  it('surfaces a mapped inline error when createProfileInvite fails, keeps the selection, and re-enables Generate', async () => {
    createInviteMock.mockRejectedValueOnce({
      errors: [{ message: 'backend said no', extensions: { errorCode: 'INTERNAL_ERROR' } }],
    });
    renderPage();
    const user = userEvent.setup();

    await user.click(await writeCheckbox()); // READ + WRITE selected
    await user.click(await generateButton());

    // Inline, persistent error (not just the transient global toast).
    const alert = await screen.findByRole('alert');
    await waitFor(() => expect(alert).toHaveTextContent('An internal error occurred. Please try again.'));

    // The button is usable again and the selection survived for a retry.
    await waitFor(() => expect(screen.getByRole('button', { name: /Generate New Invite/i })).toBeEnabled());
    expect((await readCheckbox()).checked).toBe(true);
    expect((await writeCheckbox()).checked).toBe(true);

    // No unhandled rejection escaped the component.
    await waitFor(() => expect(unhandledRejections).toHaveLength(0));
  });

  it('clears the inline error on a successful retry and shows the success alert', async () => {
    createInviteMock.mockRejectedValueOnce(new Error('Network failure'));
    renderPage();
    const user = userEvent.setup();

    await user.click(await generateButton());
    const alert = await screen.findByRole('alert');
    await waitFor(() => expect(alert).toHaveTextContent('Network failure'));

    // Retry succeeds: the inline error is gone and the success alert shows.
    await user.click(await generateButton());
    await waitFor(() => expect(screen.queryByText('Network failure')).not.toBeInTheDocument());
    expect(await screen.findByText(/New Invite Code:/i)).toBeInTheDocument();
  });

  it('dismisses the inline error via the alert close button', async () => {
    createInviteMock.mockRejectedValueOnce(new Error('boom'));
    renderPage();
    const user = userEvent.setup();

    await user.click(await generateButton());
    const alert = await screen.findByRole('alert');
    await waitFor(() => expect(alert).toHaveTextContent('boom'));

    await user.click(screen.getByLabelText('Close'));
    await waitFor(() => expect(screen.queryByText('boom')).not.toBeInTheDocument());
  });

  it('keeps the delete dialog open and shows the mapped error when deleteProfileInvite fails', async () => {
    testInvites = [
      {
        inviteCode: 'INV-FAIL',
        permissions: ['READ'],
        createdAt: new Date().toISOString(),
        expiresAt: new Date(Date.now() + 86_400_000).toISOString(),
      },
    ];
    deleteInviteMock.mockRejectedValueOnce({
      errors: [{ message: 'nope', extensions: { errorCode: 'FORBIDDEN' } }],
    });
    renderPage();
    const user = userEvent.setup();

    const row = await screen.findByText('INV-FAIL');
    const tr = row.closest('tr') as HTMLElement;
    const buttons = Array.from(tr.querySelectorAll('button')) as HTMLButtonElement[];
    await user.click(buttons[buttons.length - 1]); // delete icon

    expect(await screen.findByText(/Delete Invite Code\?/i)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Delete$/i }));

    // Dialog stays open with the mapped error (FORBIDDEN -> shared vocabulary).
    await waitFor(() =>
      expect(screen.getByText('You do not have permission to perform this action.')).toBeInTheDocument(),
    );
    expect(screen.getByText(/Delete Invite Code\?/i)).toBeInTheDocument();
    expect(deleteInviteMock).toHaveBeenCalled();
  });
});

describe('getSharingErrorMessage', () => {
  it('maps GraphQL error codes through the shared vocabulary', () => {
    expect(getSharingErrorMessage({ errors: [{ extensions: { errorCode: 'FORBIDDEN' } }] }, 'fallback')).toBe(
      'You do not have permission to perform this action.',
    );
    expect(getSharingErrorMessage({ errors: [{ extensions: { code: 'RESOURCE_BUSY' } }] }, 'fallback')).toBe(
      'This operation could not be completed right now. Please try again.',
    );
  });

  it('falls back to the first GraphQL message, then the raw error message, then the fallback', () => {
    expect(getSharingErrorMessage({ errors: [{ message: 'raw graphql message' }] }, 'fallback')).toBe(
      'raw graphql message',
    );
    expect(getSharingErrorMessage(new Error('network down'), 'fallback')).toBe('network down');
    expect(getSharingErrorMessage(undefined, 'fallback')).toBe('fallback');
    expect(getSharingErrorMessage({}, 'fallback')).toBe('fallback');
  });
});

describe('getSharingErrorMessage — real AppSync resolver error shapes', () => {
  // AppSync's JS/Lambda resolvers emit the backend code as a TOP-LEVEL
  // `errorInfo.errorCode` (util.error's 4th argument, what the Lambda
  // passthrough/unit resolvers pass) or `errorType` (util.error's 2nd argument)
  // — never inside `extensions`. A reader that only looks at extensions returns
  // undefined for every real backend error. These shapes are what the live
  // stack actually returns.
  // getErrorCode/getErrorMessage duck-type via isApolloLikeError (any object
  // with an `errors` array), so a plain literal reproduces the exact shape the
  // resolvers emit without needing the Apollo wrapper class.
  const appsyncError = (fields: Record<string, unknown>) => ({
    errors: [{ message: 'appsync resolver error', locations: [], path: ['createProfileInvite'], ...fields }],
  });

  it('maps a top-level errorInfo.errorCode (Lambda passthrough/unit resolvers)', () => {
    const err = appsyncError({ message: 'nope', errorInfo: { errorCode: 'FORBIDDEN' } });
    expect(getSharingErrorMessage(err, 'fallback')).toBe('You do not have permission to perform this action.');
  });

  it('maps a top-level errorType (util.error message/type, and AppSync auth)', () => {
    const err = appsyncError({ message: 'gone', errorType: 'NOT_FOUND' });
    expect(getSharingErrorMessage(err, 'fallback')).toBe('The requested resource was not found.');
  });

  it('prefers errorInfo.errorCode over a top-level errorType when both are present', () => {
    const err = appsyncError({ message: 'x', errorInfo: { errorCode: 'FORBIDDEN' }, errorType: 'NOT_FOUND' });
    expect(getSharingErrorMessage(err, 'fallback')).toBe('You do not have permission to perform this action.');
  });

  it('still reads extensions.errorCode/code as defense in depth', () => {
    expect(getSharingErrorMessage({ errors: [{ extensions: { code: 'RESOURCE_BUSY' } }] }, 'fallback')).toBe(
      'This operation could not be completed right now. Please try again.',
    );
  });

  it('falls back to the resolver message when the code is unknown', () => {
    const err = appsyncError({ message: 'resolver said no', errorInfo: { errorCode: 'SOME_UNKNOWN_CODE' } });
    expect(getSharingErrorMessage(err, 'fallback')).toBe('resolver said no');
  });

  it('falls back to the provided fallback for a plain network Error', () => {
    expect(getSharingErrorMessage(new Error('network down'), 'fallback')).toBe('network down');
  });
});