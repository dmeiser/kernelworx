import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { describe, it, expect, vi } from 'vitest';
import { GraphQLError } from 'graphql';
import { CampaignSettingsPage } from '../src/pages/CampaignSettingsPage';
import {
  GET_CAMPAIGN,
  LIST_MANAGED_CATALOGS,
  LIST_MY_CATALOGS,
  DELETE_CAMPAIGN,
  UPDATE_CAMPAIGN,
} from '../src/lib/graphql';

const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

const mockCampaign = {
  campaignId: 'campaign-123',
  campaignName: 'Fall',
  campaignYear: 2025,
  startDate: '2025-09-01T00:00:00.000Z',
  endDate: '2025-12-01T23:59:59.999Z',
  catalogId: 'catalog-1',
  profileId: 'profile-123',
  sharedCampaignCode: 'PACK123F25',
};

const mockCatalogs = [
  { catalogId: 'catalog-1', catalogName: 'Official', catalogType: 'ADMIN_MANAGED', isDeleted: false },
];

const createMocks = (campaignOverrides: Record<string, unknown> = {}) => {
  const dbCampaignId = `CAMPAIGN#${mockCampaign.campaignId}`;
  const dbProfileId = `PROFILE#${mockCampaign.profileId}`;
  return [
    {
      request: { query: GET_CAMPAIGN, variables: { campaignId: dbCampaignId } },
      result: {
        data: {
          getCampaign: {
            ...mockCampaign,
            campaignId: dbCampaignId,
            profileId: dbProfileId,
            catalogId: mockCampaign.catalogId,
            activeUnitCampaignId: null,
            ...campaignOverrides,
            catalog: {
              catalogId: mockCatalogs[0].catalogId,
              catalogName: mockCatalogs[0].catalogName,
              catalogType: mockCatalogs[0].catalogType,
              isDeleted: mockCatalogs[0].isDeleted,
            },
          },
        },
      },
    },
    { request: { query: LIST_MANAGED_CATALOGS }, result: { data: { listManagedCatalogs: mockCatalogs } } },
    { request: { query: LIST_MY_CATALOGS }, result: { data: { listMyCatalogs: [] } } },
  ];
};

const renderWithMocks = (mocks: any[]) =>
  render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter
        initialEntries={[`/scouts/${mockCampaign.profileId}/campaigns/${mockCampaign.campaignId}/settings`]}
      >
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/settings" element={<CampaignSettingsPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );

describe('CampaignSettingsPage (core flows)', () => {
  it('shows Shared Campaign banner for shared campaigns', async () => {
    const mocks = createMocks();
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByText('Shared Campaign')).toBeTruthy());
  });

  it('shows confirmation dialog when changing campaign name on shared campaign', async () => {
    const mocks = createMocks();
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByLabelText('Campaign Name')).toBeTruthy());

    const nameInput = screen.getByLabelText('Campaign Name');
    fireEvent.change(nameInput, { target: { value: 'Winter' } });

    const save = screen.getByRole('button', { name: /save changes/i });
    fireEvent.click(save);

    await waitFor(() => expect(screen.getByText('Confirm Changes to Shared Campaign')).toBeTruthy());
  });

  it('allows changing start date', async () => {
    const mocks = createMocks();
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByLabelText('Start Date')).toBeTruthy());

    const startDateInput = screen.getByLabelText('Start Date');
    fireEvent.change(startDateInput, { target: { value: '2025-10-01' } });

    const save = screen.getByRole('button', { name: /save changes/i });
    expect(save).not.toBeDisabled();
  });

  it('allows changing end date', async () => {
    const mocks = createMocks();
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByLabelText(/End Date/i)).toBeTruthy());

    const endDateInput = screen.getByLabelText(/End Date/i);
    fireEvent.change(endDateInput, { target: { value: '2025-12-31' } });

    const save = screen.getByRole('button', { name: /save changes/i });
    expect(save).not.toBeDisabled();
  });

  it('shows delete confirmation dialog when delete button clicked', async () => {
    const mocks = createMocks();
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByText('Danger Zone')).toBeTruthy());

    const deleteButton = screen.getByRole('button', { name: /delete campaign/i });
    fireEvent.click(deleteButton);

    await waitFor(() => expect(screen.getByText('Delete Campaign?')).toBeTruthy());
    expect(screen.getByText(/permanently deleted/i)).toBeTruthy();
  });

  it('closes delete dialog when cancel clicked', async () => {
    const mocks = createMocks();
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByText('Danger Zone')).toBeTruthy());

    const deleteButton = screen.getByRole('button', { name: /delete campaign/i });
    fireEvent.click(deleteButton);

    await waitFor(() => expect(screen.getByText('Delete Campaign?')).toBeTruthy());

    const cancelButton = screen.getByRole('button', { name: /cancel/i });
    fireEvent.click(cancelButton);

    await waitFor(() => expect(screen.queryByText('Delete Campaign?')).toBeFalsy());
  });

  it('cancels unit change confirmation dialog', async () => {
    const mocks = createMocks();
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByLabelText('Campaign Name')).toBeTruthy());

    const nameInput = screen.getByLabelText('Campaign Name');
    fireEvent.change(nameInput, { target: { value: 'Winter' } });

    const save = screen.getByRole('button', { name: /save changes/i });
    fireEvent.click(save);

    await waitFor(() => expect(screen.getByText('Confirm Changes to Shared Campaign')).toBeTruthy());

    const cancelButton = screen.getByRole('button', { name: /cancel/i });
    fireEvent.click(cancelButton);

    await waitFor(() => expect(screen.queryByText('Confirm Changes to Shared Campaign')).toBeFalsy());
  });

  it("navigates to manage scout page when 'Manage Scout' button clicked", async () => {
    const mocks = createMocks();
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByText('Campaign Settings')).toBeTruthy());

    const manageButton = screen.getByRole('button', { name: /manage scout/i });
    fireEvent.click(manageButton);

    expect(mockNavigate).toHaveBeenCalledWith(`/scouts/${mockCampaign.profileId}/manage`);
  });

  it('saves changes when Save Anyway clicked on unit change confirmation', async () => {
    const dbCampaignId = `CAMPAIGN#${mockCampaign.campaignId}`;
    const dbProfileId = `PROFILE#${mockCampaign.profileId}`;
    const dbCatalogId = `CATALOG#${mockCampaign.catalogId}`;
    const mocks = [
      ...createMocks(),
      {
        request: {
          query: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId: dbCampaignId,
              campaignName: 'Winter',
              catalogId: dbCatalogId,
              isActive: true,
              startDate: '2025-09-01T00:00:00.000Z',
              endDate: '2025-12-01T00:00:00.000Z',
            },
          },
        },
        result: {
          data: {
            updateCampaign: {
              ...mockCampaign,
              campaignId: dbCampaignId,
              profileId: dbProfileId,
              campaignName: 'Winter',
              catalog: {
                catalogId: mockCatalogs[0].catalogId,
                catalogName: mockCatalogs[0].catalogName,
                catalogType: mockCatalogs[0].catalogType,
                isDeleted: mockCatalogs[0].isDeleted,
              },
            },
          },
        },
      },
    ];
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByLabelText('Campaign Name')).toBeTruthy());

    const nameInput = screen.getByLabelText('Campaign Name');
    fireEvent.change(nameInput, { target: { value: 'Winter' } });

    const save = screen.getByRole('button', { name: /save changes/i });
    fireEvent.click(save);

    await waitFor(() => expect(screen.getByText('Confirm Changes to Shared Campaign')).toBeTruthy());

    const saveAnywayButton = screen.getByRole('button', { name: /save anyway/i });
    fireEvent.click(saveAnywayButton);

    await waitFor(() => expect(screen.queryByText('Confirm Changes to Shared Campaign')).toBeFalsy());
  });

  it('deletes campaign when Delete Permanently clicked', async () => {
    const dbCampaignId = `CAMPAIGN#${mockCampaign.campaignId}`;
    const mocks = [
      ...createMocks(),
      {
        request: { query: DELETE_CAMPAIGN, variables: { campaignId: dbCampaignId } },
        result: { data: { deleteCampaign: { campaignId: dbCampaignId } } },
      },
    ];
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByText('Danger Zone')).toBeTruthy());

    const deleteButton = screen.getByRole('button', { name: /delete campaign/i });
    fireEvent.click(deleteButton);

    await waitFor(() => expect(screen.getByText('Delete Campaign?')).toBeTruthy());

    const deletePermanentlyButton = screen.getByRole('button', { name: /delete permanently/i });
    fireEvent.click(deletePermanentlyButton);

    await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith(`/scouts/${mockCampaign.profileId}/campaigns`));
  });

  it('shows surfaced error message when saving campaign fails', async () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const dbCampaignId = `CAMPAIGN#${mockCampaign.campaignId}`;
    const dbCatalogId = `CATALOG#${mockCampaign.catalogId}`;
    const mocks = [
      ...createMocks(),
      {
        request: {
          query: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId: dbCampaignId,
              campaignName: mockCampaign.campaignName,
              catalogId: dbCatalogId,
              isActive: false,
              startDate: '2025-09-01T00:00:00.000Z',
              endDate: '2025-12-01T00:00:00.000Z',
            },
          },
        },
        error: new Error('Update failed'),
      },
    ];
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByLabelText('Campaign Name')).toBeTruthy());

    const activeSwitch = screen.getByLabelText('Campaign is Active');
    fireEvent.click(activeSwitch);

    const save = screen.getByRole('button', { name: /save changes/i });
    fireEvent.click(save);

    await waitFor(() => expect(screen.getByText('Update failed')).toBeTruthy());

    const alertClose = screen.getByRole('button', { name: /close/i });
    fireEvent.click(alertClose);

    await waitFor(() => expect(screen.queryByText('Update failed')).not.toBeTruthy());

    consoleSpy.mockRestore();
  });

  it('shows fallback error alert when saving campaign fails without a message', async () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const dbCampaignId = `CAMPAIGN#${mockCampaign.campaignId}`;
    const dbCatalogId = `CATALOG#${mockCampaign.catalogId}`;
    const mocks = [
      ...createMocks(),
      {
        request: {
          query: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId: dbCampaignId,
              campaignName: mockCampaign.campaignName,
              catalogId: dbCatalogId,
              isActive: false,
              startDate: '2025-09-01T00:00:00.000Z',
              endDate: '2025-12-01T00:00:00.000Z',
            },
          },
        },
        error: new Error(''),
      },
    ];
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByLabelText('Campaign Name')).toBeTruthy());

    fireEvent.click(screen.getByLabelText('Campaign is Active'));
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(screen.getByText('Failed to save campaign changes. Please try again.')).toBeTruthy());

    consoleSpy.mockRestore();
  });

  it('surfaces the backend drift-guard message from a GraphQL validation error', async () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const driftMessage =
      'A joined Scout Campaign cannot change its catalog. Leave the Unit Campaign roster before changing the catalog.';
    const dbCampaignId = `CAMPAIGN#${mockCampaign.campaignId}`;
    const dbCatalogId = `CATALOG#${mockCampaign.catalogId}`;
    const mocks = [
      ...createMocks(),
      {
        request: {
          query: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId: dbCampaignId,
              campaignName: mockCampaign.campaignName,
              catalogId: dbCatalogId,
              isActive: false,
              startDate: '2025-09-01T00:00:00.000Z',
              endDate: '2025-12-01T00:00:00.000Z',
            },
          },
        },
        result: {
          errors: [new GraphQLError(driftMessage, { extensions: { code: 'INVALID_INPUT' } })],
        },
      },
    ];
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByLabelText('Campaign Name')).toBeTruthy());

    fireEvent.click(screen.getByLabelText('Campaign is Active'));
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(screen.getByText(driftMessage)).toBeTruthy());

    consoleSpy.mockRestore();
  });

  it('disables Product Catalog while actively joined to a Unit Campaign and still saves non-catalog fields', async () => {
    const dbCampaignId = `CAMPAIGN#${mockCampaign.campaignId}`;
    const dbProfileId = `PROFILE#${mockCampaign.profileId}`;
    const dbCatalogId = `CATALOG#${mockCampaign.catalogId}`;
    let updateCalled = false;
    const mocks = [
      ...createMocks({ unitCampaignId: 'uc-pack-101', activeUnitCampaignId: 'uc-pack-101' }),
      {
        request: {
          query: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId: dbCampaignId,
              campaignName: mockCampaign.campaignName,
              catalogId: dbCatalogId,
              isActive: false,
              startDate: '2025-09-01T00:00:00.000Z',
              endDate: '2025-12-01T00:00:00.000Z',
            },
          },
        },
        result: () => {
          updateCalled = true;
          return {
            data: {
              updateCampaign: {
                ...mockCampaign,
                campaignId: dbCampaignId,
                profileId: dbProfileId,
                isActive: false,
                unitCampaignId: 'uc-pack-101',
                activeUnitCampaignId: 'uc-pack-101',
                catalog: {
                  catalogId: mockCatalogs[0].catalogId,
                  catalogName: mockCatalogs[0].catalogName,
                  catalogType: mockCatalogs[0].catalogType,
                  isDeleted: mockCatalogs[0].isDeleted,
                },
              },
            },
          };
        },
      },
    ];
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByRole('combobox', { name: /product catalog/i })).toBeTruthy());

    expect(screen.getByRole('combobox', { name: /product catalog/i })).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByText('Leave the Unit Campaign roster before changing the catalog.')).toBeTruthy();

    fireEvent.click(screen.getByLabelText('Campaign is Active'));
    fireEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(updateCalled).toBe(true));
    expect(screen.queryByText('Failed to save campaign changes. Please try again.')).toBeNull();
  });

  it('keeps Product Catalog editable when unitCampaignId is retained after roster removal', async () => {
    const mocks = createMocks({ unitCampaignId: 'uc-old-pack-101', activeUnitCampaignId: null });
    renderWithMocks(mocks);

    await waitFor(() => expect(screen.getByRole('combobox', { name: /product catalog/i })).toBeTruthy());

    expect(screen.getByRole('combobox', { name: /product catalog/i })).not.toHaveAttribute('aria-disabled', 'true');
    expect(screen.queryByText('Leave the Unit Campaign roster before changing the catalog.')).toBeNull();
  });
});
