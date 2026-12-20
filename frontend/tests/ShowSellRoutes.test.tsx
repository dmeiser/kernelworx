
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ShowSellRoutes } from '../src/ShowSellRoutes';

const fetchAuthSession = vi.fn();
vi.mock('aws-amplify/auth', () => ({
  fetchAuthSession: () => fetchAuthSession(),
}));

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
    fetchAuthSession.mockRejectedValue(new Error('session unavailable'));

    renderRoutes('/show-sell/units');

    expect(await screen.findByText('Units screen')).toBeInTheDocument();
    expect(screen.queryByText('Landing')).not.toBeInTheDocument();
  });
});
