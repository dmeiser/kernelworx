/**
 * UnitCampaignJoinInviteDialog tests
 *
 * The join-invite presentation shown to unit admins. Coverage:
 * - the QR payload: the `qrcode` module is mocked to capture the exact text
 *   handed to `toDataURL`, proving the QR encodes the canonical invite URL
 *   (`{origin}/join?code={joinCode}`) — the same URL the visible link shows
 *   and the Copy Link action copies (the real encode/decode round trip lives
 *   in tests/lib/unitCampaignJoinQrPayload.test.ts);
 * - the visible join code and invite link, plus the Copy Code / Copy Link
 *   clipboard actions;
 * - the inactive-campaign warning, the QR-generation failure fallback, the
 *   Close action, and the closed (null campaign) state.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

// Capture every payload the QR generator is asked to encode.
const { qrPayloads, mockToDataURL } = vi.hoisted(() => {
  const payloads: string[] = [];
  return {
    qrPayloads: payloads,
    mockToDataURL: vi.fn(async (text: string) => {
      payloads.push(text);
      return 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
    }),
  };
});

vi.mock('qrcode', () => ({
  default: {
    toDataURL: (text: string) => mockToDataURL(text),
  },
}));

import { UnitCampaignJoinInviteDialog } from '../../../src/components/units/UnitCampaignJoinInviteDialog';
import type { GqlUnitFieldsFragment } from '../../../src/types';

type UnitCampaign = GqlUnitFieldsFragment['campaigns'][number];

const makeCampaign = (overrides: Partial<UnitCampaign> = {}): UnitCampaign => ({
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
  memberships: [],
  ...overrides,
});

const renderDialog = (campaign: UnitCampaign | null, onClose = vi.fn()) =>
  render(<UnitCampaignJoinInviteDialog campaign={campaign} onClose={onClose} />);

const expectedInviteUrl = (joinCode: string) => `${window.location.origin}/join?code=${joinCode}`;

describe('UnitCampaignJoinInviteDialog', () => {
  beforeEach(() => {
    qrPayloads.length = 0;
    mockToDataURL.mockClear();
  });

  test('encodes the canonical invite URL into the QR code and renders it', async () => {
    renderDialog(makeCampaign({ joinCode: 'ABCD2345' }));

    // The payload handed to the QR generator is exactly the canonical URL.
    await waitFor(() => expect(qrPayloads).toEqual([expectedInviteUrl('ABCD2345')]));

    const qrImage = await screen.findByRole('img', {
      name: /Join invite QR code for Summer Campaign \(2026\)/,
    });
    expect(qrImage).toHaveAttribute('src', expect.stringContaining('data:image/png;base64,'));
  });

  test('shows the visible join code and the invite link the QR encodes', async () => {
    renderDialog(makeCampaign({ joinCode: 'JOIN123' }));

    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText('Join code')).toBeInTheDocument();
    expect(screen.getByText('JOIN123')).toBeInTheDocument();
    expect(screen.getByText(expectedInviteUrl('JOIN123'))).toBeInTheDocument();
    expect(screen.getByText(/encoded in the QR code/i)).toBeInTheDocument();
  });

  test('copies the join code and the invite link with their actions', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    renderDialog(makeCampaign({ joinCode: 'JOIN123' }));

    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: /Copy Code/i }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith('JOIN123'));

    await userEvent.click(within(dialog).getByRole('button', { name: /Copy Link/i }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(expectedInviteUrl('JOIN123')));
  });

  test('warns that an inactive campaign cannot be joined', async () => {
    renderDialog(makeCampaign({ isActive: false }));

    expect(
      await screen.findByText(/This campaign is inactive\. Sellers cannot join until it is reactivated\./i),
    ).toBeInTheDocument();
  });

  test('falls back to a copy-the-code alert when QR generation fails', async () => {
    mockToDataURL.mockRejectedValueOnce(new Error('encoder unavailable'));
    renderDialog(makeCampaign());

    expect(await screen.findByText(/QR code could not be generated/i)).toBeInTheDocument();
    // The code and link remain copyable even without the QR.
    expect(screen.getByText('JOIN123')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Copy Code/i })).toBeInTheDocument();
  });

  test('closes through the Close action and drops its content when closed', async () => {
    const onClose = vi.fn();
    const { rerender } = renderDialog(makeCampaign(), onClose);

    await userEvent.click(await screen.findByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalledTimes(1);

    // Closing unmounts the presentation's content (the empty dialog shell may
    // linger through MUI's exit transition; the content must be gone).
    rerender(<UnitCampaignJoinInviteDialog campaign={null} onClose={onClose} />);
    await waitFor(() => {
      expect(screen.queryByText('JOIN123')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument();
    });
  });
});
