/**
 * Tests for UnitAccessSection (Show & Sell, slice 2).
 *
 * Covers the admin list (grant-holder label fallbacks, the sole-admin caption
 * with Revoke disabled), pending invites (Copy Code / Copy Link clipboard
 * writes — the link is the canonical /accept-invite/unit/:code slash path with
 * no query string — and Revoke), the "No pending invites." empty state, the
 * 20-invite cap
 * caption and disabled create form, the 1-14 day expiry validation, and the
 * three mutations (CREATE_UNIT_INVITE, REVOKE_UNIT_INVITE,
 * REVOKE_UNIT_ACCESS_GRANT) each carrying a fresh idempotency key (mocked to a
 * fixed value) plus their mutation-error alerts.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { UnitAccessSection } from '../../../src/components/units/UnitAccessSection';
import {
  CREATE_UNIT_INVITE,
  REVOKE_UNIT_ACCESS_GRANT,
  REVOKE_UNIT_INVITE,
} from '../../../src/lib/unitGraphql';
import type {
  GqlUnitAccessGrant,
  GqlUnitFieldsFragment,
  GqlUnitInvite,
} from '../../../src/types';

// Controllable idempotency key so tests can assert reuse and rotation.
const mockCreateIdempotencyKey = vi.fn(() => 'test-idempotency-key');
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => mockCreateIdempotencyKey(),
}));

/** One access grant; overrides replace individual fields. */
const makeGrant = (overrides: Partial<GqlUnitAccessGrant> = {}): GqlUnitAccessGrant => ({
  __typename: 'UnitAccessGrant',
  unitId: 'unit-1',
  accountId: 'acct-1',
  role: 'UNIT_ADMIN',
  email: null,
  displayName: null,
  createdByAccountId: 'acct-0',
  createdAt: '2026-01-01T00:00:00.000Z',
  ...overrides,
});

/** One pending invite; overrides replace individual fields. */
const makeInvite = (overrides: Partial<GqlUnitInvite> = {}): GqlUnitInvite => ({
  __typename: 'UnitInvite',
  inviteCode: 'INVITE-CODE-1',
  unitId: 'unit-1',
  createdByAccountId: 'acct-0',
  createdAt: '2026-01-01T00:00:00.000Z',
  expiresAt: '2026-02-01T00:00:00.000Z',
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
let capturedRevokeGrantInput: Record<string, unknown> | undefined;
let capturedRevokeInviteInput: Record<string, unknown> | undefined;
let capturedCreateInviteInput: Record<string, unknown> | undefined;

const revokeGrantMock = (): MockedResponse => ({
  request: {
    query: REVOKE_UNIT_ACCESS_GRANT,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedRevokeGrantInput = vars.input;
      return true;
    },
  },
  result: { data: { revokeUnitAccessGrant: true } },
});

const revokeInviteMock = (): MockedResponse => ({
  request: {
    query: REVOKE_UNIT_INVITE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedRevokeInviteInput = vars.input;
      return true;
    },
  },
  result: { data: { revokeUnitInvite: true } },
});

const createInviteMock = (): MockedResponse => ({
  request: {
    query: CREATE_UNIT_INVITE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedCreateInviteInput = vars.input;
      return true;
    },
  },
  result: { data: { createUnitInvite: makeInvite() } },
});

const revokeGrantErrorMock: MockedResponse = {
  request: { query: REVOKE_UNIT_ACCESS_GRANT, variables: () => true },
  error: new Error('revoke refused'),
};

const revokeInviteErrorMock: MockedResponse = {
  request: { query: REVOKE_UNIT_INVITE, variables: () => true },
  error: new Error('revoke refused'),
};

const createInviteErrorMock: MockedResponse = {
  request: { query: CREATE_UNIT_INVITE, variables: () => true },
  error: new Error('create refused'),
};

function renderSection(
  unit = makeUnit(),
  mocks: MockedResponse[] = [],
  onUnitChanged = vi.fn(),
) {
  return render(
    <MockedProvider mocks={mocks}>
      <UnitAccessSection unit={unit} onUnitChanged={onUnitChanged} />
    </MockedProvider>,
  );
}

describe('UnitAccessSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    capturedRevokeGrantInput = undefined;
    capturedRevokeInviteInput = undefined;
    capturedCreateInviteInput = undefined;
  });

  test('labels grant holders by display name, email, or account id', () => {
    renderSection(
      makeUnit({
        adminCount: 3,
        grants: [
          makeGrant({ accountId: 'acct-1', displayName: 'Alice' }),
          makeGrant({ accountId: 'acct-2', email: 'bob@example.com' }),
          makeGrant({ accountId: 'acct-3' }),
        ],
      }),
    );

    expect(screen.getByText('Alice')).toBeInTheDocument();
    expect(screen.getByText('bob@example.com')).toBeInTheDocument();
    expect(screen.getByText('Account acct-3')).toBeInTheDocument();
  });

  test('disables Revoke and shows the sole-admin caption when the caller is the only admin', () => {
    renderSection(
      makeUnit({
        adminCount: 1,
        grants: [makeGrant({ accountId: 'acct-1', displayName: 'Alice' })],
      }),
    );

    expect(
      screen.getByText(/You are the only unit admin, so access cannot be removed/i),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^revoke$/i })).toBeDisabled();
  });

  test('revokes a grant with the target account and a fresh idempotency key', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ grants: [makeGrant({ accountId: 'acct-2', displayName: 'Bob' })] }),
      [revokeGrantMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^revoke$/i }));

    await waitFor(() => {
      expect(capturedRevokeGrantInput).toBeDefined();
    });
    expect(capturedRevokeGrantInput).toMatchObject({
      unitId: 'unit-1',
      targetAccountId: 'acct-2',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('copies an invite code and its accept-invite link to the clipboard', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    renderSection(
      makeUnit({ invites: [makeInvite({ inviteCode: 'INVITE-CODE-1' })] }),
    );

    fireEvent.click(screen.getByRole('button', { name: /^copy code$/i }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith('INVITE-CODE-1');
    });

    fireEvent.click(screen.getByRole('button', { name: /^copy link$/i }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(
        `${window.location.origin}/accept-invite/unit/INVITE-CODE-1`,
      );
    });
    // The canonical slash URL is clean: the code rides the path segment, with
    // no ?mode= and no &code= query string.
    const linkUrl = writeText.mock.calls[1][0];
    expect(linkUrl).not.toContain('?');
    expect(linkUrl).not.toContain('mode=');
  });

  test('percent-encodes the invite code into the copy-link slash path', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    renderSection(makeUnit({ invites: [makeInvite({ inviteCode: 'UNIT/CODE 1' })] }));

    fireEvent.click(screen.getByRole('button', { name: /^copy link$/i }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(
        `${window.location.origin}/accept-invite/unit/${encodeURIComponent('UNIT/CODE 1')}`,
      );
    });
  });

  test('revokes an invite with its code and a fresh idempotency key', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ invites: [makeInvite({ inviteCode: 'INVITE-CODE-1' })] }),
      [revokeInviteMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^revoke$/i }));

    await waitFor(() => {
      expect(capturedRevokeInviteInput).toBeDefined();
    });
    expect(capturedRevokeInviteInput).toMatchObject({
      unitId: 'unit-1',
      inviteCode: 'INVITE-CODE-1',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('shows the empty-invites message when there are no pending invites', () => {
    renderSection(makeUnit({ invites: [] }));

    expect(screen.getByText('No pending invites.')).toBeInTheDocument();
  });

  test('creates an invite with the parsed expiry days, resets the form, and reports success', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(makeUnit(), [createInviteMock()], onUnitChanged);

    await user.type(screen.getByLabelText(/^Days Until Invite Expires/), '7');
    await user.click(screen.getByRole('button', { name: /^create invite$/i }));

    await waitFor(() => {
      expect(capturedCreateInviteInput).toBeDefined();
    });
    expect(capturedCreateInviteInput).toMatchObject({
      unitId: 'unit-1',
      expiresInDays: 7,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });

    await waitFor(() => {
      expect(
        (screen.getByLabelText(/^Days Until Invite Expires/) as HTMLInputElement).value,
      ).toBe('');
    });
  });

  test('rejects an expiry outside the 1-14 day window without mutating', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [createInviteMock()]);

    await user.type(screen.getByLabelText(/^Days Until Invite Expires/), '15');
    await user.click(screen.getByRole('button', { name: /^create invite$/i }));

    await waitFor(() => {
      expect(
        screen.getByText('Invite expiry must be between 1 and 14 days'),
      ).toBeInTheDocument();
    });
    expect(capturedCreateInviteInput).toBeUndefined();
  });

  test('rejects non-digit expiry strings without mutating', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [createInviteMock()]);

    const input = screen.getByLabelText(/^Days Until Invite Expires/);
    fireEvent.change(input, { target: { value: '7.5' } });
    await user.click(screen.getByRole('button', { name: /^create invite$/i }));

    await waitFor(() => {
      expect(
        screen.getByText('Invite expiry must be between 1 and 14 days'),
      ).toBeInTheDocument();
    });
    expect(capturedCreateInviteInput).toBeUndefined();
  });

  test('reuses the invite idempotency key across retries and rotates on input change', async () => {
    const user = userEvent.setup();
    const capturedKeys: string[] = [];
    let counter = 0;
    mockCreateIdempotencyKey.mockImplementation(() => `invite-key-${++counter}`);

    const makeCaptureErrorMock = (): MockedResponse => ({
      request: {
        query: CREATE_UNIT_INVITE,
        variables: (vars: { input: { idempotencyKey: string } }) => {
          capturedKeys.push(vars.input.idempotencyKey);
          return true;
        },
      },
      error: new Error('create refused'),
    });

    renderSection(makeUnit(), [makeCaptureErrorMock(), makeCaptureErrorMock(), makeCaptureErrorMock()]);

    await user.type(screen.getByLabelText(/^Days Until Invite Expires/), '7');
    await user.click(screen.getByRole('button', { name: /^create invite$/i }));
    await waitFor(() => expect(screen.getByText('create refused')).toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: /^create invite$/i }));
    await waitFor(() => expect(capturedKeys).toHaveLength(2));
    expect(capturedKeys[0]).toBe('invite-key-1');
    expect(capturedKeys[1]).toBe('invite-key-1');
    await waitFor(() => expect(screen.getByLabelText(/^Days Until Invite Expires/)).toBeEnabled());

    await user.clear(screen.getByLabelText(/^Days Until Invite Expires/));
    await user.type(screen.getByLabelText(/^Days Until Invite Expires/), '8');
    await user.click(screen.getByRole('button', { name: /^create invite$/i }));
    await waitFor(() => expect(capturedKeys).toHaveLength(3));
    expect(capturedKeys[2]).toBe('invite-key-2');
    mockCreateIdempotencyKey.mockImplementation(() => 'test-idempotency-key');
  });

  test('dismisses the alert with the alert close button', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [createInviteMock()]);

    await user.type(screen.getByLabelText(/^Days Until Invite Expires/), '15');
    await user.click(screen.getByRole('button', { name: /^create invite$/i }));

    await waitFor(() => {
      expect(
        screen.getByText('Invite expiry must be between 1 and 14 days'),
      ).toBeInTheDocument();
    });

    // The alert's close button clears both the form and mutation errors.
    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    await waitFor(() => {
      expect(
        screen.queryByText('Invite expiry must be between 1 and 14 days'),
      ).not.toBeInTheDocument();
    });
  });

  test('caps active invites: shows the cap caption and disables the create form', () => {
    renderSection(makeUnit({ activeInviteCount: 20 }));

    expect(
      screen.getByText(/This unit already has 20 active invites/i),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^create invite$/i })).toBeDisabled();
  });

  test('surfaces a mutation error when revoking a grant is refused', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ grants: [makeGrant({ accountId: 'acct-2', displayName: 'Bob' })] }),
      [revokeGrantErrorMock],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^revoke$/i }));

    await waitFor(() => {
      expect(screen.getByText('revoke refused')).toBeInTheDocument();
    });
    expect(onUnitChanged).not.toHaveBeenCalled();
  });

  test('surfaces a mutation error when creating an invite is refused', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [createInviteErrorMock]);

    await user.type(screen.getByLabelText(/^Days Until Invite Expires/), '7');
    await user.click(screen.getByRole('button', { name: /^create invite$/i }));

    await waitFor(() => {
      expect(screen.getByText('create refused')).toBeInTheDocument();
    });
  });

  test('surfaces a mutation error when revoking an invite is refused', async () => {
    const user = userEvent.setup();
    renderSection(
      makeUnit({ invites: [makeInvite({ inviteCode: 'INVITE-CODE-1' })] }),
      [revokeInviteErrorMock],
    );

    await user.click(screen.getByRole('button', { name: /^revoke$/i }));

    await waitFor(() => {
      expect(screen.getByText('revoke refused')).toBeInTheDocument();
    });
  });
});
