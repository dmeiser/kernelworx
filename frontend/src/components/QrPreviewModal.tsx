import React from 'react';
import { Button, Dialog, DialogActions, DialogContent, DialogTitle, type DialogProps } from '@mui/material';
import { QrCodeImage } from './QrCodeImage';

export interface QrPreviewModalProps {
  open: boolean;
  onClose: () => void;
  methodName: string;
  qrCodeUrl?: string | null;
  title?: string;
  maxWidth?: DialogProps['maxWidth'];
  maxHeight?: number;
  closeButtonTestId?: string;
  children?: React.ReactNode;
}

function renderPreviewContent(
  children: React.ReactNode,
  qrCodeUrl: string | null | undefined,
  methodName: string,
  maxHeight = 300,
): React.ReactNode {
  if (children !== undefined) return children;
  return <QrCodeImage qrCodeUrl={qrCodeUrl ?? null} methodName={methodName} maxHeight={maxHeight} />;
}

export const QrPreviewModal: React.FC<QrPreviewModalProps> = ({
  open,
  onClose,
  methodName,
  qrCodeUrl,
  title,
  maxWidth = 'xs',
  maxHeight,
  closeButtonTestId,
  children,
}) => (
  <Dialog open={open} onClose={onClose} maxWidth={maxWidth} fullWidth>
    <DialogTitle>{title ?? `Payment QR Code - ${methodName}`}</DialogTitle>
    <DialogContent>{renderPreviewContent(children, qrCodeUrl, methodName, maxHeight)}</DialogContent>
    <DialogActions>
      <Button onClick={onClose} data-testid={closeButtonTestId}>
        Close
      </Button>
    </DialogActions>
  </Dialog>
);
