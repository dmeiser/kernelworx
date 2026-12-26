
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { RouteErrorBoundary } from '../src/components/RouteErrorBoundary';
import { ShowSellRoutes } from '../src/ShowSellRoutes';

const fetchAuthSession = vi.fn();
vi.mock('aws-amplify/auth', () => ({
  fetchAuthSession: () => fetchAuthSession(),
}));

const unitModuleState = vi.hoisted(() => ({ failChunkLoad: false }));
vi.mock('../src/pages/UnitsPage', () => ({
  get UnitsPage() {
    if (unitModuleState.failChunkLoad) {
      throw new Error('Failed to fetch dynamically imported module');
    }
    return () => <p>Units screen</p>;
  },
}));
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
  unitModuleState.failChunkLoad = false;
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

  it('isolates a chunk-load error to the failing child route so sibling navigation recovers without reload', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      unitModuleState.failChunkLoad = true;
      vi.resetModules();
      const { ShowSellRoutes: FreshShowSellRoutes } = await import('../src/ShowSellRoutes');
      const user = userEvent.setup();

      render(
        <MockedProvider mocks={[] as never}>
          <MemoryRouter initialEntries={['/show-sell/units']}>
            <Link to="/show-sell/join">Go to join</Link>
            <RouteErrorBoundary>
              <Routes>
                <Route path="/" element={<p>Landing</p>} />
                <Route path="/show-sell/*" element={<FreshShowSellRoutes />} />
              </Routes>
            </RouteErrorBoundary>
          </MemoryRouter>
        </MockedProvider>,
      );

      expect(await screen.findByText(/This page failed to load/i)).toBeInTheDocument();

      await user.click(screen.getByRole('link', { name: 'Go to join' }));

      expect(await screen.findByText('Join screen')).toBeInTheDocument();
      expect(screen.queryByText(/This page failed to load/i)).not.toBeInTheDocument();
    } finally {
      unitModuleState.failChunkLoad = false;
      consoleError.mockRestore();
    }
  });
});
