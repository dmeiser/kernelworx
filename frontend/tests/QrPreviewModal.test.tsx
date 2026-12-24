import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QrPreviewModal } from '../src/components/QrPreviewModal';

describe('QrPreviewModal', () => {
  it('renders the default title, QR image, and close action', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();

    render(<QrPreviewModal open onClose={onClose} methodName="Venmo" qrCodeUrl="https://example.com/qr.png" />);

    expect(screen.getByText('Payment QR Code - Venmo')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'QR code for Venmo' })).toHaveAttribute('src', 'https://example.com/qr.png');
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('renders custom title, children, and closeButtonTestId when provided', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();

    render(
      <QrPreviewModal
        open
        onClose={onClose}
        methodName="Wise"
        title="QR code for Wise"
        maxWidth="sm"
        closeButtonTestId="close-qr-preview"
      >
        <div data-testid="custom-qr-body">Loading preview</div>
      </QrPreviewModal>,
    );

    expect(screen.getByText('QR code for Wise')).toBeInTheDocument();
    expect(screen.getByTestId('custom-qr-body')).toHaveTextContent('Loading preview');
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    await user.click(screen.getByTestId('close-qr-preview'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
