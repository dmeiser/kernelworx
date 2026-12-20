import React, { useState, type ReactNode } from 'react';
import { Button, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle } from '@mui/material';
import { ErrorNote } from './ErrorAlert';

interface FormDialogProps {
  title: string;
  confirmLabel: string;
  onCancel: () => void;
  onConfirm: () => Promise<void> | void;
  children: ReactNode;
  error?: string | null;
  onDismissError?: () => void;
  confirmColor?: React.ComponentProps<typeof Button>['color'];
}

function dismissHandler(setRefusal: (message: null) => void, onDismissError?: () => void): (() => void) | undefined {
  if (!onDismissError) return undefined;
  return () => {
    setRefusal(null);
    onDismissError();
  };
}

export const FormDialog: React.FC<FormDialogProps> = (props) => {
  const { title, confirmLabel, onCancel, onConfirm, children, confirmColor } = props;
  const [pending, setPending] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);

  const run = async () => {
    setPending(true);
    setRefusal(null);
    try {
      await onConfirm();
    } catch (confirmFailure) {
      setRefusal((confirmFailure as Error).message || 'Could not complete this action.');
    } finally {
      setPending(false);
    }
  };

  const problem = props.error ?? refusal;
  const dismiss = dismissHandler(setRefusal, props.onDismissError);

  return (
    <Dialog open onClose={pending ? undefined : onCancel} maxWidth="sm" fullWidth>
      <DialogTitle>{title}</DialogTitle>
      <DialogContent>
        {children}
        <ErrorNote message={problem} onDismiss={dismiss} sx={{ mt: 2 }} />
      </DialogContent>
      <DialogActions>
        <Button onClick={onCancel} disabled={pending}>
          Cancel
        </Button>
        <Button
          variant="contained"
          color={confirmColor}
          onClick={() => void run()}
          disabled={pending}
          startIcon={pending ? <CircularProgress size={16} /> : undefined}
          data-testid="form-dialog-confirm"
        >
          {pending ? 'Working…' : confirmLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
};
