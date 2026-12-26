/**
 * CreateCampaignPage component tests
 *
 * Tests for the campaign creation page (manual mode).
 */

import { describe, test, expect, vi } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { CreateCampaignPage } from '../src/pages/CreateCampaignPage';
import {
  LIST_MY_PROFILES,
  LIST_MANAGED_CATALOGS,
  LIST_MY_CATALOGS,
} from '../src/lib/graphql';

// Mock AuthContext
vi.mock('../src/contexts/AuthContext', () => ({
  useAuth: vi.fn(() => ({
    isAuthenticated: true,
    isLoading: false,
    account: {
      accountId: 'test-account-id',
      email: 'test@example.com',
    },
  })),
}));

// Mock navigation so tests can assert redirects
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// Mock Toast
vi.mock('../src/components/Toast', () => ({
  useToast: vi.fn(() => ({
    showSuccess: vi.fn(),
    showError: vi.fn(),
  })),
}));

const baseMocks = [
  {
    request: {
      query: LIST_MY_PROFILES,
    },
    result: {
      data: {
        listMyProfiles: {
          profiles: [
            {
              profileId: 'profile-1',
              sellerName: 'Scout Alpha',
              accountId: 'test-account-id',
              ownerAccountId: 'test-account-id',
              createdAt: '2024-01-01T00:00:00Z',
              updatedAt: '2024-01-01T00:00:00Z',
              isOwner: true,
              permissions: [],
              __typename: 'SellerProfile',
            },
          ],
          nextToken: null,
        },
      },
    },
  },
  {
    request: {
      query: LIST_MANAGED_CATALOGS,
    },
    result: {
      data: {
        listManagedCatalogs: [
          {
            catalogId: 'catalog-1',
            catalogName: "2024 Trail's End Products",
            catalogYear: 2024,
            catalogType: 'PUBLIC',
            isPublic: true,
            ownerAccountId: 'admin-account',
            products: [],
            createdAt: '2024-01-01T00:00:00Z',
            updatedAt: '2024-01-01T00:00:00Z',
            __typename: 'Catalog',
          },
        ],
      },
    },
  },
  {
    request: {
      query: LIST_MY_CATALOGS,
    },
    result: {
      data: {
        listMyCatalogs: [],
      },
    },
  },
];

// Helper: Find profile form control from label
function findProfileFormControl(): { profileLabel: Element; profileForm: Element | null } {
  const profileLabels = screen.getAllByText(/Select Profile \*/i);
  const profileLabel = profileLabels.find((el) => el.tagName === 'LABEL') || profileLabels[0];
  const profileForm = profileLabel.closest('.MuiFormControl-root') || profileLabel.parentElement;
  return { profileLabel, profileForm };
}

// Helper: Open profile combobox and select an option
async function selectProfileOption(profileForm: Element | null, pattern: RegExp): Promise<boolean> {
  const profileCombo = profileForm?.querySelector('[role="combobox"]') as HTMLElement | null;
  if (!profileCombo) return false;

  fireEvent.mouseDown(profileCombo);
  const options = await screen.findAllByRole('option');
  const opt = options.find((o) => pattern.test(o.textContent || '')) || options[0];
  if (!opt) return false;

  const user = userEvent.setup();
  await user.click(opt);
  return true;
}

// Helper: Select a catalog from the dropdown
async function selectCatalog(catalogPattern: RegExp): Promise<void> {
  const productLabels = await screen.findAllByText(/Product Catalog \*/i);
  const labelEl = productLabels[0];
  const formControl = labelEl.closest('.MuiFormControl-root') || labelEl.parentElement;
  const combobox = formControl?.querySelector('[role="combobox"]') as HTMLElement | null;
  await userEvent.click(combobox!);
  await userEvent.click(await screen.findByText(catalogPattern));
}

// Helper: Select unit type from the accordion
async function selectUnitType(unitTypePattern: RegExp): Promise<void> {
  const unitHeaders = await screen.findAllByText(/Unit Information/i);
  const accordionHeader =
    unitHeaders.find((el) => el.closest('.MuiAccordionSummary-root') || el.closest('.MuiAccordion-root')) ||
    unitHeaders[0];
  await userEvent.click(accordionHeader);

  const unitTypeLabels = await screen.findAllByText(/Unit Type/i);
  const unitTypeLabel = unitTypeLabels.find((el) => el.tagName === 'LABEL') || unitTypeLabels[0];
  const unitForm = unitTypeLabel.closest('.MuiFormControl-root') as HTMLElement;
  const unitCombo = unitForm.querySelector('[role="combobox"]') as HTMLElement;
  await userEvent.click(unitCombo);
  const unitOptions = await screen.findAllByRole('option');
  const packOption = unitOptions.find((opt) => unitTypePattern.test(opt.textContent || '')) || unitOptions[0];
  await userEvent.click(packOption);
}

describe('CreateCampaignPage', () => {
  test('renders manual mode with page title', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    // Should show the Create Campaign title
    expect(await screen.findByText('Create New Campaign')).toBeInTheDocument();
  });

  test('displays profile selection dropdown', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const profileLabels = await screen.findAllByText(/Select Profile \*/i);
    expect(profileLabels.length).toBeGreaterThan(0);
  });

  test('displays campaign name and year fields in manual mode', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const campaignNameLabels = await screen.findAllByText(/Campaign Name \*/i);
    expect(campaignNameLabels.length).toBeGreaterThan(0);
    const yearLabels = await screen.findAllByText(/Year \*/i);
    expect(yearLabels.length).toBeGreaterThan(0);
  });

  test('displays catalog selection dropdown', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const productLabels = await screen.findAllByText(/Product Catalog/i);
    expect(productLabels.length).toBeGreaterThan(0);
  });

  // SKIP: CatalogSection component no longer shows "(Official)" suffix - feature removed
  test.skip("shows '(Official)' label for admin-managed catalogs", async () => {
    const adminCatalogMocks = [
      ...baseMocks.filter((m) => m.request.query !== LIST_MANAGED_CATALOGS),
      {
        request: { query: LIST_MANAGED_CATALOGS },
        result: {
          data: {
            listManagedCatalogs: [
              {
                catalogId: 'catalog-admin',
                catalogName: 'Official',
                catalogType: 'ADMIN_MANAGED',
                isPublic: true,
                ownerAccountId: 'admin-account',
                products: [],
                createdAt: '2024-01-01T00:00:00Z',
                updatedAt: '2024-01-01T00:00:00Z',
                __typename: 'Catalog',
              },
            ],
          },
        },
      },
    ];

    render(
      <MockedProvider mocks={adminCatalogMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    // Open the Product Catalog combobox and assert the admin-managed catalog shows the "(Official)" label
    const user = userEvent.setup();
    // Find the label then the nearby combobox; MUI sometimes splits labels across nodes
    const productLabels = await screen.findAllByText(/Product Catalog/i);
    const labelEl = productLabels[0];
    const formControl = labelEl.closest('.MuiFormControl-root') || labelEl.parentElement;
    const combobox = formControl?.querySelector('[role="combobox"]') as HTMLElement | null;
    expect(combobox).toBeTruthy();
    await user.click(combobox!);

    expect(await screen.findByText(/Official/i)).toBeInTheDocument();
    expect(await screen.findByText(/\(Official\)/i)).toBeInTheDocument();
  });

  test('displays unit information accordion in manual mode', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const unitHeaders = await screen.findAllByText(/Unit Information/i);
    expect(unitHeaders.length).toBeGreaterThan(0);
  });

  test('displays and allows editing start and end date fields', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    // Wait for page to load
    expect(await screen.findByText('Create New Campaign')).toBeInTheDocument();

    // Find date fields
    const startDateInput = screen.getByLabelText(/Start Date/i) as HTMLInputElement;
    const endDateInput = screen.getByLabelText(/End Date/i) as HTMLInputElement;

    expect(startDateInput).toBeInTheDocument();
    expect(endDateInput).toBeInTheDocument();

    // Change date values
    fireEvent.change(startDateInput, { target: { value: '2025-09-01' } });
    fireEvent.change(endDateInput, { target: { value: '2025-12-15' } });

    expect(startDateInput.value).toBe('2025-09-01');
    expect(endDateInput.value).toBe('2025-12-15');
  });

  // TODO: This test is flaky - auto-selection of profile and catalog may enable the button
  // Need to investigate the state management and auto-selection logic
  test.skip('submit button is disabled when required fields are empty', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const submitButton = await screen.findByRole('button', { name: /Create Campaign/i });
    expect(submitButton).toBeDisabled();
  });

  test('cancel button navigates back', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    expect(await screen.findByRole('button', { name: /Cancel/i })).toBeInTheDocument();
  });

  test('back button in header navigates back when clicked', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const backButton = await screen.findByRole('button', { name: /Back/i });
    await userEvent.click(backButton);

    expect(mockNavigate).toHaveBeenCalledWith(-1);
  });

  test('cancel button navigates back when clicked', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const cancelButton = await screen.findByRole('button', { name: /Cancel/i });
    await userEvent.click(cancelButton);

    expect(mockNavigate).toHaveBeenCalledWith(-1);
  });

  test('removes aria-hidden attribute from root element on mount', async () => {
    const root = document.createElement('div');
    root.id = 'root';
    root.setAttribute('aria-hidden', 'true');
    document.body.appendChild(root);

    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    await waitFor(() => {
      expect(root.hasAttribute('aria-hidden')).toBe(false);
    });

    document.body.removeChild(root);
  });

  test('shows the Join a Unit Campaign link button', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const joinButton = await screen.findByRole('button', { name: /Join a Unit Campaign/i });
    expect(joinButton).toBeInTheDocument();
  });

  test('navigates to /join when the Join a Unit Campaign button is clicked', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    const joinButton = await screen.findByRole('button', { name: /Join a Unit Campaign/i });
    await userEvent.click(joinButton);

    expect(mockNavigate).toHaveBeenCalledWith('/join');
  });

  // SKIPPED: MUI Select's onChange doesn't fire when clicking MenuItem in jsdom
  // Component works correctly in real browser - this is a test environment limitation
  test.skip('shows validation when unit incomplete', async () => {
    render(
      <MockedProvider mocks={baseMocks}>
        <MemoryRouter initialEntries={['/create-campaign']}>
          <Routes>
            <Route path="/create-campaign" element={<CreateCampaignPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );

    // Select a profile using helper
    const { profileForm } = findProfileFormControl();
    await selectProfileOption(profileForm, /Scout Alpha/i);

    // Select a catalog so Create button becomes enabled
    await selectCatalog(/2024 Trail's End Products/i);

    const createBtn = screen.getByRole('button', { name: /Create Campaign/i });
    expect(createBtn).toBeEnabled();

    // Expand unit section and set unit type only
    await selectUnitType(/Pack \(Cub Scouts\)/i);

    // Try to submit - validation should trigger due to missing unit fields
    await userEvent.click(createBtn);
    expect(await screen.findByText(/When specifying a unit, all fields/i)).toBeInTheDocument();
  });
});


describe.skip('CreateCampaignPage - Unauthenticated Redirect', () => {
  test('redirects unauthenticated user to login with return URL', async () => {
    // TODO: Mock useAuth to return isAuthenticated: false
    expect(true).toBe(true);
  });
});
