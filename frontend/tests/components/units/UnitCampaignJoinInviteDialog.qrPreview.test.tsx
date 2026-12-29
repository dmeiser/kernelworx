/**
 * UnitCampaignJoinInviteDialog — QR preview state-machine tests (FUNC-5).
 *
 * The sibling suite (UnitCampaignJoinInviteDialog.test.tsx) drives the real
 * `useQrDataUrl` hook against a mocked `qrcode` encoder and covers the payload,
 * copy actions, and the generation-failure fallback. This suite isolates the
 * preview's render decision by mocking the hook's return directly, because the
 * one frame that caused the reported flash — `loading === false` with
 * `qrDataUrl === null` before the generating effect has run — is not observable
 * through the real hook (its effect flips `loading` to true synchronously).
 *
 * The contract under test: an error alert appears ONLY for an actual generation
 * failure; while generating OR before any data URL exists, a spinner is shown.
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';

const { useQrDataUrlMock } = vi.hoisted(() => ({
  useQrDataUrlMock: vi.fn(),
}));

vi.mock('../../../src/hooks/useQrDataUrl', () => ({
  useQrDataUrl: (...args: unknown[]) => useQrDataUrlMock(...args),
}));

import { UnitCampaignJoinInviteDialog } from '../../../src/components/units/UnitCampaignJoinInviteDialog';
import type { UseQrDataUrlReturn } from '../../../src/hooks/useQrDataUrl';
import type { GqlUnitFieldsFragment } from '../../../src/types';

type UnitCampaign = GqlUnitFieldsFragment['campaigns'][number];

const campaign: UnitCampaign = {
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
};

const QR_DATA_URL = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

const hookReturn = (partial: Partial<UseQrDataUrlReturn>): UseQrDataUrlReturn => ({
  qrDataUrl: null,
  loading: false,
  error: null,
  generateQrCode: vi.fn(async () => null),
  ...partial,
});

const renderDialog = () => render(<UnitCampaignJoinInviteDialog campaign={campaign} onClose={vi.fn()} />);

const errorAlert = () => screen.queryByText(/QR code could not be generated/i);
const spinner = () => document.querySelector('[role="progressbar"]');
const qrImage = () => screen.queryByRole('img', { name: /Join invite QR code for Summer Campaign/ });

describe('UnitCampaignJoinInviteDialog QR preview states', () => {
  beforeEach(() => {
    useQrDataUrlMock.mockReset();
  });

  test('shows a spinner — not an error — on the initial frame (no data yet, not loading)', () => {
    // The exact reported flash: the hook has produced nothing and has not flipped
    // loading yet. The old render order treated this as a failure and showed the
    // error alert before the generating effect ran.
    useQrDataUrlMock.mockReturnValue(hookReturn({ qrDataUrl: null, loading: false, error: null }));
    renderDialog();

    expect(spinner()).toBeTruthy();
    expect(errorAlert()).not.toBeInTheDocument();
    expect(qrImage()).not.toBeInTheDocument();
  });

  test('shows a spinner while the QR is generating', () => {
    useQrDataUrlMock.mockReturnValue(hookReturn({ qrDataUrl: null, loading: true, error: null }));
    renderDialog();

    expect(spinner()).toBeTruthy();
    expect(errorAlert()).not.toBeInTheDocument();
  });

  test('shows the error alert only for an actual generation failure', () => {
    useQrDataUrlMock.mockReturnValue(hookReturn({ qrDataUrl: null, loading: false, error: new Error('encoder down') }));
    renderDialog();

    expect(errorAlert()).toBeInTheDocument();
    expect(spinner()).toBeFalsy();
    // The code and link stay copyable even without the QR image.
    expect(screen.getByText('JOIN123')).toBeInTheDocument();
  });

  test('renders the image once the data URL arrives', () => {
    useQrDataUrlMock.mockReturnValue(hookReturn({ qrDataUrl: QR_DATA_URL, loading: false, error: null }));
    renderDialog();

    expect(qrImage()).toBeInTheDocument();
    expect(errorAlert()).not.toBeInTheDocument();
    expect(spinner()).toBeFalsy();
  });
});
