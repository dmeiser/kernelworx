import React, { useEffect, useState } from 'react';
import Snackbar, { type SnackbarCloseReason } from '@mui/material/Snackbar';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import IconButton from '@mui/material/IconButton';
import CloseIcon from '@mui/icons-material/Close';
import { isSchemaValidationError, setupGraphQLErrorListener, STALE_CLIENT_MESSAGE } from '../lib/graphql-error-handler';
import type { GraphQLErrorEvent } from '../lib/graphql-error-handler';

interface ToastState {
  open: boolean;
  message: string;
  severity: 'info' | 'warning' | 'error' | 'success';
  reloadRequired: boolean;
}

const INITIAL_TOAST_STATE: ToastState = {
  open: false,
  message: '',
  severity: 'error',
  reloadRequired: false,
};

const isReloadRequiredError = (err: GraphQLErrorEvent): boolean =>
  Boolean(err.reloadRequired) || isSchemaValidationError(err.message, err.errorCode);

const nextToastState = (prev: ToastState, err: GraphQLErrorEvent): ToastState => {
  if (isReloadRequiredError(err)) {
    return {
      open: true,
      message: STALE_CLIENT_MESSAGE,
      severity: 'warning',
      reloadRequired: true,
    };
  }
  if (prev.open && prev.reloadRequired) {
    return prev;
  }
  return {
    open: true,
    message: err.message || 'An error occurred',
    severity: 'error',
    reloadRequired: false,
  };
};

interface ReloadAlertActionProps {
  onReload: () => void;
  onClose: () => void;
}

const ReloadAlertAction: React.FC<ReloadAlertActionProps> = ({ onReload, onClose }) => (
  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
    <Button color="inherit" size="small" onClick={onReload} sx={{ whiteSpace: 'nowrap' }}>
      Reload page
    </Button>
    <IconButton aria-label="Close" title="Close" color="inherit" size="small" onClick={onClose}>
      <CloseIcon fontSize="small" />
    </IconButton>
  </Box>
);

export const Toast: React.FC = () => {
  const [toast, setToast] = useState<ToastState>(INITIAL_TOAST_STATE);

  useEffect(() => {
    const dispose = setupGraphQLErrorListener((err: GraphQLErrorEvent) => {
      setToast((prev) => nextToastState(prev, err));
    });

    return dispose;
  }, []);

  const handleClose = () => setToast((prev) => ({ ...prev, open: false, reloadRequired: false }));
  const handleSnackbarClose = (_event: React.SyntheticEvent | Event, reason: SnackbarCloseReason) => {
    // cspell:ignore clickaway
    setToast((prev) =>
      prev.reloadRequired && reason === 'clickaway' ? prev : { ...prev, open: false, reloadRequired: false },
    );
  };
  const handleReload = () => {
    window.location.reload();
  };

  return (
    <Snackbar open={toast.open} autoHideDuration={toast.reloadRequired ? null : 6000} onClose={handleSnackbarClose}>
      <Alert
        onClose={handleClose}
        severity={toast.severity}
        sx={{ width: '100%' }}
        action={toast.reloadRequired ? <ReloadAlertAction onReload={handleReload} onClose={handleClose} /> : undefined}
      >
        {toast.message}
      </Alert>
    </Snackbar>
  );
};
