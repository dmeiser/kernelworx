import { Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle } from '@mui/material';

export const NO_EMAIL_WARNING = 'You will not receive a confirmation email.';

interface NoEmailConfirmDialogProps {
  open: boolean;
  submitting?: boolean;
  onGoBack: () => void;
  onContinue: () => void;
}

export const NoEmailConfirmDialog: React.FC<NoEmailConfirmDialogProps> = ({
  open,
  submitting = false,
  onGoBack,
  onContinue,
}) => (
  <Dialog open={open} onClose={submitting ? undefined : onGoBack} aria-labelledby="no-email-dialog-title">
    <DialogTitle id="no-email-dialog-title">{NO_EMAIL_WARNING}</DialogTitle>
    <DialogContent>
      <DialogContentText>
        Without an email address we cannot send you a copy of this order or a link to your receipt.
      </DialogContentText>
    </DialogContent>
    <DialogActions>
      <Button onClick={onGoBack} disabled={submitting} data-testid="no-email-go-back">
        Go back and add email
      </Button>
      <Button onClick={onContinue} variant="contained" disabled={submitting} data-testid="no-email-continue">
        {submitting ? 'Placing your order…' : 'Continue without email'}
      </Button>
    </DialogActions>
  </Dialog>
);

export default NoEmailConfirmDialog;
