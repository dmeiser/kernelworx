/**
 * Show & Sell navigation is open to every signed-in account (the wave-7 reveal).
 *
 * There is no preview flag to honour any more: the links render for whoever the
 * app lets in, and the Unit grant behind each screen decides what they see once
 * they arrive. This test asserts the open direction — an account with no
 * `show-sell-preview` group is offered both links — because hiding them again is
 * the regression that would undo the reveal.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { BrowserRouter } from 'react-router-dom';
import { AppLayout } from '../src/components/AppLayout';
import { LIST_MY_SHARED_CAMPAIGNS } from '../src/lib/graphql';
import type { Account } from '../src/types/auth';

const navigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => navigate };
});

vi.mock('../src/contexts/AuthContext', () => ({
  useAuth: () => ({
    account: {
      accountId: 'ACCOUNT#avery',
      email: 'avery@example.com',
      givenName: 'Avery',
      familyName: 'Admin',
      isAdmin: false,
    } as Account,
    logout: vi.fn(),
  }),
}));

beforeEach(() => {
  navigate.mockReset();
});

function renderLayout() {
  render(
    <MockedProvider
      mocks={[
        { request: { query: LIST_MY_SHARED_CAMPAIGNS }, result: { data: { mySharedCampaigns: [] } } },
      ] as never}
    >
      <BrowserRouter>
        <AppLayout>
          <p>Page</p>
        </AppLayout>
      </BrowserRouter>
    </MockedProvider>,
  );
}

describe('AppLayout Show & Sell navigation', () => {
  it('offers Units and the join screen to an account with no preview group, and routes both', async () => {
    renderLayout();

    await userEvent.setup().click(await screen.findByTestId('nav-units'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/units');

    await userEvent.setup().click(await screen.findByTestId('nav-join-campaign'));
    expect(navigate).toHaveBeenCalledWith('/show-sell/join');
  });
});
