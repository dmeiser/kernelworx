import { describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { GraphQLError } from 'graphql';
import { MemoryRouter } from 'react-router-dom';
import { AcceptInvitePage } from '../src/pages/AcceptInvitePage';
import { REDEEM_PROFILE_INVITE } from '../src/lib/graphql';
import { SHOW_SELL_BASE } from '../src/lib/units';

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => vi.fn() };
});

function renderPage(mocks: unknown[] = []) {
  return render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter>
        <AcceptInvitePage />
      </MemoryRouter>
    </MockedProvider>,
  );
}

describe('AcceptInvitePage', () => {
  it('shows a cross-link to the Units page for Unit Admin invites', () => {
    renderPage();

    const link = screen.getByTestId('unit-admin-invite-link');
    expect(link).toHaveAttribute('href', `${SHOW_SELL_BASE}/units`);
    expect(screen.getByText(/Have a Unit Admin invite code\?/i)).toBeInTheDocument();
  });

  it('shows a Unit Admin hint for 16-character codes outside the hex profile alphabet', async () => {
    const user = userEvent.setup();
    renderPage();

    const input = screen.getByLabelText(/invite code/i);
    await user.type(input, 'abcd2345efgh6789');

    const hint = await screen.findByTestId('unit-admin-invite-hint');
    expect(hint).toHaveTextContent(/Unit Admin invite code/i);
    expect(hint.querySelector('a')).toHaveAttribute('href', `${SHOW_SELL_BASE}/units`);
  });

  it('does not show the Unit Admin hint for overlapping 16-char hex codes or codes with 0/1/I/O', async () => {
    const user = userEvent.setup();
    renderPage();

    const input = screen.getByLabelText(/invite code/i);
    // All hex (2-9A-F): overlaps both alphabets
    await user.type(input, 'ABCD2345EFAB6789');
    expect(screen.queryByTestId('unit-admin-invite-hint')).not.toBeInTheDocument();

    // Contains 0/1: profile-only hex code
    await user.clear(input);
    await user.type(input, '0123456789ABCDEF');
    expect(screen.queryByTestId('unit-admin-invite-hint')).not.toBeInTheDocument();

    // Contains I or O: excluded from Unit Admin alphabet
    await user.clear(input);
    await user.type(input, 'ABCD2345EFGH678I');
    expect(screen.queryByTestId('unit-admin-invite-hint')).not.toBeInTheDocument();
    await user.clear(input);
    await user.type(input, 'ABCD2345EFGH678O');
    expect(screen.queryByTestId('unit-admin-invite-hint')).not.toBeInTheDocument();

    // Wrong length (15 chars)
    await user.clear(input);
    await user.type(input, 'ABCD2345EFGH678');
    expect(screen.queryByTestId('unit-admin-invite-hint')).not.toBeInTheDocument();
  });

  it('detects Unit Admin-only codes even when padded with whitespace and keeps submit working for profile invites', async () => {
    const user = userEvent.setup();
    const profileCode = '0123456789ABCDEF';
    const mocks = [
      {
        request: {
          query: REDEEM_PROFILE_INVITE,
          variables: { input: { inviteCode: profileCode } },
        },
        result: {
          data: {
            redeemProfileInvite: {
              __typename: 'ProfileShare',
              shareId: 'SHARE#1',
              profileId: 'PROFILE#1',
              targetAccountId: 'ACCOUNT#1',
              permissions: ['READ'],
              createdAt: '2026-12-23T00:00:00Z',
              createdByAccountId: 'ACCOUNT#2',
            },
          },
        },
      },
    ];
    renderPage(mocks);

    const input = screen.getByLabelText(/invite code/i);
    await user.type(input, '  abcd2345efgh6789  ');
    expect(await screen.findByTestId('unit-admin-invite-hint')).toBeInTheDocument();

    await user.clear(input);
    await user.type(input, profileCode);
    expect(screen.queryByTestId('unit-admin-invite-hint')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /accept invite/i }));
    await waitFor(() => {
      expect(screen.getByText(/Successfully accepted! You now have READ access\./i)).toBeInTheDocument();
    });
  });

  it('shows the server error and keeps the Units cross-link when profile invite lookup fails', async () => {
    const user = userEvent.setup();
    const code = 'ABCD2345EFGH6789';
    const mocks = [
      {
        request: {
          query: REDEEM_PROFILE_INVITE,
          variables: { input: { inviteCode: code } },
        },
        result: {
          errors: [new GraphQLError('Invalid invite code', { extensions: { errorType: 'NOT_FOUND' } })],
        },
      },
    ];
    renderPage(mocks);

    await user.type(screen.getByLabelText(/invite code/i), code);
    await user.click(screen.getByRole('button', { name: /accept invite/i }));

    await waitFor(() => {
      expect(screen.getByText('Invalid invite code')).toBeInTheDocument();
    });
    expect(screen.getByTestId('unit-admin-invite-hint')).toBeInTheDocument();
    expect(screen.getByTestId('unit-admin-invite-link')).toHaveAttribute('href', `${SHOW_SELL_BASE}/units`);
  });
});
