/**
 * The route tree is open (the wave-7 reveal).
 *
 * Nothing in Show & Sell is gated by a Cognito group any more: the grant behind
 * each resolver decides what a screen can show, so an account that holds no
 * `show-sell-preview` group reaches the route and sees the screen's own answer.
 * A redirect back to the app root is the failure this test exists to catch — it
 * would put the old presentation gate back and hide the feature from accounts
 * whose Unit grants already entitle them to it.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ShowSellRoutes } from '../src/ShowSellRoutes';

// The reveal is the absence of a group read, so the session is mocked the way a
// real fixture account looks: an id token with no `cognito:groups` claim at all.
const fetchAuthSession = vi.fn();
vi.mock('aws-amplify/auth', () => ({
  fetchAuthSession: () => fetchAuthSession(),
}));

// The route's children are lazy on purpose (each screen is its own chunk); the
// question here is only whether the route opens, so each stands in for a marker.
vi.mock('../src/pages/UnitsPage', () => ({ UnitsPage: () => <p>Units screen</p> }));
vi.mock('../src/pages/UnitCampaignJoinPage', () => ({ UnitCampaignJoinPage: () => <p>Join screen</p> }));

function renderRoutes(path: string, mocks: unknown[] = []) {
  render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/" element={<p>Landing</p>} />
          <Route path="/show-sell/*" element={<ShowSellRoutes />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

beforeEach(() => {
  fetchAuthSession.mockReset();
  fetchAuthSession.mockResolvedValue({ tokens: { idToken: { payload: { sub: 'account-avery' } } } });
});

describe('ShowSellRoutes', () => {
  it('opens the admin route for a session with no preview group', async () => {
    renderRoutes('/show-sell/units');

    expect(await screen.findByText('Units screen')).toBeInTheDocument();
    expect(screen.queryByText('Landing')).not.toBeInTheDocument();
  });

  it('opens the Scout join route for a session with no preview group', async () => {
    renderRoutes('/show-sell/join');

    expect(await screen.findByText('Join screen')).toBeInTheDocument();
    expect(screen.queryByText('Landing')).not.toBeInTheDocument();
  });

  it('keeps the routes open when the session cannot be read at all', async () => {
    // The old gate answered a failed session read with "off". The reveal leaves
    // nothing in the browser to fail open or closed: the resolver answers.
    fetchAuthSession.mockRejectedValue(new Error('session unavailable'));

    renderRoutes('/show-sell/units');

    expect(await screen.findByText('Units screen')).toBeInTheDocument();
    expect(screen.queryByText('Landing')).not.toBeInTheDocument();
  });
});
