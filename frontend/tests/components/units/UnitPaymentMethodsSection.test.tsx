/**
 * Tests for UnitPaymentMethodsSection (Show & Sell, slice 2).
 *
 * The shared PaymentMethodsPanel is stubbed (its dialogs are owned by another
 * delegate); the stub exposes a button per callback so the section's mutation
 * wiring is exercised directly. Covers the panel mapping + unit-specific config
 * (reserved names, 50 cap, 'Deactivate' label, empty copy), the create /
 * rename / deactivate UPSERT inputs (expectedUnitVersion + idempotency key),
 * the QR upload flow (sha256Hex digest, pre-signed S3 POST, confirm with the
 * s3Key and digest), the QR delete, and the mutation / QR error alerts.
 */

import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { UnitPaymentMethodsSection } from '../../../src/components/units/UnitPaymentMethodsSection';
import {
  UPSERT_UNIT_PAYMENT_METHOD,
  REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
  DELETE_UNIT_PAYMENT_METHOD_QR_CODE,
} from '../../../src/lib/unitGraphql';
import type { GqlUnitFieldsFragment, GqlUnitPaymentMethod } from '../../../src/types';

// Fixed idempotency key so the captured mutation inputs are deterministic.
vi.mock('../../../src/lib/idempotency', () => ({
  createIdempotencyKey: () => 'test-idempotency-key',
}));

// Fixed SHA-256 digest for the QR upload flow.
vi.mock('../../../src/lib/sha256', () => ({
  sha256Hex: async () => 'test-digest',
}));

// Stub the shared panel: expose a button per callback so the section's
// mutation wiring is exercised. The factory is hoisted, so everything it
// needs is inlined here.
vi.mock('../../../src/components/PaymentMethodsPanel', () => {
  type Method = {
    id: string;
    name: string;
    qrCodeUrl: string | null;
    isBuiltIn: boolean;
    isActive: boolean;
  };
  // Fire-and-forget a callback; swallow a rejection so a refused mutation does
  // not surface as an unhandled promise rejection in the harness.
  const run = (fn: () => Promise<void>): void => {
    void fn().catch(() => undefined);
  };
  return {
    PaymentMethodsPanel: ({
      methods,
      reservedNames,
      maxCustomMethods,
      deleteLabel,
      emptyTitle,
      qrError,
      onClearQrError,
      onCreate,
      onUpdate,
      onDelete,
      onReactivate,
      onUploadQr,
      onDeleteQr,
    }: {
      methods: Method[];
      reservedNames: readonly string[];
      maxCustomMethods: number;
      deleteLabel: string;
      emptyTitle: string;
      qrError: string | null;
      onClearQrError: () => void;
      onCreate: (name: string) => Promise<void>;
      onUpdate: (method: Method, newName: string) => Promise<void>;
      onDelete: (method: Method) => Promise<void>;
      onReactivate?: (method: Method) => Promise<void>;
      onUploadQr: (method: Method, file: File) => Promise<void>;
      onDeleteQr: (method: Method) => Promise<void>;
    }) => (
      <div>
        <div data-testid="panel-config">
          <span data-testid="delete-label">{deleteLabel}</span>
          <span data-testid="reserved">{reservedNames.join(',')}</span>
          <span data-testid="cap">{maxCustomMethods}</span>
          <span data-testid="empty-title">{emptyTitle}</span>
        </div>
        <div data-testid="qr-error">{qrError ?? ''}</div>
        <button onClick={onClearQrError}>Clear QR Error</button>
        <button onClick={() => run(() => onCreate('Venmo'))}>Create Method</button>
        {methods.map((m) => (
          <div key={m.id}>
            <span>{m.name}</span>
            <button onClick={() => run(() => onUpdate(m, `${m.name} Renamed`))}>
              Update {m.id}
            </button>
            {m.isActive !== false && (
              <button onClick={() => run(() => onDelete(m))}>Deactivate {m.id}</button>
            )}
            {m.isActive === false && onReactivate && (
              <button onClick={() => run(() => onReactivate(m))}>Reactivate {m.id}</button>
            )}
            <button
              onClick={() =>
                run(() =>
                  onUploadQr(m, new File(['qr-bytes'], `${m.id}.png`, { type: 'image/png' })),
                )
              }
            >
              Upload QR {m.id}
            </button>
            <button onClick={() => run(() => onDeleteQr(m))}>Delete QR {m.id}</button>
          </div>
        ))}
      </div>
    ),
  };
});

/** One unit payment method; overrides replace individual fields. */
const makePaymentMethod = (overrides: Partial<GqlUnitPaymentMethod> = {}): GqlUnitPaymentMethod => ({
  __typename: 'UnitPaymentMethod',
  paymentMethodId: 'pm-1',
  displayName: 'Cash',
  isBuiltIn: true,
  isActive: true,
  hasQrCode: false,
  qrCodeUrl: null,
  version: 1,
  createdAt: '2026-01-01T00:00:00.000Z',
  updatedAt: '2026-01-02T00:00:00.000Z',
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
let capturedUpsertInput: Record<string, unknown> | undefined;
let capturedRequestUploadInput: Record<string, unknown> | undefined;
let capturedConfirmInput: Record<string, unknown> | undefined;
let capturedDeleteQrInput: Record<string, unknown> | undefined;

const upsertMock = (): MockedResponse => ({
  request: {
    query: UPSERT_UNIT_PAYMENT_METHOD,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedUpsertInput = vars.input;
      return true;
    },
  },
  result: { data: { upsertUnitPaymentMethod: makePaymentMethod() } },
});

const requestUploadMock = (): MockedResponse => ({
  request: {
    query: REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedRequestUploadInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      requestUnitPaymentMethodQrUpload: {
        uploadUrl: 'https://s3.example.com/presigned-upload',
        fields: '{"key":"value","x-amz-date":"2026"}',
        s3Key: 'qr/unit-1/pm-1.png',
        paymentMethodId: 'pm-1',
      },
    },
  },
});

const confirmUploadMock = (): MockedResponse => ({
  request: {
    query: CONFIRM_UNIT_PAYMENT_METHOD_QR_UPLOAD,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedConfirmInput = vars.input;
      return true;
    },
  },
  result: {
    data: {
      confirmUnitPaymentMethodQrUpload: makePaymentMethod({
        hasQrCode: true,
        qrCodeUrl: 'https://s3.example.com/qr/unit-1/pm-1.png',
      }),
    },
  },
});

const deleteQrMock = (): MockedResponse => ({
  request: {
    query: DELETE_UNIT_PAYMENT_METHOD_QR_CODE,
    variables: (vars: { input: Record<string, unknown> }) => {
      capturedDeleteQrInput = vars.input;
      return true;
    },
  },
  result: { data: { deleteUnitPaymentMethodQrCode: makePaymentMethod() } },
});

const upsertErrorMock: MockedResponse = {
  request: { query: UPSERT_UNIT_PAYMENT_METHOD, variables: () => true },
  error: new Error('upsert refused'),
};

const requestUploadErrorMock: MockedResponse = {
  request: { query: REQUEST_UNIT_PAYMENT_METHOD_QR_UPLOAD, variables: () => true },
  error: new Error('request refused'),
};

const deleteQrErrorMock: MockedResponse = {
  request: { query: DELETE_UNIT_PAYMENT_METHOD_QR_CODE, variables: () => true },
  error: new Error('delete refused'),
};

/** The pre-signed S3 POST stub; uploadFileToS3 fetches it. */
const mockFetch = vi.fn().mockResolvedValue({ ok: true });

function renderSection(
  unit = makeUnit(),
  mocks: MockedResponse[] = [],
  onUnitChanged = vi.fn(),
) {
  return render(
    <MockedProvider mocks={mocks}>
      <UnitPaymentMethodsSection unit={unit} onUnitChanged={onUnitChanged} />
    </MockedProvider>,
  );
}

describe('UnitPaymentMethodsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockFetch.mockClear();
    vi.stubGlobal('fetch', mockFetch);
    capturedUpsertInput = undefined;
    capturedRequestUploadInput = undefined;
    capturedConfirmInput = undefined;
    capturedDeleteQrInput = undefined;
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  test('maps unit payment methods onto panel rows and passes unit-specific config', () => {
    renderSection(
      makeUnit({
        paymentMethods: [
          makePaymentMethod({ displayName: 'Cash', isBuiltIn: true }),
          makePaymentMethod({
            paymentMethodId: 'pm-2',
            displayName: 'Venmo',
            isBuiltIn: false,
            isActive: true,
            hasQrCode: true,
            qrCodeUrl: 'https://s3.example.com/qr/unit-1/pm-2.png',
          }),
        ],
      }),
    );

    expect(screen.getByText('Cash')).toBeInTheDocument();
    expect(screen.getByText('Venmo')).toBeInTheDocument();
    expect(screen.getByTestId('delete-label')).toHaveTextContent('Deactivate');
    expect(screen.getByTestId('reserved')).toHaveTextContent('cash,check,other');
    expect(screen.getByTestId('cap')).toHaveTextContent('50');
    expect(screen.getByTestId('empty-title')).toHaveTextContent('No Payment Methods Yet');
  });

  test('creates a payment method with expectedUnitVersion and a fresh idempotency key', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(makeUnit(), [upsertMock()], onUnitChanged);

    await user.click(screen.getByRole('button', { name: /^create method$/i }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
    });
    expect(capturedUpsertInput).toMatchObject({
      unitId: 'unit-1',
      expectedUnitVersion: 7,
      displayName: 'Venmo',
      isActive: true,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('renames a payment method via upsert carrying its paymentMethodId', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ paymentMethods: [makePaymentMethod({ displayName: 'Venmo', isBuiltIn: false })] }),
      [upsertMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^update pm-1$/i }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
    });
    expect(capturedUpsertInput).toMatchObject({
      unitId: 'unit-1',
      expectedUnitVersion: 7,
      paymentMethodId: 'pm-1',
      displayName: 'Venmo Renamed',
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('deactivates a payment method via upsert with isActive false', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ paymentMethods: [makePaymentMethod({ displayName: 'Venmo', isBuiltIn: false })] }),
      [upsertMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^deactivate pm-1$/i }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
    });
    expect(capturedUpsertInput).toMatchObject({
      unitId: 'unit-1',
      expectedUnitVersion: 7,
      paymentMethodId: 'pm-1',
      isActive: false,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('uploads a QR code: digests the file, requests upload, POSTs to S3, and confirms', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ paymentMethods: [makePaymentMethod({ displayName: 'Venmo', isBuiltIn: false })] }),
      [requestUploadMock(), confirmUploadMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^upload qr pm-1$/i }));

    await waitFor(() => {
      expect(capturedConfirmInput).toBeDefined();
    });

    expect(capturedRequestUploadInput).toMatchObject({
      unitId: 'unit-1',
      paymentMethodId: 'pm-1',
      contentType: 'image/png',
      sha256Hex: 'test-digest',
      idempotencyKey: 'test-idempotency-key',
    });
    expect(capturedConfirmInput).toMatchObject({
      unitId: 'unit-1',
      paymentMethodId: 'pm-1',
      expectedUnitVersion: 7,
      uploadS3Key: 'qr/unit-1/pm-1.png',
      expectedSha256Hex: 'test-digest',
      idempotencyKey: 'test-idempotency-key',
    });
    expect(mockFetch).toHaveBeenCalledWith('https://s3.example.com/presigned-upload', expect.anything());
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('deletes a QR code with expectedUnitVersion and a fresh idempotency key', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({
        paymentMethods: [
          makePaymentMethod({ displayName: 'Venmo', isBuiltIn: false, hasQrCode: true, qrCodeUrl: 'https://s3.example.com/qr.png' }),
        ],
      }),
      [deleteQrMock()],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^delete qr pm-1$/i }));

    await waitFor(() => {
      expect(capturedDeleteQrInput).toBeDefined();
    });
    expect(capturedDeleteQrInput).toMatchObject({
      unitId: 'unit-1',
      paymentMethodId: 'pm-1',
      expectedUnitVersion: 7,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('surfaces a mutation error when creating a payment method is refused', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(makeUnit(), [upsertErrorMock], onUnitChanged);

    await user.click(screen.getByRole('button', { name: /^create method$/i }));

    await waitFor(() => {
      expect(screen.getByText('upsert refused')).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('reactivates an inactive payment method via upsert with isActive true and suppresses Deactivate', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({
        paymentMethods: [
          makePaymentMethod({ paymentMethodId: 'pm-inactive', displayName: 'Venmo', isBuiltIn: false, isActive: false }),
        ],
      }),
      [upsertMock()],
      onUnitChanged,
    );

    expect(screen.queryByRole('button', { name: /deactivate pm-inactive/i })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^reactivate pm-inactive$/i }));

    await waitFor(() => {
      expect(capturedUpsertInput).toBeDefined();
    });
    expect(capturedUpsertInput).toMatchObject({
      unitId: 'unit-1',
      expectedUnitVersion: 7,
      paymentMethodId: 'pm-inactive',
      isActive: true,
      idempotencyKey: 'test-idempotency-key',
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('surfaces a QR error when the upload request is refused', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({ paymentMethods: [makePaymentMethod({ displayName: 'Venmo', isBuiltIn: false })] }),
      [requestUploadErrorMock],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^upload qr pm-1$/i }));

    await waitFor(() => {
      expect(screen.getByTestId('qr-error')).toHaveTextContent('request refused');
    });
    expect(capturedConfirmInput).toBeUndefined();
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('surfaces a mutation error when deleting a QR code is refused and refreshes the unit', async () => {
    const user = userEvent.setup();
    const onUnitChanged = vi.fn();
    renderSection(
      makeUnit({
        paymentMethods: [
          makePaymentMethod({ displayName: 'Venmo', isBuiltIn: false, hasQrCode: true, qrCodeUrl: 'https://s3.example.com/qr.png' }),
        ],
      }),
      [deleteQrErrorMock],
      onUnitChanged,
    );

    await user.click(screen.getByRole('button', { name: /^delete qr pm-1$/i }));

    await waitFor(() => {
      expect(screen.getByText('delete refused')).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(onUnitChanged).toHaveBeenCalled();
    });
  });

  test('surfaces an S3 upload failure as a QR error', async () => {
    const user = userEvent.setup();
    // The pre-signed POST answers a failure; the section maps it to qrError.
    mockFetch.mockResolvedValueOnce({ ok: false });
    renderSection(
      makeUnit({ paymentMethods: [makePaymentMethod({ displayName: 'Venmo', isBuiltIn: false })] }),
      [requestUploadMock()],
    );

    await user.click(screen.getByRole('button', { name: /^upload qr pm-1$/i }));

    await waitFor(() => {
      expect(screen.getByTestId('qr-error')).toHaveTextContent('Failed to upload QR code to S3');
    });
    expect(capturedConfirmInput).toBeUndefined();
  });

  test('clears the QR error through the panel clear callback', async () => {
    const user = userEvent.setup();
    mockFetch.mockResolvedValueOnce({ ok: false });
    renderSection(
      makeUnit({ paymentMethods: [makePaymentMethod({ displayName: 'Venmo', isBuiltIn: false })] }),
      [requestUploadMock()],
    );

    await user.click(screen.getByRole('button', { name: /^upload qr pm-1$/i }));

    await waitFor(() => {
      expect(screen.getByTestId('qr-error')).toHaveTextContent('Failed to upload QR code to S3');
    });

    await user.click(screen.getByRole('button', { name: /^clear qr error$/i }));

    await waitFor(() => {
      expect(screen.getByTestId('qr-error').textContent).toBe('');
    });
  });

  test('dismisses the mutation-error alert with the alert close button', async () => {
    const user = userEvent.setup();
    renderSection(makeUnit(), [upsertErrorMock]);

    await user.click(screen.getByRole('button', { name: /^create method$/i }));

    await waitFor(() => {
      expect(screen.getByText('upsert refused')).toBeInTheDocument();
    });

    await user.click(within(screen.getByRole('alert')).getByRole('button'));

    await waitFor(() => {
      expect(screen.queryByText('upsert refused')).not.toBeInTheDocument();
    });
  });
});
