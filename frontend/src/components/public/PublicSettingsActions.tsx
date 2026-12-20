import { Box, Button, Stack, Typography } from '@mui/material';

interface PublicSettingsActionsProps {
  onSave: () => void;
  enabled: boolean;
  onRotate: () => void;
  onDisable: () => void;
  onEnable: () => void;
  saving: boolean;
  canEnable?: boolean;
  canSave?: boolean;
}

type SettingsAction = 'save' | 'enable' | 'disable';

const isActionBlocked = (action: SettingsAction, enabled: boolean, canEnable: boolean, canSave: boolean): boolean => {
  switch (action) {
    case 'enable':
      return enabled || !canEnable;
    case 'disable':
      return !enabled;
    case 'save':
      return !canSave;
  }
};

const actionDisabled = (
  action: SettingsAction,
  saving: boolean,
  enabled: boolean,
  canEnable: boolean,
  canSave: boolean,
): boolean => saving || isActionBlocked(action, enabled, canEnable, canSave);

const rotateDisabled = (saving: boolean): boolean => saving;

const actionLabel = (saving: boolean, label: string): string => (saving ? 'Saving...' : label);

export const PublicSettingsActions: React.FC<PublicSettingsActionsProps> = ({
  enabled,
  onRotate,
  onDisable,
  onEnable,
  onSave,
  saving,
  canEnable = true,
  canSave = true,
}) => {
  return (
    <Box sx={{ mt: 3 }}>
      <Typography variant="h6" gutterBottom>
        Actions
      </Typography>
      <Stack direction="row" spacing={2} sx={{ mb: 2 }}>
        <Button
          variant="contained"
          onClick={onSave}
          disabled={actionDisabled('save', saving, enabled, canEnable, canSave)}
        >
          {actionLabel(saving, 'Save')}
        </Button>
        <Button
          variant="contained"
          onClick={onEnable}
          disabled={actionDisabled('enable', saving, enabled, canEnable, canSave)}
        >
          {actionLabel(saving, 'Enable')}
        </Button>
        <Button
          variant="contained"
          onClick={onDisable}
          disabled={actionDisabled('disable', saving, enabled, canEnable, canSave)}
        >
          {actionLabel(saving, 'Disable')}
        </Button>
        <Button variant="outlined" onClick={onRotate} disabled={rotateDisabled(saving)}>
          Rotate Share Token
        </Button>
      </Stack>
    </Box>
  );
};
