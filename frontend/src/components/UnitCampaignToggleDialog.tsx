import React from 'react';
import { Typography } from '@mui/material';
import { ConfirmDialog } from './ConfirmDialog';

interface ToggleWording {
  title: string;
  label: string;
  color: 'warning' | 'primary';
  body: string;
}

const OPEN_WORDING: ToggleWording = {
  title: 'Open this campaign?',
  label: 'Open campaign',
  color: 'primary',
  body: 'Opening lets Scouts with the join code participate again. Nothing else changes.',
};

const CLOSE_WORDING: ToggleWording = {
  title: 'Close this campaign?',
  label: 'Close campaign',
  color: 'warning',
  body: 'Closing stops new joins and new participation. Roster history, orders, and obligations stay as they are.',
};

export interface UnitCampaignToggleDialogProps {
  /** Target active state when open (`true` = open campaign, `false` = close campaign), or `null` when closed. */
  nextIsActive: boolean | null;
  onCancel: () => void;
  onConfirm: () => Promise<void>;
}

export const UnitCampaignToggleDialog: React.FC<UnitCampaignToggleDialogProps> = ({
  nextIsActive,
  onCancel,
  onConfirm,
}) => {
  const wording = nextIsActive === true ? OPEN_WORDING : CLOSE_WORDING;
  return (
    <ConfirmDialog
      open={nextIsActive !== null}
      title={wording.title}
      confirmLabel={wording.label}
      confirmColor={wording.color}
      onClose={onCancel}
      onConfirm={onConfirm}
    >
      <Typography>{wording.body}</Typography>
    </ConfirmDialog>
  );
};
