/**
 * Tests for PaymentMethodsPanel component
 */

import { describe, test, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Button } from '@mui/material';
import { PaymentMethodsPanel } from '../../src/components/PaymentMethodsPanel';
import type { PaymentMethodItem, PaymentMethodsPanelProps } from '../../src/components/PaymentMethodsPanel';
import { UNIT_RESERVED_NAMES } from '../../src/lib/paymentMethodValidation';

// Mock child components with interactive callbacks that surface the props
// the panel forwards, so the wiring can be asserted without MUI internals.
vi.mock('../../src/components/PaymentMethodCard', () => ({
  PaymentMethodCard: ({
    method,
    isReserved,
    isDeleting,
    isUploadingQR,
    onEdit,
    onDelete,
    onUploadQR,
    onDeleteQR,
  }: {
    method: { name: string; qrCodeUrl: string | null };
    isReserved: boolean;
    isDeleting: boolean;
    isUploadingQR: boolean;
    onEdit: () => void;
    onDelete: () => void;
    onUploadQR: () => void;
    onDeleteQR: () => void;
  }) => (
    <div
      data-testid={`card-${method.name}`}
      data-reserved={isReserved}
      data-deleting={isDeleting}
      data-uploading={isUploadingQR}
    >
      {method.name}
      <button data-testid={`edit-${method.name}`} onClick={onEdit}>
        Edit
      </button>
      <button data-testid={`delete-${method.name}`} onClick={onDelete}>
        Delete
      </button>
      <button data-testid={`upload-qr-${method.name}`} onClick={onUploadQR}>
        Upload QR
      </button>
      <button data-testid={`delete-qr-${method.name}`} onClick={onDeleteQR}>
        Delete QR
      </button>
    </div>
  ),
}));

vi.mock('../../src/components/CreatePaymentMethodDialog', () => ({
  CreatePaymentMethodDialog: ({
    open,
    onClose,
    onCreate,
    existingNames,
    isLoading,
    reservedNames,
  }: {
    open: boolean;
    onClose: () => void;
    onCreate: (name: string) => Promise<void>;
    existingNames: string[];
    isLoading: boolean;
    reservedNames: readonly string[];
  }) =>
    open ? (
      <div role="dialog">
        Create Payment Method
        <span data-testid="create-existing">{existingNames.join(',')}</span>
        <span data-testid="create-reserved">{reservedNames.join(',')}</span>
        <span data-testid="create-loading">{String(isLoading)}</span>
        <button
          data-testid="mock-create-submit"
          onClick={() => {
            void onCreate('NewMethod').catch(() => {});
          }}
        >
          Create
        </button>
        <button data-testid="mock-create-close" onClick={onClose}>
          Close
        </button>
      </div>
    ) : null,
}));

vi.mock('../../src/components/EditPaymentMethodDialog', () => ({
  EditPaymentMethodDialog: ({
    open,
    onClose,
    onUpdate,
    currentName,
    isLoading,
    reservedNames,
  }: {
    open: boolean;
    onClose: () => void;
    onUpdate: (oldName: string, newName: string) => Promise<void>;
    currentName: string;
    isLoading: boolean;
    reservedNames: readonly string[];
  }) =>
    open ? (
      <div role="dialog">
        Edit Payment Method: {currentName}
        <span data-testid="edit-reserved">{reservedNames.join(',')}</span>
        <span data-testid="edit-loading">{String(isLoading)}</span>
        <button
          data-testid="mock-edit-submit"
          onClick={() => {
            void onUpdate(currentName, 'RenamedMethod');
          }}
        >
          Update
        </button>
        <button data-testid="mock-edit-close" onClick={onClose}>
          Close
        </button>
      </div>
    ) : null,
}));

vi.mock('../../src/components/DeletePaymentMethodDialog', () => ({
  DeletePaymentMethodDialog: ({
    open,
    onClose,
    onDelete,
    methodName,
    isLoading,
  }: {
    open: boolean;
    onClose: () => void;
    onDelete: () => Promise<void>;
    methodName: string;
    isLoading: boolean;
  }) =>
    open ? (
      <div role="dialog">
        Delete: {methodName}
        <span data-testid="delete-loading">{String(isLoading)}</span>
        <button data-testid="mock-delete-confirm" onClick={() => { void onDelete(); }}>
          Confirm
        </button>
        <button data-testid="mock-delete-close" onClick={onClose}>
          Close
        </button>
      </div>
    ) : null,
}));

vi.mock('../../src/components/QRUploadDialog', () => ({
  QRUploadDialog: ({
    open,
    onClose,
    onUpload,
    methodName,
    isLoading,
    uploadError,
  }: {
    open: boolean;
    onClose: (event?: unknown, reason?: string) => void;
    onUpload: (file: File) => Promise<void>;
    methodName: string;
    isLoading: boolean;
    uploadError: string | null;
  }) =>
    open ? (
      <div role="dialog">
        QR Upload: {methodName}
        {uploadError && <span data-testid="qr-upload-error">{uploadError}</span>}
        <span data-testid="qr-loading">{String(isLoading)}</span>
        <button
          data-testid="mock-qr-upload"
          onClick={() => {
            void onUpload(new File(['qr'], 'qr.png', { type: 'image/png' })).catch(() => {});
          }}
        >
          Upload
        </button>
        <button data-testid="mock-qr-close" onClick={() => onClose()}>
          Close
        </button>
        <button data-testid="mock-qr-backdrop" onClick={() => onClose({}, 'backdropClick')}>
          Backdrop
        </button>
        <button data-testid="mock-qr-escape" onClick={() => onClose({}, 'escapeKeyDown')}>
          Escape
        </button>
      </div>
    ) : null,
}));

const venmo: PaymentMethodItem = { id: 'venmo', name: 'Venmo', qrCodeUrl: 'https://example.com/venmo.png' };
const paypal: PaymentMethodItem = { id: 'paypal', name: 'PayPal', qrCodeUrl: null };
const zelle: PaymentMethodItem = { id: 'zelle', name: 'Zelle', qrCodeUrl: null };

const stubProps = {
  onCreate: vi.fn().mockResolvedValue(undefined),
  onUpdate: vi.fn().mockResolvedValue(undefined),
  onDelete: vi.fn().mockResolvedValue(undefined),
  onUploadQr: vi.fn().mockResolvedValue(undefined),
  onDeleteQr: vi.fn().mockResolvedValue(undefined),
};

function renderPanel(overrides: Partial<PaymentMethodsPanelProps> = {}) {
  return render(<PaymentMethodsPanel {...stubProps} methods={[venmo, paypal]} {...overrides} />);
}

describe('PaymentMethodsPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe('states', () => {
    test('renders loading state', () => {
      renderPanel({ loading: true });
      expect(screen.getByRole('progressbar')).toBeInTheDocument();
    });

    test('renders query error', () => {
      renderPanel({ queryError: 'Network error' });
      expect(screen.getByText('Network error')).toBeInTheDocument();
    });

    test('renders methods sorted alphabetically', () => {
      renderPanel({ methods: [zelle, venmo, paypal] });
      const cards = screen.getAllByTestId(/^card-/);
      expect(cards.map((card) => card.getAttribute('data-testid'))).toEqual([
        'card-PayPal',
        'card-Venmo',
        'card-Zelle',
      ]);
    });

    test('renders default empty state', () => {
      renderPanel({ methods: [] });
      expect(screen.getByText('No Payment Methods Yet')).toBeInTheDocument();
      expect(screen.getByText(/Cash and Check are always available/i)).toBeInTheDocument();
    });

    test('renders custom empty state copy', () => {
      renderPanel({ methods: [], emptyTitle: 'No Unit Payment Methods', emptyMessage: 'Add unit methods below.' });
      expect(screen.getByText('No Unit Payment Methods')).toBeInTheDocument();
      expect(screen.getByText('Add unit methods below.')).toBeInTheDocument();
    });

    test('renders headerAction slot', () => {
      renderPanel({ headerAction: <Button data-testid="extra-action">Extra</Button> });
      expect(screen.getByTestId('extra-action')).toBeInTheDocument();
    });
  });

  describe('built-in and inactive items', () => {
    test('marks built-in and reserved-name items for the card', () => {
      const cash: PaymentMethodItem = { id: 'cash', name: 'Cash', qrCodeUrl: null, isBuiltIn: true };
      const check: PaymentMethodItem = { id: 'check', name: 'Check', qrCodeUrl: null };
      renderPanel({ methods: [cash, check, venmo] });
      expect(screen.getByTestId('card-Cash')).toHaveAttribute('data-reserved', 'true');
      expect(screen.getByTestId('card-Check')).toHaveAttribute('data-reserved', 'true');
      expect(screen.getByTestId('card-Venmo')).toHaveAttribute('data-reserved', 'false');
    });

    test('explicit isBuiltIn false overrides the reserved-name fallback', () => {
      const check: PaymentMethodItem = { id: 'check', name: 'Check', qrCodeUrl: null, isBuiltIn: false };
      renderPanel({ methods: [check] });
      expect(screen.getByTestId('card-Check')).toHaveAttribute('data-reserved', 'false');
    });

    test('shows an Inactive chip for inactive items', () => {
      const inactive: PaymentMethodItem = { id: 'venmo', name: 'Venmo', qrCodeUrl: null, isActive: false };
      renderPanel({ methods: [inactive, paypal] });
      expect(screen.getByText('Inactive')).toBeInTheDocument();
    });

    test('keeps isDeleting off global busy and ties it to QR deletion', () => {
      renderPanel({ busy: true, uploadingId: 'venmo', deletingQrId: 'paypal' });
      expect(screen.getByTestId('card-Venmo')).toHaveAttribute('data-uploading', 'true');
      expect(screen.getByTestId('card-PayPal')).toHaveAttribute('data-deleting', 'true');
      expect(screen.getByTestId('card-Venmo')).toHaveAttribute('data-deleting', 'false');
    });

    test('does not mark cards deleting when only busy is true', () => {
      renderPanel({ busy: true });
      expect(screen.getByTestId('card-Venmo')).toHaveAttribute('data-deleting', 'false');
      expect(screen.getByTestId('card-PayPal')).toHaveAttribute('data-deleting', 'false');
    });

    test('marks the target card deleting while method deletion is in flight', async () => {
      const user = userEvent.setup();
      let resolveDelete!: () => void;
      const onDelete = vi.fn(
        () =>
          new Promise<void>((resolve) => {
            resolveDelete = resolve;
          }),
      );
      renderPanel({ onDelete, busy: true });

      await user.click(screen.getByTestId('delete-Venmo'));
      await user.click(screen.getByTestId('mock-delete-confirm'));

      await waitFor(() => {
        expect(screen.getByTestId('card-Venmo')).toHaveAttribute('data-deleting', 'true');
      });
      expect(screen.getByTestId('card-PayPal')).toHaveAttribute('data-deleting', 'false');

      resolveDelete();
      await waitFor(() => {
        expect(screen.getByTestId('card-Venmo')).toHaveAttribute('data-deleting', 'false');
      });
    });

    test('renders Reactivate for inactive rows with onReactivate and suppresses Deactivate', async () => {
      const user = userEvent.setup();
      const onReactivate = vi.fn().mockResolvedValue(undefined);
      const inactiveVenmo = { ...venmo, isActive: false };
      renderPanel({
        methods: [inactiveVenmo, paypal],
        onReactivate,
        deleteLabel: 'Deactivate',
      });

      expect(screen.getByText('Inactive')).toBeInTheDocument();
      expect(screen.queryByTestId('delete-Venmo')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /deactivate venmo/i })).not.toBeInTheDocument();
      expect(screen.getByTestId('delete-PayPal')).toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: 'Reactivate' }));
      expect(onReactivate).toHaveBeenCalledWith(expect.objectContaining({ id: 'venmo' }));
    });

    test('does not render Reactivate when onReactivate is omitted or row is active', () => {
      const { unmount } = renderPanel({ methods: [{ ...venmo, isActive: false }], onReactivate: undefined });
      expect(screen.queryByRole('button', { name: 'Reactivate' })).not.toBeInTheDocument();
      unmount();

      const onReactivate = vi.fn().mockResolvedValue(undefined);
      renderPanel({ methods: [venmo], onReactivate });
      expect(screen.queryByRole('button', { name: 'Reactivate' })).not.toBeInTheDocument();
    });
  });

  describe('maxCustomMethods cap', () => {
    const addButton = () => screen.getByRole('button', { name: /add payment method/i });

    test('disables Add and shows a hint when the cap is reached', () => {
      renderPanel({ maxCustomMethods: 2 });
      expect(addButton()).toBeDisabled();
      expect(screen.getByText('Maximum of 2 payment methods reached.')).toBeInTheDocument();
    });

    test('does not count built-in items toward the cap', () => {
      const cash: PaymentMethodItem = { id: 'cash', name: 'Cash', qrCodeUrl: null, isBuiltIn: true };
      renderPanel({ methods: [cash, venmo, paypal], maxCustomMethods: 3 });
      expect(addButton()).toBeEnabled();
      expect(screen.queryByText(/Maximum of/)).not.toBeInTheDocument();
    });

    test('does not count inactive custom methods toward the cap', () => {
      renderPanel({
        methods: [{ ...venmo, isActive: false }],
        maxCustomMethods: 1,
      });
      expect(addButton()).toBeEnabled();
      expect(screen.queryByText(/Maximum of/)).not.toBeInTheDocument();
    });

    test('keeps Add enabled below the cap', () => {
      renderPanel({ maxCustomMethods: 5 });
      expect(addButton()).toBeEnabled();
      expect(screen.queryByText(/Maximum of/)).not.toBeInTheDocument();
    });

    test('opens the create dialog with existing names and default reserved names', async () => {
      const user = userEvent.setup();
      renderPanel({ methods: [venmo, paypal, zelle] });
      await user.click(addButton());
      expect(screen.getByText('Create Payment Method')).toBeInTheDocument();
      expect(screen.getByTestId('create-existing')).toHaveTextContent('PayPal,Venmo,Zelle');
      expect(screen.getByTestId('create-reserved')).toHaveTextContent('cash,check');
      await user.click(screen.getByTestId('mock-create-submit'));
      expect(stubProps.onCreate).toHaveBeenCalledWith('NewMethod');
    });
  });

  describe('reservedNames forwarding', () => {
    test('forwards UNIT_RESERVED_NAMES to the create and edit dialogs', async () => {
      const user = userEvent.setup();
      renderPanel({ reservedNames: UNIT_RESERVED_NAMES });
      await user.click(screen.getByRole('button', { name: /add payment method/i }));
      expect(screen.getByTestId('create-reserved')).toHaveTextContent('cash,check,other');
      await user.click(screen.getByTestId('mock-create-close'));
      await user.click(screen.getByTestId('edit-Venmo'));
      expect(screen.getByTestId('edit-reserved')).toHaveTextContent('cash,check,other');
    });
  });

  describe('dialog flows', () => {
    test('edit dialog receives the selected method and submits an update', async () => {
      const user = userEvent.setup();
      renderPanel();
      await user.click(screen.getByTestId('edit-Venmo'));
      expect(screen.getByText('Edit Payment Method: Venmo')).toBeInTheDocument();
      await user.click(screen.getByTestId('mock-edit-submit'));
      await waitFor(() => {
        expect(stubProps.onUpdate).toHaveBeenCalledWith(
          expect.objectContaining({ id: 'venmo', name: 'Venmo' }),
          'RenamedMethod',
        );
      });
    });

    test('closes the edit dialog', async () => {
      const user = userEvent.setup();
      renderPanel();
      await user.click(screen.getByTestId('edit-Venmo'));
      await user.click(screen.getByTestId('mock-edit-close'));
      expect(screen.queryByText(/Edit Payment Method/)).not.toBeInTheDocument();
    });

    test('delete dialog confirms deletion of the selected method', async () => {
      const user = userEvent.setup();
      renderPanel();
      await user.click(screen.getByTestId('delete-Venmo'));
      expect(screen.getByText('Delete: Venmo')).toBeInTheDocument();
      await user.click(screen.getByTestId('mock-delete-confirm'));
      await waitFor(() => {
        expect(stubProps.onDelete).toHaveBeenCalledWith(expect.objectContaining({ id: 'venmo' }));
      });
    });

    test('closes the delete dialog', async () => {
      const user = userEvent.setup();
      renderPanel();
      await user.click(screen.getByTestId('delete-Venmo'));
      await user.click(screen.getByTestId('mock-delete-close'));
      expect(screen.queryByText(/Delete: Venmo/)).not.toBeInTheDocument();
    });

    test('QR dialog uploads a file for the selected method', async () => {
      const user = userEvent.setup();
      renderPanel();
      await user.click(screen.getByTestId('upload-qr-PayPal'));
      expect(screen.getByText('QR Upload: PayPal')).toBeInTheDocument();
      await user.click(screen.getByTestId('mock-qr-upload'));
      await waitFor(() => {
        expect(stubProps.onUploadQr).toHaveBeenCalledWith(
          expect.objectContaining({ id: 'paypal', name: 'PayPal' }),
          expect.any(File),
        );
      });
    });

    test('closes the QR dialog and clears the QR error', async () => {
      const user = userEvent.setup();
      const onClearQrError = vi.fn();
      renderPanel({ qrError: 'stale error', onClearQrError });
      await user.click(screen.getByTestId('upload-qr-PayPal'));
      expect(screen.getByTestId('qr-upload-error')).toHaveTextContent('stale error');
      expect(onClearQrError).toHaveBeenCalledTimes(1);
      await user.click(screen.getByTestId('mock-qr-close'));
      expect(screen.queryByText(/QR Upload: PayPal/)).not.toBeInTheDocument();
      expect(onClearQrError).toHaveBeenCalledTimes(2);
    });

    test('delete QR button calls onDeleteQr directly', async () => {
      const user = userEvent.setup();
      renderPanel();
      await user.click(screen.getByTestId('delete-qr-Venmo'));
      await waitFor(() => {
        expect(stubProps.onDeleteQr).toHaveBeenCalledWith(expect.objectContaining({ id: 'venmo' }));
      });
    });

    test('busy marks the dialogs as loading', async () => {
      const user = userEvent.setup();
      renderPanel({ busy: true });
      await user.click(screen.getByRole('button', { name: /add payment method/i }));
      expect(screen.getByTestId('create-loading')).toHaveTextContent('true');
    });

    test('deletingQrId in flight marks dialogs loading', async () => {
      const user = userEvent.setup();
      renderPanel({ deletingQrId: 'venmo' });
      await user.click(screen.getByRole('button', { name: /add payment method/i }));
      expect(screen.getByTestId('create-loading')).toHaveTextContent('true');
    });

    test('catches onDeleteQr rejections and prevents overlapping QR deletes', async () => {
      let rejectFirst!: (reason: unknown) => void;
      const onDeleteQr = vi
        .fn()
        .mockImplementationOnce(
          () =>
            new Promise<void>((_resolve, reject) => {
              rejectFirst = reject;
            }),
        )
        .mockResolvedValue(undefined);
      const unhandled = vi.fn();
      window.addEventListener('unhandledrejection', unhandled);

      try {
        renderPanel({ onDeleteQr });
        fireEvent.click(screen.getByTestId('delete-qr-Venmo'));
        fireEvent.click(screen.getByTestId('delete-qr-PayPal'));
        expect(onDeleteQr).toHaveBeenCalledTimes(1);

        rejectFirst(new Error('QR delete rejected'));
        await waitFor(() => {
          expect(screen.getByTestId('delete-qr-Venmo')).toBeInTheDocument();
        });
        await new Promise((resolve) => setTimeout(resolve, 20));
        expect(unhandled).not.toHaveBeenCalled();

        fireEvent.click(screen.getByTestId('delete-qr-PayPal'));
        await waitFor(() => {
          expect(onDeleteQr).toHaveBeenCalledTimes(2);
        });
      } finally {
        window.removeEventListener('unhandledrejection', unhandled);
      }
    });

    test('blocks QR dialog Escape and backdrop close while loading but allows close after load', async () => {
      const user = userEvent.setup();
      const { unmount } = renderPanel({ busy: true });
      await user.click(screen.getByTestId('upload-qr-PayPal'));
      expect(screen.getByTestId('qr-loading')).toHaveTextContent('true');

      await user.click(screen.getByTestId('mock-qr-backdrop'));
      await user.click(screen.getByTestId('mock-qr-escape'));
      expect(screen.getByText('QR Upload: PayPal')).toBeInTheDocument();
      unmount();

      renderPanel();
      await user.click(screen.getByTestId('upload-qr-PayPal'));
      await user.click(screen.getByTestId('mock-qr-backdrop'));
      expect(screen.queryByText('QR Upload: PayPal')).not.toBeInTheDocument();
    });
  });

  describe('deleteLabel', () => {
    test('custom deleteLabel renders a parameterized confirmation dialog', async () => {
      const user = userEvent.setup();
      renderPanel({ deleteLabel: 'Deactivate' });
      await user.click(screen.getByTestId('delete-Venmo'));
      expect(screen.getByText('Deactivate Payment Method')).toBeInTheDocument();
      expect(screen.getByText(/are you sure you want to deactivate the payment method/i)).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'Deactivate' }));
      await waitFor(() => {
        expect(stubProps.onDelete).toHaveBeenCalledWith(expect.objectContaining({ id: 'venmo' }));
      });
    });
  });
});
