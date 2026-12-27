/**
 * Regression test for issue #539.
 *
 * The campaign-year number input must be bounded to a fixed range, and that
 * bound must actually stop a campaign being created. The defect:
 * CreateCampaignPage bounded the year to `currentYear + 5` while the other
 * create surface hard-coded `max: 2100`, so the same field accepted wildly
 * different ranges depending on which page a user was on.
 *
 * The bound is a fixed 2020..2050 range owned by `constants/campaign`, and
 * the form must reject a year outside it at submit time - the number input's
 * `min`/`max` attributes are only advisory once a user types.
 *
 * These assertions are on observable behavior: the `min`/`max` attributes of
 * the rendered input, and whether the create mutation actually runs.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { describe, it, expect, vi } from 'vitest';
import { CreateCampaignPage } from '../src/pages/CreateCampaignPage';
import {
  LIST_MANAGED_CATALOGS,
  LIST_MY_CATALOGS,
  LIST_MY_PROFILES,
} from '../src/lib/graphql';

const CAMPAIGN_YEAR_MIN = 2020;
const CAMPAIGN_YEAR_MAX = 2050;

// Preserve the real router (MemoryRouter supplies useParams/useLocation); only
// override useNavigate so navigation side effects are inert during render.
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return { ...actual, useNavigate: () => mockNavigate };
});

// Auth and toasts are not under test here; stub them out so the page renders.
vi.mock('../src/contexts/AuthContext', () => ({
  useAuth: vi.fn(() => ({
    isAuthenticated: true,
    isLoading: false,
    account: { accountId: 'test-account-id', email: 'test@example.com' },
  })),
}));

const CATALOG = {
  catalogId: 'catalog-1',
  catalogName: 'Test Catalog',
  catalogType: 'ADMIN_MANAGED',
  isActive: true,
  __typename: 'Catalog',
};

const PROFILE = {
  profileId: 'profile-1',
  sellerName: 'Scout Alpha',
  accountId: 'test-account-id',
  ownerAccountId: 'test-account-id',
  createdAt: '2024-01-01T00:00:00Z',
  updatedAt: '2024-01-01T00:00:00Z',
  isOwner: true,
  permissions: [],
  __typename: 'SellerProfile',
};

const CREATE_CAMPAIGN_MOCKS = [
  {
    request: { query: LIST_MY_PROFILES, variables: {} },
    result: { data: { listMyProfiles: { profiles: [PROFILE], nextToken: null } } },
  },
  { request: { query: LIST_MANAGED_CATALOGS, variables: {} }, result: { data: { listManagedCatalogs: [CATALOG] } } },
  { request: { query: LIST_MY_CATALOGS, variables: {} }, result: { data: { listMyCatalogs: [] } } },
];

const renderCreateCampaignPage = () =>
  render(
    <MockedProvider mocks={CREATE_CAMPAIGN_MOCKS}>
      <MemoryRouter initialEntries={['/create-campaign']}>
        <Routes>
          <Route path="/create-campaign" element={<CreateCampaignPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );

/** Picks `option` from the MUI Select whose label is `label`. */
const selectOption = async (user: ReturnType<typeof userEvent.setup>, label: RegExp, option: RegExp | string) => {
  const labelNode = (await screen.findAllByText(label)).find((el) => el.tagName === 'LABEL') ?? screen.getByText(label);
  const combobox = (labelNode.closest('.MuiFormControl-root') as HTMLElement).querySelector(
    '[role="combobox"]',
  ) as HTMLElement;
  await user.click(combobox);
  await user.click(await screen.findByRole('option', { name: option }));
};

const setYear = async (user: ReturnType<typeof userEvent.setup>, label: RegExp, year: number) => {
  const input = screen.getByLabelText(label);
  await user.clear(input);
  await user.type(input, String(year));
};

describe('campaign-year bound (issue #539)', () => {
  it('renders the year input bounded to 2020..2050', async () => {
    renderCreateCampaignPage();
    // MUI renders the required asterisk inside the label, so match by prefix.
    const campaignYear = screen.getByLabelText(/^Year\b/) as HTMLInputElement;
    expect(campaignYear).toHaveAttribute('min', String(CAMPAIGN_YEAR_MIN));
    expect(campaignYear).toHaveAttribute('max', String(CAMPAIGN_YEAR_MAX));
  });

  it('refuses to create a campaign dated past 2050', async () => {
    const user = userEvent.setup({ delay: null });
    // No create mutation is mocked: if the form submitted anyway, Apollo would
    // report the missing mock instead of the page showing its own message.
    renderCreateCampaignPage();

    await selectOption(user, /Select Profile/, /Scout Alpha/);
    fireEvent.change(screen.getByLabelText(/Campaign Name/), { target: { value: 'Fall' } });
    await selectOption(user, /Select Catalog/, CATALOG.catalogName);
    await setYear(user, /^Year\b/, 2051);

    const submit = screen.getByRole('button', { name: /Create Campaign/ });
    await waitFor(() => expect(submit).toBeEnabled());
    await user.click(submit);

    expect(await screen.findByText('Campaign year must be between 2020 and 2050')).toBeInTheDocument();
    expect(mockNavigate).not.toHaveBeenCalled();
  });
}, 30000); // MUI Select interactions are slow under a loaded parallel run
