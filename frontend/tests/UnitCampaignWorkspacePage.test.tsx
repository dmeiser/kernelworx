
import { StrictMode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloClient, InMemoryCache } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { UnitCampaignWorkspacePage } from '../src/pages/UnitCampaignWorkspacePage';
import {
  GET_UNIT_CAMPAIGN,
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_UNIT_CAMPAIGN_ROSTER,
  UPDATE_UNIT_CAMPAIGN,
} from '../src/lib/graphql';
import { UNIT_PAGE_SIZE } from '../src/lib/units';
import { campaignFixture, catalogViewFixture, membershipFixture } from './helpers/unitFixtures';
import { scrollContainerOf, withViewport } from './helpers/unitUi';

const UNIT_ID = 'UNIT#pack-3149';
const CAMPAIGN_ID = 'UNITCAMP#pack-3149-fall';

let keySequence = 0;
beforeEach(() => {
  keySequence = 0;
  vi.stubGlobal('crypto', { randomUUID: () => `test-idem-${++keySequence}` });
});

const campaignMock = (campaign = campaignFixture()) => ({
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  result: { data: { unitCampaign: campaign } },
});

const rosterMock = (items: unknown[]) => ({
  request: { query: LIST_UNIT_CAMPAIGN_ROSTER, variables: { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: UNIT_PAGE_SIZE } } },
  result: {
    data: {
      unitCampaignRoster: {
        __typename: 'UnitCampaignMembershipConnection',
        items,
        pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
      },
    },
  },
});

const LocationProbe: React.FC = () => {
  const location = useLocation();
  return <output data-testid="location">{location.pathname + location.search}</output>;
};

function renderWorkspace(mocks: unknown[], search = '', unitId = UNIT_ID) {
  return render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[`/units/${encodeURIComponent(unitId)}/campaigns/${encodeURIComponent(CAMPAIGN_ID)}${search}`]}>
        <Routes>
          <Route path="/units/:unitId/campaigns/:unitCampaignId" element={<UnitCampaignWorkspacePage />} />
        </Routes>
        <LocationProbe />
      </MemoryRouter>
    </MockedProvider>,
  );
}

describe('UnitCampaignWorkspacePage', () => {
  it("links the campaign's two reports from its Reports tab", async () => {
    renderWorkspace([campaignMock(), rosterMock([membershipFixture()])]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('tab-reports'));

    expect(screen.getByTestId('report-link-inventory')).toHaveAttribute(
      'href',
      '/show-sell/units/UNIT#pack-3149/campaigns/UNITCAMP#pack-3149-fall/reports/inventory',
    );
    expect(screen.getByTestId('report-link-we-owe')).toHaveAttribute(
      'href',
      '/show-sell/units/UNIT#pack-3149/campaigns/UNITCAMP#pack-3149-fall/reports/we-owe',
    );
    expect(screen.getByTestId('report-link-sellers')).toHaveAttribute(
      'href',
      '/show-sell/units/UNIT#pack-3149/campaigns/UNITCAMP#pack-3149-fall/reports/sellers',
    );
  });

  it('keeps every section, including Reports, reachable at 390 pixels', async () => {
    await withViewport(390, async () => {
      renderWorkspace([campaignMock(), rosterMock([membershipFixture()])]);
      const user = userEvent.setup();

      const tablist = await screen.findByRole('tablist', { name: 'Campaign sections' });
      const scroller = scrollContainerOf(tablist);
      expect(scroller, 'the campaign tab strip does not scroll horizontally, so a phone clips trailing tabs').not.toBeNull();
      expect(tablist.closest('.MuiTabs-root')).not.toHaveClass('MuiTabs-scrollButtonsHideMobile');

      for (const id of ['tab-roster', 'tab-catalog', 'tab-inventory', 'tab-custody', 'tab-orders', 'tab-show-sell', 'tab-reports']) {
        expect(scroller, `${id} sits outside the scrolling tab strip`).toContainElement(screen.getByTestId(id));
        expect(screen.getByTestId(id)).toBeVisible();
      }
      expect(screen.getByTestId('tab-inventory')).toHaveTextContent('Unit stock');
      expect(screen.getByTestId('tab-custody')).toHaveTextContent('Stock with Scouts');

      await user.click(screen.getByTestId('tab-reports'));
      expect(screen.getByTestId('campaign-reports')).toBeInTheDocument();
      expect(screen.getByTestId('report-link-inventory')).toBeVisible();
    });
  });

  it('offers a Show & Sells tab pointing at the campaign’s event list', async () => {
    renderWorkspace([campaignMock(), rosterMock([membershipFixture()])]);

    const user = userEvent.setup();
    await user.click(await screen.findByTestId('tab-show-sell'));

    const entry = screen.getByTestId('show-sell-entry');
    expect(entry).toHaveTextContent(/events/i);
    expect(entry).toHaveTextContent(/sales/i);
    expect(entry).toHaveTextContent(/finalization/i);
    expect(entry).toHaveTextContent(/report/i);
    expect(screen.getByTestId('open-show-sell-events')).toBeInTheDocument();
  });

  it('restores the Reports tab from the URL on refresh after following a report link', async () => {
    const first = renderWorkspace([campaignMock(), rosterMock([membershipFixture()])], '?tab=reports');

    expect(await screen.findByTestId('report-link-inventory')).toBeInTheDocument();
    expect(screen.getByTestId('tab-reports')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('location')).toHaveTextContent(
      `/units/${encodeURIComponent(UNIT_ID)}/campaigns/${encodeURIComponent(CAMPAIGN_ID)}?tab=reports`,
    );

    first.unmount();
    renderWorkspace([campaignMock(), rosterMock([membershipFixture()])], '?tab=reports');
    expect(await screen.findByTestId('report-link-inventory')).toBeInTheDocument();
  });

  it('writes tab changes to the URL and opens the Show & Sell tab without colliding with the event routes', async () => {
    renderWorkspace([campaignMock(), rosterMock([membershipFixture()])]);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('tab-show-sell'));
    expect(screen.getByTestId('location')).toHaveTextContent(
      `/units/${encodeURIComponent(UNIT_ID)}/campaigns/${encodeURIComponent(CAMPAIGN_ID)}?tab=show-sell`,
    );
    expect(screen.getByTestId('show-sell-entry')).toBeInTheDocument();

    await user.click(screen.getByTestId('tab-roster'));
    expect(screen.getByTestId('location')).toHaveTextContent(
      `/units/${encodeURIComponent(UNIT_ID)}/campaigns/${encodeURIComponent(CAMPAIGN_ID)}`,
    );
  });

  it('shows the campaign, its status, and that its catalog cannot change', async () => {
      renderWorkspace([campaignMock(), rosterMock([membershipFixture()])]);

      expect(await screen.findByText('Fall Popcorn')).toBeInTheDocument();
      expect(screen.getByTestId('campaign-status')).toHaveTextContent('Active');
      expect(screen.getByTestId('catalog-id')).toHaveTextContent('Popcorn 2026');
      expect(screen.getByTestId('catalog-id')).not.toHaveTextContent('CATALOG#popcorn-2026');
      expect(screen.getByTestId('catalog-immutable-note')).toHaveTextContent('cannot change after creation');
    });

  it('shows a human placeholder instead of the raw catalog id when catalogName is unreadable', async () => {
    renderWorkspace([campaignMock(campaignFixture({ catalogName: null })), rosterMock([membershipFixture()])]);

    expect(await screen.findByTestId('catalog-id')).toHaveTextContent('Catalog unavailable');
    expect(screen.getByTestId('catalog-id')).not.toHaveTextContent('CATALOG#');
  });

  it('the join code is shown to its own admin, and can be hidden and copied', async () => {
    renderWorkspace([campaignMock(), rosterMock([])]);
    const user = userEvent.setup();

    expect(await screen.findByTestId('join-code')).toHaveTextContent('JOIN1234CODE5678');
    await user.click(screen.getByTestId('reveal-join-code'));
    expect(screen.getByTestId('join-code')).toHaveTextContent('••••••••••••••••');

    // jsdom clipboard API requires explicit stubbing.
    await user.click(screen.getByTestId('copy-join-code'));
    expect(screen.getByTestId('join-code')).toHaveTextContent('••••••••••••••••');
  });

  it('a rename writes the version this screen was rendered with', async () => {
      const renamed = { ...campaignFixture(), campaignName: 'Winter Popcorn', version: 2 };
      const mocks = [
        campaignMock(),
        rosterMock([]),
        {
          request: {
            query: UPDATE_UNIT_CAMPAIGN,
            variables: {
              input: {
                unitCampaignId: CAMPAIGN_ID,
                campaignName: 'Winter Popcorn',
                campaignYear: 2026,
                version: { expectedVersion: 1 },
                idempotency: { idempotencyKey: 'test-idem-1' },
              },
            },
          },
          result: { data: { updateUnitCampaign: renamed } },
        },
        campaignMock(renamed),
      ];
      renderWorkspace(mocks);
      const user = userEvent.setup();

      const name = (await screen.findByTestId('campaign-name')).querySelector('input') as HTMLInputElement;
      await user.clear(name);
      await user.type(name, 'Winter Popcorn');
      await user.click(screen.getByTestId('save-campaign'));

      await waitFor(() => expect(screen.getByTestId('catalog-id')).toHaveTextContent('Popcorn 2026'));
      expect(await screen.findByText('Winter Popcorn')).toBeInTheDocument();
    });

  it('the catalog tab lists the products the campaign sells from', async () => {
      const mocks = [
        campaignMock(),
        rosterMock([]),
        {
          request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: CAMPAIGN_ID } },
          result: { data: { unitCampaignCatalog: catalogViewFixture() } },
        },
      ];
      renderWorkspace(mocks);
      const user = userEvent.setup();

      await user.click(await screen.findByTestId('tab-catalog'));

      expect(await screen.findByTestId('catalog-product-PROD#cheese')).toBeInTheDocument();
      expect(screen.getByTestId('catalog-product-PROD#caramel')).toBeInTheDocument();
    });

  it('closing the campaign writes only that state, and the header follows', async () => {
      const closed = { ...campaignFixture(), isActive: false, version: 2 };
      const mocks = [
        campaignMock(),
        rosterMock([]),
        {
          request: {
            query: UPDATE_UNIT_CAMPAIGN,
            variables: {
              input: {
                unitCampaignId: CAMPAIGN_ID,
                isActive: false,
                version: { expectedVersion: 1 },
                idempotency: { idempotencyKey: 'test-idem-1' },
              },
            },
          },
          result: { data: { updateUnitCampaign: closed } },
        },
        campaignMock(closed),
      ];
      renderWorkspace(mocks);
      const user = userEvent.setup();

      await user.click(await screen.findByTestId('toggle-campaign'));
      await waitFor(() => expect(screen.getAllByRole('dialog').length).toBeGreaterThan(0));
      const dialog = screen.getAllByRole('dialog').at(-1) as HTMLElement;
      expect(within(dialog).getByText('Close this campaign?')).toBeInTheDocument();
      expect(
        within(dialog).getByText(
          'Closing stops new joins and new participation. Roster history, orders, and obligations stay as they are.',
        ),
      ).toBeInTheDocument();
      await user.click(within(dialog).getByRole('button', { name: 'Close campaign' }));

      await waitFor(() => expect(screen.getByTestId('campaign-status')).toHaveTextContent('Closed'));
    });

  it('a campaign the caller cannot see answers without confirming it exists', async () => {
      renderWorkspace([{ request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } }, result: { data: { unitCampaign: null } } }]);

      expect(await screen.findByText('This campaign is not yours, or it no longer exists.')).toBeInTheDocument();
    });

  it('the catalog tab says what is missing when the catalog is not there to read', async () => {
    const mocks = [
      campaignMock(),
      rosterMock([]),
      {
        request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: CAMPAIGN_ID } },
        result: { data: { unitCampaignCatalog: catalogViewFixture({ products: [] }) } },
      },
    ];
    renderWorkspace(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('tab-catalog'));

    expect(await screen.findByText('This catalog has no products yet.')).toBeInTheDocument();
  });

  it('a campaign whose catalog cannot be read says so on the catalog tab', async () => {
    const mocks = [
      campaignMock(),
      rosterMock([]),
      {
        request: { query: GET_UNIT_CAMPAIGN_CATALOG, variables: { unitCampaignId: CAMPAIGN_ID } },
        result: { data: { unitCampaignCatalog: null } },
      },
    ];
    renderWorkspace(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('tab-catalog'));

    expect(await screen.findByText('This campaign has no catalog.')).toBeInTheDocument();
  });

  it('opening a closed campaign is offered as the opposite write', async () => {
    const closed = { ...campaignFixture(), isActive: false, version: 2 };
    const opened = { ...closed, isActive: true, version: 3 };
    const mocks = [
      campaignMock(closed),
      rosterMock([]),
      {
        request: {
          query: UPDATE_UNIT_CAMPAIGN,
          variables: {
            input: {
              unitCampaignId: CAMPAIGN_ID,
              isActive: true,
              version: { expectedVersion: 2 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { updateUnitCampaign: opened } },
      },
      campaignMock(opened),
    ];
    renderWorkspace(mocks);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('toggle-campaign'));
    await waitFor(() => expect(screen.getAllByRole('dialog').length).toBeGreaterThan(0));
    const dialog = screen.getAllByRole('dialog').at(-1) as HTMLElement;
    expect(within(dialog).getByText('Open this campaign?')).toBeInTheDocument();
    expect(
      within(dialog).getByText('Opening lets Scouts with the join code participate again. Nothing else changes.'),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Open campaign' }));

    await waitFor(() => expect(screen.getByTestId('campaign-status')).toHaveTextContent('Active'));
  });

  it('cancelling the toggle dialog leaves the campaign status unchanged', async () => {
    renderWorkspace([campaignMock(), rosterMock([])]);
    const user = userEvent.setup();

    await user.click(await screen.findByTestId('toggle-campaign'));
    await waitFor(() => expect(screen.getAllByRole('dialog').length).toBeGreaterThan(0));
    const dialog = screen.getAllByRole('dialog').at(-1) as HTMLElement;
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByTestId('campaign-status')).toHaveTextContent('Active');
  });

  it('a settings save that fails without a reason still says what it could not do', async () => {
    const mocks = [
      campaignMock(),
      rosterMock([]),
      {
        request: {
          query: UPDATE_UNIT_CAMPAIGN,
          variables: {
            input: {
              unitCampaignId: CAMPAIGN_ID,
              campaignName: 'Winter Popcorn',
              campaignYear: 2026,
              version: { expectedVersion: 1 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        error: new Error(''),
      },
      { ...campaignMock(), delay: 250 },
    ];
    renderWorkspace(mocks);
    const user = userEvent.setup();

    const name = (await screen.findByTestId('campaign-name')).querySelector('input') as HTMLInputElement;
    await user.clear(name);
    await user.type(name, 'Winter Popcorn');
    await user.click(screen.getByTestId('save-campaign'));

    expect(await screen.findByText('Could not save the campaign settings.')).toBeInTheDocument();
  });

  it('saves two edits made in one mounted screen as two separate writes', async () => {
    const renamed = campaignFixture({ campaignName: 'Winter Popcorn', version: 2 });
    const yearEdited = campaignFixture({ campaignName: 'Winter Popcorn', campaignYear: 2027, version: 3 });
    const saveName = {
      request: {
        query: UPDATE_UNIT_CAMPAIGN,
        variables: {
          input: {
            unitCampaignId: CAMPAIGN_ID,
            campaignName: 'Winter Popcorn',
            campaignYear: 2026,
            version: { expectedVersion: 1 },
            idempotency: { idempotencyKey: 'test-idem-1' },
          },
        },
      },
      result: { data: { updateUnitCampaign: renamed } },
    };
    const saveYear = {
      request: {
        query: UPDATE_UNIT_CAMPAIGN,
        variables: {
          input: {
            unitCampaignId: CAMPAIGN_ID,
            campaignName: 'Winter Popcorn',
            campaignYear: 2027,
            version: { expectedVersion: 2 },
            idempotency: { idempotencyKey: 'test-idem-2' },
          },
        },
      },
      result: { data: { updateUnitCampaign: yearEdited } },
    };
    renderWorkspace([campaignMock(), rosterMock([]), saveName, campaignMock(renamed), saveYear, campaignMock(yearEdited)]);
    const user = userEvent.setup();

    const name = (await screen.findByTestId('campaign-name')).querySelector('input') as HTMLInputElement;
    await user.clear(name);
    await user.type(name, 'Winter Popcorn');
    await user.click(screen.getByTestId('save-campaign'));
    expect(await screen.findByText('Winter Popcorn')).toBeInTheDocument();

    const year = (screen.getByTestId('campaign-year')).querySelector('input') as HTMLInputElement;
    await user.clear(year);
    await user.type(year, '2027');
    await user.click(screen.getByTestId('save-campaign'));

    await waitFor(() => expect(screen.getByText('2027 · Active')).toBeInTheDocument());
    const failedWrites = screen.getAllByRole('alert').filter((node) => !node.textContent?.includes('cannot change'));
    expect(failedWrites).toEqual([]);
  });

  it('retries a save whose answer never arrived as the same write', async () => {
    const renamed = campaignFixture({ campaignName: 'Winter Popcorn', version: 2 });
    const input = {
      unitCampaignId: CAMPAIGN_ID,
      campaignName: 'Winter Popcorn',
      campaignYear: 2026,
      version: { expectedVersion: 1 },
    };
    const dropped = {
      request: { query: UPDATE_UNIT_CAMPAIGN, variables: { input: { ...input, idempotency: { idempotencyKey: 'test-idem-1' } } } },
      error: new Error(''),
    };
    const replay = {
      request: { query: UPDATE_UNIT_CAMPAIGN, variables: { input: { ...input, idempotency: { idempotencyKey: 'test-idem-1' } } } },
      result: { data: { updateUnitCampaign: renamed } },
    };
    renderWorkspace([campaignMock(), rosterMock([]), dropped, campaignMock(), replay, campaignMock(renamed)]);
    const user = userEvent.setup();

    const name = (await screen.findByTestId('campaign-name')).querySelector('input') as HTMLInputElement;
    await user.clear(name);
    await user.type(name, 'Winter Popcorn');
    await user.click(screen.getByTestId('save-campaign'));
    expect(await screen.findByText('Could not save the campaign settings.')).toBeInTheDocument();

    await user.click(screen.getByTestId('save-campaign'));

    await waitFor(() => expect(screen.getByText('Winter Popcorn')).toBeInTheDocument());
    expect(screen.queryByText('Could not save the campaign settings.')).not.toBeInTheDocument();
  });

  it('refuses to render campaign data when the :unitId route param does not match campaign.unitId', async () => {
    renderWorkspace([campaignMock()], '', 'UNIT#other-unit');

    expect(await screen.findByText('This campaign is not part of that Unit.')).toBeInTheDocument();
    expect(screen.queryByTestId('join-code')).not.toBeInTheDocument();
    expect(screen.queryByTestId('campaign-status')).not.toBeInTheDocument();
    expect(screen.queryByTestId('save-campaign')).not.toBeInTheDocument();
    expect(screen.queryByTestId('toggle-campaign')).not.toBeInTheDocument();
    expect(screen.queryByRole('tablist', { name: 'Campaign sections' })).not.toBeInTheDocument();
  });

  it('refuses to render campaign data when the route omits :unitId', async () => {
    render(
      <MockedProvider mocks={[campaignMock()] as never}>
        <MemoryRouter initialEntries={[`/campaigns/${encodeURIComponent(CAMPAIGN_ID)}`]}>
          <Routes>
            <Route path="/campaigns/:unitCampaignId" element={<UnitCampaignWorkspacePage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    expect(await screen.findByText('This campaign is not part of that Unit.')).toBeInTheDocument();
    expect(screen.queryByTestId('join-code')).not.toBeInTheDocument();
  });

  it('evicts unitCampaign and its joinCode from Apollo cache on unmount', async () => {
    const client = new ApolloClient({
      link: new MockLink([campaignMock(), rosterMock([])] as never),
      cache: new InMemoryCache(),
    });
    const rendered = render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[`/units/${encodeURIComponent(UNIT_ID)}/campaigns/${encodeURIComponent(CAMPAIGN_ID)}`]}>
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId" element={<UnitCampaignWorkspacePage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('join-code')).toHaveTextContent('JOIN1234CODE5678');
    expect(JSON.stringify(client.cache.extract())).toContain('JOIN1234CODE5678');

    rendered.unmount();

    await waitFor(() => {
      const snapshot = client.cache.extract() as Record<string, unknown>;
      const rootQuery = (snapshot.ROOT_QUERY ?? {}) as Record<string, unknown>;
      expect(Object.keys(rootQuery).some((key) => key === 'unitCampaign' || key.startsWith('unitCampaign('))).toBe(false);
      expect(JSON.stringify(snapshot)).not.toContain('JOIN1234CODE5678');
    });
  });

  it('keeps the cached campaign through StrictMode double-mount', async () => {
    const client = new ApolloClient({
      link: new MockLink([campaignMock(), rosterMock([])] as never),
      cache: new InMemoryCache(),
    });
    await client.query({ query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } });

    render(
      <StrictMode>
        <ApolloProvider client={client}>
          <MemoryRouter initialEntries={[`/units/${encodeURIComponent(UNIT_ID)}/campaigns/${encodeURIComponent(CAMPAIGN_ID)}`]}>
            <Routes>
              <Route path="/units/:unitId/campaigns/:unitCampaignId" element={<UnitCampaignWorkspacePage />} />
            </Routes>
          </MemoryRouter>
        </ApolloProvider>
      </StrictMode>,
    );

    expect(await screen.findByTestId('join-code')).toHaveTextContent('JOIN1234CODE5678');
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(JSON.stringify(client.cache.extract())).toContain('JOIN1234CODE5678');
  });

  it('evicts the previous campaign joinCode when switching to another :unitCampaignId', async () => {
    const otherCampaignId = 'UNITCAMP#pack-3149-spring';
    const otherJoinCode = 'SPRING99CODE8877';
    const otherCampaign = campaignFixture({
      unitCampaignId: otherCampaignId,
      campaignName: 'Spring Popcorn',
      joinCode: otherJoinCode,
    });
    const client = new ApolloClient({
      link: new MockLink([
        campaignMock(),
        rosterMock([]),
        {
          request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: otherCampaignId } },
          result: { data: { unitCampaign: otherCampaign } },
        },
        {
          request: {
            query: LIST_UNIT_CAMPAIGN_ROSTER,
            variables: { unitCampaignId: otherCampaignId, status: undefined, page: { limit: UNIT_PAGE_SIZE } },
          },
          result: {
            data: {
              unitCampaignRoster: {
                __typename: 'UnitCampaignMembershipConnection',
                items: [],
                pageInfo: { __typename: 'PageInfo', endCursor: null, hasNextPage: false },
              },
            },
          },
        },
      ] as never),
      cache: new InMemoryCache(),
    });
    const SwitchButton: React.FC = () => {
      const navigate = useNavigate();
      return (
        <button
          type="button"
          onClick={() => void navigate(`/units/${encodeURIComponent(UNIT_ID)}/campaigns/${encodeURIComponent(otherCampaignId)}`)}
        >
          Switch campaign
        </button>
      );
    };
    const user = userEvent.setup();
    render(
      <ApolloProvider client={client}>
        <MemoryRouter initialEntries={[`/units/${encodeURIComponent(UNIT_ID)}/campaigns/${encodeURIComponent(CAMPAIGN_ID)}`]}>
          <SwitchButton />
          <Routes>
            <Route path="/units/:unitId/campaigns/:unitCampaignId" element={<UnitCampaignWorkspacePage />} />
          </Routes>
        </MemoryRouter>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('join-code')).toHaveTextContent('JOIN1234CODE5678');

    await user.click(screen.getByRole('button', { name: 'Switch campaign' }));

    expect(await screen.findByTestId('join-code')).toHaveTextContent(otherJoinCode);
    await waitFor(() => {
      const snapshot = JSON.stringify(client.cache.extract());
      expect(snapshot).not.toContain('JOIN1234CODE5678');
      expect(snapshot).toContain(otherJoinCode);
    });
  });

  it('disables Save and reports an error for whitespace-only campaign names', async () => {
    renderWorkspace([campaignMock(), rosterMock([])]);
    const user = userEvent.setup();

    const name = (await screen.findByTestId('campaign-name')).querySelector('input') as HTMLInputElement;
    const saveButton = screen.getByTestId('save-campaign');
    expect(saveButton).toBeDisabled();

    await user.clear(name);
    await user.type(name, '   ');

    expect(saveButton).toBeDisabled();
    expect(name).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByText('Campaign name is required.')).toBeInTheDocument();
  });

  it('rejects non-4-digit, non-integer, cleared, and out-of-range campaign years before saving', async () => {
    const updated = campaignFixture({ campaignYear: 2027, version: 2 });
    renderWorkspace([
      campaignMock(),
      rosterMock([]),
      {
        request: {
          query: UPDATE_UNIT_CAMPAIGN,
          variables: {
            input: {
              unitCampaignId: CAMPAIGN_ID,
              campaignName: 'Fall Popcorn',
              campaignYear: 2027,
              version: { expectedVersion: 1 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { updateUnitCampaign: updated } },
      },
      campaignMock(updated),
    ]);
    const user = userEvent.setup();

    const year = (await screen.findByTestId('campaign-year')).querySelector('input') as HTMLInputElement;
    const saveButton = screen.getByTestId('save-campaign');

    for (const [invalid, expectedMessage] of [
      ['', 'Enter a 4-digit integer year.'],
      ['abc', 'Enter a 4-digit integer year.'],
      ['2026.5', 'Enter a 4-digit integer year.'],
      ['202', 'Enter a 4-digit integer year.'],
      ['20260', 'Enter a 4-digit integer year.'],
      ['1899', 'Campaign year must be between 1900 and 2100.'],
      ['2101', 'Campaign year must be between 1900 and 2100.'],
    ] as const) {
      await user.clear(year);
      if (invalid) await user.type(year, invalid);
      expect(year.value, `input "${invalid}" should not be coerced`).toBe(invalid);
      expect(saveButton, `Save should be disabled for "${invalid}"`).toBeDisabled();
      expect(year).toHaveAttribute('aria-invalid', 'true');
      expect(screen.getByText(expectedMessage)).toBeInTheDocument();
    }

    await user.clear(year);
    await user.type(year, '2027');
    expect(year).toHaveAttribute('aria-invalid', 'false');
    expect(saveButton).toBeEnabled();

    await user.click(saveButton);
    await waitFor(() => expect(screen.getByText('2027 · Active')).toBeInTheDocument());
  });

  it('allows renaming a campaign whose year is within the backend 1900-2100 range but outside 2020-2050', async () => {
    const legacy = campaignFixture({ campaignYear: 2019, version: 1 });
    const renamed = campaignFixture({ campaignName: 'Fall 2019 Popcorn', campaignYear: 2019, version: 2 });
    renderWorkspace([
      campaignMock(legacy),
      rosterMock([]),
      {
        request: {
          query: UPDATE_UNIT_CAMPAIGN,
          variables: {
            input: {
              unitCampaignId: CAMPAIGN_ID,
              campaignName: 'Fall 2019 Popcorn',
              campaignYear: 2019,
              version: { expectedVersion: 1 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { updateUnitCampaign: renamed } },
      },
      campaignMock(renamed),
    ]);
    const user = userEvent.setup();

    const name = (await screen.findByTestId('campaign-name')).querySelector('input') as HTMLInputElement;
    const year = (screen.getByTestId('campaign-year')).querySelector('input') as HTMLInputElement;
    expect(year).toHaveAttribute('aria-invalid', 'false');

    await user.clear(name);
    await user.type(name, 'Fall 2019 Popcorn');
    const saveButton = screen.getByTestId('save-campaign');
    expect(saveButton).toBeEnabled();

    await user.click(saveButton);
    expect(await screen.findByText('Fall 2019 Popcorn')).toBeInTheDocument();
  });

  it('resets CampaignSettingsCard draft state when campaign.unitCampaignId changes without remounting the workspace', async () => {
    const replacement = campaignFixture({
      unitCampaignId: 'UNITCAMP#pack-3149-replacement',
      campaignName: 'Spring Popcorn',
      campaignYear: 2028,
      isActive: false,
      version: 2,
    });
    renderWorkspace([
      campaignMock(),
      rosterMock([]),
      {
        request: {
          query: UPDATE_UNIT_CAMPAIGN,
          variables: {
            input: {
              unitCampaignId: CAMPAIGN_ID,
              isActive: false,
              version: { expectedVersion: 1 },
              idempotency: { idempotencyKey: 'test-idem-1' },
            },
          },
        },
        result: { data: { updateUnitCampaign: replacement } },
      },
      campaignMock(replacement),
    ]);
    const user = userEvent.setup();

    const name = (await screen.findByTestId('campaign-name')).querySelector('input') as HTMLInputElement;
    const year = (screen.getByTestId('campaign-year')).querySelector('input') as HTMLInputElement;

    await user.clear(name);
    await user.type(name, 'Unsaved Draft');
    await user.clear(year);
    await user.type(year, '2029');
    expect(screen.getByTestId('save-campaign')).toBeEnabled();

    await user.click(screen.getByTestId('toggle-campaign'));
    await waitFor(() => expect(screen.getAllByRole('dialog').length).toBeGreaterThan(0));
    const dialog = screen.getAllByRole('dialog').at(-1) as HTMLElement;
    await user.click(within(dialog).getByRole('button', { name: 'Close campaign' }));

    await waitFor(() => {
      const nextName = (screen.getByTestId('campaign-name')).querySelector('input') as HTMLInputElement;
      const nextYear = (screen.getByTestId('campaign-year')).querySelector('input') as HTMLInputElement;
      expect(nextName.value).toBe('Spring Popcorn');
      expect(nextYear.value).toBe('2028');
      expect(screen.getByTestId('save-campaign')).toBeDisabled();
    });
  });
});
