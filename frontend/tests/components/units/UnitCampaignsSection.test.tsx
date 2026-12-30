/**
 * Tests for UnitCampaignsSection (Show & Sell, slice 2).
 *
 * Covers the empty state, the campaign row (identity, Active/Inactive chip,
 * catalog · seller-count, join code, roster with Remove), the join-code copy,
 * the create dialog (name / year / catalog picker via the real CatalogSection
 * and CampaignYearField) with its validation messages, the edit dialog, the
 * Active/Inactive toggle, and the three mutations — CREATE_UNIT_CAMPAIGN,
 * UPDATE_UNIT_CAMPAIGN (expectedVersion: campaign.version), and
 * REMOVE_UNIT_CAMPAIGN_MEMBERSHIP (expectedVersion: membership.version) —
 * each carrying a fresh idempotency key, plus their error paths.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { UnitCampaignsSection } from '../../../src/components/units/UnitCampaignsSection';
import {
  CREATE_UNIT_CAMPAIGN,
  UPDATE_UNIT_CAMPAIGN,
  REMOVE_UNIT_CAMPAIGN_MEMBERSHIP,
} from '../../../src/lib/unitGraphql';
import type {
  GqlUnitCampaign,
  GqlUnitCampaignMembership,
  GqlUnitFieldsFragment,
} from '../../../src/types';

// Controllable idempotency key so tests can assert reuse and rotation.
const mockCreateIdempotencyKey = vi.fn(() => 'test-idempotency-key');
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => mockCreateIdempotencyKey(),
}));

// The row's "Open Campaign" action navigates to the campaign detail page.
const mockNavigate = vi.fn();
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  };
});

// The create dialog's catalog picker draws on useCatalogsData; stub it with one
// public catalog so the picker is operable without the real queries.
vi.mock('../../../src/hooks/useCatalogsData', () => ({
  useCatalogsData: () => ({
    filteredPublicCatalogs: [
      { __typename: 'Catalog', catalogId: 'cat-1', catalogName: 'Catalog A' },
    ],
    filteredMyCatalogs: [],
    catalogsLoading: false,
  }),
}));

/** One seller membership; overrides replace individual fields. */
const makeMembership = (
  overrides: Partial<GqlUnitCampaignMembership> = {},
): GqlUnitCampaignMembership => ({
  __typename: 'UnitCampaignMembership',
  unitCampaignId: 'uc-1',
  unitId: 'unit-1',
  profileId: 'profile-1',
  campaignId: 'campaign-1',
  sellerName: 'Alice Seller',
  campaignName: 'Summer Campaign',
  status: 'ACTIVE',
  joinedByAccountId: 'acct-2',
  joinedAt: '2026-01-01T00:00:00.000Z',
  removedByAccountId: null,
  removedAt: null,
  version: 3,
  ...overrides,
});

/** One unit campaign; overrides replace individual fields. */
const makeCampaign = (overrides: Partial<GqlUnitCampaign> = {}): GqlUnitCampaign => ({
  __typename: 'UnitCampaign',
  unitCampaignId: 'uc-1',
  unitId: 'unit-1',
  campaignName: 'Summer Campaign',
  campaignYear: 2026,
  catalogId: 'cat-1',
  catalogName: 'Catalog A',
  joinCode: 'JOIN123',
  isActive: true,
  version: 5,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  memberships: [makeMembership()],
  ...overrides,
});

/** A full unit-fragment record; overrides replace individual fields. */
const makeUnit = (overrides: Partial<GqlUnitFieldsFragment> = {}): GqlUnitFieldsFragment => ({
  __typename: 'Unit',
  unitId: 'unit-1',
  unitType: 'Troop',
  unitNumber: 123,
  city: 'Springfield',
  state: 'IL',
  displayName: 'Springfield Troop 123',
  timezone: 'America/Chicago',
  splitDefault: 'EQUAL',
  councilNeedBasis: 'PHYSICAL_STOCK',
  adminCount: 2,
  activeInviteCount: 0,
  version: 7,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
  duplicateMetadataWarning: false,
  grants: [],
  invites: [],
  paymentMethods: [],
  campaigns: [],
  ...overrides,
});

/** Captured inputs for each mutation, reset between tests. */
let capturedCreateInput: Record<string, unknown> | undefined;
let capturedUpdateInput: Record<string, unknown> | undefined;
let capturedRemoveInput: Record<string, unknown> | undefined;

const createCampaignMock = (): MockedResponse => ({
  request: {
    query: CREATE_UNIT_CAMPAIGN,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCreateInput = vars.input;
      return true;
    },
  },
  result: { data: { createUnitCampaign: makeCampaign() } },
});

const updateCampaignMock = (): MockedResponse => ({
  request: {
    query: UPDATE_UNIT_CAMPAIGN,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedUpdateInput = vars.input;
      return true;
    },
  },
  result: { data: { updateUnitCampaign: makeCampaign() } },
});

const removeMembershipMock = (): MockedResponse => ({
  request: {
    query: REMOVE_UNIT_CAMPAIGN_MEMBERSHIP,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedRemoveInput = vars.input;
      return true;
    },
  },
  result: { data: { removeUnitCampaignMembership: makeMembership() } },
});

const updateCampaignErrorMock: MockedResponse = {
  request: { query: UPDATE_UNIT_CAMPAIGN, variables: () => true },
  error: new Error('update refused'),
};

const removeMembershipErrorMock: MockedResponse = {
  request: { query: REMOVE_UNIT_CAMPAIGN_MEMBERSHIP, variables: () => true },
  error: new Error('remove refused'),
};

function renderSection(
  unit = makeUnit(),
  mocks: MockedResponse[] = [],
  onUnitChanged = vi.fn(),
) {
  return render(
    <MockedProvider mocks={mocks}>
      <UnitCampaignsSection unit={unit} onUnitChanged={onUnitChanged} />
    </MockedProvider>,
  );
}

/** Opens the create dialog and fills name + catalog, leaving year at its default. */
const fillCreateDialog = async (user: ReturnType<typeof userEvent.setup>, name: string) => {
  await user.click(screen.getByRole('button', { name: /^create unit campaign$/i }));
  await user.type(screen.getByLabelText(/^Campaign Name/), name);
  await user.click(screen.getByLabelText(/Select Catalog/i));
  const option = await screen.findByRole('option', { name: 'Catalog A' });
  await user.click(option);
};

describe('UnitCampaignsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedCreateInput = undefined;
    capturedUpdateInput = undefined;
    capturedRemoveInput = undefined;
  });

  test('shows the empty state when the unit has no campaigns', () => {
    renderSection(makeUnit({ campaigns: [] }));

    expect(
      screen.getByText(/No campaigns yet\. Create one to let sellers join with its join code/i),
    ).toBeInTheDocument();
  });

  test('renders campaign identity, status chip, roster count, join code, and sellers', () => {
    renderSection(
      makeUnit({
        campaigns: [
          makeCampaign({
            campaignName: 'Summer Campaign',
            campaignYear: 2026,
            catalogName: 'Catalog A',
            isActive: true,
            joinCode: 'JOIN123',
            memberships: [makeMembership({ sellerName: 'Alice Seller', status: 'ACTIVE' })],
          }),
        ],
      }),
    );

    expect(screen.getByText(/Summer Campaign 2026/)).toBeInTheDocument();
    expect(screen.getByText('Active')).toBeInTheDocument();
    expect(screen.getByText(/Catalog A .* 1 seller/)).toBeInTheDocument();
    expect(screen.getByText(/Join code: JOIN123/)).toBeInTheDocument();
    expect(screen.getByText('Alice Seller')).toBeInTheDocument();
  });

  test('the Open Campaign action navigates to the campaign detail page', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit({ campaigns: [makeCampaign({ unitCampaignId: 'uc-1' })] }));

    await user.click(screen.getByRole('button', { name: /^open campaign$/i }));
    expect(mockNavigate).toHaveBeenCalledWith('/units/unit-1/campaigns/uc-1');
  });

  test('the Open Campaign action strips the UC# composite into the bare campaign segment', async () => {
    const user = userEvent.setup();
    // The database id arrives in composite form; the clean URL carries only
    // the campaign UUID (toUnitCampaignUrlId strips the UC#unitId# prefix).
    renderSection(makeUnit({ campaigns: [makeCampaign({ unitCampaignId: 'UC#unit-1#uc-1' })] }));

    await user.click(screen.getByRole('button', { name: /^open campaign$/i }));
    expect(mockNavigate).toHaveBeenCalledWith('/units/unit-1/campaigns/uc-1');
  });

  test('renders an Inactive chip and an Activate button for a paused campaign', () => {
    renderSection(
      makeUnit({ campaigns: [makeCampaign({ isActive: false })] }),
    );

    expect(screen.getByText('Inactive')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^activate$/i })).toBeInTheDocument();
  });

  test('renders the plural seller count and falls back to ids for missing names', () => {
    renderSection(
      makeUnit({
        campaigns: [
          makeCampaign({
            catalogName: null,
            memberships: [
              makeMembership({ sellerName: null, profileId: 'profile-1' }),
              makeMembership({ sellerName: 'Bob Seller', profileId: 'profile-2' }),
            ],
          }),
        ],
      }),
    );

    // A missing catalog name falls back to "Catalog <id>"; a missing seller
    // name falls back to "Profile <id>"; two sellers use the plural label.
    expect(screen.getByText(/Catalog cat-1 .* 2 sellers/)).toBeInTheDocument();
    expect(screen.getByText('Profile profile-1')).toBeInTheDocument();
    expect(screen.getByText('Bob Seller')).toBeInTheDocument();
  });

  test('copies the campaign join code to the clipboard', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    renderSection(makeUnit({ campaigns: [makeCampaign({ joinCode: 'JOIN123' })] }));

    fireEvent.click(screen.getByRole('button', { name: /^copy$/i }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('JOIN123');
    });
  });

  test('the Join Invite action opens the join-invite presentation with a QR code, code, and link', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit({ campaigns: [makeCampaign({ joinCode: 'JOIN123', campaignName: 'Summer Campaign', campaignYear: 2026 })] }));

    await user.click(screen.getByRole('button', { name: /^join invite$/i }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Join Invite')).toBeInTheDocument();
    // The scannable QR carries the canonical invite URL for this campaign.
    const qrImage = within(dialog).getByRole('img', {
      name: /Join invite QR code for Summer Campaign \(2026\)/,
    });
    expect(qrImage).toHaveAttribute('src', expect.stringContaining('data:image/png;base64,'));
    // The visible join code and the canonical link are both present and copyable.
    expect(within(dialog).getByText('JOIN123')).toBeInTheDocument();
    expect(within(dialog).getByText(`${window.location.origin}/join/JOIN123`)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /Copy Code/i })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: /Copy Link/i })).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Close' }));
    await waitFor(() => {
      expect(within(dialog).queryByText('JOIN123')).not.toBeInTheDocument();
    });
  });

  test('the Join Invite action sits inside the campaign row the e2e locator scopes to', () => {
    // The e2e campaign_row locator walks heading -> ancestor::div[2]
    // (header Stack -> outer row Stack) and clicks Join Invite through that
    // row: the join-code line (Copy / Join Invite) is a sibling of the header
    // line under the row root. This pins that DOM contract at the unit level
    // — a header-only scope (ancestor::div[1]) resolves to zero buttons and
    // times out in the browser, which is exactly the join-QR proof failure
    // class this test guards.
    renderSection(makeUnit({ campaigns: [makeCampaign({ joinCode: 'JOIN123' })] }));

    const heading = screen.getByRole('heading', { name: /Summer Campaign 2026/ });
    const headerStack = heading.closest('div');
    expect(headerStack).not.toBeNull();
    const rowRoot = (headerStack as HTMLElement).parentElement;
    expect(rowRoot?.tagName).toBe('DIV');

    // The row root contains the Join Invite action...
    expect(within(rowRoot as HTMLElement).getByRole('button', { name: /^join invite$/i })).toBeInTheDocument();
    // ...while the header-only scope does not — the under-scope that broke it.
    expect(within(headerStack as HTMLElement).queryByRole('button', { name: /^join invite$/i })).toBeNull();
  });

  test('the join-invite presentation warns when the campaign is inactive', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit({ campaigns: [makeCampaign({ isActive: false, joinCode: 'JOIN123' })] }));

    await user.click(screen.getByRole('button', { name: /^join invite$/i }));

    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText(/This campaign is inactive\. Sellers cannot join until it is reactivated\./i),
    ).toBeInTheDocument();
  });

  test('creates a unit campaign from the dialog with name, year, and catalog', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(makeUnit(), [createCampaignMock()], onUnitChanged);

    await fillCreateDialog(user, 'Summer Campaign');
    await user.click(screen.getByRole('button', { name: /^create campaign$/i }));

    await waitFor(() => {
      expect(capturedCreateInput).toBeDefined();
    });
    expect(capturedCreateInput).toMatchObject({
      unitId: 'unit-1',
      campaignName: 'Summer Campaign',
      campaignYear: new Date().getFullYear(),
      catalogId: 'cat-1',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('edits a campaign: renames it via UPDATE_UNIT_CAMPAIGN with expectedVersion', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ campaigns: [makeCampaign({ campaignName: 'Summer Campaign', version: 5 })] }),
      [updateCampaignMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^edit$/i }));
    await user.clear(screen.getByLabelText(/^Campaign Name/));
    await user.type(screen.getByLabelText(/^Campaign Name/), 'Fall Campaign');
    await user.click(screen.getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      unitCampaignId: 'uc-1',
      expectedVersion: 5,
      campaignName: 'Fall Campaign',
      campaignYear: 2026,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('toggles a campaign to inactive via UPDATE_UNIT_CAMPAIGN with expectedVersion', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ campaigns: [makeCampaign({ isActive: true, version: 5 })] }),
      [updateCampaignMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^deactivate$/i }));

    await waitFor(() => {
      expect(capturedUpdateInput).toBeDefined();
    });
    expect(capturedUpdateInput).toMatchObject({
      unitCampaignId: 'uc-1',
      expectedVersion: 5,
      isActive: false,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('removes a seller membership via REMOVE_UNIT_CAMPAIGN_MEMBERSHIP with its version', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({
        campaigns: [
          makeCampaign({
            version: 5,
            memberships: [makeMembership({ profileId: 'profile-1', version: 3, status: 'ACTIVE' })],
          }),
        ],
      }),
      [removeMembershipMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^remove$/i }));

    await waitFor(() => {
      expect(capturedRemoveInput).toBeDefined();
    });
    expect(capturedRemoveInput).toMatchObject({
      unitCampaignId: 'uc-1',
      profileId: 'profile-1',
      expectedVersion: 3,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('requires a campaign name before creating', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [createCampaignMock()]);

    await user.click(screen.getByRole('button', { name: /^create unit campaign$/i }));
    await user.click(screen.getByRole('button', { name: /^create campaign$/i }));

    await waitFor(() => {
      expect(screen.getByText('Campaign name is required')).toBeInTheDocument();
    });
    expect(capturedCreateInput).toBeUndefined();
  });

  test('requires a valid campaign year before creating', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [createCampaignMock()]);

    await user.click(screen.getByRole('button', { name: /^create unit campaign$/i }));
    await user.type(screen.getByLabelText(/^Campaign Name/), 'Summer Campaign');
    // Append a digit to the default 2020 -> 20201, outside the 2020-2050 window.
    await user.type(screen.getByLabelText(/^Campaign Year/), '1');
    await user.click(screen.getByRole('button', { name: /^create campaign$/i }));

    await waitFor(() => {
      expect(
        screen.getByText('Campaign year is required and must be a valid year'),
      ).toBeInTheDocument();
    });
    expect(capturedCreateInput).toBeUndefined();
  });

  test('requires a catalog before creating', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [createCampaignMock()]);

    await user.click(screen.getByRole('button', { name: /^create unit campaign$/i }));
    await user.type(screen.getByLabelText(/^Campaign Name/), 'Summer Campaign');
    await user.click(screen.getByRole('button', { name: /^create campaign$/i }));

    await waitFor(() => {
      expect(screen.getByText('Select a catalog to sell from')).toBeInTheDocument();
    });
    expect(capturedCreateInput).toBeUndefined();
  });

  test('dismisses the create-dialog form error with the alert close button', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [createCampaignMock()]);

    await user.click(screen.getByRole('button', { name: /^create unit campaign$/i }));
    await user.click(screen.getByRole('button', { name: /^create campaign$/i }));

    await waitFor(() => {
      expect(screen.getByText('Campaign name is required')).toBeInTheDocument();
    });

    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    await waitFor(() => {
      expect(screen.queryByText('Campaign name is required')).not.toBeInTheDocument();
    });
    // The dialog itself stays open.
    expect(screen.getByRole('heading', { name: 'Create Unit Campaign' })).toBeInTheDocument();
  });

  test('edit dialog rejects an empty name and an invalid year, and dismisses the error', async () => {
    const user = userEvent.setup();
    renderSection(
      makeUnit({
        campaigns: [makeCampaign({ campaignName: 'Summer Campaign', campaignYear: 2026, version: 5 })],
      }),
      [updateCampaignMock()],
    );

    await user.click(screen.getByRole('button', { name: /^edit$/i }));

    // Empty name: the edit dialog refuses with its own validation message.
    await user.clear(screen.getByLabelText(/^Campaign Name/));
    await user.click(screen.getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(screen.getByText('Campaign name is required')).toBeInTheDocument();
    });
    expect(capturedUpdateInput).toBeUndefined();

    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    await waitFor(() => {
      expect(screen.queryByText('Campaign name is required')).not.toBeInTheDocument();
    });

    // Invalid year: append a digit to the pre-filled 2026 -> 20261, out of range.
    await user.type(screen.getByLabelText(/^Campaign Name/), 'Summer Campaign');
    await user.type(screen.getByLabelText(/^Campaign Year/), '1');
    await user.click(screen.getByRole('button', { name: /^save changes$/i }));

    await waitFor(() => {
      expect(
        screen.getByText('Campaign year is required and must be a valid year'),
      ).toBeInTheDocument();
    });
    expect(capturedUpdateInput).toBeUndefined();
  });

  test('dismisses the mutation-error alert with the alert close button', async () => {
    const user = userEvent.setup();
    renderSection(
      makeUnit({ campaigns: [makeCampaign({ isActive: true, version: 5 })] }),
      [updateCampaignErrorMock],
    );

    await user.click(screen.getByRole('button', { name: /^deactivate$/i }));

    await waitFor(() => {
      expect(screen.getByText('update refused')).toBeInTheDocument();
    });

    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    await waitFor(() => {
      expect(screen.queryByText('update refused')).not.toBeInTheDocument();
    });
  });

  test('suppresses Remove action on REMOVED memberships and excludes them from active count', () => {
    renderSection(
      makeUnit({
        campaigns: [
          makeCampaign({
            memberships: [
              makeMembership({ sellerName: 'Alice Seller', profileId: 'p1', status: 'ACTIVE' }),
              makeMembership({ sellerName: 'Bob Removed', profileId: 'p2', status: 'REMOVED' }),
            ],
          }),
        ],
      }),
    );

    expect(screen.getByText(/Catalog A .* 1 seller/)).toBeInTheDocument();
    expect(screen.getByText('Bob Removed')).toBeInTheDocument();
    expect(screen.getByText('Removed')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /^remove$/i })).toHaveLength(1);
  });

  test('surfaces a mutation error inside the create dialog and triggers onUnitChanged for OCC recovery', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    const capturedKeys: string[] = [];
    let counter = 0;
    mockCreateIdempotencyKey.mockImplementation(() => `create-key-${++counter}`);

    const makeCaptureErrorMock = (): MockedResponse => ({
      request: {
        query: CREATE_UNIT_CAMPAIGN,
        variables: (vars: { input: { idempotencyKey: string } }) => {
          capturedKeys.push(vars.input.idempotencyKey);
          return true;
        },
      },
      error: new Error('create refused'),
    });

    renderSection(makeUnit(), [makeCaptureErrorMock(), makeCaptureErrorMock()], onUnitChanged);

    await fillCreateDialog(user, 'Summer Campaign');
    await user.click(screen.getByRole('button', { name: /^create campaign$/i }));

    const dialog = screen.getByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByText('create refused')).toBeInTheDocument();
    });
    expect(within(dialog).getByRole('heading', { name: 'Create Unit Campaign' })).toBeInTheDocument();
    expect(onUnitChanged).toHaveBeenCalledTimes(1);

    // Retry reuses the same idempotency key.
    await user.click(within(dialog).getByRole('button', { name: /^create campaign$/i }));
    await waitFor(() => expect(capturedKeys).toHaveLength(2));
    expect(capturedKeys[0]).toBe('create-key-1');
    expect(capturedKeys[1]).toBe('create-key-1');
    mockCreateIdempotencyKey.mockImplementation(() => 'test-idempotency-key');
  });

  test('surfaces a mutation error inside the edit dialog and triggers onUnitChanged for OCC recovery', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ campaigns: [makeCampaign({ campaignName: 'Summer Campaign', version: 5 })] }),
      [updateCampaignErrorMock],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^edit$/i }));
    await user.clear(screen.getByLabelText(/^Campaign Name/));
    await user.type(screen.getByLabelText(/^Campaign Name/), 'Fall Campaign');
    await user.click(screen.getByRole('button', { name: /^save changes$/i }));

    const dialog = screen.getByRole('dialog');
    await waitFor(() => {
      expect(within(dialog).getByText('update refused')).toBeInTheDocument();
    });
    expect(onUnitChanged).toHaveBeenCalledTimes(1);
  });

  test('surfaces a mutation error when toggling a campaign is refused and triggers onUnitChanged', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ campaigns: [makeCampaign({ isActive: true, version: 5 })] }),
      [updateCampaignErrorMock],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^deactivate$/i }));

    await waitFor(() => {
      expect(screen.getByText('update refused')).toBeInTheDocument();
    });
    expect(onUnitChanged).toHaveBeenCalledTimes(1);
  });

  test('surfaces a mutation error when removing a membership is refused and triggers onUnitChanged', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({
        campaigns: [
          makeCampaign({
            version: 5,
            memberships: [makeMembership({ profileId: 'profile-1', version: 3, status: 'ACTIVE' })],
          }),
        ],
      }),
      [removeMembershipErrorMock],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^remove$/i }));

    await waitFor(() => {
      expect(screen.getByText('remove refused')).toBeInTheDocument();
    });
    expect(onUnitChanged).toHaveBeenCalledTimes(1);
  });
});
