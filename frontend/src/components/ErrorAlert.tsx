import React from 'react';
import { Alert } from '@mui/material';

interface ErrorAlertProps {
  message: string;
  sx?: React.ComponentProps<typeof Alert>['sx'];
  onDismiss?: () => void;
  'data-testid'?: string;
}

export const ErrorAlert: React.FC<ErrorAlertProps> = ({
  message,
  sx = { mb: 3 },
  onDismiss,
  'data-testid': testId,
}) => (
  <Alert severity="error" sx={sx} onClose={onDismiss} data-testid={testId}>
    {message}
  </Alert>
);

export const ErrorNote: React.FC<{
  message: string | null;
  sx?: React.ComponentProps<typeof Alert>['sx'];
  onDismiss?: () => void;
  'data-testid'?: string;
}> = ({ message, sx, onDismiss, 'data-testid': testId }) => {
  if (!message) return null;
  return <ErrorAlert message={message} sx={sx} onDismiss={onDismiss} data-testid={testId} />;
};
